# -*- coding: utf-8 -*-
"""chatlog qqnt qzone 命令行入口"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

from .auth import (
    clear_session,
    default_session_path,
    load_session,
    parse_cookie_file,
    parse_cookie_string,
    save_session,
    session_from_cookies,
)
from .errors import QzoneError


def _print_json(value: Any) -> None:
    print(json.dumps(value, ensure_ascii=False, indent=2))


def add_json_flag(parser: argparse.ArgumentParser, suppress: bool = False) -> None:
    kwargs: dict[str, Any] = {"action": "store_true", "help": "以结构化 JSON 输出"}
    if suppress:
        kwargs["default"] = argparse.SUPPRESS
    parser.add_argument("--json", **kwargs)


def add_qzone_subparser(subparsers: Any) -> argparse.ArgumentParser:
    """在 chatlog qqnt 下注册 qzone 子命令组。"""
    qzone_p = subparsers.add_parser(
        "qzone",
        help="QQ 空间动态只读导出、登录态管理与离线 HTML 生成",
    )
    qzone_p.add_argument("-c", "-t", "--contact", "--target", dest="contact",
                         default=None, help="目标联系人 (QQ号/备注/昵称)")
    qzone_p.add_argument("--uin", default=None, help="直接指定目标 QQ 号")
    qzone_p.add_argument("--self", dest="self_only", action="store_true", help="导出当前登录账号的空间")
    qzone_p.add_argument("--all", dest="include_all", action="store_true", help="导出好友动态流中的全部可见说说")
    qzone_p.add_argument("-s", "--since", "--start", dest="since", default=None,
                         help="起始日期 (例如 2026-01-01)")
    qzone_p.add_argument("-u", "-e", "--until", "--end", dest="until", default=None,
                         help="截止日期 (例如 2026-12-31)")
    qzone_p.add_argument("-n", "--limit", type=int, default=None, help="最多返回条数")
    qzone_p.add_argument("--max-pages", type=int, default=20, help="最大翻页数 (默认 20)")
    qzone_p.add_argument("--with-likes", action="store_true",
                         help="逐条调用统计接口补全点赞名单、点赞数与浏览数")
    qzone_p.add_argument("--download-media", action="store_true", help="下载图片与视频到输出目录")
    qzone_p.add_argument("-o", "--output-dir", "--out-dir", dest="output_dir", default=None,
                         help="输出目录 (HTML 与媒体)")
    qzone_p.add_argument("--out-name", default=None, help="指定生成的 HTML 文件名")
    qzone_p.add_argument("--cookie", default=None, help="本次命令使用的临时 Cookie 字符串")
    qzone_p.add_argument("--cookie-file", default=None, help="从文件读取临时 Cookie")
    qzone_p.add_argument("--session-file", default=None, help="指定本地会话文件路径")
    qzone_p.add_argument("--timeout", type=float, default=15.0, help="HTTP 超时秒数")
    qzone_p.add_argument("--delay", type=float, default=0.6, help="请求间隔秒数")
    add_json_flag(qzone_p)

    qzone_sub = qzone_p.add_subparsers(dest="qzone_command")

    login_p = qzone_sub.add_parser("login", help="保存或扫码获取 QQ 空间登录态")
    login_p.add_argument("--cookie", default=None, help="Cookie 字符串")
    login_p.add_argument("--cookie-file", default=None, help="Cookie 文件路径")
    login_p.add_argument("--qr", action="store_true", help="使用手机 QQ 扫码登录，不使用 Playwright")
    login_p.add_argument("--session-file", default=None, help="指定本地会话文件路径")
    add_json_flag(login_p, suppress=True)

    status_p = qzone_sub.add_parser("status", help="查看 QQ 空间登录态")
    status_p.add_argument("--session-file", default=None, help="指定本地会话文件路径")
    status_p.add_argument("--probe", action="store_true", help="发起一次轻量网络请求验证登录态")
    status_p.add_argument("--timeout", type=float, default=15.0, help="HTTP 超时秒数")
    add_json_flag(status_p, suppress=True)

    logout_p = qzone_sub.add_parser("logout", help="删除本地 QQ 空间登录态")
    logout_p.add_argument("--session-file", default=None, help="指定本地会话文件路径")
    add_json_flag(logout_p, suppress=True)
    return qzone_p


def _load_session_for_query(args: argparse.Namespace):
    if args.cookie:
        return session_from_cookies(parse_cookie_string(args.cookie))
    if getattr(args, "cookie_file", None):
        return session_from_cookies(parse_cookie_file(args.cookie_file))
    return load_session(getattr(args, "session_file", None))


def _handle_login(args: argparse.Namespace) -> None:
    session_file = getattr(args, "session_file", None)
    if args.cookie:
        session = session_from_cookies(parse_cookie_string(args.cookie))
    elif args.cookie_file:
        session = session_from_cookies(parse_cookie_file(args.cookie_file))
    else:
        from .login import login_with_qr

        session = login_with_qr(session_file=session_file, quiet=False)
    saved_path = save_session(session, session_file)
    result = {
        "ok": True,
        "uin": session.uin,
        "session_file": str(saved_path),
        "updated_at": session.updated_at,
        "has_p_skey": bool(session.cookies.get("p_skey")),
        "has_skey": bool(session.cookies.get("skey")),
    }
    if args.json:
        _print_json(result)
        return
    print(f"[完成] QQ 空间登录态已保存: {saved_path}")
    print(f"账号: {session.uin}")


def _handle_status(args: argparse.Namespace) -> None:
    result: dict[str, Any] = {"configured": False, "probe": None}
    try:
        session = load_session(getattr(args, "session_file", None))
    except QzoneError as exc:
        result["error"] = str(exc)
        session = None
    if session is not None:
        result.update({
            "configured": True,
            "uin": session.uin,
            "session_file": str(getattr(args, "session_file", None) or default_session_path()),
            "has_p_skey": bool(session.cookies.get("p_skey")),
            "has_skey": bool(session.cookies.get("skey")),
            "updated_at": session.updated_at,
        })
        if args.probe:
            from .client import QzoneClient

            try:
                with QzoneClient(session, timeout=args.timeout, delay=0.0) as client:
                    probed = client.probe()
                result["probe"] = {"ok": True, **probed}
            except QzoneError as exc:
                result["probe"] = {"ok": False, "error": str(exc)}
    if args.json:
        _print_json(result)
        return
    if not result["configured"]:
        print("QQ 空间登录态: 未配置")
        if result.get("error"):
            print(f"错误: {result['error']}")
        return
    print(f"QQ 空间登录态: 已配置，账号 {result['uin']}")
    print(f"会话文件: {result.get('session_file') or ''}")
    if args.probe:
        probe = result.get("probe") or {}
        if probe.get("ok"):
            print("登录态探测: 正常")
        else:
            print(f"登录态探测: 失败 - {probe.get('error', '未知错误')}")


def _handle_logout(args: argparse.Namespace) -> None:
    deleted = clear_session(getattr(args, "session_file", None))
    if args.json:
        _print_json({"ok": True, "deleted": deleted})
        return
    print("已删除本地 QQ 空间登录态" if deleted else "本地没有 QQ 空间登录态")


def _try_load_resolver():
    try:
        from ..common.contact_resolver import QQContactResolver
        from ..db import QQStore

        store = QQStore.from_config()
        resolver = QQContactResolver(store)
        resolver.load()
        return resolver
    except Exception:
        return None


def _resolve_contact(contact: str):
    resolver = _try_load_resolver()
    if resolver is None:
        if str(contact).strip().isdigit():
            return None, None
        raise ValueError(f"无法读取 QQ 联系人库以解析联系人: {contact}")
    target = resolver.resolve_target(contact)
    if target is None:
        if str(contact).strip().isdigit():
            return resolver, None
        raise ValueError(f"未能识别联系人: {contact}")
    return resolver, target


def _handle_query(args: argparse.Namespace) -> None:
    from .client import QzoneClient
    from .renderer import write_qzone_html
    from .service import QzoneService

    session = _load_session_for_query(args)
    if session is None:
        raise ValueError(
            "未找到 QQ 空间登录态，请先执行 chatlog qqnt qzone login --cookie \"...\" "
            "或 chatlog qqnt qzone login --qr"
        )

    has_target = bool(args.contact or args.uin or args.self_only)
    if args.include_all and has_target:
        raise ValueError("--all 不能与 -c、--uin、--self 同时使用")

    resolver = None
    target_uin: str | None = None
    profile: dict[str, Any] | None = None
    if args.include_all:
        resolver = _try_load_resolver()
    elif args.self_only or not has_target:
        target_uin = session.uin
        resolver = _try_load_resolver()
        if resolver is not None:
            contact = resolver.get_by_uin(target_uin)
            if contact is not None:
                profile = {
                    "uin": str(contact.uin),
                    "display_name": contact.display_name,
                    "nickname": contact.nick,
                    "remark": contact.remark,
                }
    elif args.uin:
        target_uin = str(args.uin).strip()
        resolver = _try_load_resolver()
        if resolver is not None:
            contact = resolver.get_by_uin(target_uin)
            if contact is not None:
                profile = {
                    "uin": str(contact.uin),
                    "display_name": contact.display_name,
                    "nickname": contact.nick,
                    "remark": contact.remark,
                }
    else:
        resolver, contact = _resolve_contact(args.contact)
        if contact is not None:
            target_uin = str(contact.uin)
            profile = {
                "uin": str(contact.uin),
                "display_name": contact.display_name,
                "nickname": contact.nick,
                "remark": contact.remark,
            }
        else:
            target_uin = str(args.contact).strip()

    if target_uin is not None and not target_uin.isdigit():
        raise ValueError(f"目标 QQ 号无效: {target_uin}")

    out_dir = (
        Path(args.output_dir).expanduser().resolve()
        if args.output_dir
        else (Path.cwd() / "exports" / "qzone")
    )
    service_output_dir = out_dir if (args.download_media or not args.json) else None

    with QzoneClient(session, timeout=args.timeout, delay=args.delay) as client:
        with QzoneService(session, resolver=resolver, client=client) as service:
            payload = service.collect(
                target_uin=target_uin,
                include_all=args.include_all,
                since=args.since,
                until=args.until,
                limit=args.limit,
                max_pages=args.max_pages,
                with_likes=args.with_likes,
                download_media=args.download_media,
                output_dir=service_output_dir,
                profile=profile,
                quiet=bool(args.json),
            )

    if args.json:
        _print_json(payload)
        return

    html_path = write_qzone_html(payload, out_dir, args.out_name)
    target = payload.get("target") or {}
    title = target.get("display_name") or target.get("uin") or "好友动态"
    print("=" * 60)
    print(f"QQ 空间动态: {title} - 共 {payload.get('count', 0)} 条")
    print("=" * 60)
    for item in payload.get("items") or []:
        text = (item.get("text") or "").replace("\n", " ")
        if len(text) > 100:
            text = text[:97] + "..."
        print(f"[{item.get('datetime') or '时间未知'}] {item.get('display_name')}: {text}")
    if payload.get("warnings"):
        for warning in payload["warnings"]:
            print(f"[警告] {warning}")
    print(f"[完成] 已生成 HTML: {html_path}")
    if args.download_media:
        print(f"媒体文件: {payload.get('media_count', 0)} 个，输出目录: {out_dir}")


def handle_qzone(args: argparse.Namespace) -> None:
    """分发 qzone 子命令，并统一输出错误。"""
    try:
        command = getattr(args, "qzone_command", None)
        if command == "login":
            _handle_login(args)
        elif command == "status":
            _handle_status(args)
        elif command == "logout":
            _handle_logout(args)
        else:
            _handle_query(args)
    except (QzoneError, ValueError, OSError) as exc:
        if getattr(args, "json", False):
            print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        else:
            print(f"[错误] {exc}", file=sys.stderr)
        sys.exit(1)
