"""Unit and HTTP integration tests for semantic recall, ASR typo tolerance,
dynamic aliases, and instance_id passthrough."""

from __future__ import annotations

import json
import threading
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from memory_engine import MemoryEngine, ValidationError
from query_service.semantic_recall import AliasStore, SemanticRecallResolver
from query_service.server import create_server
from query_service.service import QueryService


class _SpyEngine:
    """Minimal MemoryEngine stub capturing engine_request payloads."""

    def __init__(self) -> None:
        self.calls: list[tuple[dict[str, str], dict]] = []

    def query(self, scope: dict[str, str], request: dict) -> dict:
        self.calls.append((dict(scope), dict(request)))
        return {
            "answer_status": "unknown",
            "claims": [],
            "unknowns": [],
            "memory_revision": "rev-spy",
        }

    def audit_log(self, scope: dict[str, str], *, object_id=None, knowledge_as_of=None):
        return []


class SemanticRecallUnitTests(unittest.TestCase):
    def setUp(self) -> None:
        self.resolver = SemanticRecallResolver()

    def test_asr_homophone_and_single_char_typo_tolerance(self) -> None:
        cases = [
            ("我的车要匙放哪了", "key"),
            ("钥题在哪", "key"),
            ("老花境在哪", "glasses"),
            ("眼境放哪了", "glasses"),
            ("电视摇控器呢", "remote"),
            ("遥空器放哪儿了", "remote"),
            ("早上吃的降压片放哪了", "medicine_box"),
            ("保温壶放哪了", "cup"),
            ("茶缸在哪", "cup"),
            ("前包去哪了", "wallet"),
            ("老人机放哪了", "phone"),
            # Sliding-window 1-char substitution on >=3-char Chinese canonical aliases
            ("我的保温被放哪了", "cup"),
            ("我的老花精在哪", "glasses"),
        ]
        for question, expected_obj in cases:
            with self.subTest(question=question):
                res = self.resolver.resolve(question)
                self.assertEqual(res["status"], "resolved")
                self.assertEqual(res["object_id"], expected_obj)
                self.assertEqual(res["match_mode"], "typo_fuzzy")
                self.assertIsNone(res["reason"])

    def test_colloquial_elder_paraphrase_recall(self) -> None:
        cases = [
            ("平时看报戴的镜子放哪了", "glasses"),
            ("开门锁门那串铁片在哪", "key"),
            ("换台调音量开电视的板子放哪了", "remote"),
            ("每天按时吃的那盒白片子在哪", "medicine_box"),
            ("平时喝水泡茶的壶放哪了", "cup"),
            ("装身份证零钱现金的包在哪", "wallet"),
            ("发微信响铃的机器放哪了", "phone"),
        ]
        for question, expected_obj in cases:
            with self.subTest(question=question):
                res = self.resolver.resolve(question)
                self.assertEqual(res["status"], "resolved")
                self.assertEqual(res["object_id"], expected_obj)
                self.assertEqual(res["match_mode"], "paraphrase")
                self.assertIsNone(res["reason"])

    def test_anti_guessing_vague_and_dual_object_conflicts_return_clarify(self) -> None:
        for vague in ("那个东西在哪", "它放哪儿了", "书包在哪", "帮我找一下东西"):
            with self.subTest(vague=vague):
                res = self.resolver.resolve(vague)
                self.assertEqual(res["status"], "clarify")
                self.assertIsNone(res["object_id"])
                self.assertIsNone(res["match_mode"])

        for multi in (
            "车要匙和老花境都在哪",
            "钥匙和老花境都在哪",
            "看报戴的镜子和开门锁门那串铁片在哪",
        ):
            with self.subTest(multi=multi):
                res = self.resolver.resolve(multi)
                self.assertEqual(res["status"], "clarify")
                self.assertIsNone(res["object_id"])
                self.assertIsNone(res["match_mode"])
                self.assertEqual(
                    res["reason"],
                    "一次只能查询一件物品，请明确要查找的具体物品",
                )

    def test_teammate_vocabulary_and_explicit_object_id_synonym_compatibility(self) -> None:
        self.assertEqual(
            self.resolver.resolve("我的glasses_case在哪"),
            {"status": "resolved", "object_id": "glasses", "reason": None, "match_mode": "exact"},
        )
        self.assertEqual(
            self.resolver.resolve("眼镜盒放哪了"),
            {"status": "resolved", "object_id": "glasses", "reason": None, "match_mode": "exact"},
        )

        # explicit_object_id="keys" agrees with "钥匙" (no conflict!)
        res_keys = self.resolver.resolve("钥匙在哪", explicit_object_id="keys")
        self.assertEqual(res_keys["status"], "resolved")
        self.assertEqual(res_keys["object_id"], "keys")
        self.assertEqual(res_keys["match_mode"], "explicit")

        # explicit_object_id="glasses_case" agrees with "老花镜"
        res_gc = self.resolver.resolve("老花镜在哪", explicit_object_id="glasses_case")
        self.assertEqual(res_gc["status"], "resolved")
        self.assertEqual(res_gc["object_id"], "glasses_case")
        self.assertEqual(res_gc["match_mode"], "explicit")

        # Custom new object_id with pronoun question works cleanly
        res_custom = self.resolver.resolve("它放哪了", explicit_object_id="walking_stick")
        self.assertEqual(res_custom["status"], "resolved")
        self.assertEqual(res_custom["object_id"], "walking_stick")
        self.assertEqual(res_custom["match_mode"], "explicit")

        # Conflicting explicit_object_id still triggers clarify
        res_conflict = self.resolver.resolve("老花镜在哪", explicit_object_id="keys")
        self.assertEqual(res_conflict["status"], "clarify")
        self.assertIsNone(res_conflict["object_id"])

    def test_external_vector_fn_plugin_respects_anti_guessing_gates(self) -> None:
        # Clear single winner
        resolver_ok = SemanticRecallResolver(
            external_vector_fn=lambda q: [("glasses_case", 0.86), ("cup", 0.18)]
        )
        res_ok = resolver_ok.resolve("那个看字用的小玩意")
        self.assertEqual(res_ok["status"], "resolved")
        self.assertEqual(res_ok["object_id"], "glasses")
        self.assertEqual(res_ok["match_mode"], "paraphrase")

        # Low confidence -> clarify
        resolver_low = SemanticRecallResolver(
            external_vector_fn=lambda q: [("key", 0.22), ("cup", 0.05)]
        )
        self.assertEqual(resolver_low.resolve("那个东西在哪")["status"], "clarify")

        # Close tie / two objects above threshold -> clarify
        resolver_tie = SemanticRecallResolver(
            external_vector_fn=lambda q: [("key", 0.72), ("glasses", 0.68)]
        )
        self.assertEqual(resolver_tie.resolve("桌上的两样东西")["status"], "clarify")

    def test_alias_store_scoped_isolation_and_withdrawal(self) -> None:
        store = AliasStore()
        scope_a = {"household_id": "H1", "user_id": "U1"}
        scope_b = {"household_id": "H2", "user_id": "U2"}
        store.add_alias(scope_a, "小红盒", "medicine_box")

        resolver = SemanticRecallResolver(alias_store=store)
        res_a = resolver.resolve("我的小红盒放哪了", scope=scope_a)
        self.assertEqual(res_a["status"], "resolved")
        self.assertEqual(res_a["object_id"], "medicine_box")
        self.assertEqual(res_a["match_mode"], "dynamic_alias")

        # Scope B does not see Scope A's alias
        res_b = resolver.resolve("我的小红盒放哪了", scope=scope_b)
        self.assertEqual(res_b["status"], "clarify")

        # Withdraw immediately takes effect
        self.assertTrue(store.withdraw_alias(scope_a, "小红盒"))
        self.assertFalse(store.withdraw_alias(scope_a, "小红盒"))
        self.assertEqual(resolver.resolve("我的小红盒放哪了", scope=scope_a)["status"], "clarify")


