"""Core query wrapper bridging natural-language questions to MemoryEngine."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from memory_engine import ValidationError

from .resolver import resolve_locate_target

DEFAULT_SCOPE: dict[str, str] = {"household_id": "H-V1", "user_id": "U-V1"}


def _validate_scope(scope: Any) -> dict[str, str]:
    if not isinstance(scope, Mapping):
        raise ValidationError("scope must be an object")
    household_id = scope.get("household_id")
    user_id = scope.get("user_id")
    if not isinstance(household_id, str) or not household_id.strip():
        raise ValidationError("scope.household_id must be a non-empty string")
    if not isinstance(user_id, str) or not user_id.strip():
        raise ValidationError("scope.user_id must be a non-empty string")
    return {"household_id": household_id, "user_id": user_id}


class QueryService:
    """Thin deterministic query service over a single-thread MemoryEngine."""

    def __init__(self, engine, default_scope: Mapping[str, str] | None = None):
        self._engine = engine
        self._default_scope = _validate_scope(
            DEFAULT_SCOPE if default_scope is None else default_scope
        )

    @property
    def engine(self):
        return self._engine

    @property
    def default_scope(self) -> dict[str, str]:
        return dict(self._default_scope)

    def handle_query(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise ValidationError("query payload must be a JSON object")

        raw_intent = payload.get("intent")
        if raw_intent is None:
            intent = "locate"
        elif isinstance(raw_intent, str) and raw_intent.strip():
            intent = raw_intent
        else:
            raise ValidationError("intent must be a non-empty string")

        raw_scope = payload.get("scope")
        scope = self.default_scope if raw_scope is None else _validate_scope(raw_scope)

        raw_as_of = payload.get("knowledge_as_of")
        if raw_as_of is None or raw_as_of == "":
            knowledge_as_of = None
        elif isinstance(raw_as_of, str):
            knowledge_as_of = raw_as_of
        else:
            raise ValidationError("knowledge_as_of must be an ISO 8601 timestamp string or null")

        include_source_meta = payload.get("include_source_meta", True)
        if not isinstance(include_source_meta, bool):
            raise ValidationError("include_source_meta must be a boolean")

        question = payload.get("question")
        if question is not None and not isinstance(question, str):
            raise ValidationError("question must be a string or null")

        object_id = payload.get("object_id")
        if object_id is not None and not isinstance(object_id, str):
            raise ValidationError("object_id must be a string or null")

        engine_request: dict[str, Any] = {"intent": intent}
        if knowledge_as_of is not None:
            engine_request["knowledge_as_of"] = knowledge_as_of
        if "event_time_range" in payload and payload["event_time_range"] is not None:
            engine_request["event_time_range"] = payload["event_time_range"]
        if "context_time" in payload and payload["context_time"] not in (None, ""):
            engine_request["context_time"] = payload["context_time"]

        if intent == "locate":
            resolution = resolve_locate_target(question, object_id)
            if resolution["status"] == "resolved":
                engine_request["object_id"] = resolution["object_id"]
                answer = self._engine.query(scope, engine_request)
            else:
                answer = self._engine.query(scope, engine_request)
                if resolution["reason"]:
                    answer["unknowns"] = [resolution["reason"]]
        else:
            if object_id is not None:
                engine_request["object_id"] = object_id
            answer = self._engine.query(scope, engine_request)

        if include_source_meta and answer.get("claims"):
            events = self._engine.audit_log(scope, knowledge_as_of=knowledge_as_of)
            events_by_id = {ev["event_id"]: ev for ev in events}
            enriched_claims = []
            for claim in answer["claims"]:
                enriched = dict(claim)
                source_ids = claim.get("source_event_ids") or []
                if source_ids:
                    ev = events_by_id.get(source_ids[0])
                    if ev is not None:
                        enriched["source_type"] = ev["source_type"]
                        evidence_ref = ev.get("evidence_ref")
                        if isinstance(evidence_ref, str) and evidence_ref.strip():
                            enriched["evidence_ref"] = evidence_ref
                enriched_claims.append(enriched)
            answer = {**answer, "claims": enriched_claims}

        return answer
