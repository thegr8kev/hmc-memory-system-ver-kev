"""BenchmarkAdapter 协议：被评测对象统一输出契约 §3.2 结果结构。"""

from __future__ import annotations

from abc import ABC, abstractmethod


def make_answer(status, claims=None, unknowns=None):
    return {
        "answer_status": status,
        "claims": claims or [],
        "unknowns": unknowns or [],
    }


def make_locate_claim(source_event_ids, object_id, location_id, event_type, occurred_at):
    return {
        "source_event_ids": list(source_event_ids),
        "object_id": object_id,
        "location_id": location_id,
        "event_type": event_type,
        "occurred_at": occurred_at,
    }


def make_pref_claim(source_event_ids, profile_item_id):
    return {"source_event_ids": list(source_event_ids), "profile_item_id": profile_item_id}


def claim_from_event(event):
    return make_locate_claim(
        [event["event_id"]],
        event.get("object_id"),
        event.get("location_id"),
        event.get("event_type"),
        event.get("occurred_at"),
    )


class BenchmarkAdapter(ABC):
    name = "base"

    @abstractmethod
    def reset(self) -> None:
        """清空全部状态。"""

    @abstractmethod
    def ingest_event(self, event: dict) -> None:
        """按时间顺序摄入事件。"""

    @abstractmethod
    def ingest_preference(self, preference: dict) -> None:
        """按时间顺序摄入偏好。"""

    @abstractmethod
    def forget(self, scope: dict, selector: dict) -> None:
        """契约 §5：删除后任何入口不可召回。"""

    @abstractmethod
    def query(self, query: dict) -> dict:
        """返回契约 §3.2 结果结构。"""
