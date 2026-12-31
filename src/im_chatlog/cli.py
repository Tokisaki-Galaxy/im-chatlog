# -*- coding: utf-8 -*-
"""im-chatlog 统一命令行入口。

用法:
    chatlog wechat <子命令> [参数]
    chatlog qqnt <子命令> [参数]
    chatlog opencode <子命令> [参数]
    chatlog merged <子命令> [参数]
"""

from __future__ import annotations

import sys

HELP_TEXT = """usage: chatlog <目标> <子命令> [参数]

目标:
  wechat    微信聊天记录与朋友圈
  qqnt      QQ NT 聊天记录
  opencode  OpenCode V2 会话检索
  merged    合并 QQ 与微信私聊并导出

示例:
  chatlog wechat recent -c "张三" -n 20 --json
  chatlog qqnt doctor --json
  chatlog opencode search -q "关键词" --json
  chatlog merged export -c "张三" -s 2026-12-23 -u 2026-12-26 -o merged.csv

查看目标子命令:
  chatlog <目标> --help
"""


def main(argv: list[str] | None = None) -> None:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args or args[0] in ("-h", "--help"):
        print(HELP_TEXT, end="")
        return
    if args[0] in ("-V", "--version"):
        from . import __version__

        print(__version__)
        return

    target = args[0]
    rest = args[1:]
    if target == "wechat":
        from .wechat.cli import main as tool_main
    elif target == "qqnt":
        from .qqnt.cli import main as tool_main
    elif target == "opencode":
        from .opencode.cli import main as tool_main
    elif target == "merged":
        from .merged.cli import main as tool_main
    elif target == "merge":
        print("[错误] 未知目标: merge。你是不是想用 merged？", file=sys.stderr)
        sys.exit(2)
    else:
        print(
            f"[错误] 未知目标: {target}，可选目标为 wechat、qqnt、opencode、merged",
            file=sys.stderr,
        )
        sys.exit(2)

    tool_main(rest)


if __name__ == "__main__":
    main()
