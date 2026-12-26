# -*- coding: utf-8 -*-
"""QQ 与微信私聊记录合并导出服务。

模块边界：
- 平台读取复用 ``wechat.chat.service.ChatExportService`` 与
  ``qqnt.chat.service.QQChatService``，不重复实现解密与消息解析。
- 本模块只负责联系人解析调度、时间窗口校验、平台消息规范化、
  稳定排序与输出。
"""

from __future__ import annotations

import datetime
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from im_chatlog.compact import CompactOptions, process_events, write_compact
from im_chatlog.qqnt.chat.compact_adapter import classify_qq_content as _classify_qq_content
from im_chatlog.qqnt.chat.service import C2CMessage, QQChatService
from im_chatlog.qqnt.common.contact_resolver import QQContactResolver
from im_chatlog.qqnt.db import QQStore
from im_chatlog.wechat.chat.service import ChatExportService
from im_chatlog.wechat.common.time_utils import DEFAULT_TZ, format_timestamp, parse_date_boundary

from .compact_adapter import build_merged_events
from .exporter import write_merged_csv, write_merged_jsonl
from .models import MergedMessage

PLATFORM_ORDER = {"QQ": 0, "微信": 1}

WECHAT_MEDIA_PLACEHOLDERS = {
    "图片": "[图片]",
    "表情": "[表情]",
    "语音": "[语音]",
    "视频": "[视频]",
    "位置": "[位置]",
    "音视频通话": "[音视频通话]",
}

WECHAT_SYSTEM_TYPES = {"系统通知", "撤回通知", "拍一拍"}


@dataclass
class MergeExportResult:
    """合并导出结果摘要。"""

    messages: list[MergedMessage]
    output_file: Path
    contacts: dict[str, dict[str, Any] | None]
    window: dict[str, Any]
    platform_counts: dict[str, int]
    output_format: str = "csv"
    summary: dict[str, Any] | None = None
    summary_file: Path | None = None

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {
            "contacts": self.contacts,
            "window": self.window,
            "count": len(self.messages),
            "counts": self.platform_counts,
            "format": self.output_format,
            "output_file": str(self.output_file),
        }
        if self.summary is not None:
            data["summary"] = self.summary
            data["summary_file"] = str(self.summary_file) if self.summary_file is not None else None
        return data


def _normalize_qq_message(
    message: C2CMessage,
    peer_name: str,
    source_index: int,
    tz: datetime.tzinfo = DEFAULT_TZ,
) -> MergedMessage:
    _, time_str, *_ = format_timestamp(message.msg_time, tz=tz)
    content = message.display_text or ""

    if message.is_system:
        sender = "系统"
        is_self = False
        message_type = "系统消息"
    else:
        is_self = bool(message.is_self)
        sender = "我" if is_self else peer_name
        message_type = _classify_qq_content(content)

    return MergedMessage(
        timestamp=int(message.msg_time),
        time=time_str,
        platform="QQ",
        sender=sender,
        is_self=is_self,
        message_type=message_type,
        content=content,
        source_index=source_index,
    )


def _normalize_wechat_message(
    record: dict[str, Any],
    peer_name: str,
    source_index: int,
    tz: datetime.tzinfo = DEFAULT_TZ,
) -> MergedMessage:
    timestamp = int(record["timestamp"])
    _, time_str, *_ = format_timestamp(timestamp, tz=tz)
    type_label = record.get("type_label") or "其他"
    content = record.get("content") or ""
    placeholder = WECHAT_MEDIA_PLACEHOLDERS.get(type_label)
    if placeholder:
        content = placeholder

    if type_label in WECHAT_SYSTEM_TYPES:
        sender = "系统"
        is_self = False
    else:
        is_self = bool(record.get("is_sender"))
        sender = "我" if is_self else peer_name

    return MergedMessage(
        timestamp=timestamp,
        time=time_str,
        platform="微信",
        sender=sender,
        is_self=is_self,
        message_type=type_label,
        content=content,
        source_index=source_index,
    )


