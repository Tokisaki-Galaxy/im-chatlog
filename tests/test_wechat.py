# -*- coding: utf-8 -*-
from __future__ import annotations

import csv
import datetime
import hashlib
import json
import struct
import sys
from pathlib import Path

import pytest

from im_chatlog.config import Config
from im_chatlog.db.layout import WECHAT_LAYOUT
from im_chatlog.wechat.chat.service import ChatExportService
from im_chatlog.wechat.common.config import WeChatConfig
from im_chatlog.wechat.common.db_locator import locate_wechat_db_dir
from im_chatlog.wechat.common.time_utils import format_timestamp
from im_chatlog.wechat.db import WeChatStore

from helpers import build_sqlite, encrypt_database

ALICE = "wxid_alice"
ME = "wxid_me"
BASE_TIME = 1_700_000_000


def _md5(name: str) -> str:
    return hashlib.md5(name.encode("utf-8")).hexdigest()


@pytest.fixture
def wechat_live(tmp_path, wechat_key, config_file):
    account = tmp_path / "xwechat_files" / "wxid_demo_0001"
    db_dir = account / "db_storage"
    (db_dir / "contact").mkdir(parents=True)
    (db_dir / "message").mkdir(parents=True)

    contact_plain = build_sqlite(
        tmp_path / "contact_plain.db",
        [
            "CREATE TABLE contact(username TEXT, remark TEXT, nick_name TEXT, alias TEXT, local_type INTEGER)",
            f"INSERT INTO contact VALUES ('{ALICE}','Alice','alice_nick','alice',1)",
            "INSERT INTO contact VALUES ('wxid_bob','','Bob','',1)",
        ],
    )
    encrypt_database(contact_plain, db_dir / "contact" / "contact.db", WECHAT_LAYOUT, wechat_key)

    table = f"Msg_{_md5(ALICE)}"
    statements = [
        "CREATE TABLE Name2Id(user_name TEXT)",
        f"INSERT INTO Name2Id(rowid, user_name) VALUES (1, '{ALICE}')",
        f"INSERT INTO Name2Id(rowid, user_name) VALUES (2, '{ME}')",
        (
            f"CREATE TABLE {table}(local_id INTEGER PRIMARY KEY, server_id INTEGER, "
            "local_type INTEGER, real_sender_id INTEGER, create_time INTEGER, message_content TEXT)"
        ),
    ]
    statements += [
        f"INSERT INTO {table} VALUES ({index}, {index}, 1, {2 if index % 2 else 1}, "
        f"{BASE_TIME + index * 60}, 'hello-{index}')"
        for index in range(1, 7)
    ]
    msg_plain = build_sqlite(tmp_path / "msg_plain.db", statements)
    encrypt_database(msg_plain, db_dir / "message" / "message_1.db", WECHAT_LAYOUT, wechat_key)

    config = Config(config_file)
    config.update_section("wechat", {"db_dir": str(db_dir), "key": wechat_key.hex()})
    config.save()
    return db_dir, table


def test_locate_db_storage_accepts_every_level(wechat_live):
    db_dir, _table = wechat_live
    assert locate_wechat_db_dir(db_dir) == db_dir
    assert locate_wechat_db_dir(db_dir.parent) == db_dir
    assert locate_wechat_db_dir(db_dir.parent.parent) == db_dir


def test_store_connects_via_config(wechat_live):
    db_dir, _table = wechat_live
    store = WeChatStore.from_config()
    assert store.db_dir == db_dir
    with store.connect("contact/contact.db") as conn:
        assert conn.execute("SELECT count(*) FROM contact").fetchone()[0] == 2


def test_contact_resolver_and_fetch(wechat_live):
    service = ChatExportService()
    profile, messages = service.fetch_messages("Alice")
    assert profile.username == ALICE
    assert profile.display_name == "Alice"
    assert len(messages) == 6
    assert [m["content"] for m in messages] == [f"hello-{i}" for i in range(1, 7)]
    assert {m["sender_name"] for m in messages} == {"Alice", ME}


