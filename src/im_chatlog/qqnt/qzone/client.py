# -*- coding: utf-8 -*-
"""QQ 空间 HTTP 客户端

接口参数与解析策略参考了 MiT 协议的 Maizone 与 onebot-qzone 的公开文档，
默认只读，不提供发布、删除、点赞、评论等写操作。
"""

from __future__ import annotations

import random
import time
from typing import Any

import httpx

from .auth import QzoneSession
from .errors import (
    QzoneAuthError,
    QzoneError,
    QzoneNetworkError,
    QzoneParseError,
    QzoneRateLimitError,
)
from .parser import parse_jsonp

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/139.0.0.0 Safari/537.36"
)
LIST_URL = "https://user.qzone.qq.com/proxy/domain/taotao.qq.com/cgi-bin/emotion_cgi_msglist_v6"
FEEDS_URL = "https://user.qzone.qq.com/proxy/domain/ic2.qzone.qq.com/cgi-bin/feeds/feeds3_html_more"
DETAIL_URL = "https://h5.qzone.qq.com/proxy/domain/taotao.qq.com/cgi-bin/emotion_cgi_msgdetail_v6"
TRAFFIC_URL = "https://user.qzone.qq.com/proxy/domain/r.qzone.qq.com/cgi-bin/user/qz_opcnt2"
HOME_URL = "https://user.qzone.qq.com/"

AUTH_ERROR_CODES = {-3, -100, -3000, -10001, -10006, 1401}
RATE_LIMIT_CODES = {-10000, -2}


def raise_for_business_code(code: Any, message: str = "") -> None:
    """把 QQ 空间业务码转换为明确异常。"""
    try:
        numeric = int(code)
    except (TypeError, ValueError):
        return
    if numeric == 0:
        return
    if numeric in AUTH_ERROR_CODES:
        raise QzoneAuthError(
            "QQ 空间登录态已失效，请执行 chatlog qqnt qzone login 重新登录"
        )
    if numeric in RATE_LIMIT_CODES:
        raise QzoneRateLimitError(message or "QQ 空间接口限流，请稍后重试")
    if numeric in (-10002, -2000, 10001):
        raise QzoneError(message or f"QQ 空间接口返回错误: {numeric}")
    raise QzoneError(message or f"QQ 空间接口返回错误码: {numeric}")


