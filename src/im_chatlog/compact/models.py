# -*- coding: utf-8 -*-
"""平台无关的紧凑聊天记录数据模型。"""

from __future__ import annotations

import datetime
import math
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class CompactForwardChild:
    """合并转发块内的单条子消息。"""

    sender: str
    body: str
    timestamp: datetime.datetime | None = None
    raw_body: str | None = None
    type_label: str = ""
    platform: str = ""


@dataclass(frozen=True)
class CompactForward:
    """合并转发块，子消息共享外层消息的时间与发送者上下文。"""

    children: tuple[CompactForwardChild, ...] = ()


@dataclass(frozen=True)
class CompactEvent:
    """平台无关的规范化消息事件。

    ``timestamp`` 必须带时区；``raw_body`` 用于统计原始字符数，未提供时
    回退到 ``body``。``source_order`` 用于同一时刻消息的稳定排序。
    ``forward`` 非空时表示合并转发块，自身不直接输出行。
    """

    timestamp: datetime.datetime
    sender: str
    body: str
    platform: str = ""
    raw_body: str | None = None
    kind: str = "text"
    type_label: str = ""
    is_system: bool = False
    source_order: int = 0
    forward: CompactForward | None = None


@dataclass(frozen=True)
class CompactOptions:
    """紧凑化管线配置。"""

    session_minutes: int = 30
    include_platform: bool = False
    collapse_platform: bool = True
    resolve_quotes: bool = True
    summary_title: str = "对话"
    chars_per_token: float = 1.6

    def validate(self) -> None:
        if isinstance(self.session_minutes, bool) or not isinstance(self.session_minutes, int):
            raise ValueError("会话切分间隔必须是正整数分钟")
        if self.session_minutes <= 0:
            raise ValueError("会话切分间隔必须大于 0 分钟")
        if isinstance(self.chars_per_token, bool) or not isinstance(
            self.chars_per_token, (int, float)
        ):
            raise ValueError("每 Token 字符数必须是正数")
        if not math.isfinite(self.chars_per_token) or self.chars_per_token <= 0:
            raise ValueError("每 Token 字符数必须大于 0")


@dataclass
class CompactResult:
    """公共层输出的紧凑表格与摘要。"""

    header: list[str]
    rows: list[list[str]]
    summary: dict[str, Any]
    summary_text: str
    options: CompactOptions = field(default_factory=CompactOptions)
