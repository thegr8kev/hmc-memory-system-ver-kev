"""评测基准入口。

用法（在仓库根目录）：
    python -m benchmark.run_benchmark                 # 跑 B0/B1，写 benchmark/results
    python -m benchmark.run_benchmark --check-golden  # 金标自检（评分器正确性）
    python -m benchmark.run_benchmark --baselines B0,B1,B2

退出码：0 = 成功；1 = 数据校验失败；2 = 金标自检未满分。
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import loader, runner
from .baselines import B0NoLongTermMemory, B1RecentCoveringKeyword

REPO_ROOT = Path(__file__).resolve().parents[1]
GOLDEN_DIR = REPO_ROOT / "spec" / "golden"
SYNTHETIC_DIR = REPO_ROOT / "benchmark" / "data"
RESULTS_DIR = REPO_ROOT / "benchmark" / "results"

BASELINES = {
    "B0": lambda: B0NoLongTermMemory(window_minutes=30),
    "B1": lambda: B1RecentCoveringKeyword(top_k=5),
}


def _make_b2():
    from .engine_adapter import make_engine_adapter

    return make_engine_adapter()


def main(argv=None):
    ap = argparse.ArgumentParser(description="家庭视觉记忆评测基准（A2）")
    ap.add_argument("--baselines", default="B0,B1", help="逗号分隔的基线名（B0/B1/B2）")
    ap.add_argument("--check-golden", action="store_true", help="仅做金标自检（评分器正确性）")
    ap.add_argument("--out-dir", default=str(RESULTS_DIR), help="结果输出目录")
    args = ap.parse_args(argv)

    events, preferences, queries, answers, operations, errors = loader.load_all(
        GOLDEN_DIR, SYNTHETIC_DIR
    )
    if errors:
        print("数据校验失败：")
        for path, line, msg in errors:
            print(f"  {path}:{line}: {msg}")
        return 1

    print(f"加载：{len(events)} 事件 / {len(preferences)} 偏好 / {len(queries)} 查询 / "
          f"{len([k for k in answers if k != '_operations'])} 金标答案 / {len(operations)} 删除操作")

    # 金标自检
    perq_golden, metrics_golden, errors_golden = runner.golden_selfcheck(
        events, preferences, operations, queries, answers
    )
    print("\n=== 金标自检（评分器应给满分）===")
    print(runner.fmt_metrics(metrics_golden))
    golden_perfect = (
        metrics_golden.get("M1_answerable_correct_with_evidence_rate") == 1.0
        and metrics_golden.get("M3_coverage_rate") == 1.0
        and metrics_golden.get("M4_refusal_accuracy") == 1.0
        and metrics_golden.get("M2_unsupported_affirmative_rate") == 0.0
        and metrics_golden.get("error_count") == 0
        and metrics_golden.get("zero_tolerance_violation_count") == 0
    )
    if not golden_perfect:
        print("金标自检未满分，评分器存在问题，见错误清单：")
        print(json.dumps(errors_golden, ensure_ascii=False, indent=2))
        if args.check_golden:
            return 2
    else:
        print("金标自检通过：五条黄金轨迹 + 合成金标全部判对。")

    if args.check_golden:
        return 0

    out_dir = Path(args.out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

    summary = {"golden_selfcheck": metrics_golden, "baselines": {}}
    for name in [b.strip() for b in args.baselines.split(",") if b.strip()]:
        if name in BASELINES:
            adapter = BASELINES[name]()
        elif name == "B2":
            try:
                adapter = _make_b2()
            except ImportError as exc:
                print(f"\n[跳过 B2] {exc}")
                summary["baselines"][name] = {"skipped": str(exc)}
                continue
        else:
            print(f"\n[跳过未知基线] {name}")
            continue

        print(f"\n=== 基线 {name} ===")
        system_answers = runner.replay(adapter, events, preferences, queries, operations)
        per_query, metrics, errs = runner.score_all(
            events, preferences, operations, queries, answers, system_answers
        )
        paths = runner.write_results(out_dir, name, per_query, metrics, errs)
        print(runner.fmt_metrics(metrics))
        print(f"输出：{paths['per_query']}")
        summary["baselines"][name] = {"metrics": metrics, "files": paths}

    summary_path = out_dir / "summary.json"
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8"
    )
    report_path = runner.write_report(out_dir, summary["baselines"])
    print(f"\n汇总：{summary_path}")
    print(f"报告：{report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
