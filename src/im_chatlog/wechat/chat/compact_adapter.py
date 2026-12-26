# -*- coding: utf-8 -*-
"""微信聊天记录到公共紧凑事件模型的适配层。

本模块只负责微信字段解析、媒体占位压缩与转发块解析。会话切分、相对时间、
引用压缩、摘要和文件写出统一交给 ``im_chatlog.compact``。
"""

from __future__ import annotations

import datetime
import re
from pathlib import Path
from typing import Any

import openpyxl

from im_chatlog.compact import (
    CompactEvent,
    CompactForward,
    CompactForwardChild,
    CompactOptions,
    CompactResult,
    process_events,
    write_compact,
)
from im_chatlog.wechat.common.time_utils import DEFAULT_TZ

MEDIA_TAG = {
    "动画表情": "[动图]",
    "表情": "[表情]",
    "图片消息": "[图片]",
    "图片": "[图片]",
    "语音消息": "[语音]",
    "语音": "[语音]",
    "视频消息": "[视频]",
    "视频": "[视频]",
    "链接消息": "[链接]",
    "名片消息": "[名片]",
    "位置消息": "[位置]",
    "位置": "[位置]",
    "音视频通话": "[音视频通话]",
}

INNER_MEDIA_TAG = {
    "动画表情": "[动图]",
    "图片": "[图片]",
    "语音消息": "[语音]",
    "视频": "[视频]",
}

SYSTEM_TYPES = {"系统消息", "系统通知", "撤回通知", "拍一拍"}

FORWARD_ENTRY = re.compile(
    r"^(\d+)\.\s*\[(.+?)\]\s+(\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(?::\d{2})?)\s+(\S+):\s?(.*)$",
    re.S,
)


def clean_text(value: Any) -> str:
    if value is None:
        return ""
    return str(value).replace("&#x20;", " ").replace("\u2005", " ").strip()


def _ensure_tz(value: datetime.datetime, tz: datetime.tzinfo) -> datetime.datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=tz)
    return value


def parse_ts(value: Any, tz: datetime.tzinfo = DEFAULT_TZ) -> datetime.datetime | None:
    if isinstance(value, datetime.datetime):
        return _ensure_tz(value, tz)
    text = clean_text(value)
    for fmt in ("%Y/%m/%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M"):
        try:
            return datetime.datetime.strptime(text, fmt).replace(tzinfo=tz)
        except ValueError:
            pass
    return None


def compress_wechat_content(mtype: str, content: str) -> tuple[str, str, bool]:
    """返回 (压缩后正文, 事件类别, 是否系统消息)。"""
    text = clean_text(content)
    if mtype in SYSTEM_TYPES:
        return (f"[系统] {text}".strip() if text else "[系统]"), "system", True
    if mtype in {"文本消息", "文本"}:
        return text, "text", False
    if mtype in {"文件消息", "文件"}:
        rest = re.sub(r"^\s*\[文件\]\s*", "", text)
        return ("[文件] " + rest if rest else "[文件]"), "file", False
    if mtype == "其他消息":
        return ("[消息]" if text == "[消息]" else f"[互动] {text}".strip()), "other", False
    tag = MEDIA_TAG.get(mtype)
    if tag:
        kind = "sticker" if mtype in {"动画表情", "表情"} else "media"
        return tag, kind, False
    if mtype == "引用回复":
        return text, "quote", False
    return text, "text", False


def parse_forward_block(
    content: str,
    tz: datetime.tzinfo = DEFAULT_TZ,
) -> list[tuple[int, str, datetime.datetime | None, str, str]]:
    text = clean_text(content)
    lines = text.split("\n")
    entries: list[list[Any]] = []
    current: list[Any] | None = None
    for line in lines:
        match = FORWARD_ENTRY.match(line)
        if match:
            if current:
                entries.append(current)
            index_str, tag, ts_str, sender, rest = match.groups()
            current = [int(index_str), tag, parse_ts(ts_str, tz), sender, rest]
        elif current:
            current[4] += "\n" + line
    if current:
        entries.append(current)

    result = []
    for index, tag, ts, sender, body in entries:
        body = body.strip()
        if tag in {"聊天记录", "合并转发的聊天记录"}:
            compressed = "[转发]"
        elif tag == "微信转账":
            compressed = "[转账]"
        elif tag in INNER_MEDIA_TAG:
            compressed = INNER_MEDIA_TAG[tag]
        elif tag == "文件":
            rest = re.sub(r"^\s*\[文件\]\s*", "", body)
            compressed = "[文件] " + rest if rest else "[文件]"
        elif tag == "链接":
            compressed = "[链接]"
        else:
            compressed = body if body else f"[{tag}]"
        result.append((index, tag, ts, sender, compressed))
    return result


