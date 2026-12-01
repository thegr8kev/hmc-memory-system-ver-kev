"""Cross-module M1 end-to-end HTTP integration tests.

Covers:
1. All four Grok synthetic fixtures -> VisionEventAdapter -> MemoryEngine ->
   real QueryHTTPServer (POST /api/query with Chinese natural-language questions).
2. Evaluator-compatible mode (include_source_meta=False) strictly matching
   spec/a0-contract.md structured locate claim fields.
3. Full parity between every debug UI preset in ui/debug/client.js and the
   real --seed-demo QueryHTTPServer.
4. Same-origin static hosting of ui/debug/ assets (/, /client.js, /app.js,
   /styles.css) with correct MIME types.
"""

from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import subprocess
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from adapters.vision.adapter import VisionEventAdapter
from adapters.vision.mapping import MappingError
from memory_engine import ConflictError, MemoryEngine
from query_service.server import DEFAULT_STATIC_DIR, create_server

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"

# Pure A0 v0.2 locate claim schema from spec/a0-contract.md §3.1.
A0_V02_LOCATE_CLAIM_KEYS = frozenset({
    "source_event_ids",
    "object_id",
    "location_id",
    "event_type",
    "occurred_at",
})
A0_V02_ANSWER_KEYS = frozenset({
    "answer_status",
    "claims",
    "unknowns",
    "memory_revision",
})

# Map raw fixture detector labels to canonical query_service.resolver IDs where needed
# so natural-language Chinese questions resolve without altering resolver rules.
CANONICAL_OBJECT_MAP = {
    "mug": "cup",
    "wallet": "wallet",
    "remote": "remote",
    "book": "key",
}


def load_fixture(name: str) -> dict:
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


def event_to_observation(event: dict, *, object_id: str | None = None) -> dict:
    """Convert an A0 fixture event into a VisionEventAdapter observation dict."""
    source_type = event["source_type"]
    event_type = event["event_type"]
    if source_type == "visual":
        if event_type in ("first_seen", "placed"):
            kind = "visible"
        elif event_type == "occluded":
            kind = "occluded"
        elif event_type == "removed":
            kind = "absent"
        else:
            kind = event_type
    elif source_type == "user_report":
        kind = "user_report"
    elif source_type == "system":
        kind = "device_unavailable"
    else:
        kind = source_type

    return {
        "observation_id": event["event_id"],
        "kind": kind,
        "event_type": event_type,
        "object_id": object_id if object_id is not None else event["object_id"],
        "location_id": event.get("location_id"),
        "occurred_at": event.get("occurred_at"),
        "recorded_at": event["recorded_at"],
        "evidence_ref": event.get("evidence_ref"),
    }


def load_debug_ui_presets() -> list[dict]:
    """Load STUB_SCENARIOS directly from ui/debug/client.js via Node."""
    client_url = (REPO_ROOT / "ui" / "debug" / "client.js").resolve().as_uri()
    script = (
        f"import {{ STUB_SCENARIOS }} from {json.dumps(client_url)};"
        "console.log(JSON.stringify(STUB_SCENARIOS));"
    )
    proc = subprocess.run(
        ["node", "--input-type=module", "-e", script],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    )
    return json.loads(proc.stdout)


