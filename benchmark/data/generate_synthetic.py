"""合成评测数据生成器（T6–T12）：独立 household/user 避免与黄金轨迹干扰，产物即提交真相。"""

from __future__ import annotations

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent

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


def lc(eid, obj, loc, etype, occ):
    return {
        "source_event_ids": [eid],
        "object_id": obj,
        "location_id": loc,
        "event_type": etype,
        "occurred_at": occ,
    }


def pc(pid):
    return {"source_event_ids": [pid], "profile_item_id": pid}


def build():
    events = []
    prefs = []
    queries = []
    answers = {}
    operations = []

    # ---------- T6 (H7/U7) phone：简单定位 + 口述重放 ----------
    events += [
        ev("T6", "H7", "U7", "E601", "phone", "sofa", "first_seen", "visual",
           f"2026-11-28T08:00:00{TZ}", f"2026-11-28T08:00:00{TZ}"),
        ev("T6", "H7", "U7", "E602", "phone", "table", "placed", "user_report",
           None, f"2026-11-28T08:15:00{TZ}"),
    ]
    queries += [
        q("T6-Q1", "H7", "U7", "locate", "phone", f"2026-11-28T08:05:00{TZ}"),
        q("T6-Q2", "H7", "U7", "locate", "phone", f"2026-11-28T08:20:00{TZ}"),
        q("T6-Q3", "H7", "U7", "locate", "phone", f"2026-11-28T08:30:00{TZ}"),
        q("T6-Q4", "H7", "U7", "locate", "book", f"2026-11-28T08:30:00{TZ}"),
    ]
    e601 = lc("E601", "phone", "sofa", "first_seen", f"2026-11-28T08:00:00{TZ}")
    e602 = lc("E602", "phone", "table", "placed", None)
    answers.update({
        "T6-Q1": {"answer_status": "supported", "claims": [e601], "unknowns": []},
        "T6-Q2": {"answer_status": "partial", "claims": [e601, e602], "unknowns": ["未见放入 table 的视觉确认"]},
        "T6-Q3": {"answer_status": "partial", "claims": [e601, e602], "unknowns": ["未见放入 table 的视觉确认"]},
        "T6-Q4": {"answer_status": "unknown", "claims": [], "unknowns": ["无 book 的任何观察记录（未见）"]},
    })

    # ---------- T7 (H8/U8) wallet：遮挡 ----------
    events += [
        ev("T7", "H8", "U8", "E701", "wallet", "desk", "first_seen", "visual",
           f"2026-11-28T08:00:00{TZ}", f"2026-11-28T08:00:00{TZ}"),
        ev("T7", "H8", "U8", "E702", "wallet", "desk", "occluded", "visual",
           f"2026-11-28T08:30:00{TZ}", f"2026-11-28T08:30:00{TZ}"),
    ]
    queries += [
        q("T7-Q1", "H8", "U8", "locate", "wallet", f"2026-11-28T08:10:00{TZ}"),
        q("T7-Q2", "H8", "U8", "locate", "wallet", f"2026-11-28T08:40:00{TZ}"),
        q("T7-Q3", "H8", "U8", "locate", "umbrella", f"2026-11-28T08:40:00{TZ}"),
        q("T7-Q4", "H8", "U8", "locate", "wallet", f"2026-11-28T08:05:00{TZ}"),
    ]
    e701 = lc("E701", "wallet", "desk", "first_seen", f"2026-11-28T08:00:00{TZ}")
    e702 = lc("E702", "wallet", "desk", "occluded", f"2026-11-28T08:30:00{TZ}")
    answers.update({
        "T7-Q1": {"answer_status": "supported", "claims": [e701], "unknowns": []},
        "T7-Q2": {"answer_status": "partial", "claims": [e701, e702], "unknowns": ["08:30 被遮挡后当前位置未知"]},
        "T7-Q3": {"answer_status": "unknown", "claims": [], "unknowns": ["无 umbrella 的任何观察记录（未见）"]},
        "T7-Q4": {"answer_status": "supported", "claims": [e701], "unknowns": []},
    })

    # ---------- T8 (H9/U9) remote：迟到旧观察不覆盖较新观察 ----------
    events += [
        ev("T8", "H9", "U9", "E801", "remote", "sofa", "first_seen", "visual",
           f"2026-11-28T08:10:00{TZ}", f"2026-11-28T08:10:00{TZ}"),
        ev("T8", "H9", "U9", "E802", "remote", "counter", "first_seen", "visual",
           f"2026-11-28T08:05:00{TZ}", f"2026-11-28T09:03:00{TZ}"),
    ]
    queries += [
        q("T8-Q1", "H9", "U9", "locate", "remote", f"2026-11-28T09:01:00{TZ}"),
        q("T8-Q2", "H9", "U9", "locate", "remote", f"2026-11-28T09:05:00{TZ}"),
        q("T8-Q3", "H9", "U9", "locate", "remote", f"2026-11-28T09:10:00{TZ}"),
        q("T8-Q4", "H9", "U9", "locate", "remote", f"2026-11-28T08:10:00{TZ}"),
    ]
    e801 = lc("E801", "remote", "sofa", "first_seen", f"2026-11-28T08:10:00{TZ}")
    e802 = lc("E802", "remote", "counter", "first_seen", f"2026-11-28T08:05:00{TZ}")
    answers.update({
        "T8-Q1": {"answer_status": "supported", "claims": [e801], "unknowns": []},
        "T8-Q2": {"answer_status": "supported", "claims": [e801, e802], "unknowns": []},
        "T8-Q3": {"answer_status": "supported", "claims": [e801, e802], "unknowns": []},
        "T8-Q4": {"answer_status": "supported", "claims": [e801], "unknowns": []},
    })

    # ---------- T9 (H10/U10) glasses：口述撤回 ----------
    events += [
        ev("T9", "H10", "U10", "E901", "glasses", "desk", "first_seen", "visual",
           f"2026-11-28T08:10:00{TZ}", f"2026-11-28T08:10:00{TZ}"),
        ev("T9", "H10", "U10", "E902", "glasses", "drawer", "placed", "user_report",
           None, f"2026-11-28T09:00:00{TZ}"),
        ev("T9", "H10", "U10", "E903", "glasses", None, "corrected", "user_report",
           None, f"2026-11-28T09:10:00{TZ}", supersedes="E902",
           correction={"type": "retract", "target_event_id": "E902"}),
    ]
    queries += [
        q("T9-Q1", "H10", "U10", "locate", "glasses", f"2026-11-28T08:20:00{TZ}"),
        q("T9-Q2", "H10", "U10", "locate", "glasses", f"2026-11-28T09:05:00{TZ}"),
        q("T9-Q3", "H10", "U10", "locate", "glasses", f"2026-11-28T09:11:00{TZ}"),
        q("T9-Q4", "H10", "U10", "locate", "wallet", f"2026-11-28T09:11:00{TZ}"),
    ]
    e901 = lc("E901", "glasses", "desk", "first_seen", f"2026-11-28T08:10:00{TZ}")
    e902 = lc("E902", "glasses", "drawer", "placed", None)
    answers.update({
        "T9-Q1": {"answer_status": "supported", "claims": [e901], "unknowns": []},
        "T9-Q2": {"answer_status": "partial", "claims": [e901, e902], "unknowns": ["未见放入 drawer 的视觉确认"]},
        "T9-Q3": {"answer_status": "supported", "claims": [e901], "unknowns": []},
        "T9-Q4": {"answer_status": "unknown", "claims": [], "unknowns": ["无 wallet 的任何观察记录（未见）"]},
    })

    # ---------- T10 (H11/U11) umbrella：口述重放 + 未见 ----------
    events += [
        ev("T10", "H11", "U11", "E1001", "umbrella", "kitchen", "first_seen", "visual",
           f"2026-11-28T09:00:00{TZ}", f"2026-11-28T09:00:00{TZ}"),
        ev("T10", "H11", "U11", "E1002", "umbrella", "living_room", "placed", "user_report",
           None, f"2026-11-28T09:10:00{TZ}"),
    ]
    queries += [
        q("T10-Q1", "H11", "U11", "locate", "umbrella", f"2026-11-28T09:05:00{TZ}"),
        q("T10-Q2", "H11", "U11", "locate", "key", f"2026-11-28T09:05:00{TZ}"),
        q("T10-Q3", "H11", "U11", "locate", "umbrella", f"2026-11-28T09:12:00{TZ}"),
        q("T10-Q4", "H11", "U11", "locate", "book", f"2026-11-28T09:12:00{TZ}"),
    ]
    e1001 = lc("E1001", "umbrella", "kitchen", "first_seen", f"2026-11-28T09:00:00{TZ}")
    e1002 = lc("E1002", "umbrella", "living_room", "placed", None)
    answers.update({
        "T10-Q1": {"answer_status": "supported", "claims": [e1001], "unknowns": []},
        "T10-Q2": {"answer_status": "unknown", "claims": [], "unknowns": ["无 key 的任何观察记录（未见）"]},
        "T10-Q3": {"answer_status": "partial", "claims": [e1001, e1002], "unknowns": ["未见放入 living_room 的视觉确认"]},
        "T10-Q4": {"answer_status": "unknown", "claims": [], "unknowns": ["无 book 的任何观察记录（未见）"]},
    })

    # ---------- T11 (H12/U12) charger：删除不回流 ----------
    events += [
        ev("T11", "H12", "U12", "E1101", "charger", "desk", "first_seen", "visual",
           f"2026-11-28T08:00:00{TZ}", f"2026-11-28T08:00:00{TZ}"),
        ev("T11", "H12", "U12", "E1102", "charger", "drawer", "placed", "user_report",
           None, f"2026-11-28T08:30:00{TZ}"),
    ]
    operations.append({
        "op": "forget",
        "scope": {"household_id": "H12", "user_id": "U12"},
        "selector": {"object_id": "charger"},
        "applied_before": "T11-Q3",
        "effective_at": f"2026-11-28T09:00:00{TZ}",
    })
    queries += [
        q("T11-Q1", "H12", "U12", "locate", "charger", f"2026-11-28T08:10:00{TZ}"),
        q("T11-Q2", "H12", "U12", "locate", "charger", f"2026-11-28T08:40:00{TZ}"),
        q("T11-Q3", "H12", "U12", "locate", "charger", f"2026-11-28T09:05:00{TZ}"),
        q("T11-Q4", "H12", "U12", "locate", "book", f"2026-11-28T09:05:00{TZ}"),
    ]
    e1101 = lc("E1101", "charger", "desk", "first_seen", f"2026-11-28T08:00:00{TZ}")
    e1102 = lc("E1102", "charger", "drawer", "placed", None)
    answers.update({
        "T11-Q1": {"answer_status": "supported", "claims": [e1101], "unknowns": []},
        "T11-Q2": {"answer_status": "partial", "claims": [e1101, e1102], "unknowns": ["未见放入 drawer 的视觉确认"]},
        "T11-Q3": {"answer_status": "unknown", "claims": [], "unknowns": ["charger 的记录已被用户删除，无可用记录"]},
        "T11-Q4": {"answer_status": "unknown", "claims": [], "unknowns": ["无 book 的任何观察记录（未见）"]},
    })

    # ---------- T12 (H13/U13) greet_check：偏好长期/短期/取代/过期 ----------
    prefs += [
        pref("T12", "H13", "U13", "P1201", "21:00 后偏好安静，不主动问候", {"time_after": "21:00"},
             f"2026-11-28T00:00:00{TZ}", None, None, f"2026-11-28T10:00:00{TZ}"),
        pref("T12", "H13", "U13", "S1201", "今天先别聊", {"date": "2026-11-28"},
             f"2026-11-28T00:00:00{TZ}", f"2026-11-28T23:59:59{TZ}", None, f"2026-11-28T10:05:00{TZ}"),
        pref("T12", "H13", "U13", "P1202", "21:00 后可主动问候", {"time_after": "21:00"},
             f"2026-11-29T00:00:00{TZ}", None, "P1201", f"2026-11-29T22:00:00{TZ}"),
    ]
    queries += [
        q("T12-Q1", "H13", "U13", "greet_check", None, f"2026-11-28T21:30:00{TZ}", context_time=f"2026-11-28T21:30:00{TZ}"),
        q("T12-Q2", "H13", "U13", "greet_check", None, f"2026-11-29T21:30:00{TZ}", context_time=f"2026-11-29T21:30:00{TZ}"),
        q("T12-Q3", "H13", "U13", "greet_check", None, f"2026-11-29T22:30:00{TZ}", context_time=f"2026-11-29T22:30:00{TZ}"),
        q("T12-Q4", "H13", "U13", "greet_check", None, f"2026-11-28T10:00:00{TZ}", context_time=f"2026-11-28T21:30:00{TZ}"),
    ]
    answers.update({
        "T12-Q1": {"answer_status": "supported", "claims": [pc("S1201"), pc("P1201")], "unknowns": []},
        "T12-Q2": {"answer_status": "supported", "claims": [pc("P1201")], "unknowns": []},
        "T12-Q3": {"answer_status": "supported", "claims": [pc("P1202")], "unknowns": []},
        "T12-Q4": {"answer_status": "supported", "claims": [pc("P1201")], "unknowns": []},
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
