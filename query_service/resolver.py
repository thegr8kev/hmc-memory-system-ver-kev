"""Deterministic Chinese/English locate-question -> canonical object_id resolver."""

from __future__ import annotations

import re

OBJECT_VOCABULARY: dict[str, tuple[str, ...]] = {
    "key": ("车钥匙", "门钥匙", "家门钥匙", "钥匙", "keys", "key"),
    "glasses": ("老花镜", "近视镜", "墨镜", "眼镜", "spectacles", "eyeglasses", "glasses"),
    "medicine_box": (
        "降压药",
        "药盒",
        "药瓶",
        "药箱",
        "药",
        "medicine_box",
        "pillbox",
        "medicine",
        "pills",
    ),
    "remote": ("电视遥控器", "空调遥控器", "遥控器", "遥控", "remote"),
    "wallet": ("钱包", "皮夹", "钱夹", "wallet"),
    "phone": ("智能手机", "手机", "电话", "cellphone", "phone"),
    "cup": ("保温杯", "水杯", "茶杯", "杯子", "mug", "cup"),
}


def _build_matcher() -> tuple[re.Pattern[str], dict[str, str]]:
    term_to_object: dict[str, str] = {}
    entries: list[tuple[str, bool]] = []
    for object_id, terms in OBJECT_VOCABULARY.items():
        for term in terms:
            key = term.lower()
            term_to_object[key] = object_id
            entries.append((term, term.isascii()))

    # Longest terms first so compound Chinese phrases (e.g. "老花镜", "降压药",
    # "车钥匙") and longer English tokens match before shorter substrings.
    entries.sort(key=lambda item: len(item[0]), reverse=True)

    parts: list[str] = []
    for term, is_ascii in entries:
        escaped = re.escape(term)
        if is_ascii:
            parts.append(rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])")
        else:
            parts.append(escaped)

    pattern = re.compile("|".join(parts), re.IGNORECASE)
    return pattern, term_to_object


_MATCHER, _TERM_TO_OBJECT = _build_matcher()


def extract_object_ids(question: str | None) -> list[str]:
    """Return deduplicated canonical object_ids mentioned in ``question`` in order."""
    if question is None:
        return []
    if not isinstance(question, str):
        raise ValueError("question must be a string or None")
    text = question.strip()
    if not text:
        return []

    matched: list[str] = []
    for match in _MATCHER.finditer(text):
        object_id = _TERM_TO_OBJECT[match.group(0).lower()]
        if object_id not in matched:
            matched.append(object_id)
    return matched


def resolve_locate_target(
    question: str | None,
    explicit_object_id: str | None = None,
) -> dict[str, str | None]:
    """Resolve a locate question and optional explicit object_id to a single target."""
    if question is not None and not isinstance(question, str):
        raise ValueError("question must be a string or None")
    if explicit_object_id is not None and not isinstance(explicit_object_id, str):
        raise ValueError("object_id must be a string or None")

    matched_ids = extract_object_ids(question)
    explicit = explicit_object_id.strip() if explicit_object_id is not None else ""

    if explicit:
        if len(matched_ids) > 1 or (len(matched_ids) == 1 and matched_ids[0] != explicit):
            return {
                "status": "clarify",
                "object_id": None,
                "reason": "问句目标与指定 object_id 不一致或包含多个物品，请明确单一查找目标",
            }
        return {
            "status": "resolved",
            "object_id": explicit,
            "reason": None,
        }

    if len(matched_ids) == 1:
        return {
            "status": "resolved",
            "object_id": matched_ids[0],
            "reason": None,
        }
    if len(matched_ids) > 1:
        return {
            "status": "clarify",
            "object_id": None,
            "reason": "一次只能查询一件物品，请明确要查找的具体物品",
        }
    return {
        "status": "clarify",
        "object_id": None,
        "reason": None,
    }
