"""Single-threaded stdlib HTTP server for local text queries and static debug UI."""

from __future__ import annotations

from collections.abc import Mapping
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import mimetypes
from pathlib import Path
import threading
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit

from memory_engine import MemoryEngine, ScopeError, ValidationError

from .seed import seed_demo_data
from .service import DEFAULT_SCOPE, QueryService, _validate_scope

SERVICE_NAME = "devlab-m1-query"
CONTRACT_VERSION = "a0-v0.2"
DEFAULT_STATIC_DIR = Path(__file__).resolve().parent.parent / "ui" / "debug"

STATIC_CONTENT_TYPES: dict[str, str] = {
    ".html": "text/html; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".mjs": "application/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".png": "image/png",
    ".svg": "image/svg+xml",
    ".ico": "image/x-icon",
    ".txt": "text/plain; charset=utf-8",
}


class QueryHTTPServer(HTTPServer):
    """Single-threaded HTTPServer owning its MemoryEngine on the serving thread."""

    allow_reuse_address = True

    def __init__(
        self,
        server_address: tuple[str, int],
        *,
        db_path: str = ":memory:",
        seed_demo: bool = True,
        default_scope: Mapping[str, str] | None = None,
        static_dir: str | Path | None = DEFAULT_STATIC_DIR,
        service: QueryService | None = None,
        seeded: bool | None = None,
        quiet: bool = False,
    ):
        self.db_path = db_path
        self.seed_demo = seed_demo
        self.default_scope = dict(DEFAULT_SCOPE if default_scope is None else default_scope)
        self.static_dir = Path(static_dir).resolve() if static_dir is not None else None
        self.quiet = quiet
        self.ready_event = threading.Event()

        self._external_service = service is not None
        self._engine: MemoryEngine | None = None
        self.service: QueryService | None = service
        self.seeded: bool = bool(seeded) if seeded is not None else False
        super().__init__(server_address, QueryRequestHandler)

    def ensure_service(self) -> QueryService:
        """Create MemoryEngine and QueryService on the current (serving) thread."""
        if self.service is None:
            engine = MemoryEngine(self.db_path)
            try:
                if self.seed_demo:
                    seed_demo_data(engine)
                    self.seeded = True
                else:
                    self.seeded = False
                self.service = QueryService(engine, default_scope=self.default_scope)
                self._engine = engine
            except BaseException:
                engine.close()
                raise
        self.ready_event.set()
        return self.service

    def serve_forever(self, poll_interval: float = 0.2) -> None:
        self.ensure_service()
        try:
            super().serve_forever(poll_interval=poll_interval)
        finally:
            self.close_owned_engine()

    def close_owned_engine(self) -> None:
        if not self._external_service and self._engine is not None:
            self._engine.close()
            self._engine = None
            self.service = None


