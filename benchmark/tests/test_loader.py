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


if __name__ == "__main__":
    unittest.main()
