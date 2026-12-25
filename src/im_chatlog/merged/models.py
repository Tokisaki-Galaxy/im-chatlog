# -*- coding: utf-8 -*-
"""合并导出使用的平台无关消息模型。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MergedMessage:
    """规范化后的单条聊天消息。

    ``timestamp`` 为 Unix 秒级时间戳，``time`` 为 Asia/Shanghai 时区下
    格式化后的时间字符串，二者保持一致。``source_index`` 仅用于同秒
    消息的稳定排序，不进入最终输出。
    """

    timestamp: int
    time: str
    platform: str
    sender: str
    is_self: bool
    message_type: str
    content: str
    source_index: int = 0