def test_date_filter_and_reverse(wechat_live):
    service = ChatExportService()
    target = "Alice"
    _, all_messages = service.fetch_messages(target)
    first_ts = all_messages[0]["timestamp"]
    _, filtered = service.fetch_messages(target, since=None, until=None, reverse=True, limit=2)
    assert len(filtered) == 2
    assert filtered[0]["timestamp"] >= filtered[1]["timestamp"]
    assert first_ts == all_messages[0]["timestamp"]


def test_search_and_rank(wechat_live):
    service = ChatExportService()
    hits = service.search_messages("hello-3", contact="Alice")
    assert len(hits) == 1
    assert hits[0]["match_message"]["content"] == "hello-3"

    ranking = service.rank_top_contacts(limit=5)
    assert ranking[0]["username"] == ALICE
    assert ranking[0]["total_messages"] == 6


def test_search_regex_and_context(wechat_live):
    service = ChatExportService()
    hits = service.search_messages(r"hello-[35]", contact="Alice", context=1, regex=True)
    assert [hit["match_message"]["content"] for hit in hits] == ["hello-3", "hello-5"]
    assert [msg["content"] for msg in hits[0]["context_messages"]] == [
        "hello-2", "hello-3", "hello-4",
    ]
    assert hits[1]["match_index"] == 4


def test_search_deduplicates_overlapping_shards_and_skips_avatars(
    wechat_live, tmp_path, monkeypatch
):
    db_dir, table = wechat_live
    statements = [
        (
            f"CREATE TABLE {table}(local_id INTEGER PRIMARY KEY, server_id INTEGER, "
            "local_type INTEGER, real_sender_id INTEGER, create_time INTEGER, message_content TEXT)"
        ),
        f"INSERT INTO {table} VALUES (3, 3, 1, 2, {BASE_TIME + 180}, 'hello-3')",
    ]
    plain = build_sqlite(tmp_path / "shard0_plain.db", statements)
    key = bytes.fromhex(Config().section("wechat")["key"])
    encrypt_database(plain, db_dir / "message" / "message_0.db", WECHAT_LAYOUT, key)

    store = WeChatStore.from_config()
    service = ChatExportService(store=store)
    avatar_calls = []

    def fake_load_avatars():
        avatar_calls.append("called")
        service.contact_resolver._avatars_by_username[ALICE] = "data:image/jpeg;base64,new"

    monkeypatch.setattr(
        service.contact_resolver,
        "_load_avatars",
        fake_load_avatars,
    )
    hits = service.search_messages("hello-3", contact="Alice", context=1)
    assert len(hits) == 1
    assert hits[0]["match_message"]["content"] == "hello-3"
    assert [msg["content"] for msg in hits[0]["context_messages"]] == [
        "hello-2", "hello-3", "hello-4",
    ]
    assert avatar_calls == []
    _, fetched = service.fetch_messages("Alice")
    assert len(fetched) == 6

    profile = service.contact_resolver.get_contact_map()[ALICE]
    assert avatar_calls == ["called"]
    assert profile.avatar_base64 == "data:image/jpeg;base64,new"


def test_search_keeps_same_local_id_when_messages_differ(wechat_live, tmp_path):
    db_dir, table = wechat_live
    statements = [
        (
            f"CREATE TABLE {table}(local_id INTEGER PRIMARY KEY, server_id INTEGER, "
            "local_type INTEGER, real_sender_id INTEGER, create_time INTEGER, message_content TEXT)"
        ),
        f"INSERT INTO {table} VALUES (3, 30, 1, 2, {BASE_TIME + 180}, 'legacy-3')",
    ]
    plain = build_sqlite(tmp_path / "shard0_diff_plain.db", statements)
    key = bytes.fromhex(Config().section("wechat")["key"])
    encrypt_database(plain, db_dir / "message" / "message_0.db", WECHAT_LAYOUT, key)

    service = ChatExportService()
    legacy = service.search_messages("legacy-3", contact="Alice")
    assert [hit["match_message"]["content"] for hit in legacy] == ["legacy-3"]
    current = service.search_messages("hello-3", contact="Alice")
    assert [hit["match_message"]["content"] for hit in current] == ["hello-3"]
    _, fetched = service.fetch_messages("Alice")
    assert len(fetched) == 7


