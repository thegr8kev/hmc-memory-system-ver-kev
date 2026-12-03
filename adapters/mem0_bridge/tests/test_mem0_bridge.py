"""Unit tests for the personal preference comparison & Mem0 bridge package."""

from __future__ import annotations

import unittest

from adapters.mem0_bridge import (
    Mem0PreferenceAdapter,
    NoLongTermPreferenceStore,
    StructuredA1PreferenceStore,
    extract_preferences_from_utterance,
    format_markdown_table,
    run_preference_benchmark,
)
from memory_engine import MemoryEngine


class MockMem0Client:
    """In-memory mock matching the mem0ai add/search/delete_all protocol."""

    def __init__(self):
        self.calls: list[tuple[str, str]] = []
        self.storage: dict[str, list[dict]] = {}

    def add(self, messages, *, user_id, metadata=None):
        self.calls.append(("add", user_id))
        text = (
            messages
            if isinstance(messages, str)
            else " ".join(m.get("content", "") for m in messages)
        )
        entry = {
            "id": f"mock-{len(self.storage.get(user_id, [])) + 1}",
            "memory": text,
            "metadata": dict(metadata or {}),
        }
        self.storage.setdefault(user_id, []).append(entry)
        return {"results": [entry]}

    def search(self, query, *, user_id, limit=20):
        self.calls.append(("search", user_id))
        return {"results": list(self.storage.get(user_id, []))[:limit]}

    def delete_all(self, *, user_id):
        self.calls.append(("delete_all", user_id))
        removed = self.storage.pop(user_id, [])
        return {"deleted_count": len(removed)}


