"""JSONL 加载与契约校验（a0-contract §2/§3）：坏值转带 (path,line) 校验错误。"""

from __future__ import annotations

import json
from pathlib import Path

from .timeutil import parse_aware

EVENT_TYPES = {
    "first_seen",
    "placed",
    "removed",
    "occluded",
    "reported",
    "corrected",
    "device_unavailable",
}
SOURCE_TYPES = {"visual", "user_report", "system"}
INTENTS = {"locate", "greet_check"}
ANSWER_STATUSES = {"supported", "partial", "unknown", "clarify", "unavailable"}
PREF_STATUSES = {"active", "superseded"}

# event_type -> 允许的 source_type（与 A1 一致）
EVENT_SOURCES = {
    "first_seen": {"visual"},
    "placed": {"visual", "user_report"},
    "removed": {"visual"},
    "occluded": {"visual"},
    "reported": {"user_report"},
    "corrected": {"user_report"},
    "device_unavailable": {"system"},
}


class ValidationError(Exception):
    pass


def load_jsonl(path):
    # 记录附带 __line__/__path__ 供校验报错定位
    path = Path(path)
    records = []
    errors = []
    if not path.exists():
        return records, [(str(path), 0, "文件不存在")]
    for lineno, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:  # noqa: BLE001
            errors.append((str(path), lineno, f"非法 JSON: {exc}"))
            continue
        if not isinstance(obj, dict):
            errors.append((str(path), lineno, "记录必须是 JSON 对象"))
            continue
        obj["__line__"] = lineno
        obj["__path__"] = str(path)
        records.append(obj)
    return records, errors


def load_answers(path):
    path = Path(path)
    if not path.exists():
        return {}, [(str(path), 0, "文件不存在")]
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:  # noqa: BLE001
        return {}, [(str(path), 0, f"非法 JSON: {exc}")]
    return obj, []


def _err(rec, msg, field=None):
    return (rec.get("__path__"), rec.get("__line__"), f"{field + ' ' if field else ''}{msg}")


def _is_str(v):
    return isinstance(v, str) and v != ""


def _check_str(rec, errors, field, nullable=False):
    v = rec.get(field)
    if v is None:
        if not nullable:
            errors.append(_err(rec, f"缺少必填字段 {field}"))
        return v
    if not _is_str(v):
        errors.append(_err(rec, f"必须为非空字符串", field))
    return v


def _check_ts(rec, errors, field, required=True):
    v = rec.get(field)
    if v is None:
        if required:
            errors.append(_err(rec, f"缺少必填字段 {field}"))
        return v
    if not isinstance(v, str):
        errors.append(_err(rec, f"必须为带时区的 ISO8601 字符串", field))
        return v
    try:
        parse_aware(v)
    except ValueError as exc:
        errors.append(_err(rec, f"非法: {exc}", field))
    return v


def validate_event(rec):
    errors = []
    if rec.get("schema_version") != "0.1":
        errors.append(_err(rec, "schema_version 必须为 0.1"))
    for f in ("scenario_id", "household_id", "user_id", "event_id"):
        _check_str(rec, errors, f)
    _check_str(rec, errors, "event_type")
    _check_str(rec, errors, "source_type")
    et = rec.get("event_type")
    st = rec.get("source_type")
    if _is_str(et) and et not in EVENT_TYPES:
        errors.append(_err(rec, f"非法 event_type: {et!r}"))
    if _is_str(st) and st not in SOURCE_TYPES:
        errors.append(_err(rec, f"非法 source_type: {st!r}"))
    if _is_str(et) and _is_str(st) and et in EVENT_TYPES and st not in EVENT_SOURCES.get(et, ()):
        errors.append(_err(rec, f"source_type {st!r} 不适用于 event_type {et!r}"))
    # occurred_at 可空；recorded_at 必填
    _check_ts(rec, errors, "occurred_at", required=False)
    _check_ts(rec, errors, "recorded_at", required=True)
    obj = rec.get("object_id")
    if obj is not None and not _is_str(obj):
        errors.append(_err(rec, "必须为字符串或 null", "object_id"))
    loc = rec.get("location_id")
    if loc is not None and not _is_str(loc):
        errors.append(_err(rec, "必须为字符串或 null", "location_id"))
    if _is_str(et) and et not in {"device_unavailable", "corrected"} and not _is_str(obj):
        errors.append(_err(rec, "观察/口述事件必须含 object_id"))
    if _is_str(et) and et in {"first_seen", "placed", "reported"} and not _is_str(loc):
        errors.append(_err(rec, "必须含 location_id", "正向位置事件"))
    corr = rec.get("correction")
    if _is_str(et) and et == "corrected" and corr is None:
        errors.append(_err(rec, "corrected 事件必须含 correction"))
    if corr is not None:
        if not isinstance(corr, dict):
            errors.append(_err(rec, "必须为对象", "correction"))
        else:
            if corr.get("type") not in ("retract", "amend"):
                errors.append(_err(rec, "correction.type 必须为 retract|amend"))
            if not _is_str(corr.get("target_event_id")):
                errors.append(_err(rec, "correction.target_event_id 必须为非空字符串"))
    sup = rec.get("supersedes")
    if sup is not None and not _is_str(sup):
        errors.append(_err(rec, "必须为字符串或 null", "supersedes"))
    return errors