def test_search_finds_xml_content_before_lazy_parse(wechat_live, tmp_path):
    db_dir, _table = wechat_live
    bob_table = f"Msg_{_md5('wxid_bob')}"
    xml_text = (
        "<msg><appmsg><title>合同已签署</title><des>请查收</des>"
        "<type>5</type></appmsg></msg>"
    )
    entity_text = (
        "<msg><appmsg><title>&#x5408;&#x540c;副本</title>"
        "<type>5</type></appmsg></msg>"
    )
    red_packet_text = (
        "<msg><appmsg><title>恭喜发财</title><type>2001</type>"
        "</appmsg></msg>"
    )
    quote_text = (
        "<msg><appmsg><title>收到</title><type>57</type>"
        "<refermsg><displayname>张三</displayname><content>原文</content>"
        "</refermsg></appmsg></msg>"
    )
    statements = [
        (
            f"CREATE TABLE {bob_table}(local_id INTEGER PRIMARY KEY, server_id INTEGER, "
            "local_type INTEGER, real_sender_id INTEGER, create_time INTEGER, message_content TEXT)"
        ),
        f"INSERT INTO {bob_table} VALUES (1, 1, 49, 1, {BASE_TIME + 60}, '{xml_text}')",
        f"INSERT INTO {bob_table} VALUES (2, 2, 49, 1, {BASE_TIME + 120}, '{entity_text}')",
        f"INSERT INTO {bob_table} VALUES (3, 3, 49, 1, {BASE_TIME + 180}, '{red_packet_text}')",
        f"INSERT INTO {bob_table} VALUES (4, 4, 49, 1, {BASE_TIME + 240}, '{quote_text}')",
    ]
    plain = build_sqlite(tmp_path / "bob_plain.db", statements)
    key = bytes.fromhex(Config().section("wechat")["key"])
    encrypt_database(plain, db_dir / "message" / "message_2.db", WECHAT_LAYOUT, key)

    service = ChatExportService()
    hits = service.search_messages("合同", contact="Bob")
    assert [hit["match_message"]["local_id"] for hit in hits] == [1, 2]
    assert hits[0]["match_message"]["type_label"] == "链接分享"
    assert "合同已签署" in hits[0]["match_message"]["content"]
    derived = {
        "链接分享": {1, 2},
        "合同已签署 - 请查收": {1},
        "微信红包": {3},
        "引用 张三": {4},
    }
    for query, expected_ids in derived.items():
        found = service.search_messages(query, contact="Bob")
        assert {hit["match_message"]["local_id"] for hit in found} == expected_ids


def test_missing_key_is_reported(config_file, tmp_path, monkeypatch):
    monkeypatch.delenv("WECHAT_DB_KEY", raising=False)
    monkeypatch.delenv("WECHAT_DB_DIR", raising=False)
    config = WeChatConfig()
    with pytest.raises(RuntimeError, match="密钥"):
        config.key_bytes()


def test_invalid_key_length_rejected(config_file):
    Config(config_file).update_section("wechat", {"key": "00" * 16})
    Config(config_file).save()
    with pytest.raises(RuntimeError, match="32 字节"):
        WeChatConfig().key_bytes()


def test_dat_image_decrypt_with_cryptography():
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    from im_chatlog.wechat.media.dat_image import IMAGE_MAGIC, decrypt_dat, derive_image_key

    key = derive_image_key(1234, "wxid_demo")
    head = b"\xff\xd8\xff\xe0hello"
    pad_len = 16 - len(head)
    padded = head + bytes([pad_len]) * pad_len
    encryptor = Cipher(algorithms.AES(key.aes_key), modes.ECB()).encryptor()
    encrypted = encryptor.update(padded) + encryptor.finalize()
    data = IMAGE_MAGIC + struct.pack("<II", 0, 0) + b"\x01" + encrypted
    plain, ext = decrypt_dat(data, key)
    assert plain == head
    assert ext == "jpg"


def test_cli_doctor_smoke(wechat_live, monkeypatch, capsys):
    from im_chatlog.cli import main

    monkeypatch.setattr(sys, "argv", ["chatlog", "wechat", "doctor"])
    main()
    output = capsys.readouterr().out
    assert "微信在线库体检" in output
    assert "contact/contact.db" in output
    assert "不会写出任何副本文件" in output


