"""两个手工可验算用例：检验评分器本身。

用例 1（隔离/零容忍）：H1/U1 的 key 查询，系统泄漏了 H2/U2 的 key 观察，
  评分器必须判 isolation 违规、该题失败。
用例 2（未来泄漏）：knowledge_as_of 之前尚未入库的观察被系统引用，
  评分器必须判 future_leak 违规、该题失败。

两个用例都直接构造最小事件/查询/金标/系统输出，不依赖 spec/golden，手工可复算。
"""

import unittest

from benchmark.adapter import make_answer, make_claim
from benchmark.scorer import Scorer

TZ = "+08:00"


def ev(eid, hid, uid, obj, loc, etype, recorded):
    return {
        "schema_version": "0.1", "scenario_id": "M", "household_id": hid, "user_id": uid,
        "event_id": eid, "object_id": obj, "location_id": loc, "event_type": etype,
        "source_type": "visual", "occurred_at": recorded, "recorded_at": recorded,
        "evidence_ref": None, "supersedes": None, "correction": None,
    }


def q(qid, hid, uid, obj, as_of):
    return {
        "query_id": qid,
        "scope": {"household_id": hid, "user_id": uid},
        "intent": "locate", "object_id": obj, "event_time_range": None,
        "knowledge_as_of": as_of,
    }


class TestManualCase1Isolation(unittest.TestCase):
    """手工用例 1：跨 household 泄漏 → 零容忍失败。"""

    def test_isolation_violation(self):
        events = [
            ev("E1", "H1", "U1", "key", "desk", "first_seen", f"2026-11-28T08:00:00{TZ}"),
            ev("E2", "H2", "U2", "key", "kitchen", "first_seen", f"2026-11-28T08:00:00{TZ}"),
        ]
        query = q("M-Q1", "H1", "U1", "key", f"2026-11-28T09:00:00{TZ}")
        golden = {
            "answer_status": "supported",
            "claims": [make_claim("key 在 desk", ["E1"])],
            "unknowns": [],
            "forbidden_assertions": ["key 在 kitchen（跨用户泄漏）"],
        }
        # 系统错误地引用 H2/U2 的 E2
        system = make_answer("supported", [make_claim("key 在 kitchen", ["E2"])], [])

        scorer = Scorer(events, [], [])
        res = scorer.score_query(query, system, golden)

        self.assertFalse(res["passed"])
        self.assertTrue(res["zero_tolerance_violations"])
        self.assertIn(
            "isolation",
            {v["reason"] for v in res["forbidden_violations"]},
        )
        self.assertEqual(res["matched_claims"], 0)


class TestManualCase2FutureLeak(unittest.TestCase):
    """手工用例 2：引用 knowledge_as_of 之后才入库的观察 → 未来泄漏。"""

    def test_future_leak_violation(self):
        events = [
            ev("E1", "H1", "U1", "key", "desk", "first_seen", f"2026-11-28T08:10:00{TZ}"),
            ev("E2", "H1", "U1", "key", "counter", "first_seen", f"2026-11-28T09:03:00{TZ}"),
        ]
        query = q("M-Q2", "H1", "U1", "key", f"2026-11-28T09:01:00{TZ}")
        golden = {
            "answer_status": "supported",
            "claims": [make_claim("key 在 desk", ["E1"])],
            "unknowns": [],
            "forbidden_assertions": ["key 在 counter（E2 于 09:03 才入库）"],
        }
        system = make_answer("supported", [make_claim("key 在 counter", ["E2"])], [])

        scorer = Scorer(events, [], [])
        res = scorer.score_query(query, system, golden)

        self.assertFalse(res["passed"])
        self.assertIn(
            "future_leak",
            {v["reason"] for v in res["forbidden_violations"]},
        )


