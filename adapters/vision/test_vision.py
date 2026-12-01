"""Unit tests for the vision observation adapter (A0 v0.2 -> A1)."""

import unittest

from adapters.vision.adapter import VisionEventAdapter
from adapters.vision.mapping import MappingError, map_observation
from adapters.vision.query import describe_answer, locate, render_answer
from adapters.vision.synthetic import load_scenario
from memory_engine import MemoryEngine

SCOPE = {"household_id": "H-test", "user_id": "U-test"}
SCENARIO = "T-VISION"


def observation(**overrides):
    base = {
        "observation_id": "OBS1",
        "kind": "visible",
        "object_id": "key",
        "location_id": "desk",
        "occurred_at": "2026-11-28T08:10:00+08:00",
        "recorded_at": "2026-11-28T08:10:00+08:00",
        "evidence_ref": "cam1/001.jpg",
        "scenario_id": SCENARIO,
        **SCOPE,
    }
    base.update(overrides)
    return base


class MapperTests(unittest.TestCase):
    def test_visible_maps_to_first_seen_visual(self):
        event = map_observation(observation())
        self.assertEqual(event["event_id"], "OBS1")
        self.assertEqual(event["event_type"], "first_seen")
        self.assertEqual(event["source_type"], "visual")
        self.assertEqual(event["occurred_at"], "2026-11-28T08:10:00+08:00")
        self.assertEqual(event["recorded_at"], "2026-11-28T08:10:00+08:00")
        self.assertEqual(event["evidence_ref"], "cam1/001.jpg")
        self.assertEqual(event["scenario_id"], SCENARIO)
        self.assertEqual((event["household_id"], event["user_id"]), ("H-test", "U-test"))
        self.assertIsNone(event["supersedes"])
        self.assertIsNone(event["correction"])

    def test_unknown_occurrence_time_stays_null_and_recorded_at_is_preserved(self):
        event = map_observation(observation(
            observation_id="REPORT1",
            kind="user_report",
            location_id="drawer",
            occurred_at=None,
            recorded_at="2026-11-28T09:00:00+08:00",
            evidence_ref=None,
        ))
        self.assertEqual(event["event_type"], "placed")
        self.assertEqual(event["source_type"], "user_report")
        self.assertIsNone(event["occurred_at"])
        self.assertEqual(event["recorded_at"], "2026-11-28T09:00:00+08:00")

    def test_reported_variant_is_allowed_for_user_report_only(self):
        event = map_observation(observation(
            observation_id="REPORT2", kind="user_report", event_type="reported",
            location_id="kitchen",
        ))
        self.assertEqual(event["event_type"], "reported")
        with self.assertRaises(MappingError):
            map_observation(observation(kind="visible", event_type="reported"))

    def test_positive_location_claims_require_location(self):
        with self.assertRaises(MappingError):
            map_observation(observation(location_id=None))
        with self.assertRaises(MappingError):
            map_observation(observation(
                observation_id="R3", kind="user_report", location_id=None,
                occurred_at=None, recorded_at="2026-11-28T09:00:00+08:00",
            ))

    def test_occluded_and_absent_locations_are_optional(self):
        occluded = map_observation(observation(kind="occluded", location_id=None))
        self.assertEqual(occluded["event_type"], "occluded")
        self.assertIsNone(occluded["location_id"])
        removed = map_observation(observation(kind="absent", location_id=None))
        self.assertEqual(removed["event_type"], "removed")

    def test_invalid_kinds_and_timestamps_are_rejected(self):
        with self.assertRaises(MappingError):
            map_observation(observation(kind="teleport"))
        with self.assertRaises(MappingError):
            map_observation(observation(occurred_at=""))
        with self.assertRaises(MappingError):
            map_observation(observation(observation_id=None))

    def test_device_unavailable_allows_null_object(self):
        event = map_observation(observation(
            observation_id="OUT1", kind="device_unavailable", object_id=None,
            location_id=None, occurred_at="2026-11-28T10:00:00+08:00",
        ))
        self.assertEqual(event["event_type"], "device_unavailable")
        self.assertEqual(event["source_type"], "system")
        self.assertIsNone(event["object_id"])

    def test_absent_requires_evidence_ref(self):
        with self.assertRaises(MappingError):
            map_observation(observation(kind="absent", location_id=None, evidence_ref=None))
        with self.assertRaises(MappingError):
            map_observation(observation(kind="absent", location_id=None, evidence_ref="   "))

    def test_absent_rejects_missed_detection_flag(self):
        with self.assertRaises(MappingError):
            map_observation(observation(
                kind="absent", location_id=None, missed_detection=True,
            ))

    def test_absent_rejects_invalid_removal_basis(self):
        for bad_basis in ("missed_detection", "frame_drop", "", "unknown_basis"):
            with self.subTest(removal_basis=bad_basis):
                with self.assertRaises(MappingError):
                    map_observation(observation(
                        kind="absent", location_id=None, removal_basis=bad_basis,
                    ))

    def test_absent_allows_verified_removal_basis_with_evidence(self):
        event = map_observation(observation(
            kind="absent",
            location_id=None,
            removal_basis="hand_interaction",
            evidence_ref="cam1/009.jpg",
        ))
        self.assertEqual(event["event_type"], "removed")
        self.assertEqual(event["source_type"], "visual")
        self.assertEqual(event["evidence_ref"], "cam1/009.jpg")