def validate_preference(rec):
    errors = []
    if rec.get("schema_version") != "0.1":
        errors.append(_err(rec, "schema_version 必须为 0.1"))
    for f in ("scenario_id", "household_id", "user_id", "profile_item_id", "content"):
        _check_str(rec, errors, f)
    _check_str(rec, errors, "source")
    _check_str(rec, errors, "status")
    if rec.get("source") != "user_explicit":
        errors.append(_err(rec, "source 必须为 user_explicit"))
    if _is_str(rec.get("status")) and rec.get("status") not in PREF_STATUSES:
        errors.append(_err(rec, f"非法 status: {rec.get('status')!r}"))
    _check_ts(rec, errors, "validity_start", required=True)
    _check_ts(rec, errors, "validity_end", required=False)
    _check_ts(rec, errors, "recorded_at", required=True)
    sup = rec.get("supersedes")
    if sup is not None and not _is_str(sup):
        errors.append(_err(rec, "必须为字符串或 null", "supersedes"))
    cond = rec.get("condition")
    if cond is not None:
        if not isinstance(cond, dict):
            errors.append(_err(rec, "必须为对象", "condition"))
        else:
            unknown = set(cond.keys()) - {"date", "time_after"}
            if unknown:
                errors.append(_err(rec, f"condition 含未知键 {sorted(unknown)}"))
    return errors


def validate_query(rec):
    errors = []
    for f in ("query_id", "intent"):
        _check_str(rec, errors, f)
    _check_ts(rec, errors, "knowledge_as_of", required=True)
    if _is_str(rec.get("intent")) and rec.get("intent") not in INTENTS:
        errors.append(_err(rec, f"非法 intent: {rec.get('intent')!r}"))
    scope = rec.get("scope")
    if not isinstance(scope, dict):
        errors.append(_err(rec, "必须为对象", "scope"))
    else:
        for f in ("household_id", "user_id"):
            if not _is_str(scope.get(f)):
                errors.append(_err(rec, f"scope.{f} 必须为非空字符串"))
    if rec.get("intent") == "locate":
        obj = rec.get("object_id")
        if not _is_str(obj):
            errors.append(_err(rec, "locate 查询必须含非空 object_id"))
        rng = rec.get("event_time_range")
        if rng is not None:
            if not isinstance(rng, dict) or not (set(rng.keys()) <= {"start", "end"}):
                errors.append(_err(rec, "必须为 {start,end} 对象或 null", "event_time_range"))
            else:
                for k in ("start", "end"):
                    if rng.get(k) is not None:
                        try:
                            parse_aware(rng.get(k))
                        except ValueError as exc:
                            errors.append(_err(rec, f"event_time_range.{k} 非法: {exc}"))
    if rec.get("intent") == "greet_check":
        _check_ts(rec, errors, "context_time", required=True)
    return errors


def validate_operation(op, index):
    errors = []
    if not isinstance(op, dict):
        return [("_operations", index, "操作必须是 JSON 对象")]
    if op.get("op") != "forget":
        errors.append(("_operations", index, f"非法 op: {op.get('op')!r}"))
    scope = op.get("scope")
    if not isinstance(scope, dict) or not _is_str(scope.get("household_id")) or not _is_str(scope.get("user_id")):
        errors.append(("_operations", index, "scope 必须含非空 household_id 与 user_id"))
    sel = op.get("selector")
    if not isinstance(sel, dict) or not _is_str(sel.get("object_id")):
        errors.append(("_operations", index, "selector 必须为含 object_id 的对象"))
    if not _is_str(op.get("applied_before")):
        errors.append(("_operations", index, "applied_before 必须为非空查询 ID"))
    if op.get("effective_at") is None:
        errors.append(("_operations", index, "缺少 effective_at"))
    else:
        try:
            parse_aware(op.get("effective_at"))
        except ValueError as exc:
            errors.append(("_operations", index, f"effective_at 非法: {exc}"))
    return errors


