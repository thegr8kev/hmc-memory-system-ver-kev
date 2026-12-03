"""Input validation and time handling for A0 records."""

from collections.abc import Mapping
from datetime import date, datetime, time, timedelta, timezone
from hashlib import sha256
import json
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


HOUSEHOLD_ZONE = "Asia/Shanghai"

try:
    SHANGHAI = ZoneInfo(HOUSEHOLD_ZONE)
except ZoneInfoNotFoundError:
    SHANGHAI = None

SHANGHAI_STANDARD = timezone(timedelta(hours=8), HOUSEHOLD_ZONE)
SHANGHAI_STANDARD_SINCE = datetime(1992, 1, 1, tzinfo=timezone.utc)

EVENT_SOURCES = {
    "first_seen": {"visual"},
    "placed": {"visual", "user_report"},
    "removed": {"visual"},
    "occluded": {"visual"},
    "unseparated": {"visual"},
    "reported": {"user_report"},
    "corrected": {"user_report"},
    "device_unavailable": {"system"},
}


class ValidationError(ValueError):
    """Invalid input under the A0 contract."""


class ScopeError(ValidationError):
    """Input outside the caller's authorization scope."""


class ConflictError(ValueError):
    """A scoped ID was reused with a different payload."""


class StaleBatchError(ConflictError):
    """Batch epoch precedes the scope's latest clear epoch."""


class ForgottenRecordError(ValueError):
    """A deleted ID cannot be ingested again."""


def mapping(value, field):
    if not isinstance(value, Mapping):
        raise ValidationError(f"{field} must be an object")
    return dict(value)


def string(value, field, *, nullable=False):
    if nullable and value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValidationError(f"{field} must be a non-empty string")
    return value


def positive_int(value, field):
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise ValidationError(f"{field} must be a positive integer")
    return value


def scope_key(scope):
    scope = mapping(scope, "scope")
    return tuple(string(scope.get(field), field) for field in ("household_id", "user_id"))


def check_scope(scope, record):
    if tuple(record.get(field) for field in ("household_id", "user_id")) != scope:
        raise ScopeError("record is outside the supplied scope")


def timestamp(value, field, *, nullable=False):
    if value is None and nullable:
        return None
    if not isinstance(value, str):
        raise ValidationError(f"{field} must be a timezone-aware ISO 8601 timestamp")
    try:
        iso_value = value[:-1] + "+00:00" if value.endswith("Z") else value
        parsed = datetime.fromisoformat(iso_value)
        if parsed.utcoffset() is not None:
            return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds")
    except (ValueError, OverflowError):
        pass
    raise ValidationError(f"{field} must be a timezone-aware ISO 8601 timestamp")


def household_time(value):
    parsed = datetime.fromisoformat(value)
    if SHANGHAI is not None:
        return parsed.astimezone(SHANGHAI)
    if parsed < SHANGHAI_STANDARD_SINCE:
        raise ValidationError("historical Asia/Shanghai display requires IANA timezone data")
    return parsed.astimezone(SHANGHAI_STANDARD)


def json_text(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def fingerprint(value):
    try:
        return sha256(json_text(value).encode("utf-8")).hexdigest()
    except (TypeError, ValueError, UnicodeError) as exc:
        raise ValidationError("record must contain valid JSON") from exc


def normalize_event(event):
    if event.get("schema_version") != "0.1":
        raise ValidationError("event schema_version must be 0.1")
    for field in ("event_id", "scenario_id"):
        string(event.get(field), field)
    event_type = string(event.get("event_type"), "event_type")
    source = string(event.get("source_type"), "source_type")
    if source not in EVENT_SOURCES.get(event_type, ()):
        raise ValidationError("source_type is invalid for event_type")

    result = dict(event)
    if "instance_id" in event:
        if event["instance_id"] is None:
            result.pop("instance_id", None)
        else:
            result["instance_id"] = positive_int(event["instance_id"], "instance_id")
    for field in ("object_id", "location_id", "evidence_ref", "supersedes"):
        result[field] = string(event.get(field), field, nullable=True)
    if event_type not in {"device_unavailable", "corrected"} and result["object_id"] is None:
        raise ValidationError("object_id is required for an observation or report")
    if event_type in {"first_seen", "placed", "reported"} and result["location_id"] is None:
        raise ValidationError("location_id is required for a positive location claim")
    result["recorded_at"] = timestamp(event.get("recorded_at"), "recorded_at")
    result["occurred_at"] = timestamp(event.get("occurred_at"), "occurred_at", nullable=True)

    result["correction"] = event.get("correction")
    if event_type == "corrected":
        correction = mapping(result["correction"], "correction")
        correction_type = correction.get("type")
        if correction_type not in ("retract", "amend"):
            raise ValidationError("correction.type must be retract or amend")
        target = string(correction.get("target_event_id"), "correction.target_event_id")
        if target != result["supersedes"]:
            raise ValidationError("supersedes must match correction.target_event_id")
        if correction_type == "amend" and all(
            result[field] is None for field in ("location_id", "occurred_at", "evidence_ref")
        ):
            raise ValidationError("an amendment requires a location, occurrence time or evidence reference")
        result["correction"] = correction
    elif result["supersedes"] is not None or result["correction"] is not None:
        raise ValidationError("only corrected events can supersede an event")
    return result


def normalize_preference(preference):
    string(preference.get("profile_item_id"), "profile_item_id")
    string(preference.get("content"), "content")
    if preference.get("source") != "user_explicit":
        raise ValidationError("preference source must be user_explicit")
    if preference.get("status") not in ("active", "superseded"):
        raise ValidationError("preference status must be active or superseded")

    result = dict(preference)
    result["supersedes"] = string(preference.get("supersedes"), "supersedes", nullable=True)
    result["recorded_at"] = timestamp(preference.get("recorded_at"), "recorded_at")
    result["validity_start"] = timestamp(preference.get("validity_start"), "validity_start")
    end = timestamp(preference.get("validity_end"), "validity_end", nullable=True)
    if end is not None and end < result["validity_start"]:
        raise ValidationError("validity_end precedes validity_start")
    result["validity_end"] = end

    condition = mapping(preference.get("condition"), "condition")
    if condition.keys() - {"date", "time_after"}:
        raise ValidationError("condition supports date and time_after")
    try:
        if "date" in condition:
            condition["date"] = date.fromisoformat(condition["date"]).isoformat()
        if "time_after" in condition:
            threshold = time.fromisoformat(condition["time_after"])
            if threshold.tzinfo is not None:
                raise ValueError("time_after is in household time")
            condition["time_after"] = threshold.isoformat()
    except (ValueError, TypeError) as exc:
        raise ValidationError("condition needs an ISO date or local time") from exc
    result["condition"] = condition
    return result


def event_range(value):
    if value is None:
        return None
    bounds = mapping(value, "event_time_range")
    if bounds.keys() - {"start", "end"} or not bounds:
        raise ValidationError("event_time_range supports start and end")
    start = timestamp(bounds.get("start"), "event_time_range.start", nullable=True)
    end = timestamp(bounds.get("end"), "event_time_range.end", nullable=True)
    if start is None and end is None:
        raise ValidationError("event_time_range requires at least one bound")
    if start is not None and end is not None and end < start:
        raise ValidationError("event_time_range.end precedes start")
    return start, end
