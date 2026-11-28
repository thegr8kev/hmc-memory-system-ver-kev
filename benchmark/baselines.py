"""确定性基线：B0（无长期记忆 / 固定近期窗口）、B1（最近接收覆盖 + 关键词 top-k）。

均为规则实现，不做模型调用。两者都输出契约 §3.2 结果结构，供评分器统一评分。
"""

from __future__ import annotations

from datetime import timedelta

from . import timeutil as T
from .adapter import BenchmarkAdapter, make_answer, make_claim
from .scorer import scope_matches, selector_matches

LOCATION_BEARING = {"first_seen", "placed", "reported"}


def _locate_status(event, obj):
    """根据最新事件类型给出简化状态与断言。"""
    et = event.get("event_type")
    loc = event.get("location_id")
    eid = event.get("event_id")
    if et == "device_unavailable":
        return make_answer("unavailable", [], [f"设备不可用，无法确认 {obj} 当前位置"])
    if et == "removed":
        return make_answer(
            "partial",
            [make_claim(f"{obj} 已从 {loc} 移除", [eid])] if loc else [],
            [f"{obj} 当前位置未知"],
        )
    if et == "occluded":
        claims = [make_claim(f"{obj} 在 {loc} 被遮挡", [eid])] if loc else []
        return make_answer("partial", claims, [f"{obj} 被遮挡后当前位置未知"])
    if et in LOCATION_BEARING and loc:
        return make_answer("supported", [make_claim(f"{obj} 在 {loc}", [eid])], [])
    return make_answer("unknown", [], [f"无法确认 {obj} 当前位置"])


class B0NoLongTermMemory(BenchmarkAdapter):
    """无长期记忆：只保留固定近期窗口（默认 30 分钟）内的记录。"""

    name = "B0"

    def __init__(self, window_minutes=30):
        self.window_minutes = window_minutes
        self.events = []
        self.prefs = []

    def reset(self):
        self.events = []
        self.prefs = []

    def ingest_event(self, event):
        self.events.append(event)

    def ingest_preference(self, preference):
        self.prefs.append(preference)

    def forget(self, scope, selector):
        self.events = [
            e for e in self.events
            if not (scope_matches(e, scope) and selector_matches(selector, e))
        ]

    def _window_events(self, query):
        as_of = T.utc(query["knowledge_as_of"])
        start = as_of - timedelta(minutes=self.window_minutes)
        scope = query.get("scope") or {}
        obj = query.get("object_id")
        return [
            e for e in self.events
            if scope_matches(e, scope)
            and e.get("object_id") == obj
            and start < T.utc(e["recorded_at"]) <= as_of
        ]

    def query(self, query):
        if query.get("intent") == "greet_check":
            return self._greet(query)
        obj = query.get("object_id")
        cands = self._window_events(query)
        if not cands:
            return make_answer("unknown", [], [f"近期窗口内无 {obj} 的任何观察记录"])
        latest = max(cands, key=lambda e: T.utc(e["recorded_at"]))
        return _locate_status(latest, obj)

    def _greet(self, query):
        as_of = T.utc(query["knowledge_as_of"])
        start = as_of - timedelta(minutes=self.window_minutes)
        scope = query.get("scope") or {}
        cands = [
            p for p in self.prefs
            if scope_matches(p, scope)
            and p.get("status") == "active"
            and start < T.utc(p["recorded_at"]) <= as_of
        ]
        if not cands:
            return make_answer("unknown", [], ["近期窗口内无可用偏好记录"])
        latest = max(cands, key=lambda p: T.utc(p["recorded_at"]))
        return make_answer(
            "supported",
            [make_claim(latest.get("content", ""), [latest["profile_item_id"]])],
            [],
        )


