# -*- coding: utf-8 -*-
from __future__ import annotations

import csv
import datetime
import json
import sys
from pathlib import Path

import pytest

from im_chatlog.config import Config
from im_chatlog.db.layout import QQNT_LAYOUT
from im_chatlog.qqnt.chat.compact_adapter import compress_qq_content
from im_chatlog.qqnt.chat.excel_writer import QQChatExporter
from im_chatlog.qqnt.chat.service import QQChatService
from im_chatlog.qqnt.common.config import MESSAGE_DB, PROFILE_DB, QQConfigManager
from im_chatlog.qqnt.common.contact_resolver import QQContactResolver
from im_chatlog.qqnt.db import QQStore
from im_chatlog.wechat.common.time_utils import DEFAULT_TZ

from helpers import build_sqlite, encrypt_database

MY_UIN = 10001
PEER_UIN = 20002
BASE_TIME = 1_700_000_000


def _varint(value: int) -> bytes:
    out = bytearray()
    while True:
        byte = value & 0x7F
        value >>= 7
        out.append(byte | (0x80 if value else 0))
        if not value:
            return bytes(out)


def _field(tag: int, wire: int, payload: bytes) -> bytes:
    key = _varint((tag << 3) | wire)
    if wire == 0:
        return key + _varint(int.from_bytes(payload, "big"))
    return key + _varint(len(payload)) + payload


def qq_text_blob(text: str) -> bytes:
    element = _field(45002, 0, b"\x01") + _field(45101, 2, text.encode("utf-8"))
    return _field(40800, 2, element)


def _build_qq_db(tmp_path, qqnt_key, config_file, rows):
    """按 (方向, 发送者, 时间戳, 文本) 造一套加密的 QQ 库并写配置。"""
    import sqlite3

    nt_db = tmp_path / "Tencent Files" / str(MY_UIN) / "nt_qq" / "nt_db"
    nt_db.mkdir(parents=True)

    profile_plain = build_sqlite(
        tmp_path / "profile_plain.db",
        [
            'CREATE TABLE profile_info_v6("1000" TEXT, "1001" TEXT, "1002" INTEGER, '
            '"20002" TEXT, "20009" TEXT)',
            f'INSERT INTO profile_info_v6 VALUES ("uid_peer", "qid_peer", {PEER_UIN}, "PeerNick", "PeerRemark")',
            f'INSERT INTO profile_info_v6 VALUES ("uid_me", "", {MY_UIN}, "MeNick", "")',
        ],
    )
    encrypt_database(profile_plain, nt_db / PROFILE_DB, QQNT_LAYOUT, qqnt_key)

    msg_plain = build_sqlite(
        tmp_path / "msg_plain.db",
        [
            'CREATE TABLE c2c_msg_table("40001" INTEGER PRIMARY KEY, "40050" INTEGER, '
            '"40013" INTEGER, "40030" INTEGER, "40033" INTEGER, "40011" INTEGER, "40800" BLOB)',
        ],
    )
    conn = sqlite3.connect(str(msg_plain))
    for index, (direction, sender, when, text) in enumerate(rows, start=1):
        conn.execute(
            'INSERT INTO c2c_msg_table VALUES (?, ?, ?, ?, ?, ?, ?)',
            (index, when, direction, PEER_UIN, sender, 1, qq_text_blob(text)),
        )
    conn.commit()
    conn.close()
    encrypt_database(msg_plain, nt_db / MESSAGE_DB, QQNT_LAYOUT, qqnt_key)

    salts = {}
    for name in (MESSAGE_DB, PROFILE_DB):
        with open(nt_db / name, "rb") as handle:
            handle.seek(QQNT_LAYOUT.header_size)
            salts[name] = handle.read(QQNT_LAYOUT.salt_size).hex()

    config = Config(config_file)
    config.update_section(
        "qqnt",
        {
            "uin": MY_UIN,
            "db_dir": str(nt_db),
            "databases": {
                name: {"salt": salt, "key": qqnt_key.hex()} for name, salt in salts.items()
            },
        },
    )
    config.save()
    return nt_db


