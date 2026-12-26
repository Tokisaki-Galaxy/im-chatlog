# -*- coding: utf-8 -*-
"""会话切分与相对时间计算辅助函数。"""

from __future__ import annotations

import datetime


def is_new_session(
    previous: datetime.datetime | None,
    current: datetime.datetime,
    gap: datetime.timedelta,
) -> bool:
    """与上一条消息间隔严格大于阈值时才开启新会话。"""
    if previous is None:
        return True
    return (current - previous) > gap


def format_date(ts: datetime.datetime) -> str:
    return ts.strftime("%Y/%m/%d")


def format_clock(ts: datetime.datetime) -> str:
    return ts.strftime("%H:%M:%S")


def format_relative_minutes(
    previous: datetime.datetime | None,
    current: datetime.datetime,
) -> str:
    """相对上一条消息的整数分钟差，向下取整且不为负。"""
    if previous is None:
        return format_clock(current)
    delta_minutes = max(0, int((current - previous).total_seconds() // 60))
    return f"+{delta_minutes}min"