def _make_sns_xml(
    username: str,
    timestamp: int,
    title: str,
    *,
    like_user: str = "",
    like_nick: str = "",
    comment_user: str = "",
    comment_nick: str = "",
    comment_content: str = "",
    comment_ts: int = 0,
    media_url: str = "",
) -> str:
    media_xml = ""
    if media_url:
        media_xml = (
            "<mediaList><media>"
            "<id>m1</id><type>2</type><title></title><description></description>"
            f"<url key=\"secret-url-key\">{media_url}</url>"
            "<thumb key=\"secret-thumb-key\"></thumb>"
            "<size width=\"100\" height=\"200\" totalSize=\"1234\"/>"
            "</media></mediaList>"
        )
    action_xml = ""
    if like_user or comment_user:
        like_xml = (
            f"<like><username>{like_user}</username><nickname>{like_nick}</nickname></like>"
            if like_user else ""
        )
        comment_xml = (
            "<comment>"
            f"<username>{comment_user}</username><nickname>{comment_nick}</nickname>"
            f"<content>{comment_content}</content>"
            "<replyUsername></replyUsername><replyNickname></replyNickname>"
            f"<createTime>{comment_ts}</createTime>"
            "</comment>"
            if comment_user else ""
        )
        action_xml = f"<actionGroup>{like_xml}{comment_xml}</actionGroup>"
    return (
        "<TimelineObject>"
        f"<username>{username}</username><createTime>{timestamp}</createTime>"
        "<contentObject><title>"
        f"{title}"
        "</title><description></description><contentStyle>1</contentStyle>"
        f"{media_xml}</contentObject>"
        f"{action_xml}</TimelineObject>"
    )


def _add_sns_db(db_dir, wechat_key, rows):
    sns_dir = db_dir / "sns"
    sns_dir.mkdir(parents=True)
    statements = ["CREATE TABLE SnsTimeLine(tid INTEGER PRIMARY KEY, user_name TEXT, content TEXT)"]
    for tid, username, xml in rows:
        escaped = xml.replace("'", "''")
        statements.append(
            f"INSERT INTO SnsTimeLine VALUES ({tid}, '{username}', '{escaped}')"
        )
    plain = build_sqlite(db_dir.parent / "sns_plain.db", statements)
    encrypt_database(plain, sns_dir / "sns.db", WECHAT_LAYOUT, wechat_key)


def test_cli_doctor_json(wechat_live, monkeypatch, capsys):
    from im_chatlog.cli import main

    monkeypatch.setattr(sys, "argv", ["chatlog", "wechat", "doctor", "--json"])
    main()
    data = json.loads(capsys.readouterr().out)
    assert data["db_dir"] == str(wechat_live[0])
    assert data["database_count"] == len(data["databases"])
    assert data["contacts"] == 2
    assert data["databases"][0]["name"] == "contact/contact.db"
    assert data["databases"][0]["page_count"] > 0
    assert data["key_saved"] is False
    assert isinstance(data["warnings"], list)


def test_cli_export_json(wechat_live, tmp_path, monkeypatch, capsys):
    from im_chatlog.cli import main

    out_dir = tmp_path / "export_out"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "chatlog", "wechat", "export", "-c", "Alice", "-o", str(out_dir),
            "--format", "compact", "--json",
        ],
    )
    main()
    data = json.loads(capsys.readouterr().out)
    assert data["contact"]["username"] == ALICE
    assert data["contact"]["display_name"] == "Alice"
    assert data["count"] == 6
    assert data["format"] == "compact"
    assert len(data["output_files"]) == 2
    for file_path in data["output_files"]:
        assert Path(file_path).is_file()
    assert data["summary"]["rows"] == 6
    assert data["summary"]["range"] is not None


