"""Replay authorized events and render deterministic answers."""

from datetime import time
from itertools import groupby

from .records import household_time


def event_order(event):
    return (event["occurred_at"] or event["recorded_at"], event["event_id"])


def knowledge_order(event):
    return (event["recorded_at"], event["event_id"])


def effective_events(events):
    """Resolve visible corrections newest first in dependency (insertion) order."""
    corrections = {}
    for event in reversed(events):
        if event["event_type"] != "corrected" or event["event_id"] in corrections:
            continue
        target = event["supersedes"]
        saved = corrections.get(target)
        if saved is None or knowledge_order(event) > knowledge_order(saved):
            corrections[target] = event

    effective = []
    retracted = []
    for event in events:
        if event["event_type"] == "corrected":
            continue
        correction = corrections.get(event["event_id"])
        if correction is None:
            effective.append(event)
        elif correction["correction"]["type"] == "retract":
            retracted.append(event)
        else:
            replacement = {
                **correction,
                "event_type": "reported",
                "location_id": correction["location_id"] or event["location_id"],
            }
            if correction["location_id"] is None and event["location_id"] is not None:
                replacement["location_source_event_id"] = event["event_id"]
            effective.append(replacement)
    return effective, retracted


def in_range(event, bounds):
    if bounds is None:
        return True
    occurred = event["occurred_at"]
    start, end = bounds
    return occurred is not None and (start is None or start <= occurred) and (end is None or occurred <= end)


def object_state(events, retracted):
    visual = sorted((event for event in events if event["source_type"] == "visual"), key=event_order)
    reports = [event for event in events if event["source_type"] == "user_report"]
    last_report = max(reports, key=event_order, default=None)
    visibility_event = visual[-1] if visual else None
    visibility = {
        None: "unseen",
        "first_seen": "visible",
        "placed": "visible",
        "removed": "removed",
        "occluded": "occluded",
    }[visibility_event["event_type"] if visibility_event is not None else None]
    observations = [event for event in visual if event["event_type"] in {"first_seen", "placed"}]
    last_visual = observations[-1] if observations else None

    # A late observation is history even if it was recorded after a newer observation.
    late_visuals = []
    earliest_newer = None
    known_observations = (event for event in reversed(observations) if event["occurred_at"] is not None)
    for _, same_time in groupby(known_observations, key=lambda event: event["occurred_at"]):
        events_at_time = list(same_time)
        if earliest_newer is not None:
            late_visuals.extend(event for event in events_at_time if earliest_newer < event["recorded_at"])
        earliest_at_time = min(event["recorded_at"] for event in events_at_time)
        earliest_newer = min(earliest_newer or earliest_at_time, earliest_at_time)

    conflict = (
        last_visual is not None
        and last_report is not None
        and last_report["location_id"] is not None
        and last_visual["location_id"] != last_report["location_id"]
        and (
            last_report["occurred_at"] is None
            or last_visual["occurred_at"] is None
            or last_report["occurred_at"] >= last_visual["occurred_at"]
        )
    )
    return {
        "last_visual": last_visual,
        "last_report": last_report,
        "visibility": visibility,
        "visibility_event": visibility_event,
        "conflict": conflict,
        "late_visuals": list(reversed(late_visuals)),
        "retracted_report_ids": [
            event["event_id"] for event in sorted(retracted, key=event_order)
            if event["source_type"] == "user_report"
        ],
    }


def result(status, claims=(), unknowns=()):
    return {"answer_status": status, "claims": list(claims), "unknowns": list(unknowns)}


def claim(assertion, source_id):
    return {"assertion": assertion, "source_event_ids": [source_id]}


def display_time(value):
    local = household_time(value)
    if local.microsecond:
        return local.time().isoformat()
    return local.strftime("%H:%M:%S" if local.second else "%H:%M")


