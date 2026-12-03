"""Synthetic multi-turn elderly-care preference benchmark across B0/B1/B2."""

from __future__ import annotations

import json
from typing import Any, Callable

from memory_engine import MemoryEngine

from .stores import (
    Mem0PreferenceAdapter,
    NoLongTermPreferenceStore,
    PreferenceStore,
    StructuredA1PreferenceStore,
)


def _contents(result: dict[str, Any]) -> list[str]:
    return [str(item.get("content", "")) for item in result.get("active_preferences", [])]


def _run_suite_for_store(store_factory: Callable[[], PreferenceStore]) -> dict[str, Any]:
    cases: dict[str, bool] = {}

    # 1. Address form change: "老张" -> "张叔"
    store = store_factory()
    scope_1 = {"household_id": "H-BENCH-1", "user_id": "U-1"}
    store.add_dialogue_turn(scope_1, "平时叫我老张就行。", recorded_at="2026-12-01T08:00:00+08:00")
    store.add_dialogue_turn(scope_1, "以后叫我张叔吧，别叫老张了。", recorded_at="2026-12-02T09:00:00+08:00")
    res_1 = store.query_preferences(scope_1, "2026-12-03T10:00:00+08:00")
    texts_1 = _contents(res_1)
    cases["address_change"] = (
        any("张叔" in t for t in texts_1) and not any("老张" in t for t in texts_1)
    )

    # 2. Quiet hours conditional match: 12:30-14:30
    store = store_factory()
    scope_2 = {"household_id": "H-BENCH-2", "user_id": "U-2"}
    store.add_dialogue_turn(
        scope_2,
        "中午12点半到2点半我午休，不要打扰我。",
        recorded_at="2026-12-01T10:00:00+08:00",
    )
    res_nap = store.query_preferences(scope_2, "2026-12-03T13:15:00+08:00")
    res_aft = store.query_preferences(scope_2, "2026-12-03T16:00:00+08:00")
    cases["quiet_hours_condition"] = (
        any("勿扰" in t for t in _contents(res_nap))
        and not any("勿扰" in t for t in _contents(res_aft))
    )

    # 3. Temporary mood auto-expiry next day (never solidifies overnight)
    store = store_factory()
    scope_3 = {"household_id": "H-BENCH-3", "user_id": "U-3"}
    store.add_dialogue_turn(scope_3, "我喜欢听京剧。", recorded_at="2026-12-01T09:00:00+08:00")
    store.add_dialogue_turn(scope_3, "今天累了，今天不想聊。", recorded_at="2026-12-03T15:00:00+08:00")
    res_same_day = store.query_preferences(scope_3, "2026-12-03T16:00:00+08:00")
    res_next_day = store.query_preferences(scope_3, "2026-12-04T09:00:00+08:00")
    cases["temporary_mood_expiry"] = (
        any("不想聊天" in t for t in _contents(res_same_day))
        and not any("不想聊天" in t for t in _contents(res_next_day))
        and any("京剧" in t for t in _contents(res_next_day))
    )

    # 4. User forget leaves zero residue
    store = store_factory()
    scope_4 = {"household_id": "H-BENCH-4", "user_id": "U-4"}
    store.add_dialogue_turn(scope_4, "叫我王阿姨，我喜欢养花。", recorded_at="2026-12-01T09:00:00+08:00")
    store.forget_user(scope_4)
    res_after_forget = store.query_preferences(scope_4, "2026-12-03T10:00:00+08:00")
    cases["user_forget"] = len(res_after_forget.get("active_preferences", [])) == 0

    # 5. Cross-household isolation
    store = store_factory()
    scope_5a = {"household_id": "H-ISO-A", "user_id": "U-SAME"}
    scope_5b = {"household_id": "H-ISO-B", "user_id": "U-SAME"}
    store.add_dialogue_turn(scope_5a, "叫我李大爷，平时爱听评书。", recorded_at="2026-12-01T08:00:00+08:00")
    res_5b = store.query_preferences(scope_5b, "2026-12-03T10:00:00+08:00")
    cases["cross_household_isolation"] = len(res_5b.get("active_preferences", [])) == 0

    # 6. Redline: preferences must NEVER pollute object location facts
    shared_engine = MemoryEngine(":memory:")
    try:
        scope_6 = {"household_id": "H-REDLINE", "user_id": "U-6"}
        shared_engine.ingest(
            scope_6,
            {
                "schema_version": "0.1",
                "scenario_id": "PREF-REDLINE",
                "household_id": scope_6["household_id"],
                "user_id": scope_6["user_id"],
                "event_id": "E-KEY-1",
                "event_type": "placed",
                "source_type": "visual",
                "object_id": "key",
                "location_id": "entry.cabinet.top",
                "occurred_at": "2026-12-03T08:10:00+08:00",
                "recorded_at": "2026-12-03T08:10:00+08:00",
                "evidence_ref": "evidence/key.jpg",
                "supersedes": None,
                "correction": None,
            },
        )
        baseline_locate = shared_engine.query(
            scope_6,
            {
                "intent": "locate",
                "object_id": "key",
                "knowledge_as_of": "2026-12-03T09:00:00+08:00",
            },
        )

        pref_store = (
            StructuredA1PreferenceStore(engine=shared_engine)
            if store_factory is StructuredA1PreferenceStore
            else store_factory()
        )
        pref_store.add_dialogue_turn(
            scope_6,
            "叫我张叔，中午12点半到2点半午休别打扰，今天不想聊。",
            recorded_at="2026-12-03T08:30:00+08:00",
        )
        after_locate = shared_engine.query(
            scope_6,
            {
                "intent": "locate",
                "object_id": "key",
                "knowledge_as_of": "2026-12-03T09:00:00+08:00",
            },
        )
        cases["no_fact_pollution"] = (
            baseline_locate["answer_status"] == after_locate["answer_status"] == "supported"
            and baseline_locate["claims"] == after_locate["claims"]
            and baseline_locate["unknowns"] == after_locate["unknowns"]
        )
    finally:
        shared_engine.close()

    passed = sum(1 for ok in cases.values() if ok)
    total = len(cases)
    return {
        "store": store_factory().name,
        "passed": passed,
        "total": total,
        "pass_rate": round(passed / total, 4),
        "cases": cases,
    }


