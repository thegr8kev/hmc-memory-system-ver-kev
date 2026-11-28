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


if __name__ == "__main__":
    unittest.main()
