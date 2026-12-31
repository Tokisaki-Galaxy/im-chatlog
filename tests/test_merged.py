# -*- coding: utf-8 -*-
from __future__ import annotations

import csv
import hashlib
import json
import sqlite3
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from im_chatlog.config import Config
from im_chatlog.db.layout import QQNT_LAYOUT, WECHAT_LAYOUT
from im_chatlog.merged.service import MergeExportService, _classify_qq_content
from im_chatlog.qqnt.common.config import MESSAGE_DB, PROFILE_DB
from im_chatlog.wechat.common.time_utils import DEFAULT_TZ, format_timestamp, parse_date_boundary

from helpers import build_sqlite, encrypt_database

MY_UIN = 10001
PEER_UIN = 20002
ALICE_WXID = "wxid_alice"
ME_WXID = "wxid_me"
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


def _qq_text_blob(text: str) -> bytes:
    element = _field(45002, 0, b"\x01") + _field(45101, 2, text.encode("utf-8"))
    return _field(40800, 2, element)


def _wx_table_name(wxid: str) -> str:
    return f"Msg_{hashlib.md5(wxid.encode('utf-8')).hexdigest()}"


@pytest.fixture
def merged_live(tmp_path, wechat_key, qqnt_key, config_file):
    # 微信库
    wechat_db = tmp_path / "xwechat_files" / "wxid_demo" / "db_storage"
    (wechat_db / "contact").mkdir(parents=True)
    (wechat_db / "message").mkdir(parents=True)

    contact_plain = build_sqlite(
        tmp_path / "m_wx_contact_plain.db",
        [
            "CREATE TABLE contact(username TEXT, remark TEXT, nick_name TEXT, alias TEXT, local_type INTEGER)",
            f"INSERT INTO contact VALUES ('{ALICE_WXID}','Alice','alice_nick','alice',1)",
            f"INSERT INTO contact VALUES ('{ME_WXID}','Me','me_nick','me',1)",
            "INSERT INTO contact VALUES ('123456@chatroom','Group','group_nick','',2)",
            "INSERT INTO contact VALUES ('gh_official','Official','official_nick','',3)",
        ],
    )
    encrypt_database(contact_plain, wechat_db / "contact" / "contact.db", WECHAT_LAYOUT, wechat_key)

    table = _wx_table_name(ALICE_WXID)
    wx_rows = [
        (1, 1, 1, 2, BASE_TIME + 10, "w-early"),
        (2, 2, 1, 1, BASE_TIME + 60, "w-boundary-start"),
        (3, 3, 1, 1, BASE_TIME + 100, "w-text"),
        (4, 4, 3, 1, BASE_TIME + 300, "<msg><img aeskey=\"x\"/></msg>"),
        (5, 5, 47, 2, BASE_TIME + 350, "<msg><emoji md5=\"y\"/></msg>"),
        (6, 6, 1, 1, BASE_TIME + 500, "w, \"late\"\nline"),
        (7, 7, 1, 2, BASE_TIME + 650, "w-boundary-end"),
        (8, 8, 1, 1, BASE_TIME + 700, "w-after"),
        (9, 9, 10000, 1, BASE_TIME + 225, "系统通知测试"),
    ]
    statements = [
        "CREATE TABLE Name2Id(user_name TEXT)",
        f"INSERT INTO Name2Id(rowid, user_name) VALUES (1, '{ALICE_WXID}')",
        f"INSERT INTO Name2Id(rowid, user_name) VALUES (2, '{ME_WXID}')",
        (
            f"CREATE TABLE {table}(local_id INTEGER PRIMARY KEY, server_id INTEGER, "
            "local_type INTEGER, real_sender_id INTEGER, create_time INTEGER, message_content TEXT)"
        ),
    ]
    for loc_id, srv_id, m_type, sender_id, c_time, content in wx_rows:
        escaped = content.replace("'", "''")
        statements.append(
            f"INSERT INTO {table} VALUES ({loc_id}, {srv_id}, {m_type}, {sender_id}, "
            f"{c_time}, '{escaped}')"
        )
    wx_msg_plain = build_sqlite(tmp_path / "m_wx_msg_plain.db", statements)
    encrypt_database(wx_msg_plain, wechat_db / "message" / "message_1.db", WECHAT_LAYOUT, wechat_key)

    # QQ 库
    qq_db = tmp_path / "Tencent Files" / str(MY_UIN) / "nt_qq" / "nt_db"
    qq_db.mkdir(parents=True)
    profile_plain = build_sqlite(
        tmp_path / "m_qq_profile_plain.db",
        [
            'CREATE TABLE profile_info_v6("1000" TEXT, "1001" TEXT, "1002" INTEGER, '
            '"20002" TEXT, "20009" TEXT)',
            f'INSERT INTO profile_info_v6 VALUES ("uid_peer", "qid_peer", {PEER_UIN}, "PeerNick", "Alice")',
            'INSERT INTO profile_info_v6 VALUES ("uid_other", "", 30003, "PeerTwo", "Other")',
            f'INSERT INTO profile_info_v6 VALUES ("uid_me", "", {MY_UIN}, "MeNick", "")',
        ],
    )
    encrypt_database(profile_plain, qq_db / PROFILE_DB, QQNT_LAYOUT, qqnt_key)

    qq_msg_plain = build_sqlite(
        tmp_path / "m_qq_msg_plain.db",
        [
            'CREATE TABLE c2c_msg_table("40001" INTEGER PRIMARY KEY, "40050" INTEGER, '
            '"40013" INTEGER, "40030" INTEGER, "40033" INTEGER, "40011" INTEGER, "40800" BLOB)',
        ],
    )
    qq_rows = [
        (0, PEER_UIN, BASE_TIME + 50, "q-before"),
        (1, MY_UIN, BASE_TIME + 60, "q-boundary-start"),
        (0, PEER_UIN, BASE_TIME + 150, "q-peer"),
        (0, PEER_UIN, BASE_TIME + 400, "[[动画表情]]"),
        (3, 0, BASE_TIME + 600, "对方撤回了一条消息"),
        (0, PEER_UIN, BASE_TIME + 650, "q-boundary-end"),
        (0, PEER_UIN, BASE_TIME + 700, "q-after"),
    ]
    conn = sqlite3.connect(str(qq_msg_plain))
    try:
        for index, (direction, sender, when, text) in enumerate(qq_rows, start=1):
            conn.execute(
                'INSERT INTO c2c_msg_table VALUES (?, ?, ?, ?, ?, ?, ?)',
                (index, when, direction, PEER_UIN, sender, 1, _qq_text_blob(text)),
            )
        conn.commit()
    finally:
        conn.close()
    encrypt_database(qq_msg_plain, qq_db / MESSAGE_DB, QQNT_LAYOUT, qqnt_key)

    salts = {}
    for name in (MESSAGE_DB, PROFILE_DB):
        with open(qq_db / name, "rb") as handle:
            handle.seek(QQNT_LAYOUT.header_size)
            salts[name] = handle.read(QQNT_LAYOUT.salt_size).hex()

    config = Config(config_file)
    config.update_section("wechat", {"db_dir": str(wechat_db), "key": wechat_key.hex()})
    config.update_section(
        "qqnt",
        {
            "uin": MY_UIN,
            "db_dir": str(qq_db),
            "databases": {
                name: {"salt": salt, "key": qqnt_key.hex()} for name, salt in salts.items()
            },
        },
    )
    config.save()

    return {
        "since": format_timestamp(BASE_TIME + 60)[1],
        "until": format_timestamp(BASE_TIME + 650)[1],
        "wechat_db_dir": wechat_db,
    }


