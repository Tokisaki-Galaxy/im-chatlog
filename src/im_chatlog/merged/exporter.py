# -*- coding: utf-8 -*-
"""合并聊天记录 CSV 导出器。"""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Iterable

from .models import MergedMessage

CSV_FIELDS = ["序号", "时间", "平台", "发送者", "是否本人", "消息类型", "消息内容"]


def write_merged_csv(messages: Iterable[MergedMessage], output_path: Path | str) -> Path:
    """按统一列写出带 UTF-8 BOM 的 CSV，便于 Excel 直接打开。"""
    path = Path(output_path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=CSV_FIELDS)
        writer.writeheader()
        for index, message in enumerate(messages, start=1):
            writer.writerow({
                "序号": index,
                "时间": message.time,
                "平台": message.platform,
                "发送者": message.sender,
                "是否本人": "是" if message.is_self else "否",
                "消息类型": message.message_type,
                "消息内容": message.content,
            })
    return path


def write_merged_jsonl(messages: Iterable[MergedMessage], output_path: Path | str) -> Path:
    """按行写出平台无关的 JSONL，便于程序继续处理。"""
    path = Path(output_path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)

    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for index, message in enumerate(messages, start=1):
            row = {
                "index": index,
                "time": message.time,
                "timestamp": message.timestamp,
                "platform": message.platform,
                "sender": message.sender,
                "is_self": message.is_self,
                "message_type": message.message_type,
                "content": message.content,
            }
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")
    return path