class QueryRequestHandler(BaseHTTPRequestHandler):
    """HTTP request handler for /api/health, /api/query, and same-origin static files."""

    server: QueryHTTPServer

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        if not self.server.quiet:
            super().log_message(format, *args)

    def _send_cors_headers(self) -> None:
        self.send_header("Access-Control-Allow-Origin", "*")
        self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
        self.send_header("Access-Control-Allow-Headers", "Content-Type")

    def _send_json(self, status: int, body: dict[str, Any]) -> None:
        encoded = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self._send_cors_headers()
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(encoded)))
        self.end_headers()
        self.wfile.write(encoded)

    def _send_error_json(self, status: int, code: str, message: str) -> None:
        self._send_json(status, {"error": {"code": code, "message": message}})

    def do_OPTIONS(self) -> None:  # noqa: N802
        self.send_response(HTTPStatus.NO_CONTENT)
        self._send_cors_headers()
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_GET(self) -> None:  # noqa: N802
        parsed = urlsplit(self.path)
        path = parsed.path
        if path == "/api/health":
            service = self.server.ensure_service()
            self._send_json(
                HTTPStatus.OK,
                {
                    "ok": True,
                    "service": SERVICE_NAME,
                    "contract_version": CONTRACT_VERSION,
                    "default_scope": service.default_scope,
                    "seeded": self.server.seeded,
                },
            )
            return

        if path == "/api/aliases":
            service = self.server.ensure_service()
            params = parse_qs(parsed.query, keep_blank_values=True)
            has_h = "household_id" in params
            has_u = "user_id" in params
            try:
                if has_h or has_u:
                    if not (has_h and has_u):
                        raise ValidationError("Both household_id and user_id must be provided together")
                    scope = _validate_scope(
                        {
                            "household_id": params["household_id"][0],
                            "user_id": params["user_id"][0],
                        }
                    )
                else:
                    scope = service.default_scope
                aliases = service.list_aliases(scope)
            except (ValidationError, ScopeError, TypeError, ValueError) as exc:
                self._send_error_json(HTTPStatus.BAD_REQUEST, "BAD_REQUEST", str(exc))
                return
            self._send_json(HTTPStatus.OK, {"scope": scope, "aliases": aliases})
            return

        if path.startswith("/api/"):
            self._send_error_json(HTTPStatus.NOT_FOUND, "NOT_FOUND", f"Unknown API endpoint: {path}")
            return

        self._serve_static(path)

    def _read_json_body(self) -> tuple[bool, Any]:
        raw_length = self.headers.get("Content-Length")
        if raw_length is None:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "BAD_REQUEST", "Missing Content-Length header")
            return False, None
        try:
            content_length = int(raw_length)
            if content_length < 0:
                raise ValueError("negative Content-Length")
        except ValueError:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "BAD_REQUEST", "Invalid Content-Length header")
            return False, None

        raw_body = self.rfile.read(content_length)
        try:
            text = raw_body.decode("utf-8")
            payload = json.loads(text)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "BAD_REQUEST", f"Invalid JSON body: {exc}")
            return False, None
        return True, payload

    def do_POST(self) -> None:  # noqa: N802
        path = urlsplit(self.path).path
        if path not in ("/api/query", "/api/aliases"):
            self._send_error_json(HTTPStatus.NOT_FOUND, "NOT_FOUND", f"Unknown API endpoint: {path}")
            return

        ok, payload = self._read_json_body()
        if not ok:
            return

        if path == "/api/aliases":
            self._handle_post_aliases(payload)
            return

        try:
            service = self.server.ensure_service()
            answer = service.handle_query(payload)
        except (ValidationError, ScopeError, TypeError, ValueError) as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "BAD_REQUEST", str(exc))
            return

        self._send_json(HTTPStatus.OK, answer)

    def _handle_post_aliases(self, payload: Any) -> None:
        try:
            if not isinstance(payload, dict):
                raise ValidationError("alias payload must be a JSON object")
            service = self.server.ensure_service()
            action = payload.get("action")
            if action not in ("add", "withdraw"):
                raise ValidationError("action must be 'add' or 'withdraw'")
            raw_scope = payload.get("scope")
            scope = service.default_scope if raw_scope is None else _validate_scope(raw_scope)
            alias = payload.get("alias")
            if action == "add":
                object_id = payload.get("object_id")
                entry = service.add_alias(scope, alias, object_id)
                body = {
                    "ok": True,
                    "action": "add",
                    "scope": scope,
                    "alias": entry["alias"],
                    "object_id": entry["object_id"],
                    "aliases": service.list_aliases(scope),
                }
            else:
                removed = service.withdraw_alias(scope, alias)
                body = {
                    "ok": True,
                    "action": "withdraw",
                    "scope": scope,
                    "alias": alias.strip(),
                    "removed": removed,
                    "aliases": service.list_aliases(scope),
                }
        except (ValidationError, ScopeError, TypeError, ValueError) as exc:
            self._send_error_json(HTTPStatus.BAD_REQUEST, "BAD_REQUEST", str(exc))
            return

        self._send_json(HTTPStatus.OK, body)

    def _serve_static(self, raw_path: str) -> None:
        static_root = self.server.static_dir
        if static_root is None or not static_root.is_dir():
            self._send_error_json(
                HTTPStatus.NOT_FOUND,
                "NOT_FOUND",
                "Static directory is not configured or does not exist",
            )
            return

        decoded_path = unquote(raw_path)
        if "\x00" in decoded_path or "\\" in decoded_path:
            self._send_error_json(HTTPStatus.FORBIDDEN, "FORBIDDEN", "Invalid static path")
            return

        relative = "index.html" if decoded_path in ("", "/") else decoded_path.lstrip("/")
        candidate = (static_root / relative).resolve()
        try:
            candidate.relative_to(static_root)
        except ValueError:
            self._send_error_json(HTTPStatus.FORBIDDEN, "FORBIDDEN", "Path traversal is not allowed")
            return

        if candidate.is_dir():
            candidate = candidate / "index.html"
        if not candidate.is_file():
            self._send_error_json(HTTPStatus.NOT_FOUND, "NOT_FOUND", "Static resource not found")
            return

        suffix = candidate.suffix.lower()
        content_type = STATIC_CONTENT_TYPES.get(suffix)
        if content_type is None:
            guessed, _ = mimetypes.guess_type(str(candidate))
            content_type = guessed or "application/octet-stream"

        data = candidate.read_bytes()
        self.send_response(HTTPStatus.OK)
        self._send_cors_headers()
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def create_server(
    host: str = "127.0.0.1",
    port: int = 8765,
    *,
    db_path: str = ":memory:",
    seed_demo: bool = True,
    default_scope: Mapping[str, str] | None = None,
    static_dir: str | Path | None = DEFAULT_STATIC_DIR,
    service: QueryService | None = None,
    seeded: bool | None = None,
    quiet: bool = False,
) -> QueryHTTPServer:
    """Create a configured single-threaded QueryHTTPServer."""
    return QueryHTTPServer(
        (host, port),
        db_path=db_path,
        seed_demo=seed_demo,
        default_scope=default_scope,
        static_dir=static_dir,
        service=service,
        seeded=seeded,
        quiet=quiet,
    )
