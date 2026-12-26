# -*- coding: utf-8 -*-
"""紧凑化公共处理管线。"""

from __future__ import annotations

import datetime

from .models import CompactEvent, CompactOptions, CompactResult
from .quotes import resolve_quotes
from .renderer import render_events


def _validate_events(events: list[CompactEvent]) -> None:
    for index, event in enumerate(events):
        if not isinstance(event.timestamp, datetime.datetime):
            raise ValueError(f"第 {index + 1} 条事件缺少时间")
        if event.timestamp.tzinfo is None:
            raise ValueError(f"第 {index + 1} 条事件的时间必须包含时区信息")
        if not str(event.sender).strip():
            raise ValueError(f"第 {index + 1} 条事件缺少发送者")
        if event.forward is not None:
            if not event.forward.children:
                raise ValueError(f"第 {index + 1} 条转发事件缺少子消息")
            for child_index, child in enumerate(event.forward.children):
                if child.timestamp is not None:
                    if not isinstance(child.timestamp, datetime.datetime):
                        raise ValueError(
                            f"第 {index + 1} 条转发事件的子消息 {child_index + 1} 时间无效"
                        )
                    if child.timestamp.tzinfo is None:
                        raise ValueError(
                            f"第 {index + 1} 条转发事件的子消息 {child_index + 1} "
                            "时间必须包含时区信息"
                        )
                if not str(child.sender).strip():
                    raise ValueError(
                        f"第 {index + 1} 条转发事件的子消息 {child_index + 1} 缺少发送者"
                    )


def process_events(
    events: list[CompactEvent],
    options: CompactOptions | None = None,
) -> CompactResult:
    """校验、稳定排序、压缩引用并渲染紧凑表格与摘要。"""
    resolved_options = options or CompactOptions()
    resolved_options.validate()
    _validate_events(events)

    ordered = sorted(events, key=lambda event: (event.timestamp, event.source_order))
    if resolved_options.resolve_quotes:
        ordered, quote_stats = resolve_quotes(ordered)
    else:
        quote_stats = {"quote_exact": 0, "quote_like": 0, "quote_none": 0}

    return render_events(ordered, resolved_options, quote_stats)
