"""Real HTTP integration tests and CLI tests for query_service."""

from __future__ import annotations

import io
import json
from contextlib import redirect_stdout
from http.client import HTTPConnection
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from query_service.__main__ import main as cli_main
from query_service.server import create_server


class LiveServerTestCase(unittest.TestCase):
    """Spin up a real single-threaded HTTPServer on an ephemeral local port."""

    static_dir: Path | None = None

    def start_server(
        self,
        *,
        db_path: str = ":memory:",
        seed_demo: bool = True,
        static_dir: Path | None = None,
    ):
        server = create_server(
            host="127.0.0.1",
            port=0,
            db_path=db_path,
            seed_demo=seed_demo,
            static_dir=static_dir,
            quiet=True,
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        if not server.ready_event.wait(timeout=5.0):
            raise RuntimeError("QueryHTTPServer did not become ready in time")

        def cleanup():
            server.shutdown()
            thread.join(timeout=5.0)
            server.server_close()

        self.addCleanup(cleanup)
        host, port = server.server_address
        return f"http://{host}:{port}", (host, port)

    @staticmethod
    def http_json(url: str, *, method: str = "GET", body: bytes | dict | None = None):
        headers = {}
        data = None
        if isinstance(body, dict):
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        elif isinstance(body, bytes):
            data = body
            headers["Content-Type"] = "application/json; charset=utf-8"

        req = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=5.0) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, dict(resp.headers), json.loads(raw) if raw else None
        except HTTPError as exc:
            with exc:
                raw = exc.read().decode("utf-8")
                return exc.code, dict(exc.headers), json.loads(raw) if raw else None


