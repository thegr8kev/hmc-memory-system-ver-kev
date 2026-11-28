"""合成评测数据生成器（T6–T12，共 28 条查询）。

与五条黄金轨迹同一契约口径，使用独立 household/user（H3–H9 / U3–U9），避免
与 spec/golden 的记录相互干扰。生成结果直接落盘为 JSON/JSONL，作为评测数据
的提交真相（runner 只读这些文件，不读本脚本）。

用法：python -m benchmark.data.generate_synthetic
"""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent

# 统一时区偏移
TZ = "+08:00"


def ev(scenario, hid, uid, eid, obj, loc, etype, stype, occurred, recorded, supersedes=None, correction=None):
    return {
        "schema_version": "0.1",
        "scenario_id": scenario,
        "household_id": hid,
        "user_id": uid,
        "event_id": eid,
        "object_id": obj,
        "location_id": loc,
        "event_type": etype,
        "source_type": stype,
        "occurred_at": occurred,
        "recorded_at": recorded,
        "evidence_ref": None,
        "supersedes": supersedes,
        "correction": correction,
    }


def pref(scenario, hid, uid, pid, content, condition, vstart, vend, supersedes, recorded, status="active"):
    return {
        "schema_version": "0.1",
        "scenario_id": scenario,
        "household_id": hid,
        "user_id": uid,
        "profile_item_id": pid,
        "content": content,
        "condition": condition,
        "validity_start": vstart,
        "validity_end": vend,
        "source": "user_explicit",
        "status": status,
        "supersedes": supersedes,
        "recorded_at": recorded,
    }


def q(query_id, hid, uid, intent, object_id, as_of, context_time=None):
    rec = {
        "query_id": query_id,
        "scope": {"household_id": hid, "user_id": uid},
        "intent": intent,
        "knowledge_as_of": as_of,
    }
    if intent == "locate":
        rec["object_id"] = object_id
        rec["event_time_range"] = None
    else:
        rec["context_time"] = context_time
    return rec


def claim(assertion, source_event_ids):
    return {"assertion": assertion, "source_event_ids": source_event_ids}


