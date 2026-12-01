"""Seed demo data (vision sample scenario + A0 golden trajectory events)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from adapters.vision.adapter import VisionEventAdapter
from adapters.vision.synthetic import load_scenario
from memory_engine import ForgottenRecordError

REPO_ROOT = Path(__file__).resolve().parent.parent
GOLDEN_EVENTS_PATH = REPO_ROOT / "spec" / "golden" / "events.jsonl"
T5_FORGET_SCOPE = {"household_id": "H5", "user_id": "U5"}


def seed_demo_data(engine) -> dict[str, Any]:
    """Load bundled vision sample and golden trajectory events into ``engine``.

    1. Imports ``adapters/vision/samples/key_scenario.json`` via ``VisionEventAdapter``
       into scope ``H-V1 / U-V1``.
    2. Imports ``spec/golden/events.jsonl`` line-by-line into each event's scope
       (``H1/U1``, ``H3/U3``, ``H5/U5``, ``H6/U6``), and forgets ``key`` in
       ``H5/U5`` immediately after ingesting ``E9`` to restore T5 deletion state.
    """
    scenario = load_scenario()
    adapter = VisionEventAdapter(engine, scenario["scope"], scenario["scenario_id"])
    vision_receipts = adapter.ingest_all(scenario["observations"])

    golden_ingested = 0
    forgotten_deleted = 0
    with GOLDEN_EVENTS_PATH.open(encoding="utf-8") as handle:
        for raw_line in handle:
            line = raw_line.strip()
            if not line:
                continue
            event = json.loads(line)
            scope = {
                "household_id": event["household_id"],
                "user_id": event["user_id"],
            }
            if event.get("event_id") == "E9":
                try:
                    engine.ingest(scope, event)
                    golden_ingested += 1
                except ForgottenRecordError:
                    pass
                result = engine.forget(T5_FORGET_SCOPE, {"object_id": "key"})
                forgotten_deleted += result["deleted_count"]
            else:
                engine.ingest(scope, event)
                golden_ingested += 1

    return {
        "vision_events": len(vision_receipts),
        "golden_events": golden_ingested,
        "forgotten_deleted": forgotten_deleted,
    }
