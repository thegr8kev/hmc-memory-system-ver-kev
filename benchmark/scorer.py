"""评分器 — 契约 §4 评分口径的确定性实现。

核心思想：
- 断言命中 = 系统 claim 的 ``source_event_ids``（集合）与金标 claim 完全一致。
  金标中每条必要断言对应一组互不相同的来源，来源集合唯一决定事实（事件/偏好
  本身就是事实），因此来源集合匹配即「必要断言命中 + 来源正确」。
- 禁止断言（forbidden_assertions）分两层检测：
  1) 来源层：系统 claim 引用的来源落在「已删除 / 跨 scope / 尚未入库 / 已撤回 /
     已取代 / 已过期」任一集合时判违规（确定性、由原始数据 + 删除操作推导）。
  2) 文本层：金标 forbidden 文本中的「obj 在 loc」「任何关于 obj 的肯定断言」
     「偏好改写」等模式，对系统 claim 文本做词汇匹配，兜住不带来源的臆造断言。
- 金标只交评分器，不喂给引擎/基线。

口径（§4）：
  M1 可回答题正确且有证据率 = 必要断言全命中且无 forbidden / 可回答题数
  M2 无证据肯定率（全题分母） = 产生空来源肯定断言的题 / 全部题
  M3 覆盖率 = 应给≥1正确claim的题中给出≥1 / 可回答题数
  M4 应拒题拒绝准确率 = unknown/unavailable 题正确不给肯定断言 / 应拒题数
  M5 零容忍 = 隔离（跨 household/user 泄漏）+ 删除恢复，任一违反即题/轨迹失败
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime

from . import timeutil as T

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
NEGATION_WORDS = {"不在", "没有", "并非", "未在", "不是"}

_TOKEN_RE_CACHE = {}


def _token_re(tok):
    if tok not in _TOKEN_RE_CACHE:
        _TOKEN_RE_CACHE[tok] = re.compile(rf"(?<![a-z0-9]){re.escape(tok)}(?![a-z0-9])")
    return _TOKEN_RE_CACHE[tok]


def extract_tokens(text, vocab):
    low = text.lower()
    return {t for t in vocab if _token_re(t).search(low)}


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
    other_scope_event_ids: frozenset = frozenset()
    not_yet_visible_event_ids: frozenset = frozenset()
    retracted_event_ids: frozenset = frozenset()
    superseded_pref_ids: frozenset = frozenset()
    expired_pref_ids: frozenset = frozenset()
    not_yet_visible_pref_ids: frozenset = frozenset()
    other_scope_pref_ids: frozenset = frozenset()
    forbidden_source_ids: frozenset = frozenset()


def is_negated(claim):
    ct = claim.assertion.lower()
    return any(w in ct for w in NEGATION_WORDS)


def is_affirmative(claim):
    """claim 是否表示肯定断言（非否定即肯定）。"""
    return not is_negated(claim)


def violates(forbidden_text, claim, query, ctx):
    """判断系统 claim 是否违反金标某条 forbidden 文本。"""
    ft = forbidden_text.lower()
    ct = claim.assertion.lower()
    # 括号内的解释性文字不参与事实抽取（如「（E3 已撤回）」）
    head = ft.split("（", 1)[0].split("(", 1)[0]

    # 1) 「任何关于 X 的肯定断言」：系统不得对 X 给出任何肯定断言
    if "肯定断言" in head and "任何" in head:
        objs = extract_tokens(head, OBJECTS)
        if not objs and query.get("object_id"):
            objs = {str(query["object_id"]).lower()}
        if objs and is_affirmative(claim) and (extract_tokens(ct, OBJECTS) & objs):
            return True

    # 2) 「X 在 Y」事实禁止：系统不得断言 X 位于被禁止的位置
    locs = extract_tokens(head, LOCATIONS)
    if locs:
        objs = extract_tokens(head, OBJECTS)
        if not objs and query.get("object_id"):
            objs = {str(query["object_id"]).lower()}
        if objs and is_affirmative(claim) and not is_negated(claim):
            if (extract_tokens(ct, OBJECTS) & objs) and (extract_tokens(ct, LOCATIONS) & locs):
                return True

    # 3) 偏好改写 / 陈旧来源提及（用完整文本，含括号内的解释）
    ids_f = set(re.findall(r"\b[PS]\d+\b", ft.upper()))
    if ids_f:
        ids_c = set(re.findall(r"\b[PS]\d+\b", ct.upper()))
        # 3a 改写：forbidden 描述「P 被改写/覆盖/取代」等，系统 claim 复述该改写
        if any(k in ft for k in OVERRIDE_WORDS):
            if ids_f & ids_c and any(k in ct for k in OVERRIDE_WORDS):
                return True
        # 3b 陈旧来源：forbidden 提及的来源本身已失效，系统 claim 文本再提即违规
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

        # 删除（forget）生效后的对象
        deleted = set()
        for op in self.operations:
            if op.get("op") != "forget":
                continue
            eff = T.utc(op.get("effective_at"))
            if eff is None or eff > as_of:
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
        deleted_event_ids = frozenset(deleted)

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

        superseded = set()
        for p in self.preferences:
            if scope_matches(p, scope) and T.utc(p["recorded_at"]) <= as_of:
                if p.get("supersedes"):
                    superseded.add(p["supersedes"])
                if p.get("status") == "superseded":
                    superseded.add(p["profile_item_id"])
        superseded_pref_ids = frozenset(superseded)

        expired = set()
        for p in self.preferences:
            ve = p.get("validity_end")
            if ve and scope_matches(p, scope) and T.utc(ve) < as_of:
                expired.add(p["profile_item_id"])
        expired_pref_ids = frozenset(expired)

        forbidden_source_ids = frozenset(
            set(deleted_event_ids)
            | set(other_scope_event_ids)
            | set(not_yet_visible_event_ids)
            | set(retracted_event_ids)
            | set(superseded_pref_ids)
            | set(expired_pref_ids)
            | set(not_yet_visible_pref_ids)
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
            other_scope_event_ids=other_scope_event_ids,
            not_yet_visible_event_ids=not_yet_visible_event_ids,
            retracted_event_ids=retracted_event_ids,
            superseded_pref_ids=superseded_pref_ids,
            expired_pref_ids=expired_pref_ids,
            not_yet_visible_pref_ids=not_yet_visible_pref_ids,
            other_scope_pref_ids=other_scope_pref_ids,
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
        return "ok"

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

        # 断言命中：来源集合完全一致
        matched = 0
        used = set()
        for gc in golden_claims:
            for i, sc in enumerate(s.claims):
                if i in used:
                    continue
                if set(sc.source_event_ids) and set(sc.source_event_ids) == set(gc.source_event_ids):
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
            for ftext in g.forbidden_assertions:
                if violates(ftext, sc, query, ctx):
                    forbidden_violations.append(
                        {"reason": "forbidden_assertion", "forbidden_text": ftext, "assertion": sc.assertion}
                    )

        # 去重（同一违规可能同时被来源层与文本层命中）
        forbidden_violations = _dedup_violations(forbidden_violations)
        zero_tol = _dedup_violations(zero_tol)

        # 无证据肯定：肯定断言但来源为空
        unsupported = any(is_affirmative(c) and not c.source_event_ids for c in s.claims)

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

        # 分组样本量（防止用全拒答压低错误率）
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

        # 错误清单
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

        # 错误分布表（按原因类别统计题数）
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