class QzoneClient:
    """带 Cookie 的 QQ 空间只读客户端。"""

    def __init__(
        self,
        session: QzoneSession,
        timeout: float = 15.0,
        client: httpx.Client | None = None,
        delay: float = 0.6,
    ) -> None:
        self.session = session
        self.timeout = timeout
        self.delay = delay
        self.last_login_name = ""
        self._owns_client = client is None
        self._client = client or httpx.Client(timeout=timeout, follow_redirects=True)
        self._last_request_at = 0.0

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "QzoneClient":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _sleep_between_requests(self) -> None:
        if self.delay <= 0:
            return
        elapsed = time.monotonic() - self._last_request_at
        if self._last_request_at and elapsed < self.delay:
            time.sleep(self.delay - elapsed)

    def _request(
        self,
        method: str,
        url: str,
        params: dict[str, Any] | None = None,
        data: dict[str, Any] | None = None,
        referer: str | None = None,
    ) -> httpx.Response:
        self._sleep_between_requests()
        headers = {
            "User-Agent": USER_AGENT,
            "Referer": referer or HOME_URL,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.7",
            "Cookie": self.session.cookie_header,
        }
        try:
            response = self._client.request(
                method,
                url,
                params=params,
                data=data,
                headers=headers,
            )
        except httpx.HTTPError as exc:
            raise QzoneNetworkError(f"QQ 空间请求失败: {exc}") from exc
        finally:
            self._last_request_at = time.monotonic()

        location = response.headers.get("location", "")
        if response.status_code in (301, 302, 303, 307, 308) and "login" in location.lower():
            raise QzoneAuthError(
                "QQ 空间登录态已失效，请执行 chatlog qqnt qzone login 重新登录"
            )
        if response.status_code in (401, 403):
            raise QzoneAuthError(
                "QQ 空间拒绝访问，登录态可能已失效或空间权限不足"
            )
        if response.status_code != 200:
            raise QzoneError(f"QQ 空间请求失败: HTTP {response.status_code}")
        return response

    def _parse_payload(self, response: httpx.Response) -> Any:
        try:
            return parse_jsonp(response.text)
        except QzoneParseError as exc:
            if "登录" in response.text or "login" in str(response.url).lower():
                raise QzoneAuthError(
                    "QQ 空间登录态已失效，请执行 chatlog qqnt qzone login 重新登录"
                ) from exc
            raise

    def get_messages(
        self,
        target_uin: str,
        pos: int = 0,
        num: int = 20,
        begintime: int = 0,
    ) -> dict[str, Any]:
        """调用 emotion_cgi_msglist_v6 拉取指定 QQ 的说说列表。"""
        params: dict[str, Any] = {
            "g_tk": self.session.gtk,
            "uin": target_uin,
            "ftype": 0,
            "sort": 0,
            "pos": pos,
            "num": num,
            "replynum": 100,
            "callback": "_preloadCallback",
            "code_version": 1,
            "format": "jsonp",
            "need_comment": 1,
            "need_private_comment": 1,
        }
        if begintime:
            params["begintime"] = begintime
        response = self._request(
            "GET",
            LIST_URL,
            params=params,
            referer=f"https://user.qzone.qq.com/{target_uin}",
        )
        data = self._parse_payload(response)
        if not isinstance(data, dict):
            raise QzoneParseError("说说列表接口返回格式异常")
        raise_for_business_code(data.get("code"), str(data.get("message") or ""))
        logininfo = data.get("logininfo") or {}
        if isinstance(logininfo, dict) and logininfo.get("name"):
            self.last_login_name = str(logininfo["name"])
        return data

    def get_feeds(
        self,
        uin: str,
        scope: int = 0,
        uinlist: str | None = None,
        page: int = 1,
        count: int = 20,
        begintime: int = 0,
        refresh: int = 1,
    ) -> dict[str, Any]:
        """调用 feeds3_html_more 拉取空间 HTML 动态流。"""
        params: dict[str, Any] = {
            "uin": uin,
            "scope": scope,
            "view": 1,
            "filter": "all",
            "flag": 1,
            "applist": "all",
            "pagenum": page,
            "count": count,
            "aisortEndTime": 0,
            "aisortOffset": 0,
            "aisortBeginTime": 0,
            "begintime": begintime,
            "dayspac": 5,
            "daylist": "",
            "gid": "",
            "refresh": refresh,
            "format": "json",
            "g_tk": self.session.gtk,
            "useutf8": 1,
            "outputhtmlfeed": 1,
            "sidomain": "qzonestyle.gtimg.cn",
            "rd": random.random(),
            "usertime": int(time.time() * 1000),
            "windowId": random.randint(1000, 999999),
        }
        if uinlist:
            params["uinlist"] = uinlist
        response = self._request(
            "GET",
            FEEDS_URL,
            params=params,
            referer=f"https://user.qzone.qq.com/{uin}",
        )
        data = self._parse_payload(response)
        if not isinstance(data, dict):
            raise QzoneParseError("空间动态接口返回格式异常")
        raise_for_business_code(data.get("code"), str(data.get("message") or ""))
        return data

    def get_detail(self, target_uin: str, tid: str) -> dict[str, Any] | None:
        """按需拉取单条说说详情，失败时返回 None。"""
        params = {
            "uin": target_uin,
            "tid": tid,
            "g_tk": self.session.gtk,
            "format": "json",
            "code_version": 1,
            "need_private_comment": 1,
        }
        try:
            response = self._request(
                "GET",
                DETAIL_URL,
                params=params,
                referer=f"https://user.qzone.qq.com/{target_uin}",
            )
            data = self._parse_payload(response)
        except (QzoneAuthError, QzoneNetworkError, QzoneParseError):
            return None
        except QzoneError:
            return None
        if not isinstance(data, dict):
            return None
        code = data.get("code")
        if code not in (0, "0", None):
            return None
        if data.get("uin") and str(data.get("uin")) != str(target_uin):
            return None
        if data.get("tid") and str(data.get("tid")) != str(tid):
            return None
        return data

    def get_traffic(self, target_uin: str, tid: str) -> dict[str, Any]:
        """通过 qz_opcnt2 获取点赞列表、点赞数、浏览数与统计计数。"""
        params = {
            "_stp": int(time.time() * 1000),
            "unikey": f"http://user.qzone.qq.com/{target_uin}/mood/{tid}",
            "face": 0,
            "fupdate": 1,
            "g_tk": self.session.gtk,
        }
        response = self._request(
            "GET",
            TRAFFIC_URL,
            params=params,
            referer=f"https://user.qzone.qq.com/{target_uin}",
        )
        data = self._parse_payload(response)
        if not isinstance(data, dict):
            raise QzoneParseError("QQ 空间统计接口返回格式异常")
        raise_for_business_code(data.get("code"), str(data.get("message") or ""))
        rows = data.get("data") or []
        if not isinstance(rows, list) or not rows:
            return {
                "like_count": 0,
                "likes": [],
                "liked": False,
                "stats": {"like": 0, "comment": 0, "forward": 0, "read": 0},
            }
        current = rows[0].get("current") if isinstance(rows[0], dict) else {}
        if not isinstance(current, dict):
            current = {}
        newdata = current.get("newdata") if isinstance(current.get("newdata"), dict) else {}
        cntdata = current.get("cntdata") if isinstance(current.get("cntdata"), dict) else {}
        likedata = current.get("likedata") if isinstance(current.get("likedata"), dict) else {}

        def as_int(value: Any) -> int:
            try:
                return int(float(value))
            except (TypeError, ValueError):
                return 0

        likes = []
        for row in likedata.get("list") or []:
            if isinstance(row, (list, tuple)) and len(row) >= 2:
                likes.append({
                    "uin": str(row[0]),
                    "nickname": str(row[1] or ""),
                    "display_name": "",
                })
            elif isinstance(row, dict):
                uin = row.get("uin") or row.get("user_uin") or ""
                nickname = row.get("name") or row.get("nickname") or ""
                if uin or nickname:
                    likes.append({
                        "uin": str(uin),
                        "nickname": str(nickname),
                        "display_name": "",
                    })
        like_count = as_int(newdata.get("LIKE"))
        if like_count == 0:
            like_count = as_int(cntdata.get("like"))
        if like_count == 0:
            like_count = as_int(likedata.get("cnt"))
        if like_count == 0:
            like_count = len(likes)
        return {
            "like_count": like_count,
            "likes": likes,
            "liked": bool(as_int(likedata.get("ilike"))),
            "stats": {
                "like": like_count,
                "comment": as_int(newdata.get("CS")),
                "forward": as_int(newdata.get("ZS")),
                "read": as_int(newdata.get("PRD")),
            },
        }

    def probe(self) -> dict[str, Any]:
        """轻量探测当前 Cookie 是否仍可用。"""
        data = self.get_feeds(self.session.uin, scope=1, page=1, count=1, refresh=1)
        return {
            "ok": True,
            "login_name": self.last_login_name,
            "has_more": bool(((data.get("data") or {}).get("main") or {}).get("hasMoreFeeds")),
        }
