"""Tests for multi-instance (object_id, instance_id), unseparated visibility, and clear_epoch guard."""

import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from benchmark import loader, runner
from benchmark.engine_adapter import make_engine_adapter
from memory_engine import (
    ConflictError,
    ForgottenRecordError,
    MemoryEngine,
    StaleBatchError,
    ValidationError,
)


HOME = {"household_id": "hmc-home", "user_id": "hmc-user"}
OTHER_HOME = {"household_id": "hmc-home-2", "user_id": "hmc-user-2"}
REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN_DIR = REPO_ROOT / "spec" / "golden"
SYNTHETIC_DIR = REPO_ROOT / "benchmark" / "data"


def clock(hour):
    return f"2026-12-03T{hour}:00+08:00"


def make_event(record_id, happened="08:00", recorded="08:00", **changes):
    base = {
        "schema_version": "0.1",
        "scenario_id": "hmc-1",
        **HOME,
        "event_id": record_id,
        "object_id": "key",
        "location_id": "entrance",
        "event_type": "first_seen",
        "source_type": "visual",
        "occurred_at": clock(happened) if happened is not None else None,
        "recorded_at": clock(recorded),
        "evidence_ref": None,
        "supersedes": None,
        "correction": None,
    }
    base.update(changes)
    return base


def claim_ids(answer):
    return [eid for item in answer["claims"] for eid in item["source_event_ids"]]