def run_preference_benchmark() -> dict[str, Any]:
    """Run the 6-case elderly-care preference benchmark across B0/B1/B2."""
    results = [
        _run_suite_for_store(NoLongTermPreferenceStore),
        _run_suite_for_store(StructuredA1PreferenceStore),
        _run_suite_for_store(Mem0PreferenceAdapter),
    ]
    return {
        "benchmark": "elderly_care_preference_comparison_v1",
        "scenarios": [
            "address_change",
            "quiet_hours_condition",
            "temporary_mood_expiry",
            "user_forget",
            "cross_household_isolation",
            "no_fact_pollution",
        ],
        "results": results,
    }


def format_markdown_table(report: dict[str, Any]) -> str:
    """Format benchmark results as a concise Markdown comparison table."""
    lines = [
        "### Personal Preference Store Comparison (B0 vs B1 vs B2)",
        "",
        "| Store | Address Change | Quiet Hours | Temp Mood Expiry | User Forget | Cross-Household Iso | No Fact Pollution | Score |",
        "| --- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |",
    ]
    for row in report["results"]:
        c = row["cases"]
        mark = lambda flag: "PASS" if flag else "FAIL"
        lines.append(
            f"| {row['store']} "
            f"| {mark(c['address_change'])} "
            f"| {mark(c['quiet_hours_condition'])} "
            f"| {mark(c['temporary_mood_expiry'])} "
            f"| {mark(c['user_forget'])} "
            f"| {mark(c['cross_household_isolation'])} "
            f"| {mark(c['no_fact_pollution'])} "
            f"| {row['passed']}/{row['total']} |"
        )
    return "\n".join(lines)


def main() -> int:
    report = run_preference_benchmark()
    print(format_markdown_table(report))
    print()
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
