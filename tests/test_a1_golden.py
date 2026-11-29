"""Replay the fixtures without supplying answers to the engine."""

import json
from pathlib import Path
import unittest

from memory_engine import MemoryEngine


GOLDEN = Path(__file__).resolve().parents[1] / "spec" / "golden"


def load_lines(name):
    return [json.loads(line) for line in (GOLDEN / name).read_text(encoding="utf-8").splitlines()]


class GoldenReplayTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.events = load_lines("events.jsonl")
        cls.preferences = load_lines("preferences.jsonl")
        cls.requests = load_lines("queries.jsonl")
        cls.answers = json.loads((GOLDEN / "answers.json").read_text(encoding="utf-8"))

    def check_track(self, track):
        with MemoryEngine() as engine:
            for record in self.events + self.preferences:
                scope = {key: record[key] for key in ("household_id", "user_id")}
                engine.ingest(scope, record)

            requests = [request for request in self.requests if request["query_id"].startswith(track + "-")]
            self.assertTrue(requests)
            for request in requests:
                query_id = request["query_id"]
                with self.subTest(query_id=query_id):
                    for operation in self.answers["_operations"]:
                        if operation["applied_before"] == query_id:
                            self.assertEqual(operation["op"], "forget")
                            self.assertGreater(
                                engine.forget(operation["scope"], operation["selector"])["deleted_count"], 0
                            )
                    actual = engine.query(request["scope"], request)
                    expected = self.answers[query_id]
                    self.assertEqual(expected["answer_status"], actual["answer_status"])
                    self.assertCountEqual(expected["claims"], actual["claims"])
                    self.assertLessEqual(
                        {item.replace("抽屉口述（", "原口述（") for item in expected["unknowns"]},
                        set(actual["unknowns"]),
                    )
                    self.assertTrue(actual["memory_revision"])

    def test_T1_occlusion_report_and_late_arrival(self):
        self.check_track("T1")

    def test_T2_retraction(self):
        self.check_track("T2")

    def test_T3_unseen_and_unavailable(self):
        self.check_track("T3")

    def test_T4_preference_validity_and_supersession(self):
        self.check_track("T4")

    def test_T5_scope_isolation_and_forget(self):
        self.check_track("T5")
