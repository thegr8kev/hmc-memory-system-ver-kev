"""A1 事实记忆引擎适配器（B2 对照）。

把 A1 的 :class:`memory_engine.MemoryEngine` 包装成 :class:`BenchmarkAdapter`，
对齐其实际接口：

- 构造 ``MemoryEngine(db_path=":memory:")``，``close()`` 关闭；无 ``reset()``。
- ``ingest(scope, record)``：一条方法同时收 event 与 preference（按是否含
  ``profile_item_id`` 判定 kind）。
- ``query(scope, request)``：scope 单传，完整 query 作 request（request 内的
  ``scope`` 须与 scope 参数一致）。
- ``forget(scope, selector)``：selector 仅支持 ``{"object_id": ...}``。
"""

from __future__ import annotations

from .adapter import BenchmarkAdapter

_INTERNAL_KEYS = ("__line__", "__path__")


class B2EngineAdapter(BenchmarkAdapter):
    """包装一个 A1 MemoryEngine 实例。"""

    name = "B2"

    def __init__(self, engine):
        self.engine = engine
        self._engine_cls = type(engine)

    # ---- BenchmarkAdapter 协议 ----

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

    # ---- helpers ----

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
    """加载 A1 引擎并返回 B2 适配器；不可用时抛出带说明的 ImportError。"""
    try:
        from memory_engine import MemoryEngine
    except ImportError as exc:  # noqa: BLE001
        raise ImportError(
            "未找到 A1 引擎模块 `memory_engine`；请把 A1 worktree 加入 PYTHONPATH，"
            "例如 PYTHONPATH=<a1-memory-engine> python -m benchmark.run_benchmark "
            "--baselines B0,B1,B2"
        ) from exc
    return B2EngineAdapter(MemoryEngine())
