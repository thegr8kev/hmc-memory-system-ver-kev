"""Unit tests for the home-memory-companion (HMC) bridge package."""

from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from adapters.hmc_bridge import (
    AliasRegistry,
    HmcBridgeAdapter,
    HmcBridgeError,
    SlotValidator,
    normalize_hmc_timestamp,
    render_spoken_answer,
    slot_label,
    to_canonical_object_id,
    to_hmc_object_id,
    validate_evidence_path,
)
from memory_engine import MemoryEngine


INTERNAL_ENUMS = (
    "supported",
    "partial",
    "unknown",
    "clarify",
    "unavailable",
    "first_seen",
    "placed",
    "removed",
    "occluded",
    "unseparated",
    "reported",
    "user_report",
    "device_unavailable",
    "entry.cabinet.top",
    "living.coffee.top",
    "dining.table.top",
)


class TestVocabAndAliases(unittest.TestCase):
    def test_bidirectional_vocab_mapping_and_slot_labels(self):
        self.assertEqual(to_canonical_object_id("keys"), "key")
        self.assertEqual(to_canonical_object_id("glasses_case"), "glasses")
        self.assertEqual(to_canonical_object_id("medicine_box"), "medicine_box")
        self.assertEqual(to_hmc_object_id("key"), "keys")
        self.assertEqual(to_hmc_object_id("glasses"), "glasses_case")
        self.assertEqual(slot_label("entry.cabinet.top"), "玄关柜台面")
        self.assertEqual(slot_label("living.coffee.top"), "客厅茶几")
        self.assertEqual(slot_label("dining.table.top"), "餐桌")
        self.assertEqual(slot_label("kitchen"), "厨房台面")

    def test_slot_validator_rejects_fabricated_slot(self):
        validator = SlotValidator(["entry.cabinet.top", "living.coffee.top"])
        self.assertEqual(validator.validate("entry.cabinet.top"), "entry.cabinet.top")
        self.assertIsNone(validator.validate(None, required=False))
        with self.assertRaises(ValueError):
            validator.validate("bedroom.secret.shelf")
        with self.assertRaises(ValueError):
            validator.validate(None, required=True)

    def test_alias_registry_add_resolve_withdraw_and_audit(self):
        registry = AliasRegistry()
        self.assertEqual(registry.resolve("keys"), "key")
        self.assertIsNone(registry.resolve("老花镜"))

        registry.add_alias("老花镜", "glasses_case", recorded_at="2026-12-03T08:00:00+08:00")
        self.assertEqual(registry.resolve("老花镜"), "glasses")

        registry.withdraw_alias("老花镜", recorded_at="2026-12-03T08:30:00+08:00")
        self.assertIsNone(registry.resolve("老花镜"))

        self.assertEqual(len(registry.history), 2)
        self.assertEqual(registry.history[0]["action"], "add")
        self.assertEqual(registry.history[0]["canonical_object_id"], "glasses")
        self.assertEqual(registry.history[1]["action"], "withdraw")
        self.assertTrue(registry.history[1]["existed"])


