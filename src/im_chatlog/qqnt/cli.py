# -*- coding: utf-8 -*-
"""QQ NT 数据提取与关系分析统一命令行工具 (Unified QQ NT CLI)

子命令:
    doctor  : 体检在线库与密钥，打印页数、WAL 状态与私聊规模
    contacts: 查看所有存在私聊记录的联系人概览
    recent  : 快速查看与指定联系人的最近 N 条私聊
    search  : 在聊天记录中检索关键词 (支持上下文窗口)
    rank    : 全局统计所有私聊联系人的消息总数排行榜
    analyze : 量化分析与联系人的沟通动力学 (字数比/响应延迟/追发频次/时空分布)
    export  : 导出聊天记录到本地文件 (支持 compact 紧凑 CSV、plain 文本、CSV、JSONL)

所有子命令都直接读取在线数据库，不生成明文副本。
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

# 保证从任意工作区路径调用时均能正确导入
PKG_ROOT = Path(__file__).resolve().parent
if str(PKG_ROOT) not in sys.path:
    sys.path.insert(0, str(PKG_ROOT))

try:
    import apsw

    from im_chatlog.db import DatabaseError
    from im_chatlog.qqnt.chat.excel_writer import QQChatExporter
    from im_chatlog.qqnt.chat.service import QQChatService
    from im_chatlog.qqnt.common.config import MESSAGE_DB, PROFILE_DB, QQConfigManager
    from im_chatlog.qqnt.common.contact_resolver import QQContactResolver
    from im_chatlog.qqnt.common.db_locator import QQNTLocator
    from im_chatlog.qqnt.common.time_utils import format_duration
    from im_chatlog.qqnt.db import QQStore
    from im_chatlog.qqnt.qzone.cli import add_qzone_subparser, handle_qzone
except ImportError:
    import apsw

    from im_chatlog.db import DatabaseError
    from chat.excel_writer import QQChatExporter
    from chat.service import QQChatService
    from common.config import MESSAGE_DB, PROFILE_DB, QQConfigManager
    from common.contact_resolver import QQContactResolver
    from common.db_locator import QQNTLocator
    from common.time_utils import format_duration
    from db import QQStore
    from qzone.cli import add_qzone_subparser, handle_qzone


def ensure_ready(verbose: bool = False) -> tuple[QQChatService, QQContactResolver]:
    """连接在线数据库并返回服务实例"""
    if verbose:
        print("[*] 正在连接 QQ NT 在线数据库 ...", flush=True)
    store = QQStore.from_config()
    resolver = QQContactResolver(store)
    resolver.load()
    service = QQChatService(store, resolver, my_uin=store.uin)
    return service, resolver


def _print_json(value) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def handle_doctor(args: argparse.Namespace) -> None:
    manager = QQConfigManager()
    switched = None
    if args.set_account is not None:
        try:
            uin, db_dir = QQNTLocator(manager).set_account(
                int(args.set_account) if args.set_account else None
            )
        except FileNotFoundError as exc:
            print(f"[错误] {exc}", file=sys.stderr)
            sys.exit(1)
        switched = {"uin": uin, "db_dir": str(db_dir)}
        if not args.json:
            print(f"[完成] 已切换账号 {uin}: {db_dir}")

    store = QQStore.from_config(config_manager=manager)
    warnings = []
    databases = []
    for name in (MESSAGE_DB, PROFILE_DB):
        if not store.path(name).is_file():
            databases.append({"name": name, "exists": False, "status": "missing"})
            continue
        try:
            database = store.database(name)
            status = database.status()
        except (DatabaseError, OSError, RuntimeError) as exc:
            databases.append({
                "name": name,
                "exists": True,
                "status": "error",
                "error": str(exc),
            })
            continue
        note_parts = []
        if status.blocked:
            note_parts.append("含锁字节页，引用它的查询会失败")
        if status.wal_ignored:
            note_parts.append("WAL 版本不符已忽略，实际页数未知")
        for note_part in note_parts:
            warnings.append(f"{name}: {note_part}")
        databases.append({
            "name": name,
            "exists": True,
            "status": "ok",
            "size_bytes": status.size_bytes,
            "page_count": status.page_count,
            "wal_pages": status.wal_pages,
            "wal_commits": status.wal_commits,
            "wal_stale": status.wal_stale,
            "blocked": status.blocked,
            "wal_ignored": status.wal_ignored,
            "warnings": note_parts,
        })

    started = time.time()
    peers_count = None
    latest_time = None
    peer_error = None
    if not store.path(MESSAGE_DB).is_file():
        warnings.append("nt_msg.db 缺失，跳过私聊联系人统计")
    else:
        service = QQChatService(store, QQContactResolver(store), my_uin=store.uin)
        try:
            peers = service.get_c2c_peers()
            peers_count = len(peers)
            latest_time = peers[0]["last_time_str"] if peers else None
        except (DatabaseError, apsw.Error, RuntimeError) as exc:
            peer_error = str(exc)
            warnings.append(f"私聊联系人统计失败: {exc}")
    elapsed = time.time() - started

    if args.json:
        _print_json({
            "uin": store.uin,
            "db_dir": str(store.db_dir),
            "databases": databases,
            "peers_count": peers_count,
            "latest_time": latest_time,
            "elapsed_seconds": round(elapsed, 2),
            "warnings": warnings,
            "switched": switched,
        })
        return

    print("=" * 72)
    print("QQ NT 在线库体检")
    print("=" * 72)
    print(f"账号    : {store.uin}")
    print(f"数据目录: {store.db_dir}")
    print("-" * 72)
    print(f"{'库':<20}{'大小':>10}{'页数':>10}{'WAL页':>8}{'提交':>6}{'陈旧帧':>8}  状态")
    for record in databases:
        if record["status"] == "missing":
            print(f"{record['name']:<20}{'缺失':>10}  跳过")
        elif record["status"] == "error":
            print(f"{record['name']:<20}{'无法打开':>10}  {record['error']}")
        else:
            note = "  ".join(record["warnings"])
            print(
                f"{record['name']:<20}{record['size_bytes'] / 1048576:>9.1f}M"
                f"{record['page_count']:>10}{record['wal_pages']:>8}{record['wal_commits']:>6}"
                f"{record['wal_stale']:>8}  {note}"
            )
    print("-" * 72)
    if not store.path(MESSAGE_DB).is_file():
        print("私聊联系人: nt_msg.db 缺失，跳过")
    elif peer_error is not None:
        print(f"私聊联系人: 统计失败 {peer_error}")
    else:
        print(
            f"私聊联系人: {peers_count} 位，最近互动: "
            f"{latest_time if latest_time else '(无)'}"
        )
        print(f"统计耗时  : {elapsed:.2f}s (仅解密实际命中的页)")
    print("=" * 72)


def handle_contacts(args: argparse.Namespace) -> None:
    service, resolver = ensure_ready(verbose=False)
    peers = service.get_c2c_peers()

    if args.json:
        print(json.dumps(peers, ensure_ascii=False, indent=2))
        return

    print("=" * 60)
    print(f"私聊联系人列表 (共 {len(peers)} 位)")
    print("=" * 60)
    print(f"{'QQ 号':<12} {'显示名称':<20} {'消息数':<8} {'最后互动时间'}")
    print("-" * 60)
    for p in peers:
        print(f"{p['peer_uin']:<12} {p['display_name'][:18]:<20} {p['message_count']:<8} {p['last_time_str']}")
    print("=" * 60)


def handle_recent(args: argparse.Namespace) -> None:
    service, resolver = ensure_ready(verbose=False)
    target = resolver.resolve_target(args.contact)
    target_uin = target.uin if target else (int(args.contact) if str(args.contact).isdigit() else None)

    if not target_uin:
        print(f"[错误] 未能识别联系人: {args.contact}", file=sys.stderr)
        sys.exit(1)

    display_name = target.display_name if target else str(target_uin)
    messages = service.get_recent(target_uin, limit=args.limit)

    if args.json:
        out = {
            "contact": {
                "uin": target_uin,
                "display_name": display_name,
                "nick": target.nick if target else "",
                "remark": target.remark if target else ""
            },
            "count": len(messages),
            "messages": [
                {
                    "msg_id": m.msg_id,
                    "time": m.time_str,
                    "sender": m.sender_name,
                    "is_self": m.is_self,
                    "text": m.display_text,
                    "char_count": m.char_count
                }
                for m in messages
            ]
        }
        print(json.dumps(out, ensure_ascii=False, indent=2))
        return

    print("=" * 60)
    print(f"最近消息: {display_name} ({target_uin}) - 共展示 {len(messages)} 条")
    print("=" * 60)
    for m in messages:
        t = m.time_str
        s = m.sender_name
        c = m.display_text
        if len(c) > 120:
            c = c[:115] + "..."
        print(f"[{t}] {s}: {c}")
    print("=" * 60)


def handle_search(args: argparse.Namespace) -> None:
    service, resolver = ensure_ready(verbose=False)
    target_uin = None
    if args.contact:
        target = resolver.resolve_target(args.contact)
        target_uin = target.uin if target else (int(args.contact) if str(args.contact).isdigit() else None)

    results = service.search_messages(
        query=args.query,
        peer_uin=target_uin,
        context_window=args.context,
        max_results=args.limit
    )

    if args.json:
        serializable = []
        for r in results:
            target_msg = r["target"]
            serializable.append({
                "peer_uin": target_msg.peer_uin,
                "display_name": resolver.get_display_name(target_msg.peer_uin),
                "match": {
                    "time": target_msg.time_str,
                    "sender": target_msg.sender_name,
                    "text": target_msg.display_text
                },
                "context": [
                    {
                        "time": m.time_str,
                        "sender": m.sender_name,
                        "text": m.display_text
                    }
                    for m in r["context"]
                ]
            })
        print(json.dumps(serializable, ensure_ascii=False, indent=2))
        return

    print("=" * 60)
    print(f"检索关键词: '{args.query}' (命中 {len(results)} 条)")
    print("=" * 60)
    for idx, r in enumerate(results, 1):
        target_msg = r["target"]
        peer_name = resolver.get_display_name(target_msg.peer_uin)
        print(f"--- [命中 #{idx}] 联系人: {peer_name} ({target_msg.peer_uin}) ---")
        for m in r["context"]:
            is_match = (m.msg_id == target_msg.msg_id)
            prefix = ">> " if is_match else "   "
            c = m.display_text
            if len(c) > 120 and not is_match:
                c = c[:115] + "..."
            print(f"{prefix}[{m.time_str}] {m.sender_name}: {c}")
    print("=" * 60)


def handle_rank(args: argparse.Namespace) -> None:
    service, resolver = ensure_ready(verbose=False)
    ranking = service.get_ranking(top_n=args.limit)

    if args.json:
        print(json.dumps(ranking, ensure_ascii=False, indent=2))
        return

    print("=" * 60)
    print(f"QQ NT 私聊活跃度排行榜 (Top {len(ranking)})")
    print("=" * 60)
    print(f"{'排名':<6} {'QQ 号':<12} {'联系人':<20} {'消息总数':<10} {'最后互动时间'}")
    print("-" * 60)
    for idx, p in enumerate(ranking, 1):
        print(
            f"{idx:<6} {p['peer_uin']:<12} {p['display_name'][:18]:<20} "
            f"{p['message_count']:<10} {p['last_time_str']}"
        )
    print("=" * 60)


def handle_analyze(args: argparse.Namespace) -> None:
    service, resolver = ensure_ready(verbose=False)
    target = resolver.resolve_target(args.contact)
    target_uin = target.uin if target else (int(args.contact) if str(args.contact).isdigit() else None)

    if not target_uin:
        print(f"[错误] 未能识别联系人: {args.contact}", file=sys.stderr)
        sys.exit(1)

    res = service.analyze_relationship(target_uin)

    if args.output:
        out_p = Path(args.output).resolve()
        out_p.parent.mkdir(parents=True, exist_ok=True)
        with open(out_p, "w", encoding="utf-8") as f:
            json.dump(res, f, ensure_ascii=False, indent=2)
        if not args.json:
            print(f"[完成] 分析结果已保存至: {out_p}")

    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
        return

    meta = res["metadata"]
    vol = res["volume_metrics"]
    lat = res["latency_metrics"]
    burst = res["burst_metrics"]

    print("=" * 60)
    print(f"关系动力学量化报告: {meta['display_name']} ({meta['peer_uin']})")
    print("=" * 60)
    print(f"时间跨度: {meta['first_msg_time']} 至 {meta['last_msg_time']} (约 {meta['time_span_days']} 天)")
    print("-" * 60)
    print("【消息与字数平衡性】")
    print(
        f"  - 消息总数: {vol['total_messages']} 条 "
        f"(我方: {vol['my_messages']}, 对方: {vol['peer_messages']}, 条数比: {vol['message_ratio']})"
    )
    print(
        f"  - 手打字符: {vol['total_chars']} 字 "
        f"(我方: {vol['my_chars']}, 对方: {vol['peer_chars']}, 字数比: {vol['char_ratio']})"
    )
    print(f"  - 单条均长: 我方 {vol['my_avg_chars_per_msg']} 字/条, 对方 {vol['peer_avg_chars_per_msg']} 字/条")
    print("-" * 60)
    print("【响应延迟中位数】")
    me_latency = lat["me"]
    peer_latency = lat["peer"]
    print(
        f"  - 我方回复延迟: 全天 {format_duration(me_latency['median_delay_sec'])}, "
        f"工作段 {format_duration(me_latency['daytime_median_delay_sec'])}, "
        f"晚间 {format_duration(me_latency['nighttime_median_delay_sec'])}"
    )
    print(
        f"  - 对方回复延迟: 全天 {format_duration(peer_latency['median_delay_sec'])}, "
        f"工作段 {format_duration(peer_latency['daytime_median_delay_sec'])}, "
        f"晚间 {format_duration(peer_latency['nighttime_median_delay_sec'])}"
    )
    print("-" * 60)
    print("【连续发言与主动追发】")
    print(
        f"  - 停顿 30 分钟后主动追发次数: 我方 {burst['my_follow_ups_after_30min']} 次, "
        f"对方 {burst['peer_follow_ups_after_30min']} 次"
    )
    print(
        f"  - 单次最大连续发送消息数: 我方 {burst['my_max_consecutive_messages']} 条, "
        f"对方 {burst['peer_max_consecutive_messages']} 条"
    )
    print("=" * 60)


def handle_export(args: argparse.Namespace) -> None:
    service, resolver = ensure_ready(verbose=False)
    target = resolver.resolve_target(args.contact)
    target_uin = target.uin if target else (int(args.contact) if str(args.contact).isdigit() else None)

    if not target_uin:
        print(f"[错误] 未能识别联系人: {args.contact}", file=sys.stderr)
        sys.exit(1)

    display_name = target.display_name if target else str(target_uin)
    messages = service.get_recent(target_uin, limit=999999)

    out_format = args.format.lower()
    if args.output:
        out_path = Path(args.output).resolve()
    else:
        cfg = QQConfigManager()
        if out_format in {"compact", "csv"}:
            ext = ".csv"
        elif out_format == "jsonl":
            ext = ".jsonl"
        else:
            ext = ".txt"
        out_path = cfg.get_output_dir() / f"{target_uin}_{display_name}{ext}"

    compact_result = None
    summary_path = None
    if out_format == "compact":
        p, summary_path, compact_result = QQChatExporter.export_compact(
            messages,
            out_path,
            session_minutes=args.session_gap,
        )
    elif out_format == "plain":
        p = QQChatExporter.export_plain(messages, out_path)
    elif out_format == "csv":
        p = QQChatExporter.export_csv(messages, out_path)
    else:
        p = QQChatExporter.export_jsonl(messages, out_path)

    if args.json:
        payload = {
            "contact": {"uin": target_uin, "display_name": display_name},
            "format": out_format,
            "count": len(messages),
            "output_file": str(p),
        }
        if compact_result is not None:
            payload["summary_file"] = str(summary_path) if summary_path is not None else None
            payload["summary"] = compact_result.summary
        _print_json(payload)
        return

    print(f"[完成] 已导出 {len(messages)} 条聊天记录至: {p}")
    if summary_path is not None:
        print(f"[完成] 会话切分摘要已保存至: {summary_path}")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="chatlog qqnt",
        description="QQ NT 本地聊天数据库提取与关系分析工具集 (QQ NT Toolkit)",
    )
    subparsers = parser.add_subparsers(dest="subcommand", required=True, help="可用操作模块")

    # 1. doctor
    doctor_p = subparsers.add_parser("doctor", help="体检在线库与密钥 (不生成副本)")
    doctor_p.add_argument(
        "--set-account", nargs="?", const="", default=None,
        help="显式切换账号并写入配置，可指定 QQ 号，缺省取第一个发现的账号",
    )
    doctor_p.add_argument("--json", action="store_true", help="以结构化 JSON 输出体检结果")

    # 2. contacts
    contacts_p = subparsers.add_parser("contacts", help="查看所有存在私聊记录的联系人")
    contacts_p.add_argument("--json", action="store_true", help="以 JSON 格式输出")

    # 3. recent
    recent_p = subparsers.add_parser("recent", help="快速查看与指定联系人的最近 N 条私聊")
    recent_p.add_argument("-c", "--contact", required=True, help="目标联系人 (QQ号/备注/昵称)")
    recent_p.add_argument("-n", "--limit", type=int, default=20, help="显示消息条数 (默认 20)")
    recent_p.add_argument("--json", action="store_true", help="以结构化 JSON 输出")

    # 4. search
    search_p = subparsers.add_parser("search", help="检索聊天记录关键词")
    search_p.add_argument("-q", "--query", required=True, help="关键词")
    search_p.add_argument("-c", "--contact", default=None, help="限定联系人 (QQ号/备注/昵称)")
    search_p.add_argument("-C", "--context", type=int, default=0, help="上下文消息条数")
    search_p.add_argument("-n", "--limit", type=int, default=50, help="最大返回匹配数 (默认 50)")
    search_p.add_argument("--json", action="store_true", help="以结构化 JSON 输出")

    # 5. rank
    rank_p = subparsers.add_parser("rank", help="私聊活跃度排行榜")
    rank_p.add_argument("-n", "--limit", type=int, default=15, help="榜单条数 (默认 15)")
    rank_p.add_argument("--json", action="store_true", help="以结构化 JSON 输出")

    # 6. analyze
    analyze_p = subparsers.add_parser("analyze", help="量化分析与联系人的沟通动力学指标")
    analyze_p.add_argument("-c", "--contact", required=True, help="目标联系人 (QQ号/备注/昵称)")
    analyze_p.add_argument("-o", "--output", default=None, help="将指标报表保存为 JSON 文件")
    analyze_p.add_argument("--json", action="store_true", help="以结构化 JSON 输出")

    # 7. export
    export_p = subparsers.add_parser("export", help="导出聊天记录到本地文件")
    export_p.add_argument("-c", "--contact", required=True, help="目标联系人 (QQ号/备注/昵称)")
    export_p.add_argument(
        "--format", choices=["compact", "plain", "csv", "jsonl"], default="compact",
        help="导出格式: compact(默认, 会话分片与相对时间) / plain(旧版逐行文本) / csv / jsonl",
    )
    export_p.add_argument("--session-gap", type=int, default=30, help="compact 会话切分间隔分钟数 (默认 30)")
    export_p.add_argument("-o", "--output", default=None, help="输出文件路径")
    export_p.add_argument("--json", action="store_true", help="以结构化 JSON 输出导出结果")

    # 8. qzone
    add_qzone_subparser(subparsers)

    return parser


def main(argv: list[str] | None = None) -> None:
    # 强制控制台输出使用 UTF-8
    if sys.stdout.encoding != "utf-8":
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except AttributeError:
            pass

    parser = build_parser()
    args = parser.parse_args(argv)

    handlers = {
        "doctor": handle_doctor,
        "contacts": handle_contacts,
        "recent": handle_recent,
        "search": handle_search,
        "rank": handle_rank,
        "analyze": handle_analyze,
        "export": handle_export,
        "qzone": handle_qzone,
    }

    handler = handlers.get(args.subcommand)
    if handler is None:
        parser.print_help()
        return
    try:
        handler(args)
    except (DatabaseError, OSError, ValueError) as exc:
        print(f"[错误] {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
