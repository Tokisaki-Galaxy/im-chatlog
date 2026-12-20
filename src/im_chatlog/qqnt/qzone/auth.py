# -*- coding: utf-8 -*-
"""QQ 空间登录态管理

适配自 MIT 协议项目 Maizone 与 qq_zone_api 的 Cookie 与 g_tk 处理逻辑，
不依赖浏览器或 Playwright。
"""

from __future__ import annotations

import json
import os
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import QzoneAuthError

AUTH_COOKIE_KEYS = ("uin", "p_uin", "skey", "p_skey", "pt4_token")


def normalize_uin(value: Any) -> str:
    """把带 o 前缀或前导零的 QQ 号规范为纯数字字符串。"""
    text = str(value or "").strip()
    text = re.sub(r"^[oO]+", "", text)
    if text.isdigit():
        return str(int(text))
    return text


def parse_cookie_string(raw: str) -> dict[str, str]:
    """解析浏览器 Cookie 字符串或分号分隔文本。"""
    cookies: dict[str, str] = {}
    if not raw or not raw.strip():
        return cookies
    normalized = raw.strip().replace("\r", ";").replace("\n", ";")
    if normalized.lower().startswith("cookie:"):
        normalized = normalized.split(":", 1)[1]
    for part in normalized.split(";"):
        item = part.strip()
        if not item or "=" not in item:
            continue
        name, value = item.split("=", 1)
        name = name.strip()
        if name:
            cookies[name] = value.strip().strip('"')
    return cookies


def _cookies_from_json(value: Any) -> dict[str, str]:
    cookies: dict[str, str] = {}
    if isinstance(value, dict):
        nested = value.get("cookies")
        if isinstance(nested, (dict, list)):
            return _cookies_from_json(nested)
        for key, val in value.items():
            if isinstance(val, dict) and "value" in val:
                cookies[str(key)] = str(val["value"])
            elif isinstance(val, (str, int, float)):
                cookies[str(key)] = str(val)
        return cookies
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict) and "name" in item and "value" in item:
                cookies[str(item["name"])] = str(item["value"])
    return cookies


def parse_cookie_file(path: Path | str) -> dict[str, str]:
    """解析 JSON、Netscape cookies.txt 或普通 Cookie 字符串文件。"""
    file_path = Path(path).expanduser()
    if not file_path.is_file():
        raise FileNotFoundError(f"未找到 Cookie 文件: {file_path}")
    text = file_path.read_text(encoding="utf-8-sig").strip()
    if not text:
        return {}

    if text.startswith("{") or text.startswith("["):
        try:
            return _cookies_from_json(json.loads(text))
        except json.JSONDecodeError as exc:
            raise ValueError(f"Cookie JSON 解析失败: {exc}") from exc

    lines = [line for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    if lines and all("\t" in line for line in lines[:3]):
        cookies: dict[str, str] = {}
        for line in lines:
            parts = line.split("\t")
            if len(parts) >= 7:
                domain = parts[0]
                if "qq.com" in domain:
                    cookies[parts[5].strip()] = parts[6].strip()
        if cookies:
            return cookies

    return parse_cookie_string(text)


def calc_gtk(skey: str) -> int:
    """按 hash33 算法计算 QQ 空间 g_tk。"""
    value = 5381
    for char in skey:
        value += (value << 5) + ord(char)
    return value & 0x7FFFFFFF


def default_session_path() -> Path:
    """返回默认 QQ 空间会话文件路径。"""
    override = os.environ.get("IM_CHATLOG_QZONE_SESSION")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "im-chatlog" / "qzone.json"


@dataclass
class QzoneSession:
    """本地保存的 QQ 空间登录态。"""

    uin: str
    cookies: dict[str, str] = field(default_factory=dict)
    updated_at: float = field(default_factory=time.time)

    def __post_init__(self) -> None:
        self.uin = normalize_uin(self.uin or self.cookies.get("uin") or self.cookies.get("p_uin"))
        self.cookies = {str(k): str(v) for k, v in self.cookies.items()}

    @property
    def gtk(self) -> int:
        secret = self.cookies.get("p_skey") or self.cookies.get("skey") or ""
        return calc_gtk(secret)

    @property
    def cookie_header(self) -> str:
        return "; ".join(f"{key}={value}" for key, value in self.cookies.items())

    def validate(self) -> None:
        if not self.uin:
            raise QzoneAuthError("Cookie 中缺少 uin 或 p_uin，无法识别登录 QQ")
        if not (self.cookies.get("p_skey") or self.cookies.get("skey")):
            raise QzoneAuthError("Cookie 中缺少 p_skey 或 skey，无法计算 g_tk")

    def to_dict(self) -> dict[str, Any]:
        return {
            "uin": self.uin,
            "updated_at": self.updated_at,
            "cookies": self.cookies,
        }


def session_from_cookies(cookies: dict[str, str], uin: str | None = None) -> QzoneSession:
    """从 Cookie 字典构建会话并校验必要字段。"""
    filtered = {str(k): str(v) for k, v in cookies.items() if k and v is not None}
    resolved_uin = normalize_uin(uin or filtered.get("uin") or filtered.get("p_uin"))
    session = QzoneSession(uin=resolved_uin, cookies=filtered)
    session.validate()
    return session


def load_session(path: Path | str | None = None) -> QzoneSession | None:
    """读取本地会话；环境变量 IM_CHATLOG_QZONE_COOKIE 优先。"""
    env_cookie = os.environ.get("IM_CHATLOG_QZONE_COOKIE")
    if env_cookie:
        return session_from_cookies(parse_cookie_string(env_cookie))

    session_path = Path(path).expanduser() if path else default_session_path()
    if not session_path.is_file():
        return None
    try:
        data = json.loads(session_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise QzoneAuthError(f"会话文件解析失败: {exc}") from exc

    cookies = _cookies_from_json(data.get("cookies", data) if isinstance(data, dict) else data)
    uin = data.get("uin") if isinstance(data, dict) else None
    return session_from_cookies(cookies, uin=uin)


def save_session(session: QzoneSession, path: Path | str | None = None) -> Path:
    """保存会话到本地文件，尽量收紧文件权限。"""
    session.validate()
    session_path = Path(path).expanduser() if path else default_session_path()
    session_path.parent.mkdir(parents=True, exist_ok=True)
    session_path.write_text(
        json.dumps(session.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    try:
        os.chmod(session_path, 0o600)
    except OSError:
        pass
    return session_path


def clear_session(path: Path | str | None = None) -> bool:
    """删除本地会话文件。"""
    session_path = Path(path).expanduser() if path else default_session_path()
    if session_path.is_file():
        session_path.unlink()
        return True
    return False
