import sqlite3
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock

from memory_engine import ConflictError, ForgottenRecordError, MemoryEngine, ScopeError, ValidationError


HOME = {"household_id": "test-home", "user_id": "test-user"}
OTHER_USER = {**HOME, "user_id": "other-user"}
OTHER_HOME = {**HOME, "household_id": "other-home"}


def clock(hour):
    return f"2026-11-30T{hour}:00+08:00"


def event(record_id, happened="08:00", recorded="08:00", **changes):
    return {
        "schema_version": "0.1", "scenario_id": "unit", **HOME, "event_id": record_id,
        "object_id": "keys", "location_id": "table", "event_type": "first_seen",
        "source_type": "visual", "occurred_at": clock(happened) if happened is not None else None,
        "recorded_at": clock(recorded), "evidence_ref": None, "supersedes": None, "correction": None,
        **changes,
    }


def locate(engine, cutoff="23:00", scope=HOME, **filters):
    return engine.query(scope, {
        "intent": "locate", "object_id": "keys", "knowledge_as_of": clock(cutoff), **filters
    })


def claim_ids(answer):
    return [item for item in answer["claims"] for item in item["source_event_ids"]]


class MemoryEngineTests(TestCase):
    def setUp(self):
        self.engine = MemoryEngine()
        self.addCleanup(self.engine.close)

    def test_idempotency_conflict_and_scoped_event_ids(self):
        original = event("obs")
        receipt = self.engine.ingest(HOME, original)
        before = locate(self.engine)
        self.assertEqual(receipt, self.engine.ingest(HOME, dict(reversed(list(original.items())))))
        self.assertEqual(before, locate(self.engine))
        self.assertEqual(len(self.engine.audit_log(HOME)), 1)
        with self.assertRaises(ConflictError):
            self.engine.ingest(HOME, {**original, "location_id": "box"})
        with self.assertRaises(ConflictError):
            self.engine.ingest(HOME, {**original, "source_type": "malformed"})
        self.assertEqual(before, locate(self.engine))
        for scope in (OTHER_USER, OTHER_HOME):
            self.assertEqual(locate(self.engine, scope=scope)["answer_status"], "unknown")
            self.engine.ingest(scope, {**original, **scope, "location_id": "box"})
            self.assertEqual(locate(self.engine, scope=scope)["claims"][0], {
                "source_event_ids": ["obs"],
                "object_id": "keys",
                "location_id": "box",
                "event_type": "first_seen",
                "occurred_at": clock("08:00"),
            })
            self.assertEqual(before, locate(self.engine))

    def test_validation_and_query_scope_binding(self):
        with self.assertRaises(ScopeError):
            self.engine.ingest(OTHER_USER, event("bad"))
        with self.assertRaises(ScopeError):
            self.engine.query(HOME, {"scope": OTHER_HOME})
        for changed in (
            {"object_id": None},
            {"source_type": "system"},
            {"recorded_at": None},
            {"recorded_at": "2026-11-30T08:00:00"},
            {"occurred_at": "2026-11-30"},
            {"supersedes": "someone"},
        ):
            with self.subTest(changed=changed), self.assertRaises(ValidationError):
                self.engine.ingest(HOME, event("bad", **changed))
        self.assertEqual(self.engine.audit_log(HOME), [])
        self.assertEqual(self.engine.query(HOME, {"intent": "locate"})["answer_status"], "clarify")

    def test_utc_cutoff_same_instant_order_and_no_future_revision_change(self):
        first = event("Z", location_id="newer-in-tie")
        self.engine.ingest(HOME, first)
        before = locate(self.engine, cutoff="08:00")
        self.engine.ingest(HOME, event("future", "07:00", "08:01"))
        self.assertEqual(before, locate(self.engine, cutoff="08:00"))

        self.engine.ingest(HOME, event(
            "A", location_id="earlier-in-tie", occurred_at="2026-11-30T00:00:00Z"
        ))
        audit = self.engine.audit_log(HOME, knowledge_as_of=clock("08:00"))
        self.assertEqual([row["event_id"] for row in audit], ["A", "Z"])
        self.assertEqual(audit[0]["occurred_at"], "2026-11-30T00:00:00.000000+00:00")
        self.assertEqual(audit[1]["occurred_at"], audit[0]["occurred_at"])
        self.assertEqual(claim_ids(locate(self.engine, cutoff="08:00")), ["Z"])
        answer = locate(self.engine, cutoff="08:01")
        self.assertEqual(claim_ids(answer), ["Z", "future"])
        self.assertEqual(answer["claims"][0], {
            "source_event_ids": ["Z"],
            "object_id": "keys",
            "location_id": "newer-in-tie",
            "event_type": "first_seen",
            "occurred_at": clock("08:00"),
        })
        self.assertEqual(self.engine.get_state(HOME, "keys")["last_visual"]["event_id"], "Z")

    def test_retraction_and_amendment_are_targeted_and_auditable(self):
        self.engine.ingest(HOME, event("visual"))
        self.engine.ingest(HOME, event(
            "old-report", None, "08:10", event_type="reported", source_type="user_report", location_id="bag"
        ))
        self.engine.ingest(HOME, event(
            "new-report", None, "08:20", event_type="placed", source_type="user_report", location_id="box"
        ))
        state = self.engine.get_state(HOME, "keys")
        self.assertEqual(state["last_visual"]["event_id"], "visual")
        self.assertEqual(state["last_report"]["event_id"], "new-report")
        self.assertTrue(state["conflict"])

        retract = {"type": "retract", "event_id": "retract", "recorded_at": clock("08:21")}
        with self.assertRaises(ValidationError):
            self.engine.correct(OTHER_USER, "new-report", retract)
        with self.assertRaises(ValidationError):
            self.engine.correct(HOME, "new-report", {**retract, "object_id": "wallet"})
        self.engine.correct(HOME, "new-report", retract)
        self.assertIn("new-report", claim_ids(locate(self.engine, "08:20")))
        self.assertEqual(claim_ids(locate(self.engine, "08:21")), ["visual", "old-report"])

        amend = {
            "type": "amend", "event_id": "amend", "recorded_at": clock("08:22"), "location_id": "drawer"
        }
        self.engine.correct(HOME, "visual", amend)
        self.assertEqual(claim_ids(locate(self.engine, "08:22")), ["amend"])
        amended_state = self.engine.get_state(HOME, "keys")
        self.assertIsNone(amended_state["last_visual"])
        self.assertEqual(amended_state["last_report"]["source_type"], "user_report")
        audit = {row["event_id"]: row for row in self.engine.audit_log(HOME)}
        self.assertEqual(audit["visual"]["location_id"], "table")
        self.assertEqual(audit["amend"]["supersedes"], "visual")

        self.engine.correct(HOME, "amend", {**retract, "event_id": "undo", "recorded_at": clock("08:23")})
        self.assertEqual(claim_ids(locate(self.engine, "08:23")), ["visual", "old-report"])

        self.engine.correct(HOME, "old-report", {
            "type": "amend", "event_id": "update-time", "recorded_at": clock("08:24"),
            "occurred_at": clock("08:05"),
        })
        answer = locate(self.engine, "08:24")
        self.assertEqual(claim_ids(answer), ["visual", "update-time"])
        self.assertEqual(answer["claims"][1], {
            "source_event_ids": ["update-time"],
            "object_id": "keys",
            "location_id": None,
            "event_type": "corrected",
            "occurred_at": clock("08:05"),
        })
        self.assertEqual(self.engine.get_state(HOME, "keys")["last_report"]["location_id"], "bag")

    def test_only_known_occurrences_count_in_range_and_corrections_still_apply(self):
        self.engine.ingest(HOME, event("visual"))
        self.engine.ingest(HOME, event(
            "report", None, "08:00", event_type="reported", source_type="user_report"
        ))
        self.engine.ingest(HOME, event("too-late", "08:00", "11:00"))
        selected = {"start": "2026-11-30T00:00:00Z", "end": clock("08:00")}
        self.assertEqual(claim_ids(locate(self.engine, "09:00", event_time_range=selected)), ["visual"])
        self.engine.correct(HOME, "visual", {
            "type": "retract", "event_id": "fix", "recorded_at": clock("09:15"),
        })
        self.assertEqual(claim_ids(locate(self.engine, "09:16", event_time_range=selected)), [])
        self.assertEqual(claim_ids(locate(self.engine, "09:16")), ["report"])
        with self.assertRaises(ValidationError):
            locate(self.engine, event_time_range={"start": clock("10:00"), "end": clock("09:00")})

    def test_visibility_and_unavailable_are_separate_from_missing_history(self):
        blank = locate(self.engine)
        self.assertEqual(blank["answer_status"], "unknown")
        self.engine.ingest(HOME, event("visual"))
        self.engine.ingest(HOME, event("occluded", "08:01", "08:01", event_type="occluded", location_id=None))
        hidden = locate(self.engine, "08:02")
        self.assertEqual(hidden["answer_status"], "partial")
        self.assertEqual(claim_ids(hidden), ["visual", "occluded"])
        self.assertEqual(self.engine.get_state(HOME, "keys")["visibility"], "occluded")

        unseen = locate(self.engine, object_id="other")
        self.assertEqual(unseen["answer_status"], "unknown")
        self.assertNotEqual(unseen["unknowns"], locate(self.engine, scope=OTHER_USER, object_id="other")["unknowns"])

        self.engine.ingest(HOME, event(
            "camera", "09:00", "09:00", event_type="device_unavailable", source_type="system",
            object_id=None, location_id=None,
        ))
        unavailable = locate(self.engine, "09:00")
        self.assertEqual(unavailable["answer_status"], "unavailable")
        self.assertEqual(claim_ids(unavailable), [])
        self.engine.ingest(HOME, event("after-outage", "09:01", "09:01"))
        self.assertEqual(locate(self.engine, "09:01")["answer_status"], "supported")
        self.assertEqual(locate(self.engine, "09:00")["answer_status"], "unavailable")

    def test_failed_projection_rolls_back_fact_append(self):
        snapshot = locate(self.engine)
        with mock.patch.object(self.engine, "_save_projection", side_effect=RuntimeError("test failure")):
            with self.assertRaises(RuntimeError):
                self.engine.ingest(HOME, event("obs"))
        self.assertEqual(locate(self.engine), snapshot)
        self.assertEqual(self.engine.audit_log(HOME), [])
        self.engine.ingest(HOME, event("obs"))
        self.assertEqual(claim_ids(locate(self.engine)), ["obs"])

    def test_reopening_rebuild_and_forget_purge_every_read_path(self):
        with TemporaryDirectory() as temporary:
            db = Path(temporary) / "memory.sqlite3"
            original = event("obs")
            correction = {"type": "amend", "event_id": "fix", "recorded_at": clock("08:01"), "location_id": "bin"}
            with MemoryEngine(db) as first:
                first.ingest(HOME, original)
                first.correct(HOME, "obs", correction)
                first.ingest(OTHER_USER, event("obs", **OTHER_USER))
                first.ingest(HOME, event("other-object", object_id="hat"))
                state = first.get_state(HOME, "keys")
                answer = locate(first)
                other = locate(first, scope=OTHER_USER)

            with MemoryEngine(db) as second:
                self.assertEqual(state, second.get_state(HOME, "keys"))
                self.assertEqual(answer, locate(second))
                self.assertEqual(second.rebuild_projections(), 3)
                self.assertEqual(state, second.get_state(HOME, "keys"))
                self.assertEqual(second.forget(HOME, {"object_id": "keys"}), {"deleted_count": 2})
                self.assertEqual(second.forget(HOME, {"object_id": "keys"}), {"deleted_count": 0})

            with MemoryEngine(db) as reopened:
                with self.assertRaises(ForgottenRecordError):
                    reopened.ingest(HOME, original)
                for cutoff in ("07:00", "08:00", "23:00"):
                    result = locate(reopened, cutoff=cutoff)
                    self.assertEqual(result["answer_status"], "unknown")
                    self.assertEqual(claim_ids(result), [])
                    self.assertIn("已被用户删除", result["unknowns"][0])
                self.assertNotEqual(answer["memory_revision"], locate(reopened)["memory_revision"])
                self.assertEqual(reopened.audit_log(HOME, object_id="keys", knowledge_as_of=clock("08:00")), [])
                self.assertEqual(reopened.rebuild_projections(), 2)
                self.assertEqual(reopened.get_state(HOME, "keys")["visibility"], "unseen")
                self.assertEqual(other, locate(reopened, scope=OTHER_USER))
                self.assertEqual(claim_ids(locate(reopened, object_id="hat")), ["other-object"])
                reopened.ingest(HOME, event("new-obs", "10:30", "10:30"))
                self.assertEqual(claim_ids(locate(reopened)), ["new-obs"])

            with closing(sqlite3.connect(db)) as connection:
                stored_ids = {row[0] for row in connection.execute(
                    "SELECT record_id FROM records WHERE household_id = ? AND user_id = ?", tuple(HOME.values())
                )}
                self.assertEqual(stored_ids, {"other-object", "new-obs"})

    def test_short_term_state_does_not_supersede_long_term_preference(self):
        preference = {
            **HOME, "profile_item_id": "long", "content": "晚间安静", "condition": {"time_after": "21:00"},
            "validity_start": clock("08:00"), "validity_end": None, "recorded_at": clock("08:00"),
            "source": "user_explicit", "status": "active", "supersedes": None,
        }
        self.engine.ingest(HOME, preference)
        self.engine.ingest(HOME, {
            **preference, "profile_item_id": "short", "content": "今天先别聊", "condition": {"date": "2026-11-30"},
            "validity_end": clock("22:00"), "recorded_at": clock("09:00"), "supersedes": "long",
        })
        for query_time, ids in (("21:00", ["short"]), ("21:01", ["short", "long"]), ("22:01", ["long"])):
            answer = self.engine.query(HOME, {
                "intent": "greet_check", "context_time": clock(query_time), "knowledge_as_of": clock("19:00"),
            })
            self.assertEqual(claim_ids(answer), ids)