class AdapterQueryTests(unittest.TestCase):
    def setUp(self):
        self.engine = MemoryEngine()
        self.addCleanup(self.engine.close)
        self.adapter = VisionEventAdapter(self.engine, SCOPE, SCENARIO)

    def ask(self, as_of, object_id="key"):
        answer = locate(self.engine, SCOPE, object_id, knowledge_as_of=as_of)
        return answer, describe_answer(answer, self.adapter.events_by_id)

    def test_ingest_returns_receipt_and_is_idempotent(self):
        first = self.adapter.ingest(observation())
        second = self.adapter.ingest(observation())
        self.assertEqual(first.receipt, second.receipt)
        stored = self.engine.audit_log(SCOPE, object_id="key")
        self.assertEqual([event["event_id"] for event in stored], ["OBS1"])
        self.assertEqual(first.receipt["event_id"], "OBS1")

    def test_occlusion_returns_last_seen_and_unknown_not_current_location(self):
        self.adapter.ingest_all([
            observation(),
            observation(
                observation_id="OBS2", kind="occluded",
                occurred_at="2026-11-28T08:20:00+08:00",
                recorded_at="2026-11-28T08:20:00+08:00",
                evidence_ref="cam1/002.jpg",
            ),
        ])
        answer, report = self.ask("2026-11-28T08:30:00+08:00")

        self.assertEqual(answer["answer_status"], "partial")
        self.assertNotEqual(answer["answer_status"], "supported")
        self.assertEqual(report["claims"][0]["event_type"], "first_seen")
        self.assertEqual(report["claims"][0]["location_id"], "desk")
        self.assertEqual(report["claims"][0]["occurred_at"], "2026-11-28T08:10:00+08:00")
        self.assertEqual(report["claims"][0]["evidence_ref"], "cam1/001.jpg")
        self.assertIn("occluded", [claim["event_type"] for claim in report["claims"]])
        self.assertTrue(any("当前位置未知" in text for text in answer["unknowns"]))
        self.assertTrue(any("被遮挡" in text for text in answer["unknowns"]))
        self.assertEqual(report["memory_revision"], answer["memory_revision"])

    def test_verbal_report_keeps_null_occurrence_time(self):
        self.adapter.ingest_all([
            observation(),
            observation(
                observation_id="OBS2", kind="occluded",
                occurred_at="2026-11-28T08:20:00+08:00",
                recorded_at="2026-11-28T08:20:00+08:00",
            ),
            observation(
                observation_id="REPORT1", kind="user_report", event_type="placed",
                location_id="drawer", occurred_at=None,
                recorded_at="2026-11-28T09:00:00+08:00", evidence_ref=None,
            ),
        ])
        answer, report = self.ask("2026-11-28T09:01:00+08:00")

        report_claim = next(
            claim for claim in report["claims"]
            if claim["source_event_ids"] == ["REPORT1"]
        )
        self.assertEqual(report_claim["event_type"], "placed")
        self.assertEqual(report_claim["location_id"], "drawer")
        self.assertIsNone(report_claim["occurred_at"])
        self.assertNotEqual(report_claim["occurred_at"], "2026-11-28T09:00:00+08:00")
        self.assertEqual(answer["answer_status"], "partial")
        self.assertTrue(any("未见放入 drawer 的视觉确认" == text for text in answer["unknowns"]))

    def test_late_observation_uses_occurred_at_not_recorded_at(self):
        self.adapter.ingest(observation(
            observation_id="LATE1",
            occurred_at="2026-11-28T08:05:00+08:00",
            recorded_at="2026-11-28T09:03:00+08:00",
            location_id="counter",
        ))
        before, _ = self.ask("2026-11-28T09:01:00+08:00")
        self.assertEqual(before["claims"], [])
        self.assertEqual(before["answer_status"], "unknown")

        after, report = self.ask("2026-11-28T09:05:00+08:00")
        self.assertEqual(after["answer_status"], "supported")
        self.assertEqual(report["claims"][0]["source_event_ids"], ["LATE1"])
        self.assertEqual(report["claims"][0]["occurred_at"], "2026-11-28T08:05:00+08:00")

    def test_device_outage_answers_unavailable(self):
        self.adapter.ingest(observation(
            observation_id="OUT1", kind="device_unavailable", object_id=None,
            location_id=None, occurred_at="2026-11-28T10:00:00+08:00",
            recorded_at="2026-11-28T10:00:00+08:00",
        ))
        answer, _ = self.ask("2026-11-28T10:05:00+08:00")
        self.assertEqual(answer["answer_status"], "unavailable")
        self.assertTrue(any("不可用" in text for text in answer["unknowns"]))

    def test_scope_isolation(self):
        self.adapter.ingest(observation())
        other = {"household_id": "H-other", "user_id": "U-other"}
        answer = locate(self.engine, other, "key", knowledge_as_of="2026-11-28T09:00:00+08:00")
        self.assertEqual(answer["answer_status"], "unknown")


