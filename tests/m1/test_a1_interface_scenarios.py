"""Three A1 interface scenarios, driven by synthetic fixtures.

Each test calls MemoryEngine.ingest and MemoryEngine.query directly.
"""

import json
from pathlib import Path
from unittest import TestCase

from memory_engine import ConflictError, MemoryEngine, ValidationError


FIXTURES = Path(__file__).resolve().parent / "fixtures"


def load_fixture(name):
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def by_id(events):
    return {event["event_id"]: event for event in events}


def locate(engine, scope, object_id, knowledge_as_of):
    return engine.query(scope, {
        "intent": "locate",
        "object_id": object_id,
        "knowledge_as_of": knowledge_as_of,
    })


def claim_sources(answer):
    return [claim["source_event_ids"][0] for claim in answer["claims"]]


class A1InterfaceScenarioTests(TestCase):
    def test_last_visual_observation_cites_its_source_and_evidence(self):
        case = load_fixture("last_observation.json")
        scope = case["scope"]
        events = by_id(case["events"])
        expect = case["expect"]
        winner = events[expect["last_visual_event_id"]]

        with MemoryEngine() as engine:
            for event in case["events"]:
                engine.ingest(scope, event)
            answer = locate(engine, scope, case["object_id"], case["knowledge_as_of"])
            state = engine.get_state(scope, case["object_id"])
            stored = by_id(engine.audit_log(scope, object_id=case["object_id"]))

        self.assertEqual(answer["answer_status"], expect["answer_status"])
        self.assertEqual(answer["unknowns"], [])
        self.assertEqual(claim_sources(answer), expect["cited_event_ids"])
        self.assertEqual(state["visibility"], "visible")
        self.assertFalse(state["conflict"])
        self.assertEqual(state["last_visual"]["event_id"], winner["event_id"])
        self.assertEqual(state["last_visual"]["location_id"], winner["location_id"])
        self.assertEqual(state["last_visual"]["source_type"], "visual")
        self.assertEqual(state["last_visual"]["evidence_ref"], winner["evidence_ref"])
        self.assertNotEqual(case["events"][-1]["event_id"], winner["event_id"])

        for claim in answer["claims"]:
            self.assertEqual(len(claim["source_event_ids"]), 1)
            source = events[claim["source_event_ids"][0]]
            self.assertEqual(claim["object_id"], source["object_id"])
            self.assertEqual(claim["location_id"], source["location_id"])
            self.assertEqual(claim["event_type"], source["event_type"])
            self.assertEqual(claim["occurred_at"], source["occurred_at"])
            self.assertEqual(stored[source["event_id"]]["evidence_ref"], source["evidence_ref"])
            self.assertEqual(stored[source["event_id"]]["source_type"], source["source_type"])

        desk = answer["claims"][0]
        self.assertEqual(desk["source_event_ids"], [winner["event_id"]])
        self.assertEqual(desk["location_id"], "desk")
        self.assertEqual(stored[winner["event_id"]]["evidence_ref"], "cam-study/frame-0840.jpg")
        for event_id in expect["unseen_in_answer_event_ids"]:
            self.assertIn(event_id, stored)
            self.assertNotIn(event_id, claim_sources(answer))
        self.assertNotEqual(state["last_visual"]["event_id"], events["MR-DRAWER"]["event_id"])
        self.assertEqual(stored["MR-DRAWER"]["location_id"], "drawer")
        self.assertEqual(stored["MV-SOFA"]["evidence_ref"], "cam-hall/frame-late.jpg")

    def test_occlusion_returns_last_seen_and_unknown_current_location(self):
        case = load_fixture("occlusion.json")
        scope = case["scope"]
        events = by_id(case["events"])
        before = case["before_occlusion"]
        after = case["after_occlusion"]
        last_seen = events[after["last_seen_event_id"]]
        occlusion = events[after["occlusion_event_id"]]
        cutoff = before["ingest_until_event_id"]
        prior = []
        for event in case["events"]:
            prior.append(event)
            if event["event_id"] == cutoff:
                break
        self.assertEqual(prior[-1]["event_id"], last_seen["event_id"])
        self.assertNotIn(occlusion["event_id"], by_id(prior))

        with MemoryEngine() as engine:
            for event in prior:
                engine.ingest(scope, event)
            visible = locate(engine, scope, case["object_id"], before["knowledge_as_of"])
            self.assertEqual(engine.get_state(scope, case["object_id"])["visibility"], "visible")
            engine.ingest(scope, occlusion)
            hidden = locate(engine, scope, case["object_id"], after["knowledge_as_of"])
            state = engine.get_state(scope, case["object_id"])
            stored = by_id(engine.audit_log(scope, object_id=case["object_id"]))

        self.assertEqual(visible["answer_status"], "supported")
        self.assertEqual(visible["unknowns"], [])
        self.assertEqual(claim_sources(visible), [last_seen["event_id"]])
        self.assertEqual(visible["claims"][0]["location_id"], last_seen["location_id"])

        self.assertEqual(hidden["answer_status"], "partial")
        self.assertNotEqual(hidden["answer_status"], "supported")
        self.assertEqual(hidden["unknowns"], after["unknowns"])
        self.assertIn("当前位置未知", hidden["unknowns"])
        self.assertEqual(claim_sources(hidden), [last_seen["event_id"], occlusion["event_id"]])
        self.assertEqual(state["visibility"], "occluded")
        self.assertEqual(state["last_visual"]["event_id"], last_seen["event_id"])
        self.assertEqual(state["last_visual"]["location_id"], "tray")
        self.assertEqual(state["last_visual"]["evidence_ref"], last_seen["evidence_ref"])

        historical = [
            claim for claim in hidden["claims"] if claim["location_id"] == last_seen["location_id"]
        ]
        self.assertEqual(historical, [{
            "source_event_ids": [last_seen["event_id"]],
            "object_id": case["object_id"],
            "location_id": last_seen["location_id"],
            "event_type": "placed",
            "occurred_at": last_seen["occurred_at"],
        }])
        occlusion_claim = hidden["claims"][1]
        self.assertEqual(occlusion_claim["source_event_ids"], [occlusion["event_id"]])
        self.assertEqual(occlusion_claim["event_type"], "occluded")
        self.assertIsNone(occlusion_claim["location_id"])
        self.assertIn("OC-HOOK", stored)
        self.assertNotIn("OC-HOOK", claim_sources(hidden))
        self.assertEqual(stored[occlusion["event_id"]]["evidence_ref"], occlusion["evidence_ref"])

    def test_same_event_replay_returns_original_receipt_without_rewriting(self):
        case = load_fixture("idempotency.json")
        scope = case["scope"]
        original = case["event"]

        with MemoryEngine() as engine:
            receipt = engine.ingest(scope, original)
            before = locate(engine, scope, case["object_id"], case["knowledge_as_of"])
            replayed = json.loads(json.dumps(original, ensure_ascii=False))
            reordered = dict(reversed(list(original.items())))
            self.assertEqual(engine.ingest(scope, replayed), receipt)
            self.assertEqual(engine.ingest(scope, reordered), receipt)
            stored = engine.audit_log(scope, object_id=case["object_id"])
            self.assertEqual(len(stored), 1)
            self.assertEqual(receipt, {
                "event_id": original["event_id"],
                "recorded_at": stored[0]["recorded_at"],
            })
            self.assertEqual(stored[0]["evidence_ref"], original["evidence_ref"])
            self.assertEqual(stored[0]["location_id"], original["location_id"])
            self.assertEqual(locate(engine, scope, case["object_id"], case["knowledge_as_of"]), before)

            for changes in case["conflicts"]:
                with self.subTest(changes=changes):
                    with self.assertRaises(ConflictError) as caught:
                        engine.ingest(scope, {**original, **changes})
                    self.assertIn("different payload", str(caught.exception))
                    again = engine.audit_log(scope, object_id=case["object_id"])
                    self.assertEqual(len(again), 1)
                    self.assertEqual(again[0]["evidence_ref"], original["evidence_ref"])
                    self.assertEqual(again[0]["location_id"], original["location_id"])
                    self.assertEqual(
                        locate(engine, scope, case["object_id"], case["knowledge_as_of"]), before
                    )

    def test_counterexample_rejects_invalid_source_and_future_record(self):
        case = load_fixture("counterexample.json")
        scope = case["scope"]
        visible = case["visible_event"]
        future = case["future_event"]

        with MemoryEngine() as engine:
            engine.ingest(scope, visible)
            with self.assertRaises(ValidationError) as caught:
                engine.ingest(scope, case["invalid_source_event"])
            self.assertIn("source_type", str(caught.exception))
            self.assertEqual(
                [row["event_id"] for row in engine.audit_log(scope)], [visible["event_id"]]
            )

            early = locate(engine, scope, case["object_id"], case["early_knowledge_as_of"])
            engine.ingest(scope, future)
            still_early = locate(engine, scope, case["object_id"], case["early_knowledge_as_of"])
            later = locate(engine, scope, case["object_id"], case["later_knowledge_as_of"])

        self.assertEqual(still_early, early)
        self.assertEqual(claim_sources(still_early), [visible["event_id"]])
        self.assertEqual(still_early["claims"][0]["location_id"], visible["location_id"])
        self.assertNotIn(future["event_id"], claim_sources(still_early))
        self.assertNotIn(future["location_id"], [claim["location_id"] for claim in still_early["claims"]])
        self.assertNotIn(case["invalid_source_event"]["event_id"], claim_sources(still_early))
        self.assertEqual(later["answer_status"], "supported")
        self.assertEqual(claim_sources(later), [future["event_id"]])
        self.assertEqual(later["claims"][0]["location_id"], future["location_id"])
        self.assertNotEqual(later["memory_revision"], early["memory_revision"])