class QueryServiceHTTPTests(LiveServerTestCase):
    def setUp(self):
        self.base_url, self.addr = self.start_server(static_dir=None)

    def test_health_and_cors_headers(self):
        status, headers, data = self.http_json(f"{self.base_url}/api/health")
        self.assertEqual(status, 200)
        self.assertEqual(headers.get("Access-Control-Allow-Origin"), "*")
        self.assertEqual(
            data,
            {
                "ok": True,
                "service": "devlab-m1-query",
                "contract_version": "a0-v0.2",
                "default_scope": {"household_id": "H-V1", "user_id": "U-V1"},
                "seeded": True,
            },
        )

        # Verify OPTIONS preflight returns 204 with CORS headers
        conn = HTTPConnection(*self.addr, timeout=5.0)
        try:
            conn.request("OPTIONS", "/api/query")
            resp = conn.getresponse()
            resp.read()
            self.assertEqual(resp.status, 204)
            self.assertEqual(resp.getheader("Access-Control-Allow-Origin"), "*")
            self.assertIn("POST", resp.getheader("Access-Control-Allow-Methods") or "")
            self.assertIn("Content-Type", resp.getheader("Access-Control-Allow-Headers") or "")
        finally:
            conn.close()

    def test_query_supported_with_and_without_source_meta(self):
        # H6/U6 has a clean visual observation of key in kitchen
        status, _, enriched = self.http_json(
            f"{self.base_url}/api/query",
            method="POST",
            body={
                "scope": {"household_id": "H6", "user_id": "U6"},
                "question": "钥匙在哪？",
                "knowledge_as_of": "2026-11-28T09:05:00+08:00",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(enriched["answer_status"], "supported")
        self.assertEqual(len(enriched["claims"]), 1)
        claim = enriched["claims"][0]
        self.assertEqual(claim["object_id"], "key")
        self.assertEqual(claim["location_id"], "kitchen")
        self.assertEqual(claim["event_type"], "first_seen")
        self.assertEqual(claim["source_event_ids"], ["E10"])
        self.assertEqual(claim["source_type"], "visual")
        self.assertEqual(claim["evidence_ref"], "cam6/001.jpg")
        self.assertTrue(enriched["memory_revision"])

        # include_source_meta=False returns pure A0 v0.2 claim fields
        status, _, pure = self.http_json(
            f"{self.base_url}/api/query",
            method="POST",
            body={
                "scope": {"household_id": "H6", "user_id": "U6"},
                "question": "钥匙在哪？",
                "knowledge_as_of": "2026-11-28T09:05:00+08:00",
                "include_source_meta": False,
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(pure["answer_status"], "supported")
        self.assertEqual(len(pure["claims"]), 1)
        self.assertNotIn("source_type", pure["claims"][0])
        self.assertNotIn("evidence_ref", pure["claims"][0])
        self.assertEqual(
            set(pure["claims"][0].keys()),
            {"source_event_ids", "object_id", "location_id", "event_type", "occurred_at"},
        )

    def test_query_partial_default_scope_and_verbal_report(self):
        # Default scope H-V1/U-V1 at 08:30 (after occlusion, before verbal report)
        status, _, occ = self.http_json(
            f"{self.base_url}/api/query",
            method="POST",
            body={
                "question": "我的车钥匙放哪了",
                "knowledge_as_of": "2026-11-28T08:30:00+08:00",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(occ["answer_status"], "partial")
        self.assertTrue(any("当前位置未知" in u for u in occ["unknowns"]))
        self.assertTrue(any(c.get("evidence_ref") == "cam1/001.jpg" for c in occ["claims"]))

        # Default scope H-V1/U-V1 with empty knowledge_as_of (uses engine current time)
        status, _, latest = self.http_json(
            f"{self.base_url}/api/query",
            method="POST",
            body={"question": "钥匙在哪", "knowledge_as_of": ""},
        )
        self.assertEqual(status, 200)
        self.assertEqual(latest["answer_status"], "partial")
        report_claim = next(c for c in latest["claims"] if c["source_event_ids"] == ["V1-OBS3"])
        self.assertEqual(report_claim["source_type"], "user_report")
        self.assertIsNone(report_claim["occurred_at"])
        self.assertNotIn("evidence_ref", report_claim)

    def test_query_unknown_and_h5_forget_isolation(self):
        # Unseen object in H-V1/U-V1
        status, _, unseen = self.http_json(
            f"{self.base_url}/api/query",
            method="POST",
            body={"question": "老花镜在哪"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(unseen["answer_status"], "unknown")
        self.assertEqual(unseen["claims"], [])

        # H5/U5 key was forgotten during seed_demo_data (T5 deletion recovery check)
        status, _, forgotten = self.http_json(
            f"{self.base_url}/api/query",
            method="POST",
            body={
                "scope": {"household_id": "H5", "user_id": "U5"},
                "question": "钥匙在哪",
                "knowledge_as_of": "2026-11-28T09:05:00+08:00",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(forgotten["answer_status"], "unknown")
        self.assertEqual(forgotten["claims"], [])

    def test_query_unavailable_h3_device_outage(self):
        status, _, outage = self.http_json(
            f"{self.base_url}/api/query",
            method="POST",
            body={
                "scope": {"household_id": "H3", "user_id": "U3"},
                "question": "钥匙在哪",
                "knowledge_as_of": "2026-11-28T09:35:00+08:00",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(outage["answer_status"], "unavailable")
        self.assertTrue(any("不可用" in u for u in outage["unknowns"]))

    def test_query_clarify_pronoun_multi_object_and_conflict(self):
        # Pronoun -> default engine clarify message with real memory_revision
        status, _, pronoun = self.http_json(
            f"{self.base_url}/api/query",
            method="POST",
            body={"question": "它放哪儿了？"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(pronoun["answer_status"], "clarify")
        self.assertEqual(pronoun["unknowns"], ["请明确要查找的物品实例"])
        self.assertTrue(pronoun["memory_revision"])

        # Multiple objects in question
        status, _, multi = self.http_json(
            f"{self.base_url}/api/query",
            method="POST",
            body={"question": "钥匙和眼镜在哪"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(multi["answer_status"], "clarify")
        self.assertEqual(multi["unknowns"], ["一次只能查询一件物品，请明确要查找的具体物品"])
        self.assertTrue(multi["memory_revision"])

        # Conflict between question and explicit object_id
        status, _, conflict = self.http_json(
            f"{self.base_url}/api/query",
            method="POST",
            body={"question": "钥匙在哪", "object_id": "glasses"},
        )
        self.assertEqual(status, 200)
        self.assertEqual(conflict["answer_status"], "clarify")
        self.assertEqual(
            conflict["unknowns"],
            ["问句目标与指定 object_id 不一致或包含多个物品，请明确单一查找目标"],
        )

    def test_bad_requests_return_400(self):
        bad_bodies: list[bytes | dict] = [
            b"{not valid json",
            b"[]",
            {"question": "钥匙在哪", "include_source_meta": "true"},
            {"question": "钥匙在哪", "include_source_meta": 1},
            {"question": "钥匙在哪", "scope": {"household_id": "", "user_id": "U1"}},
            {"question": "钥匙在哪", "knowledge_as_of": "not-a-timestamp"},
            {"question": 123},
        ]
        for body in bad_bodies:
            with self.subTest(body=body):
                status, headers, data = self.http_json(
                    f"{self.base_url}/api/query",
                    method="POST",
                    body=body,
                )
                self.assertEqual(status, 400)
                self.assertEqual(headers.get("Access-Control-Allow-Origin"), "*")
                self.assertEqual(data["error"]["code"], "BAD_REQUEST")
                self.assertTrue(data["error"]["message"])

    def test_missing_static_dir_returns_404_json(self):
        status, _, data = self.http_json(f"{self.base_url}/")
        self.assertEqual(status, 404)
        self.assertEqual(data["error"]["code"], "NOT_FOUND")


class StaticHostingTests(LiveServerTestCase):
    def test_same_origin_static_hosting_and_traversal_protection(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            static_dir = root / "debug_ui"
            static_dir.mkdir()
            (static_dir / "index.html").write_text("<h1>Debug UI</h1>", encoding="utf-8")
            (static_dir / "app.mjs").write_text("export const ok = true;\n", encoding="utf-8")
            (static_dir / "style.css").write_text("body { margin: 0; }\n", encoding="utf-8")
            (root / "secret.txt").write_text("TOP SECRET", encoding="utf-8")

            base_url, addr = self.start_server(static_dir=static_dir)

            # / -> index.html
            with urlopen(f"{base_url}/", timeout=5.0) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("text/html", resp.headers.get("Content-Type", ""))
                self.assertEqual(resp.read().decode("utf-8"), "<h1>Debug UI</h1>")

            # .mjs and .css content types
            with urlopen(f"{base_url}/app.mjs", timeout=5.0) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("javascript", resp.headers.get("Content-Type", ""))

            with urlopen(f"{base_url}/style.css", timeout=5.0) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("text/css", resp.headers.get("Content-Type", ""))

            # Path traversal attempts must be blocked (raw HTTPConnection avoids client normalization)
            for bad_path in ("/../secret.txt", "/%2e%2e/secret.txt", "/..\\secret.txt"):
                with self.subTest(bad_path=bad_path):
                    conn = HTTPConnection(*addr, timeout=5.0)
                    try:
                        conn.request("GET", bad_path)
                        resp = conn.getresponse()
                        body = resp.read().decode("utf-8")
                        self.assertEqual(resp.status, 403)
                        self.assertNotIn("TOP SECRET", body)
                    finally:
                        conn.close()


class CLIOneShotTests(unittest.TestCase):
    def test_once_query_cli(self):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = cli_main([
                "--once-query",
                "钥匙在哪",
                "--knowledge-as-of",
                "2026-11-28T08:30:00+08:00",
            ])
        self.assertEqual(code, 0)
        data = json.loads(buf.getvalue())
        self.assertEqual(data["answer_status"], "partial")
        self.assertTrue(any(c["location_id"] == "desk" for c in data["claims"]))


if __name__ == "__main__":
    unittest.main()
