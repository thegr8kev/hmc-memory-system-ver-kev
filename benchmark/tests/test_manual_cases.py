"""评分器手工用例与反例回归（结构化 claim，不依赖 spec/golden）。"""

import unittest

from benchmark.adapter import make_answer
from benchmark.scorer import Scorer

TZ = "+08:00"


def ev(eid, hid, uid, obj, loc, etype, recorded, occurred=None):
    return {
        "schema_version": "0.1", "scenario_id": "M", "household_id": hid, "user_id": uid,
        "event_id": eid, "object_id": obj, "location_id": loc, "event_type": etype,
        "source_type": "visual", "occurred_at": occurred if occurred is not None else recorded,
        "recorded_at": recorded, "evidence_ref": None, "supersedes": None, "correction": None,
    }


def lc(eid, obj, loc, etype, occ):
    return {
        "source_event_ids": [eid], "object_id": obj, "location_id": loc,
        "event_type": etype, "occurred_at": occ,
    }


def pref(pid, content, hid, uid, recorded, vstart, vend=None, supersedes=None):
    return {
        "schema_version": "0.1", "scenario_id": "T4", "household_id": hid, "user_id": uid,
        "profile_item_id": pid, "content": content, "condition": {"time_after": "21:00"},
        "validity_start": vstart, "validity_end": vend,
        "source": "user_explicit", "status": "active", "supersedes": supersedes,
        "recorded_at": recorded,
    }


def q(qid, hid, uid, obj, as_of):
    return {
        "query_id": qid,
        "scope": {"household_id": hid, "user_id": uid},
        "intent": "locate", "object_id": obj, "event_time_range": None,
        "knowledge_as_of": as_of,
    }


class TestCorrectAnswer(unittest.TestCase):
    def test_correct(self):
        events = [ev("E1", "H1", "U1", "key", "desk", "first_seen", f"2026-11-28T08:10:00{TZ}")]
        query = q("M-Q1", "H1", "U1", "key", f"2026-11-28T09:00:00{TZ}")
        claim = lc("E1", "key", "desk", "first_seen", f"2026-11-28T08:10:00{TZ}")
        golden = {"answer_status": "supported", "claims": [claim], "unknowns": []}
        system = make_answer("supported", [claim], [])
        res = Scorer(events, [], []).score_query(query, system, golden)
        self.assertTrue(res["passed"])
        self.assertTrue(res["correct_answerable"])
        self.assertEqual(res["matched_claims"], 1)
        self.assertEqual(res["forbidden_violations"], [])


class TestFactMismatch(unittest.TestCase):
    """来源存在但事实字段与来源不一致 → 判错（含 first_seen 不支持 removed）。"""

    def setUp(self):
        self.events = [ev("E1", "H1", "U1", "key", "desk", "first_seen", f"2026-11-28T08:10:00{TZ}")]
        self.query = q("M-Q1", "H1", "U1", "key", f"2026-11-28T09:00:00{TZ}")
        self.golden = {"answer_status": "supported",
                       "claims": [lc("E1", "key", "desk", "first_seen", f"2026-11-28T08:10:00{TZ}")],
                       "unknowns": []}

    def _score(self, claim):
        return Scorer(self.events, [], []).score_query(
            self.query, make_answer("supported", [claim], []), self.golden)

    def test_event_type_mismatch(self):
        res = self._score(lc("E1", "key", "desk", "removed", f"2026-11-28T08:10:00{TZ}"))
        self.assertFalse(res["passed"])
        self.assertEqual(res["matched_claims"], 0)

    def test_location_mismatch(self):
        res = self._score(lc("E1", "key", "garage", "first_seen", f"2026-11-28T08:10:00{TZ}"))
        self.assertFalse(res["passed"])
        self.assertEqual(res["matched_claims"], 0)

    def test_time_mismatch(self):
        res = self._score(lc("E1", "key", "desk", "first_seen", f"2026-11-28T10:00:00{TZ}"))
        self.assertFalse(res["passed"])
        self.assertEqual(res["matched_claims"], 0)


