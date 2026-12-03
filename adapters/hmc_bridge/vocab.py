"""Vocabulary, slot validation, and dynamic alias registry for HMC bridge."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any


# Mapping from home-memory-companion (HMC) class names to canonical A0 object IDs.
HMC_TO_CANONICAL_OBJECT: dict[str, str] = {
    "keys": "key",
    "key": "key",
    "house_key": "key",
    "car_key": "key",
    "spare_key": "key",
    "glasses_case": "glasses",
    "glasses": "glasses",
    "medicine_box": "medicine_box",
    "pill_box": "medicine_box",
    "remote_control": "remote",
    "remote": "remote",
    "wallet": "wallet",
    "phone": "phone",
    "mobile_phone": "phone",
    "cup": "cup",
    "mug": "cup",
    "charger": "charger",
}

# Reverse mapping from canonical A0 object IDs to preferred HMC class names.
CANONICAL_TO_HMC_OBJECT: dict[str, str] = {
    "key": "keys",
    "glasses": "glasses_case",
    "medicine_box": "medicine_box",
    "remote": "remote",
    "wallet": "wallet",
    "phone": "phone",
    "cup": "cup",
    "charger": "charger",
}

# Default elder-friendly Chinese labels for canonical object IDs.
DEFAULT_OBJECT_LABELS: dict[str, str] = {
    "key": "钥匙",
    "glasses": "眼镜",
    "medicine_box": "药盒",
    "remote": "遥控器",
    "wallet": "钱包",
    "phone": "手机",
    "cup": "水杯",
    "charger": "充电器",
}

# Default elder-friendly Chinese labels for HMC / A0 slot IDs.
DEFAULT_SLOT_LABELS: dict[str, str] = {
    "entry.cabinet.top": "玄关柜台面",
    "living.coffee.top": "客厅茶几",
    "living.sofa.left": "客厅沙发左侧",
    "living.sofa.right": "客厅沙发右侧",
    "dining.table.top": "餐桌",
    "bedroom.nightstand.top": "卧室床头柜",
    "entrance": "玄关",
    "coffee_table": "茶几",
    "sofa": "沙发",
    "table": "餐桌",
    "desk": "书桌",
    "drawer": "抽屉",
    "counter": "台面",
    "kitchen": "厨房台面",
}

_LABEL_TO_CANONICAL_OBJECT: dict[str, str] = {
    label: canonical for canonical, label in DEFAULT_OBJECT_LABELS.items()
}


def _normalize_key(text: str) -> str:
    return text.strip().lower()


def to_canonical_object_id(cls_or_id: str) -> str:
    """Map an HMC class name or alias to a canonical A0 object_id.

    Unknown non-empty identifiers are returned stripped as-is so custom
    household items remain usable.
    """
    if not isinstance(cls_or_id, str) or not cls_or_id.strip():
        raise ValueError("object class or ID must be a non-empty string")
    cleaned = cls_or_id.strip()
    lowered = cleaned.lower()
    if lowered in HMC_TO_CANONICAL_OBJECT:
        return HMC_TO_CANONICAL_OBJECT[lowered]
    if cleaned in _LABEL_TO_CANONICAL_OBJECT:
        return _LABEL_TO_CANONICAL_OBJECT[cleaned]
    return cleaned


def to_hmc_object_id(canonical_id: str) -> str:
    """Map a canonical A0 object_id back to its default HMC class name."""
    if not isinstance(canonical_id, str) or not canonical_id.strip():
        raise ValueError("canonical_id must be a non-empty string")
    cleaned = canonical_id.strip()
    return CANONICAL_TO_HMC_OBJECT.get(cleaned.lower(), cleaned)


def object_label(
    object_id: str | None,
    custom_labels: Mapping[str, str] | None = None,
) -> str:
    """Return an elder-friendly Chinese display name for an object_id."""
    if not object_id:
        return "这件东西"
    canonical = to_canonical_object_id(object_id)
    if custom_labels:
        if object_id in custom_labels:
            return custom_labels[object_id]
        if canonical in custom_labels:
            return custom_labels[canonical]
    return DEFAULT_OBJECT_LABELS.get(canonical, "这件东西")


def slot_label(
    slot_id: str | None,
    custom_labels: Mapping[str, str] | None = None,
) -> str:
    """Return an elder-friendly Chinese display name for a slot_id."""
    if not slot_id:
        return "之前那个位置"
    if custom_labels and slot_id in custom_labels:
        return custom_labels[slot_id]
    return DEFAULT_SLOT_LABELS.get(slot_id, "指定台面")


class SlotValidator:
    """Validate structured slot IDs against an optional allowed set.

    Prevents upstream models from fabricating nonexistent household locations.
    """

    def __init__(self, allowed_slots: Iterable[str] | None = None):
        if allowed_slots is None:
            self._allowed: frozenset[str] | None = None
        else:
            cleaned = []
            for slot in allowed_slots:
                if not isinstance(slot, str) or not slot.strip():
                    raise ValueError("allowed_slots must contain non-empty strings")
                cleaned.append(slot.strip())
            self._allowed = frozenset(cleaned)

    @property
    def allowed_slots(self) -> frozenset[str] | None:
        return self._allowed

    def is_allowed(self, slot_id: str | None) -> bool:
        if not isinstance(slot_id, str) or not slot_id.strip():
            return False
        if self._allowed is None:
            return True
        return slot_id.strip() in self._allowed

    def validate(self, slot_id: str | None, *, required: bool = True) -> str | None:
        if slot_id is None:
            if required:
                raise ValueError("slot_id is required")
            return None
        if not isinstance(slot_id, str) or not slot_id.strip():
            raise ValueError("slot_id must be a non-empty string")
        cleaned = slot_id.strip()
        if self._allowed is not None and cleaned not in self._allowed:
            raise ValueError(f"slot_id {cleaned!r} is not in allowed_slots")
        return cleaned


class AliasRegistry:
    """Bidirectional object vocabulary with auditable alias add/withdraw."""

    def __init__(
        self,
        *,
        base_mapping: Mapping[str, str] | None = None,
        initial_aliases: Mapping[str, str] | None = None,
    ):
        source_map = HMC_TO_CANONICAL_OBJECT if base_mapping is None else base_mapping
        self._base: dict[str, str] = {
            _normalize_key(k): v.strip() for k, v in source_map.items()
        }
        self._labels: dict[str, str] = {
            _normalize_key(label): canonical
            for canonical, label in DEFAULT_OBJECT_LABELS.items()
        }
        self._dynamic: dict[str, str] = {}
        self._history: list[dict[str, Any]] = []

        if initial_aliases:
            for alias, canonical in initial_aliases.items():
                self._dynamic[_normalize_key(alias)] = to_canonical_object_id(canonical)

    @property
    def history(self) -> list[dict[str, Any]]:
        """Return a shallow copy of the alias change audit trail."""
        return [dict(entry) for entry in self._history]

    def add_alias(
        self,
        alias: str,
        canonical_object_id: str,
        *,
        recorded_at: str,
    ) -> dict[str, Any]:
        if not isinstance(alias, str) or not alias.strip():
            raise ValueError("alias must be a non-empty string")
        if not isinstance(canonical_object_id, str) or not canonical_object_id.strip():
            raise ValueError("canonical_object_id must be a non-empty string")
        if not isinstance(recorded_at, str) or not recorded_at.strip():
            raise ValueError("recorded_at must be a non-empty string")

        cleaned_alias = alias.strip()
        canonical = to_canonical_object_id(canonical_object_id)
        key = _normalize_key(cleaned_alias)
        self._dynamic[key] = canonical

        entry = {
            "action": "add",
            "alias": cleaned_alias,
            "canonical_object_id": canonical,
            "recorded_at": recorded_at.strip(),
        }
        self._history.append(entry)
        return dict(entry)

    def withdraw_alias(
        self,
        alias: str,
        *,
        recorded_at: str,
    ) -> dict[str, Any]:
        if not isinstance(alias, str) or not alias.strip():
            raise ValueError("alias must be a non-empty string")
        if not isinstance(recorded_at, str) or not recorded_at.strip():
            raise ValueError("recorded_at must be a non-empty string")

        cleaned_alias = alias.strip()
        key = _normalize_key(cleaned_alias)
        previous = self._dynamic.pop(key, None)

        entry = {
            "action": "withdraw",
            "alias": cleaned_alias,
            "canonical_object_id": previous,
            "existed": previous is not None,
            "recorded_at": recorded_at.strip(),
        }
        self._history.append(entry)
        return dict(entry)

    def resolve(self, text_or_id: str | None) -> str | None:
        """Resolve an alias, HMC class name, Chinese label, or canonical ID."""
        if not isinstance(text_or_id, str) or not text_or_id.strip():
            return None
        key = _normalize_key(text_or_id)
        if key in self._dynamic:
            return self._dynamic[key]
        if key in self._base:
            return self._base[key]
        if key in self._labels:
            return self._labels[key]
        return None
