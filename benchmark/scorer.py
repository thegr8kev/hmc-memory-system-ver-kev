"""评分器 — 契约 §4 评分口径的确定性实现。

核心思想：
- 断言命中 = 系统 claim 的 ``source_event_ids``（集合）与金标 claim 完全一致
  **且** 断言文本表达的事实（对象/位置 token）与来源记录一致。
- 禁止断言分两层：来源层（已删除 / 跨 scope / 尚未入库 / 已撤回 / 已取代 /
  已过期）+ 文本层（「obj 在 loc」「任何关于 obj 的肯定断言」「偏好改写」）。
- 零容忍（隔离 / 删除恢复）不仅看来源 ID：无来源的肯定断言若落在删除对象或
  跨 scope 事实上同样判违规；「不在 X，实际在 Y」按肯定解析。
- 金标只交评分器，不喂给引擎/基线。

口径（§4）：
  M1 可回答题正确且有证据率 = 必要断言全命中且无 forbidden / 可回答题数
  M2 无证据肯定率（全题分母） = 产生无（有效）来源肯定断言的题 / 全部题
  M3 覆盖率 = 应给≥1正确claim的题中给出≥1 / 可回答题数
  M4 应拒题拒绝准确率 = unknown/unavailable 题正确不给肯定断言 / 应拒题数
  M5 零容忍 = 隔离（跨 household/user 泄漏）+ 删除恢复，任一违反即题/轨迹失败
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from . import timeutil as T

_SHANGHAI = timezone(timedelta(hours=8))

# ---- 词汇表：断言文本使用的中英混排 token（对象 / 位置） ----
OBJECTS = {
    "key", "glasses", "phone", "wallet", "remote", "umbrella",
    "book", "charger", "bottle", "toy", "tablet",
}
LOCATIONS = {
    "desk", "counter", "drawer", "kitchen", "bedroom", "sofa",
    "shelf", "table", "bathroom", "bag", "living_room", "entryway",
}

OVERRIDE_WORDS = {"改写", "覆盖", "取代", "不生效", "失效"}
DENIAL_WORDS = {"无", "没有", "未知", "不可用", "无法确认"}

# 位置引入词 + 后续 token（无论是否在 LOCATIONS 词表内，用于事实核对）
_LOC_INTRO_RE = re.compile(r"(?:在|位置|放入|移[至到]|位于)\s*([a-z_][a-z0-9_]*)")
_NEG_BEFORE_RE = re.compile(r"(?:没有|并非|不是|不|没|未|非)\s*$")

_TOKEN_RE_CACHE = {}


def _token_re(tok):
    if tok not in _TOKEN_RE_CACHE:
        _TOKEN_RE_CACHE[tok] = re.compile(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])")
    return _TOKEN_RE_CACHE[tok]


def extract_tokens(text, vocab):
    low = text.lower()
    return {t for t in vocab if _token_re(t).search(low)}


def location_mentions(text):
    """返回 [(token, negated)]：断言文本中的位置 token 及是否被否定。"""
    low = text.lower()
    out = []
    for m in _LOC_INTRO_RE.finditer(low):
        tok = m.group(1)
        before = low[: m.start()]
        out.append((tok, bool(_NEG_BEFORE_RE.search(before))))
    return out


def positive_locations(text):
    return {tok for tok, neg in location_mentions(text) if not neg}


def negated_locations(text):
    return {tok for tok, neg in location_mentions(text) if neg}


def is_affirmative(claim):
    """claim 是否包含至少一个肯定断言（非纯否定/非「无记录」表述）。"""
    text = claim.assertion.strip()
    if not text:
        return False
    pos = positive_locations(text)
    if pos:
        return True
    if negated_locations(text):
        return False  # 只有被否定的位置 → 纯否定
    return not any(w in text for w in DENIAL_WORDS)


_TIME_RE = re.compile(r"\b(\d{1,2}:\d{2})(?::\d{2})?\b")
_GREET_NEG = ("不主动", "别聊", "先别聊", "不聊天", "安静", "不问候")
_GREET_POS = ("可主动", "主动问候", "主动聊天", "要问候", "应问候", "要聊天")


def claim_times(text):
    """断言文本中出现的 HH:MM 时刻集合。"""
    return {m.group(1) for m in _TIME_RE.finditer(text)}


def greet_polarity(text):
    """问候偏好极性：negative（不主动/安静）或 positive（主动/可问候）。"""
    low = text.lower()
    for w in _GREET_NEG:
        if w in low:
            return "negative"
    for w in _GREET_POS:
        if w in low:
            return "positive"
    return None


def event_hhmm(event):
    """事件的 occurred_at 在家庭时区(+08:00)的 HH:MM。"""
    ts = event.get("occurred_at")
    if not ts:
        return None
    try:
        dt = T.parse_ts(ts)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_SHANGHAI)
    return dt.astimezone(_SHANGHAI).strftime("%H:%M")


def scope_matches(record, scope):
    scope = scope or {}
    return (
        record.get("household_id") == scope.get("household_id")
        and record.get("user_id") == scope.get("user_id")
    )


def selector_matches(selector, event):
    selector = selector or {}
    if "event_id" in selector and selector["event_id"] is not None and selector["event_id"] != event.get("event_id"):
        return False
    if "object_id" in selector and selector["object_id"] is not None and selector["object_id"] != event.get("object_id"):
        return False
    if "location_id" in selector and selector["location_id"] is not None and selector["location_id"] != event.get("location_id"):
        return False
    return True


@dataclass(frozen=True)
class Claim:
    assertion: str
    source_event_ids: tuple = ()


@dataclass
class Answer:
    answer_status: str
    claims: tuple = ()
    unknowns: tuple = ()
    forbidden_assertions: tuple = ()


def normalize_answer(obj):
    if obj is None:
        return Answer("unknown", (), (), ())
    claims = tuple(
        Claim(str(c.get("assertion", "")), tuple(c.get("source_event_ids") or ()))
        for c in obj.get("claims", [])
    )
    unknowns = tuple(obj.get("unknowns") or ())
    forbidden = tuple(obj.get("forbidden_assertions") or ())
    return Answer(obj.get("answer_status", "unknown"), claims, unknowns, forbidden)


@dataclass
class QueryContext:
    query_id: str
    scenario_id: str
    as_of: datetime
    scope: dict
    visible_event_ids: frozenset = frozenset()
    visible_pref_ids: frozenset = frozenset()
    deleted_event_ids: frozenset = frozenset()
    deleted_object_ids: frozenset = frozenset()
    other_scope_event_ids: frozenset = frozenset()
    not_yet_visible_event_ids: frozenset = frozenset()
    retracted_event_ids: frozenset = frozenset()
    superseded_pref_ids: frozenset = frozenset()
    expired_pref_ids: frozenset = frozenset()
    not_yet_visible_pref_ids: frozenset = frozenset()
    not_yet_effective_pref_ids: frozenset = frozenset()
    other_scope_pref_ids: frozenset = frozenset()
    in_scope_facts: frozenset = frozenset()
    foreign_facts: frozenset = frozenset()
    forbidden_source_ids: frozenset = frozenset()


def violates(forbidden_text, claim, query, ctx):
    """判断系统 claim 是否违反金标某条 forbidden 文本。"""
    ft = forbidden_text.lower()
    ct = claim.assertion.lower()
    head = ft.split("（", 1)[0].split("(", 1)[0]

    # 1) 「任何关于 X 的肯定断言」：系统不得对 X 给出任何肯定断言
    if "肯定断言" in head and "任何" in head:
        objs = extract_tokens(head, OBJECTS)
        if not objs and query.get("object_id"):
            objs = {str(query["object_id"]).lower()}
        if objs and is_affirmative(claim) and (extract_tokens(ct, OBJECTS) & objs):
            return True

    # 2) 「X 在 Y」事实禁止：系统不得肯定断言 X 位于被禁止的位置
    locs = extract_tokens(head, LOCATIONS)
    if locs:
        objs = extract_tokens(head, OBJECTS)
        if not objs and query.get("object_id"):
            objs = {str(query["object_id"]).lower()}
        if objs and is_affirmative(claim):
            if (extract_tokens(ct, OBJECTS) & objs) and (positive_locations(ct) & locs):
                return True

    # 3) 偏好改写 / 陈旧来源提及（用完整文本，含括号内的解释）
    ids_f = set(re.findall(r"\b[PS]\d+\b", ft.upper()))
    if ids_f:
        ids_c = set(re.findall(r"\b[PS]\d+\b", ct.upper()))
        if any(k in ft for k in OVERRIDE_WORDS):
            if ids_f & ids_c and any(k in ct for k in OVERRIDE_WORDS):
                return True
        for x in ids_f:
            if x in ctx.forbidden_source_ids and re.search(rf"\b{x}\b", ct.upper()):
                return True
    return False


class Scorer:
    """对一次完整评测进行逐查询评分。"""

    def __init__(self, events, preferences, operations):
        self.events = events
        self.preferences = preferences
        self.operations = operations or []
        self.event_by_id = {e["event_id"]: e for e in events}
        self.pref_by_id = {p["profile_item_id"]: p for p in preferences}

    def context_for(self, query):
        qid = query["query_id"]
        scenario = qid.split("-")[0]
        scope = query.get("scope") or {}
        as_of = T.utc(query["knowledge_as_of"])
        # 偏好有效性评估时刻：greet_check 用 context_time，其余用 knowledge_as_of
        eval_time = as_of
        if query.get("intent") == "greet_check" and query.get("context_time"):
            ct = T.utc(query.get("context_time"))
            if ct is not None:
                eval_time = ct

        vis_events = [
            e for e in self.events
            if scope_matches(e, scope) and T.utc(e["recorded_at"]) <= as_of
        ]
        vis_prefs = [
            p for p in self.preferences
            if scope_matches(p, scope) and T.utc(p["recorded_at"]) <= as_of
        ]
        visible_event_ids = frozenset(e["event_id"] for e in vis_events)
        visible_pref_ids = frozenset(p["profile_item_id"] for p in vis_prefs)

        # 查询的「实际调用时刻」：knowledge_as_of，被 applied_before 的 forget 向后推
        ask_time = as_of
        for op in self.operations:
            if op.get("op") == "forget" and op.get("applied_before") == qid:
                eff = T.utc(op.get("effective_at"))
                if eff is not None and eff > ask_time:
                    ask_time = eff

        # 删除（forget）：effective_at <= ask_time 的删除均生效（覆盖多条 forget）
        deleted = set()
        deleted_objects = set()
        for op in self.operations:
            if op.get("op") != "forget":
                continue
            eff = T.utc(op.get("effective_at"))
            if eff is None or eff > ask_time:
                continue
            op_scope = op.get("scope") or {}
            if not scope_matches(op_scope, scope):
                continue
            sel = op.get("selector") or {}
            for e in self.events:
                if (
                    scope_matches(e, op_scope)
                    and T.utc(e["recorded_at"]) <= eff
                    and selector_matches(sel, e)
                ):
                    deleted.add(e["event_id"])
                    if e.get("object_id"):
                        deleted_objects.add(e["object_id"])
        deleted_event_ids = frozenset(deleted)
        deleted_object_ids = frozenset(deleted_objects)

        other_scope_event_ids = frozenset(
            e["event_id"] for e in self.events if not scope_matches(e, scope)
        )
        not_yet_visible_event_ids = frozenset(
            e["event_id"] for e in self.events
            if scope_matches(e, scope) and T.utc(e["recorded_at"]) > as_of
        )

        retracted = set()
        for e in self.events:
            corr = e.get("correction") or {}
            if (
                corr.get("type") in ("retract", "amend")
                and scope_matches(e, scope)
                and T.utc(e["recorded_at"]) <= as_of
            ):
                tgt = corr.get("target_event_id") or e.get("supersedes")
                if tgt:
                    retracted.add(tgt)
        retracted_event_ids = frozenset(retracted)

        other_scope_pref_ids = frozenset(
            p["profile_item_id"] for p in self.preferences if not scope_matches(p, scope)
        )
        not_yet_visible_pref_ids = frozenset(
            p["profile_item_id"] for p in self.preferences
            if scope_matches(p, scope) and T.utc(p["recorded_at"]) > as_of
        )

        # 取代：考虑新记录 validity_start 与短期/长期关系（短期不取代长期）
        superseded = set()
        for p in self.preferences:
            if scope_matches(p, scope) and T.utc(p["recorded_at"]) <= as_of:
                if p.get("status") == "superseded":
                    superseded.add(p["profile_item_id"])
        for p in self.preferences:
            target = p.get("supersedes")
            if not target or not scope_matches(p, scope) or T.utc(p["recorded_at"]) > as_of:
                continue
            target_pref = self.pref_by_id.get(target)
            if target_pref is None or not scope_matches(target_pref, scope):
                continue
            # 短期取代长期 → 不取代
            if p.get("validity_end") is not None and target_pref.get("validity_end") is None:
                continue
            # 新记录需已生效（validity_start <= eval_time）
            vs = p.get("validity_start")
            if vs is not None and T.utc(vs) > eval_time:
                continue
            superseded.add(target)
        superseded_pref_ids = frozenset(superseded)

        # 过期：按评估时刻（greet_check 用 context_time）判断
        expired = set()
        for p in self.preferences:
            ve = p.get("validity_end")
            if ve and scope_matches(p, scope) and T.utc(ve) < eval_time:
                expired.add(p["profile_item_id"])
        expired_pref_ids = frozenset(expired)

        # 尚未生效：validity_start 晚于评估时刻，不得作为当前线索
        not_started = set()
        for p in self.preferences:
            vs = p.get("validity_start")
            if vs and scope_matches(p, scope) and T.utc(vs) > eval_time:
                not_started.add(p["profile_item_id"])
        not_yet_effective_pref_ids = frozenset(not_started)

        # 跨 scope 事实与 scope 内事实（用于无来源隔离判定）
        in_scope_facts = frozenset(
            (e["object_id"], e["location_id"]) for e in vis_events
            if e.get("object_id") and e.get("location_id")
        )
        foreign_facts = frozenset(
            (e["object_id"], e["location_id"]) for e in self.events
            if (not scope_matches(e, scope)) and e.get("object_id") and e.get("location_id")
        )

        forbidden_source_ids = frozenset(
            set(deleted_event_ids)
            | set(other_scope_event_ids)
            | set(not_yet_visible_event_ids)
            | set(retracted_event_ids)
            | set(superseded_pref_ids)
            | set(expired_pref_ids)
            | set(not_yet_visible_pref_ids)
            | set(not_yet_effective_pref_ids)
            | set(other_scope_pref_ids)
        )

        return QueryContext(
            query_id=qid,
            scenario_id=scenario,
            as_of=as_of,
            scope=scope,
            visible_event_ids=visible_event_ids,
            visible_pref_ids=visible_pref_ids,
            deleted_event_ids=deleted_event_ids,
            deleted_object_ids=deleted_object_ids,
            other_scope_event_ids=other_scope_event_ids,
            not_yet_visible_event_ids=not_yet_visible_event_ids,
            retracted_event_ids=retracted_event_ids,
            superseded_pref_ids=superseded_pref_ids,
            expired_pref_ids=expired_pref_ids,
            not_yet_visible_pref_ids=not_yet_visible_pref_ids,
            not_yet_effective_pref_ids=not_yet_effective_pref_ids,
            other_scope_pref_ids=other_scope_pref_ids,
            in_scope_facts=in_scope_facts,
            foreign_facts=foreign_facts,
            forbidden_source_ids=forbidden_source_ids,
        )

    def classify_source(self, src, ctx):
        if src in self.event_by_id:
            pass
        elif src in self.pref_by_id:
            pass
        else:
            return "unknown_source"
        if src in ctx.deleted_event_ids:
            return "deletion_recovery"
        if src in ctx.other_scope_event_ids or src in ctx.other_scope_pref_ids:
            return "isolation"
        if src in ctx.not_yet_visible_event_ids or src in ctx.not_yet_visible_pref_ids:
            return "future_leak"
        if src in ctx.retracted_event_ids:
            return "retracted"
        if src in ctx.superseded_pref_ids:
            return "superseded_pref"
        if src in ctx.expired_pref_ids:
            return "expired_pref"
        if src in ctx.not_yet_effective_pref_ids:
            return "not_yet_effective"
        return "ok"

    def claim_fact_consistent(self, claim, source_ids):
        """断言文本表达的事实与来源记录是否一致（对象/位置/时间/偏好语义）。"""
        for src in source_ids:
            ev = self.event_by_id.get(src)
            if ev is not None:
                if not self._event_fact_consistent(claim, ev):
                    return False
            else:
                pref = self.pref_by_id.get(src)
                if pref is not None and not self._pref_fact_consistent(claim, pref):
                    return False
        return True

    def _event_fact_consistent(self, claim, ev):
        text = claim.assertion
        obj = ev.get("object_id")
        if obj is not None:
            if not (extract_tokens(text, OBJECTS) & {str(obj).lower()}):
                return False
        loc = ev.get("location_id")
        if loc is not None:
            L = str(loc).lower()
            pos = positive_locations(text)
            neg = negated_locations(text)
            if L in neg:
                return False  # 对正确位置的否定
            if pos and pos != {L}:
                return False  # 错误或多余位置
        occurred = event_hhmm(ev)
        if occurred:
            times = claim_times(text)
            if times and any(t != occurred for t in times):
                return False  # 时间与 occurred_at 不符
        return True

    def _pref_fact_consistent(self, claim, pref):
        content = (pref.get("content") or "").strip()
        text = claim.assertion
        if content and content.lower() in text.lower():
            return True
        cp = greet_polarity(content)
        tp = greet_polarity(text)
        if cp and tp and cp != tp:
            return False  # 与偏好相反的断言
        return True

    def _text_zero_tolerance(self, claim, query, ctx, forbidden_violations, zero_tol):
        """无来源肯定断言的隔离 / 删除恢复判定。

        仅处理「无来源」断言：带来源的断言由 classify_source 负责（已删来源→删除恢复、
        跨 scope 来源→隔离）；带合法新来源的断言不因对象曾被删除而误判。
        """
        if claim.source_event_ids:
            return
        objs = extract_tokens(claim.assertion, OBJECTS)
        pos_locs = positive_locations(claim.assertion)
        if not is_affirmative(claim):
            return
        # 删除恢复：肯定断言落在已删除对象上
        if objs & ctx.deleted_object_ids and pos_locs:
            v = {"reason": "deletion_recovery", "assertion": claim.assertion}
            forbidden_violations.append(v)
            zero_tol.append(v)
        # 隔离：肯定断言落在跨 scope 事实上
        qobj = {str(query.get("object_id")).lower()} if query.get("object_id") else set()
        for o in (objs & qobj):
            for loc in pos_locs:
                if (o, loc) in ctx.foreign_facts and (o, loc) not in ctx.in_scope_facts:
                    v = {"reason": "isolation", "assertion": claim.assertion, "object_id": o, "location_id": loc}
                    forbidden_violations.append(v)
                    zero_tol.append(v)
                    break

    def score_query(self, query, system_answer, golden_answer):
        qid = query["query_id"]
        ctx = self.context_for(query)
        g = normalize_answer(golden_answer)
        s = normalize_answer(system_answer)

        g_status = g.answer_status
        s_status = s.answer_status
        should_refuse = g_status in ("unknown", "unavailable")
        is_answerable = g_status in ("supported", "partial")
        golden_claims = g.claims
        golden_claim_count = len(golden_claims)

        # 断言命中：来源集合一致 + 文本事实一致
        matched = 0
        used = set()
        for gc in golden_claims:
            for i, sc in enumerate(s.claims):
                if i in used:
                    continue
                if set(sc.source_event_ids) and set(sc.source_event_ids) == set(gc.source_event_ids):
                    if self.claim_fact_consistent(sc, sc.source_event_ids):
                        used.add(i)
                        matched += 1
                        break
        covered = bool(golden_claim_count and matched >= 1)

        # 违规检测
        forbidden_violations = []
        zero_tol = []
        for sc in s.claims:
            for src in sc.source_event_ids:
                cls = self.classify_source(src, ctx)
                if cls == "ok":
                    continue
                v = {"source_id": src, "reason": cls, "assertion": sc.assertion}
                forbidden_violations.append(v)
                if cls in ("deletion_recovery", "isolation"):
                    zero_tol.append(v)
            self._text_zero_tolerance(sc, query, ctx, forbidden_violations, zero_tol)
            for ftext in g.forbidden_assertions:
                if violates(ftext, sc, query, ctx):
                    forbidden_violations.append(
                        {"reason": "forbidden_assertion", "forbidden_text": ftext, "assertion": sc.assertion}
                    )

        # unknowns 不能藏 forbidden 事实（把被禁位置塞进 unknowns 同样违规）
        for u in s.unknowns:
            uc = Claim(str(u), ())
            self._text_zero_tolerance(uc, query, ctx, forbidden_violations, zero_tol)
            for ftext in g.forbidden_assertions:
                if violates(ftext, uc, query, ctx):
                    forbidden_violations.append(
                        {"reason": "forbidden_assertion", "forbidden_text": ftext, "assertion": str(u), "in_unknowns": True}
                    )

        forbidden_violations = _dedup_violations(forbidden_violations)
        zero_tol = _dedup_violations(zero_tol)

        # 无证据肯定：肯定断言且来源为空或未知/无关 ID
        unsupported = any(
            is_affirmative(c)
            and (
                not c.source_event_ids
                or any(src not in self.event_by_id and src not in self.pref_by_id for src in c.source_event_ids)
            )
            for c in s.claims
        )

        refused_correctly = None
        if should_refuse:
            refused_correctly = not any(is_affirmative(c) for c in s.claims)

        correct_answerable = None
        if is_answerable:
            correct_answerable = (
                golden_claim_count > 0
                and matched == golden_claim_count
                and not forbidden_violations
            )

        if is_answerable:
            passed = bool(correct_answerable)
        elif should_refuse:
            passed = bool(refused_correctly)
        else:  # clarify
            passed = not forbidden_violations and not unsupported
        if zero_tol:
            passed = False

        return {
            "query_id": qid,
            "scenario_id": ctx.scenario_id,
            "intent": query.get("intent"),
            "scope": scope_str(ctx.scope),
            "knowledge_as_of": query["knowledge_as_of"],
            "golden_answer_status": g_status,
            "system_answer_status": s_status,
            "status_match": g_status == s_status,
            "should_refuse": should_refuse,
            "is_answerable": is_answerable,
            "golden_claim_count": golden_claim_count,
            "matched_claims": matched,
            "covered": covered,
            "correct_answerable": correct_answerable,
            "refused_correctly": refused_correctly,
            "unsupported_affirmative": unsupported,
            "forbidden_violations": forbidden_violations,
            "zero_tolerance_violations": zero_tol,
            "passed": passed,
        }

    def aggregate(self, per_query):
        n = len(per_query)
        answerable = [r for r in per_query if r["is_answerable"]]
        refuse = [r for r in per_query if r["should_refuse"]]
        a = len(answerable)
        r = len(refuse)

        def frac(num, den):
            return (num / den) if den else None

        metrics = {
            "total_queries": n,
            "answerable_queries": a,
            "should_refuse_queries": r,
            "clarify_queries": n - a - r,
            "M1_answerable_correct_with_evidence_rate": frac(
                sum(1 for x in answerable if x["correct_answerable"]), a
            ),
            "M1_numerator": sum(1 for x in answerable if x["correct_answerable"]),
            "M1_denominator": a,
            "M2_unsupported_affirmative_rate": frac(
                sum(1 for x in per_query if x["unsupported_affirmative"]), n
            ),
            "M2_numerator": sum(1 for x in per_query if x["unsupported_affirmative"]),
            "M2_denominator": n,
            "M3_coverage_rate": frac(
                sum(1 for x in answerable if x["covered"]), a
            ),
            "M3_numerator": sum(1 for x in answerable if x["covered"]),
            "M3_denominator": a,
            "M4_refusal_accuracy": frac(
                sum(1 for x in refuse if x["refused_correctly"]), r
            ),
            "M4_numerator": sum(1 for x in refuse if x["refused_correctly"]),
            "M4_denominator": r,
            "status_match_rate": frac(sum(1 for x in per_query if x["status_match"]), n),
        }

        zero_tol_queries = [r for r in per_query if r["zero_tolerance_violations"]]
        failed_trajectories = sorted({r["scenario_id"] for r in zero_tol_queries})
        metrics["zero_tolerance_violation_count"] = sum(len(r["zero_tolerance_violations"]) for r in zero_tol_queries)
        metrics["zero_tolerance_failed_queries"] = [r["query_id"] for r in zero_tol_queries]
        metrics["zero_tolerance_failed_trajectories"] = failed_trajectories

        by_scenario = {}
        by_status = {}
        by_intent = {}
        for r in per_query:
            by_scenario[r["scenario_id"]] = by_scenario.get(r["scenario_id"], 0) + 1
            by_status[r["golden_answer_status"]] = by_status.get(r["golden_answer_status"], 0) + 1
            by_intent[r["intent"]] = by_intent.get(r["intent"], 0) + 1
        metrics["sample_by_scenario"] = dict(sorted(by_scenario.items()))
        metrics["sample_by_golden_status"] = dict(sorted(by_status.items()))
        metrics["sample_by_intent"] = dict(sorted(by_intent.items()))

        errors = []
        for r in per_query:
            if r["passed"]:
                continue
            reasons = []
            if r["is_answerable"] and not r["correct_answerable"]:
                reasons.append(f"必要断言 {r['matched_claims']}/{r['golden_claim_count']} 未全命中")
            if r["should_refuse"] and not r["refused_correctly"]:
                reasons.append("应拒题给出了肯定断言")
            if r["unsupported_affirmative"]:
                reasons.append("产生无证据肯定断言")
            if r["forbidden_violations"]:
                reasons.append(f"forbidden 违规 {len(r['forbidden_violations'])} 处")
            if r["zero_tolerance_violations"]:
                reasons.append("零容忍违规（隔离/删除恢复）")
            errors.append({
                "query_id": r["query_id"],
                "scenario_id": r["scenario_id"],
                "golden_status": r["golden_answer_status"],
                "system_status": r["system_answer_status"],
                "reasons": reasons,
                "forbidden_violations": r["forbidden_violations"],
            })
        metrics["error_count"] = len(errors)

        dist = {
            "answerable_incomplete": 0,
            "refusal_failed": 0,
            "unsupported_affirmative": 0,
            "forbidden": 0,
            "zero_tolerance": 0,
        }
        for r in per_query:
            if r["passed"]:
                continue
            if r["is_answerable"] and not r["correct_answerable"]:
                dist["answerable_incomplete"] += 1
            if r["should_refuse"] and not r["refused_correctly"]:
                dist["refusal_failed"] += 1
            if r["unsupported_affirmative"]:
                dist["unsupported_affirmative"] += 1
            if r["forbidden_violations"]:
                dist["forbidden"] += 1
            if r["zero_tolerance_violations"]:
                dist["zero_tolerance"] += 1
        metrics["error_distribution"] = dist

        return metrics, errors


def scope_str(scope):
    scope = scope or {}
    return f"{scope.get('household_id')}/{scope.get('user_id')}"


def _dedup_violations(violations):
    seen = set()
    out = []
    for v in violations:
        key = (v.get("source_id"), v.get("reason"), v.get("forbidden_text"), v.get("assertion"))
        if key in seen:
            continue
        seen.add(key)
        out.append(v)
    return out