class _LiveHTTPServerMixin(unittest.TestCase):
    @contextmanager
    def running_http_server(
        self,
        *,
        db_path: str = ":memory:",
        seed_demo: bool = False,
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
        try:
            if not server.ready_event.wait(timeout=5.0):
                raise RuntimeError("QueryHTTPServer did not become ready in time")
            host, port = server.server_address
            yield f"http://{host}:{port}"
        finally:
            server.shutdown()
            thread.join(timeout=5.0)
            server.server_close()

    def start_http_server(
        self,
        *,
        db_path: str = ":memory:",
        seed_demo: bool = False,
        static_dir: Path | None = None,
    ) -> str:
        ctx = self.running_http_server(
            db_path=db_path,
            seed_demo=seed_demo,
            static_dir=static_dir,
        )
        base_url = ctx.__enter__()
        self.addCleanup(ctx.__exit__, None, None, None)
        return base_url

    @staticmethod
    def http_request(
        url: str,
        *,
        method: str = "GET",
        json_body: dict | None = None,
    ) -> tuple[int, dict[str, str], bytes]:
        headers: dict[str, str] = {}
        data: bytes | None = None
        if json_body is not None:
            data = json.dumps(json_body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"

        req = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=5.0) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except HTTPError as exc:
            with exc:
                return exc.code, dict(exc.headers), exc.read()

    def post_query(self, base_url: str, payload: dict) -> tuple[int, dict]:
        status, _, raw = self.http_request(
            f"{base_url}/api/query",
            method="POST",
            json_body=payload,
        )
        return status, json.loads(raw.decode("utf-8"))


class M1GrokFixtureEndToEndHTTPTests(_LiveHTTPServerMixin):
    """End-to-end VisionEventAdapter -> MemoryEngine -> HTTP /api/query tests."""

    def test_grok_last_observation_and_evaluator_compatible_mode(self):
        case = load_fixture("last_observation.json")
        scope = case["scope"]
        canonical_obj = CANONICAL_OBJECT_MAP[case["object_id"]]

        tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)
        db_path = str(Path(tmp_dir.name) / "last_observation.db")
        with MemoryEngine(db_path) as engine:
            adapter = VisionEventAdapter(engine, scope, case["events"][0]["scenario_id"])
            observations = [
                event_to_observation(ev, object_id=canonical_obj)
                for ev in case["events"]
            ]
            adapter.ingest_all(observations)

        base_url = self.start_http_server(db_path=db_path, seed_demo=False)

        # Default mode: enriched with explicit source_type & evidence_ref
        status, answer = self.post_query(
            base_url,
            {
                "intent": "locate",
                "question": "我的水杯放哪儿了？",
                "scope": scope,
                "knowledge_as_of": case["knowledge_as_of"],
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(answer["answer_status"], "supported")
        self.assertEqual(answer["unknowns"], [])
        cited_ids = [c["source_event_ids"][0] for c in answer["claims"]]
        self.assertEqual(cited_ids, case["expect"]["cited_event_ids"])
        for unseen_id in case["expect"]["unseen_in_answer_event_ids"]:
            self.assertNotIn(unseen_id, cited_ids)

        top_claim = answer["claims"][0]
        self.assertEqual(top_claim["source_event_ids"], ["MV-DESK"])
        self.assertEqual(top_claim["object_id"], canonical_obj)
        self.assertEqual(top_claim["location_id"], "desk")
        self.assertEqual(top_claim["event_type"], "placed")
        self.assertEqual(top_claim["source_type"], "visual")
        self.assertEqual(top_claim["evidence_ref"], "cam-study/frame-0840.jpg")

        report_claim = next(c for c in answer["claims"] if c["source_event_ids"] == ["MR-DRAWER"])
        self.assertEqual(report_claim["source_type"], "user_report")
        self.assertEqual(report_claim["evidence_ref"], "voice/note-0820")

        # Evaluator-compatible mode: pure spec/a0-contract.md structured fields only
        status_pure, pure = self.post_query(
            base_url,
            {
                "intent": "locate",
                "question": "我的水杯放哪儿了？",
                "scope": scope,
                "knowledge_as_of": case["knowledge_as_of"],
                "include_source_meta": False,
            },
        )
        self.assertEqual(status_pure, 200)
        self.assertEqual(set(pure.keys()), A0_V02_ANSWER_KEYS)
        self.assertEqual(pure["answer_status"], "supported")
        self.assertEqual(len(pure["claims"]), len(answer["claims"]))
        for claim in pure["claims"]:
            self.assertEqual(set(claim.keys()), A0_V02_LOCATE_CLAIM_KEYS)
            self.assertNotIn("source_type", claim)
            self.assertNotIn("evidence_ref", claim)

    def test_grok_occlusion_never_treats_historical_location_as_current(self):
        case = load_fixture("occlusion.json")
        scope = case["scope"]

        tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)
        db_path = str(Path(tmp_dir.name) / "occlusion.db")
        with MemoryEngine(db_path) as engine:
            adapter = VisionEventAdapter(engine, scope, case["events"][0]["scenario_id"])
            adapter.ingest_all(event_to_observation(ev) for ev in case["events"])

        base_url = self.start_http_server(db_path=db_path, seed_demo=False)

        # Before occlusion cutoff -> supported at tray
        status_before, before = self.post_query(
            base_url,
            {
                "intent": "locate",
                "question": "我的钱包放哪儿了？",
                "scope": scope,
                "knowledge_as_of": case["before_occlusion"]["knowledge_as_of"],
            },
        )
        self.assertEqual(status_before, 200)
        self.assertEqual(before["answer_status"], "supported")
        self.assertEqual(before["unknowns"], [])
        self.assertEqual(len(before["claims"]), 1)
        self.assertEqual(before["claims"][0]["source_event_ids"], ["OC-TRAY"])
        self.assertEqual(before["claims"][0]["location_id"], "tray")
        self.assertEqual(before["claims"][0]["source_type"], "visual")
        self.assertEqual(before["claims"][0]["evidence_ref"], "cam-hall/0818.jpg")

        # After occlusion -> partial + "当前位置未知", never supported
        status_after, after = self.post_query(
            base_url,
            {
                "intent": "locate",
                "question": "我的钱包放哪儿了？",
                "scope": scope,
                "knowledge_as_of": case["after_occlusion"]["knowledge_as_of"],
            },
        )
        self.assertEqual(status_after, 200)
        self.assertEqual(after["answer_status"], "partial")
        self.assertNotEqual(after["answer_status"], "supported")
        self.assertIn("当前位置未知", after["unknowns"])
        self.assertEqual(after["unknowns"], case["after_occlusion"]["unknowns"])
        self.assertEqual(
            [c["source_event_ids"][0] for c in after["claims"]],
            [
                case["after_occlusion"]["last_seen_event_id"],
                case["after_occlusion"]["occlusion_event_id"],
            ],
        )
        self.assertEqual(after["claims"][0]["location_id"], "tray")
        self.assertEqual(after["claims"][0]["source_type"], "visual")
        self.assertEqual(after["claims"][0]["evidence_ref"], "cam-hall/0818.jpg")
        self.assertEqual(after["claims"][1]["event_type"], "occluded")
        self.assertIsNone(after["claims"][1]["location_id"])
        self.assertEqual(after["claims"][1]["source_type"], "visual")
        self.assertEqual(after["claims"][1]["evidence_ref"], "cam-hall/0825.jpg")

    def test_grok_idempotency_replay_and_conflict_error(self):
        case = load_fixture("idempotency.json")
        scope = case["scope"]
        obs = event_to_observation(case["event"])

        tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)
        db_path = str(Path(tmp_dir.name) / "idempotency.db")
        with MemoryEngine(db_path) as engine:
            adapter = VisionEventAdapter(engine, scope, case["event"]["scenario_id"])
            first = adapter.ingest(obs)
            replay = adapter.ingest(dict(obs))
            self.assertEqual(replay.receipt, first.receipt)
            self.assertEqual(len(engine.audit_log(scope, object_id=case["object_id"])), 1)

            for conflict_patch in case["conflicts"]:
                with self.subTest(conflict_patch=conflict_patch):
                    with self.assertRaises(ConflictError):
                        adapter.ingest({**obs, **conflict_patch})
                    self.assertEqual(
                        len(engine.audit_log(scope, object_id=case["object_id"])),
                        1,
                    )

        base_url = self.start_http_server(db_path=db_path, seed_demo=False)
        status, answer = self.post_query(
            base_url,
            {
                "intent": "locate",
                "question": "我的遥控器放哪儿了？",
                "scope": scope,
                "knowledge_as_of": case["knowledge_as_of"],
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(answer["answer_status"], "supported")
        self.assertEqual(len(answer["claims"]), 1)
        self.assertEqual(answer["claims"][0]["source_event_ids"], ["IDEM-1"])
        self.assertEqual(answer["claims"][0]["location_id"], "sofa")
        self.assertEqual(answer["claims"][0]["source_type"], "visual")
        self.assertEqual(answer["claims"][0]["evidence_ref"], "cam-living/idem.jpg")

    def test_grok_counterexample_invalid_source_absent_gate_and_no_future_leak(self):
        case = load_fixture("counterexample.json")
        scope = case["scope"]
        canonical_obj = CANONICAL_OBJECT_MAP[case["object_id"]]

        visible_obs = event_to_observation(case["visible_event"], object_id=canonical_obj)
        invalid_source_obs = event_to_observation(
            case["invalid_source_event"],
            object_id=canonical_obj,
        )
        future_obs = event_to_observation(case["future_event"], object_id=canonical_obj)

        absent_no_evidence = {
            "observation_id": "CE-ABSENT-NO-REF",
            "kind": "absent",
            "object_id": canonical_obj,
            "location_id": "shelf",
            "occurred_at": "2026-11-28T08:06:00+08:00",
            "recorded_at": "2026-11-28T08:06:00+08:00",
            "evidence_ref": None,
        }
        absent_missed_detection = {
            "observation_id": "CE-ABSENT-MISSED",
            "kind": "absent",
            "object_id": canonical_obj,
            "location_id": "shelf",
            "occurred_at": "2026-11-28T08:07:00+08:00",
            "recorded_at": "2026-11-28T08:07:00+08:00",
            "evidence_ref": "cam/missed-0807.jpg",
            "missed_detection": True,
        }

        tmp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(tmp_dir.cleanup)
        db_path = str(Path(tmp_dir.name) / "counterexample.db")
        with MemoryEngine(db_path) as engine:
            adapter = VisionEventAdapter(engine, scope, case["visible_event"]["scenario_id"])
            adapter.ingest(visible_obs)

            with self.assertRaises(MappingError):
                adapter.ingest(invalid_source_obs)
            with self.assertRaises(MappingError):
                adapter.ingest(absent_no_evidence)
            with self.assertRaises(MappingError):
                adapter.ingest(absent_missed_detection)

            # None of the rejected observations were written
            self.assertEqual(
                [row["event_id"] for row in engine.audit_log(scope)],
                [case["visible_event"]["event_id"]],
            )

            adapter.ingest(future_obs)

        base_url = self.start_http_server(db_path=db_path, seed_demo=False)

        # Early cutoff must NOT leak the 09:00 future recorded_at event
        status_early, early = self.post_query(
            base_url,
            {
                "intent": "locate",
                "question": "我的钥匙放哪儿了？",
                "scope": scope,
                "knowledge_as_of": case["early_knowledge_as_of"],
            },
        )
        self.assertEqual(status_early, 200)
        self.assertEqual(early["answer_status"], "supported")
        self.assertEqual([c["source_event_ids"][0] for c in early["claims"]], ["CE-SHELF"])
        self.assertEqual(early["claims"][0]["location_id"], "shelf")
        self.assertEqual(early["claims"][0]["source_type"], "visual")
        self.assertEqual(early["claims"][0]["evidence_ref"], "cam/shelf.jpg")

        # Later cutoff exposes CE-GARAGE
        status_later, later = self.post_query(
            base_url,
            {
                "intent": "locate",
                "question": "我的钥匙放哪儿了？",
                "scope": scope,
                "knowledge_as_of": case["later_knowledge_as_of"],
            },
        )
        self.assertEqual(status_later, 200)
        self.assertEqual(later["answer_status"], "supported")
        self.assertEqual([c["source_event_ids"][0] for c in later["claims"]], ["CE-GARAGE"])
        self.assertEqual(later["claims"][0]["location_id"], "garage")
        self.assertEqual(later["claims"][0]["source_type"], "visual")
        self.assertEqual(later["claims"][0]["evidence_ref"], "cam/garage.jpg")


class M1SeedDemoAndDebugUIIntegrationTests(_LiveHTTPServerMixin):
    """Parity between ui/debug/ presets, --seed-demo server, and static hosting."""

    def setUp(self):
        self.base_url = self.start_http_server(
            db_path=":memory:",
            seed_demo=True,
            static_dir=DEFAULT_STATIC_DIR,
        )

    def test_all_debug_ui_presets_match_live_seeded_engine(self):
        presets = load_debug_ui_presets()
        self.assertGreaterEqual(len(presets), 9)

        preset_ids = {p["id"] for p in presets}
        for required_id in (
            "m1_vision_occluded",
            "m1_vision_late_and_verbal",
            "partial_conflict",
            "supported_kitchen",
            "unknown_unseen",
            "clarify_ambiguous",
            "unavailable_device",
            "partial_retracted",
            "partial_explicit_source",
            "unknown_forgotten",
        ):
            self.assertIn(required_id, preset_ids)

        for preset in presets:
            with self.subTest(preset=preset["id"], golden_ref=preset["goldenRef"]):
                status, actual = self.post_query(
                    self.base_url,
                    {
                        "intent": "locate",
                        "question": preset["sampleQuestion"],
                        "scope": preset["scope"],
                        "knowledge_as_of": preset["knowledge_as_of"],
                    },
                )
                expected = preset["response"]
                self.assertEqual(status, 200)
                self.assertEqual(actual["answer_status"], expected["answer_status"])
                self.assertTrue(actual.get("memory_revision"))

                self.assertEqual(len(actual["claims"]), len(expected["claims"]))
                for actual_claim, expected_claim in zip(actual["claims"], expected["claims"]):
                    for core_field in (
                        "source_event_ids",
                        "object_id",
                        "location_id",
                        "event_type",
                        "occurred_at",
                    ):
                        self.assertEqual(actual_claim[core_field], expected_claim[core_field])
                    if "source_type" in expected_claim:
                        self.assertEqual(
                            actual_claim.get("source_type"),
                            expected_claim["source_type"],
                        )
                    if "evidence_ref" in expected_claim:
                        self.assertEqual(
                            actual_claim.get("evidence_ref"),
                            expected_claim["evidence_ref"],
                        )
                    if actual_claim.get("source_type") == "user_report":
                        # Bundled demo verbal reports have null evidence_ref and must not fabricate one
                        self.assertNotIn("evidence_ref", actual_claim)

                if expected["unknowns"]:
                    self.assertTrue(actual["unknowns"])
                else:
                    self.assertEqual(actual["unknowns"], [])

                if preset["id"] in (
                    "m1_vision_occluded",
                    "m1_vision_late_and_verbal",
                    "supported_kitchen",
                    "unknown_unseen",
                    "unavailable_device",
                    "unknown_forgotten",
                ):
                    self.assertEqual(actual["unknowns"], expected["unknowns"])

        # Evaluator-compatible mode on seeded demo server (H-V1/U-V1 V1-Q3)
        status_pure, pure = self.post_query(
            self.base_url,
            {
                "intent": "locate",
                "question": "帮我找一下钥匙放哪儿了",
                "scope": {"household_id": "H-V1", "user_id": "U-V1"},
                "knowledge_as_of": "2026-11-28T09:05:00+08:00",
                "include_source_meta": False,
            },
        )
        self.assertEqual(status_pure, 200)
        self.assertEqual(pure["answer_status"], "partial")
        self.assertEqual(len(pure["claims"]), 4)
        for claim in pure["claims"]:
            self.assertEqual(set(claim.keys()), A0_V02_LOCATE_CLAIM_KEYS)

    def test_same_origin_static_debug_ui_assets_and_health(self):
        status, headers, raw = self.http_request(f"{self.base_url}/api/health")
        self.assertEqual(status, 200)
        self.assertIn("application/json", headers.get("Content-Type", ""))
        health = json.loads(raw.decode("utf-8"))
        self.assertTrue(health["ok"])
        self.assertTrue(health["seeded"])
        self.assertEqual(health["default_scope"], {"household_id": "H-V1", "user_id": "U-V1"})

        assets = [
            ("/", "text/html", "找物问答调试页"),
            ("/client.js", "application/javascript", "HttpQueryClient"),
            ("/app.js", "application/javascript", "bootstrapClientAndQuery"),
            ("/styles.css", "text/css", ".client-pill"),
        ]
        for path, expected_mime, marker in assets:
            with self.subTest(path=path):
                status, headers, body = self.http_request(f"{self.base_url}{path}")
                self.assertEqual(status, 200)
                self.assertIn(expected_mime, headers.get("Content-Type", ""))
                text = body.decode("utf-8")
                self.assertIn(marker, text)


if __name__ == "__main__":
    unittest.main()
