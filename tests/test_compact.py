# -*- coding: utf-8 -*-
from __future__ import annotations

import csv
import datetime

import pytest

from im_chatlog.compact import (
    CompactEvent,
    CompactForward,
    CompactForwardChild,
    CompactOptions,
    default_summary_path,
    generate_summary_text,
    process_events,
    write_compact,
)
from im_chatlog.wechat.common.time_utils import DEFAULT_TZ


def ts(hour: int, minute: int = 0, second: int = 0, day: int = 23) -> datetime.datetime:
    return datetime.datetime(2026, 12, day, hour, minute, second, tzinfo=DEFAULT_TZ)


def event(when, sender: str, body: str, **kwargs) -> CompactEvent:
    return CompactEvent(timestamp=when, sender=sender, body=body, **kwargs)


def test_empty_events():
    result = process_events([])
    assert result.header == ["会话ID", "日期", "时刻", "发送者", "消息内容"]
    assert result.rows == []
    assert result.summary["rows"] == 0
    assert result.summary["sessions"] == 0
    assert result.summary["range"] is None
    assert "时间范围" not in result.summary_text
    assert result.summary_text.startswith("==== 对话 LLM 紧凑预处理统计摘要 ====")


def test_session_split_boundary_relative_time_and_date_reset():
    events = [
        event(ts(9, 0, 0), "Alice", "a"),
        event(ts(9, 30, 0), "Alice", "boundary"),
        event(ts(10, 0, 1), "Alice", "new"),
    ]
    result = process_events(events)
    assert result.rows == [
        ["1", "2026/12/23", "09:00:00", "Alice", "a"],
        ["1", "", "+1800s", "Alice", "boundary"],
        ["2", "2026/12/23", "10:00:01", "Alice", "new"],
    ]
    assert result.summary["sessions"] == 2
    assert result.summary["main_senders"] == {"Alice": 3}


def test_relative_time_uses_second_precision():
    events = [
        event(ts(9, 0, 0), "Alice", "a"),
        event(ts(9, 0, 0), "Alice", "same second"),
        event(ts(9, 0, 7), "Alice", "seven seconds"),
        event(ts(9, 1, 5), "Alice", "fifty eight seconds"),
        event(ts(9, 2, 10), "Alice", "sixty five seconds"),
    ]
    result = process_events(events)
    assert [row[2] for row in result.rows] == [
        "09:00:00", "+0s", "+7s", "+58s", "+65s",
    ]


def test_cross_day_date_column_changes_within_session():
    events = [
        event(ts(23, 50, 0, day=23), "Alice", "late"),
        event(ts(0, 10, 0, day=24), "Alice", "early"),
    ]
    result = process_events(events)
    assert result.rows[0][:3] == ["1", "2026/12/23", "23:50:00"]
    assert result.rows[1][:3] == ["1", "2026/12/24", "+1200s"]


def test_stable_sort_and_timezone_aware_validation():
    from zoneinfo import ZoneInfo

    utc = ZoneInfo("UTC")
    events = [
        event(ts(10, 0, 0), "A", "second", source_order=1),
        event(ts(10, 0, 0), "A", "first", source_order=0),
        event(datetime.datetime(2026, 12, 23, 0, 59, tzinfo=utc), "A", "earlier"),
    ]
    result = process_events(events)
    assert [row[-1] for row in result.rows] == ["earlier", "first", "second"]

    with pytest.raises(ValueError, match="时区"):
        process_events([event(datetime.datetime(2026, 12, 23, 9, 0), "A", "x")])
    with pytest.raises(ValueError, match="发送者"):
        process_events([event(ts(9, 0), "", "x")])


def test_invalid_options_rejected():
    with pytest.raises(ValueError, match="大于 0"):
        process_events([], CompactOptions(session_minutes=0))
    with pytest.raises(ValueError, match="正整数"):
        process_events([], CompactOptions(session_minutes=True))
    with pytest.raises(ValueError, match="Token"):
        process_events([], CompactOptions(chars_per_token=0))
    with pytest.raises(ValueError, match="Token"):
        process_events([], CompactOptions(chars_per_token="1.6"))  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="Token"):
        process_events([], CompactOptions(chars_per_token=float("nan")))


