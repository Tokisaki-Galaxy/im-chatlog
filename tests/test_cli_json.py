# -*- coding: utf-8 -*-
from __future__ import annotations

import pytest


WECHAT_CASES = [
    ["doctor", "--json"],
    ["export", "-c", "Alice", "--json"],
    ["chat", "-c", "Alice", "--json"],
    ["recent", "-c", "Alice", "--json"],
    ["search", "-q", "hello", "--json"],
    ["analyze", "-c", "Alice", "--json"],
    ["rank", "--json"],
    ["sns", "--all", "--json"],
    ["media", "-c", "Alice", "-o", "out", "--json"],
    ["voice", "-c", "Alice", "-o", "out", "--json"],
]

QQNT_CASES = [
    ["doctor", "--json"],
    ["contacts", "--json"],
    ["recent", "-c", "20002", "--json"],
    ["search", "-q", "hello", "--json"],
    ["rank", "--json"],
    ["analyze", "-c", "20002", "--json"],
    ["export", "-c", "20002", "--json"],
    ["qzone", "--json"],
    ["qzone", "-c", "20002", "--json"],
    ["qzone", "-c", "20002", "--with-likes", "--json"],
    ["qzone", "login", "--json"],
    ["qzone", "status", "--json"],
    ["qzone", "logout", "--json"],
]

OPENCODE_CASES = [
    ["sessions", "--json"],
    ["recent", "-s", "ses_test", "--json"],
    ["search", "-q", "hello", "--json"],
]

MERGED_CASES = [
    ["export", "-c", "Alice", "--json"],
    ["export", "-t", "Alice", "--format", "jsonl", "--json"],
    ["export", "--qq", "PeerNick", "--wechat", "wxid_alice", "--json"],
]


@pytest.mark.parametrize("argv", WECHAT_CASES)
def test_every_wechat_subcommand_accepts_json(argv):
    from im_chatlog.wechat.cli import build_parser

    args = build_parser().parse_args(argv)
    assert args.json is True


@pytest.mark.parametrize("argv", QQNT_CASES)
def test_every_qqnt_subcommand_accepts_json(argv):
    from im_chatlog.qqnt.cli import build_parser

    args = build_parser().parse_args(argv)
    assert args.json is True


@pytest.mark.parametrize("argv", OPENCODE_CASES)
def test_every_opencode_subcommand_accepts_json(argv):
    from im_chatlog.opencode.cli import build_parser

    args = build_parser().parse_args(argv)
    assert args.json is True


@pytest.mark.parametrize("argv", MERGED_CASES)
def test_every_merged_subcommand_accepts_json(argv):
    from im_chatlog.merged.cli import build_parser

    args = build_parser().parse_args(argv)
    assert args.json is True


def test_root_cli_help(capsys):
    from im_chatlog.cli import main

    main(["--help"])
    output = capsys.readouterr().out
    assert "chatlog <目标>" in output
    assert "chatlog wechat" in output
    assert "chatlog qqnt" in output
    assert "chatlog opencode" in output
    assert "chatlog merged" in output


def test_root_cli_rejects_unknown_target(capsys):
    from im_chatlog.cli import main

    with pytest.raises(SystemExit) as exc:
        main(["unknown"])
    assert exc.value.code == 2
    assert "未知目标" in capsys.readouterr().err


@pytest.mark.parametrize("target", ["wechat", "qqnt", "opencode", "merged"])
def test_target_help_uses_unified_command_name(target, capsys):
    from im_chatlog.cli import main

    with pytest.raises(SystemExit) as exc:
        main([target, "--help"])
    assert exc.value.code == 0
    output = capsys.readouterr().out
    assert f"usage: chatlog {target}" in output
