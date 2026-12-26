# -*- coding: utf-8 -*-
"""QQ NT 聊天记录导出器

支持导出为多种结构化格式：
1. compact (公共紧凑 CSV，含会话分片与相对时间，并生成摘要文本)
2. plain (保留旧版逐行绝对时间纯文本)
3. jsonl (机器解析与归档)
4. csv (表格化统计分析)
"""

import csv
import json
from pathlib import Path
from typing import List

from im_chatlog.compact import CompactOptions, CompactResult, process_events, write_compact

from .compact_adapter import build_qq_events
from .service import C2CMessage


class QQChatExporter:
    """聊天记录导出器"""

    @staticmethod
    def export_compact(
        messages: List[C2CMessage],
        output_path: Path,
        session_minutes: int = 30,
        include_summary: bool = True,
    ) -> tuple[Path, Path | None, CompactResult]:
        """导出为公共紧凑 CSV，并生成会话摘要文本。"""
        events = build_qq_events(messages)
        result = process_events(
            events,
            CompactOptions(session_minutes=session_minutes, summary_title="QQ 对话"),
        )
        csv_path, summary_path = write_compact(
            result,
            output_path,
            include_summary=include_summary,
        )
        return csv_path, summary_path, result

    @staticmethod
    def export_plain(messages: List[C2CMessage], output_path: Path) -> Path:
        """导出旧版逐行纯文本格式。"""
        output_path = Path(output_path).resolve()
        output_path.parent.mkdir(parents=True, exist_ok=True)

        with open(output_path, "w", encoding="utf-8") as f:
            for msg in messages:
                f.write(f"[{msg.time_str}] {msg.sender_name}: {msg.display_text}\n")
        return output_path

    @staticmethod
    def export_jsonl(messages: List[C2CMessage], output_path: Path) -> Path:
        """导出为 JSONL 格式"""
        output_path = Path(output_path).resolve()
        output_path.parent.mkdir(parents=True, exist_ok=True)

        with open(output_path, "w", encoding="utf-8") as f:
            for msg in messages:
                item = {
                    "msg_id": msg.msg_id,
                    "time": msg.time_str,
                    "timestamp": msg.msg_time,
                    "peer_uin": msg.peer_uin,
                    "sender_uin": msg.sender_uin,
                    "is_self": msg.is_self,
                    "sender_name": msg.sender_name,
                    "msg_type": msg.msg_type,
                    "display_text": msg.display_text,
                    "text_only": msg.text_only,
                    "char_count": msg.char_count,
                }
                f.write(json.dumps(item, ensure_ascii=False) + "\n")
        return output_path

    @staticmethod
    def export_csv(messages: List[C2CMessage], output_path: Path) -> Path:
        """导出为 CSV 格式"""
        output_path = Path(output_path).resolve()
        output_path.parent.mkdir(parents=True, exist_ok=True)

        fieldnames = [
            "msg_id",
            "time",
            "sender",
            "is_self",
            "text",
            "char_count",
            "msg_type",
        ]
        with open(output_path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, fieldnames=fieldnames)
            writer.writeheader()
            for msg in messages:
                writer.writerow({
                    "msg_id": msg.msg_id,
                    "time": msg.time_str,
                    "sender": msg.sender_name,
                    "is_self": 1 if msg.is_self else 0,
                    "text": msg.display_text,
                    "char_count": msg.char_count,
                    "msg_type": msg.msg_type,
                })
        return output_path
