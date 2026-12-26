# -*- coding: utf-8 -*-
"""引用消息解析与 token 压缩。"""

from __future__ import annotations

import re
from dataclasses import replace

from .models import CompactEvent

QUOTE_PATTERN = re.compile(r"\(引用\s*([^:]+?):\s*(.*?)\)\s*$", re.S)


def resolve_quotes(events: list[CompactEvent]) -> tuple[list[CompactEvent], dict[str, int]]:
    """压缩正文尾部的引用片段。

    优先匹配历史消息的完整原文，压缩为 ``[原文: ...]``；找不到精确原文时
    匹配最近一条不同发送者的消息，压缩为 ``[疑似原文: ...]``；仍找不到时
    压缩为 ``[回复]``。转发块不参与引用历史。
    """
    history: list[CompactEvent] = []
    stats = {"quote_exact": 0, "quote_like": 0, "quote_none": 0}
    resolved: list[CompactEvent] = []

    for event in events:
        if event.forward is not None:
            resolved.append(event)
            continue

        body = event.body
        match = QUOTE_PATTERN.search(body)
        if not match:
            history.append(event)
            resolved.append(event)
            continue

        quoted_text = match.group(2).strip()
        original: CompactEvent | None = None

        if quoted_text:
            for candidate in reversed(history):
                if candidate.raw_body == quoted_text:
                    original = candidate
                    stats["quote_exact"] += 1
                    break

        if original is None:
            for candidate in reversed(history):
                if candidate.sender != event.sender:
                    original = candidate
                    stats["quote_like"] += 1
                    break

        prefix = body[: match.start()].rstrip()
        if original is not None:
            is_exact = bool(quoted_text and original.raw_body == quoted_text)
            tag = "原文" if is_exact else "疑似原文"
            new_body = f"{prefix} [{tag}: {original.body}]".strip()
        else:
            new_body = f"{prefix} [回复]".strip()
            stats["quote_none"] += 1

        resolved.append(replace(event, body=new_body))

    return resolved, stats