def location_answer(object_id, state, outage, *, forgotten, any_visual, ranged):
    has_object_evidence = state["visibility_event"] is not None or state["last_report"] is not None
    if forgotten and not has_object_evidence and not state["retracted_report_ids"]:
        return result("unknown", unknowns=[f"{object_id} 的记录已被用户删除，无可用记录"])

    if outage is not None:
        start = outage["occurred_at"]
        when = f"自 {display_time(start)} 起" if start else ""
        return result("unavailable", unknowns=[f"视觉设备{when}不可用，无法确认 {object_id} 当前位置"])

    last_visual = state["last_visual"]
    report = state["last_report"]
    visible = state["visibility"] == "visible"
    conflict = state["conflict"]
    visibility_event = state["visibility_event"]
    supported = visible and not conflict and last_visual["occurred_at"] is not None
    claims = []
    unknowns = []
    if last_visual is not None:
        location = last_visual["location_id"]
        occurred = last_visual["occurred_at"]
        when = f"，{display_time(occurred)}" if occurred else "，观察时间未知"
        description = f"{object_id} 在 {location}" if supported else f"{object_id} 最后视觉位置 {location}"
        claims.append(claim(description + when, last_visual["event_id"]))
        if occurred is None:
            unknowns.append("最后视觉观察时间未知")

    if state["visibility"] in {"occluded", "removed"}:
        action = "被遮挡" if state["visibility"] == "occluded" else "被移走"
        occurred = visibility_event["occurred_at"]
        if occurred is None:
            description = f"{object_id} {action}，发生时间未知"
            unknowns.append(f"{action}后当前位置未知")
        else:
            when = display_time(occurred)
            description = f"{object_id} 在 {when} {action}"
            unknowns.append(f"{when} {action}后当前位置未知")
        claims.append(claim(description, visibility_event["event_id"]))

    if report is not None:
        location = report["location_id"]
        occurred = report["occurred_at"]
        when = f"，{display_time(occurred)}" if occurred else "，未提供发生时间"
        inherited_location = report.get("location_source_event_id")
        if inherited_location is not None:
            description = f"用户更正了 {object_id} 的观察记录，记录位置为 {location}"
        elif report["correction"] is not None:
            description = f"用户提交了 {object_id} 的观察更正"
            if location is not None:
                description = f"用户更正 {object_id} 的位置为 {location}"
        elif report["event_type"] == "placed":
            description = f"用户口述 {object_id} 已放入 {location}"
        else:
            description = f"用户口述 {object_id} 在 {location}"
        reported_claim = claim(description + when, report["event_id"])
        if inherited_location is not None:
            reported_claim["source_event_ids"].insert(0, inherited_location)
        claims.append(reported_claim)
        if report["event_type"] == "placed" and (
            last_visual is None
            or last_visual["event_type"] != "placed"
            or last_visual["location_id"] != location
            or occurred is None
            or last_visual["occurred_at"] != occurred
        ):
            unknowns.append(f"未见放入 {location} 的视觉确认")
        if conflict:
            unknowns.append("口述与视觉未对齐")

    for event in state["late_visuals"]:
        when = display_time(event["occurred_at"])
        claims.append(claim(
            f"迟到补录：{when} 在 {event['location_id']} 观察到 {object_id}", event["event_id"]
        ))

    if not supported:
        for record_id in state["retracted_report_ids"]:
            unknowns.append(f"原口述（{record_id}）已被用户撤回，不再作为位置线索")

    if claims:
        if not supported:
            unknowns.append("当前位置未知")
        return result("supported" if supported and not unknowns else "partial", claims, unknowns)
    if not unknowns:
        if ranged:
            unknowns.append(f"所询时段内无 {object_id} 的记录")
        elif any_visual:
            unknowns.append(f"无 {object_id} 的任何观察记录（未见）")
        else:
            unknowns.append(f"无 {object_id} 的可用记录")
    return result("unknown", unknowns=unknowns)


def preference_answer(preferences, context_time):
    local = household_time(context_time)
    started = [item for item in preferences if item["validity_start"] <= context_time]
    items = {item["profile_item_id"]: item for item in started}
    superseded = set()
    for item in started:
        previous = items.get(item["supersedes"])
        if previous is not None and (item["validity_end"] is None or previous["validity_end"] is not None):
            superseded.add(previous["profile_item_id"])

    active = []
    for item in started:
        if item["status"] != "active" or item["profile_item_id"] in superseded:
            continue
        if item["validity_end"] is not None and context_time > item["validity_end"]:
            continue
        condition = item["condition"]
        if "date" in condition and local.date().isoformat() != condition["date"]:
            continue
        if "time_after" in condition and local.time() <= time.fromisoformat(condition["time_after"]):
            continue
        active.append(item)

    claims = []
    for item in sorted(active, key=lambda entry: entry["validity_end"] is None):
        if item["validity_end"] is not None:
            local_start = household_time(item["validity_start"])
            local_end = household_time(item["validity_end"])
            if local_start.date() == local_end.date():
                label = f"短期状态，{local_start.date()} 当日有效"
            else:
                label = f"短期状态，有效至 {local_end.isoformat()}"
        elif item["supersedes"] in superseded:
            label = "纠正后的偏好"
        else:
            label = "长期偏好"
        claims.append(claim(f"{item['content']}（{label}）", item["profile_item_id"]))

    if claims:
        return result("supported", claims)
    return result("unknown", unknowns=["无适用于该时段的已知问候偏好"])
