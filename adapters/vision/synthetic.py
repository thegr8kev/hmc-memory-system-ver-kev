"""Load the bundled synthetic single-camera scenario."""

from __future__ import annotations

import json
from pathlib import Path

SAMPLE_DIR = Path(__file__).with_name("samples")
DEFAULT_SCENARIO = SAMPLE_DIR / "key_scenario.json"

_REQUIRED = ("scenario_id", "scope", "object_id", "observations")


def load_scenario(path: str | Path | None = None) -> dict:
    """Read and minimally validate a scenario file.

    Shape::

        {
          "scenario_id": "V-KEY-01",
          "scope": {"household_id": ..., "user_id": ...},
          "object_id": "key",
          "observations": [<raw camera observation>, ...],
          "queries": [{"query_id": ..., "knowledge_as_of": ...}, ...]
        }
    """
    source = Path(path) if path is not None else DEFAULT_SCENARIO
    with source.open(encoding="utf-8") as handle:
        scenario = json.load(handle)
    if not isinstance(scenario, dict):
        raise ValueError("scenario file must contain a JSON object")
    missing = [key for key in _REQUIRED if key not in scenario]
    if missing:
        raise ValueError(f"scenario is missing required keys: {missing}")
    if not isinstance(scenario["observations"], list):
        raise ValueError("scenario.observations must be a list")
    return scenario