class TestTimestampAndEvidence(unittest.TestCase):
    def test_normalize_hmc_timestamp_wall_clock_and_minutes(self):
        self.assertEqual(
            normalize_hmc_timestamp("2026-12-03T08:10:00"),
            "2026-12-03T08:10:00+08:00",
        )
        self.assertEqual(
            normalize_hmc_timestamp("2026-12-03T09:00"),
            "2026-12-03T09:00:00+08:00",
        )
        self.assertEqual(
            normalize_hmc_timestamp("2026-12-03T08:10:00+08:00"),
            "2026-12-03T08:10:00+08:00",
        )
        self.assertEqual(
            normalize_hmc_timestamp("2026-12-03T00:10:00Z"),
            "2026-12-03T00:10:00Z",
        )
        self.assertIsNone(normalize_hmc_timestamp(None))

    def test_validate_evidence_path_blocks_traversal_absolute_unc_and_outside_roots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            evidence_dir = root / "evidence"
            evidence_dir.mkdir()
            photo = evidence_dir / "keys_01.jpg"
            photo.write_bytes(b"fake-jpeg")

            rel, status = validate_evidence_path(
                "evidence/keys_01.jpg",
                repo_root=root,
                allowed_roots=[evidence_dir],
                must_exist=True,
            )
            self.assertEqual((rel, status), ("evidence/keys_01.jpg", "ok"))

            self.assertEqual(
                validate_evidence_path("../secret.jpg", repo_root=root),
                (None, "path_traversal"),
            )
            self.assertEqual(
                validate_evidence_path("evidence/../../secret.jpg", repo_root=root),
                (None, "path_traversal"),
            )
            self.assertEqual(
                validate_evidence_path("C:\\Windows\\win.ini", repo_root=root),
                (None, "absolute_path"),
            )
            self.assertEqual(
                validate_evidence_path("/etc/passwd", repo_root=root),
                (None, "absolute_path"),
            )
            self.assertEqual(
                validate_evidence_path("\\\\server\\share\\a.jpg", repo_root=root),
                (None, "unc_path"),
            )
            self.assertEqual(
                validate_evidence_path(
                    "other/a.jpg",
                    repo_root=root,
                    allowed_roots=[evidence_dir],
                ),
                (None, "outside_allowed_roots"),
            )
            self.assertEqual(
                validate_evidence_path(
                    "evidence/missing.jpg",
                    repo_root=root,
                    allowed_roots=[evidence_dir],
                    must_exist=True,
                ),
                (None, "missing_file"),
            )