def _build_event(
    *,
    ts: datetime.datetime,
    sender: str,
    mtype: str,
    raw_body: str,
    source_order: int,
    tz: datetime.tzinfo,
) -> CompactEvent:
    platform = "微信"
    if mtype == "聊天记录合并转发" or "聊天记录详情" in raw_body:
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
                for _index, tag, sub_ts, sub_sender, sub_body in children
            )
            return CompactEvent(
                timestamp=ts,
                sender=sender,
                body="",
                platform=platform,
                raw_body=raw_body,
                kind="forward",
                type_label=mtype,
                source_order=source_order,
                forward=CompactForward(children=forward_children),
            )

    body, kind, is_system = compress_wechat_content(mtype, raw_body)
    return CompactEvent(
        timestamp=ts,
        sender=sender,
        body=body,
        platform=platform,
        raw_body=raw_body,
        kind=kind,
        type_label=mtype,
        is_system=is_system,
        source_order=source_order,
    )


def build_events_from_records(
    records: list[dict[str, Any]],
    tz: datetime.tzinfo = DEFAULT_TZ,
) -> list[CompactEvent]:
    """从 ``ChatExportService`` 的 records 列表构建事件流。"""
    events: list[CompactEvent] = []
    for record in records:
        ts = record.get("datetime")
        if isinstance(ts, datetime.datetime):
            ts = _ensure_tz(ts, tz)
        else:
            ts = parse_ts(record.get("time_str"), tz)
        if ts is None:
            continue
        sender = clean_text(record.get("sender_name", ""))
        mtype = clean_text(record.get("type_label", "文本消息"))
        raw_body = clean_text(record.get("content", ""))
        events.append(
            _build_event(
                ts=ts,
                sender=sender,
                mtype=mtype,
                raw_body=raw_body,
                source_order=len(events),
                tz=tz,
            )
        )
    return events


def build_events_from_xlsx(
    xlsx_path: Path,
    tz: datetime.tzinfo = DEFAULT_TZ,
) -> list[CompactEvent]:
    """从既有聊天记录 xlsx 构建事件流。"""
    workbook = openpyxl.load_workbook(xlsx_path, read_only=True, data_only=True)
    try:
        worksheet = workbook.active
        rows = worksheet.iter_rows(values_only=True)
        header = next(rows, None)
        if not header:
            return []
        col_map = {name: index for index, name in enumerate(header) if name}
        events: list[CompactEvent] = []
        for row in rows:
            ts_value = row[col_map.get("时间", col_map.get("日期", 0))]
            ts = parse_ts(ts_value, tz)
            if ts is None:
                continue
            sender = clean_text(row[col_map.get("发送人", col_map.get("发送者", 0))])
            mtype = clean_text(
                row[col_map.get("类型", col_map.get("消息类型", 0))] or "文本消息"
            )
            raw_body = clean_text(row[col_map.get("内容", col_map.get("消息内容", 0))])
            events.append(
                _build_event(
                    ts=ts,
                    sender=sender,
                    mtype=mtype,
                    raw_body=raw_body,
                    source_order=len(events),
                    tz=tz,
                )
            )
        return events
    finally:
        workbook.close()


def export_compact_records(
    records: list[dict[str, Any]],
    out_csv_path: Path | str,
    session_minutes: int = 30,
    *,
    include_summary: bool = True,
) -> tuple[Path, Path | None, CompactResult]:
    events = build_events_from_records(records)
    result = process_events(
        events,
        CompactOptions(session_minutes=session_minutes, summary_title="微信对话"),
    )
    csv_path, summary_path = write_compact(
        result,
        out_csv_path,
        include_summary=include_summary,
    )
    return csv_path, summary_path, result


def export_compact_xlsx(
    xlsx_path: Path | str,
    out_csv_path: Path | str | None = None,
    session_minutes: int = 30,
    *,
    include_summary: bool = True,
) -> tuple[Path, Path | None, CompactResult]:
    source = Path(xlsx_path)
    target = (
        Path(out_csv_path)
        if out_csv_path is not None
        else source.with_name(source.stem + "_preprocessed.csv")
    )
    events = build_events_from_xlsx(source)
    result = process_events(
        events,
        CompactOptions(session_minutes=session_minutes, summary_title="微信对话"),
    )
    csv_path, summary_path = write_compact(
        result,
        target,
        include_summary=include_summary,
    )
    return csv_path, summary_path, result
