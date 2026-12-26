# -*- coding: utf-8 -*-
"""chatlog merged 命令行入口。"""

from __future__ import annotations

import argparse
import json
import sys

from im_chatlog.db import DatabaseError

from .service import MergeExportService


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="chatlog merged",
        description="合并 QQ 与微信私聊记录并按时间线导出",
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True, help="可用操作模块")

    export_p = subparsers.add_parser("export", help="按时间线合并导出 QQ 与微信私聊")
    export_p.add_argument(
        "-c", "-t", "--contact", "--target", dest="contact", default=None,
        help="同时用于 QQ 与微信的联系人名称/ID",
    )
    export_p.add_argument(
        "--qq", "--qq-contact", "--qq-target", dest="qq_contact", default=None,
        help="单独指定 QQ 联系人，覆盖 -c 的 QQ 侧",
    )
    export_p.add_argument(
        "--wechat", "--wechat-contact", "--wechat-target", dest="wechat_contact", default=None,
        help="单独指定微信联系人，覆盖 -c 的微信侧",
    )
    export_p.add_argument(
        "-s", "--since", "--start", dest="since", default=None,
        help="起始时间，支持 YYYY-MM-DD 或精确到秒",
    )
    export_p.add_argument(
        "-u", "-e", "--until", "--end", dest="until", default=None,
        help="截止时间，支持 YYYY-MM-DD 或精确到秒",
    )
    export_p.add_argument(
        "--format", choices=["csv", "jsonl", "compact"], default="csv",
        help="输出格式: csv(默认)、jsonl 或 compact 紧凑 CSV",
    )
    export_p.add_argument(
        "--session-gap", type=int, default=30,
        help="compact 格式的会话切分间隔分钟数 (默认 30)",
    )
    export_p.add_argument(
        "--compact-summary", action=argparse.BooleanOptionalAction, default=True,
        help="compact 格式是否生成摘要文本 (默认生成)",
    )
    export_p.add_argument(
        "-o", "--output", "--output-file", dest="output", default=None,
        help="输出文件路径 (默认当前目录)",
    )
    export_p.add_argument(
        "-d", "--db-dir", "--wechat-db-dir", dest="wechat_db_dir", default=None,
        help="微信在线 db_storage 目录 (默认从配置读取)",
    )
    export_p.add_argument("--json", action="store_true", help="以结构化 JSON 输出导出摘要")
    return parser


def handle_export(args: argparse.Namespace) -> None:
    service = MergeExportService(wechat_db_dir=args.wechat_db_dir)
    result = service.export(
        contact=args.contact,
        qq_contact=args.qq_contact,
        wechat_contact=args.wechat_contact,
        since=args.since,
        until=args.until,
        output=args.output,
        fmt=args.format,
        session_minutes=args.session_gap,
        include_summary=args.compact_summary,
    )

    if args.json:
        print(json.dumps(result.to_dict(), ensure_ascii=False, indent=2))
        return

    counts = result.platform_counts
    window = result.window
    print("=" * 60)
    print(f"合并完成: 共 {len(result.messages)} 条 (QQ {counts['qq']} 条, 微信 {counts['wechat']} 条)")
    if window["since"] or window["until"]:
        print(f"时间范围: {window['since'] or '(不限)'} 至 {window['until'] or '(不限)'}")
    print(f"输出格式: {result.output_format}")
    print(f"输出文件: {result.output_file}")
    if result.summary_file is not None:
        print(f"摘要文件: {result.summary_file}")
    print("=" * 60)


def main(argv: list[str] | None = None) -> None:
    if sys.stdout.encoding != "utf-8":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except AttributeError:
            pass

    parser = build_parser()
    args = parser.parse_args(argv)
    if args.subcommand == "export":
        try:
            handle_export(args)
        except (DatabaseError, OSError, ValueError) as exc:
            print(f"[错误] {exc}", file=sys.stderr)
            sys.exit(1)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
