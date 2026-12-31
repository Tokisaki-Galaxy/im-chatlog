# -*- coding: utf-8 -*-
"""事件到紧凑表格行的渲染与会话统计。"""

from __future__ import annotations

import collections
import csv
import datetime
import io
from typing import Any

from .models import CompactEvent, CompactOptions, CompactResult
from .sessions import (
    format_clock,
    format_date,
    format_relative_time,
    is_new_session,
)
from .summary import generate_summary_text


def _next_platform_column(
    platform: str,
    *,
    collapse: bool,
    previous: str | None,
) -> tuple[str, str]:
    if not collapse or platform != previous:
        return platform, platform
    return "", platform


def render_events(
    events: list[CompactEvent],
    options: CompactOptions,
    quote_stats: dict[str, int],
) -> CompactResult:
    gap = datetime.timedelta(minutes=options.session_minutes)
    header = ["会话ID", "日期", "时刻"]
    if options.include_platform:
        header.append("平台")
    header.extend(["发送者", "消息内容"])

    rows: list[list[str]] = []
    cur_session_id = 0
    last_main_ts: datetime.datetime | None = None
    last_main_date: str | None = None
    current_session_rows = 0
    last_emitted_platform: str | None = None

    main_sender_counts: collections.Counter[str] = collections.Counter()
    sub_sender_counts: collections.Counter[str] = collections.Counter()
    type_counts: collections.Counter[str] = collections.Counter()
    platform_counts: collections.Counter[str] = collections.Counter()
    raw_chars = 0
    body_chars = 0
    all_times: list[datetime.datetime] = []
    forward_blocks = 0
    forward_children = 0

    def append_row(
        session_id: str,
        *,
        date_col: str,
        time_col: str,
        platform: str,
        sender: str,
        body: str,
    ) -> None:
        nonlocal last_emitted_platform, body_chars
        columns = [session_id, date_col, time_col]
        if options.include_platform:
            platform_col, last_emitted_platform = _next_platform_column(
                platform,
                collapse=options.collapse_platform,
                previous=last_emitted_platform,
            )
            columns.append(platform_col)
        columns.extend([sender, body])
        rows.append(columns)
        body_chars += len(body)
        platform_counts[platform] += 1

    for event in events:
        if event.forward is None:
            ts = event.timestamp
            sender = event.sender
            body = event.body
            platform = event.platform
            all_times.append(ts)
            main_sender_counts[sender] += 1
            type_counts[event.type_label or event.kind] += 1
            raw_body = event.raw_body if event.raw_body is not None else body
            raw_chars += len(raw_body)

            if is_new_session(last_main_ts, ts, gap):
                cur_session_id += 1
                current_session_rows = 0
                last_main_date = None
                last_emitted_platform = None

            current_date = format_date(ts)
            date_col = current_date if current_date != last_main_date else ""
            last_main_date = current_date

            if current_session_rows == 0:
                time_col = format_clock(ts)
            else:
                time_col = format_relative_time(last_main_ts, ts)

            current_session_rows += 1
            last_main_ts = ts
            append_row(
                str(cur_session_id),
                date_col=date_col,
                time_col=time_col,
                platform=platform,
                sender=sender,
                body=body,
            )
            continue

        forward_blocks += 1
        outer_ts = event.timestamp
        all_times.append(outer_ts)
        if is_new_session(last_main_ts, outer_ts, gap):
            cur_session_id += 1
            current_session_rows = 0
            last_main_date = None
            last_emitted_platform = None
        last_main_ts = outer_ts

        sub_session_index = 0
        last_sub_ts: datetime.datetime | None = None
        last_sub_date: str | None = None

        for child in event.forward.children:
            forward_children += 1
            sub_sender_counts[child.sender] += 1
            raw_body = child.raw_body if child.raw_body is not None else child.body
            raw_chars += len(raw_body)
            effective_ts = child.timestamp or outer_ts
            all_times.append(effective_ts)

            if is_new_session(last_sub_ts, effective_ts, gap):
                sub_session_index += 1
                last_sub_date = None
                last_emitted_platform = None

            session_id = f"{cur_session_id}.{sub_session_index}"
            current_date = format_date(effective_ts)
            date_col = current_date if current_date != last_sub_date else ""
            last_sub_date = current_date

            if last_sub_ts is None:
                time_col = format_clock(effective_ts)
            else:
                time_col = format_relative_time(last_sub_ts, effective_ts)

            current_session_rows += 1
            last_sub_ts = effective_ts
            append_row(
                session_id,
                date_col=date_col,
                time_col=time_col,
                platform=child.platform or event.platform,
                sender=child.sender,
                body=child.body,
            )

    table_buffer = io.StringIO(newline="")
    table_writer = csv.writer(table_buffer)
    table_writer.writerow(header)
    table_writer.writerows(rows)
    table_chars = len(table_buffer.getvalue())

    def estimate_tokens(chars: int) -> int:
        return 0 if chars == 0 else max(1, int(chars / options.chars_per_token))

    raw_tokens = estimate_tokens(raw_chars)
    body_tokens = estimate_tokens(body_chars)
    table_tokens = estimate_tokens(table_chars)

    stats = {
        "quote_exact": quote_stats.get("quote_exact", 0),
        "quote_like": quote_stats.get("quote_like", 0),
        "quote_none": quote_stats.get("quote_none", 0),
        "fwd_blocks": forward_blocks,
        "fwd_sub": forward_children,
    }
    summary: dict[str, Any] = {
        "rows": len(rows),
        "sessions": cur_session_id,
        "main_senders": dict(main_sender_counts.most_common()),
        "sub_senders": dict(sub_sender_counts.most_common()),
        "types": dict(type_counts.most_common()),
        "platforms": dict(platform_counts.most_common()),
        "quote": {
            "exact": stats["quote_exact"],
            "like": stats["quote_like"],
            "none": stats["quote_none"],
        },
        "stats": stats,
        "raw_chars": raw_chars,
        "body_chars": body_chars,
        "table_chars": table_chars,
        "range": (
            [
                min(all_times).strftime("%Y-%m-%d %H:%M"),
                max(all_times).strftime("%Y-%m-%d %H:%M"),
            ]
            if all_times
            else None
        ),
        "token_estimate": {
            "raw": raw_tokens,
            "body": body_tokens,
            "table": table_tokens,
            "chars_per_token": options.chars_per_token,
        },
    }
    summary_text = generate_summary_text(
        summary,
        title=options.summary_title,
        show_platforms=options.include_platform,
    )
    return CompactResult(
        header=header,
        rows=rows,
        summary=summary,
        summary_text=summary_text,
        options=options,
    )
