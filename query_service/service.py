"""Core query wrapper bridging natural-language questions to MemoryEngine."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from memory_engine import ValidationError

from .semantic_recall import AliasStore, SemanticRecallResolver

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

    def __init__(
        self,
        engine,
        default_scope: Mapping[str, str] | None = None,
        *,
        alias_store: AliasStore | None = None,
        recall_resolver: SemanticRecallResolver | None = None,
    ):
        self._engine = engine
        self._default_scope = _validate_scope(
            DEFAULT_SCOPE if default_scope is None else default_scope
        )
        if recall_resolver is not None:
            self._recall_resolver = recall_resolver
            self._alias_store = recall_resolver.alias_store
        else:
            self._alias_store = alias_store if alias_store is not None else AliasStore()
            self._recall_resolver = SemanticRecallResolver(alias_store=self._alias_store)

    @property
    def engine(self):
        return self._engine

    @property
    def default_scope(self) -> dict[str, str]:
        return dict(self._default_scope)

    @property
    def alias_store(self) -> AliasStore:
        return self._alias_store

    @property
    def recall_resolver(self) -> SemanticRecallResolver:
        return self._recall_resolver

    def add_alias(
        self,
        scope: Mapping[str, str] | None,
        alias: str,
        object_id: str,
    ) -> dict[str, Any]:
        validated_scope = None if scope is None else _validate_scope(scope)
        try:
            return self._alias_store.add_alias(validated_scope, alias, object_id)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

    def withdraw_alias(
        self,
        scope: Mapping[str, str] | None,
        alias: str,
    ) -> bool:
        validated_scope = None if scope is None else _validate_scope(scope)
        try:
            return self._alias_store.withdraw_alias(validated_scope, alias)
        except ValueError as exc:
            raise ValidationError(str(exc)) from exc

    def list_aliases(
        self,
        scope: Mapping[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        validated_scope = None if scope is None else _validate_scope(scope)
        return self._alias_store.list_aliases(validated_scope)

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

        include_resolution_meta = payload.get("include_resolution_meta", False)
        if not isinstance(include_resolution_meta, bool):
            raise ValidationError("include_resolution_meta must be a boolean")

        question = payload.get("question")
        if question is not None and not isinstance(question, str):
            raise ValidationError("question must be a string or null")

        object_id = payload.get("object_id")
        if object_id is not None and not isinstance(object_id, str):
            raise ValidationError("object_id must be a string or null")

        instance_id = payload.get("instance_id")
        if instance_id is not None:
            if isinstance(instance_id, bool) or not isinstance(instance_id, int) or instance_id < 1:
                raise ValidationError("instance_id must be a positive integer (>= 1) or null")

        engine_request: dict[str, Any] = {"intent": intent}
        if knowledge_as_of is not None:
            engine_request["knowledge_as_of"] = knowledge_as_of
        if "event_time_range" in payload and payload["event_time_range"] is not None:
            engine_request["event_time_range"] = payload["event_time_range"]
        if "context_time" in payload and payload["context_time"] not in (None, ""):
            engine_request["context_time"] = payload["context_time"]
        if instance_id is not None:
            engine_request["instance_id"] = instance_id

        if intent == "locate":
            resolution = self._recall_resolver.resolve(question, object_id, scope=scope)
            if resolution["status"] == "resolved":
                engine_request["object_id"] = resolution["object_id"]
                answer = self._engine.query(scope, engine_request)
            else:
                answer = self._engine.query(scope, engine_request)
                if resolution["reason"]:
                    answer["unknowns"] = [resolution["reason"]]
        else:
            resolution = {
                "status": "resolved" if object_id is not None else "clarify",
                "object_id": object_id,
                "reason": None,
                "match_mode": "explicit" if object_id is not None else None,
            }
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

        if include_resolution_meta:
            answer = {
                **answer,
                "resolution": {
                    "matched_object_id": resolution["object_id"],
                    "match_mode": resolution["match_mode"],
                },
            }

        return answer