def test_invalid_forward_children_rejected():
    base = ts(9, 0)
    with pytest.raises(ValueError, match="子消息"):
        process_events(
            [event(base, "我", "", forward=CompactForward(children=()))]
        )
    with pytest.raises(ValueError, match="时间无效"):
        process_events([
            event(
                base,
                "我",
                "",
                forward=CompactForward(
                    children=(
                        CompactForwardChild(
                            sender="Alice",
                            body="x",
                            timestamp="2026-12-23 09:00",  # type: ignore[arg-type]
                        ),
                    )
                ),
            )
        ])
    with pytest.raises(ValueError, match="时区"):
        process_events([
            event(
                base,
                "我",
                "",
                forward=CompactForward(
                    children=(
                        CompactForwardChild(
                            sender="Alice",
                            body="x",
                            timestamp=datetime.datetime(2026, 12, 23, 9, 0),
                        ),
                    )
                ),
            )
        ])


def test_resolve_quotes_can_be_disabled():
    events = [
        event(ts(9, 0), "Alice", "hello", raw_body="hello"),
        event(ts(9, 1), "我", "reply (引用 Alice: hello)", raw_body="hello"),
    ]
    result = process_events(events, CompactOptions(resolve_quotes=False))
    assert result.rows[1][-1] == "reply (引用 Alice: hello)"
    assert result.summary["quote"] == {"exact": 0, "like": 0, "none": 0}


def test_quote_resolution_exact_like_and_none():
    events = [
        event(ts(9, 0), "Alice", "hello", raw_body="hello"),
        event(ts(9, 1), "我", "ok", raw_body="ok"),
        event(ts(9, 2), "我", "reply (引用 Alice: hello)", raw_body="reply (引用 Alice: hello)"),
        event(ts(9, 3), "Alice", "hmm (引用 我: missing)", raw_body="hmm (引用 我: missing)"),
        event(ts(9, 4), "Alice", "again (引用 我: missing)", raw_body="again (引用 我: missing)"),
    ]
    result = process_events(events)
    bodies = [row[-1] for row in result.rows]
    assert bodies == [
        "hello",
        "ok",
        "reply [原文: hello]",
        "hmm [疑似原文: ok]",
        "again [疑似原文: ok]",
    ]
    assert result.summary["quote"] == {"exact": 1, "like": 2, "none": 0}
    assert result.summary["stats"]["quote_exact"] == 1
    assert result.summary["stats"]["quote_like"] == 2
    assert result.summary["stats"]["quote_none"] == 0

    none_result = process_events([event(ts(9, 0), "Alice", "x (引用 Bob: missing)")])
    assert none_result.rows[0][-1] == "x [回复]"
    assert none_result.summary["quote"] == {"exact": 0, "like": 0, "none": 1}


def test_forward_children_ids_and_timestamp_fallback():
    forward = CompactForward(
        children=(
            CompactForwardChild(sender="Alice", body="part1", timestamp=None, platform="微信"),
            CompactForwardChild(sender="Bob", body="part2", timestamp=ts(9, 0, 5), platform="微信"),
            CompactForwardChild(sender="Alice", body="part3", timestamp=ts(9, 35, 0), platform="微信"),
        )
    )
    events = [
        event(
            ts(9, 0, 0),
            "我",
            "",
            platform="微信",
            kind="forward",
            type_label="聊天记录合并转发",
            forward=forward,
        ),
        event(ts(9, 20, 0), "Alice", "main", platform="微信"),
    ]
    result = process_events(events)
    assert [row[0] for row in result.rows] == ["1.1", "1.1", "1.2", "1"]
    assert result.rows[0] == ["1.1", "2026/12/23", "09:00:00", "Alice", "part1"]
    assert result.rows[1][2] == "+5s"
    assert result.rows[2][2] == "+2095s"
    assert result.rows[3] == ["1", "2026/12/23", "+1200s", "Alice", "main"]
    assert result.summary["stats"]["fwd_blocks"] == 1
    assert result.summary["stats"]["fwd_sub"] == 3
    assert result.summary["sub_senders"] == {"Alice": 2, "Bob": 1}
    assert result.summary["rows"] == 4


def test_forward_block_excluded_from_quote_history():
    forward = CompactForward(
        children=(CompactForwardChild(sender="Alice", body="inner", timestamp=ts(9, 0, 1)),)
    )
    events = [
        event(ts(9, 0), "我", "", forward=forward, kind="forward", platform="微信"),
        event(ts(9, 1), "我", "reply (引用 Alice: inner)", raw_body="inner", platform="微信"),
    ]
    result = process_events(events)
    assert result.rows[-1][-1] == "reply [回复]"
    assert result.summary["quote"]["none"] == 1


