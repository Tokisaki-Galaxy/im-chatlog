# -*- coding: utf-8 -*-
"""QQ NT 聊天记录到公共紧凑事件模型的适配层。

负责 QQ 消息语义转换与媒体占位压缩；会话切分、相对时间、引用压缩、摘要
和文件写出统一交给 ``im_chatlog.compact``。
"""

from __future__ import annotations

import datetime
import re
from typing import Iterable

from im_chatlog.compact import CompactEvent
from im_chatlog.wechat.common.time_utils import DEFAULT_TZ

from .service import C2CMessage

IMAGE_TAG = re.compile(r"\[图片(?::[^\]]*)?\]")
EXPRESSION_TAG = re.compile(r"\[表情[^\]]*\]")
FILE_TAG = re.compile(r"^\[文件:?\s*([^\]]*)\]\s*(.*)$")


def classify_qq_content(text: str) -> str:
    """按 QQ 展示文本识别消息类型。"""
    stripped = (text or "").strip()
    if not stripped:
        return "空内容"
    if stripped in {"[[动画表情]]", "[动画表情]"} or stripped.startswith("[动画表情]"):
        return "动画表情"
    if stripped.startswith("[图片]"):
        return "图片" if len(stripped) == len("[图片]") else "图片+文本"
    if stripped.startswith("[图片:"):
        closing = stripped.find("]")
        if closing == len(stripped) - 1:
            return "图片"
        if closing != -1:
            return "图片+文本"
    elif "[图片:" in stripped:
        return "图片+文本"
    if stripped.startswith("[表情"):
        return "表情"
    if stripped.startswith("[文件:"):
        return "文件"
    return "文本"


def compress_qq_content(text: str) -> tuple[str, str]:
    """返回 (压缩后正文, 消息类型)。"""
    stripped = (text or "").strip()
    kind = classify_qq_content(stripped)
    if not stripped:
        return "", kind
    if kind == "动画表情":
        if stripped in {"[[动画表情]]", "[动画表情]"}:
            return "[动图]", kind
        rest = stripped[len("[动画表情]"):].strip() if stripped.startswith("[动画表情]") else ""
        return (f"[动图] {rest}".strip() if rest else "[动图]"), kind
    if kind in {"图片", "图片+文本"}:
        return IMAGE_TAG.sub("[图片]", stripped), kind
    if kind == "表情":
        compressed = EXPRESSION_TAG.sub("[表情]", stripped)
        return compressed if compressed != stripped else "[表情]", kind
    if kind == "文件":
        match = FILE_TAG.match(stripped)
        if match:
            filename = match.group(1).strip()
            rest = match.group(2).strip()
            parts = ["[文件]"]
            if filename:
                parts.append(filename)
            if rest:
                parts.append(rest)
            return " ".join(parts), kind
        return "[文件]", kind
    return stripped, kind


def build_qq_events(
    messages: Iterable[C2CMessage],
    tz: datetime.tzinfo = DEFAULT_TZ,
) -> list[CompactEvent]:
    events: list[CompactEvent] = []
    for index, message in enumerate(messages):
        timestamp = datetime.datetime.fromtimestamp(message.msg_time, tz=tz)
        raw_body = message.display_text or ""
        if message.is_system:
            content = raw_body.strip()
            body = f"[系统] {content}".strip() if content else "[系统]"
            events.append(
                CompactEvent(
                    timestamp=timestamp,
                    sender="系统",
                    body=body,
                    platform="QQ",
                    raw_body=raw_body,
                    kind="system",
                    type_label="系统消息",
                    is_system=True,
                    source_order=index,
                )
            )
            continue

        sender = "我" if message.is_self else message.sender_name
        body, kind = compress_qq_content(raw_body)
        events.append(
            CompactEvent(
                timestamp=timestamp,
                sender=sender,
                body=body,
                platform="QQ",
                raw_body=raw_body,
                kind=kind,
                type_label=kind,
                is_system=False,
                source_order=index,
            )
        )
    return events