class QueryServiceInstanceIdAndMetaTests(unittest.TestCase):
    def test_instance_id_passthrough_and_validation(self) -> None:
        spy = _SpyEngine()
        service = QueryService(spy)

        answer = service.handle_query(
            {
                "question": "老花境在哪",
                "instance_id": 2,
                "include_resolution_meta": True,
            }
        )
        self.assertEqual(len(spy.calls), 1)
        _, engine_req = spy.calls[0]
        self.assertEqual(engine_req["object_id"], "glasses")
        self.assertEqual(engine_req["instance_id"], 2)
        self.assertEqual(
            answer["resolution"],
            {"matched_object_id": "glasses", "match_mode": "typo_fuzzy"},
        )

        # Default include_resolution_meta=False omits resolution field
        plain = service.handle_query({"question": "老花境在哪"})
        self.assertNotIn("resolution", plain)

        for bad_id in (-1, 0, True, False, "1", 1.5):
            with self.subTest(bad_id=bad_id):
                with self.assertRaises(ValidationError):
                    service.handle_query({"question": "钥匙在哪", "instance_id": bad_id})


class SemanticAndAliasesHTTPTests(unittest.TestCase):
    def setUp(self) -> None:
        self.server = create_server(
            host="127.0.0.1",
            port=0,
            db_path=":memory:",
            seed_demo=True,
            static_dir=None,
            quiet=True,
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        if not self.server.ready_event.wait(timeout=5.0):
            raise RuntimeError("QueryHTTPServer did not become ready in time")
        host, port = self.server.server_address
        self.base_url = f"http://{host}:{port}"

        def cleanup() -> None:
            self.server.shutdown()
            self.thread.join(timeout=5.0)
            self.server.server_close()

        self.addCleanup(cleanup)

    @staticmethod
    def http_json(url: str, *, method: str = "GET", body: dict | None = None):
        headers = {}
        data = None
        if body is not None:
            data = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        req = Request(url, data=data, headers=headers, method=method)
        try:
            with urlopen(req, timeout=5.0) as resp:
                raw = resp.read().decode("utf-8")
                return resp.status, json.loads(raw) if raw else None
        except HTTPError as exc:
            with exc:
                raw = exc.read().decode("utf-8")
                return exc.code, json.loads(raw) if raw else None

    def test_http_dynamic_alias_register_query_and_withdraw_lifecycle(self) -> None:
        scope = {"household_id": "H6", "user_id": "U6"}

        # Before registering alias -> clarify
        status, before = self.http_json(
            f"{self.base_url}/api/query",
            method="POST",
            body={
                "scope": scope,
                "question": "我的铜串串放哪了",
                "knowledge_as_of": "2026-11-28T09:05:00+08:00",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(before["answer_status"], "clarify")

        # Register "铜串串" -> "key" via POST /api/aliases
        status, added = self.http_json(
            f"{self.base_url}/api/aliases",
            method="POST",
            body={
                "action": "add",
                "scope": scope,
                "alias": "铜串串",
                "object_id": "key",
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(added["ok"])
        self.assertEqual(added["alias"], "铜串串")
        self.assertEqual(added["object_id"], "key")

        # Verify GET /api/aliases returns registered alias
        qs = urlencode(scope)
        status, listed = self.http_json(f"{self.base_url}/api/aliases?{qs}")
        self.assertEqual(status, 200)
        self.assertEqual(listed["scope"], scope)
        self.assertTrue(
            any(a["alias"] == "铜串串" and a["object_id"] == "key" for a in listed["aliases"])
        )

        # Query "我的铜串串放哪了" now resolves to real key location (kitchen)
        status, resolved = self.http_json(
            f"{self.base_url}/api/query",
            method="POST",
            body={
                "scope": scope,
                "question": "我的铜串串放哪了",
                "knowledge_as_of": "2026-11-28T09:05:00+08:00",
                "include_resolution_meta": True,
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(resolved["answer_status"], "supported")
        self.assertEqual(resolved["claims"][0]["object_id"], "key")
        self.assertEqual(resolved["claims"][0]["location_id"], "kitchen")
        self.assertEqual(
            resolved["resolution"],
            {"matched_object_id": "key", "match_mode": "dynamic_alias"},
        )

        # Withdraw "铜串串" via POST /api/aliases
        status, withdrawn = self.http_json(
            f"{self.base_url}/api/aliases",
            method="POST",
            body={
                "action": "withdraw",
                "scope": scope,
                "alias": "铜串串",
            },
        )
        self.assertEqual(status, 200)
        self.assertTrue(withdrawn["removed"])

        # After withdrawal -> clarify again
        status, after = self.http_json(
            f"{self.base_url}/api/query",
            method="POST",
            body={
                "scope": scope,
                "question": "我的铜串串放哪了",
                "knowledge_as_of": "2026-11-28T09:05:00+08:00",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(after["answer_status"], "clarify")

    def test_http_asr_typo_and_paraphrase_end_to_end_query(self) -> None:
        scope = {"household_id": "H6", "user_id": "U6"}
        for question, expected_mode in (
            ("我的车要匙放哪了", "typo_fuzzy"),
            ("开门锁门那串铁片在哪", "paraphrase"),
        ):
            with self.subTest(question=question):
                status, data = self.http_json(
                    f"{self.base_url}/api/query",
                    method="POST",
                    body={
                        "scope": scope,
                        "question": question,
                        "knowledge_as_of": "2026-11-28T09:05:00+08:00",
                        "include_resolution_meta": True,
                    },
                )
                self.assertEqual(status, 200)
                self.assertEqual(data["answer_status"], "supported")
                self.assertEqual(data["claims"][0]["object_id"], "key")
                self.assertEqual(data["claims"][0]["location_id"], "kitchen")
                self.assertEqual(
                    data["resolution"],
                    {"matched_object_id": "key", "match_mode": expected_mode},
                )

    def test_http_instance_id_and_alias_bad_requests_return_400(self) -> None:
        # Valid instance_id succeeds with real MemoryEngine
        status, ok_data = self.http_json(
            f"{self.base_url}/api/query",
            method="POST",
            body={
                "scope": {"household_id": "H6", "user_id": "U6"},
                "question": "钥匙在哪",
                "instance_id": 1,
                "knowledge_as_of": "2026-11-28T09:05:00+08:00",
            },
        )
        self.assertEqual(status, 200)
        self.assertEqual(ok_data["answer_status"], "supported")

        # Invalid instance_id values -> 400 BAD_REQUEST
        for bad_instance_id in (-1, 0, True, False, "1"):
            with self.subTest(bad_instance_id=bad_instance_id):
                status, err = self.http_json(
                    f"{self.base_url}/api/query",
                    method="POST",
                    body={"question": "钥匙在哪", "instance_id": bad_instance_id},
                )
                self.assertEqual(status, 400)
                self.assertEqual(err["error"]["code"], "BAD_REQUEST")

        # Invalid POST /api/aliases payloads -> 400 BAD_REQUEST
        for bad_payload in (
            {"action": "invalid", "alias": "小红盒", "object_id": "medicine_box"},
            {"action": "add", "alias": "", "object_id": "medicine_box"},
            {"action": "add", "alias": "小红盒"},
            {"action": "withdraw", "alias": "   "},
            {"action": "add", "scope": {"household_id": "", "user_id": "U1"}, "alias": "小红盒", "object_id": "medicine_box"},
        ):
            with self.subTest(bad_payload=bad_payload):
                status, err = self.http_json(
                    f"{self.base_url}/api/aliases",
                    method="POST",
                    body=bad_payload,
                )
                self.assertEqual(status, 400)
                self.assertEqual(err["error"]["code"], "BAD_REQUEST")

        # Partial query params on GET /api/aliases -> 400 BAD_REQUEST
        status, err = self.http_json(f"{self.base_url}/api/aliases?household_id=H-V1")
        self.assertEqual(status, 400)
        self.assertEqual(err["error"]["code"], "BAD_REQUEST")


if __name__ == "__main__":
    unittest.main()
