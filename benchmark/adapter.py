"""BenchmarkAdapter 协议。

评测与引擎解耦：runner 只依赖本协议，A1 引擎 / 基线通过实现本协议接入。
所有被评测对象（B0/B1/B2）都必须输出与契约 §3.2 一致的结果结构：

    {"answer_status": "...",
     "claims": [{"assertion": "...", "source_event_ids": ["E1"]}],
     "unknowns": ["..."]}

注意：`source_event_ids` 统一承载事件 id（E*）与偏好 id（P*/S*），与金标一致。
"""

from __future__ import annotations

from abc import ABC, abstractmethod


def make_answer(status, claims=None, unknowns=None):
    return {
        "answer_status": status,
        "claims": claims or [],
        "unknowns": unknowns or [],
    }


def make_claim(assertion, source_event_ids):
    return {"assertion": assertion, "source_event_ids": list(source_event_ids)}


class BenchmarkAdapter(ABC):
    """被评测对象的领域接口。"""

    name = "base"

    @abstractmethod
    def reset(self) -> None:
        """清空全部状态，回到初始。"""

    @abstractmethod
    def ingest_event(self, event: dict) -> None:
        """按时间顺序摄入一条事件。"""

    @abstractmethod
    def ingest_preference(self, preference: dict) -> None:
        """按时间顺序摄入一条偏好。"""

    @abstractmethod
    def forget(self, scope: dict, selector: dict) -> None:
        """契约 §5：对授权记录做删除处理，删除后任何入口不可召回。"""

    @abstractmethod
    def query(self, query: dict) -> dict:
        """回答一条查询，返回契约 §3.2 结果结构。"""
