"""Text/CLI locate queries and evidence-enriched rendering of A1 answers."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any


def locate_request(
    object_id: str,
    *,
    knowledge_as_of: str | None = None,
    event_time_range: Mapping[str, Any] | None = None,
) -> dict:
    request: dict[str, Any] = {"intent": "locate", "object_id": object_id}
    if knowledge_as_of is not None:
        request["knowledge_as_of"] = knowledge_as_of
    if event_time_range is not None:
        request["event_time_range"] = event_time_range
    return request


def locate(
    engine,
    scope: Mapping[str, Any],
    object_id: str,
    *,
    knowledge_as_of: str | None = None,
    event_time_range: Mapping[str, Any] | None = None,
) -> dict:
    """Ask "where is <object_id>?" through the A1 engine."""
    return engine.query(
        scope,
        locate_request(
            object_id,
            knowledge_as_of=knowledge_as_of,
            event_time_range=event_time_range,
        ),
    )


def describe_answer(answer: Mapping[str, Any], events_by_id: Mapping[str, dict]) -> dict:
    """Attach the source event's ``evidence_ref`` to each structured claim.

    A0 v0.2 claims are structured facts (status/location/time plus the source
    event). Evidence lives on the source event, so the adapter joins it back
    on for the receipt/report without changing the engine answer.
    """
    claims = []
    for claim in answer.get("claims", []):
        evidence_refs = [
            events_by_id[event_id].get("evidence_ref")
            for event_id in claim.get("source_event_ids", [])
            if event_id in events_by_id
        ]
        claims.append({**claim, "evidence_ref": evidence_refs[0] if evidence_refs else None})
    return {
        "answer_status": answer.get("answer_status"),
        "claims": claims,
        "unknowns": list(answer.get("unknowns", [])),
        "memory_revision": answer.get("memory_revision"),
    }


def render_answer(report: Mapping[str, Any], object_id: str) -> str:
    """Human-readable text rendering of :func:`describe_answer` output."""
    lines = [f"查询：{object_id} 在哪？", f"状态：{report['answer_status']}"]
    claims = report.get("claims", [])
    if claims:
        lines.append("结构化断言：")
        for claim in claims:
            occurred = claim.get("occurred_at") or "未知"
            evidence = claim.get("evidence_ref") or "无"
            sources = ",".join(claim.get("source_event_ids", []))
            lines.append(
                f"- {claim.get('event_type')} @ {claim.get('location_id')}；"
                f"发生时间 {occurred}；证据 {evidence}；来源 {sources}"
            )
    unknowns = report.get("unknowns", [])
    if unknowns:
        lines.append("未知：")
        lines.extend(f"- {unknown}" for unknown in unknowns)
    return "\n".join(lines)
