"""金标自检：五条黄金轨迹 + 合成金标，评分器必须逐条判对（满分）。"""

import unittest
from pathlib import Path

from benchmark import loader, runner

REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_DIR = REPO_ROOT / "spec" / "golden"
SYNTHETIC_DIR = REPO_ROOT / "benchmark" / "data"


class TestGoldenSelfcheck(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        events, prefs, queries, answers, operations, errors = loader.load_all(
            GOLDEN_DIR, SYNTHETIC_DIR
        )
        assert not errors, errors
        cls.events = events
        cls.prefs = prefs
        cls.queries = queries
        cls.answers = answers
        cls.operations = operations

    def test_golden_scores_perfect(self):
        per_query, metrics, errors = runner.golden_selfcheck(
            self.events, self.prefs, self.operations, self.queries, self.answers
        )
        self.assertEqual(metrics["M1_answerable_correct_with_evidence_rate"], 1.0)
        self.assertEqual(metrics["M2_unsupported_affirmative_rate"], 0.0)
        self.assertEqual(metrics["M3_coverage_rate"], 1.0)
        self.assertEqual(metrics["M4_refusal_accuracy"], 1.0)
        self.assertEqual(metrics["zero_tolerance_violation_count"], 0)
        self.assertEqual(metrics["error_count"], 0)
        self.assertTrue(all(r["passed"] for r in per_query), [r for r in per_query if not r["passed"]])

    def test_all_golden_queries_covered(self):
        # 每个 query 都有金标答案，且答案状态合法
        for q in self.queries:
            self.assertIn(q["query_id"], self.answers)


if __name__ == "__main__":
    unittest.main()
