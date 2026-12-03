"""Deterministic Chinese/English locate-question -> canonical object_id resolver."""

from __future__ import annotations

from collections.abc import Mapping

from .semantic_recall import (
    OBJECT_VOCABULARY,
    AliasStore,
    SemanticRecallResolver,
    _EXACT_MATCHER,
    _EXACT_TERM_TO_OBJECT,
    canonicalize_object_id,
)

_DEFAULT_RESOLVER = SemanticRecallResolver()


def extract_object_ids(question: str | None) -> list[str]:
    """Return deduplicated canonical object_ids mentioned in ``question`` in order."""
    if question is None:
        return []
    if not isinstance(question, str):
        raise ValueError("question must be a string or None")
    text = question.strip()
    if not text or _EXACT_MATCHER is None:
        return []

    matched: list[str] = []
    for match in _EXACT_MATCHER.finditer(text):
        object_id = _EXACT_TERM_TO_OBJECT[match.group(0).lower()]
        if object_id not in matched:
            matched.append(object_id)
    return matched


def resolve_locate_target(
    question: str | None,
    explicit_object_id: str | None = None,
    *,
    alias_store: AliasStore | None = None,
    scope: Mapping[str, str] | None = None,
    include_match_mode: bool = False,
) -> dict[str, str | None]:
    """Resolve a locate question and optional explicit object_id to a single target."""
    resolver = (
        _DEFAULT_RESOLVER
        if alias_store is None
        else SemanticRecallResolver(alias_store=alias_store)
    )
    res = resolver.resolve(question, explicit_object_id, scope=scope)
    if include_match_mode:
        return res
    return {
        "status": res["status"],
        "object_id": res["object_id"],
        "reason": res["reason"],
    }


__all__ = [
    "OBJECT_VOCABULARY",
    "canonicalize_object_id",
    "extract_object_ids",
    "resolve_locate_target",
]
