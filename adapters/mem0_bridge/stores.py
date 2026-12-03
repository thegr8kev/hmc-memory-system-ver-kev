"""Preference storage protocol and three comparative implementations.

Three-layer memory boundary:
- Life facts (object locations, observations) belong strictly to MemoryEngine.
- Long-term preferences & temporary conversational states belong to
  PreferenceStore.
- Preference stores NEVER fabricate, alter, or pollute object location facts.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from datetime import datetime, time, timedelta, timezone
import re
from typing import Any

from memory_engine import MemoryEngine
from memory_engine.records import household_time, scope_key, timestamp


SHANGHAI_TZ = timezone(timedelta(hours=8))

_ADDRESS_PATTERNS = (
    re.compile(r"(?:以后|现在|请|就)?(?:直接)?(?:叫我|称呼我)(?:做)?([^\s，。！？,.!?]{1,8})"),
)
_TOPIC_PATTERNS = (
    re.compile(r"(?:我)?(?:平时|平常)?(?:喜欢|爱)(?:听|看|聊|谈)([^\s，。！？,.!?]{1,16})"),
)
_QUIET_RANGE_RE = re.compile(
    r"(\d{1,2})(?:[:：点](\d{1,2}|半))?\s*(?:到|至|-|~)\s*(\d{1,2})(?:[:：点](\d{1,2}|半))?"
)
_QUIET_AFTER_RE = re.compile(r"(\d{1,2})(?:[:：点](\d{1,2}|半))?\s*(?:以后|之后|后)")
_QUIET_KEYWORDS = ("午休", "午睡", "别打扰", "不要打扰", "勿扰", "安静")
_TEMP_MOOD_KEYWORDS = (
    "今天不想聊",
    "今天不想说话",
    "今天累了",
    "今晚别找我聊天",
    "今天别和我聊",
    "今天想静一静",
)


def _normalize_scope(scope: Mapping[str, Any]) -> tuple[str, str]:
    return scope_key(scope)


def _scope_user_id(scope: tuple[str, str]) -> str:
    return f"{scope[0]}::{scope[1]}"


def _normalize_iso(ts_str: str) -> str:
    cleaned = ts_str.strip()
    iso_candidate = cleaned[:-1] + "+00:00" if cleaned.endswith("Z") else cleaned
    parsed = datetime.fromisoformat(iso_candidate)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=SHANGHAI_TZ)
    return parsed.isoformat(timespec="seconds")


def _parse_hhmm(hour_str: str, minute_str: str | None, *, afternoon_hint: bool = False) -> time:
    hour = int(hour_str)
    if minute_str is None:
        minute = 0
    elif minute_str == "半":
        minute = 30
    else:
        minute = int(minute_str)
    if afternoon_hint and 1 <= hour <= 6:
        hour += 12
    return time(hour=hour, minute=minute)


def _format_hhmm(value: time) -> str:
    return value.strftime("%H:%M")


def extract_preferences_from_utterance(
    utterance: str,
    *,
    recorded_at: str,
    id_prefix: str = "P",
) -> list[dict[str, Any]]:
    """Deterministic zero-dependency Chinese dialogue preference extractor."""
    if not isinstance(utterance, str) or not utterance.strip():
        return []
    text = utterance.strip()
    recorded_iso = _normalize_iso(recorded_at)
    local_dt = household_time(timestamp(recorded_iso, "recorded_at"))
    day_str = local_dt.date().isoformat()
    end_of_day = f"{day_str}T23:59:59+08:00"

    extracted: list[dict[str, Any]] = []
    seq = 0

    def _next_id(tag: str) -> str:
        nonlocal seq
        seq += 1
        return f"{id_prefix}-{tag}-{seq}"

    # 1. Address form preference (e.g. "以后叫我张叔")
    for pattern in _ADDRESS_PATTERNS:
        matches = pattern.findall(text)
        if matches:
            preferred_name = matches[-1].strip("吧呀啊呢哦了")
            if preferred_name:
                extracted.append(
                    {
                        "profile_item_id": _next_id("addr"),
                        "category": "address_form",
                        "content": f"称呼偏好：叫我{preferred_name}",
                        "value": preferred_name,
                        "temporary": False,
                        "validity_start": recorded_iso,
                        "validity_end": None,
                        "condition": {},
                        "quiet_until": None,
                        "recorded_at": recorded_iso,
                    }
                )
            break

    # 2. Quiet hours / nap time preference
    if any(kw in text for kw in _QUIET_KEYWORDS):
        start_t: time | None = None
        end_t: time | None = None
        range_match = _QUIET_RANGE_RE.search(text)
        if range_match:
            h1, m1, h2, m2 = range_match.groups()
            start_t = _parse_hhmm(h1, m1, afternoon_hint=False)
            end_t = _parse_hhmm(h2, m2, afternoon_hint=(start_t.hour >= 12))
        else:
            after_match = _QUIET_AFTER_RE.search(text)
            if after_match:
                h1, m1 = after_match.groups()
                start_t = _parse_hhmm(h1, m1, afternoon_hint=("下午" in text))
            elif "午休" in text or "午睡" in text:
                start_t = time(12, 30)
                end_t = time(14, 30)

        condition: dict[str, str] = {}
        if start_t is not None:
            condition["time_after"] = _format_hhmm(start_t)
        window_desc = (
            f"{_format_hhmm(start_t)}-{_format_hhmm(end_t)}"
            if start_t and end_t
            else (f"{_format_hhmm(start_t)}后" if start_t else "午休时段")
        )
        extracted.append(
            {
                "profile_item_id": _next_id("quiet"),
                "category": "quiet_hours",
                "content": f"勿扰时段：{window_desc}不要打扰",
                "value": window_desc,
                "temporary": False,
                "validity_start": recorded_iso,
                "validity_end": None,
                "condition": condition,
                "quiet_until": _format_hhmm(end_t) if end_t else None,
                "recorded_at": recorded_iso,
            }
        )

    # 3. Topic interest preference
    for pattern in _TOPIC_PATTERNS:
        match = pattern.search(text)
        if match:
            topic = match.group(1).strip("吧呀啊呢哦了")
            if topic:
                extracted.append(
                    {
                        "profile_item_id": _next_id("topic"),
                        "category": "topic_interest",
                        "content": f"兴趣话题：喜欢{topic}",
                        "value": topic,
                        "temporary": False,
                        "validity_start": recorded_iso,
                        "validity_end": None,
                        "condition": {},
                        "quiet_until": None,
                        "recorded_at": recorded_iso,
                    }
                )
            break

    # 4. Short-term temporary mood (must expire same day, never solidify)
    if any(kw in text for kw in _TEMP_MOOD_KEYWORDS):
        extracted.append(
            {
                "profile_item_id": _next_id("mood"),
                "category": "temporary_mood",
                "content": "临时状态：今天不想聊天",
                "value": "do_not_chat_today",
                "temporary": True,
                "validity_start": recorded_iso,
                "validity_end": end_of_day,
                "condition": {"date": day_str},
                "quiet_until": None,
                "recorded_at": recorded_iso,
            }
        )

    return extracted


def _item_active_at(item: Mapping[str, Any], context_utc: str) -> bool:
    start_utc = timestamp(item["validity_start"], "validity_start")
    if context_utc < start_utc:
        return False
    end_raw = item.get("validity_end")
    if end_raw is not None:
        end_utc = timestamp(end_raw, "validity_end")
        if context_utc > end_utc:
            return False

    local = household_time(context_utc)
    condition = item.get("condition") or {}
    if "date" in condition and local.date().isoformat() != condition["date"]:
        return False
    if "time_after" in condition:
        threshold = time.fromisoformat(condition["time_after"])
        if local.time() <= threshold:
            return False
    quiet_until = item.get("quiet_until")
    if quiet_until is not None:
        end_local = time.fromisoformat(quiet_until)
        if local.time() > end_local:
            return False
    return True


class PreferenceStore(ABC):
    """Unified interface for personal preference & temporary state stores."""

    name: str = "PreferenceStore"

    @abstractmethod
    def add_dialogue_turn(
        self,
        scope: Mapping[str, str],
        utterance: str,
        *,
        recorded_at: str,
        turn_id: str | None = None,
    ) -> list[dict[str, Any]]:
        """Extract and store any preference/state from one dialogue turn."""

    @abstractmethod
    def upsert_preference(
        self,
        scope: Mapping[str, str],
        item: Mapping[str, Any],
    ) -> dict[str, Any]:
        """Store or update one structured preference item."""

    @abstractmethod
    def query_preferences(
        self,
        scope: Mapping[str, str],
        context_time: str,
        *,
        knowledge_as_of: str | None = None,
    ) -> dict[str, Any]:
        """Return preferences active for ``scope`` at ``context_time``."""

    @abstractmethod
    def forget_user(self, scope: Mapping[str, str]) -> dict[str, Any]:
        """Erase all stored preferences and caches for ``scope``."""


class NoLongTermPreferenceStore(PreferenceStore):
    """B0-Pref baseline: no cross-session preference memory."""

    name = "B0-Pref"

    def add_dialogue_turn(
        self,
        scope: Mapping[str, str],
        utterance: str,
        *,
        recorded_at: str,
        turn_id: str | None = None,
    ) -> list[dict[str, Any]]:
        _normalize_scope(scope)
        return []

    def upsert_preference(
        self,
        scope: Mapping[str, str],
        item: Mapping[str, Any],
    ) -> dict[str, Any]:
        _normalize_scope(scope)
        return {"stored": False, "reason": "no_long_term_memory"}

    def query_preferences(
        self,
        scope: Mapping[str, str],
        context_time: str,
        *,
        knowledge_as_of: str | None = None,
    ) -> dict[str, Any]:
        _normalize_scope(scope)
        return {
            "store": self.name,
            "answer_status": "unknown",
            "active_preferences": [],
            "claims": [],
            "unknowns": ["无长期偏好记忆"],
        }

    def forget_user(self, scope: Mapping[str, str]) -> dict[str, Any]:
        _normalize_scope(scope)
        return {"deleted_count": 0}


class StructuredA1PreferenceStore(PreferenceStore):
    """B1-Pref: wraps MemoryEngine's A1 preference records and greet_check."""

    name = "B1-Pref"

    def __init__(self, engine: MemoryEngine | None = None):
        self._owns_engine = engine is None
        self.engine = engine if engine is not None else MemoryEngine(":memory:")
        self._meta_by_scope: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
        self._latest_by_category: dict[tuple[str, str], dict[str, str]] = {}
        self._forgotten_ids: dict[tuple[str, str], set[str]] = {}
        self._turn_counter = 0

    def close(self) -> None:
        if self._owns_engine:
            self.engine.close()

    def add_dialogue_turn(
        self,
        scope: Mapping[str, str],
        utterance: str,
        *,
        recorded_at: str,
        turn_id: str | None = None,
    ) -> list[dict[str, Any]]:
        skey = _normalize_scope(scope)
        self._turn_counter += 1
        prefix = turn_id or f"B1-T{self._turn_counter}"
        extracted = extract_preferences_from_utterance(
            utterance, recorded_at=recorded_at, id_prefix=prefix
        )
        stored: list[dict[str, Any]] = []
        latest_map = self._latest_by_category.setdefault(skey, {})
        for item in extracted:
            category = item["category"]
            if category in {"address_form", "quiet_hours"} and category in latest_map:
                item["supersedes"] = latest_map[category]
            receipt = self.upsert_preference(scope, item)
            stored.append({"item": item, "receipt": receipt})
        return stored

    def upsert_preference(
        self,
        scope: Mapping[str, str],
        item: Mapping[str, Any],
    ) -> dict[str, Any]:
        skey = _normalize_scope(scope)
        profile_item_id = str(item["profile_item_id"])
        recorded_iso = _normalize_iso(str(item["recorded_at"]))
        validity_start = _normalize_iso(str(item.get("validity_start", recorded_iso)))
        validity_end_raw = item.get("validity_end")
        validity_end = _normalize_iso(str(validity_end_raw)) if validity_end_raw else None

        condition = dict(item.get("condition") or {})
        a1_condition = {
            k: v for k, v in condition.items() if k in {"date", "time_after"}
        }

        supersedes = item.get("supersedes")
        if supersedes is not None and supersedes in self._forgotten_ids.get(skey, set()):
            supersedes = None

        a1_record = {
            "household_id": skey[0],
            "user_id": skey[1],
            "profile_item_id": profile_item_id,
            "content": str(item["content"]),
            "source": "user_explicit",
            "status": str(item.get("status", "active")),
            "recorded_at": recorded_iso,
            "validity_start": validity_start,
            "validity_end": validity_end,
            "supersedes": supersedes,
            "condition": a1_condition,
        }
        receipt = self.engine.ingest({"household_id": skey[0], "user_id": skey[1]}, a1_record)

        category = str(item.get("category", "general"))
        meta = {
            "profile_item_id": profile_item_id,
            "category": category,
            "content": a1_record["content"],
            "value": item.get("value"),
            "temporary": bool(item.get("temporary", validity_end is not None)),
            "validity_start": validity_start,
            "validity_end": validity_end,
            "condition": a1_condition,
            "quiet_until": item.get("quiet_until"),
            "recorded_at": recorded_iso,
        }
        self._meta_by_scope.setdefault(skey, {})[profile_item_id] = meta
        if not meta["temporary"]:
            self._latest_by_category.setdefault(skey, {})[category] = profile_item_id
        return receipt

    def query_preferences(
        self,
        scope: Mapping[str, str],
        context_time: str,
        *,
        knowledge_as_of: str | None = None,
    ) -> dict[str, Any]:
        skey = _normalize_scope(scope)
        ctx_iso = _normalize_iso(context_time)
        cutoff_iso = _normalize_iso(knowledge_as_of) if knowledge_as_of else ctx_iso

        raw_answer = self.engine.query(
            {"household_id": skey[0], "user_id": skey[1]},
            {
                "intent": "greet_check",
                "context_time": ctx_iso,
                "knowledge_as_of": cutoff_iso,
            },
        )
        forgotten = self._forgotten_ids.get(skey, set())
        scope_meta = self._meta_by_scope.get(skey, {})
        ctx_utc = timestamp(ctx_iso, "context_time")

        active_prefs: list[dict[str, Any]] = []
        valid_claims: list[dict[str, Any]] = []
        for claim in raw_answer.get("claims", ()):
            pid = claim.get("profile_item_id")
            if not pid or pid in forgotten:
                continue
            meta = scope_meta.get(pid)
            if meta is not None and not _item_active_at(meta, ctx_utc):
                continue
            valid_claims.append(claim)
            if meta is not None:
                active_prefs.append(dict(meta))
            else:
                active_prefs.append(
                    {
                        "profile_item_id": pid,
                        "category": "general",
                        "content": pid,
                        "temporary": False,
                        "validity_start": ctx_iso,
                        "validity_end": None,
                        "condition": {},
                    }
                )

        if active_prefs:
            return {
                "store": self.name,
                "answer_status": "supported",
                "active_preferences": active_prefs,
                "claims": valid_claims,
                "unknowns": [],
            }
        return {
            "store": self.name,
            "answer_status": "unknown",
            "active_preferences": [],
            "claims": [],
            "unknowns": ["无适用于该时段的已知偏好"],
        }

    def forget_user(self, scope: Mapping[str, str]) -> dict[str, Any]:
        skey = _normalize_scope(scope)
        existing = self._meta_by_scope.pop(skey, {})
        self._latest_by_category.pop(skey, None)
        forgotten = self._forgotten_ids.setdefault(skey, set())
        forgotten.update(existing.keys())
        return {"deleted_count": len(existing)}