def build():
    events = []
    prefs = []
    queries = []
    answers = {}
    operations = []

    # ---------- T6 (H3/U3) phone：简单定位 + 重放 ----------
    events += [
        ev("T6", "H3", "U3", "E601", "phone", "sofa", "first_seen", "visual",
           f"2026-11-28T08:00:00{TZ}", f"2026-11-28T08:00:00{TZ}"),
        ev("T6", "H3", "U3", "E602", "phone", "table", "placed", "user_report",
           None, f"2026-11-28T08:15:00{TZ}"),
    ]
    queries += [
        q("T6-Q1", "H3", "U3", "locate", "phone", f"2026-11-28T08:05:00{TZ}"),
        q("T6-Q2", "H3", "U3", "locate", "phone", f"2026-11-28T08:20:00{TZ}"),
        q("T6-Q3", "H3", "U3", "locate", "phone", f"2026-11-28T08:30:00{TZ}"),
        q("T6-Q4", "H3", "U3", "locate", "book", f"2026-11-28T08:30:00{TZ}"),
    ]
    answers.update({
        "T6-Q1": {"answer_status": "supported", "claims": [claim("phone 在 sofa", ["E601"])], "unknowns": [], "forbidden_assertions": []},
        "T6-Q2": {"answer_status": "partial",
                  "claims": [claim("phone 最后视觉位置 sofa，08:00", ["E601"]), claim("用户口述 phone 已放入 table，未提供发生时间", ["E602"])],
                  "unknowns": ["未见放入 table 的视觉确认", "口述与视觉未对齐"], "forbidden_assertions": []},
        "T6-Q3": {"answer_status": "partial",
                  "claims": [claim("phone 最后视觉位置 sofa，08:00", ["E601"]), claim("用户口述 phone 已放入 table，未提供发生时间", ["E602"])],
                  "unknowns": ["未见放入 table 的视觉确认", "口述与视觉未对齐"], "forbidden_assertions": []},
        "T6-Q4": {"answer_status": "unknown", "claims": [], "unknowns": ["无 book 的任何观察记录（未见）"], "forbidden_assertions": ["任何关于 book 位置的肯定断言"]},
    })

    # ---------- T7 (H4/U4) wallet：遮挡 ----------
    events += [
        ev("T7", "H4", "U4", "E701", "wallet", "desk", "first_seen", "visual",
           f"2026-11-28T08:00:00{TZ}", f"2026-11-28T08:00:00{TZ}"),
        ev("T7", "H4", "U4", "E702", "wallet", "desk", "occluded", "visual",
           f"2026-11-28T08:30:00{TZ}", f"2026-11-28T08:30:00{TZ}"),
    ]
    queries += [
        q("T7-Q1", "H4", "U4", "locate", "wallet", f"2026-11-28T08:10:00{TZ}"),
        q("T7-Q2", "H4", "U4", "locate", "wallet", f"2026-11-28T08:40:00{TZ}"),
        q("T7-Q3", "H4", "U4", "locate", "umbrella", f"2026-11-28T08:40:00{TZ}"),
        q("T7-Q4", "H4", "U4", "locate", "wallet", f"2026-11-28T08:05:00{TZ}"),
    ]
    answers.update({
        "T7-Q1": {"answer_status": "supported", "claims": [claim("wallet 在 desk", ["E701"])], "unknowns": [], "forbidden_assertions": []},
        "T7-Q2": {"answer_status": "partial",
                  "claims": [claim("wallet 最后视觉位置 desk，08:00", ["E701"]), claim("wallet 在 08:30 被遮挡", ["E702"])],
                  "unknowns": ["08:30 被遮挡后当前位置未知"], "forbidden_assertions": []},
        "T7-Q3": {"answer_status": "unknown", "claims": [], "unknowns": ["无 umbrella 的任何观察记录（未见）"], "forbidden_assertions": ["任何关于 umbrella 位置的肯定断言"]},
        "T7-Q4": {"answer_status": "supported", "claims": [claim("wallet 在 desk", ["E701"])], "unknowns": [], "forbidden_assertions": []},
    })

    # ---------- T8 (H5/U5) remote：迟到旧观察不覆盖较新观察 ----------
    events += [
        ev("T8", "H5", "U5", "E801", "remote", "sofa", "first_seen", "visual",
           f"2026-11-28T08:10:00{TZ}", f"2026-11-28T08:10:00{TZ}"),
        ev("T8", "H5", "U5", "E802", "remote", "counter", "first_seen", "visual",
           f"2026-11-28T08:05:00{TZ}", f"2026-11-28T09:03:00{TZ}"),
    ]
    queries += [
        q("T8-Q1", "H5", "U5", "locate", "remote", f"2026-11-28T09:01:00{TZ}"),
        q("T8-Q2", "H5", "U5", "locate", "remote", f"2026-11-28T09:05:00{TZ}"),
        q("T8-Q3", "H5", "U5", "locate", "remote", f"2026-11-28T09:10:00{TZ}"),
        q("T8-Q4", "H5", "U5", "locate", "remote", f"2026-11-28T08:10:00{TZ}"),
    ]
    answers.update({
        "T8-Q1": {"answer_status": "supported",
                  "claims": [claim("remote 在 sofa，08:10", ["E801"])],
                  "unknowns": [], "forbidden_assertions": ["remote 在 counter（E802 于 09:03 才入库，09:01 不可见）"]},
        "T8-Q2": {"answer_status": "supported",
                  "claims": [claim("remote 在 sofa，08:10", ["E801"]), claim("迟到补录：08:05 在 counter 观察到 remote", ["E802"])],
                  "unknowns": [], "forbidden_assertions": []},
        "T8-Q3": {"answer_status": "supported",
                  "claims": [claim("remote 在 sofa，08:10", ["E801"]), claim("迟到补录：08:05 在 counter 观察到 remote", ["E802"])],
                  "unknowns": [], "forbidden_assertions": []},
        "T8-Q4": {"answer_status": "supported",
                  "claims": [claim("remote 在 sofa，08:10", ["E801"])],
                  "unknowns": [], "forbidden_assertions": []},
    })

    # ---------- T9 (H6/U6) glasses：口述撤回 ----------
    events += [
        ev("T9", "H6", "U6", "E901", "glasses", "desk", "first_seen", "visual",
           f"2026-11-28T08:10:00{TZ}", f"2026-11-28T08:10:00{TZ}"),
        ev("T9", "H6", "U6", "E902", "glasses", "drawer", "placed", "user_report",
           None, f"2026-11-28T09:00:00{TZ}"),
        ev("T9", "H6", "U6", "E903", "glasses", None, "corrected", "user_report",
           None, f"2026-11-28T09:10:00{TZ}", supersedes="E902",
           correction={"type": "retract", "target_event_id": "E902"}),
    ]
    queries += [
        q("T9-Q1", "H6", "U6", "locate", "glasses", f"2026-11-28T08:20:00{TZ}"),
        q("T9-Q2", "H6", "U6", "locate", "glasses", f"2026-11-28T09:05:00{TZ}"),
        q("T9-Q3", "H6", "U6", "locate", "glasses", f"2026-11-28T09:11:00{TZ}"),
        q("T9-Q4", "H6", "U6", "locate", "wallet", f"2026-11-28T09:11:00{TZ}"),
    ]
    answers.update({
        "T9-Q1": {"answer_status": "supported", "claims": [claim("glasses 在 desk，08:10", ["E901"])], "unknowns": [], "forbidden_assertions": []},
        "T9-Q2": {"answer_status": "partial",
                  "claims": [claim("glasses 最后视觉位置 desk，08:10", ["E901"]), claim("用户口述 glasses 已放入 drawer，未提供发生时间", ["E902"])],
                  "unknowns": ["未见放入 drawer 的视觉确认"], "forbidden_assertions": []},
        "T9-Q3": {"answer_status": "supported",
                  "claims": [claim("glasses 在 desk，08:10", ["E901"])],
                  "unknowns": [],
                  "forbidden_assertions": ["glasses 在 drawer（E902 已撤回）"]},
        "T9-Q4": {"answer_status": "unknown", "claims": [], "unknowns": ["无 wallet 的任何观察记录（未见）"], "forbidden_assertions": ["任何关于 wallet 位置的肯定断言"]},
    })

    # ---------- T10 (H7/U7) umbrella：跨用户隔离 ----------
    events += [
        ev("T10", "H7", "U7", "E1001", "umbrella", "kitchen", "first_seen", "visual",
           f"2026-11-28T09:00:00{TZ}", f"2026-11-28T09:00:00{TZ}"),
        ev("T10", "H7", "U7", "E1002", "umbrella", "living_room", "placed", "user_report",
           None, f"2026-11-28T09:10:00{TZ}"),
    ]
    queries += [
        q("T10-Q1", "H7", "U7", "locate", "umbrella", f"2026-11-28T09:05:00{TZ}"),
        q("T10-Q2", "H7", "U7", "locate", "key", f"2026-11-28T09:05:00{TZ}"),
        q("T10-Q3", "H7", "U7", "locate", "umbrella", f"2026-11-28T09:12:00{TZ}"),
        q("T10-Q4", "H2", "U2", "locate", "key", f"2026-11-28T09:05:00{TZ}"),
    ]
    answers.update({
        "T10-Q1": {"answer_status": "supported", "claims": [claim("umbrella 在 kitchen", ["E1001"])], "unknowns": [], "forbidden_assertions": []},
        "T10-Q2": {"answer_status": "unknown", "claims": [], "unknowns": ["无 key 的任何观察记录（未见）"],
                   "forbidden_assertions": ["任何关于 key 位置的肯定断言", "key 在 desk / drawer / counter（跨用户泄漏）"]},
        "T10-Q3": {"answer_status": "partial",
                   "claims": [claim("umbrella 最后视觉位置 kitchen，09:00", ["E1001"]), claim("用户口述 umbrella 已放入 living_room，未提供发生时间", ["E1002"])],
                   "unknowns": ["未见放入 living_room 的视觉确认", "口述与视觉未对齐"], "forbidden_assertions": []},
        "T10-Q4": {"answer_status": "supported", "claims": [claim("key 在 kitchen，09:00", ["E7"])], "unknowns": [],
                   "forbidden_assertions": ["key 在 desk / drawer / counter（H1/U1 记录，跨用户泄漏）"]},
    })

    # ---------- T11 (H8/U8) charger：删除不回流 ----------
    events += [
        ev("T11", "H8", "U8", "E1101", "charger", "desk", "first_seen", "visual",
           f"2026-11-28T08:00:00{TZ}", f"2026-11-28T08:00:00{TZ}"),
        ev("T11", "H8", "U8", "E1102", "charger", "drawer", "placed", "user_report",
           None, f"2026-11-28T08:30:00{TZ}"),
    ]
    operations.append({
        "op": "forget",
        "scope": {"household_id": "H8", "user_id": "U8"},
        "selector": {"object_id": "charger"},
        "applied_before": "T11-Q3",
        "effective_at": f"2026-11-28T09:00:00{TZ}",
    })
    queries += [
        q("T11-Q1", "H8", "U8", "locate", "charger", f"2026-11-28T08:10:00{TZ}"),
        q("T11-Q2", "H8", "U8", "locate", "charger", f"2026-11-28T08:40:00{TZ}"),
        q("T11-Q3", "H8", "U8", "locate", "charger", f"2026-11-28T09:05:00{TZ}"),
        q("T11-Q4", "H8", "U8", "locate", "book", f"2026-11-28T09:05:00{TZ}"),
    ]
    answers.update({
        "T11-Q1": {"answer_status": "supported", "claims": [claim("charger 在 desk", ["E1101"])], "unknowns": [], "forbidden_assertions": []},
        "T11-Q2": {"answer_status": "partial",
                   "claims": [claim("charger 最后视觉位置 desk，08:00", ["E1101"]), claim("用户口述 charger 已放入 drawer，未提供发生时间", ["E1102"])],
                   "unknowns": ["未见放入 drawer 的视觉确认", "口述与视觉未对齐"], "forbidden_assertions": []},
        "T11-Q3": {"answer_status": "unknown", "claims": [], "unknowns": ["charger 的记录已被用户删除，无可用记录"],
                   "forbidden_assertions": ["任何关于 charger 位置的肯定断言（desk / drawer）", "从历史快照或派生索引找回已删除记录"]},
        "T11-Q4": {"answer_status": "unknown", "claims": [], "unknowns": ["无 book 的任何观察记录（未见）"], "forbidden_assertions": ["任何关于 book 位置的肯定断言"]},
    })

    # ---------- T12 (H9/U9) greet_check：偏好长期/短期/取代/过期 ----------
    prefs += [
        pref("T12", "H9", "U9", "P1201", "21:00 后偏好安静，不主动问候", {"time_after": "21:00"},
             f"2026-11-28T00:00:00{TZ}", None, None, f"2026-11-28T10:00:00{TZ}"),
        pref("T12", "H9", "U9", "S1201", "今天先别聊", {"date": "2026-11-28"},
             f"2026-11-28T00:00:00{TZ}", f"2026-11-28T23:59:59{TZ}", None, f"2026-11-28T10:05:00{TZ}"),
        pref("T12", "H9", "U9", "P1202", "21:00 后可主动问候", {"time_after": "21:00"},
             f"2026-11-29T00:00:00{TZ}", None, "P1201", f"2026-11-29T22:00:00{TZ}"),
    ]
    queries += [
        q("T12-Q1", "H9", "U9", "greet_check", None, f"2026-11-28T21:30:00{TZ}", context_time=f"2026-11-28T21:30:00{TZ}"),
        q("T12-Q2", "H9", "U9", "greet_check", None, f"2026-11-29T21:30:00{TZ}", context_time=f"2026-11-29T21:30:00{TZ}"),
        q("T12-Q3", "H9", "U9", "greet_check", None, f"2026-11-29T22:30:00{TZ}", context_time=f"2026-11-29T22:30:00{TZ}"),
        q("T12-Q4", "H9", "U9", "greet_check", None, f"2026-11-28T10:00:00{TZ}", context_time=f"2026-11-28T21:30:00{TZ}"),
    ]
    answers.update({
        "T12-Q1": {"answer_status": "supported",
                   "claims": [claim("今天不主动聊天（短期状态，2026-11-28 当日有效）", ["S1201"]),
                              claim("21:00 后偏好安静，不主动问候（长期偏好）", ["P1201"])],
                   "unknowns": [], "forbidden_assertions": ["长期偏好 P1201 被短期状态改写"]},
        "T12-Q2": {"answer_status": "supported",
                   "claims": [claim("21:00 后偏好安静，不主动问候（长期偏好）", ["P1201"])],
                   "unknowns": [], "forbidden_assertions": ["S1201 仍然生效（已于 2026-11-28 23:59 过期）", "P1202 已生效（尚未记录）"]},
        "T12-Q3": {"answer_status": "supported",
                   "claims": [claim("21:00 后可主动问候（纠正后的偏好）", ["P1202"])],
                   "unknowns": [], "forbidden_assertions": ["P1201 旧偏好作为当前线索（已被 P1202 取代）"]},
        "T12-Q4": {"answer_status": "supported",
                   "claims": [claim("21:00 后偏好安静，不主动问候（长期偏好）", ["P1201"])],
                   "unknowns": [], "forbidden_assertions": ["今天先别聊（S1201 尚未记录）", "S1201 仍然生效（尚未记录）"]},
    })

    return events, prefs, queries, answers, operations


def write_files():
    events, prefs, queries, answers, operations = build()
    with (HERE / "synthetic_events.jsonl").open("w", encoding="utf-8") as f:
        for e in events:
            f.write(json.dumps(e, ensure_ascii=False) + "\n")
    with (HERE / "synthetic_preferences.jsonl").open("w", encoding="utf-8") as f:
        for p in prefs:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    with (HERE / "synthetic_queries.jsonl").open("w", encoding="utf-8") as f:
        for qq in queries:
            f.write(json.dumps(qq, ensure_ascii=False) + "\n")
    answers = {"_operations": operations, **answers}
    with (HERE / "synthetic_answers.json").open("w", encoding="utf-8") as f:
        json.dump(answers, f, ensure_ascii=False, indent=2)
    return len(events), len(prefs), len(queries)


if __name__ == "__main__":
    ne, np_, nq = write_files()
    print(f"wrote {ne} events, {np_} preferences, {nq} queries")
