"""A1 MemoryEngine 适配器（B2）：包装 reset/ingest/query/forget 实际接口。"""

from __future__ import annotations

from .adapter import BenchmarkAdapter

_INTERNAL_KEYS = ("__line__", "__path__")


class B2EngineAdapter(BenchmarkAdapter):
    name = "B2"

    def __init__(self, engine):
        self.engine = engine
        self._engine_cls = type(engine)

    def reset(self):
        self.engine.close()
        self.engine = self._engine_cls()

    def ingest_event(self, event):
        self.engine.ingest(self._scope(event), self._clean(event))

    def ingest_preference(self, preference):
        self.engine.ingest(self._scope(preference), self._clean(preference))

    def forget(self, scope, selector):
        self.engine.forget(scope, selector)

    def query(self, query):
        return self.engine.query(query["scope"], query)

    @staticmethod
    def _scope(record):
        return {
            "household_id": record.get("household_id"),
            "user_id": record.get("user_id"),
        }

    @staticmethod
    def _clean(record):
        # 去掉 loader 附加的内部键，避免写入引擎
        return {k: v for k, v in record.items() if k not in _INTERNAL_KEYS}


def make_engine_adapter():
    try:
        from memory_engine import MemoryEngine
    except ImportError as exc:  # noqa: BLE001
        raise ImportError(
            "未找到 A1 引擎模块 `memory_engine`；请把 A1 worktree 加入 PYTHONPATH，"
            "例如 PYTHONPATH=<a1-memory-engine> python -m benchmark.run_benchmark "
            "--baselines B0,B1,B2"
        ) from exc
    return B2EngineAdapter(MemoryEngine())
