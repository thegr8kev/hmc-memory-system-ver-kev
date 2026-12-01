"""Unit tests for deterministic question -> object_id resolution."""

import unittest

from query_service.resolver import extract_object_ids, resolve_locate_target


class ResolverTests(unittest.TestCase):
    def test_chinese_and_english_vocabulary(self):
        cases = [
            ("我的车钥匙放哪了？", "key"),
            ("家门钥匙在哪", "key"),
            ("Where are my keys?", "key"),
            ("我的key在哪儿", "key"),
            ("老花镜放在哪了", "glasses"),
            ("Where are my spectacles?", "glasses"),
            ("降压药在哪", "medicine_box"),
            ("药盒放哪里了", "medicine_box"),
            ("Where is the pillbox?", "medicine_box"),
            ("空调遥控器在哪", "remote"),
            ("钱包去哪了", "wallet"),
            ("智能手机在哪里", "phone"),
            ("保温杯放哪了", "cup"),
            ("Where is my mug?", "cup"),
        ]
        for question, expected in cases:
            with self.subTest(question=question):
                res = resolve_locate_target(question)
                self.assertEqual(res, {"status": "resolved", "object_id": expected, "reason": None})

    def test_ascii_word_boundary_prevents_false_positives(self):
        self.assertEqual(extract_object_ids("Where is the monkey?"), [])
        self.assertEqual(extract_object_ids("Check the keypad and keyboard"), [])
        self.assertEqual(extract_object_ids("cupboard"), [])
        self.assertEqual(extract_object_ids("microphone"), [])
        self.assertEqual(
            resolve_locate_target("Where is the monkey?"),
            {"status": "clarify", "object_id": None, "reason": None},
        )

    def test_multiple_objects_require_clarification(self):
        res = resolve_locate_target("钥匙和眼镜在哪")
        self.assertEqual(res["status"], "clarify")
        self.assertIsNone(res["object_id"])
        self.assertEqual(res["reason"], "一次只能查询一件物品，请明确要查找的具体物品")

    def test_pronoun_empty_and_unknown_fall_back_to_default_clarify(self):
        for question in (None, "", "   ", "它放哪儿了？", "书包在哪"):
            with self.subTest(question=question):
                self.assertEqual(
                    resolve_locate_target(question),
                    {"status": "clarify", "object_id": None, "reason": None},
                )

    def test_explicit_object_id_agreement_and_conflict(self):
        self.assertEqual(
            resolve_locate_target("钥匙在哪", explicit_object_id="key"),
            {"status": "resolved", "object_id": "key", "reason": None},
        )
        self.assertEqual(
            resolve_locate_target("它放哪儿了？", explicit_object_id="  key  "),
            {"status": "resolved", "object_id": "key", "reason": None},
        )
        conflict = resolve_locate_target("钥匙在哪", explicit_object_id="glasses")
        self.assertEqual(conflict["status"], "clarify")
        self.assertIsNone(conflict["object_id"])
        self.assertEqual(
            conflict["reason"],
            "问句目标与指定 object_id 不一致或包含多个物品，请明确单一查找目标",
        )
        multi_conflict = resolve_locate_target("钥匙和眼镜在哪", explicit_object_id="key")
        self.assertEqual(multi_conflict["status"], "clarify")
        self.assertIsNone(multi_conflict["object_id"])
        self.assertEqual(
            multi_conflict["reason"],
            "问句目标与指定 object_id 不一致或包含多个物品，请明确单一查找目标",
        )


if __name__ == "__main__":
    unittest.main()