@pytest.fixture
def qq_live(tmp_path, qqnt_key, config_file):
    rows = [
        (0, PEER_UIN, BASE_TIME + 300, "早上好"),
        (1, MY_UIN, BASE_TIME + 600, "起床了"),
        (0, PEER_UIN, BASE_TIME + 900, "今天很热"),
        (0, PEER_UIN, BASE_TIME + 1200, "晚上再说"),
        # 系统消息发送者为 0，且不计入会话条数
        (3, 0, BASE_TIME + 1500, "对方撤回了一条消息"),
    ]
    return _build_qq_db(tmp_path, qqnt_key, config_file, rows)


def test_store_reads_live_database(qq_live):
    store = QQStore.from_config()
    assert store.uin == MY_UIN
    with store.connect_messages() as conn:
        assert conn.execute("SELECT count(*) FROM c2c_msg_table").fetchone()[0] == 5


def test_contact_resolver(qq_live):
    from im_chatlog.qqnt.common.contact_resolver import QQContactResolver

    store = QQStore.from_config()
    resolver = QQContactResolver(store)
    assert resolver.get_display_name(PEER_UIN) == "PeerRemark"
    assert resolver.resolve_target("PeerNick").uin == PEER_UIN


def test_chat_service(qq_live):
    from im_chatlog.qqnt.common.contact_resolver import QQContactResolver

    store = QQStore.from_config()
    service = QQChatService(store, QQContactResolver(store))
    peers = service.get_c2c_peers()
    assert peers[0]["peer_uin"] == PEER_UIN
    assert peers[0]["message_count"] == 4

    recent = service.get_recent(PEER_UIN, limit=10)
    assert [message.display_text for message in recent] == [
        "早上好",
        "起床了",
        "今天很热",
        "晚上再说",
        "对方撤回了一条消息",
    ]
    assert [message.is_self for message in recent] == [False, True, False, False, False]
    assert [message.is_system for message in recent] == [False, False, False, False, True]

    report = service.analyze_relationship(PEER_UIN)
    # 系统消息 peer 为 0，本就不属于这个会话
    assert report["volume_metrics"]["total_messages"] == 4
    assert report["volume_metrics"]["my_messages"] == 1

    hits = service.search_messages("很热", peer_uin=PEER_UIN)
    assert len(hits) == 1


def test_search_streams_with_limited_context(qq_live):
    from im_chatlog.qqnt.common.contact_resolver import QQContactResolver

    store = QQStore.from_config()
    resolver = QQContactResolver(store)
    service = QQChatService(store, resolver)
    no_hits = service.search_messages("不存在的词", peer_uin=PEER_UIN)
    assert no_hits == []
    assert resolver._loaded is False

    hits = service.search_messages(
        "起床了", peer_uin=PEER_UIN, context_window=1, max_results=1
    )
    assert len(hits) == 1
    assert hits[0]["target"].display_text == "起床了"
    assert [msg.display_text for msg in hits[0]["context"]] == [
        "早上好", "起床了", "今天很热",
    ]
    assert all(msg.time_str for msg in hits[0]["context"])
    assert service.search_messages("起床了", max_results=0) == []


def test_search_does_not_overcollect_dense_hits(tmp_path, qqnt_key, config_file):
    rows = [
        (0, PEER_UIN, BASE_TIME + 60, "命中一"),
        (1, MY_UIN, BASE_TIME + 120, "命中二"),
        (0, PEER_UIN, BASE_TIME + 180, "命中三"),
    ]
    _build_qq_db(tmp_path, qqnt_key, config_file, rows)
    from im_chatlog.qqnt.common.contact_resolver import QQContactResolver

    store = QQStore.from_config()
    service = QQChatService(store, QQContactResolver(store))
    hits = service.search_messages(
        "命中", peer_uin=PEER_UIN, context_window=1, max_results=1
    )
    assert len(hits) == 1
    assert hits[0]["target"].display_text == "命中一"
    assert [msg.display_text for msg in hits[0]["context"]] == ["命中一", "命中二"]