class TestHmcBridgeAdapter(unittest.TestCase):
    def setUp(self):
        self.engine = MemoryEngine(":memory:")
        self.scope = {"household_id": "H-HMC", "user_id": "U-ELDER"}
        self.allowed_slots = [
            "entry.cabinet.top",
            "living.coffee.top",
            "dining.table.top",
        ]
        self.adapter = HmcBridgeAdapter(
            self.engine,
            self.scope,
            allowed_slots=self.allowed_slots,
        )

    def tearDown(self):
        self.engine.close()

    def test_ingest_visual_maps_class_slot_timestamp_and_sidecar_bbox(self):
        res = self.adapter.ingest_visual(
            event_id="E-VIS-1",
            cls="keys",
            action="placed",
            slot_id="entry.cabinet.top",
            ts="2026-12-03T08:10:00",
            evidence_path="evidence/keys_0810.jpg",
            bbox=[120, 80, 210, 150],
            score=0.94,
            track_id="trk-7",
        )
        self.assertTrue(res["ingested"])
        event = res["event"]
        self.assertEqual(event["object_id"], "key")
        self.assertEqual(event["location_id"], "entry.cabinet.top")
        self.assertEqual(event["occurred_at"], "2026-12-03T08:10:00+08:00")
        self.assertEqual(event["recorded_at"], "2026-12-03T08:10:00+08:00")
        self.assertNotIn("bbox", event)

        meta = self.adapter.evidence_metadata["E-VIS-1"]
        self.assertEqual(meta["bbox"], [120, 80, 210, 150])
        self.assertEqual(meta["score"], 0.94)
        self.assertEqual(meta["track_id"], "trk-7")

        ans = self.engine.query(
            self.scope,
            {
                "intent": "locate",
                "object_id": "key",
                "knowledge_as_of": "2026-12-03T08:15:00+08:00",
            },
        )
        self.assertEqual(ans["answer_status"], "supported")
        self.assertEqual(ans["claims"][0]["location_id"], "entry.cabinet.top")

    def test_removed_gate_blocks_missed_detection_and_missing_evidence(self):
        with self.assertRaises(HmcBridgeError):
            self.adapter.ingest_visual(
                event_id="E-REM-BAD-1",
                cls="keys",
                action="removed",
                ts="2026-12-03T08:20:00",
                evidence_path="evidence/rem.jpg",
                removal_basis="missed_detection",
            )
        with self.assertRaises(HmcBridgeError):
            self.adapter.ingest_visual(
                event_id="E-REM-BAD-2",
                cls="keys",
                action="removed",
                ts="2026-12-03T08:20:00",
                evidence_path=None,
                removal_basis="hand_interaction",
            )

    def test_removed_gate_allows_valid_basis_and_evidence(self):
        self.adapter.ingest_visual(
            event_id="E-VIS-1",
            cls="glasses_case",
            action="first_seen",
            slot_id="living.coffee.top",
            ts="2026-12-03T08:00:00",
        )
        res = self.adapter.ingest_visual(
            event_id="E-REM-OK",
            cls="glasses_case",
            action="removed",
            slot_id=None,
            ts="2026-12-03T08:20:00",
            evidence_path="evidence/glasses_removed.jpg",
            removal_basis="hand_interaction",
        )
        self.assertTrue(res["ingested"])
        self.assertIsNone(res["event"]["location_id"])

    def test_unseparated_and_non_default_instance_id_mapping(self):
        event = self.adapter.to_a0_event(
            event_id="E-UNSEP-1",
            cls="cup",
            action="unseparated",
            slot_id="dining.table.top",
            ts="2026-12-03T09:15:00",
            instance_id=2,
        )
        self.assertEqual(event["event_type"], "unseparated")
        self.assertEqual(event["object_id"], "cup")
        self.assertEqual(event["instance_id"], 2)

        res = self.adapter.ingest_visual(
            event_id="E-UNSEP-1",
            cls="cup",
            action="unseparated",
            slot_id="dining.table.top",
            ts="2026-12-03T09:15:00",
            instance_id=2,
        )
        if HmcBridgeAdapter.engine_supports_unseparated():
            self.assertTrue(res["ingested"])
        else:
            self.assertFalse(res["ingested"])
            self.assertEqual(res["reason"], "engine_unsupported_event_type")
            self.assertEqual(res["event"]["event_type"], "unseparated")

    def test_ingest_confirmed_speech_blocks_unconfirmed_and_preserves_null_occurred_at(self):
        rejected = self.adapter.ingest_confirmed_speech(
            event_id="E-SP-NO",
            cls="keys",
            slot_id="living.coffee.top",
            agreed=False,
            recorded_at="2026-12-03T09:00",
            raw_utterance="我好像放茶几了",
        )
        self.assertEqual(rejected, {"ingested": False, "reason": "not_confirmed"})
        self.assertEqual(len(self.adapter.rejected_speech_log), 1)
        self.assertEqual(self.engine.audit_log(self.scope), [])

        accepted = self.adapter.ingest_confirmed_speech(
            event_id="E-SP-YES",
            cls="keys",
            slot_id="living.coffee.top",
            agreed=True,
            recorded_at="2026-12-03T09:00",
        )
        self.assertTrue(accepted["ingested"])
        self.assertIsNone(accepted["event"]["occurred_at"])
        self.assertEqual(accepted["event"]["recorded_at"], "2026-12-03T09:00:00+08:00")
        self.assertEqual(accepted["event"]["source_type"], "user_report")

    def test_medication_intake_requires_self_report(self):
        rejected = self.adapter.ingest_confirmed_speech(
            event_id="E-MED-NO",
            cls="medicine_box",
            slot_id="dining.table.top",
            agreed=True,
            recorded_at="2026-12-03T08:30",
            is_medication_intake=True,
            self_report=False,
        )
        self.assertFalse(rejected["ingested"])
        self.assertEqual(rejected["reason"], "medication_requires_self_report")
        self.assertEqual(self.engine.audit_log(self.scope), [])

    def test_path_traversal_rejected_during_ingest_visual(self):
        with self.assertRaises(HmcBridgeError):
            self.adapter.ingest_visual(
                event_id="E-BAD-PATH",
                cls="keys",
                action="placed",
                slot_id="entry.cabinet.top",
                ts="2026-12-03T08:10:00",
                evidence_path="../../etc/passwd",
            )

    def test_device_unavailable_event_maps_to_system_and_unavailable_answer(self):
        res = self.adapter.ingest_visual(
            event_id="E-SYS-1",
            cls=None,
            action="device_unavailable",
            slot_id=None,
            ts="2026-12-03T10:00:00",
        )
        self.assertTrue(res["ingested"])
        self.assertEqual(res["event"]["source_type"], "system")
        self.assertIsNone(res["event"]["object_id"])
        ans = self.engine.query(
            self.scope,
            {
                "intent": "locate",
                "object_id": "key",
                "knowledge_as_of": "2026-12-03T10:05:00+08:00",
            },
        )
        self.assertEqual(ans["answer_status"], "unavailable")

    def test_custom_alias_used_in_ingest_visual_and_speech(self):
        self.adapter.alias_registry.add_alias(
            "老花镜", "glasses_case", recorded_at="2026-12-03T08:00:00+08:00"
        )
        res = self.adapter.ingest_confirmed_speech(
            event_id="E-ALIAS-1",
            cls="老花镜",
            slot_id="living.coffee.top",
            agreed=True,
            recorded_at="2026-12-03T08:05",
        )
        self.assertTrue(res["ingested"])
        self.assertEqual(res["event"]["object_id"], "glasses")


