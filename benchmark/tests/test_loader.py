"""加载器与校验测试。"""

import unittest

from benchmark import loader


class TestLoader(unittest.TestCase):
    def test_valid_event_passes(self):
        rec = {
            "schema_version": "0.1", "scenario_id": "T1", "household_id": "H1",
            "user_id": "U1", "event_id": "E1", "object_id": "key", "location_id": "desk",
            "event_type": "first_seen", "source_type": "visual",
            "occurred_at": "2026-11-28T08:10:00+08:00",
            "recorded_at": "2026-11-28T08:10:00+08:00",
            "evidence_ref": "cam/1.jpg", "supersedes": None, "correction": None,
        }
        self.assertEqual(loader.validate_event(rec), [])

    def test_invalid_event_type_flagged(self):
        rec = {
            "schema_version": "0.1", "scenario_id": "T1", "household_id": "H1",
            "user_id": "U1", "event_id": "E1", "object_id": "key", "location_id": "desk",
            "event_type": "teleported", "source_type": "visual",
            "occurred_at": None, "recorded_at": "2026-11-28T08:10:00+08:00",
            "evidence_ref": None, "supersedes": None, "correction": None,
        }
        errs = loader.validate_event(rec)
        self.assertTrue(any("event_type" in e[2] for e in errs))

    def test_missing_required_field_flagged(self):
        rec = {"schema_version": "0.1", "event_id": "E1"}
        errs = loader.validate_event(rec)
        self.assertTrue(any("recorded_at" in e[2] for e in errs))


class TestLoaderMoreValidation(unittest.TestCase):
    """第二轮反例：坏类型必须转带行号校验错误，不得抛 TypeError/KeyError。"""

    def _tag(self, rec, line=7):
        rec["__line__"] = line
        rec["__path__"] = "f.jsonl"
        return rec

    def test_preference_status_list(self):
        rec = self._tag({
            "schema_version": "0.1", "scenario_id": "T", "household_id": "H", "user_id": "U",
            "profile_item_id": "P1", "content": "安静", "condition": {"time_after": "21:00"},
            "validity_start": "2026-11-28T00:00:00+08:00", "validity_end": None,
            "source": "user_explicit", "status": [], "supersedes": None,
            "recorded_at": "2026-11-28T10:00:00+08:00",
        })
        errs = loader.validate_preference(rec)
        self.assertTrue(any("status" in e[2] for e in errs))

    def test_query_intent_list(self):
        rec = self._tag({
            "query_id": "Q1", "scope": {"household_id": "H", "user_id": "U"},
            "intent": [], "object_id": "key", "event_time_range": None,
            "knowledge_as_of": "2026-11-28T09:00:00+08:00",
        })
        errs = loader.validate_query(rec)
        self.assertTrue(any("intent" in e[2] for e in errs))

    def test_range_junk_start(self):
        rec = self._tag({
            "query_id": "Q1", "scope": {"household_id": "H", "user_id": "U"},
            "intent": "locate", "object_id": "key",
            "event_time_range": {"start": "junk"},
            "knowledge_as_of": "2026-11-28T09:00:00+08:00",
        })
        errs = loader.validate_query(rec)
        self.assertTrue(any("event_time_range.start" in e[2] for e in errs))

    def test_corrected_missing_correction(self):
        rec = self._tag({
            "schema_version": "0.1", "scenario_id": "T", "household_id": "H", "user_id": "U",
            "event_id": "E1", "object_id": "key", "location_id": None,
            "event_type": "corrected", "source_type": "user_report",
            "occurred_at": None, "recorded_at": "2026-11-28T09:10:00+08:00",
            "evidence_ref": None, "supersedes": "E0", "correction": None,
        })
        errs = loader.validate_event(rec)
        self.assertTrue(any("correction" in e[2] for e in errs))

    def test_answers_status_list_and_claims_null(self):
        answers = {
            "Q1": {"answer_status": [], "claims": None, "unknowns": [], "forbidden_assertions": []},
        }
        queries = [{
            "query_id": "Q1", "scope": {"household_id": "H", "user_id": "U"},
            "intent": "locate", "object_id": "key", "event_time_range": None,
            "knowledge_as_of": "2026-11-28T09:00:00+08:00", "__line__": 1, "__path__": "q.jsonl",
        }]
        errs = loader.validate_dataset([], [], queries, answers, [])
        self.assertTrue(any("answer_status" in e[2] for e in errs))
        self.assertTrue(any("claims" in e[2] for e in errs))

    def test_claim_type_error(self):
        answers = {"Q1": {"answer_status": "supported", "claims": ["not-a-dict"],
                          "unknowns": [], "forbidden_assertions": []}}
        queries = [{
            "query_id": "Q1", "scope": {"household_id": "H", "user_id": "U"},
            "intent": "locate", "object_id": "key", "event_time_range": None,
            "knowledge_as_of": "2026-11-28T09:00:00+08:00", "__line__": 1, "__path__": "q.jsonl",
        }]
        errs = loader.validate_dataset([], [], queries, answers, [])
        self.assertTrue(any("claim" in e[2] for e in errs))

    def test_operation_missing_fields(self):
        errs = loader.validate_operation(
            {"op": "forget", "scope": {"household_id": "H", "user_id": "U"},
             "selector": {"object_id": "key"}, "applied_before": []}, 0)
        self.assertTrue(any("applied_before" in e[2] for e in errs))
        self.assertTrue(any("effective_at" in e[2] for e in errs))

    def test_duplicate_query_id(self):
        queries = [
            {"query_id": "Q1", "scope": {"household_id": "H", "user_id": "U"},
             "intent": "locate", "object_id": "key", "event_time_range": None,
             "knowledge_as_of": "2026-11-28T09:00:00+08:00", "__line__": 1, "__path__": "a.jsonl"},
            {"query_id": "Q1", "scope": {"household_id": "H", "user_id": "U"},
             "intent": "locate", "object_id": "key", "event_time_range": None,
             "knowledge_as_of": "2026-11-28T09:00:00+08:00", "__line__": 2, "__path__": "b.jsonl"},
        ]
        answers = {"Q1": {"answer_status": "supported", "claims": [],
                          "unknowns": [], "forbidden_assertions": []}}
        errs = loader.validate_dataset([], [], queries, answers, [])
        self.assertTrue(any("重复 query_id" in e[2] for e in errs))


if __name__ == "__main__":
    unittest.main()