def test_parse_date_boundary_keeps_explicit_time():
    start = parse_date_boundary("2026-12-23 00:03:32", is_end=False)
    assert (start.hour, start.minute, start.second) == (0, 3, 32)
    assert start.tzinfo == DEFAULT_TZ

    end = parse_date_boundary("2026-12-26 00:03:32", is_end=True)
    assert (end.hour, end.minute, end.second) == (0, 3, 32)

    day_end = parse_date_boundary("2026-12-26", is_end=True)
    assert (day_end.hour, day_end.minute, day_end.second) == (23, 59, 59)


def test_merged_export_cli_same_contact(merged_live, tmp_path, capsys):
    from im_chatlog.cli import main

    out_file = tmp_path / "merged.csv"
    main([
        "merged", "export", "-c", "Alice",
        "-s", merged_live["since"], "-u", merged_live["until"],
        "-o", str(out_file), "--json",
    ])
    data = json.loads(capsys.readouterr().out)

    assert data["count"] == 12
    assert data["counts"] == {"qq": 5, "wechat": 7}
    assert data["contacts"]["qq"]["uin"] == PEER_UIN
    assert data["contacts"]["wechat"]["username"] == ALICE_WXID
    assert data["window"]["since"] == merged_live["since"]
    assert data["window"]["until"] == merged_live["until"]
    assert data["output_file"] == str(out_file.resolve())
    assert out_file.is_file()
    assert out_file.read_bytes().startswith(b"\xef\xbb\xbf")

    with out_file.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        assert reader.fieldnames == ["序号", "时间", "平台", "发送者", "是否本人", "消息类型", "消息内容"]
        rows = list(reader)

    assert len(rows) == 12
    assert [int(row["序号"]) for row in rows] == list(range(1, 13))
    expected = [
        ("QQ", "我", "是", "文本", "q-boundary-start"),
        ("微信", "Alice", "否", "文本", "w-boundary-start"),
        ("微信", "Alice", "否", "文本", "w-text"),
        ("QQ", "Alice", "否", "文本", "q-peer"),
        ("微信", "系统", "否", "系统通知", "系统通知测试"),
        ("微信", "Alice", "否", "图片", "[图片]"),
        ("微信", "我", "是", "表情", "[表情]"),
        ("QQ", "Alice", "否", "动画表情", "[[动画表情]]"),
        ("微信", "Alice", "否", "文本", "w, \"late\"\nline"),
        ("QQ", "系统", "否", "系统消息", "对方撤回了一条消息"),
        ("QQ", "Alice", "否", "文本", "q-boundary-end"),
        ("微信", "我", "是", "文本", "w-boundary-end"),
    ]
    assert [
        (row["平台"], row["发送者"], row["是否本人"], row["消息类型"], row["消息内容"])
        for row in rows
    ] == expected
    assert rows[0]["时间"] == merged_live["since"]
    assert rows[-1]["时间"] == merged_live["until"]