def test_platform_column_collapse_and_session_reset():
    events = [
        event(ts(9, 0), "Alice", "q1", platform="QQ"),
        event(ts(9, 1), "Alice", "q2", platform="QQ"),
        event(ts(9, 2), "我", "w1", platform="微信"),
        event(ts(9, 3), "我", "w2", platform="微信"),
        event(ts(9, 40), "Alice", "q3", platform="QQ"),
        event(ts(9, 41), "Alice", "q4", platform="QQ"),
        event(ts(10, 20), "Alice", "q5", platform="QQ"),
    ]
    result = process_events(events, CompactOptions(include_platform=True))
    assert result.header == ["会话ID", "日期", "时刻", "平台", "发送者", "消息内容"]
    assert [row[3] for row in result.rows] == ["QQ", "", "微信", "", "QQ", "", "QQ"]
    assert [row[0] for row in result.rows] == ["1", "1", "1", "1", "2", "2", "3"]
    assert result.summary["platforms"] == {"QQ": 5, "微信": 2}

    expanded = process_events(
        events,
        CompactOptions(include_platform=True, collapse_platform=False),
    )
    assert [row[3] for row in expanded.rows] == ["QQ", "QQ", "微信", "微信", "QQ", "QQ", "QQ"]

    single = process_events(events, CompactOptions(include_platform=False))
    assert single.header == ["会话ID", "日期", "时刻", "发送者", "消息内容"]
    assert all(len(row) == 5 for row in single.rows)


def test_summary_text_platform_section_and_custom_chars_per_token():
    events = [
        event(ts(9, 0), "Alice", "abcd", platform="QQ"),
        event(ts(9, 1), "我", "1234", platform="微信"),
    ]
    result = process_events(
        events,
        CompactOptions(
            include_platform=True,
            summary_title="合并对话",
            chars_per_token=2,
        ),
    )
    assert result.summary_text.startswith("==== 合并对话 LLM 紧凑预处理统计摘要 ====")
    assert "---- 平台分布 ----" in result.summary_text
    assert "QQ: 1 条 (50.0%)" in result.summary_text
    assert "微信: 1 条 (50.0%)" in result.summary_text
    assert "按 2 字符/Token 折算" in result.summary_text
    assert result.summary["body_chars"] == 8
    assert result.summary["table_chars"] > result.summary["body_chars"]
    assert result.summary["token_estimate"]["raw"] == 4
    assert result.summary["token_estimate"]["body"] == 4
    assert result.summary["token_estimate"]["table"] == (
        result.summary["table_chars"] // 2
    )
    assert result.summary["token_estimate"]["chars_per_token"] == 2
    assert "完整表格:" in result.summary_text
    assert "---- 格式约定 ----" in result.summary_text


def test_write_compact_files_and_summary_path(tmp_path):
    result = process_events([event(ts(9, 0), "Alice", "hello")])
    csv_path = tmp_path / "chat_preprocessed.csv"
    written_csv, written_summary = write_compact(result, csv_path)
    assert written_csv == csv_path.resolve()
    assert written_summary == (tmp_path / "chat_summary.txt").resolve()
    assert default_summary_path(csv_path).name == "chat_summary.txt"
    assert written_summary.read_text(encoding="utf-8").startswith("==== 对话 LLM")

    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        serialized = handle.read()
    rows = list(csv.reader(serialized.splitlines()))
    assert rows == [result.header, *result.rows]
    assert result.summary["table_chars"] == len(serialized)

    no_summary = tmp_path / "plain.csv"
    _, summary_path = write_compact(result, no_summary, include_summary=False)
    assert summary_path is None
    assert not (tmp_path / "plain_summary.txt").exists()


def test_generate_summary_text_can_be_called_directly():
    summary = {
        "rows": 1,
        "sessions": 1,
        "main_senders": {"Alice": 1},
        "sub_senders": {},
        "types": {"文本": 1},
        "platforms": {"QQ": 1},
        "quote": {"exact": 0, "like": 0, "none": 0},
        "stats": {"fwd_blocks": 0, "fwd_sub": 0},
        "raw_chars": 5,
        "body_chars": 4,
        "table_chars": 40,
        "range": ["2026-12-23 09:00", "2026-12-23 09:00"],
        "token_estimate": {
            "raw": 3, "body": 2, "table": 25, "chars_per_token": 1.6,
        },
    }
    text = generate_summary_text(summary, title="QQ 对话")
    assert text.startswith("==== QQ 对话 LLM 紧凑预处理统计摘要 ====")
    assert "---- 平台分布 ----" not in text
    assert "原始正文: 5 字符 (~3 Token)" in text
    assert "紧凑正文: 4 字符 (~2 Token)" in text
    assert "完整表格: 40 字符 (~25 Token)" in text
    assert "估算节省 Token" not in text
