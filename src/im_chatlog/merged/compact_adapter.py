# -*- coding: utf-8 -*-
"""合并时间线到公共紧凑事件模型的适配层。"""

from __future__ import annotations

import datetime
from typing import Iterable

from im_chatlog.compact import CompactEvent, CompactForward, CompactForwardChild
from im_chatlog.qqnt.chat.compact_adapter import compress_qq_content
from im_chatlog.wechat.chat.compact_adapter import (
    SYSTEM_TYPES as WECHAT_SYSTEM_TYPES,
    compress_wechat_content,
    parse_forward_block,
)
from im_chatlog.wechat.common.time_utils import DEFAULT_TZ

from .models import MergedMessage


def _system_event_body(content: str) -> str:
    text = (content or "").strip()
    if not text:
        return "[系统]"
    if text.startswith("[系统]"):
        return text
    return f"[系统] {text}"


def build_merged_events(
    messages: Iterable[MergedMessage],
    tz: datetime.tzinfo = DEFAULT_TZ,
) -> list[CompactEvent]:
    events: list[CompactEvent] = []
    for index, message in enumerate(messages):
        timestamp = datetime.datetime.fromtimestamp(message.timestamp, tz=tz)
        raw_body = message.content or ""
        platform = message.platform

        if (
            platform == "微信"
            and (message.message_type == "聊天记录合并转发" or "聊天记录详情" in raw_body)
        ):
            children = parse_forward_block(raw_body, tz=tz)
            if children:
                forward_children = tuple(
                    CompactForwardChild(
                        timestamp=sub_ts,
                        sender=sub_sender,
                        body=sub_body,
                        raw_body=sub_body,
                        type_label=tag,
                        platform=platform,
                    )
                    for _idx, tag, sub_ts, sub_sender, sub_body in children
                )
                events.append(
                    CompactEvent(
                        timestamp=timestamp,
                        sender=message.sender,
                        body="",
                        platform=platform,
                        raw_body=raw_body,
                        kind="forward",
                        type_label=message.message_type,
                        source_order=index,
                        forward=CompactForward(children=forward_children),
                    )
                )
                continue

        if message.sender == "系统" or message.message_type in WECHAT_SYSTEM_TYPES:
            events.append(
                CompactEvent(
                    timestamp=timestamp,
                    sender=message.sender,
                    body=_system_event_body(raw_body),
                    platform=platform,
                    raw_body=raw_body,
                    kind="system",
                    type_label=message.message_type,
                    is_system=True,
                    source_order=index,
                )
            )
            continue

        if platform == "QQ":
            body, kind = compress_qq_content(raw_body)
        else:
            body, kind, _ = compress_wechat_content(message.message_type, raw_body)

        events.append(
            CompactEvent(
                timestamp=timestamp,
                sender=message.sender,
                body=body,
                platform=platform,
                raw_body=raw_body,
                kind=kind,
                type_label=message.message_type or kind,
                source_order=index,
            )
        )
    return events