def _resolve_qq_target(resolver: QQContactResolver, query: str) -> tuple[int, str, str, str]:
    """解析 QQ 目标；纯数字 QQ 号找不到档案时按 uin 回退，歧义名称直接报错。"""
    q_str = query.strip()
    if q_str.isdigit():
        contact = resolver.get_by_uin(int(q_str))
        if contact is not None:
            return contact.uin, contact.display_name, contact.remark, contact.nick
        return int(q_str), q_str, "", ""

    candidates = resolver.search(q_str)
    if not candidates:
        raise ValueError(f"QQ 未找到匹配联系人: {query}")

    exact = [c for c in candidates if c.remark == q_str or c.nick == q_str]
    if len(exact) == 1:
        picked = exact[0]
    elif len(exact) > 1:
        candidates = exact
        picked = None
    elif len(candidates) == 1:
        picked = candidates[0]
    else:
        picked = None

    if picked is None:
        listing = "\n".join(
            f"  - QQ: {c.uin} | 备注: {c.remark} | 昵称: {c.nick}"
            for c in candidates[:10]
        )
        raise ValueError(
            f"QQ 找到多个匹配联系人 '{query}'，请使用 QQ 号或更精确的备注:\n{listing}"
        )
    return picked.uin, picked.display_name, picked.remark, picked.nick


def _safe_filename_part(value: str) -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\s]+', "_", value.strip())
    return cleaned.strip("._") or "chat"