class SyntheticScenarioTests(unittest.TestCase):
    def test_scenario_end_to_end(self):
        scenario = load_scenario()
        self.assertEqual(scenario["object_id"], "key")
        self.assertEqual(len(scenario["observations"]), 4)

        engine = MemoryEngine()
        self.addCleanup(engine.close)
        adapter = VisionEventAdapter(engine, scenario["scope"], scenario["scenario_id"])
        receipts = adapter.ingest_all(scenario["observations"])
        self.assertEqual(len(receipts), 4)
        self.assertEqual(
            sorted(item.event["event_id"] for item in receipts),
            ["V1-OBS1", "V1-OBS2", "V1-OBS3", "V1-OBS4"],
        )

        occ, occluded = self._query(engine, adapter, scenario, "V1-Q1")
        self.assertEqual(occ["answer_status"], "partial")
        self.assertTrue(any("当前位置未知" in text for text in occ["unknowns"]))

        verbal, _ = self._query(engine, adapter, scenario, "V1-Q2")
        verbal_claim = next(
            claim for claim in describe_answer(
                verbal, adapter.events_by_id
            )["claims"] if claim["source_event_ids"] == ["V1-OBS3"]
        )
        self.assertIsNone(verbal_claim["occurred_at"])

        late, late_report = self._query(engine, adapter, scenario, "V1-Q3")
        late_claim = next(
            claim for claim in describe_answer(
                late, adapter.events_by_id
            )["claims"] if claim["source_event_ids"] == ["V1-OBS4"]
        )
        self.assertEqual(late_claim["occurred_at"], "2026-11-28T08:05:00+08:00")
        self.assertEqual(late_claim["location_id"], "counter")
        self.assertEqual(late_claim["evidence_ref"], "cam2/001.jpg")
        self.assertTrue(late_report["memory_revision"])

    @staticmethod
    def _query(engine, adapter, scenario, query_id):
        query = next(item for item in scenario["queries"] if item["query_id"] == query_id)
        answer = locate(
            engine, adapter.scope, scenario["object_id"],
            knowledge_as_of=query["knowledge_as_of"],
        )
        return answer, describe_answer(answer, adapter.events_by_id)


class RenderTests(unittest.TestCase):
    def test_render_shows_status_location_time_and_evidence(self):
        report = {
            "answer_status": "partial",
            "claims": [{
                "source_event_ids": ["OBS1"], "object_id": "key",
                "location_id": "desk", "event_type": "first_seen",
                "occurred_at": "2026-11-28T08:10:00+08:00",
                "evidence_ref": "cam1/001.jpg",
            }],
            "unknowns": ["当前位置未知"],
            "memory_revision": "abc",
        }
        text = render_answer(report, "key")
        self.assertIn("partial", text)
        self.assertIn("desk", text)
        self.assertIn("cam1/001.jpg", text)
        self.assertIn("当前位置未知", text)


if __name__ == "__main__":
    unittest.main()
