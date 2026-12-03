"""Full vertical-slice E2E integration tests for hmc-memory-system-ver-kev.

Exercises the complete stack end to end:
1. HmcBridgeAdapter multi-instance ingestion (naive Asia/Shanghai wall-clock,
   slot validation, bbox sidecar, safe relative evidence paths) and multi-instance
   disambiguation without overwriting or hiding sibling instances.
2. Native ``unseparated`` visibility state through HmcBridgeAdapter -> MemoryEngine
   and elder-friendly Chinese spoken answer rendering.
3. Evidenced ``removed`` gate + ``speech_confirms`` ``agreed=True`` gate.
4. Live single-threaded QueryHTTPServer backed by the same SQLite DB:
   - ASR 1-char homophone/typo query tolerance
   - Elder colloquial paraphrase recall
   - Dynamic alias registration (POST /api/aliases, GET /api/aliases) +
     instance_id-scoped natural-language query (POST /api/query)
5. Scope ``clear_scope`` and ``StaleBatchError`` epoch guard (G-08) via HmcBridgeAdapter.
6. Strict isolation between personal preferences (adapters.mem0_bridge) and
   physical object-location facts (memory_engine).
"""

from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import tempfile
import threading
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from adapters.hmc_bridge import (
    HmcBridgeAdapter,
    HmcBridgeError,
    render_spoken_answer,
)
from adapters.mem0_bridge import Mem0PreferenceAdapter
from memory_engine import MemoryEngine, StaleBatchError
from query_service.server import create_server


SCOPE = {"household_id": "H-HMC-RC", "user_id": "U-ELDER-01"}
ALLOWED_SLOTS = (
    "entry.cabinet.top",
    "living.coffee.top",
    "living.sofa.left",
    "dining.table.top",
)
INTERNAL_ENUMS = (
    "supported",
    "partial",
    "unknown",
    "clarify",
    "unavailable",
    "first_seen",
    "placed",
    "removed",
    "occluded",
    "unseparated",
    "entry.cabinet.top",
    "living.coffee.top",
    "living.sofa.left",
    "dining.table.top",
)