class MergeExportService:
    """跨 QQ 与微信的私聊合并导出服务。"""

    def __init__(
        self,
        *,
        wechat_service: ChatExportService | None = None,
        qq_service: QQChatService | None = None,
        qq_resolver: QQContactResolver | None = None,
        wechat_db_dir: str | Path | None = None,
        tz: datetime.tzinfo = DEFAULT_TZ,
    ):
        self._wechat_service = wechat_service
        self._qq_service = qq_service
        self._qq_resolver = qq_resolver
        self._wechat_db_dir = wechat_db_dir
        self.tz = tz

    def _get_wechat_service(self) -> ChatExportService:
        if self._wechat_service is None:
            self._wechat_service = ChatExportService(db_dir=self._wechat_db_dir, tz=self.tz)
        return self._wechat_service

    def _get_qq_components(self) -> tuple[QQChatService, QQContactResolver]:
        if self._qq_service is None:
            store = QQStore.from_config()
            resolver = self._qq_resolver or QQContactResolver(store)
            self._qq_service = QQChatService(store, resolver, my_uin=store.uin)
            self._qq_resolver = resolver
        elif self._qq_resolver is None:
            self._qq_resolver = self._qq_service.contact_resolver
        return self._qq_service, self._qq_resolver

    def export(
        self,
        *,
        contact: str | None = None,
        qq_contact: str | None = None,
        wechat_contact: str | None = None,
        since: str | None = None,
        until: str | None = None,
        output: Path | str | None = None,
        fmt: str = "csv",
        session_minutes: int = 30,
        include_summary: bool = True,
    ) -> MergeExportResult:
        """合并导出指定联系人的 QQ 与微信聊记录。

        ``contact`` 同时作用于两个平台；``qq_contact`` 与 ``wechat_contact``
        分别覆盖对应平台。只指定其中一个平台时，仅导出该平台。
        时间范围为闭区间，支持精确到秒。
        """
        output_format = (fmt or "csv").strip().lower()
        if output_format not in {"csv", "jsonl", "compact"}:
            raise ValueError("输出格式只支持 csv、jsonl 或 compact")
        base_name = (contact or "").strip()
        qq_name = (qq_contact or "").strip() or base_name
        wechat_name = (wechat_contact or "").strip() or base_name
        if not qq_name and not wechat_name:
            raise ValueError("请通过 -c 指定共同联系人，或使用 --qq / --wechat 分别指定联系人")

        now = datetime.datetime.now(tz=self.tz)
        try:
            start_dt = (
                parse_date_boundary(since, is_end=False, default_year=now.year, tz=self.tz)
                if since
                else None
            )
            end_dt = (
                parse_date_boundary(until, is_end=True, default_year=now.year, tz=self.tz)
                if until
                else None
            )
        except ValueError as exc:
            raise ValueError(f"时间参数无效: {exc}") from exc
        if start_dt is not None and end_dt is not None and start_dt > end_dt:
            raise ValueError("起始时间不能晚于截止时间")

        start_ts = int(start_dt.timestamp()) if start_dt is not None else None
        end_ts = int(end_dt.timestamp()) if end_dt is not None else None

        merged: list[MergedMessage] = []
        contacts: dict[str, dict[str, Any] | None] = {"qq": None, "wechat": None}
        platform_counts = {"qq": 0, "wechat": 0}

        if qq_name:
            qq_service, qq_resolver = self._get_qq_components()
            target_uin, target_name, target_remark, target_nick = _resolve_qq_target(
                qq_resolver, qq_name
            )
            records = qq_service.get_messages(
                target_uin,
                since_ts=start_ts,
                until_ts=end_ts,
            )
            contacts["qq"] = {
                "uin": target_uin,
                "display_name": target_name,
                "remark": target_remark,
                "nick": target_nick,
            }
            for index, record in enumerate(records):
                merged.append(_normalize_qq_message(record, target_name, index, tz=self.tz))
            platform_counts["qq"] = len(records)

        if wechat_name:
            wechat_service = self._get_wechat_service()
            try:
                profile, records = wechat_service.fetch_messages(
                    contact=wechat_name,
                    since=start_dt.strftime("%Y-%m-%d %H:%M:%S") if start_dt else None,
                    until=end_dt.strftime("%Y-%m-%d %H:%M:%S") if end_dt else None,
                    reverse=False,
                )
            except ValueError as exc:
                raise ValueError(f"微信: {exc}") from exc
            if not profile.is_individual_contact:
                raise ValueError(f"微信: 目标不是私聊个人联系人: {wechat_name}")
            contacts["wechat"] = {
                "username": profile.username,
                "display_name": profile.display_name,
                "remark": profile.remark,
                "nick_name": profile.nick_name,
            }
            for index, record in enumerate(records):
                merged.append(
                    _normalize_wechat_message(record, profile.display_name, index, tz=self.tz)
                )
            platform_counts["wechat"] = len(records)

        merged.sort(key=lambda item: (item.timestamp, PLATFORM_ORDER[item.platform], item.source_index))

        if output:
            out_path = Path(output)
        else:
            label_source = (
                (contacts["qq"] or {}).get("display_name")
                or (contacts["wechat"] or {}).get("display_name")
                or qq_name
                or wechat_name
            )
            if start_dt and end_dt:
                range_tag = f"{start_dt:%Y%m%d%H%M%S}-{end_dt:%Y%m%d%H%M%S}"
            elif start_dt:
                range_tag = f"from-{start_dt:%Y%m%d%H%M%S}"
            elif end_dt:
                range_tag = f"to-{end_dt:%Y%m%d%H%M%S}"
            else:
                range_tag = "all"
            file_ext = "csv" if output_format in {"csv", "compact"} else "jsonl"
            filename = f"merged_{_safe_filename_part(label_source)}_{range_tag}.{file_ext}"
            out_path = Path.cwd() / filename

        summary = None
        summary_file = None
        if output_format == "compact":
            events = build_merged_events(merged, tz=self.tz)
            compact_result = process_events(
                events,
                CompactOptions(
                    session_minutes=session_minutes,
                    include_platform=True,
                    collapse_platform=True,
                    summary_title="合并对话",
                ),
            )
            written_path, summary_file = write_compact(
                compact_result,
                out_path,
                include_summary=include_summary,
            )
            summary = compact_result.summary
        elif output_format == "jsonl":
            written_path = write_merged_jsonl(merged, out_path)
        else:
            written_path = write_merged_csv(merged, out_path)
        window = {
            "since": start_dt.strftime("%Y-%m-%d %H:%M:%S") if start_dt else None,
            "until": end_dt.strftime("%Y-%m-%d %H:%M:%S") if end_dt else None,
            "since_ts": start_ts,
            "until_ts": end_ts,
        }
        return MergeExportResult(
            messages=merged,
            output_file=written_path,
            contacts=contacts,
            window=window,
            platform_counts=platform_counts,
            output_format=output_format,
            summary=summary,
            summary_file=summary_file,
        )
