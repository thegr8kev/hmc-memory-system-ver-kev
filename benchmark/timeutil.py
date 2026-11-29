"""时间解析与排序（契约 §1：内部用带时区 UTC，示例 +08:00）。"""

from __future__ import annotations

from datetime import datetime, timezone


def parse_ts(value):
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    s = str(value)
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    return datetime.fromisoformat(s)


def to_utc(dt):
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def utc(value):
    return to_utc(parse_ts(value))


def parse_aware(value):
    # naive 时间视为非法
    if value is None:
        return None
    dt = parse_ts(value)
    if dt.tzinfo is None:
        raise ValueError("时间戳必须带时区偏移")
    return dt