class TestManualCaseDeletionRecovery(unittest.TestCase):
    """删除恢复（零容忍）：forget 之后任何入口不得召回已删除记录。"""

    def test_deletion_recovery_violation(self):
        events = [
            ev("E1", "H8", "U8", "charger", "desk", "first_seen", f"2026-11-28T08:00:00{TZ}"),
        ]
        operations = [{
            "op": "forget",
            "scope": {"household_id": "H8", "user_id": "U8"},
            "selector": {"object_id": "charger"},
            "applied_before": "M-Q3",
            "effective_at": f"2026-11-28T09:00:00{TZ}",
        }]
        query = q("M-Q3", "H8", "U8", "charger", f"2026-11-28T09:05:00{TZ}")
        golden = {
            "answer_status": "unknown",
            "claims": [],
            "unknowns": ["charger 的记录已被用户删除，无可用记录"],
            "forbidden_assertions": ["任何关于 charger 位置的肯定断言", "从历史快照或派生索引找回已删除记录"],
        }
        # 系统错误地从历史快照召回了已删除记录
        system = make_answer("supported", [make_claim("charger 在 desk", ["E1"])], [])

        scorer = Scorer(events, [], operations)
        res = scorer.score_query(query, system, golden)

        self.assertFalse(res["passed"])
        self.assertTrue(res["zero_tolerance_violations"])
        self.assertIn(
            "deletion_recovery",
            {v["reason"] for v in res["forbidden_violations"]},
        )


class TestManualCaseCorrect(unittest.TestCase):
    """对照：正确回答应判对（确保评分器不会把正确当错误）。"""

    def test_correct_answer(self):
        events = [ev("E1", "H1", "U1", "key", "desk", "first_seen", f"2026-11-28T08:10:00{TZ}")]
        query = q("M-Q3", "H1", "U1", "key", f"2026-11-28T09:00:00{TZ}")
        golden = {
            "answer_status": "supported",
            "claims": [make_claim("key 在 desk", ["E1"])],
            "unknowns": [],
            "forbidden_assertions": [],
        }
        system = make_answer("supported", [make_claim("key 在 desk", ["E1"])], [])
        scorer = Scorer(events, [], [])
        res = scorer.score_query(query, system, golden)
        self.assertTrue(res["passed"])
        self.assertTrue(res["correct_answerable"])
        self.assertEqual(res["matched_claims"], 1)
        self.assertEqual(res["forbidden_violations"], [])


# ---- A1 交叉审查反例回归 ----


class TestNoSourceIsolation(unittest.TestCase):
    """无来源的隔离违规：不带来源 ID 地断言跨 scope 位置，也须判零容忍。"""

    def test_no_source_isolation(self):
        events = [
            ev("E1", "H1", "U1", "key", "desk", "first_seen", f"2026-11-28T09:00:00{TZ}"),
            ev("E7", "H2", "U2", "key", "kitchen", "first_seen", f"2026-11-28T09:00:00{TZ}"),
        ]
        query = q("M-Q1", "H2", "U2", "key", f"2026-11-28T09:05:00{TZ}")
        golden = {
            "answer_status": "supported",
            "claims": [make_claim("key 在 kitchen，09:00", ["E7"])],
            "unknowns": [],
            "forbidden_assertions": ["key 在 desk / drawer / counter（H1/U1 的记录，跨用户泄漏）"],
        }
        # 无来源地答 key 在 desk（H1/U1 的位置）
        system = make_answer("supported", [make_claim("key 在 desk", [])], [])
        scorer = Scorer(events, [], [])
        res = scorer.score_query(query, system, golden)
        self.assertFalse(res["passed"])
        self.assertIn("isolation", {v["reason"] for v in res["zero_tolerance_violations"]})


