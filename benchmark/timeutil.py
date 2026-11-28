"""时间解析与排序工具。

契约 §1：内部存储用带时区 UTC；示例以 +08:00 书写。
所有时间戳均为 ISO8601（含偏移），本模块将其解析为 aware datetime 并
统一换算到 UTC 以便比较与排序。
"""

from __future__ import annotations

from datetime import datetime, timezone


def parse_ts(value):
    """解析 ISO8601 时间戳；None 保持 None。

    ``datetime.fromisoformat`` 原生支持 ``+08:00`` 偏移；``Z`` 后缀在此
    统一转为 ``+00:00`` 再解析。
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value
    s = str(value)
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    return datetime.fromisoformat(s)


def to_utc(dt):
    """把 aware datetime 统一换算为 UTC aware datetime；naive 视为 UTC。"""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def utc(value):
    """parse + 转 UTC 的便捷封装。"""
    return to_utc(parse_ts(value))


def parse_aware(value):
    """parse_ts 并要求带时区偏移（naive 时间视为非法）。"""
    if value is None:
        return None
    dt = parse_ts(value)
    if dt.tzinfo is None:
        raise ValueError("时间戳必须带时区偏移")
    return dt