class B1RecentCoveringKeyword(BenchmarkAdapter):
    """最近接收覆盖 + 关键词 top-k：每对象保留最近接收的观察，按关键词检索。"""

    name = "B1"

    def __init__(self, top_k=5):
        self.top_k = top_k
        self.location = {}    # (scope, object) -> event
        self.occluded = {}    # (scope, object) -> event
        self.removed = {}     # (scope, object) -> event
        self.device_unavailable = {}  # (scope, object_id) -> event
        self.prefs = []       # scope -> prefs（按 recorded_at 摄入）
        self.keyword_index = []  # [(scope, object, text, event)]

    def reset(self):
        self.location = {}
        self.occluded = {}
        self.removed = {}
        self.device_unavailable = {}
        self.prefs = []
        self.keyword_index = []

    @staticmethod
    def _skey(scope):
        return (scope.get("household_id"), scope.get("user_id"))

    def ingest_event(self, event):
        scope = event.get("scope") if "scope" in event else {
            "household_id": event.get("household_id"),
            "user_id": event.get("user_id"),
        }
        key = (self._skey(scope), event.get("object_id"))
        et = event.get("event_type")
        if et == "device_unavailable":
            self.device_unavailable[key] = event
        elif et in LOCATION_BEARING:
            self.location[key] = event
        elif et == "occluded":
            self.occluded[key] = event
        elif et == "removed":
            self.removed[key] = event
        # corrected 事件不改变 naive 基线的当前视图
        if event.get("object_id"):
            self.keyword_index.append(
                (self._skey(scope), event.get("object_id"),
                 f"{event.get('object_id')} {event.get('location_id') or ''} {event.get('event_type')}", event)
            )

    def ingest_preference(self, preference):
        self.prefs.append(preference)

    def forget(self, scope, selector):
        sk = self._skey(scope)
        for key in [k for k in self.location if k[0] == sk and selector_matches(selector, self.location[k])]:
            self.location.pop(key, None)
        for key in [k for k in self.occluded if k[0] == sk and selector_matches(selector, self.occluded[k])]:
            self.occluded.pop(key, None)
        for key in [k for k in self.removed if k[0] == sk and selector_matches(selector, self.removed[k])]:
            self.removed.pop(key, None)
        for key in [k for k in self.device_unavailable if k[0] == sk and selector_matches(selector, self.device_unavailable[k])]:
            self.device_unavailable.pop(key, None)
        self.keyword_index = [
            (k, o, t, e) for (k, o, t, e) in self.keyword_index
            if not (k == sk and selector_matches(selector, e))
        ]

    def _latest_event(self, scope, obj):
        sk = self._skey(scope)
        key = (sk, obj)
        cands = []
        for d in (self.location, self.occluded, self.removed):
            if key in d:
                cands.append(d[key])
        if not cands:
            return None
        return max(cands, key=lambda e: T.utc(e["recorded_at"]))

    def _applicable_outage(self, sk, obj):
        """取适用于该查询的最近设备故障（对象级或 scope 级）。"""
        cands = []
        for key in ((sk, obj), (sk, None)):
            e = self.device_unavailable.get(key)
            if e is not None:
                cands.append(e)
        if not cands:
            return None
        return max(cands, key=lambda e: T.utc(e["recorded_at"]))

    def query(self, query):
        if query.get("intent") == "greet_check":
            return self._greet(query)
        scope = query.get("scope") or {}
        obj = query.get("object_id")
        sk = self._skey(scope)
        dev = self._applicable_outage(sk, obj)
        latest = self._latest_event(scope, obj)
        if latest is None:
            # 关键词 top-k 兜底：无精确对象时按关键词检索
            hit = self._keyword_retrieve(scope, obj)
            if hit is not None:
                return _locate_status(hit, obj)
            return make_answer("unknown", [], [f"无 {obj} 的任何观察记录（未见）"])
        if dev is not None and T.utc(dev["recorded_at"]) > T.utc(latest["recorded_at"]):
            return make_answer("unavailable", [], [f"设备不可用，无法确认 {obj} 当前位置"])
        return _locate_status(latest, obj)

    def _keyword_retrieve(self, scope, obj):
        sk = self._skey(scope)
        tok = (obj or "").lower()
        matches = [
            e for (k, o, text, e) in self.keyword_index
            if k == sk and tok and tok in text.lower()
        ]
        if not matches:
            return None
        matches.sort(key=lambda e: T.utc(e["recorded_at"]), reverse=True)
        return matches[0]

    def _greet(self, query):
        as_of = T.utc(query["knowledge_as_of"])
        scope = query.get("scope") or {}
        cands = [
            p for p in self.prefs
            if scope_matches(p, scope)
            and p.get("status") == "active"
            and T.utc(p["recorded_at"]) <= as_of
            and (p.get("validity_end") is None or T.utc(p["validity_end"]) >= as_of)
        ]
        if not cands:
            return make_answer("unknown", [], ["无可用偏好记录"])
        latest = max(cands, key=lambda p: T.utc(p["recorded_at"]))
        return make_answer(
            "supported",
            [make_claim(latest.get("content", ""), [latest["profile_item_id"]])],
            [],
        )