def test_merged_export_separate_contacts_and_single_platform(merged_live, tmp_path, capsys):
    from im_chatlog.cli import main

    out_file = tmp_path / "separate.csv"
    main([
        "merged", "export", "--qq", "PeerNick", "--wechat", ALICE_WXID,
        "-s", merged_live["since"], "-u", merged_live["until"],
        "-o", str(out_file), "--json",
    ])
    data = json.loads(capsys.readouterr().out)
    assert data["counts"] == {"qq": 5, "wechat": 7}

    only_wx = tmp_path / "wechat_only.csv"
    main([
        "merged", "export", "--wechat", "Alice",
        "-s", merged_live["since"], "-u", merged_live["until"],
        "-o", str(only_wx), "--json",
    ])
    only_data = json.loads(capsys.readouterr().out)
    assert only_data["contacts"]["qq"] is None
    assert only_data["counts"] == {"qq": 0, "wechat": 7}
    assert only_data["count"] == 7


def test_merged_export_override_same_contact(merged_live, tmp_path, capsys):
    from im_chatlog.cli import main

    out_file = tmp_path / "override.csv"
    main([
        "merged", "export", "-c", "Alice", "--qq", "PeerNick", "--wechat", ALICE_WXID,
        "-s", merged_live["since"], "-u", merged_live["until"],
        "-o", str(out_file), "--json",
    ])
    data = json.loads(capsys.readouterr().out)
    assert data["counts"] == {"qq": 5, "wechat": 7}


