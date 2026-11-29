"""Vision observations -> A0 events -> A1 ``ingest``."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .mapping import MappingError, map_observation


@dataclass(frozen=True)
class IngestedObservation:
    """One mapped event together with the engine's write receipt."""

    event: dict
    receipt: dict

    @property
    def event_id(self) -> str:
        return self.event["event_id"]


class VisionEventAdapter:
    """Bind one scope/scenario and feed observations into an A1 engine.

    The adapter owns *mapping only*: validation, storage, querying and
    projections stay in :class:`memory_engine.MemoryEngine`. Scope and
    scenario are injected here so the synthetic observation files contain
    nothing but camera-level facts.
    """

    def __init__(self, engine, scope: Mapping[str, Any], scenario_id: str):
        if not isinstance(scope, Mapping):
            raise MappingError("scope must be a mapping")
        household_id = scope.get("household_id")
        user_id = scope.get("user_id")
        if not isinstance(household_id, str) or not household_id.strip():
            raise MappingError("scope.household_id must be a non-empty string")
        if not isinstance(user_id, str) or not user_id.strip():
            raise MappingError("scope.user_id must be a non-empty string")
        if not isinstance(scenario_id, str) or not scenario_id.strip():
            raise MappingError("scenario_id must be a non-empty string")
        self._engine = engine
        self.scope = {"household_id": household_id, "user_id": user_id}
        self.scenario_id = scenario_id
        self.events_by_id: dict[str, dict] = {}

    @property
    def engine(self):
        return self._engine

    def to_event(self, observation: Mapping[str, Any]) -> dict:
        """Map one observation, injecting adapter scope and scenario."""
        if not isinstance(observation, Mapping):
            raise MappingError("observation must be a mapping")
        merged = {
            "scenario_id": self.scenario_id,
            **self.scope,
            **dict(observation),
        }
        return map_observation(merged)

    def ingest(self, observation: Mapping[str, Any]) -> IngestedObservation:
        event = self.to_event(observation)
        receipt = self._engine.ingest(self.scope, event)
        self.events_by_id[event["event_id"]] = event
        return IngestedObservation(event=event, receipt=receipt)

    def ingest_all(
        self, observations: Iterable[Mapping[str, Any]]
    ) -> list[IngestedObservation]:
        return [self.ingest(observation) for observation in observations]