class TestMem0BridgeStores(unittest.TestCase):
    def test_b0_no_long_term_preference_store_always_returns_unknown(self):
        store = NoLongTermPreferenceStore()
        scope = {"household_id": "H1", "user_id": "U1"}
        self.assertEqual(
            store.add_dialogue_turn(scope, "叫我张叔", recorded_at="2026-12-03T08:00:00+08:00"),
            [],
        )
        res = store.query_preferences(scope, "2026-12-03T09:00:00+08:00")
        self.assertEqual(res["store"], "B0-Pref")
        self.assertEqual(res["answer_status"], "unknown")
        self.assertEqual(res["active_preferences"], [])

    def test_extractor_recognizes_address_quiet_topic_and_temp_mood(self):
        items = extract_preferences_from_utterance(
            "以后叫我张叔，中午12点半到2点半午休别打扰，我喜欢听戏曲，今天不想聊。",
            recorded_at="2026-12-03T10:00:00+08:00",
        )
        categories = {item["category"] for item in items}
        self.assertEqual(
            categories,
            {"address_form", "quiet_hours", "topic_interest", "temporary_mood"},
        )
        mood = next(i for i in items if i["category"] == "temporary_mood")
        self.assertTrue(mood["temporary"])
        self.assertEqual(mood["validity_end"], "2026-12-03T23:59:59+08:00")
        self.assertEqual(mood["condition"], {"date": "2026-12-03"})

    def test_b1_structured_a1_store_supersedes_address_and_respects_quiet_window(self):
        store = StructuredA1PreferenceStore()
        try:
            scope = {"household_id": "H1", "user_id": "U1"}
            store.add_dialogue_turn(scope, "叫我老张", recorded_at="2026-12-01T08:00:00+08:00")
            store.add_dialogue_turn(scope, "以后叫我张叔", recorded_at="2026-12-02T08:00:00+08:00")
            store.add_dialogue_turn(
                scope,
                "中午12点半到2点半午休别打扰",
                recorded_at="2026-12-02T08:05:00+08:00",
            )

            nap = store.query_preferences(scope, "2026-12-03T13:00:00+08:00")
            nap_texts = [p["content"] for p in nap["active_preferences"]]
            self.assertTrue(any("张叔" in t for t in nap_texts))
            self.assertFalse(any("老张" in t for t in nap_texts))
            self.assertTrue(any("勿扰" in t for t in nap_texts))

            afternoon = store.query_preferences(scope, "2026-12-03T16:00:00+08:00")
            aft_texts = [p["content"] for p in afternoon["active_preferences"]]
            self.assertTrue(any("张叔" in t for t in aft_texts))
            self.assertFalse(any("勿扰" in t for t in aft_texts))
        finally:
            store.close()

    def test_temporary_mood_does_not_solidify_overnight_in_b1_and_b2(self):
        for store in (StructuredA1PreferenceStore(), Mem0PreferenceAdapter()):
            scope = {"household_id": "H-MOOD", "user_id": "U-1"}
            store.add_dialogue_turn(scope, "平时喜欢听京剧", recorded_at="2026-12-02T09:00:00+08:00")
            store.add_dialogue_turn(scope, "今天不想聊", recorded_at="2026-12-03T14:00:00+08:00")

            same_day = store.query_preferences(scope, "2026-12-03T15:00:00+08:00")
            self.assertTrue(
                any(p["category"] == "temporary_mood" for p in same_day["active_preferences"]),
                f"{store.name} should reflect temporary mood on the same day",
            )

            next_day = store.query_preferences(scope, "2026-12-04T09:00:00+08:00")
            self.assertFalse(
                any(p["category"] == "temporary_mood" for p in next_day["active_preferences"]),
                f"{store.name} must not solidify temporary mood overnight",
            )
            self.assertTrue(
                any("京剧" in p["content"] for p in next_day["active_preferences"]),
                f"{store.name} should retain long-term topic interest next day",
            )
            if isinstance(store, StructuredA1PreferenceStore):
                store.close()

    def test_forget_user_clears_backend_and_cache_with_zero_residue(self):
        for store in (StructuredA1PreferenceStore(), Mem0PreferenceAdapter()):
            scope = {"household_id": "H-DEL", "user_id": "U-1"}
            store.add_dialogue_turn(scope, "叫我王阿姨，我喜欢养花", recorded_at="2026-12-01T08:00:00+08:00")
            before = store.query_preferences(scope, "2026-12-03T10:00:00+08:00")
            self.assertEqual(before["answer_status"], "supported")

            del_res = store.forget_user(scope)
            self.assertGreaterEqual(del_res["deleted_count"], 1)

            after = store.query_preferences(scope, "2026-12-03T10:00:00+08:00")
            self.assertEqual(after["answer_status"], "unknown")
            self.assertEqual(after["active_preferences"], [])
            if isinstance(store, StructuredA1PreferenceStore):
                store.close()

    def test_cross_household_isolation_same_user_id(self):
        for store in (StructuredA1PreferenceStore(), Mem0PreferenceAdapter()):
            scope_a = {"household_id": "H-A", "user_id": "U-1"}
            scope_b = {"household_id": "H-B", "user_id": "U-1"}
            store.add_dialogue_turn(scope_a, "叫我李大爷", recorded_at="2026-12-01T08:00:00+08:00")

            res_a = store.query_preferences(scope_a, "2026-12-03T10:00:00+08:00")
            res_b = store.query_preferences(scope_b, "2026-12-03T10:00:00+08:00")
            self.assertEqual(res_a["answer_status"], "supported")
            self.assertEqual(res_b["answer_status"], "unknown")
            self.assertEqual(res_b["active_preferences"], [])
            if isinstance(store, StructuredA1PreferenceStore):
                store.close()

    def test_mock_mem0_client_add_search_delete_all_protocol(self):
        mock = MockMem0Client()
        adapter = Mem0PreferenceAdapter(mem0_client=mock)
        self.assertEqual(adapter.mode, "external_client")

        scope = {"household_id": "H-MOCK", "user_id": "U-9"}
        adapter.add_dialogue_turn(
            scope,
            "叫我陈叔，今天不想聊。",
            recorded_at="2026-12-03T10:00:00+08:00",
        )
        same_day = adapter.query_preferences(scope, "2026-12-03T11:00:00+08:00")
        self.assertTrue(any("陈叔" in p["content"] for p in same_day["active_preferences"]))
        self.assertTrue(any(p["category"] == "temporary_mood" for p in same_day["active_preferences"]))

        next_day = adapter.query_preferences(scope, "2026-12-04T09:00:00+08:00")
        self.assertFalse(any(p["category"] == "temporary_mood" for p in next_day["active_preferences"]))

        adapter.forget_user(scope)
        after_forget = adapter.query_preferences(scope, "2026-12-04T10:00:00+08:00")
        self.assertEqual(after_forget["active_preferences"], [])

        call_names = [name for name, _ in mock.calls]
        self.assertIn("add", call_names)
        self.assertIn("search", call_names)
        self.assertIn("delete_all", call_names)
        self.assertTrue(all(uid == "H-MOCK::U-9" for _, uid in mock.calls))

    def test_preferences_never_pollute_object_location_facts(self):
        engine = MemoryEngine(":memory:")
        try:
            scope = {"household_id": "H-FACT", "user_id": "U-1"}
            engine.ingest(
                scope,
                {
                    "schema_version": "0.1",
                    "scenario_id": "FACT-BOUNDARY",
                    "household_id": "H-FACT",
                    "user_id": "U-1",
                    "event_id": "E1",
                    "event_type": "placed",
                    "source_type": "visual",
                    "object_id": "key",
                    "location_id": "entry.cabinet.top",
                    "occurred_at": "2026-12-03T08:00:00+08:00",
                    "recorded_at": "2026-12-03T08:00:00+08:00",
                    "evidence_ref": "evidence/key.jpg",
                    "supersedes": None,
                    "correction": None,
                },
            )
            before = engine.query(
                scope,
                {"intent": "locate", "object_id": "key", "knowledge_as_of": "2026-12-03T12:00:00+08:00"},
            )
            pref_store = StructuredA1PreferenceStore(engine=engine)
            pref_store.add_dialogue_turn(
                scope,
                "叫我张叔，今天不想聊，中午12点半到2点半午休别打扰。",
                recorded_at="2026-12-03T09:00:00+08:00",
            )
            after = engine.query(
                scope,
                {"intent": "locate", "object_id": "key", "knowledge_as_of": "2026-12-03T12:00:00+08:00"},
            )
            self.assertEqual(before["answer_status"], after["answer_status"])
            self.assertEqual(before["claims"], after["claims"])
            self.assertEqual(before["unknowns"], after["unknowns"])
        finally:
            engine.close()

    def test_b2_local_backend_respects_knowledge_as_of_cutoff(self):
        adapter = Mem0PreferenceAdapter()
        scope = {"household_id": "H-TIME", "user_id": "U-1"}
        adapter.add_dialogue_turn(scope, "叫我周阿姨", recorded_at="2026-12-03T12:00:00+08:00")
        early = adapter.query_preferences(
            scope,
            context_time="2026-12-03T12:30:00+08:00",
            knowledge_as_of="2026-12-03T11:00:00+08:00",
        )
        self.assertEqual(early["active_preferences"], [])

    def test_upsert_preference_structured_item_works_for_b1_and_b2(self):
        item = {
            "profile_item_id": "P-MANUAL-1",
            "category": "address_form",
            "content": "称呼偏好：叫我刘老师",
            "recorded_at": "2026-12-03T08:00:00+08:00",
            "validity_start": "2026-12-03T08:00:00+08:00",
            "validity_end": None,
            "condition": {},
        }
        for store in (StructuredA1PreferenceStore(), Mem0PreferenceAdapter()):
            scope = {"household_id": "H-UP", "user_id": "U-1"}
            store.upsert_preference(scope, item)
            res = store.query_preferences(scope, "2026-12-03T09:00:00+08:00")
            self.assertEqual(res["answer_status"], "supported")
            self.assertTrue(any("刘老师" in p["content"] for p in res["active_preferences"]))
            if isinstance(store, StructuredA1PreferenceStore):
                store.close()

    def test_benchmark_runner_and_markdown_table(self):
        report = run_preference_benchmark()
        by_store = {row["store"]: row for row in report["results"]}
        self.assertEqual(set(by_store.keys()), {"B0-Pref", "B1-Pref", "B2-Pref"})
        self.assertEqual(by_store["B1-Pref"]["passed"], by_store["B1-Pref"]["total"])
        self.assertEqual(by_store["B2-Pref"]["passed"], by_store["B2-Pref"]["total"])
        self.assertLess(by_store["B0-Pref"]["passed"], by_store["B1-Pref"]["passed"])
        table = format_markdown_table(report)
        self.assertIn("B0-Pref", table)
        self.assertIn("B1-Pref", table)
        self.assertIn("B2-Pref", table)


if __name__ == "__main__":
    unittest.main()
