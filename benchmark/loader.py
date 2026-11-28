"""JSONL 加载与契约校验。

按 a0-contract.md §2 / §3 校验 events / preferences / queries 三条 JSONL
的字段与取值；answers.json 按 query_id 键校验结构。
"""

from __future__ import annotations

import json
from pathlib import Path

from .timeutil import parse_ts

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


class ValidationError(Exception):
    """数据校验失败。"""


def load_jsonl(path):
    """读入 JSONL，返回 (records, errors)。records 附带 ``__line__`` 与 ``__path__``。"""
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
        obj["__line__"] = lineno
        obj["__path__"] = str(path)
        records.append(obj)
    return records, errors


def load_answers(path):
    """读入 answers.json。"""
    path = Path(path)
    if not path.exists():
        return {}, [(str(path), 0, "文件不存在")]
    try:
        obj = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:  # noqa: BLE001
        return {}, [(str(path), 0, f"非法 JSON: {exc}")]
    return obj, []


def _require(rec, field, errors):
    if rec.get(field) in (None, ""):
        errors.append((rec.get("__path__"), rec.get("__line__"), f"缺少必填字段 {field}"))


def validate_event(rec):
    errors = []
    if rec.get("schema_version") != "0.1":
        errors.append((rec.get("__path__"), rec.get("__line__"), "schema_version 必须为 0.1"))
    for f in ("scenario_id", "household_id", "user_id", "event_id", "event_type", "source_type", "recorded_at"):
        _require(rec, f, errors)
    if rec.get("event_type") not in EVENT_TYPES:
        errors.append((rec.get("__path__"), rec.get("__line__"), f"非法 event_type: {rec.get('event_type')!r}"))
    if rec.get("source_type") not in SOURCE_TYPES:
        errors.append((rec.get("__path__"), rec.get("__line__"), f"非法 source_type: {rec.get('source_type')!r}"))
    try:
        parse_ts(rec.get("recorded_at"))
    except ValueError as exc:
        errors.append((rec.get("__path__"), rec.get("__line__"), f"recorded_at 非法: {exc}"))
    if rec.get("occurred_at") is not None:
        try:
            parse_ts(rec.get("occurred_at"))
        except ValueError as exc:
            errors.append((rec.get("__path__"), rec.get("__line__"), f"occurred_at 非法: {exc}"))
    corr = rec.get("correction")
    if corr is not None:
        if not isinstance(corr, dict) or corr.get("type") not in ("retract", "amend"):
            errors.append((rec.get("__path__"), rec.get("__line__"), "correction.type 必须为 retract|amend"))
    return errors


def validate_preference(rec):
    errors = []
    if rec.get("schema_version") != "0.1":
        errors.append((rec.get("__path__"), rec.get("__line__"), "schema_version 必须为 0.1"))
    for f in ("scenario_id", "household_id", "user_id", "profile_item_id", "content", "source", "status", "recorded_at"):
        _require(rec, f, errors)
    if rec.get("source") != "user_explicit":
        errors.append((rec.get("__path__"), rec.get("__line__"), "source 必须为 user_explicit"))
    if rec.get("status") not in PREF_STATUSES:
        errors.append((rec.get("__path__"), rec.get("__line__"), f"非法 status: {rec.get('status')!r}"))
    for f in ("validity_start", "validity_end", "recorded_at"):
        if rec.get(f) is None and f == "recorded_at":
            errors.append((rec.get("__path__"), rec.get("__line__"), "recorded_at 必填"))
            continue
        if rec.get(f) is not None:
            try:
                parse_ts(rec.get(f))
            except ValueError as exc:
                errors.append((rec.get("__path__"), rec.get("__line__"), f"{f} 非法: {exc}"))
    return errors


def validate_query(rec):
    errors = []
    for f in ("query_id", "scope", "intent", "knowledge_as_of"):
        _require(rec, f, errors)
    if rec.get("intent") not in INTENTS:
        errors.append((rec.get("__path__"), rec.get("__line__"), f"非法 intent: {rec.get('intent')!r}"))
    scope = rec.get("scope") or {}
    if "household_id" not in scope or "user_id" not in scope:
        errors.append((rec.get("__path__"), rec.get("__line__"), "scope 必须含 household_id 与 user_id"))
    try:
        parse_ts(rec.get("knowledge_as_of"))
    except ValueError as exc:
        errors.append((rec.get("__path__"), rec.get("__line__"), f"knowledge_as_of 非法: {exc}"))
    if rec.get("intent") == "locate" and rec.get("object_id") in (None, ""):
        errors.append((rec.get("__path__"), rec.get("__line__"), "locate 查询缺少 object_id"))
    if rec.get("intent") == "greet_check" and rec.get("context_time") in (None, ""):
        errors.append((rec.get("__path__"), rec.get("__line__"), "greet_check 查询缺少 context_time"))
    return errors


def validate_dataset(events, preferences, queries, answers):
    """整体校验，返回错误列表 [(path, line, message), ...]。"""
    errors = []
    seen_event_ids = set()
    for e in events:
        errors.extend(validate_event(e))
        if e.get("event_id") in seen_event_ids:
            errors.append((e.get("__path__"), e.get("__line__"), f"重复 event_id: {e.get('event_id')}"))
        seen_event_ids.add(e.get("event_id"))
    seen_pref_ids = set()
    for p in preferences:
        errors.extend(validate_preference(p))
        if p.get("profile_item_id") in seen_pref_ids:
            errors.append((p.get("__path__"), p.get("__line__"), f"重复 profile_item_id: {p.get('profile_item_id')}"))
        seen_pref_ids.add(p.get("profile_item_id"))
    for q in queries:
        errors.extend(validate_query(q))
    # answers 结构校验
    for qid, ans in answers.items():
        if qid == "_operations":
            continue
        if not isinstance(ans, dict):
            errors.append(("answers.json", 0, f"{qid} 不是对象"))
            continue
        if ans.get("answer_status") not in ANSWER_STATUSES:
            errors.append(("answers.json", 0, f"{qid} 非法 answer_status: {ans.get('answer_status')!r}"))
        for c in ans.get("claims", []):
            if "assertion" not in c or "source_event_ids" not in c:
                errors.append(("answers.json", 0, f"{qid} claim 缺少 assertion/source_event_ids"))
    # 每个 query 必须有对应 answer
    answer_keys = set(answers.keys())
    for q in queries:
        if q["query_id"] not in answer_keys:
            errors.append((q.get("__path__"), q.get("__line__"), f"缺少 answer: {q['query_id']}"))
    return errors


def load_all(golden_dir, synthetic_dir):
    """加载并合并 golden + synthetic 数据。

    返回 (events, preferences, queries, answers, operations, errors)。
    """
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
    answers = dict(ga)
    answers.update({k: v for k, v in sa.items() if k != "_operations"})

    operations = list(ga.get("_operations", [])) + list(sa.get("_operations", []))

    errors = ge_err + gp_err + gq_err + ga_err + se_err + sp_err + sq_err + sa_err
    errors.extend(validate_dataset(events, preferences, queries, answers))
    return events, preferences, queries, answers, operations, errors