def test_wechat_compact_csv_rows_and_summary(wechat_live, tmp_path):
    from im_chatlog.wechat.chat.compact_adapter import (
        build_events_from_records,
        export_compact_records,
    )

    service = ChatExportService()
    _profile, records = service.fetch_messages("Alice")
    events = build_events_from_records(records)
    assert len(events) == 6

    out_csv = tmp_path / "Alice_preprocessed.csv"
    csv_path, summary_path, result = export_compact_records(records, out_csv)
    assert csv_path == out_csv.resolve()
    assert summary_path == (tmp_path / "Alice_summary.txt").resolve()
    assert summary_path.is_file()
    assert summary_path.read_text(encoding="utf-8").startswith(
        "==== 微信对话 LLM 紧凑预处理统计摘要 ===="
    )
    assert result.summary["rows"] == 6
    assert result.summary["sessions"] == 1
    assert result.summary["quote"] == {"exact": 0, "like": 0, "none": 0}

    with out_csv.open("r", encoding="utf-8-sig", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == ["会话ID", "日期", "时刻", "发送者", "消息内容"]
    assert len(rows) == 7
    assert rows[1][0] == "1"
    assert rows[1][1] == format_timestamp(BASE_TIME + 60)[2].replace("-", "/")
    assert rows[1][2] == format_timestamp(BASE_TIME + 60)[3]
    assert rows[1][4] == "hello-1"
    assert rows[2][2] == "+1min"
    assert rows[2][4] == "hello-2"
    assert rows[6][2] == "+1min"


def test_wechat_adapter_media_system_and_forward(tmp_path):
    from im_chatlog.compact import CompactOptions, process_events
    from im_chatlog.wechat.chat.compact_adapter import (
        build_events_from_records,
        export_compact_xlsx,
    )
    from im_chatlog.wechat.common.time_utils import DEFAULT_TZ

    base = datetime.datetime(2026, 12, 23, 9, 0, tzinfo=DEFAULT_TZ)
    forward_content = (
        "1. [图片] 2026-12-23 09:00:00 Alice:\n"
        "2. [微信转账] 2026-12-23 09:01:00 我:\n"
        "3. [文件] 2026-12-23 09:02:00 Bob: report.pdf"
    )
    records = [
        {
            "datetime": base,
            "sender_name": "Alice",
            "type_label": "图片",
            "content": "<msg><img/></msg>",
        },
        {
            "datetime": base + datetime.timedelta(minutes=1),
            "sender_name": "Alice",
            "type_label": "系统通知",
            "content": "系统提示",
        },
        {
            "datetime": base + datetime.timedelta(minutes=2),
            "sender_name": "Alice",
            "type_label": "聊天记录合并转发",
            "content": forward_content,
        },
    ]
    events = build_events_from_records(records)
    assert events[0].body == "[图片]"
    assert events[1].body == "[系统] 系统提示"
    assert events[1].is_system is True
    assert events[2].forward is not None
    assert [child.body for child in events[2].forward.children] == [
        "[图片]",
        "[转账]",
        "[文件] report.pdf",
    ]
    result = process_events(events, CompactOptions())
    assert [row[-1] for row in result.rows] == [
        "[图片]",
        "[系统] 系统提示",
        "[图片]",
        "[转账]",
        "[文件] report.pdf",
    ]
    assert result.summary["stats"]["fwd_blocks"] == 1
    assert result.summary["stats"]["fwd_sub"] == 3

    import openpyxl

    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.append(["时间", "发送人", "类型", "内容"])
    sheet.append([base.strftime("%Y-%m-%d %H:%M:%S"), "Alice", "文本消息", "来自xlsx"])
    xlsx_path = tmp_path / "chat.xlsx"
    workbook.save(xlsx_path)

    csv_path, summary_path, xlsx_result = export_compact_xlsx(
        xlsx_path,
        session_minutes=30,
    )
    assert csv_path.name == "chat_preprocessed.csv"
    assert summary_path.name == "chat_summary.txt"
    assert xlsx_result.rows == [["1", "2026/12/23", "09:00:00", "Alice", "来自xlsx"]]


def test_cli_analyze_json_suppresses_progress_output(wechat_live, tmp_path, monkeypatch, capsys):
    from im_chatlog.cli import main

    out_file = tmp_path / "metrics.json"
    monkeypatch.setattr(
        sys,
        "argv",
        ["chatlog", "wechat", "analyze", "-c", "Alice", "-o", str(out_file), "--json"],
    )
    main()
    data = json.loads(capsys.readouterr().out)
    assert data["summary"]["total_messages"] == 6
    assert out_file.is_file()


def test_cli_sns_json_machine_readable(wechat_live, wechat_key, tmp_path, monkeypatch, capsys):
    from im_chatlog.cli import main

    db_dir, _table = wechat_live
    new_ts = BASE_TIME + 600
    old_ts = BASE_TIME - 10 * 86400
    xml_new = _make_sns_xml(
        ALICE,
        new_ts,
        "今天天气不错",
        like_user="wxid_bob",
        like_nick="Bob",
        comment_user="wxid_bob",
        comment_nick="Bob",
        comment_content="确实",
        comment_ts=new_ts + 60,
        media_url="https://example.com/a.jpg",
    )
    xml_old = _make_sns_xml(ALICE, old_ts, "旧动态")
    _add_sns_db(db_dir, wechat_key, [(1, ALICE, xml_old), (2, ALICE, xml_new)])
    since_date = format_timestamp(new_ts)[1][:10]
    out_dir = tmp_path / "json_sns_out"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "chatlog", "wechat", "sns", "-c", "Alice", "--since", since_date,
            "--json", "-o", str(out_dir),
        ],
    )
    main()
    stdout = capsys.readouterr().out
    data = json.loads(stdout)
    assert data["count"] == 1
    assert data["media_count"] == 0
    assert data["target"]["username"] == ALICE
    assert data["target"]["display_name"] == "Alice"
    item = data["items"][0]
    assert item["tid"] == 2
    assert item["username"] == ALICE
    assert item["display_name"] == "Alice"
    assert item["text"] == "今天天气不错"
    assert item["datetime"]
    assert item["likes"] == [{"username": "wxid_bob", "display_name": "Bob"}]
    assert len(item["comments"]) == 1
    comment = item["comments"][0]
    assert comment["username"] == "wxid_bob"
    assert comment["display_name"] == "Bob"
    assert comment["content"] == "确实"
    assert comment["time"]
    media = item["media"][0]
    assert media["type"] == "image"
    assert media["type_code"] == 2
    assert media["url"] == "https://example.com/a.jpg"
    assert media["local_path"] is None
    assert media["width"] == 100
    assert "url_key" not in media
    assert "enc_key" not in media
    assert not out_dir.exists()
    assert "secret-url-key" not in stdout