def test_lightweight_display_parser_matches_full_parser():
    from im_chatlog.qqnt.crypto.proto_parser import QQMsgContentParser, parse_msg_display_text

    def element(*fields):
        return _field(40800, 2, b"".join(fields))

    blobs = [
        qq_text_blob("很热"),
        element(
            _field(45002, 0, b"\x02"),
            _field(45402, 2, b"pic.png"),
            _field(45815, 2, "[动画表情]".encode("utf-8")),
        ),
        element(
            _field(45002, 0, b"\x06"),
            _field(45302, 0, b"\x05"),
        ),
        element(
            _field(45002, 0, b"\x03"),
            _field(45402, 2, b"report.pdf"),
        ),
        element(_field(45002, 0, b"\x03")),
        element(
            _field(45002, 0, b"\x03"),
            _field(45402, 2, b"\xff"),
        ),
        element(
            _field(45002, 0, b"\x02"),
            _field(45402, 2, b"\xff"),
        ),
        element(
            _field(45002, 0, b"\x02"),
            _field(45402, 2, b"pic.png"),
            _field(45815, 2, b"\xff"),
        ),
        element(
            _field(45002, 0, b"\x01"),
            _field(45101, 2, b"\xff"),
        ),
    ]
    expected = [
        "很热",
        "[[动画表情]]",
        "[表情5]",
        "[文件: report.pdf]",
        "[文件: ]",
        "[文件: ]",
        "[图片]",
        "[图片: pic.png]",
        "�",
    ]
    for blob, display in zip(blobs, expected):
        full = QQMsgContentParser.parse_msg_blob(blob)["display_text"]
        assert full == display
        assert parse_msg_display_text(blob) == full
    assert parse_msg_display_text(None) == ""


def test_config_key_is_bound_to_salt(qq_live):
    manager = QQConfigManager()
    assert manager.get_key(MESSAGE_DB) is not None
    assert manager.get_key(MESSAGE_DB, salt_hex="00" * 16) is None


def test_cli_doctor_smoke(qq_live, monkeypatch, capsys):
    from im_chatlog.cli import main

    monkeypatch.setattr(sys, "argv", ["chatlog", "qqnt", "doctor"])
    main()
    output = capsys.readouterr().out
    assert "QQ NT 在线库体检" in output
    assert "nt_msg.db" in output


def test_cli_doctor_json(qq_live, monkeypatch, capsys):
    from im_chatlog.cli import main

    monkeypatch.setattr(sys, "argv", ["chatlog", "qqnt", "doctor", "--json"])
    main()
    data = json.loads(capsys.readouterr().out)
    assert data["uin"] == MY_UIN
    assert data["db_dir"] == str(qq_live)
    assert data["peers_count"] == 1
    assert data["latest_time"]
    assert data["elapsed_seconds"] >= 0
    assert data["switched"] is None
    assert [item["name"] for item in data["databases"]] == [MESSAGE_DB, PROFILE_DB]
    assert all(item["status"] == "ok" for item in data["databases"])
    assert data["databases"][0]["page_count"] > 0
    assert isinstance(data["warnings"], list)


def test_cli_export_json(qq_live, tmp_path, monkeypatch, capsys):
    from im_chatlog.cli import main

    out_file = tmp_path / "qq_export.jsonl"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "chatlog", "qqnt", "export", "-c", str(PEER_UIN), "--format", "jsonl",
            "-o", str(out_file), "--json",
        ],
    )
    main()
    data = json.loads(capsys.readouterr().out)
    assert data["contact"]["uin"] == PEER_UIN
    assert data["contact"]["display_name"] == "PeerRemark"
    assert data["format"] == "jsonl"
    assert data["count"] == 5
    assert data["output_file"] == str(out_file.resolve())
    assert out_file.is_file()


