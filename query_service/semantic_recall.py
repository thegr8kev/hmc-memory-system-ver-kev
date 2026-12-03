"""Zero-dependency 3-tier deterministic + char N-gram semantic object recall.

Provides:
- ``AliasStore``: runtime scoped & global dynamic nickname registration/withdrawal.
- ``VectorRecallPlugin``: protocol for plugging in external vector recall
  (e.g., ``sqlite-vec`` / ``bge-small-zh-v1.5``).
- ``SemanticRecallResolver``:
  - Tier 1: Exact canonical vocabulary + scoped dynamic aliases.
  - Tier 2: ASR homophone/typo dictionary + 1-char substitution tolerance on
    >=3-char Chinese canonical aliases.
  - Tier 3: Colloquial paraphrase anchors via char 1/2-gram cosine similarity
    (or pluggable external vector function) with strict anti-guessing gates.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Mapping, Sequence
import math
import re
from typing import Any, Protocol

OBJECT_VOCABULARY: dict[str, tuple[str, ...]] = {
    "key": (
        "家用钥匙",
        "大门钥匙",
        "备用钥匙",
        "家门钥匙",
        "车钥匙",
        "门钥匙",
        "钥匙",
        "house_key",
        "car_key",
        "keys",
        "key",
    ),
    "glasses": (
        "老花镜",
        "近视镜",
        "墨镜",
        "眼镜盒",
        "眼镜",
        "glasses_case",
        "spectacles",
        "eyeglasses",
        "glasses",
    ),
    "medicine_box": (
        "降压药",
        "药盒",
        "药瓶",
        "药箱",
        "药",
        "medicine_box",
        "pill_box",
        "pillbox",
        "medicine",
        "pills",
    ),
    "remote": (
        "电视遥控器",
        "空调遥控器",
        "遥控器",
        "遥控",
        "remote_control",
        "tv_remote",
        "remote",
    ),
    "wallet": ("钱包", "皮夹", "钱夹", "wallet"),
    "phone": (
        "智能手机",
        "手机",
        "电话",
        "mobile_phone",
        "smartphone",
        "cellphone",
        "phone",
    ),
    "cup": ("保温杯", "水杯", "茶杯", "杯子", "water_cup", "thermos", "mug", "cup"),
    "charger": ("手机充电器", "充电器", "充电线", "charger"),
}

# Tier 2: Unambiguous ASR homophone / single-character typo dictionary.
# Note: Intentionally omits ambiguous forms like "药匙" (overlaps "药" vs "匙").
ASR_TYPO_VOCABULARY: dict[str, tuple[str, ...]] = {
    "key": (
        "家门要匙",
        "车要匙",
        "门要匙",
        "车钥题",
        "门钥题",
        "钥题",
        "要匙",
        "钥使",
        "钥事",
    ),
    "glasses": (
        "老花境",
        "老花静",
        "老华镜",
        "近视境",
        "眼境",
        "眼静",
        "花镜",
        "墨境",
    ),
    "medicine_box": (
        "高血压药",
        "感冒药",
        "降压片",
        "降压要",
        "药片",
        "药丸",
        "药合",
        "要盒",
    ),
    "remote": (
        "电视摇控器",
        "空调摇控器",
        "电视摇控",
        "空调摇控",
        "电视遥空器",
        "遥空器",
        "摇控器",
        "摇空器",
        "遥控气",
        "遥控起",
        "摇控",
        "遥空",
    ),
    "wallet": (
        "钱夹子",
        "皮夹子",
        "前包",
        "钱报",
    ),
    "phone": (
        "智能手记",
        "老人机",
        "手记",
        "手鸡",
        "电画",
    ),
    "cup": (
        "保温壶",
        "茶缸子",
        "茶缸",
        "水壶",
        "保温悲",
        "水悲",
        "杯字",
    ),
}

# Tier 3: Colloquial elder paraphrase anchor sentences per canonical object_id.
PARAPHRASE_ANCHORS: dict[str, tuple[str, ...]] = {
    "key": (
        "开门锁门用的那串金属片",
        "开门锁门那串铁片",
        "进门开锁用的铁片串",
    ),
    "glasses": (
        "看书看报戴的镜子",
        "看字看报架在鼻梁上的镜片",
    ),
    "medicine_box": (
        "每天按时吃的那盒药片",
        "早晚按时服用的那盒白片子",
    ),
    "remote": (
        "换台调音量开电视的板子",
        "按频道调声音开关电视的小板子",
    ),
    "cup": (
        "平时喝水泡茶的壶",
        "喝热茶装开水的保温罐子",
    ),
    "wallet": (
        "装身份证零钱现金的包",
        "放钞票银行卡身份证的小皮夹",
    ),
    "phone": (
        "打电话发微信响铃的机器",
        "接听通话看微信刷视频的掌上机",
    ),
}

_MULTI_OBJECT_REASON = "一次只能查询一件物品，请明确要查找的具体物品"
_EXPLICIT_CONFLICT_REASON = "问句目标与指定 object_id 不一致或包含多个物品，请明确单一查找目标"

# Structural/function characters that must not be treated as a single typo substitution.
_TYPO_BLOCKED_CHARS = frozenset("的了呢吗啊呀吧在放哪找去是和与跟把给我你他她它这那都也还就")

# Query boilerplate stripped before char 1/2-gram paraphrase comparison.
_BOILERPLATE_PHRASES: tuple[str, ...] = (
    "放哪儿了",
    "放哪里了",
    "放在哪了",
    "放在哪里",
    "去哪儿了",
    "去哪里了",
    "放哪了",
    "去哪了",
    "在哪里",
    "在哪儿",
    "在哪",
    "帮我找一下",
    "帮我找",
    "找一下",
    "请问",
    "平时",
    "用的",
    "那个",
    "这个",
    "那串",
    "那盒",
    "那把",
    "那副",
    "东西",
    "我的",
    "一下",
)
_BOILERPLATE_CHARS = frozenset("的了呢吗啊呀吧是在放找我你他她它这那都？?！!，,。.、：:；;\"'“”‘’()（） ")


class VectorRecallPlugin(Protocol):
    """Protocol for pluggable external vector recall (e.g., sqlite-vec / bge-small-zh-v1.5)."""

    def recall(
        self,
        question: str,
        *,
        top_k: int = 3,
    ) -> Sequence[tuple[str, float]]:
        ...


def _is_cjk(ch: str) -> bool:
    return "\u4e00" <= ch <= "\u9fff"


def _build_pattern_matcher(
    vocabulary: Mapping[str, Sequence[str]],
) -> tuple[re.Pattern[str] | None, dict[str, str]]:
    term_to_object: dict[str, str] = {}
    entries: list[tuple[str, bool]] = []
    for object_id, terms in vocabulary.items():
        for term in terms:
            cleaned = term.strip()
            if not cleaned:
                continue
            key = cleaned.lower()
            term_to_object[key] = object_id
            entries.append((cleaned, cleaned.isascii()))

    if not entries:
        return None, term_to_object

    # Longest terms first so compound phrases match before shorter substrings.
    entries.sort(key=lambda item: len(item[0]), reverse=True)

    parts: list[str] = []
    seen_terms: set[str] = set()
    for term, is_ascii in entries:
        lowered = term.lower()
        if lowered in seen_terms:
            continue
        seen_terms.add(lowered)
        escaped = re.escape(term)
        if is_ascii:
            parts.append(rf"(?<![A-Za-z0-9_]){escaped}(?![A-Za-z0-9_])")
        else:
            parts.append(escaped)

    return re.compile("|".join(parts), re.IGNORECASE), term_to_object


_EXACT_MATCHER, _EXACT_TERM_TO_OBJECT = _build_pattern_matcher(OBJECT_VOCABULARY)
_TYPO_MATCHER, _TYPO_TERM_TO_OBJECT = _build_pattern_matcher(ASR_TYPO_VOCABULARY)

# >=3-char Chinese canonical aliases eligible for 1-char substitution tolerance.
_FUZZY_CHINESE_TERMS: tuple[tuple[str, str], ...] = tuple(
    (term, object_id)
    for object_id, terms in OBJECT_VOCABULARY.items()
    for term in terms
    if len(term) >= 3 and all(_is_cjk(ch) for ch in term)
)


def canonicalize_object_id(object_id: str) -> str:
    """Map known English/Chinese synonyms (e.g. ``keys``, ``glasses_case``) to canonical IDs."""
    cleaned = object_id.strip()
    if not cleaned:
        return cleaned
    return _EXACT_TERM_TO_OBJECT.get(cleaned.lower(), cleaned)


def _normalize_scope_key(scope: Mapping[str, str] | None) -> tuple[str, str]:
    if scope is None:
        return ("*", "*")
    if not isinstance(scope, Mapping):
        raise ValueError("scope must be a mapping or None")
    household_id = scope.get("household_id")
    user_id = scope.get("user_id")
    if not isinstance(household_id, str) or not household_id.strip():
        raise ValueError("scope.household_id must be a non-empty string")
    if not isinstance(user_id, str) or not user_id.strip():
        raise ValueError("scope.user_id must be a non-empty string")
    return (household_id.strip(), user_id.strip())


def _scope_key_to_dict(scope_key: tuple[str, str]) -> dict[str, str] | None:
    if scope_key == ("*", "*"):
        return None
    return {"household_id": scope_key[0], "user_id": scope_key[1]}


class AliasStore:
    """In-memory scoped & global dynamic alias registry for elder nicknames."""

    def __init__(self) -> None:
        # scope_key -> {alias_lower: (original_alias, canonical_object_id)}
        self._aliases: dict[tuple[str, str], dict[str, tuple[str, str]]] = {}

    def add_alias(
        self,
        scope: Mapping[str, str] | None,
        alias: str,
        object_id: str,
    ) -> dict[str, Any]:
        scope_key = _normalize_scope_key(scope)
        if not isinstance(alias, str) or not alias.strip():
            raise ValueError("alias must be a non-empty string")
        if not isinstance(object_id, str) or not object_id.strip():
            raise ValueError("object_id must be a non-empty string")

        clean_alias = alias.strip()
        canonical_obj = canonicalize_object_id(object_id)
        bucket = self._aliases.setdefault(scope_key, {})
        bucket[clean_alias.lower()] = (clean_alias, canonical_obj)
        return {
            "scope": _scope_key_to_dict(scope_key),
            "alias": clean_alias,
            "object_id": canonical_obj,
        }

    def withdraw_alias(
        self,
        scope: Mapping[str, str] | None,
        alias: str,
    ) -> bool:
        scope_key = _normalize_scope_key(scope)
        if not isinstance(alias, str) or not alias.strip():
            raise ValueError("alias must be a non-empty string")

        bucket = self._aliases.get(scope_key)
        if not bucket:
            return False
        removed = bucket.pop(alias.strip().lower(), None) is not None
        if not bucket:
            self._aliases.pop(scope_key, None)
        return removed

    def list_aliases(
        self,
        scope: Mapping[str, str] | None = None,
    ) -> list[dict[str, Any]]:
        scope_key = _normalize_scope_key(scope)
        merged: dict[str, tuple[str, str, tuple[str, str]]] = {}

        # Global aliases apply everywhere; scoped aliases override global ones.
        for key, (orig, obj_id) in self._aliases.get(("*", "*"), {}).items():
            merged[key] = (orig, obj_id, ("*", "*"))
        if scope_key != ("*", "*"):
            for key, (orig, obj_id) in self._aliases.get(scope_key, {}).items():
                merged[key] = (orig, obj_id, scope_key)

        items = [
            {
                "alias": orig,
                "object_id": obj_id,
                "scope": _scope_key_to_dict(src_scope),
            }
            for orig, obj_id, src_scope in merged.values()
        ]
        items.sort(key=lambda item: (item["object_id"], item["alias"]))
        return items

    def match_spans(
        self,
        text: str,
        scope: Mapping[str, str] | None = None,
    ) -> list[tuple[int, int, str]]:
        """Return non-overlapping ``(start, end, object_id)`` matches for active aliases."""
        active = self.list_aliases(scope)
        if not active:
            return []

        vocab: dict[str, list[str]] = {}
        for item in active:
            vocab.setdefault(item["object_id"], []).append(item["alias"])

        pattern, term_to_object = _build_pattern_matcher(vocab)
        if pattern is None:
            return []

        matches: list[tuple[int, int, str]] = []
        for m in pattern.finditer(text):
            obj_id = term_to_object[m.group(0).lower()]
            matches.append((m.start(), m.end(), obj_id))
        return matches


def _clean_for_paraphrase(text: str) -> str:
    cleaned = text.strip().lower()
    for phrase in _BOILERPLATE_PHRASES:
        cleaned = cleaned.replace(phrase, "")
    return "".join(ch for ch in cleaned if ch not in _BOILERPLATE_CHARS)


def _char_ngram_vector(text: str) -> Counter[str]:
    cleaned = _clean_for_paraphrase(text)
    if not cleaned:
        return Counter()
    vec: Counter[str] = Counter()
    for ch in cleaned:
        vec[ch] += 1
    for i in range(len(cleaned) - 1):
        # Weight 2-grams slightly higher so meaningful phrases dominate stray single chars.
        vec[cleaned[i : i + 2]] += 2
    return vec


def _cosine_similarity(a: Counter[str], b: Counter[str]) -> float:
    if not a or not b:
        return 0.0
    dot = sum(val * b[key] for key, val in a.items() if key in b)
    if dot <= 0:
        return 0.0
    norm_a = math.sqrt(sum(val * val for val in a.values()))
    norm_b = math.sqrt(sum(val * val for val in b.values()))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return dot / (norm_a * norm_b)


def _mask_spans(text: str, spans: Sequence[tuple[int, int]]) -> str:
    if not spans:
        return text
    chars = list(text)
    for start, end in spans:
        for idx in range(max(0, start), min(len(chars), end)):
            chars[idx] = " "
    return "".join(chars)


def _dedup_preserve_order(items: Sequence[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for item in items:
        if item not in seen:
            seen.add(item)
            out.append(item)
    return out


class SemanticRecallResolver:
    """Three-tier deterministic + local N-gram semantic object resolver."""

    def __init__(
        self,
        *,
        alias_store: AliasStore | None = None,
        vector_plugin: VectorRecallPlugin | None = None,
        external_vector_fn: Callable[[str], Sequence[tuple[str, float]]] | None = None,
        paraphrase_min_score: float = 0.35,
        paraphrase_min_margin: float = 0.12,
    ) -> None:
        self.alias_store = alias_store if alias_store is not None else AliasStore()
        self._vector_plugin = vector_plugin
        self._external_vector_fn = external_vector_fn
        self.paraphrase_min_score = paraphrase_min_score
        self.paraphrase_min_margin = paraphrase_min_margin

        self._anchor_vectors: dict[str, tuple[Counter[str], ...]] = {
            object_id: tuple(_char_ngram_vector(anchor) for anchor in anchors)
            for object_id, anchors in PARAPHRASE_ANCHORS.items()
        }

    def _match_tier2(self, remaining_text: str) -> list[str]:
        matched: list[str] = []
        covered_spans: list[tuple[int, int]] = []

        # 2a. Explicit ASR homophone / typo dictionary.
        if _TYPO_MATCHER is not None:
            for m in _TYPO_MATCHER.finditer(remaining_text):
                obj_id = _TYPO_TERM_TO_OBJECT[m.group(0).lower()]
                matched.append(obj_id)
                covered_spans.append((m.start(), m.end()))

        # 2b. Sliding-window 1-char substitution tolerance on >=3-char Chinese canonical aliases.
        uncovered = _mask_spans(remaining_text, covered_spans)
        for segment in re.findall(r"[\u4e00-\u9fff]{3,}", uncovered):
            seg_len = len(segment)
            # Check each window position across all eligible terms to detect ties cleanly.
            for term, obj_id in _FUZZY_CHINESE_TERMS:
                t_len = len(term)
                if seg_len < t_len:
                    continue
                for start in range(seg_len - t_len + 1):
                    window = segment[start : start + t_len]
                    diffs = [
                        (w_ch, t_ch)
                        for w_ch, t_ch in zip(window, term)
                        if w_ch != t_ch
                    ]
                    if len(diffs) == 1 and diffs[0][0] not in _TYPO_BLOCKED_CHARS:
                        matched.append(obj_id)

        return _dedup_preserve_order(matched)

    def _score_tier3(self, text: str) -> list[tuple[str, float]]:
        if self._external_vector_fn is not None:
            raw_scores = self._external_vector_fn(text)
            return self._aggregate_scores(raw_scores)
        if self._vector_plugin is not None:
            raw_scores = self._vector_plugin.recall(text)
            return self._aggregate_scores(raw_scores)

        cleaned = _clean_for_paraphrase(text)
        if len(cleaned) < 2:
            return []
        q_vec = _char_ngram_vector(text)
        if not q_vec:
            return []

        scores: list[tuple[str, float]] = []
        for object_id, anchor_vecs in self._anchor_vectors.items():
            best = max((_cosine_similarity(q_vec, avec) for avec in anchor_vecs), default=0.0)
            if best > 0.0:
                scores.append((object_id, best))
        scores.sort(key=lambda item: item[1], reverse=True)
        return scores

    @staticmethod
    def _aggregate_scores(raw_scores: Sequence[tuple[str, float]]) -> list[tuple[str, float]]:
        best_by_obj: dict[str, float] = {}
        for raw_obj, score in raw_scores:
            if not isinstance(raw_obj, str) or not raw_obj.strip():
                continue
            obj_id = canonicalize_object_id(raw_obj)
            fscore = float(score)
            if obj_id not in best_by_obj or fscore > best_by_obj[obj_id]:
                best_by_obj[obj_id] = fscore
        return sorted(best_by_obj.items(), key=lambda item: item[1], reverse=True)

    def resolve(
        self,
        question: str | None,
        explicit_object_id: str | None = None,
        *,
        scope: Mapping[str, str] | None = None,
    ) -> dict[str, str | None]:
        """Resolve ``question`` and optional ``explicit_object_id`` with anti-guessing gates."""
        if question is not None and not isinstance(question, str):
            raise ValueError("question must be a string or None")
        if explicit_object_id is not None and not isinstance(explicit_object_id, str):
            raise ValueError("object_id must be a string or None")

        text = question.strip() if question is not None else ""
        explicit = explicit_object_id.strip() if explicit_object_id is not None else ""

        matched_ids, match_mode = self._recall_from_question(text, scope=scope)

        if explicit:
            canonical_explicit = canonicalize_object_id(explicit)
            if len(matched_ids) > 1 or (
                len(matched_ids) == 1
                and canonicalize_object_id(matched_ids[0]) != canonical_explicit
            ):
                return {
                    "status": "clarify",
                    "object_id": None,
                    "reason": _EXPLICIT_CONFLICT_REASON,
                    "match_mode": None,
                }
            return {
                "status": "resolved",
                "object_id": explicit,
                "reason": None,
                "match_mode": "explicit",
            }

        if len(matched_ids) == 1:
            return {
                "status": "resolved",
                "object_id": matched_ids[0],
                "reason": None,
                "match_mode": match_mode,
            }
        if len(matched_ids) > 1:
            return {
                "status": "clarify",
                "object_id": None,
                "reason": _MULTI_OBJECT_REASON,
                "match_mode": None,
            }
        return {
            "status": "clarify",
            "object_id": None,
            "reason": None,
            "match_mode": None,
        }

    def _recall_from_question(
        self,
        text: str,
        *,
        scope: Mapping[str, str] | None = None,
    ) -> tuple[list[str], str | None]:
        if not text:
            return [], None

        # Tier 1a: Scoped & global dynamic aliases (highest span priority).
        alias_spans = self.alias_store.match_spans(text, scope=scope)
        alias_ids = _dedup_preserve_order([obj_id for _, _, obj_id in alias_spans])
        after_alias = _mask_spans(text, [(s, e) for s, e, _ in alias_spans])

        # Tier 1b: Exact canonical vocabulary on remaining text.
        exact_spans: list[tuple[int, int]] = []
        exact_ids_raw: list[str] = []
        if _EXACT_MATCHER is not None:
            for m in _EXACT_MATCHER.finditer(after_alias):
                exact_ids_raw.append(_EXACT_TERM_TO_OBJECT[m.group(0).lower()])
                exact_spans.append((m.start(), m.end()))
        exact_ids = _dedup_preserve_order(exact_ids_raw)
        after_tier1 = _mask_spans(after_alias, exact_spans)

        # Tier 2: ASR homophone/typo dictionary + 1-char substitution on remaining text.
        # Running Tier 2 on uncovered spans also catches mixed multi-object queries like
        # "钥匙和老花境在哪" so we clarify instead of silently dropping the second object.
        typo_ids = self._match_tier2(after_tier1)

        combined_1_2 = _dedup_preserve_order([*alias_ids, *exact_ids, *typo_ids])
        if len(combined_1_2) > 1:
            return combined_1_2, None
        if len(combined_1_2) == 1:
            if alias_ids:
                mode = "dynamic_alias"
            elif exact_ids:
                mode = "exact"
            else:
                mode = "typo_fuzzy"
            return combined_1_2, mode

        # Tier 3: Colloquial paraphrase / local N-gram cosine / external vector plugin.
        scores = self._score_tier3(text)
        if not scores:
            return [], None

        top_obj, top_score = scores[0]
        second_obj, second_score = scores[1] if len(scores) > 1 else (None, 0.0)

        if top_score < self.paraphrase_min_score:
            return [], None
        if second_obj is not None and second_score >= self.paraphrase_min_score:
            return [top_obj, second_obj], None
        if (top_score - second_score) < self.paraphrase_min_margin:
            return [], None

        return [top_obj], "paraphrase"
