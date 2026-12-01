"""CLI entry point: python -B -m query_service ..."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

from memory_engine import MemoryEngine

from .seed import seed_demo_data
from .server import DEFAULT_STATIC_DIR, create_server
from .service import DEFAULT_SCOPE, QueryService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m query_service",
        description="Local A0 v0.2 text-query HTTP service and one-shot CLI.",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8765, help="Bind port (default: 8765)")
    parser.add_argument("--db", default=":memory:", help="SQLite DB path or :memory: (default: :memory:)")

    seed_group = parser.add_mutually_exclusive_group()
    seed_group.add_argument(
        "--seed-demo",
        action="store_true",
        default=None,
        help="Seed bundled vision sample and golden trajectory data",
    )
    seed_group.add_argument(
        "--no-seed",
        action="store_true",
        default=False,
        help="Do not seed demo data on startup",
    )

    parser.add_argument(
        "--static-dir",
        default=str(DEFAULT_STATIC_DIR),
        help="Directory for same-origin static files (default: ui/debug)",
    )
    parser.add_argument(
        "--once-query",
        default=None,
        help="Execute a single locate question locally and print JSON without starting HTTP server",
    )
    parser.add_argument("--object-id", default=None, help="Optional explicit object_id for --once-query")
    parser.add_argument("--household-id", default=DEFAULT_SCOPE["household_id"], help="Scope household_id for --once-query")
    parser.add_argument("--user-id", default=DEFAULT_SCOPE["user_id"], help="Scope user_id for --once-query")
    parser.add_argument("--knowledge-as-of", default=None, help="Optional knowledge_as_of ISO timestamp for --once-query")
    parser.add_argument(
        "--no-source-meta",
        action="store_true",
        default=False,
        help="Return pure A0 v0.2 output without source_type/evidence_ref metadata in --once-query",
    )
    return parser


def _resolve_seed_flag(args: argparse.Namespace) -> bool:
    if args.no_seed:
        return False
    if args.seed_demo:
        return True
    return args.db == ":memory:"


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    seed_demo = _resolve_seed_flag(args)

    if args.once_query is not None:
        with MemoryEngine(args.db) as engine:
            if seed_demo:
                seed_demo_data(engine)
            service = QueryService(engine)
            payload = {
                "intent": "locate",
                "scope": {
                    "household_id": args.household_id,
                    "user_id": args.user_id,
                },
                "question": args.once_query,
                "include_source_meta": not args.no_source_meta,
            }
            if args.object_id is not None:
                payload["object_id"] = args.object_id
            if args.knowledge_as_of is not None:
                payload["knowledge_as_of"] = args.knowledge_as_of
            answer = service.handle_query(payload)
            print(json.dumps(answer, ensure_ascii=False, indent=2))
        return 0

    static_dir = Path(args.static_dir) if args.static_dir else None
    server = create_server(
        host=args.host,
        port=args.port,
        db_path=args.db,
        seed_demo=seed_demo,
        static_dir=static_dir,
    )
    try:
        server.ensure_service()
        host, port = server.server_address
        print(
            f"Listening on http://{host}:{port} | health: http://{host}:{port}/api/health | seeded={server.seeded}",
            flush=True,
        )
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.close_owned_engine()
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