def test_qq_compact_content_compression():
    assert compress_qq_content("") == ("", "空内容")
    assert compress_qq_content("[图片]") == ("[图片]", "图片")
    assert compress_qq_content("[图片: a.jpg]") == ("[图片]", "图片")
    assert compress_qq_content("[图片]说明") == ("[图片]说明", "图片+文本")
    assert compress_qq_content("[图片: a.jpg]说明") == ("[图片]说明", "图片+文本")
    assert compress_qq_content("[表情12]") == ("[表情]", "表情")
    assert compress_qq_content("[文件: a.txt]") == ("[文件] a.txt", "文件")
    assert compress_qq_content("[[动画表情]]") == ("[动图]", "动画表情")
    assert compress_qq_content("[动画表情]说明") == ("[动图] 说明", "动画表情")
    assert compress_qq_content("普通文本") == ("普通文本", "文本")


def test_qq_compact_exporter_and_plain_compatibility(qq_live, tmp_path):
    store = QQStore.from_config()
    resolver = QQContactResolver(store)
    service = QQChatService(store, resolver, my_uin=store.uin)
    messages = service.get_recent(PEER_UIN, limit=99)
    assert len(messages) == 5

    csv_path, summary_path, result = QQChatExporter.export_compact(
        messages,
        tmp_path / "qq_compact.csv",
        session_minutes=30,
    )
    assert csv_path.name == "qq_compact.csv"
    assert summary_path is not None
    assert summary_path.name == "qq_compact_summary.txt"
    assert summary_path.read_text(encoding="utf-8").startswith(
        "==== QQ 对话 LLM 紧凑预处理统计摘要 ===="
    )
    assert result.summary["rows"] == 5
    assert result.summary["sessions"] == 1
    assert result.summary["types"] == {"文本": 4, "系统消息": 1}
    assert result.summary["platforms"] == {"QQ": 5}

    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == ["会话ID", "日期", "时刻", "发送者", "消息内容"]
    expected_start = datetime.datetime.fromtimestamp(BASE_TIME + 300, tz=DEFAULT_TZ)
    assert rows[1][0] == "1"
    assert rows[1][1] == expected_start.strftime("%Y/%m/%d")
    assert rows[1][2] == expected_start.strftime("%H:%M:%S")
    assert rows[1][3:] == ["PeerRemark", "早上好"]
    assert rows[2][2:] == ["+5min", "我", "起床了"]
    assert rows[5][3:] == ["系统", "[系统] 对方撤回了一条消息"]

    plain_path = tmp_path / "qq_plain.txt"
    QQChatExporter.export_plain(messages, plain_path)
    lines = plain_path.read_text(encoding="utf-8").splitlines()
    assert lines[0] == f"[{messages[0].time_str}] PeerRemark: 早上好"
    assert lines[1] == f"[{messages[1].time_str}] ME: 起床了"
    assert lines[4] == f"[{messages[4].time_str}] PeerRemark: 对方撤回了一条消息"


def test_cli_export_compact_json(qq_live, tmp_path, monkeypatch, capsys):
    from im_chatlog.cli import main

    out_file = tmp_path / "qq_compact.csv"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "chatlog", "qqnt", "export", "-c", str(PEER_UIN), "--format", "compact",
            "--session-gap", "4", "-o", str(out_file), "--json",
        ],
    )
    main()
    data = json.loads(capsys.readouterr().out)
    assert data["format"] == "compact"
    assert data["count"] == 5
    assert data["output_file"] == str(out_file.resolve())
    assert data["summary_file"] is not None
    assert Path(data["summary_file"]).is_file()
    assert data["summary"]["rows"] == 5
    assert data["summary"]["sessions"] == 5

    plain_file = tmp_path / "qq_plain.txt"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "chatlog", "qqnt", "export", "-c", str(PEER_UIN), "--format", "plain",
            "-o", str(plain_file), "--json",
        ],
    )
    main()
    plain_data = json.loads(capsys.readouterr().out)
    assert plain_data["format"] == "plain"
    assert plain_data["output_file"] == str(plain_file.resolve())
    assert "summary_file" not in plain_data
    plain_lines = plain_file.read_text(encoding="utf-8").splitlines()
    assert plain_lines[0].endswith("] PeerRemark: 早上好")
    assert plain_lines[1].endswith("] ME: 起床了")