class TestHmcVerticalSliceE2E(unittest.TestCase):
    """End-to-end vertical slice across HMC-1, HMC-2, and HMC-3."""

    @contextmanager
    def running_http_server(self, *, db_path: str):
        server = create_server(
            host="127.0.0.1",
            port=0,
            db_path=db_path,
            seed_demo=False,
            default_scope=SCOPE,
            static_dir=None,
            quiet=True,
        )
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        if not server.ready_event.wait(timeout=5.0):
            raise RuntimeError("QueryHTTPServer did not become ready in time")
        host, port = server.server_address
        base_url = f"http://{host}:{port}"
        try:
            yield base_url
        finally:
            server.shutdown()
            thread.join(timeout=5.0)
            server.server_close()

    @staticmethod
    def http_json(
        url: str,
        *,
        method: str = "GET",
        body: dict | None = None,
    ) -> tuple[int, dict | None]:
        headers: dict[str, str] = {}
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=5.0) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw) if raw else None
        except HTTPError as exc:
            with exc:
                raw = exc.read().decode("utf-8")
                return exc.code, json.loads(raw) if raw else None

    def _assert_elder_friendly(self, spoken_text: str) -> None:
        for enum_token in INTERNAL_ENUMS:
            self.assertNotIn(enum_token, spoken_text)

    def test_1_partner_multi_instance_ingestion_and_disambiguation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            evidence_dir = root / "evidence" / "2026-12-03"
            evidence_dir.mkdir(parents=True)
            (evidence_dir / "entry_01.jpg").write_bytes(b"fake-jpg-1")
            (evidence_dir / "living_02.jpg").write_bytes(b"fake-jpg-2")

            with MemoryEngine(":memory:") as engine:
                bridge = HmcBridgeAdapter(
                    engine,
                    SCOPE,
                    allowed_slots=ALLOWED_SLOTS,
                    repo_root=root,
                    allowed_evidence_roots=[root / "evidence"],
                    check_evidence_exists=True,
                )

                res_main = bridge.ingest_visual(
                    event_id="E-KEY-MAIN",
                    cls="keys",
                    action="placed",
                    slot_id="entry.cabinet.top",
                    ts="2026-12-03T08:10:00",
                    instance_id=1,
                    evidence_path="evidence/2026-12-03/entry_01.jpg",
                    bbox=[100, 60, 185, 130],
                    score=0.95,
                    track_id="trk-main",
                )
                res_spare = bridge.ingest_visual(
                    event_id="E-KEY-SPARE",
                    cls="keys",
                    action="placed",
                    slot_id="living.coffee.top",
                    ts="2026-12-03T08:15:00",
                    instance_id=2,
                    evidence_path="evidence/2026-12-03/living_02.jpg",
                    bbox=[320, 140, 405, 200],
                    score=0.91,
                    track_id="trk-spare",
                )
                self.assertTrue(res_main["ingested"])
                self.assertTrue(res_spare["ingested"])
                self.assertEqual(res_main["event"]["occurred_at"], "2026-12-03T08:10:00+08:00")
                self.assertEqual(res_spare["event"]["occurred_at"], "2026-12-03T08:15:00+08:00")
                self.assertEqual(bridge.evidence_metadata["E-KEY-MAIN"]["bbox"], [100, 60, 185, 130])
                self.assertEqual(bridge.evidence_metadata["E-KEY-SPARE"]["bbox"], [320, 140, 405, 200])

                # Instance 1 is preserved at entry.cabinet.top (not overwritten by instance 2)
                ans_1 = bridge.query(
                    "house_key",
                    instance_id=1,
                    knowledge_as_of="2026-12-03T08:30:00",
                )
                self.assertEqual(ans_1["answer_status"], "supported")
                self.assertEqual(len(ans_1["claims"]), 1)
                self.assertEqual(ans_1["claims"][0]["location_id"], "entry.cabinet.top")
                self.assertEqual(ans_1["claims"][0]["instance_id"], 1)

                # Instance 2 is preserved at living.coffee.top
                ans_2 = bridge.query(
                    "house_key",
                    instance_id=2,
                    knowledge_as_of="2026-12-03T08:30:00",
                )
                self.assertEqual(ans_2["answer_status"], "supported")
                self.assertEqual(len(ans_2["claims"]), 1)
                self.assertEqual(ans_2["claims"][0]["location_id"], "living.coffee.top")
                self.assertEqual(ans_2["claims"][0]["instance_id"], 2)

                # Unfiltered query returns BOTH active instances without hiding either
                ans_both = bridge.query(
                    "house_key",
                    knowledge_as_of="2026-12-03T08:30:00",
                )
                self.assertEqual(len(ans_both["claims"]), 2)
                self.assertEqual(
                    [(c["instance_id"], c["location_id"]) for c in ans_both["claims"]],
                    [(1, "entry.cabinet.top"), (2, "living.coffee.top")],
                )

                spoken_both = render_spoken_answer(
                    ans_both,
                    repo_root=root,
                    check_photo_on_disk=True,
                    evidence_refs_by_event={
                        eid: meta["evidence_path"]
                        for eid, meta in bridge.evidence_metadata.items()
                    },
                )
                self.assertIn("玄关柜台面", spoken_both["spoken_text"])
                self.assertIn("客厅茶几", spoken_both["spoken_text"])
                self.assertIn("哪一件", spoken_both["spoken_text"])
                self._assert_elder_friendly(spoken_both["spoken_text"])

    def test_2_unseparated_state_and_elder_friendly_spoken_rendering(self) -> None:
        with MemoryEngine(":memory:") as engine:
            bridge = HmcBridgeAdapter(engine, SCOPE, allowed_slots=ALLOWED_SLOTS)
            self.assertTrue(HmcBridgeAdapter.engine_supports_unseparated())

            res = bridge.ingest_visual(
                event_id="E-GLASSES-UNSEP",
                cls="glasses_case",
                action="unseparated",
                slot_id="living.sofa.left",
                ts="2026-12-03T08:25:00",
            )
            self.assertTrue(res["ingested"])
            self.assertEqual(res["event"]["object_id"], "glasses")
            self.assertEqual(res["event"]["event_type"], "unseparated")

            state = engine.get_state(SCOPE, "glasses")
            self.assertEqual(state["visibility"], "unseparated")

            ans = bridge.query("glasses_case", knowledge_as_of="2026-12-03T08:30:00")
            self.assertEqual(ans["answer_status"], "partial")
            self.assertTrue(any("尚未分开识别" in note for note in ans["unknowns"]))

            spoken = render_spoken_answer(ans)
            self.assertIn("眼镜", spoken["spoken_text"])
            self.assertIn("客厅沙发左侧", spoken["spoken_text"])
            self.assertIn("尚未", spoken["spoken_text"])
            self.assertNotIn("拿走", spoken["spoken_text"])
            self._assert_elder_friendly(spoken["spoken_text"])

    def test_3_evidenced_removed_and_speech_confirm_agreed_gate(self) -> None:
        with MemoryEngine(":memory:") as engine:
            bridge = HmcBridgeAdapter(engine, SCOPE, allowed_slots=ALLOWED_SLOTS)

            bridge.ingest_visual(
                event_id="E-MED-SEEN",
                cls="medicine_box",
                action="first_seen",
                slot_id="living.coffee.top",
                ts="2026-12-03T08:00:00",
            )

            # Missed detection without removal evidence must be rejected
            with self.assertRaises(HmcBridgeError):
                bridge.ingest_visual(
                    event_id="E-MED-BAD-REM",
                    cls="medicine_box",
                    action="removed",
                    ts="2026-12-03T08:10:00",
                    evidence_path="evidence/2026-12-03/med_rem.jpg",
                    removal_basis="missed_detection",
                )

            # Valid evidenced removal transitions visibility to "removed"
            rem_res = bridge.ingest_visual(
                event_id="E-MED-REM",
                cls="medicine_box",
                action="removed",
                slot_id=None,
                ts="2026-12-03T08:10:00",
                evidence_path="evidence/2026-12-03/med_rem.jpg",
                removal_basis="hand_interaction",
            )
            self.assertTrue(rem_res["ingested"])
            self.assertEqual(engine.get_state(SCOPE, "medicine_box")["visibility"], "removed")

            ans_removed = bridge.query("medicine_box", knowledge_as_of="2026-12-03T08:15:00")
            self.assertEqual(ans_removed["answer_status"], "partial")
            self.assertTrue(any(c["event_type"] == "removed" for c in ans_removed["claims"]))
            spoken_removed = render_spoken_answer(ans_removed)
            self.assertIn("拿走", spoken_removed["spoken_text"])
            self._assert_elder_friendly(spoken_removed["spoken_text"])

            # Speech confirm with agreed=False is rejected; state remains removed
            rejected = bridge.ingest_confirmed_speech(
                event_id="E-MED-SP-NO",
                cls="medicine_box",
                slot_id="dining.table.top",
                agreed=False,
                recorded_at="2026-12-03T08:16:00",
                raw_utterance="我好像放在餐桌上了",
            )
            self.assertEqual(rejected, {"ingested": False, "reason": "not_confirmed"})
            self.assertEqual(engine.get_state(SCOPE, "medicine_box")["visibility"], "removed")
            ans_after_reject = bridge.query("medicine_box", knowledge_as_of="2026-12-03T08:17:00")
            self.assertFalse(
                any(c.get("location_id") == "dining.table.top" for c in ans_after_reject["claims"])
            )

            # Speech confirm with agreed=True records user_report at dining.table.top
            accepted = bridge.ingest_confirmed_speech(
                event_id="E-MED-SP-YES",
                cls="medicine_box",
                slot_id="dining.table.top",
                agreed=True,
                recorded_at="2026-12-03T08:18:00",
                occurred_at="2026-12-03T08:17:00",
                raw_utterance="是的，我把药盒放餐桌上了",
            )
            self.assertTrue(accepted["ingested"])
            ans_after_confirm = bridge.query("medicine_box", knowledge_as_of="2026-12-03T08:20:00")
            self.assertEqual(ans_after_confirm["answer_status"], "partial")
            reported_claims = [
                c for c in ans_after_confirm["claims"] if c["event_type"] == "reported"
            ]
            self.assertEqual(len(reported_claims), 1)
            self.assertEqual(reported_claims[0]["location_id"], "dining.table.top")

            # Subsequent visual placed confirmation at dining.table.top upgrades to supported
            bridge.ingest_visual(
                event_id="E-MED-VIS-CONFIRM",
                cls="medicine_box",
                action="placed",
                slot_id="dining.table.top",
                ts="2026-12-03T08:22:00",
                evidence_path="evidence/2026-12-03/med_table.jpg",
            )
            ans_confirmed = bridge.query("medicine_box", knowledge_as_of="2026-12-03T08:25:00")
            self.assertEqual(ans_confirmed["answer_status"], "supported")
            self.assertEqual(ans_confirmed["claims"][0]["location_id"], "dining.table.top")

    def test_4_live_http_server_asr_paraphrase_aliases_and_instance_id(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_path = str(Path(tmp) / "hmc_vertical.sqlite")
            with MemoryEngine(db_path) as writer_engine:
                bridge = HmcBridgeAdapter(writer_engine, SCOPE, allowed_slots=ALLOWED_SLOTS)
                bridge.ingest_visual(
                    event_id="E-K1",
                    cls="keys",
                    action="placed",
                    slot_id="entry.cabinet.top",
                    ts="2026-12-03T08:10:00",
                    instance_id=1,
                    evidence_path="evidence/2026-12-03/entry_01.jpg",
                )
                bridge.ingest_visual(
                    event_id="E-K2",
                    cls="keys",
                    action="placed",
                    slot_id="living.coffee.top",
                    ts="2026-12-03T08:15:00",
                    instance_id=2,
                    evidence_path="evidence/2026-12-03/living_02.jpg",
                )
                bridge.ingest_visual(
                    event_id="E-M1",
                    cls="medicine_box",
                    action="placed",
                    slot_id="dining.table.top",
                    ts="2026-12-03T08:20:00",
                    evidence_path="evidence/2026-12-03/med_table.jpg",
                )

            with self.running_http_server(db_path=db_path) as base_url:
                # 4a. ASR 1-char homophone/typo query -> medicine_box @ dining.table.top
                status, asr_med = self.http_json(
                    f"{base_url}/api/query",
                    method="POST",
                    body={
                        "scope": SCOPE,
                        "question": "我的要盒放哪了？",
                        "knowledge_as_of": "2026-12-03T09:00:00+08:00",
                        "include_resolution_meta": True,
                    },
                )
                self.assertEqual(status, 200)
                self.assertEqual(asr_med["answer_status"], "supported")
                self.assertEqual(asr_med["claims"][0]["object_id"], "medicine_box")
                self.assertEqual(asr_med["claims"][0]["location_id"], "dining.table.top")
                self.assertEqual(asr_med["resolution"]["match_mode"], "typo_fuzzy")

                # 4a-2. Variant "药合" also resolves cleanly to medicine_box @ dining.table.top
                status, asr_med_2 = self.http_json(
                    f"{base_url}/api/query",
                    method="POST",
                    body={
                        "scope": SCOPE,
                        "question": "我的药合放哪了？",
                        "knowledge_as_of": "2026-12-03T09:00:00+08:00",
                    },
                )
                self.assertEqual(status, 200)
                self.assertEqual(asr_med_2["answer_status"], "supported")
                self.assertEqual(asr_med_2["claims"][0]["object_id"], "medicine_box")
                self.assertEqual(asr_med_2["claims"][0]["location_id"], "dining.table.top")

                # 4b. ASR typo query with explicit instance_id=1 -> key @ entry.cabinet.top
                status, asr_key = self.http_json(
                    f"{base_url}/api/query",
                    method="POST",
                    body={
                        "scope": SCOPE,
                        "question": "我的车要匙在哪",
                        "instance_id": 1,
                        "knowledge_as_of": "2026-12-03T09:00:00+08:00",
                        "include_resolution_meta": True,
                    },
                )
                self.assertEqual(status, 200)
                self.assertEqual(asr_key["answer_status"], "supported")
                self.assertEqual(asr_key["claims"][0]["location_id"], "entry.cabinet.top")
                self.assertEqual(asr_key["resolution"]["match_mode"], "typo_fuzzy")

                # 4c. Elder colloquial paraphrase -> medicine_box @ dining.table.top
                status, para_med = self.http_json(
                    f"{base_url}/api/query",
                    method="POST",
                    body={
                        "scope": SCOPE,
                        "question": "每天按时吃的那盒白片子在哪",
                        "knowledge_as_of": "2026-12-03T09:00:00+08:00",
                        "include_resolution_meta": True,
                    },
                )
                self.assertEqual(status, 200)
                self.assertEqual(para_med["answer_status"], "supported")
                self.assertEqual(para_med["claims"][0]["object_id"], "medicine_box")
                self.assertEqual(para_med["claims"][0]["location_id"], "dining.table.top")
                self.assertEqual(para_med["resolution"]["match_mode"], "paraphrase")

                # 4d. Register household custom alias via POST /api/aliases
                status, added = self.http_json(
                    f"{base_url}/api/aliases",
                    method="POST",
                    body={
                        "action": "add",
                        "scope": SCOPE,
                        "alias": "红绳那串备用门钥",
                        "object_id": "house_key",
                    },
                )
                self.assertEqual(status, 200)
                self.assertTrue(added["ok"])
                self.assertEqual(added["object_id"], "key")

                # Verify GET /api/aliases exposes the newly registered alias
                qs = urlencode(SCOPE)
                status, listed = self.http_json(f"{base_url}/api/aliases?{qs}")
                self.assertEqual(status, 200)
                self.assertTrue(
                    any(
                        item["alias"] == "红绳那串备用门钥" and item["object_id"] == "key"
                        for item in listed["aliases"]
                    )
                )

                # Query custom alias with instance_id=2 -> living.coffee.top
                status, alias_ans = self.http_json(
                    f"{base_url}/api/query",
                    method="POST",
                    body={
                        "scope": SCOPE,
                        "question": "红绳那串备用门钥在哪？",
                        "instance_id": 2,
                        "knowledge_as_of": "2026-12-03T09:00:00+08:00",
                        "include_resolution_meta": True,
                    },
                )
                self.assertEqual(status, 200)
                self.assertEqual(alias_ans["answer_status"], "supported")
                self.assertEqual(alias_ans["claims"][0]["object_id"], "key")
                self.assertEqual(alias_ans["claims"][0]["instance_id"], 2)
                self.assertEqual(alias_ans["claims"][0]["location_id"], "living.coffee.top")
                self.assertEqual(alias_ans["resolution"]["match_mode"], "dynamic_alias")

    def test_5_clear_scope_and_stale_batch_error_guard(self) -> None:
        with MemoryEngine(":memory:") as engine:
            bridge = HmcBridgeAdapter(engine, SCOPE, allowed_slots=ALLOWED_SLOTS)
            epoch_before = bridge.get_clear_epoch()
            self.assertEqual(epoch_before, 0)

            bridge.ingest_visual(
                event_id="E-BEFORE-CLEAR",
                cls="keys",
                action="placed",
                slot_id="entry.cabinet.top",
                ts="2026-12-03T08:10:00",
                expected_epoch=epoch_before,
            )
            self.assertEqual(len(engine.audit_log(SCOPE)), 1)

            clear_info = bridge.clear_scope()
            self.assertEqual(clear_info["clear_epoch"], epoch_before + 1)
            self.assertEqual(clear_info["deleted_records"], 1)
            self.assertEqual(bridge.get_clear_epoch(), epoch_before + 1)
            self.assertEqual(engine.audit_log(SCOPE), [])
            self.assertEqual(bridge.evidence_metadata, {})

            # Late async batch carrying stale expected_epoch raises StaleBatchError & writes 0 rows
            with self.assertRaises(StaleBatchError):
                bridge.ingest_visual(
                    event_id="E-LATE-STALE",
                    cls="keys",
                    action="placed",
                    slot_id="living.coffee.top",
                    ts="2026-12-03T08:12:00",
                    expected_epoch=epoch_before,
                )
            self.assertEqual(engine.audit_log(SCOPE), [])
            self.assertNotIn("E-LATE-STALE", bridge.evidence_metadata)

            # Fresh batch carrying updated clear_epoch succeeds
            fresh = bridge.ingest_visual(
                event_id="E-FRESH-AFTER-CLEAR",
                cls="keys",
                action="placed",
                slot_id="living.coffee.top",
                ts="2026-12-03T08:30:00",
                expected_epoch=bridge.get_clear_epoch(),
            )
            self.assertTrue(fresh["ingested"])
            self.assertEqual(len(engine.audit_log(SCOPE)), 1)

    def test_6_preference_vs_physical_fact_strict_isolation(self) -> None:
        with MemoryEngine(":memory:") as engine:
            bridge = HmcBridgeAdapter(engine, SCOPE, allowed_slots=ALLOWED_SLOTS)
            bridge.ingest_visual(
                event_id="E-KEY-SPARE-FACT",
                cls="keys",
                action="placed",
                slot_id="living.coffee.top",
                ts="2026-12-03T08:15:00",
                instance_id=2,
                evidence_path="evidence/2026-12-03/living_02.jpg",
            )

            pref_adapter = Mem0PreferenceAdapter()
            pref_adapter.add_dialogue_turn(
                SCOPE,
                "平时叫我张叔，中午12点半到2点半我午休别打扰，钥匙平时习惯放在玄关柜上。",
                recorded_at="2026-12-03T08:20:00+08:00",
            )

            # Preference adapter serves personal preferences/reminders only
            pref_res = pref_adapter.query_preferences(SCOPE, "2026-12-03T13:00:00+08:00")
            pref_texts = [p["content"] for p in pref_res["active_preferences"]]
            self.assertTrue(any("张叔" in t for t in pref_texts))
            self.assertTrue(any("勿扰" in t for t in pref_texts))

            # Physical fact engine is completely untouched and still reports living.coffee.top
            fact_ans = bridge.query(
                "house_key",
                instance_id=2,
                knowledge_as_of="2026-12-03T13:00:00+08:00",
            )
            self.assertEqual(fact_ans["answer_status"], "supported")
            self.assertEqual(len(fact_ans["claims"]), 1)
            self.assertEqual(fact_ans["claims"][0]["location_id"], "living.coffee.top")
            self.assertEqual(fact_ans["claims"][0]["source_event_ids"], ["E-KEY-SPARE-FACT"])


if __name__ == "__main__":
    unittest.main()
