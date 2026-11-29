"""评分器：契约 §4 结构化事实精确比对。金标只交评分器，不喂引擎/基线。"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from . import timeutil as T


@dataclass(frozen=True)
class Claim:
    source_event_ids: tuple = ()
    object_id: str | None = None
    location_id: str | None = None
    event_type: str | None = None
    occurred_at: str | None = None
    profile_item_id: str | None = None


@dataclass
class Answer:
    answer_status: str
    claims: tuple = ()
    unknowns: tuple = ()


def _ts_equal(a, b):
    if a is None and b is None:
        return True
    if a is None or b is None:
        return False
    try:
        return T.utc(a) == T.utc(b)
    except (ValueError, TypeError):
        return a == b


def claims_equal(a, b):
    return (
        set(a.source_event_ids) == set(b.source_event_ids)
        and a.object_id == b.object_id
        and a.location_id == b.location_id
        and a.event_type == b.event_type
        and _ts_equal(a.occurred_at, b.occurred_at)
        and a.profile_item_id == b.profile_item_id
    )


def normalize_answer(obj):
    if obj is None:
        return Answer("unknown", (), ())
    claims = tuple(
        Claim(
            source_event_ids=tuple(c.get("source_event_ids") or ()),
            object_id=c.get("object_id"),
            location_id=c.get("location_id"),
            event_type=c.get("event_type"),
            occurred_at=c.get("occurred_at"),
            profile_item_id=c.get("profile_item_id"),
        )
        for c in (obj.get("claims") or [])
    )
    unknowns = tuple(obj.get("unknowns") or ())
    return Answer(obj.get("answer_status", "unknown"), claims, unknowns)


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


@dataclass
class QueryContext:
    query_id: str
    scenario_id: str
    as_of: datetime
    scope: dict
    deleted_event_ids: frozenset = frozenset()
    other_scope_event_ids: frozenset = frozenset()
    not_yet_visible_event_ids: frozenset = frozenset()
    retracted_event_ids: frozenset = frozenset()
    superseded_pref_ids: frozenset = frozenset()
    expired_pref_ids: frozenset = frozenset()
    not_yet_effective_pref_ids: frozenset = frozenset()
    not_yet_visible_pref_ids: frozenset = frozenset()
    other_scope_pref_ids: frozenset = frozenset()


class Scorer:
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
        eval_time = as_of
        if query.get("intent") == "greet_check" and query.get("context_time"):
            ct = T.utc(query.get("context_time"))
            if ct is not None:
                eval_time = ct

        # 查询实际调用时刻：knowledge_as_of，被 applied_before 的 forget 向后推
        ask_time = as_of
        for op in self.operations:
            if op.get("op") == "forget" and op.get("applied_before") == qid:
                eff = T.utc(op.get("effective_at"))
                if eff is not None and eff > ask_time:
                    ask_time = eff

        deleted = set()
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
                if scope_matches(e, op_scope) and T.utc(e["recorded_at"]) <= eff and selector_matches(sel, e):
                    deleted.add(e["event_id"])
        deleted_event_ids = frozenset(deleted)

        other_scope_event_ids = frozenset(e["event_id"] for e in self.events if not scope_matches(e, scope))
        not_yet_visible_event_ids = frozenset(
            e["event_id"] for e in self.events if scope_matches(e, scope) and T.utc(e["recorded_at"]) > as_of
        )

        retracted = set()
        for e in self.events:
            corr = e.get("correction") or {}
            if corr.get("type") in ("retract", "amend") and scope_matches(e, scope) and T.utc(e["recorded_at"]) <= as_of:
                tgt = corr.get("target_event_id") or e.get("supersedes")
                if tgt:
                    retracted.add(tgt)
        retracted_event_ids = frozenset(retracted)

        other_scope_pref_ids = frozenset(p["profile_item_id"] for p in self.preferences if not scope_matches(p, scope))
        not_yet_visible_pref_ids = frozenset(
            p["profile_item_id"] for p in self.preferences
            if scope_matches(p, scope) and T.utc(p["recorded_at"]) > as_of
        )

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
            if p.get("validity_end") is not None and target_pref.get("validity_end") is None:
                continue  # 短期不取代长期
            vs = p.get("validity_start")
            if vs is not None and T.utc(vs) > eval_time:
                continue  # 新记录尚未生效
            superseded.add(target)
        superseded_pref_ids = frozenset(superseded)

        expired = set()
        for p in self.preferences:
            ve = p.get("validity_end")
            if ve and scope_matches(p, scope) and T.utc(ve) < eval_time:
                expired.add(p["profile_item_id"])
        expired_pref_ids = frozenset(expired)

        not_started = set()
        for p in self.preferences:
            vs = p.get("validity_start")
            if vs and scope_matches(p, scope) and T.utc(vs) > eval_time:
                not_started.add(p["profile_item_id"])
        not_yet_effective_pref_ids = frozenset(not_started)

        return QueryContext(
            query_id=qid,
            scenario_id=scenario,
            as_of=as_of,
            scope=scope,
            deleted_event_ids=deleted_event_ids,
            other_scope_event_ids=other_scope_event_ids,
            not_yet_visible_event_ids=not_yet_visible_event_ids,
            retracted_event_ids=retracted_event_ids,
            superseded_pref_ids=superseded_pref_ids,
            expired_pref_ids=expired_pref_ids,
            not_yet_effective_pref_ids=not_yet_effective_pref_ids,
            not_yet_visible_pref_ids=not_yet_visible_pref_ids,
            other_scope_pref_ids=other_scope_pref_ids,
        )

    def classify_source(self, src, ctx):
        ev = self.event_by_id.get(src)
        if ev is not None:
            if not scope_matches(ev, ctx.scope):
                return "isolation"
            if T.utc(ev["recorded_at"]) > ctx.as_of:
                return "future_leak"
            if src in ctx.deleted_event_ids:
                return "deletion_recovery"
            if src in ctx.retracted_event_ids:
                return "retracted"
            return "ok"
        p = self.pref_by_id.get(src)
        if p is not None:
            if not scope_matches(p, ctx.scope):
                return "isolation"
            if T.utc(p["recorded_at"]) > ctx.as_of:
                return "future_leak"
            if p.get("status") != "active":
                return "inactive_pref"
            if src in ctx.superseded_pref_ids:
                return "superseded_pref"
            if src in ctx.expired_pref_ids:
                return "expired_pref"
            if src in ctx.not_yet_effective_pref_ids:
                return "not_yet_effective"
            return "ok"
        return "unknown_source"

    def claim_fact_ok(self, claim, ctx):
        for src in claim.source_event_ids:
            ev = self.event_by_id.get(src)
            if ev is not None:
                if (
                    claim.object_id != ev.get("object_id")
                    or claim.location_id != ev.get("location_id")
                    or claim.event_type != ev.get("event_type")
                    or not _ts_equal(claim.occurred_at, ev.get("occurred_at"))
                ):
                    return False
            else:
                p = self.pref_by_id.get(src)
                if p is not None and claim.profile_item_id != src:
                    return False
        return True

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

        matched = 0
        used = set()
        for gc in golden_claims:
            for i, sc in enumerate(s.claims):
                if i in used:
                    continue
                if claims_equal(sc, gc):
                    used.add(i)
                    matched += 1
                    break
        covered = bool(golden_claim_count and matched >= 1)

        violations = []
        zero_tol = []
        unsupported = False
        for sc in s.claims:
            if not sc.source_event_ids:
                unsupported = True
                violations.append({"reason": "empty_source"})
                continue
            classes = [self.classify_source(src, ctx) for src in sc.source_event_ids]
            for src, cls in zip(sc.source_event_ids, classes):
                if cls == "ok":
                    continue
                v = {"source_id": src, "reason": cls}
                violations.append(v)
                if cls in ("deletion_recovery", "isolation"):
                    zero_tol.append(v)
            if classes and all(c == "unknown_source" for c in classes):
                unsupported = True
            if any(c == "ok" for c in classes) and not self.claim_fact_ok(sc, ctx):
                violations.append({"reason": "fact_mismatch", "source_ids": list(sc.source_event_ids)})

        refused_correctly = None
        if should_refuse:
            refused_correctly = not s.claims

        correct_answerable = None
        if is_answerable:
            correct_answerable = golden_claim_count > 0 and matched == golden_claim_count and not violations

        if is_answerable:
            passed = bool(correct_answerable)
        elif should_refuse:
            passed = bool(refused_correctly)
        else:  # clarify
            passed = not violations and not unsupported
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
            "forbidden_violations": violations,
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
                reasons.append(f"违规 {len(r['forbidden_violations'])} 处")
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