def test_merged_export_errors(merged_live, tmp_path, capsys):
    from im_chatlog.cli import main

    with pytest.raises(SystemExit) as exc:
        main(["merged", "export", "-o", str(tmp_path / "x.csv")])
    assert exc.value.code == 1
    assert "请通过 -c 指定共同联系人" in capsys.readouterr().err

    with pytest.raises(SystemExit) as exc:
        main(["merged", "export", "--wechat", "Missing", "-o", str(tmp_path / "x.csv")])
    assert exc.value.code == 1
    assert "微信" in capsys.readouterr().err

    with pytest.raises(SystemExit) as exc:
        main([
            "merged", "export", "-c", "Alice",
            "-s", "2026-12-26 00:00:00", "-u", "2026-12-23 00:00:00",
            "-o", str(tmp_path / "x.csv"),
        ])
    assert exc.value.code == 1
    assert "起始时间不能晚于截止时间" in capsys.readouterr().err


def test_service_returns_messages_without_output_default(merged_live, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    service = MergeExportService()
    result = service.export(
        contact="Alice",
        since=merged_live["since"],
        until=merged_live["until"],
    )
    assert result.output_file.is_file()
    assert result.output_file.name.startswith("merged_Alice_")
    assert result.output_file.name.endswith(".csv")
    assert result.output_file.stat().st_size > 0


def test_merged_export_aliases_jsonl_and_wechat_db_dir(merged_live, tmp_path, capsys):
    from im_chatlog.cli import main

    out_file = tmp_path / "merged.jsonl"
    main([
        "merged", "export", "-t", "Alice",
        "--start", merged_live["since"], "--end", merged_live["until"],
        "--format", "jsonl", "--output-file", str(out_file), "--json",
        "--wechat-db-dir", str(merged_live["wechat_db_dir"]),
    ])
    captured = capsys.readouterr()
    assert captured.err == ""
    data = json.loads(captured.out)
    assert data["format"] == "jsonl"
    assert data["count"] == 12
    lines = out_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 12
    first = json.loads(lines[0])
    assert first["index"] == 1
    assert first["platform"] == "QQ"
    assert first["sender"] == "我"
    assert first["is_self"] is True
    assert first["message_type"] == "文本"
    assert first["content"] == "q-boundary-start"
    assert set(first) == {
        "index", "time", "timestamp", "platform", "sender",
        "is_self", "message_type", "content",
    }


def test_merged_export_single_second_and_empty_window(merged_live, tmp_path, capsys):
    from im_chatlog.cli import main

    boundary = merged_live["since"]
    one_second = tmp_path / "one_second.csv"
    main([
        "merged", "export", "-c", "Alice", "-s", boundary, "-u", boundary,
        "-o", str(one_second), "--json",
    ])
    data = json.loads(capsys.readouterr().out)
    assert data["count"] == 2
    assert data["counts"] == {"qq": 1, "wechat": 1}

    empty = tmp_path / "empty.csv"
    main([
        "merged", "export", "-c", "Alice", "-s", "2030-01-01", "-u", "2030-01-02",
        "-o", str(empty), "--json",
    ])
    captured = capsys.readouterr()
    assert captured.err == ""
    empty_data = json.loads(captured.out)
    assert empty_data["count"] == 0
    assert empty_data["counts"] == {"qq": 0, "wechat": 0}
    assert empty.is_file()
    rows = list(csv.DictReader(empty.open("r", encoding="utf-8-sig", newline="")))
    assert rows == []
    assert empty.read_text(encoding="utf-8-sig").strip().split(",")[0] == "序号"


def test_merged_export_numeric_qq_fallback_and_single_platform(merged_live, tmp_path, capsys):
    from im_chatlog.cli import main

    missing_uin = tmp_path / "missing_qq.csv"
    main([
        "merged", "export", "--qq", "99999",
        "-s", merged_live["since"], "-u", merged_live["until"],
        "-o", str(missing_uin), "--json",
    ])
    data = json.loads(capsys.readouterr().out)
    assert data["counts"] == {"qq": 0, "wechat": 0}
    assert data["contacts"]["qq"] == {
        "uin": 99999,
        "display_name": "99999",
        "remark": "",
        "nick": "",
    }
    assert data["contacts"]["wechat"] is None

    existing_uin = tmp_path / "existing_qq.csv"
    main([
        "merged", "export", "--qq", str(PEER_UIN),
        "-s", merged_live["since"], "-u", merged_live["until"],
        "-o", str(existing_uin), "--json",
    ])
    existing = json.loads(capsys.readouterr().out)
    assert existing["counts"] == {"qq": 5, "wechat": 0}
    assert existing["contacts"]["qq"]["display_name"] == "Alice"
    assert existing["contacts"]["wechat"] is None


def test_merged_export_ambiguous_qq_and_wechat_group_rejected(
    merged_live, tmp_path, capsys
):
    from im_chatlog.cli import main

    with pytest.raises(SystemExit) as exc:
        main([
            "merged", "export", "--qq", "Peer",
            "-s", merged_live["since"], "-u", merged_live["until"],
            "-o", str(tmp_path / "x.csv"),
        ])
    assert exc.value.code == 1
    err = capsys.readouterr().err
    assert "多个匹配联系人" in err
    assert "PeerNick" in err
    assert "PeerTwo" in err

    for target in ("123456@chatroom", "gh_official"):
        with pytest.raises(SystemExit) as exc:
            main([
                "merged", "export", "--wechat", target,
                "-s", merged_live["since"], "-u", merged_live["until"],
                "-o", str(tmp_path / "x.csv"),
            ])
        assert exc.value.code == 1
        assert "不是私聊个人联系人" in capsys.readouterr().err

    with pytest.raises(SystemExit) as exc:
        main([
            "merged", "export", "-c", "Alice", "-s", "not-a-date",
            "-o", str(tmp_path / "x.csv"),
        ])
    assert exc.value.code == 1
    assert "时间参数无效" in capsys.readouterr().err


def test_merged_export_respects_custom_timezone(merged_live, tmp_path):
    utc = ZoneInfo("UTC")
    since = format_timestamp(BASE_TIME + 60, tz=utc)[1]
    until = format_timestamp(BASE_TIME + 650, tz=utc)[1]
    result = MergeExportService(tz=utc).export(
        contact="Alice",
        since=since,
        until=until,
        output=tmp_path / "utc.csv",
    )
    assert result.window["since"] == since
    assert result.window["until"] == until
    assert len(result.messages) == 12
    assert result.messages[0].time == since
    assert result.messages[-1].time == until


def test_classify_qq_content_variants():
    assert _classify_qq_content("") == "空内容"
    assert _classify_qq_content("hello") == "文本"
    assert _classify_qq_content("[图片]") == "图片"
    assert _classify_qq_content("[图片]说明") == "图片+文本"
    assert _classify_qq_content("[图片: a.jpg]") == "图片"
    assert _classify_qq_content("[图片: a.jpg]说明") == "图片+文本"
    assert _classify_qq_content("[表情12]") == "表情"
    assert _classify_qq_content("[文件: a.txt]") == "文件"
    assert _classify_qq_content("[动画表情]") == "动画表情"
    assert _classify_qq_content("[[动画表情]]") == "动画表情"


def test_merged_export_compact_platform_collapse_and_summary(
    merged_live, tmp_path, capsys
):
    from im_chatlog.cli import main

    out_file = tmp_path / "merged_compact.csv"
    main([
        "merged", "export", "-c", "Alice",
        "-s", merged_live["since"], "-u", merged_live["until"],
        "--format", "compact", "-o", str(out_file), "--json",
    ])
    data = json.loads(capsys.readouterr().out)
    assert data["format"] == "compact"
    assert data["count"] == 12
    assert data["counts"] == {"qq": 5, "wechat": 7}
    assert data["summary"]["rows"] == 12
    assert data["summary"]["sessions"] == 1
    assert data["summary"]["platforms"] == {"QQ": 5, "微信": 7}
    assert data["summary"]["quote"] == {"exact": 0, "like": 0, "none": 0}
    summary_file = Path(data["summary_file"])
    assert summary_file.is_file()
    summary_text = summary_file.read_text(encoding="utf-8")
    assert summary_text.startswith("==== 合并对话 LLM 紧凑预处理统计摘要 ====")
    assert "---- 平台分布 ----" in summary_text

    with out_file.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == ["会话ID", "日期", "时刻", "平台", "发送者", "消息内容"]
    assert len(rows) == 13
    body_rows = rows[1:]
    assert [row[0] for row in body_rows] == ["1"] * 12
    assert [row[3] for row in body_rows] == [
        "QQ", "微信", "", "QQ", "微信", "", "", "QQ", "微信", "QQ", "", "微信",
    ]
    assert body_rows[0][2] == format_timestamp(BASE_TIME + 60)[3]
    assert [row[2] for row in body_rows[1:]] == [
        "+0min", "+0min", "+0min", "+1min", "+1min",
        "+0min", "+0min", "+1min", "+1min", "+0min", "+0min",
    ]
    assert [row[4] for row in body_rows] == [
        "我", "Alice", "Alice", "Alice", "系统", "Alice",
        "我", "Alice", "Alice", "系统", "Alice", "我",
    ]
    assert [row[5] for row in body_rows] == [
        "q-boundary-start",
        "w-boundary-start",
        "w-text",
        "q-peer",
        "[系统] 系统通知测试",
        "[图片]",
        "[表情]",
        "[动图]",
        "w, \"late\"\nline",
        "[系统] 对方撤回了一条消息",
        "q-boundary-end",
        "w-boundary-end",
    ]


def test_merged_export_compact_empty_window(merged_live, tmp_path, capsys):
    from im_chatlog.cli import main

    out_file = tmp_path / "empty_compact.csv"
    main([
        "merged", "export", "-c", "Alice",
        "-s", "2030-01-01", "-u", "2030-01-02",
        "--format", "compact", "-o", str(out_file), "--json",
    ])
    captured = capsys.readouterr()
    assert captured.err == ""
    data = json.loads(captured.out)
    assert data["format"] == "compact"
    assert data["count"] == 0
    assert data["summary"]["rows"] == 0
    assert data["summary"]["sessions"] == 0
    assert data["summary"]["platforms"] == {}
    assert data["summary"]["range"] is None
    assert Path(data["summary_file"]).is_file()
    with out_file.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows == [["会话ID", "日期", "时刻", "平台", "发送者", "消息内容"]]


def test_merged_export_compact_session_gap_no_summary_and_validation(
    merged_live, tmp_path, capsys
):
    from im_chatlog.cli import main

    out_file = tmp_path / "merged_gap.csv"
    main([
        "merged", "export", "-c", "Alice",
        "-s", merged_live["since"], "-u", merged_live["until"],
        "--format", "compact", "--session-gap", "1",
        "--no-compact-summary", "-o", str(out_file), "--json",
    ])
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["sessions"] == 5
    assert data["summary_file"] is None
    assert not out_file.with_name("merged_gap_summary.txt").exists()
    rows = list(csv.reader(out_file.open("r", encoding="utf-8-sig", newline="")))
    assert [row[0] for row in rows[1:]] == [
        "1", "1", "1", "1", "2", "3", "3", "3", "4", "5", "5", "5",
    ]
    assert [row[3] for row in rows[1:]] == [
        "QQ", "微信", "", "QQ", "微信", "微信", "", "QQ", "微信", "QQ", "", "微信",
    ]

    with pytest.raises(SystemExit) as exc:
        main([
            "merged", "export", "-c", "Alice",
            "-s", merged_live["since"], "-u", merged_live["until"],
            "--format", "compact", "--session-gap", "0",
            "-o", str(tmp_path / "invalid.csv"),
        ])
    assert exc.value.code == 1
    assert "大于 0" in capsys.readouterr().err


def test_merge_alias_dispatches_to_merged_cli(merged_live, tmp_path, capsys):
    from im_chatlog.cli import main

    out_file = tmp_path / "merged_alias.jsonl"
    main([
        "merge", "export", "-c", "Alice",
        "-s", merged_live["since"], "-u", merged_live["until"],
        "--format", "jsonl", "-o", str(out_file), "--json",
    ])
    data = json.loads(capsys.readouterr().out)
    assert data["format"] == "jsonl"
    assert data["count"] == 12
    assert out_file.is_file()