def validate_claim(c, qid):
    """校验结构化 claim（契约 §3.1/§3.2）。"""
    errs = []
    if not isinstance(c, dict):
        return [("answers.json", 0, f"{qid} claim 必须是对象")]
    sids = c.get("source_event_ids")
    if not isinstance(sids, list) or not sids or not all(_is_str(s) for s in sids):
        errs.append(("answers.json", 0, f"{qid} claim.source_event_ids 必须为非空字符串数组"))
    if "profile_item_id" in c:
        if not _is_str(c.get("profile_item_id")):
            errs.append(("answers.json", 0, f"{qid} claim.profile_item_id 必须为非空字符串"))
    else:
        if c.get("object_id") is not None and not _is_str(c.get("object_id")):
            errs.append(("answers.json", 0, f"{qid} claim.object_id 必须为字符串或 null"))
        if c.get("location_id") is not None and not _is_str(c.get("location_id")):
            errs.append(("answers.json", 0, f"{qid} claim.location_id 必须为字符串或 null"))
        if not _is_str(c.get("event_type")) or c.get("event_type") not in EVENT_TYPES:
            errs.append(("answers.json", 0, f"{qid} claim.event_type 非法"))
        occ = c.get("occurred_at")
        if occ is not None:
            try:
                parse_aware(occ)
            except ValueError as exc:
                errs.append(("answers.json", 0, f"{qid} claim.occurred_at 非法: {exc}"))
    return errs


def validate_dataset(events, preferences, queries, answers, operations):
    errors = []
    seen_event_ids = set()
    for e in events:
        errors.extend(validate_event(e))
        eid = e.get("event_id")
        if _is_str(eid):
            if eid in seen_event_ids:
                errors.append(_err(e, f"重复 event_id: {eid}"))
            seen_event_ids.add(eid)
    seen_pref_ids = set()
    for p in preferences:
        errors.extend(validate_preference(p))
        pid = p.get("profile_item_id")
        if _is_str(pid):
            if pid in seen_pref_ids:
                errors.append(_err(p, f"重复 profile_item_id: {pid}"))
            seen_pref_ids.add(pid)
    for q in queries:
        errors.extend(validate_query(q))
    for i, op in enumerate(operations):
        errors.extend(validate_operation(op, i))
    for qid, ans in answers.items():
        if qid == "_operations":
            continue
        if not isinstance(ans, dict):
            errors.append(("answers.json", 0, f"{qid} 不是对象"))
            continue
        st = ans.get("answer_status")
        if not _is_str(st):
            errors.append(("answers.json", 0, f"{qid} answer_status 必须为非空字符串"))
        elif st not in ANSWER_STATUSES:
            errors.append(("answers.json", 0, f"{qid} 非法 answer_status: {st!r}"))
        claims = ans.get("claims")
        if not isinstance(claims, list):
            errors.append(("answers.json", 0, f"{qid} claims 必须是数组"))
        else:
            for c in claims:
                errors.extend(validate_claim(c, qid))
    answer_keys = set(answers.keys())
    seen_qids = set()
    for q in queries:
        qid = q.get("query_id")
        if not _is_str(qid) or qid not in answer_keys:
            errors.append(_err(q, f"缺少 answer: {qid!r}"))
        if _is_str(qid):
            if qid in seen_qids:
                errors.append(_err(q, f"重复 query_id: {qid}"))
            seen_qids.add(qid)
    return errors


def load_all(golden_dir, synthetic_dir):
    # 冻结金标优先：同名 query_id 不被合成数据覆盖
    ge, ge_err = load_jsonl(Path(golden_dir) / "events.jsonl")
    gp, gp_err = load_jsonl(Path(golden_dir) / "preferences.jsonl")
    gq, gq_err = load_jsonl(Path(golden_dir) / "queries.jsonl")
    ga, ga_err = load_answers(Path(golden_dir) / "answers.json")

    se, se_err = load_jsonl(Path(synthetic_dir) / "synthetic_events.jsonl")
    sp, sp_err = load_jsonl(Path(synthetic_dir) / "synthetic_preferences.jsonl")
    sq, sq_err = load_jsonl(Path(synthetic_dir) / "synthetic_queries.jsonl")
    sa, sa_err = load_answers(Path(synthetic_dir) / "synthetic_answers.json")

    events = ge + se
    preferences = gp + sp
    queries = gq + sq
    # 冻结金标优先：合成同名答案不覆盖 golden
    answers = {k: v for k, v in sa.items() if k != "_operations"}
    answers.update({k: v for k, v in ga.items() if k != "_operations"})

    operations = list(ga.get("_operations", [])) + list(sa.get("_operations", []))

    errors = ge_err + gp_err + gq_err + ga_err + se_err + sp_err + sq_err + sa_err
    errors.extend(validate_dataset(events, preferences, queries, answers, operations))
    return events, preferences, queries, answers, operations, errors