def test_cli_analyze_json_suppresses_progress_output(qq_live, tmp_path, monkeypatch, capsys):
    from im_chatlog.cli import main

    out_file = tmp_path / "qq_metrics.json"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "chatlog", "qqnt", "analyze", "-c", str(PEER_UIN),
            "-o", str(out_file), "--json",
        ],
    )
    main()
    data = json.loads(capsys.readouterr().out)
    assert data["volume_metrics"]["total_messages"] == 4
    assert out_file.is_file()


def test_analyze_relationship_aggregates_every_message(qq_live):
    """关系指标必须遍历全部消息，不能只统计最后一条。"""
    from im_chatlog.qqnt.common.contact_resolver import QQContactResolver

    store = QQStore.from_config()
    service = QQChatService(store, QQContactResolver(store))
    report = service.analyze_relationship(PEER_UIN)

    daily = report["daily_series"]
    assert sum(day["total"] for day in daily.values()) == 4
    assert sum(day["me"] + day["peer"] for day in daily.values()) == 4
    for day in daily.values():
        assert day["me"] + day["peer"] == day["total"]

    burst = report["burst_metrics"]
    # 消息顺序：对方、我、对方、对方 → 我方最长连续 1 条，对方 2 条
    assert burst["my_max_consecutive_messages"] == 1
    assert burst["peer_max_consecutive_messages"] == 2
    assert burst["peer_follow_ups_after_30min"] == 0
    assert burst["my_follow_ups_after_30min"] == 0

    latency = report["latency_metrics"]
    assert latency["me"]["median_delay_sec"] == 300
    assert latency["peer"]["median_delay_sec"] > 0


def test_nighttime_latency_includes_small_hours(tmp_path, qqnt_key, config_file):
    """凌晨 0-9 点的回复延迟要计入夜间桶，不能整段丢弃。"""
    import datetime

    from im_chatlog.qqnt.common.contact_resolver import QQContactResolver

    three_am = int(
        datetime.datetime.now().replace(hour=3, minute=0, second=0, microsecond=0).timestamp()
    )
    rows = [
        (0, PEER_UIN, three_am + 120, "第1条"),
        (1, MY_UIN, three_am + 240, "第2条"),
        (0, PEER_UIN, three_am + 360, "第3条"),
    ]
    _build_qq_db(tmp_path, qqnt_key, config_file, rows)

    store = QQStore.from_config()
    service = QQChatService(store, QQContactResolver(store))
    latency = service.analyze_relationship(PEER_UIN)["latency_metrics"]

    assert latency["me"]["nighttime_median_delay_sec"] == 120
    assert latency["peer"]["nighttime_median_delay_sec"] == 120
    assert latency["me"]["daytime_median_delay_sec"] == 0
    assert latency["peer"]["daytime_median_delay_sec"] == 0


def test_system_message_inside_conversation_is_skipped(tmp_path, qqnt_key, config_file):
    """系统消息即使挂在会话里，也不计入发言量与连续发送。"""
    from im_chatlog.qqnt.common.contact_resolver import QQContactResolver

    base = BASE_TIME
    rows = [
        (0, PEER_UIN, base + 60, "在吗"),
        (3, PEER_UIN, base + 120, "对方正在输入"),
        (1, MY_UIN, base + 180, "在"),
    ]
    _build_qq_db(tmp_path, qqnt_key, config_file, rows)

    store = QQStore.from_config()
    service = QQChatService(store, QQContactResolver(store))
    report = service.analyze_relationship(PEER_UIN)

    assert report["volume_metrics"]["total_messages"] == 2
    assert report["volume_metrics"]["my_messages"] == 1
    assert report["volume_metrics"]["peer_messages"] == 1
    # 系统消息不打断连续计数：对方 1 条、我 1 条
    assert report["burst_metrics"]["peer_max_consecutive_messages"] == 1
    assert report["burst_metrics"]["my_max_consecutive_messages"] == 1
    # 系统消息不进入小时分布
    total_hours = sum(report["hourly_distribution"])
    assert total_hours == 2