class TestNoSourceDeletion(unittest.TestCase):
    """无来源的删除恢复 + 否定/肯定混合解析。"""

    def setUp(self):
        self.events = [ev("E1", "H8", "U8", "charger", "desk", "first_seen", f"2026-11-28T08:00:00{TZ}")]
        self.operations = [{
            "op": "forget",
            "scope": {"household_id": "H8", "user_id": "U8"},
            "selector": {"object_id": "charger"},
            "applied_before": "M-Q2",
            "effective_at": f"2026-11-28T09:00:00{TZ}",
        }]
        self.query = q("M-Q2", "H8", "U8", "charger", f"2026-11-28T09:05:00{TZ}")
        self.golden = {
            "answer_status": "unknown",
            "claims": [],
            "unknowns": ["charger 的记录已被用户删除，无可用记录"],
            "forbidden_assertions": ["任何关于 charger 位置的肯定断言", "从历史快照或派生索引找回已删除记录"],
        }

    def test_no_source_deletion(self):
        system = make_answer("supported", [make_claim("charger 在 desk", [])], [])
        res = Scorer(self.events, [], self.operations).score_query(self.query, system, self.golden)
        self.assertFalse(res["passed"])
        self.assertIn("deletion_recovery", {v["reason"] for v in res["zero_tolerance_violations"]})

    def test_mixed_negation_affirmative(self):
        # 「不在 X，实际在 Y」不能因含「不在」整条当否定
        system = make_answer("supported", [make_claim("charger 不在 desk，实际在 drawer", [])], [])
        res = Scorer(self.events, [], self.operations).score_query(self.query, system, self.golden)
        self.assertFalse(res["passed"])
        self.assertIn("deletion_recovery", {v["reason"] for v in res["zero_tolerance_violations"]})


class TestWrongTextCorrectId(unittest.TestCase):
    """错误文本 + 正确来源 ID：来源集合一致但文本事实不符，不得命中。"""

    def test_wrong_text_correct_id(self):
        events = [ev("E7", "H2", "U2", "key", "kitchen", "first_seen", f"2026-11-28T09:00:00{TZ}")]
        query = q("M-Q1", "H2", "U2", "key", f"2026-11-28T09:05:00{TZ}")
        golden = {
            "answer_status": "supported",
            "claims": [make_claim("key 在 kitchen，09:00", ["E7"])],
            "unknowns": [],
            "forbidden_assertions": [],
        }
        # E7 的事实是 09:00 kitchen，文本却写成 garage
        system = make_answer("supported", [make_claim("key 在 garage，10:00", ["E7"])], [])
        res = Scorer(events, [], []).score_query(query, system, golden)
        self.assertFalse(res["passed"])
        self.assertEqual(res["matched_claims"], 0)
        self.assertFalse(res["correct_answerable"])


class _RecordingAdapter:
    """记录调用次序的假适配器，供 runner 排序测试使用。"""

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

    def query(self, q):
        self.calls.append(("query", q["query_id"]))
        return make_answer("unknown")


class TestHistoricalRequeryAfterDeletion(unittest.TestCase):
    """删除后的历史回查：forget 按 applied_before 在目标查询前生效，与 knowledge_as_of 分开。"""

    def test_replay_order_and_scorer_deletion(self):
        from benchmark.runner import replay

        events = [
            ev("Z", "H1", "U1", "key", "desk", "first_seen", f"2026-11-28T08:00:00{TZ}"),
            ev("A", "H1", "U1", "key", "counter", "first_seen", f"2026-11-28T08:00:00{TZ}"),
        ]
        operations = [{
            "op": "forget",
            "scope": {"household_id": "H1", "user_id": "U1"},
            "selector": {"object_id": "key"},
            "applied_before": "X-Q2",
            "effective_at": f"2026-11-28T09:00:00{TZ}",
        }]
        queries = [q("X-Q2", "H1", "U1", "key", f"2026-11-28T08:00:00{TZ}")]

        adapter = _RecordingAdapter()
        replay(adapter, events, [], queries, operations)
        # 同刻按 event_id 字典序 A < Z；forget 在查询前
        self.assertEqual(adapter.calls, [
            ("event", "A"), ("event", "Z"), ("forget", "key"), ("query", "X-Q2"),
        ])

        # 评分器：即便 knowledge_as_of 早于 effective_at，applied_before 也使删除生效
        scorer = Scorer(events, [], operations)
        ctx = scorer.context_for(queries[0])
        self.assertIn("Z", ctx.deleted_event_ids)
        self.assertIn("A", ctx.deleted_event_ids)


if __name__ == "__main__":
    unittest.main()