class TestSpokenAnswerRendering(unittest.TestCase):
    def _assert_no_internal_enums(self, text: str):
        for token in INTERNAL_ENUMS:
            self.assertNotIn(token, text, f"internal enum leaked into spoken_text: {token}")

    def test_render_supported_with_existing_and_missing_photo_on_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "evidence").mkdir()
            (root / "evidence" / "ok.jpg").write_bytes(b"img")

            answer = {
                "answer_status": "supported",
                "claims": [
                    {
                        "source_event_ids": ["E1"],
                        "object_id": "key",
                        "location_id": "entry.cabinet.top",
                        "event_type": "placed",
                        "occurred_at": "2026-12-03T08:10:00+08:00",
                    }
                ],
                "unknowns": [],
            }

            with_photo = render_spoken_answer(
                answer,
                repo_root=root,
                check_photo_on_disk=True,
                evidence_refs_by_event={"E1": "evidence/ok.jpg"},
            )
            self.assertEqual(with_photo["answer_status"], "supported")
            self.assertEqual(with_photo["usable_evidence_refs"], ["evidence/ok.jpg"])
            self.assertIn("钥匙", with_photo["spoken_text"])
            self.assertIn("玄关柜台面", with_photo["spoken_text"])
            self.assertIn("照片", with_photo["spoken_text"])
            self._assert_no_internal_enums(with_photo["spoken_text"])

            missing_photo = render_spoken_answer(
                answer,
                repo_root=root,
                check_photo_on_disk=True,
                evidence_refs_by_event={"E1": "evidence/deleted.jpg"},
            )
            self.assertEqual(missing_photo["usable_evidence_refs"], [])
            self.assertNotIn("照片", missing_photo["spoken_text"])
            self._assert_no_internal_enums(missing_photo["spoken_text"])

    def test_render_partial_occluded_removed_conflict_and_unseparated(self):
        occluded = render_spoken_answer(
            {
                "answer_status": "partial",
                "claims": [
                    {
                        "source_event_ids": ["E1"],
                        "object_id": "glasses",
                        "location_id": "living.coffee.top",
                        "event_type": "first_seen",
                        "occurred_at": "2026-12-03T08:00:00+08:00",
                    },
                    {
                        "source_event_ids": ["E2"],
                        "object_id": "glasses",
                        "location_id": None,
                        "event_type": "occluded",
                        "occurred_at": "2026-12-03T08:15:00+08:00",
                    },
                ],
                "unknowns": ["08:15 被遮挡后当前位置未知", "当前位置未知"],
            }
        )
        self.assertIn("遮挡", occluded["spoken_text"])
        self.assertIn("客厅茶几", occluded["spoken_text"])
        self._assert_no_internal_enums(occluded["spoken_text"])

        removed = render_spoken_answer(
            {
                "answer_status": "partial",
                "claims": [
                    {
                        "source_event_ids": ["E1"],
                        "object_id": "medicine_box",
                        "location_id": "dining.table.top",
                        "event_type": "placed",
                        "occurred_at": "2026-12-03T08:00:00+08:00",
                    },
                    {
                        "source_event_ids": ["E2"],
                        "object_id": "medicine_box",
                        "location_id": None,
                        "event_type": "removed",
                        "occurred_at": "2026-12-03T08:25:00+08:00",
                    },
                ],
                "unknowns": ["08:25 被移走后当前位置未知"],
            }
        )
        self.assertIn("拿走", removed["spoken_text"])
        self.assertIn("餐桌", removed["spoken_text"])
        self._assert_no_internal_enums(removed["spoken_text"])

        conflict = render_spoken_answer(
            {
                "answer_status": "partial",
                "claims": [
                    {
                        "source_event_ids": ["E1"],
                        "object_id": "key",
                        "location_id": "entry.cabinet.top",
                        "event_type": "placed",
                        "occurred_at": "2026-12-03T08:10:00+08:00",
                    },
                    {
                        "source_event_ids": ["E2"],
                        "object_id": "key",
                        "location_id": "living.coffee.top",
                        "event_type": "reported",
                        "occurred_at": None,
                    },
                ],
                "unknowns": ["口述与视觉未对齐"],
            }
        )
        self.assertIn("玄关柜台面", conflict["spoken_text"])
        self.assertIn("客厅茶几", conflict["spoken_text"])
        self._assert_no_internal_enums(conflict["spoken_text"])

        unseparated = render_spoken_answer(
            {
                "answer_status": "partial",
                "claims": [
                    {
                        "source_event_ids": ["E3"],
                        "object_id": "cup",
                        "location_id": "dining.table.top",
                        "event_type": "unseparated",
                        "occurred_at": "2026-12-03T09:00:00+08:00",
                    }
                ],
                "unknowns": [],
            }
        )
        self.assertIn("水杯", unseparated["spoken_text"])
        self.assertIn("分不清", unseparated["spoken_text"])
        self._assert_no_internal_enums(unseparated["spoken_text"])

    def test_render_unknown_clarify_and_unavailable(self):
        unknown = render_spoken_answer(
            {"answer_status": "unknown", "claims": [], "unknowns": ["无 key 的可用记录"]},
            object_id="key",
        )
        self.assertEqual(unknown["answer_status"], "unknown")
        self.assertIn("钥匙", unknown["spoken_text"])
        self._assert_no_internal_enums(unknown["spoken_text"])

        clarify = render_spoken_answer(
            {"answer_status": "clarify", "claims": [], "unknowns": ["请明确要查找的物品实例"]}
        )
        self.assertEqual(clarify["answer_status"], "clarify")
        self.assertIn("哪件东西", clarify["spoken_text"])
        self._assert_no_internal_enums(clarify["spoken_text"])

        unavailable = render_spoken_answer(
            {
                "answer_status": "unavailable",
                "claims": [],
                "unknowns": ["视觉设备不可用，无法确认 key 当前位置"],
            },
            object_id="key",
        )
        self.assertEqual(unavailable["answer_status"], "unavailable")
        self.assertIn("摄像头暂时连不上", unavailable["spoken_text"])
        self._assert_no_internal_enums(unavailable["spoken_text"])


if __name__ == "__main__":
    unittest.main()
