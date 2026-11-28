"""评测运行器：按时间轴重放 → 调用适配器 → 评分 → 输出结果。"""

from __future__ import annotations

import json
from pathlib import Path

from . import timeutil as T
from .scorer import Scorer

# 同刻步骤顺序：摄入(0) → 删除(1) → 查询(2)，保证 forget 在 T5-Q3 之前生效
RANK_INGEST = 0
RANK_FORGET = 1
RANK_QUERY = 2


def replay(adapter, events, preferences, queries, operations):
    """按契约 §1 时间语义重放，返回 {query_id: system_answer}。

    稳定排序：解析后时刻 → 记录 id 字典序 → 入库序。forget 按 effective_at 生效，
    且通过 applied_before 保证在目标查询之前调用；查询的 knowledge_as_of 只决定其
    内部截止，不决定其调用次序。
    """
    adapter.reset()
    # applied_before -> forget 的 effective_at（查询须不早于它被调用）
    forget_before = {}
    for op in operations:
        if op.get("op") == "forget" and op.get("applied_before"):
            eff = T.utc(op.get("effective_at"))
            if eff is not None:
                prev = forget_before.get(op["applied_before"])
                forget_before[op["applied_before"]] = eff if prev is None else max(prev, eff)

    steps = []
    seq = 0
    for e in events:
        steps.append((T.utc(e["recorded_at"]), RANK_INGEST, e.get("event_id") or "", seq, "event", e))
        seq += 1
    for p in preferences:
        steps.append((T.utc(p["recorded_at"]), RANK_INGEST, p.get("profile_item_id") or "", seq, "pref", p))
        seq += 1
    for op in operations:
        steps.append((T.utc(op.get("effective_at")), RANK_FORGET, "", seq, "forget", op))
        seq += 1
    for q in queries:
        qtime = T.utc(q["knowledge_as_of"])
        eff = forget_before.get(q["query_id"])
        if eff is not None and (qtime is None or eff > qtime):
            qtime = eff
        steps.append((qtime, RANK_QUERY, "", seq, "query", q))
        seq += 1

    steps.sort(key=lambda s: (s[0], s[1], s[2], s[3]))

    answers = {}
    for _t, _rank, _rid, _seq, kind, payload in steps:
        if kind == "event":
            adapter.ingest_event(payload)
        elif kind == "pref":
            adapter.ingest_preference(payload)
        elif kind == "forget":
            adapter.forget(payload.get("scope"), payload.get("selector"))
        elif kind == "query":
            answers[payload["query_id"]] = adapter.query(payload)
    return answers


def score_all(events, preferences, operations, queries, answers, system_answers):
    scorer = Scorer(events, preferences, operations)
    per_query = []
    for q in queries:
        qid = q["query_id"]
        per_query.append(scorer.score_query(q, system_answers.get(qid), answers.get(qid)))
    metrics, errors = scorer.aggregate(per_query)
    return per_query, metrics, errors


def golden_selfcheck(events, preferences, operations, queries, answers):
    """金标自检：把金标答案当作系统输出，评分器必须给出满分（M1/M3/M4=1, M2=0）。"""
    system = {qid: answers[qid] for qid in answers if qid != "_operations"}
    return score_all(events, preferences, operations, queries, answers, system)


def write_results(out_dir, baseline_name, per_query, metrics, errors):
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    prefix = f"{baseline_name}_"

    perq_path = out / f"{prefix}per_query.jsonl"
    with perq_path.open("w", encoding="utf-8") as f:
        for r in per_query:
            f.write(json.dumps(r, ensure_ascii=False, default=str) + "\n")

    metrics_path = out / f"{prefix}metrics.json"
    with metrics_path.open("w", encoding="utf-8") as f:
        json.dump(metrics, f, ensure_ascii=False, indent=2, default=str)

    errors_path = out / f"{prefix}errors.json"
    with errors_path.open("w", encoding="utf-8") as f:
        json.dump(errors, f, ensure_ascii=False, indent=2, default=str)

    return {
        "per_query": str(perq_path),
        "metrics": str(metrics_path),
        "errors": str(errors_path),
    }


def write_report(out_dir, baselines_summary):
    """把各基线指标与错误分布写成 markdown 报告。"""
    out = Path(out_dir) / "report.md"
    lines = ["# A2 评测基准运行报告", ""]
    for name, entry in baselines_summary.items():
        if "metrics" not in entry:
            lines.append(f"## {name}\n\n- 跳过：{entry.get('skipped', '')}\n")
            continue
        m = entry["metrics"]
        lines.append(f"## {name}\n")
        lines.append("| 指标 | 值 |")
        lines.append("|---|---|")
        rows = [
            ("总题数", m.get("total_queries")),
            ("可回答题", m.get("answerable_queries")),
            ("应拒题", m.get("should_refuse_queries")),
            ("M1 可回答题正确且有证据率", f"{m.get('M1_answerable_correct_with_evidence_rate'):.4f}" if isinstance(m.get('M1_answerable_correct_with_evidence_rate'), float) else "n/a"),
            ("M2 无证据肯定率", f"{m.get('M2_unsupported_affirmative_rate'):.4f}" if isinstance(m.get('M2_unsupported_affirmative_rate'), float) else "n/a"),
            ("M3 覆盖率", f"{m.get('M3_coverage_rate'):.4f}" if isinstance(m.get('M3_coverage_rate'), float) else "n/a"),
            ("M4 应拒题拒绝准确率", f"{m.get('M4_refusal_accuracy'):.4f}" if isinstance(m.get('M4_refusal_accuracy'), float) else "n/a"),
            ("answer_status 一致率", f"{m.get('status_match_rate'):.4f}" if isinstance(m.get('status_match_rate'), float) else "n/a"),
            ("零容忍违规数", m.get("zero_tolerance_violation_count")),
            ("错误题数", m.get("error_count")),
        ]
        for k, v in rows:
            lines.append(f"| {k} | {v} |")
        lines.append("")
        dist = m.get("error_distribution", {})
        if dist:
            lines.append("错误分布（按原因类别，单位=题）：")
            lines.append("")
            lines.append("| 原因 | 题数 |")
            lines.append("|---|---|")
            for k in ("answerable_incomplete", "refusal_failed", "unsupported_affirmative", "forbidden", "zero_tolerance"):
                lines.append(f"| {k} | {dist.get(k, 0)} |")
            lines.append("")
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(out)


def fmt_metrics(metrics):
    lines = []
    keys = [
        "total_queries",
        "answerable_queries",
        "should_refuse_queries",
        "clarify_queries",
        "M1_answerable_correct_with_evidence_rate",
        "M2_unsupported_affirmative_rate",
        "M3_coverage_rate",
        "M4_refusal_accuracy",
        "status_match_rate",
        "zero_tolerance_violation_count",
    ]
    for k in keys:
        v = metrics.get(k)
        if isinstance(v, float):
            lines.append(f"{k}: {v:.4f}")
        else:
            lines.append(f"{k}: {v}")
    lines.append(f"sample_by_scenario: {metrics.get('sample_by_scenario')}")
    lines.append(f"sample_by_golden_status: {metrics.get('sample_by_golden_status')}")
    lines.append(f"sample_by_intent: {metrics.get('sample_by_intent')}")
    lines.append(f"error_count: {metrics.get('error_count')}")
    return "\n".join(lines)
