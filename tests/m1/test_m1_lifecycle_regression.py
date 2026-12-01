"""M1-Q2 independent lifecycle regression tests for MemoryEngine.

Covers:
1. Removed object state + coexisting user report source separation.
2. Disk-backed SQLite persistence across instance restarts and projection rebuild.
3. Forget semantics across historical cutoffs, restarts, replay rejection, and scope isolation.
4. User report amendment and retraction auditability.
5. Clarify response when locate lacks a valid object_id.
"""

import json
from pathlib import Path
import tempfile
from unittest import TestCase

from memory_engine import ForgottenRecordError, MemoryEngine


FIXTURE_PATH = Path(__file__).resolve().parent / "fixtures" / "lifecycle_regression.json"


def load_fixture():
    return json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))


def locate(engine, scope, object_id, knowledge_as_of):
    return engine.query(scope, {
        "intent": "locate",
        "object_id": object_id,
        "knowledge_as_of": knowledge_as_of,
    })


def claim_sources(answer):
    return [claim["source_event_ids"][0] for claim in answer["claims"]]


class M1LifecycleRegressionTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = load_fixture()

    def test_removed_object_not_treated_as_current_and_user_report_stays_separate(self):
        case = self.fixtures["removed_and_report"]
        scope = case["scope"]
        object_id = case["object_id"]
        first_seen = case["visual_first_seen"]
        removed = case["visual_removed"]
        report = case["user_report"]

        with MemoryEngine() as engine:
            engine.ingest(scope, first_seen)
            engine.ingest(scope, removed)

            after_removed = locate(engine, scope, object_id, case["after_removed_as_of"])
            state_after_removed = engine.get_state(scope, object_id)
            stored_after_removed = {
                row["event_id"]: row for row in engine.audit_log(scope, object_id=object_id)
            }

            self.assertEqual(after_removed["answer_status"], "partial")
            self.assertNotEqual(after_removed["answer_status"], "supported")
            self.assertEqual(
                after_removed["unknowns"], case["expected_after_removed_unknowns"]
            )
            self.assertIn("当前位置未知", after_removed["unknowns"])
            self.assertEqual(
                claim_sources(after_removed),
                [first_seen["event_id"], removed["event_id"]],
            )
            self.assertEqual(after_removed["claims"][0]["location_id"], "desk")
            self.assertEqual(after_removed["claims"][0]["event_type"], "first_seen")
            self.assertEqual(after_removed["claims"][1]["event_type"], "removed")
            self.assertIsNone(after_removed["claims"][1]["location_id"])
            self.assertEqual(state_after_removed["visibility"], "removed")
            self.assertEqual(
                state_after_removed["last_visual"]["event_id"], first_seen["event_id"]
            )
            self.assertEqual(
                state_after_removed["visibility_event"]["event_id"], removed["event_id"]
            )
            self.assertEqual(
                stored_after_removed[removed["event_id"]]["evidence_ref"],
                removed["evidence_ref"],
            )

            engine.ingest(scope, report)

            after_report = locate(engine, scope, object_id, case["after_report_as_of"])
            state_after_report = engine.get_state(scope, object_id)

        self.assertEqual(after_report["answer_status"], "partial")
        self.assertNotEqual(after_report["answer_status"], "supported")
        self.assertEqual(
            after_report["unknowns"], case["expected_after_report_unknowns"]
        )
        self.assertEqual(
            claim_sources(after_report),
            [first_seen["event_id"], removed["event_id"], report["event_id"]],
        )
        self.assertEqual(state_after_report["visibility"], "removed")
        self.assertTrue(state_after_report["conflict"])
        self.assertEqual(
            state_after_report["last_visual"]["event_id"], first_seen["event_id"]
        )
        self.assertEqual(state_after_report["last_visual"]["source_type"], "visual")
        self.assertEqual(state_after_report["last_visual"]["location_id"], "desk")
        self.assertEqual(
            state_after_report["last_visual"]["evidence_ref"], first_seen["evidence_ref"]
        )
        self.assertEqual(
            state_after_report["last_report"]["event_id"], report["event_id"]
        )
        self.assertEqual(
            state_after_report["last_report"]["source_type"], "user_report"
        )
        self.assertEqual(state_after_report["last_report"]["location_id"], "drawer")
        self.assertIsNone(state_after_report["last_report"]["occurred_at"])
        report_claim = after_report["claims"][2]
        self.assertEqual(report_claim["source_event_ids"], [report["event_id"]])
        self.assertEqual(report_claim["location_id"], "drawer")
        self.assertIsNone(report_claim["occurred_at"])

    def test_sqlite_disk_persistence_survives_restart_and_rebuild_projections(self):
        case = self.fixtures["sqlite_persistence"]
        scope = case["scope"]
        object_id = case["object_id"]
        secondary_object_id = case["secondary_object_id"]
        knowledge_as_of = case["knowledge_as_of"]

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "lifecycle_persistence.sqlite"

            with MemoryEngine(db_path) as engine:
                for event in case["events"]:
                    engine.ingest(scope, event)
                before_query = locate(engine, scope, object_id, knowledge_as_of)
                before_secondary = locate(
                    engine, scope, secondary_object_id, knowledge_as_of
                )
                before_state = engine.get_state(scope, object_id)
                before_audit = engine.audit_log(scope, object_id=object_id)

            self.assertTrue(db_path.exists())
            self.assertEqual(before_query["answer_status"], "supported")
            self.assertEqual(before_secondary["answer_status"], "supported")

            with MemoryEngine(db_path) as reopened:
                after_query = locate(reopened, scope, object_id, knowledge_as_of)
                after_secondary = locate(
                    reopened, scope, secondary_object_id, knowledge_as_of
                )
                after_state = reopened.get_state(scope, object_id)
                after_audit = reopened.audit_log(scope, object_id=object_id)

                self.assertEqual(after_query, before_query)
                self.assertEqual(after_secondary, before_secondary)
                self.assertEqual(
                    after_query["memory_revision"], before_query["memory_revision"]
                )
                self.assertEqual(after_state, before_state)
                self.assertEqual(after_audit, before_audit)

                rebuilt_count = reopened.rebuild_projections()
                self.assertEqual(rebuilt_count, 2)
                self.assertEqual(reopened.get_state(scope, object_id), before_state)
                self.assertEqual(
                    locate(reopened, scope, object_id, knowledge_as_of), before_query
                )
                self.assertEqual(
                    reopened.audit_log(scope, object_id=object_id), before_audit
                )

    def test_forget_purges_historical_snapshots_restart_replay_and_preserves_other_scope(self):
        case = self.fixtures["forget_no_resurrection"]
        del_scope = case["delete_scope"]
        keep_scope = case["keep_scope"]
        object_id = case["object_id"]
        hist_as_of = case["historical_knowledge_as_of"]
        curr_as_of = case["current_knowledge_as_of"]

        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = Path(tmpdir) / "lifecycle_forget.sqlite"

            with MemoryEngine(db_path) as engine:
                for event in case["delete_events"]:
                    engine.ingest(del_scope, event)
                for event in case["keep_events"]:
                    engine.ingest(keep_scope, event)

                del_before_hist = locate(engine, del_scope, object_id, hist_as_of)
                del_before_curr = locate(engine, del_scope, object_id, curr_as_of)
                keep_before = locate(engine, keep_scope, object_id, curr_as_of)
                keep_state_before = engine.get_state(keep_scope, object_id)
                keep_audit_before = engine.audit_log(keep_scope, object_id=object_id)

                self.assertEqual(del_before_hist["answer_status"], "supported")
                self.assertEqual(del_before_curr["answer_status"], "supported")
                self.assertEqual(keep_before["answer_status"], "supported")

                receipt = engine.forget(del_scope, {"object_id": object_id})
                self.assertEqual(receipt, {"deleted_count": len(case["delete_events"])})

                del_after_curr = locate(engine, del_scope, object_id, curr_as_of)
                del_after_hist = locate(engine, del_scope, object_id, hist_as_of)
                self.assertEqual(del_after_curr["answer_status"], "unknown")
                self.assertEqual(del_after_curr["claims"], [])
                self.assertEqual(del_after_hist["answer_status"], "unknown")
                self.assertEqual(del_after_hist["claims"], [])
                self.assertEqual(engine.audit_log(del_scope, object_id=object_id), [])
                self.assertIsNone(engine.get_state(del_scope, object_id)["last_visual"])

            with MemoryEngine(db_path) as reopened:
                reopened_curr = locate(reopened, del_scope, object_id, curr_as_of)
                reopened_hist = locate(reopened, del_scope, object_id, hist_as_of)
                self.assertEqual(reopened_curr["answer_status"], "unknown")
                self.assertEqual(reopened_curr["claims"], [])
                self.assertEqual(reopened_hist["answer_status"], "unknown")
                self.assertEqual(reopened_hist["claims"], [])
                self.assertEqual(reopened.audit_log(del_scope, object_id=object_id), [])

                for forgotten_event in case["delete_events"]:
                    with self.subTest(event_id=forgotten_event["event_id"]):
                        with self.assertRaises(ForgottenRecordError):
                            reopened.ingest(del_scope, forgotten_event)

                self.assertEqual(
                    locate(reopened, keep_scope, object_id, curr_as_of), keep_before
                )
                self.assertEqual(
                    reopened.get_state(keep_scope, object_id), keep_state_before
                )
                self.assertEqual(
                    reopened.audit_log(keep_scope, object_id=object_id),
                    keep_audit_before,
                )

    def test_user_report_amend_then_retract_hides_superseded_claims_but_keeps_audit_log(self):
        case = self.fixtures["correction_amend_and_retract"]
        scope = case["scope"]
        object_id = case["object_id"]
        initial = case["initial_report"]
        amend = case["amend_correction"]
        retract = case["retract_correction"]

        with MemoryEngine() as engine:
            engine.ingest(scope, initial)
            before_amend = locate(engine, scope, object_id, case["after_report_as_of"])
            self.assertEqual(before_amend["answer_status"], "partial")
            self.assertEqual(claim_sources(before_amend), [initial["event_id"]])
            self.assertEqual(before_amend["claims"][0]["location_id"], "drawer")

            engine.correct(scope, initial["event_id"], amend)
            after_amend = locate(engine, scope, object_id, case["after_amend_as_of"])
            amend_audit_ids = [
                row["event_id"] for row in engine.audit_log(scope, object_id=object_id)
            ]

            self.assertEqual(after_amend["answer_status"], "partial")
            self.assertEqual(claim_sources(after_amend), [amend["event_id"]])
            self.assertNotIn(initial["event_id"], claim_sources(after_amend))
            self.assertEqual(after_amend["claims"][0]["location_id"], "cabinet")
            self.assertIn(initial["event_id"], amend_audit_ids)
            self.assertIn(amend["event_id"], amend_audit_ids)

            engine.correct(scope, initial["event_id"], retract)
            after_retract = locate(engine, scope, object_id, case["after_retract_as_of"])
            state_after_retract = engine.get_state(scope, object_id)
            retract_audit_ids = [
                row["event_id"] for row in engine.audit_log(scope, object_id=object_id)
            ]

        self.assertEqual(after_retract["answer_status"], "unknown")
        self.assertEqual(after_retract["claims"], [])
        self.assertNotIn(initial["event_id"], claim_sources(after_retract))
        self.assertNotIn(amend["event_id"], claim_sources(after_retract))
        self.assertEqual(state_after_retract["retracted_report_ids"], [initial["event_id"]])
        self.assertIsNone(state_after_retract["last_report"])
        self.assertEqual(
            retract_audit_ids,
            [initial["event_id"], amend["event_id"], retract["event_id"]],
        )

    def test_locate_without_object_id_returns_clarify_with_valid_revision(self):
        case = self.fixtures["clarify_missing_object"]
        scope = case["scope"]
        knowledge_as_of = case["knowledge_as_of"]

        with MemoryEngine() as engine:
            engine.ingest(scope, case["seed_event"])
            revisions = set()
            for req in case["requests"]:
                request = {**req, "knowledge_as_of": knowledge_as_of}
                with self.subTest(request=request):
                    answer = engine.query(scope, request)
                    self.assertEqual(answer["answer_status"], "clarify")
                    self.assertEqual(answer["claims"], [])
                    self.assertTrue(answer["unknowns"])
                    self.assertIsInstance(answer["memory_revision"], str)
                    self.assertEqual(len(answer["memory_revision"]), 64)
                    revisions.add(answer["memory_revision"])

            self.assertEqual(len(revisions), 1)