class LocalRuleMem0Backend:
    """Zero-dependency deterministic Mem0-compatible backend for Chinese preferences."""

    def __init__(self):
        self._records: dict[str, list[dict[str, Any]]] = {}
        self._counter = 0

    def add(
        self,
        messages: str | list[dict[str, str]],
        *,
        user_id: str,
        metadata: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        meta = dict(metadata or {})
        recorded_at = str(meta.get("recorded_at") or datetime.now(SHANGHAI_TZ).isoformat())
        user_records = self._records.setdefault(user_id, [])

        if meta.get("structured_item"):
            item = dict(meta["structured_item"])
            items = [item]
        else:
            if isinstance(messages, str):
                text = messages
            else:
                text = " ".join(
                    str(m.get("content", "")) for m in messages if isinstance(m, Mapping)
                )
            self._counter += 1
            items = extract_preferences_from_utterance(
                text, recorded_at=recorded_at, id_prefix=f"M0-T{self._counter}"
            )

        added: list[dict[str, Any]] = []
        for item in items:
            category = item.get("category", "general")
            if category in {"address_form", "quiet_hours"} and not item.get("temporary"):
                # Supersede earlier permanent preference in same category.
                for existing in user_records:
                    if (
                        existing.get("category") == category
                        and not existing.get("temporary")
                        and existing.get("status", "active") == "active"
                    ):
                        existing["status"] = "superseded"
                        item["supersedes"] = existing["profile_item_id"]

            stored_entry = {
                "id": item["profile_item_id"],
                "memory": item["content"],
                "status": "active",
                **item,
            }
            user_records.append(stored_entry)
            added.append(stored_entry)
        return {"results": [dict(entry) for entry in added]}

    def search(
        self,
        query: str,
        *,
        user_id: str,
        limit: int = 20,
    ) -> dict[str, Any]:
        entries = self._records.get(user_id, [])
        active = [dict(e) for e in entries if e.get("status", "active") == "active"]
        return {"results": active[:limit]}

    def delete_all(self, *, user_id: str) -> dict[str, Any]:
        removed = self._records.pop(user_id, [])
        return {"deleted_count": len(removed)}


class Mem0PreferenceAdapter(PreferenceStore):
    """B2-Pref: Mem0 SDK plugin adapter with built-in zero-dep rule backend."""

    name = "B2-Pref"

    def __init__(
        self,
        *,
        mem0_client: Any = None,
        use_installed_mem0: bool = False,
        backend: LocalRuleMem0Backend | None = None,
    ):
        if mem0_client is not None:
            self._client = mem0_client
            self._mode = "external_client"
        elif use_installed_mem0:
            try:
                from mem0 import Memory  # type: ignore
            except ImportError as exc:
                raise ImportError(
                    "mem0ai package is not installed; omit use_installed_mem0 or pass mem0_client"
                ) from exc
            self._client = Memory()
            self._mode = "installed_mem0"
        else:
            self._client = backend if backend is not None else LocalRuleMem0Backend()
            self._mode = "local_rule_backend"

        # Local cache for temporal filtering (cleared on forget_user).
        self._cache: dict[tuple[str, str], dict[str, dict[str, Any]]] = {}
        self._turn_counter = 0

    @property
    def mode(self) -> str:
        return self._mode

    def add_dialogue_turn(
        self,
        scope: Mapping[str, str],
        utterance: str,
        *,
        recorded_at: str,
        turn_id: str | None = None,
    ) -> list[dict[str, Any]]:
        skey = _normalize_scope(scope)
        user_id = _scope_user_id(skey)
        recorded_iso = _normalize_iso(recorded_at)
        self._turn_counter += 1
        prefix = turn_id or f"B2-T{self._turn_counter}"

        if self._mode == "local_rule_backend":
            resp = self._client.add(
                [{"role": "user", "content": utterance}],
                user_id=user_id,
                metadata={"recorded_at": recorded_iso, "turn_id": prefix},
            )
            results = resp.get("results", []) if isinstance(resp, Mapping) else []
            scope_cache = self._cache.setdefault(skey, {})
            for item in results:
                scope_cache[item["profile_item_id"]] = dict(item)
            return results

        # External Mem0 client path: extract deterministic temporal metadata
        # locally so temporary states expire properly, and persist via client.add.
        extracted = extract_preferences_from_utterance(
            utterance, recorded_at=recorded_iso, id_prefix=prefix
        )
        self._client.add(
            [{"role": "user", "content": utterance}],
            user_id=user_id,
            metadata={"recorded_at": recorded_iso, "turn_id": prefix},
        )
        scope_cache = self._cache.setdefault(skey, {})
        for item in extracted:
            category = item.get("category")
            if category in {"address_form", "quiet_hours"} and not item.get("temporary"):
                for existing in scope_cache.values():
                    if existing.get("category") == category and not existing.get("temporary"):
                        existing["status"] = "superseded"
            scope_cache[item["profile_item_id"]] = {**item, "status": "active"}
        return extracted

    def upsert_preference(
        self,
        scope: Mapping[str, str],
        item: Mapping[str, Any],
    ) -> dict[str, Any]:
        skey = _normalize_scope(scope)
        user_id = _scope_user_id(skey)
        recorded_iso = _normalize_iso(str(item["recorded_at"]))
        validity_start = _normalize_iso(str(item.get("validity_start", recorded_iso)))
        validity_end_raw = item.get("validity_end")
        validity_end = _normalize_iso(str(validity_end_raw)) if validity_end_raw else None

        normalized_item = {
            "profile_item_id": str(item["profile_item_id"]),
            "category": str(item.get("category", "general")),
            "content": str(item["content"]),
            "value": item.get("value"),
            "temporary": bool(item.get("temporary", validity_end is not None)),
            "validity_start": validity_start,
            "validity_end": validity_end,
            "condition": dict(item.get("condition") or {}),
            "quiet_until": item.get("quiet_until"),
            "recorded_at": recorded_iso,
            "status": str(item.get("status", "active")),
        }

        if self._mode == "local_rule_backend":
            resp = self._client.add(
                normalized_item["content"],
                user_id=user_id,
                metadata={
                    "recorded_at": recorded_iso,
                    "structured_item": normalized_item,
                },
            )
        else:
            resp = self._client.add(
                [{"role": "user", "content": normalized_item["content"]}],
                user_id=user_id,
                metadata={
                    "recorded_at": recorded_iso,
                    "profile_item_id": normalized_item["profile_item_id"],
                    "category": normalized_item["category"],
                },
            )

        scope_cache = self._cache.setdefault(skey, {})
        if (
            normalized_item["category"] in {"address_form", "quiet_hours"}
            and not normalized_item["temporary"]
        ):
            for existing in scope_cache.values():
                if (
                    existing.get("category") == normalized_item["category"]
                    and not existing.get("temporary")
                ):
                    existing["status"] = "superseded"
        scope_cache[normalized_item["profile_item_id"]] = normalized_item
        return {"stored": True, "profile_item_id": normalized_item["profile_item_id"], "backend_response": resp}

    def query_preferences(
        self,
        scope: Mapping[str, str],
        context_time: str,
        *,
        knowledge_as_of: str | None = None,
    ) -> dict[str, Any]:
        skey = _normalize_scope(scope)
        user_id = _scope_user_id(skey)
        ctx_iso = _normalize_iso(context_time)
        cutoff_iso = _normalize_iso(knowledge_as_of) if knowledge_as_of else ctx_iso
        ctx_utc = timestamp(ctx_iso, "context_time")
        cutoff_utc = timestamp(cutoff_iso, "knowledge_as_of")

        raw = self._client.search("用户称呼 午休 勿扰 兴趣 临时状态 偏好", user_id=user_id)
        entries = raw.get("results", []) if isinstance(raw, Mapping) else list(raw or ())

        active_prefs: list[dict[str, Any]] = []
        claims: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        # First evaluate structured backend entries (LocalRuleMem0Backend).
        for entry in entries:
            if not isinstance(entry, Mapping):
                continue
            pid = entry.get("profile_item_id") or entry.get("id")
            if not pid or pid in seen_ids:
                continue
            if "validity_start" in entry:
                rec_utc = timestamp(entry["recorded_at"], "recorded_at")
                if rec_utc > cutoff_utc:
                    continue
                if entry.get("status", "active") != "active":
                    continue
                if not _item_active_at(entry, ctx_utc):
                    continue
                seen_ids.add(str(pid))
                active_prefs.append(dict(entry))
                claims.append({"source_event_ids": [str(pid)], "profile_item_id": str(pid)})

        # For external mem0_client, apply cached temporal/supersession rules and
        # also surface raw memories returned by search if not already covered.
        if self._mode != "local_rule_backend":
            scope_cache = self._cache.get(skey, {})
            for pid, cached in scope_cache.items():
                if pid in seen_ids:
                    continue
                if cached.get("status", "active") != "active":
                    continue
                rec_utc = timestamp(cached["recorded_at"], "recorded_at")
                if rec_utc > cutoff_utc:
                    continue
                if not _item_active_at(cached, ctx_utc):
                    continue
                seen_ids.add(pid)
                active_prefs.append(dict(cached))
                claims.append({"source_event_ids": [pid], "profile_item_id": pid})

            if not scope_cache:
                for idx, entry in enumerate(entries, start=1):
                    if not isinstance(entry, Mapping):
                        continue
                    memory_text = entry.get("memory") or entry.get("content")
                    if not memory_text:
                        continue
                    pid = str(entry.get("id") or f"mem0-{idx}")
                    if pid in seen_ids:
                        continue
                    seen_ids.add(pid)
                    active_prefs.append(
                        {
                            "profile_item_id": pid,
                            "category": "general",
                            "content": str(memory_text),
                            "temporary": False,
                            "validity_start": ctx_iso,
                            "validity_end": None,
                            "condition": {},
                        }
                    )
                    claims.append({"source_event_ids": [pid], "profile_item_id": pid})

        if active_prefs:
            return {
                "store": self.name,
                "answer_status": "supported",
                "active_preferences": active_prefs,
                "claims": claims,
                "unknowns": [],
            }
        return {
            "store": self.name,
            "answer_status": "unknown",
            "active_preferences": [],
            "claims": [],
            "unknowns": ["无适用于该时段的已知偏好"],
        }

    def forget_user(self, scope: Mapping[str, str]) -> dict[str, Any]:
        skey = _normalize_scope(scope)
        user_id = _scope_user_id(skey)
        cleared_cache = len(self._cache.pop(skey, {}))
        backend_res = self._client.delete_all(user_id=user_id)
        deleted_backend = (
            int(backend_res.get("deleted_count", 0))
            if isinstance(backend_res, Mapping)
            else 0
        )
        return {
            "deleted_count": max(deleted_backend, cleared_cache),
            "cache_cleared": cleared_cache,
        }
