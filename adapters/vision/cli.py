"""CLI: ingest the synthetic camera stream and answer "where is the key?".

Usage::

    python -B -m adapters.vision.cli demo
    python -B -m adapters.vision.cli ask --as-of 2026-11-28T09:05:00+08:00
    python -B -m adapters.vision.cli demo --scenario path/to/scenario.json --db path/to.sqlite
"""

from __future__ import annotations

import argparse
import json
import sys

from memory_engine import MemoryEngine

from .adapter import VisionEventAdapter
from .query import describe_answer, locate, render_answer
from .synthetic import DEFAULT_SCENARIO, load_scenario


def _dump(value) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True)


def _build(args):
    scenario = load_scenario(args.scenario)
    engine = MemoryEngine(args.db)
    adapter = VisionEventAdapter(engine, scenario["scope"], scenario["scenario_id"])
    ingested = adapter.ingest_all(scenario["observations"])
    return scenario, engine, adapter, ingested


def _print_receipts(ingested) -> None:
    print("== 入库回执（A1 ingest）==")
    for item in ingested:
        event = item.event
        print(
            f"{event['event_id']} -> event_type={event['event_type']} "
            f"object={event['object_id']} location={event['location_id']} "
            f"occurred_at={event['occurred_at']} recorded_at={event['recorded_at']} "
            f"evidence={event['evidence_ref']}"
        )
        print(f"  receipt: {_dump(item.receipt)}")


def _run_query(engine, adapter, object_id, knowledge_as_of, label) -> dict:
    answer = locate(engine, adapter.scope, object_id, knowledge_as_of=knowledge_as_of)
    report = describe_answer(answer, adapter.events_by_id)
    print(f"\n== 查询 {label}（knowledge_as_of={knowledge_as_of}）==")
    print(_dump(report))
    print(render_answer(report, object_id))
    return report


def _cmd_demo(args) -> int:
    scenario, engine, adapter, ingested = _build(args)
    try:
        _print_receipts(ingested)
        for query in scenario.get("queries", []):
            _run_query(
                engine,
                adapter,
                scenario["object_id"],
                query["knowledge_as_of"],
                query["query_id"],
            )
    finally:
        engine.close()
    return 0


def _cmd_ask(args) -> int:
    scenario, engine, adapter, ingested = _build(args)
    try:
        _print_receipts(ingested)
        _run_query(
            engine,
            adapter,
            args.object or scenario["object_id"],
            args.as_of,
            "ask",
        )
    finally:
        engine.close()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="adapters.vision", description=__doc__)
    parser.add_argument("--scenario", default=str(DEFAULT_SCENARIO))
    parser.add_argument("--db", default=":memory:")
    sub = parser.add_subparsers(dest="command")

    demo = sub.add_parser("demo", help="ingest the sample stream and run every sample query")
    demo.set_defaults(func=_cmd_demo)

    ask = sub.add_parser("ask", help="ingest the sample stream and run one locate query")
    ask.add_argument("--object", default=None)
    ask.add_argument("--as-of", dest="as_of", required=True)
    ask.set_defaults(func=_cmd_ask)
    return parser


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    raw = list(sys.argv[1:] if argv is None else argv)
    parser = build_parser()
    args = parser.parse_args(raw)
    if args.command is None:  # default to the full demo
        args = parser.parse_args(["demo", *raw])
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