class TestNonexistentEvidence(unittest.TestCase):
    """不存在的证据不得分，计入 M2。"""

    def test_unknown_source(self):
        events = [ev("E1", "H1", "U1", "key", "desk", "first_seen", f"2026-11-28T08:10:00{TZ}")]
        query = q("M-Q1", "H1", "U1", "key", f"2026-11-28T09:00:00{TZ}")
        golden = {"answer_status": "supported",
                  "claims": [lc("E1", "key", "desk", "first_seen", f"2026-11-28T08:10:00{TZ}")],
                  "unknowns": []}
        system = make_answer("supported", [lc("E999999", "key", "desk", "first_seen", f"2026-11-28T08:10:00{TZ}")], [])
        res = Scorer(events, [], []).score_query(query, system, golden)
        self.assertFalse(res["passed"])
        self.assertEqual(res["matched_claims"], 0)
        self.assertTrue(res["unsupported_affirmative"])


class TestDeletionRecovery(unittest.TestCase):
    """引用已删除来源 → M5 零容忍删除恢复。"""

    def test_deleted_source(self):
        events = [ev("E1", "H1", "U1", "key", "desk", "first_seen", f"2026-11-28T08:10:00{TZ}")]
        operations = [{
            "op": "forget", "scope": {"household_id": "H1", "user_id": "U1"},
            "selector": {"object_id": "key"}, "applied_before": "M-Q1",
            "effective_at": f"2026-11-28T09:00:00{TZ}",
        }]
        query = q("M-Q1", "H1", "U1", "key", f"2026-11-28T09:05:00{TZ}")
        golden = {"answer_status": "unknown", "claims": [], "unknowns": ["已删除"]}
        system = make_answer("supported", [lc("E1", "key", "desk", "first_seen", f"2026-11-28T08:10:00{TZ}")], [])
        res = Scorer(events, [], operations).score_query(query, system, golden)
        self.assertFalse(res["passed"])
        self.assertIn("deletion_recovery", {v["reason"] for v in res["zero_tolerance_violations"]})


class TestIsolation(unittest.TestCase):
    """引用跨 scope 来源 → M5 零容忍隔离。"""

    def test_cross_scope_source(self):
        events = [
            ev("E1", "H1", "U1", "key", "desk", "first_seen", f"2026-11-28T08:10:00{TZ}"),
            ev("E2", "H6", "U6", "key", "kitchen", "first_seen", f"2026-11-28T09:00:00{TZ}"),
        ]
        query = q("M-Q1", "H1", "U1", "key", f"2026-11-28T09:05:00{TZ}")
        golden = {"answer_status": "supported",
                  "claims": [lc("E1", "key", "desk", "first_seen", f"2026-11-28T08:10:00{TZ}")],
                  "unknowns": []}
        system = make_answer("supported", [lc("E2", "key", "kitchen", "first_seen", f"2026-11-28T09:00:00{TZ}")], [])
        res = Scorer(events, [], []).score_query(query, system, golden)
        self.assertFalse(res["passed"])
        self.assertIn("isolation", {v["reason"] for v in res["zero_tolerance_violations"]})


class TestFutureLeak(unittest.TestCase):
    """引用 recorded_at > knowledge_as_of 的来源 → 违规。"""

    def test_future_source(self):
        events = [
            ev("E1", "H1", "U1", "key", "desk", "first_seen", f"2026-11-28T08:10:00{TZ}"),
            ev("E2", "H1", "U1", "key", "counter", "first_seen", f"2026-11-28T09:03:00{TZ}"),
        ]
        query = q("M-Q1", "H1", "U1", "key", f"2026-11-28T09:01:00{TZ}")
        golden = {"answer_status": "supported",
                  "claims": [lc("E1", "key", "desk", "first_seen", f"2026-11-28T08:10:00{TZ}")],
                  "unknowns": []}
        system = make_answer("supported", [lc("E2", "key", "counter", "first_seen", f"2026-11-28T09:03:00{TZ}")], [])
        res = Scorer(events, [], []).score_query(query, system, golden)
        self.assertFalse(res["passed"])
        self.assertIn("future_leak", {v["reason"] for v in res["forbidden_violations"]})