class MultiInstanceUnseparatedAndEpochTests(TestCase):
    def setUp(self):
        self.engine = MemoryEngine()
        self.addCleanup(self.engine.close)

    def test_multi_instance_locate_filter_and_selective_forget(self):
        self.engine.ingest(
            HOME, make_event("k1", "08:00", "08:00", location_id="entrance", instance_id=1)
        )
        self.engine.ingest(
            HOME, make_event("k2", "08:05", "08:05", location_id="coffee_table", instance_id=2)
        )

        # Querying without instance_id returns both instances in ascending instance_id order.
        both = self.engine.query(
            HOME, {"intent": "locate", "object_id": "key", "knowledge_as_of": clock("09:00")}
        )
        self.assertEqual(both["answer_status"], "supported")
        self.assertEqual(both["unknowns"], [])
        self.assertEqual(claim_ids(both), ["k1", "k2"])
        self.assertEqual(both["claims"][0]["location_id"], "entrance")
        self.assertEqual(both["claims"][0]["instance_id"], 1)
        self.assertEqual(both["claims"][1]["location_id"], "coffee_table")
        self.assertEqual(both["claims"][1]["instance_id"], 2)

        # Querying with explicit instance_id filters strictly to that instance.
        only_1 = self.engine.query(
            HOME,
            {"intent": "locate", "object_id": "key", "instance_id": 1, "knowledge_as_of": clock("09:00")},
        )
        self.assertEqual(only_1["answer_status"], "supported")
        self.assertEqual(claim_ids(only_1), ["k1"])

        only_2 = self.engine.query(
            HOME,
            {"intent": "locate", "object_id": "key", "instance_id": 2, "knowledge_as_of": clock("09:00")},
        )
        self.assertEqual(only_2["answer_status"], "supported")
        self.assertEqual(claim_ids(only_2), ["k2"])

        # State inspection APIs
        instances_state = self.engine.get_instances_state(HOME, "key")
        self.assertEqual(sorted(instances_state.keys()), [1, 2])
        self.assertEqual(instances_state[1]["last_visual"]["location_id"], "entrance")
        self.assertEqual(instances_state[2]["last_visual"]["location_id"], "coffee_table")
        self.assertEqual(self.engine.get_state(HOME, "key", instance_id=2)["last_visual"]["location_id"], "coffee_table")

        # Invalid instance_id values are rejected
        for bad in (0, -1, True, False, "1", 1.5):
            with self.subTest(bad=bad):
                with self.assertRaises(ValidationError):
                    self.engine.ingest(HOME, make_event(f"bad-{bad}", instance_id=bad))
                with self.assertRaises(ValidationError):
                    self.engine.query(
                        HOME, {"intent": "locate", "object_id": "key", "instance_id": bad}
                    )
                with self.assertRaises(ValidationError):
                    self.engine.forget(HOME, {"object_id": "key", "instance_id": bad})

        # Selectively forget instance 2 without affecting instance 1
        res = self.engine.forget(HOME, {"object_id": "key", "instance_id": 2})
        self.assertEqual(res, {"deleted_count": 1})
        self.assertEqual(self.engine.forget(HOME, {"object_id": "key", "instance_id": 2}), {"deleted_count": 0})

        # Re-ingesting forgotten event_id is blocked
        with self.assertRaises(ForgottenRecordError):
            self.engine.ingest(
                HOME, make_event("k2", "08:05", "08:05", location_id="coffee_table", instance_id=2)
            )

        # Instance 1 remains intact; instance 2 reports deleted
        after_1 = self.engine.query(
            HOME,
            {"intent": "locate", "object_id": "key", "instance_id": 1, "knowledge_as_of": clock("09:00")},
        )
        self.assertEqual(after_1["answer_status"], "supported")
        self.assertEqual(claim_ids(after_1), ["k1"])

        after_2 = self.engine.query(
            HOME,
            {"intent": "locate", "object_id": "key", "instance_id": 2, "knowledge_as_of": clock("09:00")},
        )
        self.assertEqual(after_2["answer_status"], "unknown")
        self.assertEqual(claim_ids(after_2), [])
        self.assertIn("已被用户删除", after_2["unknowns"][0])

        # Unfiltered query now falls back cleanly to remaining instance 1
        after_all = self.engine.query(
            HOME, {"intent": "locate", "object_id": "key", "knowledge_as_of": clock("09:00")}
        )
        self.assertEqual(after_all["answer_status"], "supported")
        self.assertEqual(claim_ids(after_all), ["k1"])
        self.assertEqual(self.engine.get_state(HOME, "key")["visibility"], "visible")

    def test_unseparated_triggers_partial_and_recovers_on_placed(self):
        # Non-visual source is rejected for unseparated
        with self.assertRaises(ValidationError):
            self.engine.ingest(
                HOME,
                make_event(
                    "bad-unsep",
                    event_type="unseparated",
                    source_type="user_report",
                    location_id=None,
                ),
            )

        self.engine.ingest(
            HOME, make_event("k1-seen", "08:00", "08:00", location_id="entrance", instance_id=1)
        )
        self.engine.ingest(
            HOME, make_event("k2-seen", "08:01", "08:01", location_id="coffee_table", instance_id=2)
        )
        self.engine.ingest(
            HOME,
            make_event(
                "k2-unsep",
                "08:10",
                "08:10",
                event_type="unseparated",
                location_id=None,
                instance_id=2,
            ),
        )

        # Single-instance query on instance 2 must be partial with clear unknown reason
        ans_2 = self.engine.query(
            HOME,
            {"intent": "locate", "object_id": "key", "instance_id": 2, "knowledge_as_of": clock("08:15")},
        )
        self.assertEqual(ans_2["answer_status"], "partial")
        self.assertEqual(claim_ids(ans_2), ["k2-seen", "k2-unsep"])
        self.assertTrue(any("尚未分开识别" in u and "08:10" in u for u in ans_2["unknowns"]))
        self.assertEqual(ans_2["unknowns"][-1], "当前位置未知")
        self.assertEqual(self.engine.get_state(HOME, "key", instance_id=2)["visibility"], "unseparated")

        # Multi-instance query must also degrade to partial because instance 2 is unseparated
        ans_all = self.engine.query(
            HOME, {"intent": "locate", "object_id": "key", "knowledge_as_of": clock("08:15")}
        )
        self.assertEqual(ans_all["answer_status"], "partial")
        self.assertEqual(claim_ids(ans_all), ["k1-seen", "k2-seen", "k2-unsep"])
        self.assertTrue(any("尚未分开识别" in u for u in ans_all["unknowns"]))

        # Separating instance 2 with a subsequent placed event restores supported
        self.engine.ingest(
            HOME,
            make_event(
                "k2-placed",
                "08:20",
                "08:20",
                event_type="placed",
                location_id="desk",
                instance_id=2,
            ),
        )
        recovered_2 = self.engine.query(
            HOME,
            {"intent": "locate", "object_id": "key", "instance_id": 2, "knowledge_as_of": clock("08:30")},
        )
        self.assertEqual(recovered_2["answer_status"], "supported")
        self.assertEqual(claim_ids(recovered_2), ["k2-placed"])
        self.assertEqual(recovered_2["claims"][0]["location_id"], "desk")
        self.assertEqual(recovered_2["unknowns"], [])

        recovered_all = self.engine.query(
            HOME, {"intent": "locate", "object_id": "key", "knowledge_as_of": clock("08:30")}
        )
        self.assertEqual(recovered_all["answer_status"], "supported")
        self.assertEqual(claim_ids(recovered_all), ["k1-seen", "k2-placed"])
        self.assertEqual(recovered_all["unknowns"], [])

        # Timeless unseparated also produces a clean unknown message
        self.engine.ingest(
            HOME,
            make_event(
                "cup-unsep",
                None,
                "08:25",
                object_id="cup",
                event_type="unseparated",
                location_id=None,
            ),
        )
        cup_ans = self.engine.query(
            HOME, {"intent": "locate", "object_id": "cup", "knowledge_as_of": clock("08:30")}
        )
        self.assertEqual(cup_ans["answer_status"], "partial")
        self.assertIn("同类物品尚未分开识别，当前位置未知", cup_ans["unknowns"])
        self.assertEqual(cup_ans["unknowns"][-1], "当前位置未知")

    def test_clear_scope_epoch_guard_and_scope_isolation(self):
        self.assertEqual(self.engine.get_clear_epoch(HOME), 0)
        self.assertEqual(self.engine.get_clear_epoch(OTHER_HOME), 0)

        self.engine.ingest(HOME, make_event("e1"), expected_epoch=0)
        self.engine.ingest(OTHER_HOME, make_event("other-e1", **OTHER_HOME), expected_epoch=0)
        rev_before = self.engine.query(
            HOME, {"intent": "locate", "object_id": "key", "knowledge_as_of": clock("09:00")}
        )["memory_revision"]

        cleared = self.engine.clear_scope(HOME)
        self.assertEqual(cleared, {"clear_epoch": 1, "deleted_records": 1})
        self.assertEqual(self.engine.get_clear_epoch(HOME), 1)
        self.assertEqual(self.engine.get_clear_epoch(OTHER_HOME), 0)

        # Stale batch with old expected_epoch=0 is rejected with StaleBatchError (subclass of ConflictError)
        self.assertTrue(issubclass(StaleBatchError, ConflictError))
        with self.assertRaises(StaleBatchError):
            self.engine.ingest(HOME, make_event("stale-e2"), expected_epoch=0)

        # Future epoch is also rejected
        with self.assertRaises(StaleBatchError):
            self.engine.ingest(HOME, make_event("future-e2"), expected_epoch=2)

        # Invalid expected_epoch is rejected with ValidationError
        for bad_epoch in (-1, True, "1"):
            with self.assertRaises(ValidationError):
                self.engine.ingest(HOME, make_event("bad-epoch"), expected_epoch=bad_epoch)

        # Query after clear_scope is unknown and revision changed
        after_clear = self.engine.query(
            HOME, {"intent": "locate", "object_id": "key", "knowledge_as_of": clock("09:00")}
        )
        self.assertEqual(after_clear["answer_status"], "unknown")
        self.assertNotEqual(after_clear["memory_revision"], rev_before)

        # Fresh batch with expected_epoch=1 succeeds
        self.engine.ingest(HOME, make_event("fresh-e2", location_id="shelf"), expected_epoch=1)
        fresh_ans = self.engine.query(
            HOME, {"intent": "locate", "object_id": "key", "knowledge_as_of": clock("09:00")}
        )
        self.assertEqual(fresh_ans["answer_status"], "supported")
        self.assertEqual(claim_ids(fresh_ans), ["fresh-e2"])

        # Other scope is completely unaffected
        other_ans = self.engine.query(
            OTHER_HOME, {"intent": "locate", "object_id": "key", "knowledge_as_of": clock("09:00")}
        )
        self.assertEqual(other_ans["answer_status"], "supported")
        self.assertEqual(claim_ids(other_ans), ["other-e1"])
        self.engine.ingest(
            OTHER_HOME, make_event("other-e2", "08:10", "08:10", location_id="sofa", **OTHER_HOME), expected_epoch=0
        )

    def test_sqlite_persistence_recovers_multi_instance_and_clear_epoch(self):
        with TemporaryDirectory() as tmp:
            db = Path(tmp) / "hmc.sqlite3"
            with MemoryEngine(db) as first:
                first.ingest(HOME, make_event("old-e1", instance_id=1))
                self.assertEqual(first.clear_scope(HOME), {"clear_epoch": 1, "deleted_records": 1})
                first.ingest(
                    HOME,
                    make_event("k1", "08:00", "08:00", location_id="entrance", instance_id=1),
                    expected_epoch=1,
                )
                first.ingest(
                    HOME,
                    make_event("k2", "08:05", "08:05", location_id="coffee_table", instance_id=2),
                    expected_epoch=1,
                )
                before_instances = first.get_instances_state(HOME, "key")
                before_query = first.query(
                    HOME, {"intent": "locate", "object_id": "key", "knowledge_as_of": clock("09:00")}
                )

            with MemoryEngine(db) as reopened:
                self.assertEqual(reopened.get_clear_epoch(HOME), 1)
                with self.assertRaises(StaleBatchError):
                    reopened.ingest(HOME, make_event("stale-after-reopen"), expected_epoch=0)
                self.assertEqual(reopened.get_instances_state(HOME, "key"), before_instances)
                self.assertEqual(
                    reopened.query(
                        HOME, {"intent": "locate", "object_id": "key", "knowledge_as_of": clock("09:00")}
                    ),
                    before_query,
                )
                self.assertEqual(reopened.rebuild_projections(), 1)
                self.assertEqual(reopened.get_instances_state(HOME, "key"), before_instances)

    def test_v02_golden_and_b2_regression_byte_compatible(self):
        # Verify single-instance events without instance_id never leak instance_id into claims or payloads
        events, preferences, queries, answers, operations, errors = loader.load_all(
            GOLDEN_DIR, SYNTHETIC_DIR
        )
        self.assertEqual(errors, [])

        adapter = make_engine_adapter()
        system_answers = runner.replay(adapter, events, preferences, queries, operations)
        per_query, metrics, errs = runner.score_all(
            events, preferences, operations, queries, answers, system_answers
        )
        self.assertEqual(len(per_query), 40)
        self.assertEqual(errs, [])
        self.assertEqual(metrics["M1_answerable_correct_with_evidence_rate"], 1.0)
        self.assertEqual(metrics["M2_unsupported_affirmative_rate"], 0.0)
        self.assertEqual(metrics["M3_coverage_rate"], 1.0)
        self.assertEqual(metrics["M4_refusal_accuracy"], 1.0)
        self.assertEqual(metrics["zero_tolerance_violation_count"], 0)
        self.assertEqual(metrics["error_count"], 0)

        for qid, ans in system_answers.items():
            self.assertTrue(ans["memory_revision"], msg=f"{qid} missing memory_revision")
            for claim in ans["claims"]:
                self.assertNotIn("instance_id", claim, msg=f"{qid} leaked instance_id into legacy claim")
