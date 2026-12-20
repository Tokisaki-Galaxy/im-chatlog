# -*- coding: utf-8 -*-
"""QQ 空间动态采集、归一化与媒体下载服务"""

from __future__ import annotations

import datetime
import hashlib
import re
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx

from .auth import QzoneSession
from .client import USER_AGENT, QzoneClient
from .errors import QzoneAuthError, QzoneError, QzoneRateLimitError
from .parser import (
    extract_feed_meta,
    format_timestamp,
    merge_detail,
    needs_detail,
    parse_emotion_dict,
    parse_feed_cursor,
    parse_feeds_response,
    parse_messages_response,
)

ALLOWED_MEDIA_SUFFIXES = (
    "qpic.cn",
    "qq.com",
    "gtimg.cn",
    "qzonestyle.gtimg.cn",
)
CONTENT_TYPE_EXTENSIONS = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
    "image/bmp": ".bmp",
    "video/mp4": ".mp4",
    "video/webm": ".webm",
    "video/quicktime": ".mov",
}


def _parse_date_bound(value: str | None, end_of_day: bool = False) -> int | None:
    if not value:
        return None
    text = str(value).strip()
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y%m%d", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M"):
        try:
            dt = datetime.datetime.strptime(text, fmt)
            if end_of_day and len(text) <= 10:
                dt = dt.replace(hour=23, minute=59, second=59)
            return int(dt.timestamp())
        except ValueError:
            continue
    raise ValueError(f"日期格式无效: {value}，请使用 YYYY-MM-DD")