def test_cli_sns_json_media_download_paths(wechat_live, wechat_key, tmp_path, monkeypatch, capsys):
    from im_chatlog.cli import main

    db_dir, _table = wechat_live
    ts = BASE_TIME + 600
    xml = _make_sns_xml(ALICE, ts, "带图动态", media_url="https://example.com/a.jpg")
    _add_sns_db(db_dir, wechat_key, [(1, ALICE, xml)])
    calls = []

    def fake_download(items, media_dir, max_workers=8, quiet=False):
        calls.append((media_dir, quiet))
        return {"https://example.com/a.jpg": "sns_media/img_a.jpg"}

    monkeypatch.setattr(
        "im_chatlog.wechat.sns.service.download_and_decrypt_sns_media",
        fake_download,
    )
    out_dir = tmp_path / "media_out"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "chatlog", "wechat", "sns", "-c", "Alice", "--json",
            "--download-media", "-o", str(out_dir),
        ],
    )
    main()
    data = json.loads(capsys.readouterr().out)
    assert data["media_count"] == 1
    assert data["items"][0]["media"][0]["local_path"] == "sns_media/img_a.jpg"
    assert calls and calls[0][1] is True
    assert calls[0][0] == out_dir / "sns_media"


def test_cli_sns_html_default_output(wechat_live, wechat_key, tmp_path, monkeypatch, capsys):
    from im_chatlog.cli import main

    db_dir, _table = wechat_live
    xml = _make_sns_xml(ALICE, BASE_TIME + 600, "今天天气不错")
    _add_sns_db(db_dir, wechat_key, [(1, ALICE, xml)])
    out_dir = tmp_path / "html_out"
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "chatlog", "wechat", "sns", "-c", "Alice", "-o", str(out_dir),
            "--out-name", "friend.html",
        ],
    )
    main()
    stdout = capsys.readouterr().out
    html_path = out_dir / "friend.html"
    assert html_path.is_file()
    assert "今天天气不错" in html_path.read_text(encoding="utf-8")
    assert "HTML 网页已保存至" in stdout
