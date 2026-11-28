"""A1 引擎适配器（B2 对照）。

A1 事实记忆引擎由 Codex 在 ``memory_engine/`` 并行开发；本模块把引擎包装成
:class:`BenchmarkAdapter`，接口假设与 BenchmarkAdapter 一致：

    reset() / ingest_event(event) / ingest_preference(pref) / forget(scope, selector) / query(query)

引擎不存在时，:func:`make_engine_adapter` 抛出带说明的 ImportError，由 runner
捕获后跳过 B2 并在报告中注明（不视为评测失败）。
"""

from __future__ import annotations

from .adapter import BenchmarkAdapter

_ENGINE_MODULE = "memory_engine"


class B2EngineAdapter(BenchmarkAdapter):
    """包装一个已实现协议的事实记忆引擎。"""

    name = "B2"

    def __init__(self, engine):
        self.engine = engine

    def reset(self):
        self.engine.reset()

    def ingest_event(self, event):
        self.engine.ingest_event(event)

    def ingest_preference(self, preference):
        self.engine.ingest_preference(preference)

    def forget(self, scope, selector):
        self.engine.forget(scope, selector)

    def query(self, query):
        return self.engine.query(query)


def make_engine_adapter():
    """尝试加载 A1 引擎并返回 B2 适配器；不可用时抛出 ImportError。"""
    import importlib

    try:
        mod = importlib.import_module(_ENGINE_MODULE)
    except ImportError as exc:  # noqa: BLE001
        raise ImportError(
            f"未找到 A1 引擎模块 `{_ENGINE_MODULE}`（Codex 并行开发中），B2 暂不可用。"
            f"接入后应提供 reset/ingest_event/ingest_preference/forget/query 协议。"
        ) from exc

    engine = getattr(mod, "MemoryEngine", None) or getattr(mod, "Engine", None)
    if engine is None:
        raise ImportError(
            f"`{_ENGINE_MODULE}` 缺少 MemoryEngine/Engine 类，无法构造 B2 适配器。"
        )
    return B2EngineAdapter(engine())
