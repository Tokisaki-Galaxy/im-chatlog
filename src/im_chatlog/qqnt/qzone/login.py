# -*- coding: utf-8 -*-
"""QQ 空间纯 HTTP 二维码登录

参考 Maizone 与 qq_zone_api 的 ptlogin2 协议实现，不需要 Playwright 或浏览器驱动。
"""

from __future__ import annotations

import re
import sys
import time
from pathlib import Path
from typing import Callable
from urllib.parse import parse_qs, urlparse

import httpx

from .auth import AUTH_COOKIE_KEYS, QzoneSession, normalize_uin
from .client import USER_AGENT
from .errors import QzoneAuthError, QzoneNetworkError

QR_SHOW_URL = "https://ssl.ptlogin2.qq.com/ptqrshow"
QR_LOGIN_URL = "https://ssl.ptlogin2.qq.com/ptqrlogin"
LOGIN_SUCCESS_URL = "https://qzs.qq.com/qzone/v5/loginsucc.html?para=izone"


def calc_ptqrtoken(qrsig: str) -> int:
    """二维码轮询 token 算法，注意初值为 0。"""
    value = 0
    for char in qrsig:
        value += (value << 5) + ord(char)
    return value & 0x7FFFFFFF


def _parse_ptuicb(text: str) -> list[str]:
    match = re.search(r"ptuiCB\((.*)\)", text, re.S)
    if not match:
        return []
    args = re.findall(r"'((?:\\.|[^'])*)'", match.group(1))
    return [arg.replace("\\x26", "&").replace("\\/", "/") for arg in args]


def _extract_qrsig(response: httpx.Response) -> str:
    qrsig = response.cookies.get("qrsig")
    if qrsig:
        return qrsig
    set_cookie = response.headers.get("set-cookie", "")
    match = re.search(r"qrsig=([^;]+)", set_cookie)
    return match.group(1) if match else ""


def login_with_qr(
    session_path: Path | str | None = None,
    timeout_seconds: int = 120,
    poll_interval: float = 2.0,
    quiet: bool = False,
    on_qr: Callable[[Path], None] | None = None,
) -> QzoneSession:
    """通过手机 QQ 扫码完成登录，返回并保存会话。"""
    qr_path = Path(session_path).expanduser().with_name("qzone_qr.png") if session_path else (
        Path.home() / ".config" / "im-chatlog" / "qzone_qr.png"
    )
    qr_path.parent.mkdir(parents=True, exist_ok=True)

    try:
        with httpx.Client(timeout=15.0, follow_redirects=False) as client:
            show_params = {
                "appid": 549000912,
                "e": 2,
                "l": "M",
                "s": 3,
                "d": 72,
                "v": 4,
                "t": time.time(),
                "daid": 5,
                "pt_3rd_aid": 0,
            }
            response = client.get(
                QR_SHOW_URL,
                params=show_params,
                headers={"User-Agent": USER_AGENT},
            )
            if response.status_code != 200:
                raise QzoneNetworkError(f"获取登录二维码失败: HTTP {response.status_code}")
            qrsig = _extract_qrsig(response)
            if not qrsig:
                raise QzoneAuthError("登录二维码响应缺少 qrsig")
            qr_path.write_bytes(response.content)
            if on_qr:
                on_qr(qr_path)
            if not quiet:
                print(f"[提示] 二维码已保存至: {qr_path}", file=sys.stderr)
                print("[提示] 请使用手机 QQ 扫描二维码并确认登录", file=sys.stderr)

            ptqrtoken = calc_ptqrtoken(qrsig)
            deadline = time.monotonic() + max(timeout_seconds, 10)
            while time.monotonic() < deadline:
                time.sleep(poll_interval)
                action = f"0-0-{int(time.time() * 1000)}"
                poll_params = {
                    "u1": LOGIN_SUCCESS_URL,
                    "ptqrtoken": ptqrtoken,
                    "ptredirect": 0,
                    "h": 1,
                    "t": 1,
                    "g": 1,
                    "from_ui": 1,
                    "ptlang": 2052,
                    "action": action,
                    "js_ver": 20032614,
                    "js_type": 1,
                    "login_sig": "",
                    "pt_uistyle": 40,
                    "aid": 549000912,
                    "daid": 5,
                }
                poll = client.get(
                    QR_LOGIN_URL,
                    params=poll_params,
                    cookies={"qrsig": qrsig},
                    headers={"User-Agent": USER_AGENT, "Referer": "https://xui.ptlogin2.qq.com/"},
                )
                text = poll.text
                args = _parse_ptuicb(text)
                status = args[0] if args else ""
                if "二维码已失效" in text or status == "65":
                    raise QzoneAuthError("登录二维码已失效，请重新执行 login")
                if "用户取消登录" in text:
                    raise QzoneAuthError("用户取消了登录")
                if "登录成功" not in text and status != "0":
                    continue
                redirect_url = args[2] if len(args) > 2 else ""
                if not redirect_url:
                    raise QzoneAuthError("登录成功响应缺少跳转地址")
                cookies = _complete_login(redirect_url, qrsig)
                uin = cookies.get("uin") or cookies.get("p_uin") or _uin_from_url(redirect_url)
                session = QzoneSession(uin=normalize_uin(uin), cookies=cookies)
                session.validate()
                try:
                    qr_path.unlink()
                except OSError:
                    pass
                return session
    except QzoneAuthError:
        raise
    except QzoneNetworkError:
        raise
    except httpx.HTTPError as exc:
        raise QzoneNetworkError(f"QQ 扫码登录请求失败: {exc}") from exc
    raise QzoneAuthError("二维码登录超时，请重新执行 login")


def _uin_from_url(url: str) -> str:
    try:
        query = parse_qs(urlparse(url).query)
        return (query.get("uin") or [""])[0]
    except ValueError:
        return ""


def _complete_login(redirect_url: str, qrsig: str) -> dict[str, str]:
    headers = {"User-Agent": USER_AGENT, "Referer": "https://ssl.ptlogin2.qq.com/"}
    with httpx.Client(timeout=15.0, follow_redirects=True, headers=headers) as client:
        client.cookies.set("qrsig", qrsig)
        client.get(redirect_url)
        uin = _uin_from_url(redirect_url)
        if uin:
            try:
                client.get(f"https://user.qzone.qq.com/{normalize_uin(uin)}")
            except httpx.HTTPError:
                pass
        cookies: dict[str, str] = {}
        for cookie in client.cookies.jar:
            domain = cookie.domain or ""
            if cookie.name in AUTH_COOKIE_KEYS or "qq.com" in domain:
                cookies[cookie.name] = cookie.value
        return {key: value for key, value in cookies.items() if key != "qrsig"}