def _guess_extension(url: str, content_type: str) -> str:
    ctype = (content_type or "").split(";", 1)[0].strip().lower()
    if ctype in CONTENT_TYPE_EXTENSIONS:
        return CONTENT_TYPE_EXTENSIONS[ctype]
    path = urlparse(url).path
    match = re.search(r"\.([A-Za-z0-9]{2,5})$", path)
    if match:
        ext = "." + match.group(1).lower()
        if ext in {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp", ".mp4", ".webm", ".mov"}:
            return ext
    return ".bin"


def _is_allowed_media_url(url: str) -> bool:
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    return any(host == suffix or host.endswith("." + suffix) for suffix in ALLOWED_MEDIA_SUFFIXES)


class QzoneService:
    """QQ 空间动态查询与导出服务。"""

    def __init__(
        self,
        session: QzoneSession,
        resolver: Any | None = None,
        client: QzoneClient | None = None,
        delay: float = 0.6,
    ) -> None:
        self.session = session
        self.resolver = resolver
        self.client = client or QzoneClient(session, delay=delay)
        self._owns_client = client is None

    def close(self) -> None:
        if self._owns_client:
            self.client.close()

    def __enter__(self) -> "QzoneService":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def _display_name(self, uin: str, fallback: str = "") -> str:
        if self.resolver is not None and uin:
            try:
                resolved = self.resolver.get_display_name(uin)
            except Exception:
                resolved = ""
            if resolved and resolved != str(uin):
                return resolved
        return fallback or str(uin)

    def _resolve_target_profile(
        self,
        target_uin: str | None,
        include_all: bool,
        items: list[dict],
        profile: dict | None = None,
    ) -> dict | None:
        if include_all:
            return None
        if profile:
            uin = str(profile.get("uin") or target_uin or "")
            nickname = str(profile.get("nickname") or "")
            if not nickname:
                nickname = next((item.get("nickname", "") for item in items if item.get("nickname")), "")
            display_name = str(profile.get("display_name") or "")
            if not display_name or display_name == uin:
                display_name = nickname or uin
            return {
                "uin": uin,
                "display_name": display_name,
                "nickname": nickname,
                "remark": str(profile.get("remark") or ""),
            }
        uin = str(target_uin or "")
        if not uin:
            return None
        contact = None
        if self.resolver is not None:
            try:
                contact = self.resolver.get_by_uin(uin)
            except Exception:
                contact = None
        nickname = ""
        if items:
            nickname = next((item.get("nickname", "") for item in items if item.get("nickname")), "")
        if not nickname and self.resolver is not None:
            try:
                contact_name = self.resolver.get_display_name(uin)
                if contact_name and contact_name != uin:
                    nickname = contact_name
            except Exception:
                pass
        if not nickname and uin == self.session.uin:
            nickname = self.client.last_login_name
        remark = getattr(contact, "remark", "") if contact else ""
        display_name = getattr(contact, "display_name", "") if contact else ""
        return {
            "uin": uin,
            "display_name": display_name or nickname or uin,
            "nickname": nickname,
            "remark": remark,
        }

    def _collect_msglist(
        self,
        target_uin: str,
        start_ts: int | None,
        end_ts: int | None,
        limit: int | None,
        max_pages: int,
        warnings: list[str],
    ) -> list[dict]:
        items: list[dict] = []
        seen: set[str] = set()
        pos = 0
        for page_index in range(max_pages):
            if limit and len(items) >= limit:
                break
            data = self.client.get_messages(target_uin, pos=pos, num=20)
            page_items = parse_messages_response(data, target_uin)
            if not page_items:
                break
            new_count = 0
            for item in page_items:
                tid = item.get("tid", "")
                if not tid or tid in seen:
                    continue
                seen.add(tid)
                item["display_name"] = self._display_name(item.get("uin", ""), item.get("nickname", ""))
                timestamp = item.get("timestamp", 0)
                if start_ts and timestamp and timestamp < start_ts:
                    continue
                if end_ts and timestamp and timestamp > end_ts:
                    continue
                items.append(item)
                new_count += 1
                if limit and len(items) >= limit:
                    break
            if new_count == 0 and len(page_items) < 20:
                break
            if len(page_items) < 20:
                break
            if start_ts and page_items:
                oldest = min((i.get("timestamp", 0) for i in page_items if i.get("timestamp")), default=0)
                if oldest and oldest < start_ts:
                    break
            pos += 20
            if page_index == max_pages - 1 and page_items:
                warnings.append("达到最大翻页数，可能还有更早动态未拉取")
        return items

    def _collect_feeds(
        self,
        target_uin: str | None,
        include_all: bool,
        start_ts: int | None,
        end_ts: int | None,
        limit: int | None,
        max_pages: int,
        warnings: list[str],
    ) -> list[dict]:
        is_self = target_uin is not None and str(target_uin) == str(self.session.uin)
        scope = 1 if is_self and not include_all else 0
        request_uin = target_uin if scope == 1 else self.session.uin
        uinlist = target_uin if scope == 0 and target_uin and not include_all else None
        filter_uin = target_uin if target_uin and not include_all else None

        items: list[dict] = []
        seen: set[str] = set()
        page = 1
        begintime = 0
        seen_cursors: set[tuple[int, int]] = set()
        for page_index in range(max_pages):
            if limit and len(items) >= limit:
                break
            data = self.client.get_feeds(
                str(request_uin),
                scope=scope,
                uinlist=str(uinlist) if uinlist else None,
                page=page,
                count=20,
                begintime=begintime,
                refresh=1 if page_index == 0 else 0,
            )
            meta = extract_feed_meta(data)
            page_items = parse_feeds_response(data, target_uin=filter_uin)
            new_count = 0
            for item in page_items:
                tid = item.get("tid", "")
                if not tid or tid in seen:
                    continue
                seen.add(tid)
                item["display_name"] = self._display_name(item.get("uin", ""), item.get("nickname", ""))
                timestamp = item.get("timestamp", 0)
                if start_ts and timestamp and timestamp < start_ts:
                    continue
                if end_ts and timestamp and timestamp > end_ts:
                    continue
                items.append(item)
                new_count += 1
                if limit and len(items) >= limit:
                    break
            if limit and len(items) >= limit:
                break
            if not meta["has_more"]:
                break
            next_page, next_begintime = parse_feed_cursor(meta["externparam"], page)
            if next_page == page and next_begintime == begintime:
                if meta["externparam"]:
                    break
                oldest = min((i.get("timestamp", 0) for i in page_items if i.get("timestamp")), default=0)
                if not oldest:
                    break
                next_page, next_begintime = page + 1, oldest
            cursor_key = (next_page, next_begintime)
            if cursor_key in seen_cursors:
                break
            seen_cursors.add(cursor_key)
            if new_count == 0 and not meta["externparam"]:
                break
            page, begintime = next_page, next_begintime
            if page_index == max_pages - 1:
                warnings.append("达到最大翻页数，可能还有更早动态未拉取")
        return items

    def _recover_details(
        self,
        target_uin: str,
        items: list[dict],
        warnings: list[str],
        quiet: bool,
    ) -> None:
        failed = 0
        for index, item in enumerate(items):
            if not needs_detail(item):
                continue
            tid = item.get("tid", "")
            if not tid:
                continue
            detail = self.client.get_detail(target_uin, tid)
            if not isinstance(detail, dict):
                failed += 1
                continue
            detail_item = parse_emotion_dict(detail, source="detail")
            items[index] = merge_detail(item, detail_item)
            if not quiet:
                print(f"[*] 已补全详情: {tid}", flush=False)
        if failed:
            warnings.append(f"{failed} 条占位说说详情补全失败")

    def _enrich_likes(
        self,
        target_uin: str | None,
        items: list[dict],
        warnings: list[str],
        quiet: bool,
    ) -> None:
        failed = 0
        for item in items:
            uin = str(item.get("uin") or target_uin or "")
            tid = str(item.get("tid") or "")
            if not uin or not tid:
                continue
            try:
                traffic = self.client.get_traffic(uin, tid)
            except QzoneAuthError:
                raise
            except QzoneError:
                failed += 1
                continue
            likes = traffic.get("likes") or []
            if likes:
                for like in likes:
                    like["display_name"] = self._display_name(
                        like.get("uin", ""), like.get("nickname", "")
                    )
                item["likes"] = likes
            item["like_count"] = traffic.get("like_count", item.get("like_count", 0))
            item["liked"] = bool(traffic.get("liked"))
            item["like_complete"] = len(likes) >= int(item["like_count"] or 0)
            stats = dict(item.get("stats") or {})
            for key, value in (traffic.get("stats") or {}).items():
                if value is not None:
                    stats[key] = value
            item["stats"] = stats
            comment_total = int((traffic.get("stats") or {}).get("comment", 0) or 0)
            if comment_total > 0:
                item["comment_count"] = max(int(item.get("comment_count") or 0), comment_total)
            if not quiet:
                print(
                    f"[*] 已补全点赞: {tid} 共 {item['like_count']} 个赞",
                    flush=False,
                )
        if failed:
            warnings.append(f"{failed} 条说说点赞信息获取失败")

    def collect(
        self,
        target_uin: str | None = None,
        include_all: bool = False,
        since: str | None = None,
        until: str | None = None,
        limit: int | None = None,
        max_pages: int = 20,
        with_likes: bool = False,
        download_media: bool = False,
        output_dir: Path | str | None = None,
        profile: dict | None = None,
        quiet: bool = False,
    ) -> dict[str, Any]:
        """采集 QQ 空间动态并返回机器可读 payload。"""
        if not include_all and not target_uin:
            raise ValueError("请指定目标 QQ 或使用 --self 或 --all")
        if include_all and target_uin:
            target_uin = None
        start_ts = _parse_date_bound(since, end_of_day=False)
        end_ts = _parse_date_bound(until, end_of_day=True)
        warnings: list[str] = []
        items: list[dict] = []

        if include_all:
            items = self._collect_feeds(
                None, True, start_ts, end_ts, limit, max_pages, warnings
            )
        else:
            assert target_uin is not None
            try:
                items = self._collect_msglist(
                    str(target_uin), start_ts, end_ts, limit, max_pages, warnings
                )
            except QzoneRateLimitError:
                warnings.append("旧列表接口被限流，已切换 feeds3 动态流")
                items = []
            except QzoneAuthError:
                raise
            except QzoneError as exc:
                warnings.append(f"旧列表接口失败，已尝试切换到 feeds3 动态流: {exc}")
                items = []
            if not items:
                items = self._collect_feeds(
                    str(target_uin), False, start_ts, end_ts, limit, max_pages, warnings
                )
            elif limit and len(items) > limit:
                items = items[:limit]

        items.sort(key=lambda item: item.get("timestamp", 0), reverse=True)
        if limit and len(items) > limit:
            items = items[:limit]

        if not include_all and target_uin:
            self._recover_details(str(target_uin), items, warnings, quiet)
        if with_likes:
            self._enrich_likes(target_uin, items, warnings, quiet)

        target_profile = self._resolve_target_profile(target_uin, include_all, items, profile)
        payload_items = []
        media_paths: dict[str, str] = {}
        media_errors: list[dict] = []
        for item in items:
            timestamp = item.get("timestamp", 0)
            repost = item.get("repost")
            if repost:
                repost_payload = {
                    "tid": repost.get("tid", ""),
                    "uin": repost.get("uin", ""),
                    "display_name": self._display_name(repost.get("uin", ""), repost.get("nickname", "")),
                    "nickname": repost.get("nickname", ""),
                    "text": repost.get("text", ""),
                    "media": repost.get("media") or [],
                }
            else:
                repost_payload = None
            comments = []
            for comment in item.get("comments") or []:
                comments.append({
                    "id": comment.get("id", ""),
                    "uin": comment.get("uin", ""),
                    "nickname": comment.get("nickname", ""),
                    "display_name": self._display_name(comment.get("uin", ""), comment.get("nickname", "")),
                    "reply_to_uin": comment.get("reply_to_uin", ""),
                    "reply_to_display_name": self._display_name(
                        comment.get("reply_to_uin", ""), comment.get("reply_to_display_name", "")
                    ) if comment.get("reply_to_uin") else "",
                    "parent_id": comment.get("parent_id"),
                    "content": comment.get("content", ""),
                    "timestamp": comment.get("timestamp", 0),
                    "time": comment.get("time") or format_timestamp(comment.get("timestamp", 0)),
                    "media": comment.get("media") or [],
                })
            likes = []
            for like in item.get("likes") or []:
                likes.append({
                    "uin": like.get("uin", ""),
                    "nickname": like.get("nickname", ""),
                    "display_name": self._display_name(like.get("uin", ""), like.get("nickname", "")),
                })
            payload_items.append({
                "tid": item.get("tid", ""),
                "uin": item.get("uin", ""),
                "display_name": self._display_name(item.get("uin", ""), item.get("nickname", "")),
                "nickname": item.get("nickname", ""),
                "timestamp": timestamp,
                "datetime": item.get("datetime") or format_timestamp(timestamp),
                "text": item.get("text", ""),
                "repost": repost_payload,
                "media": item.get("media") or [],
                "likes": likes,
                "like_count": item.get("like_count", 0),
                "like_complete": (
                    bool(item["like_complete"]) if "like_complete" in item else bool(likes)
                ),
                "liked": bool(item.get("liked", False)),
                "comments": comments,
                "comment_count": item.get("comment_count", 0),
                "comment_complete": (
                    item.get("source") == "msglist_v6"
                    and len(comments) >= int(item.get("comment_count", 0) or 0)
                ),
                "stats": item.get("stats") or {},
                "device": item.get("source_name", ""),
                "location": item.get("location", ""),
                "source": item.get("source", ""),
                "detail_loaded": bool(item.get("detail_loaded")),
            })

        payload: dict[str, Any] = {
            "platform": "qzone",
            "target": target_profile,
            "since": since,
            "until": until,
            "count": len(payload_items),
            "media_count": 0,
            "complete": not warnings,
            "warnings": warnings,
            "items": payload_items,
        }
        if download_media:
            out_dir = Path(output_dir).expanduser().resolve() if output_dir else (Path.cwd() / "exports" / "qzone")
            media_count, media_errors, media_paths = self._download_all_media(
                payload_items, out_dir, quiet=quiet
            )
            payload["media_count"] = media_count
            payload["output_dir"] = str(out_dir)
            if media_errors:
                payload["media_errors"] = media_errors
            if media_paths:
                payload["media_downloaded"] = len(media_paths)
        return payload

    def _download_all_media(
        self,
        items: list[dict],
        output_dir: Path,
        quiet: bool = False,
    ) -> tuple[int, list[dict], dict[str, str]]:
        media_dir = output_dir / "media"
        media_dir.mkdir(parents=True, exist_ok=True)
        tasks: list[tuple[str, dict, str]] = []
        for item in items:
            for index, media in enumerate(item.get("media") or []):
                if media.get("url"):
                    tasks.append((media["url"], media, f"items[{item['tid']}].media[{index}].url"))
                if media.get("thumb_url") and media.get("thumb_url") != media.get("url"):
                    tasks.append((media["thumb_url"], media, f"items[{item['tid']}].media[{index}].thumb_url"))
        results: dict[str, str] = {}
        errors: list[dict] = []
        unique_urls = list(dict.fromkeys(task[0] for task in tasks))
        if not quiet and unique_urls:
            print(f"[*] 开始下载 {len(unique_urls)} 个媒体文件 ...", flush=True)
        with ThreadPoolExecutor(max_workers=4) as executor:
            future_map = {
                executor.submit(self._download_one, url, media_dir): url
                for url in unique_urls
            }
            for future, url in future_map.items():
                try:
                    path = future.result()
                    results[url] = str(path)
                except Exception as exc:
                    errors.append({"url": url, "error": str(exc)})
        for url, media, _path_hint in tasks:
            local = results.get(url)
            if not local:
                continue
            if url == media.get("url"):
                media["local_path"] = local
            elif url == media.get("thumb_url"):
                media["thumb_local_path"] = local
        # 图片主地址失败时回退到缩略图
        for item in items:
            for media in item.get("media") or []:
                if not media.get("local_path") and media.get("thumb_local_path"):
                    media["local_path"] = media["thumb_local_path"]
        media_count = len({path for path in results.values()})
        return media_count, errors, results

    def _download_one(self, url: str, media_dir: Path) -> Path:
        if not _is_allowed_media_url(url):
            raise ValueError(f"不允许的媒体域名: {url}")
        stem = hashlib.sha1(url.encode("utf-8")).hexdigest()[:20]
        existing = list(media_dir.glob(stem + ".*"))
        if existing:
            return existing[0]
        headers = {
            "User-Agent": USER_AGENT,
            "Referer": "https://user.qzone.qq.com/",
            "Accept": "*/*",
            "Cookie": self.session.cookie_header,
        }
        with httpx.Client(timeout=30.0, follow_redirects=True) as client:
            with client.stream("GET", url, headers=headers) as response:
                if response.status_code != 200:
                    raise QzoneError(f"下载媒体失败: HTTP {response.status_code}")
                extension = _guess_extension(url, response.headers.get("content-type", ""))
                target = media_dir / (stem + extension)
                temp = target.with_suffix(target.suffix + ".part")
                with temp.open("wb") as file_obj:
                    for chunk in response.iter_bytes():
                        file_obj.write(chunk)
                temp.replace(target)
                return target