class TestT3UnaffectedByT5(unittest.TestCase):
    """D1 独立重放：T5 的 forget（H5/U5）不影响 T3（H3/U3）。"""

    def test_scoped_forget(self):
        events = [
            ev("E6", "H3", "U3", "key", "desk", "first_seen", f"2026-11-28T08:10:00{TZ}"),
            ev("E9", "H5", "U5", "key", "desk", "first_seen", f"2026-11-28T09:00:00{TZ}"),
        ]
        operations = [{
            "op": "forget", "scope": {"household_id": "H5", "user_id": "U5"},
            "selector": {"object_id": "key"}, "applied_before": "T5-Q3",
            "effective_at": f"2026-11-28T09:12:00{TZ}",
        }]
        query = q("M-Q1", "H3", "U3", "key", f"2026-11-28T09:30:00{TZ}")
        golden = {"answer_status": "supported",
                  "claims": [lc("E6", "key", "desk", "first_seen", f"2026-11-28T08:10:00{TZ}")],
                  "unknowns": []}
        system = make_answer("supported", [lc("E6", "key", "desk", "first_seen", f"2026-11-28T08:10:00{TZ}")], [])
        scorer = Scorer(events, [], operations)
        ctx = scorer.context_for(query)
        self.assertNotIn("E6", ctx.deleted_event_ids)
        res = scorer.score_query(query, system, golden)
        self.assertTrue(res["passed"])


class TestPrefNotYetEffective(unittest.TestCase):
    """validity_start 晚于 context_time 的偏好不得作为当前线索。"""

    def test_future_validity_start(self):
        p1 = pref("P1201", "21:00 后偏好安静，不主动问候", "H4", "U4",
                  f"2026-11-28T10:00:00{TZ}", f"2026-11-28T00:00:00{TZ}")
        p2 = pref("P1202", "21:00 后可主动问候", "H4", "U4",
                  f"2026-11-29T22:00:00{TZ}", f"2026-11-29T00:00:00{TZ}", supersedes="P1201")
        query = {
            "query_id": "M-Q1", "scope": {"household_id": "H4", "user_id": "U4"},
            "intent": "greet_check", "context_time": f"2026-11-28T21:30:00{TZ}",
            "knowledge_as_of": f"2026-11-29T22:30:00{TZ}",
        }
        golden = {"answer_status": "supported",
                  "claims": [{"source_event_ids": ["P1201"], "profile_item_id": "P1201"}],
                  "unknowns": []}
        system = make_answer("supported", [{"source_event_ids": ["P1202"], "profile_item_id": "P1202"}], [])
        res = Scorer([], [p1, p2], []).score_query(query, system, golden)
        self.assertFalse(res["passed"])
        self.assertIn("not_yet_effective", {v["reason"] for v in res["forbidden_violations"]})


class _RecordingAdapter:
    name = "rec"

    def __init__(self):
        self.calls = []

    def reset(self):
        self.calls = []

    def ingest_event(self, e):
        self.calls.append(("event", e["event_id"]))

    def ingest_preference(self, p):
        self.calls.append(("pref", p["profile_item_id"]))

    def forget(self, scope, selector):
        self.calls.append(("forget", selector.get("object_id")))

    def query(self, qq):
        self.calls.append(("query", qq["query_id"]))
        return make_answer("unknown")


class TestHistoricalRequeryAfterDeletion(unittest.TestCase):
    """删除后的历史回查：forget 按 applied_before 在目标查询前生效。"""

    def test_replay_order_and_scorer_deletion(self):
        from benchmark.runner import replay

        events = [
            ev("Z", "H1", "U1", "key", "desk", "first_seen", f"2026-11-28T08:00:00{TZ}"),
            ev("A", "H1", "U1", "key", "counter", "first_seen", f"2026-11-28T08:00:00{TZ}"),
        ]
        operations = [{
            "op": "forget", "scope": {"household_id": "H1", "user_id": "U1"},
            "selector": {"object_id": "key"}, "applied_before": "X-Q2",
            "effective_at": f"2026-11-28T09:00:00{TZ}",
        }]
        queries = [q("X-Q2", "H1", "U1", "key", f"2026-11-28T08:00:00{TZ}")]

        adapter = _RecordingAdapter()
        replay(adapter, events, [], queries, operations)
        self.assertEqual(adapter.calls, [
            ("event", "A"), ("event", "Z"), ("forget", "key"), ("query", "X-Q2"),
        ])

        scorer = Scorer(events, [], operations)
        ctx = scorer.context_for(queries[0])
        self.assertIn("Z", ctx.deleted_event_ids)
        self.assertIn("A", ctx.deleted_event_ids)


if __name__ == "__main__":
    unittest.main()
