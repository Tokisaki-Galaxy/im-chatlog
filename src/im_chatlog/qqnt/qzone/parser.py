# -*- coding: utf-8 -*-
"""QQ 空间响应解析

组合适配了 Maizone 的 feeds3 HTML 解析思路与 qq_zone_api 的 JSONP 解析思路，
统一输出与微信朋友圈接近的结构化字段。
"""

from __future__ import annotations

import datetime
import json
import re
from typing import Any
from urllib.parse import unquote

import json5
from bs4 import BeautifulSoup

from .errors import QzoneParseError

PLACEHOLDER_TEXT = "功能内测中，内容暂不支持查看"


def _strip_callback(text: str) -> str:
    stripped = text.strip()
    if stripped.startswith("{") or stripped.startswith("["):
        return stripped
    match = re.match(r"^[A-Za-z_$][\w$.]*\s*\((.*)\)\s*;?\s*$", stripped, re.S)
    if match:
        return match.group(1).strip()
    left = stripped.find("(")
    right = stripped.rfind(")")
    if left != -1 and right > left:
        return stripped[left + 1:right].strip()
    return stripped


def parse_jsonp(text: str) -> Any:
    """解析 JSON 或 JSONP 响应，兼容 undefined 字面量。"""
    if not isinstance(text, str):
        return text
    body = _strip_callback(text)
    if body.endswith(";"):
        body = body[:-1].strip()
    for candidate in (body, re.sub(r"\bundefined\b", "null", body)):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    normalized = re.sub(r"\bundefined\b", "null", body)
    try:
        return json5.loads(normalized)
    except Exception as exc:
        raise QzoneParseError("无法解析 QQ 空间响应 JSON") from exc


def decode_escaped_text(text: str) -> str:
    """还原 QQ 空间 HTML 片段中的转义序列。"""
    if not isinstance(text, str):
        return ""

    def hex_to_char(match: re.Match) -> str:
        return chr(int(match.group(1), 16))

    value = re.sub(r"\\x([0-9a-fA-F]{2})", hex_to_char, text)
    value = value.replace('\\"', '"').replace("\\/", "/")
    return value


def normalize_media_url(url: Any) -> str:
    """补全协议并过滤无效地址。"""
    if not isinstance(url, str):
        return ""
    value = url.strip().replace("&amp;", "&")
    if value.startswith("//"):
        value = "https:" + value
    if not value.startswith(("http://", "https://")):
        return ""
    return value


def _to_int(value: Any, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def format_timestamp(timestamp: int) -> str:
    if not timestamp:
        return ""
    try:
        return datetime.datetime.fromtimestamp(timestamp).strftime("%Y-%m-%d %H:%M:%S")
    except (OverflowError, OSError, ValueError):
        return ""


def parse_time_text(text: str, anchor_ts: int | None = None) -> int:
    """解析 QQ 空间常见绝对时间与相对时间文本。"""
    if not text:
        return 0
    value = str(text).strip()
    if not value:
        return 0
    anchor = datetime.datetime.fromtimestamp(anchor_ts) if anchor_ts else datetime.datetime.now()

    absolute_formats = (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y/%m/%d %H:%M:%S",
        "%Y/%m/%d %H:%M",
        "%Y年%m月%d日 %H:%M:%S",
        "%Y年%m月%d日 %H:%M",
        "%Y年%m月%d日",
        "%Y-%m-%d",
        "%Y/%m/%d",
    )
    for fmt in absolute_formats:
        try:
            return int(datetime.datetime.strptime(value, fmt).timestamp())
        except ValueError:
            continue

    relative_days = {"今天": 0, "昨天": -1, "前天": -2}
    for label, offset in relative_days.items():
        if value.startswith(label):
            rest = value[len(label):].strip()
            time_match = re.match(r"(\d{1,2}):(\d{2})", rest)
            base = (anchor + datetime.timedelta(days=offset)).replace(second=0, microsecond=0)
            if time_match:
                return int(base.replace(
                    hour=int(time_match.group(1)),
                    minute=int(time_match.group(2)),
                ).timestamp())
            return int(base.timestamp())

    time_only = re.match(r"^(\d{1,2}):(\d{2})$", value)
    if time_only:
        base = anchor.replace(
            hour=int(time_only.group(1)),
            minute=int(time_only.group(2)),
            second=0,
            microsecond=0,
        )
        if base > anchor + datetime.timedelta(hours=1):
            base -= datetime.timedelta(days=1)
        return int(base.timestamp())

    month_day = re.match(r"^(\d{1,2})[-月](\d{1,2})日?(?:\s+(\d{1,2}):(\d{2}))?$", value)
    if month_day:
        month = int(month_day.group(1))
        day = int(month_day.group(2))
        hour = int(month_day.group(3) or 0)
        minute = int(month_day.group(4) or 0)
        try:
            dt = anchor.replace(
                month=month,
                day=day,
                hour=hour,
                minute=minute,
                second=0,
                microsecond=0,
            )
            if dt > anchor + datetime.timedelta(days=1):
                dt = dt.replace(year=anchor.year - 1)
            return int(dt.timestamp())
        except ValueError:
            return 0
    return 0


def _parse_timestamp_value(value: Any, fallback_text: str = "", anchor_ts: int | None = None) -> int:
    if isinstance(value, (int, float)) or (isinstance(value, str) and value.strip().isdigit()):
        timestamp = _to_int(value)
        if timestamp > 10 ** 12:
            timestamp //= 1000
        return timestamp
    return parse_time_text(fallback_text or str(value or ""), anchor_ts=anchor_ts)


def _is_placeholder(text: str) -> bool:
    compact = "".join(str(text or "").split()).rstrip("。.!！")
    return compact == "功能内测中,内容暂不支持查看" or compact == PLACEHOLDER_TEXT


def _dedupe_media(media: list[dict]) -> list[dict]:
    seen: set[tuple[str, str]] = set()
    result = []
    for item in media:
        key = (item.get("type", ""), item.get("url", "") or item.get("thumb_url", ""))
        if not key[1] or key in seen:
            continue
        seen.add(key)
        result.append(item)
    return result


def _pic_to_media(pic: dict) -> dict | None:
    url = ""
    thumb = ""
    for key in ("url2", "url3", "url1", "smallurl", "url"):
        candidate = normalize_media_url(pic.get(key))
        if candidate:
            url = candidate
            break
    for key in ("smallurl", "url1"):
        candidate = normalize_media_url(pic.get(key))
        if candidate and candidate != url:
            thumb = candidate
            break
    if not url:
        return None
    return {
        "type": "image",
        "url": url,
        "thumb_url": thumb,
        "width": _to_int(pic.get("width")),
        "height": _to_int(pic.get("height")),
        "local_path": "",
        "thumb_local_path": "",
    }


def _video_to_media(video: dict) -> dict | None:
    video_url = ""
    for key in ("url3", "url2", "video_url", "url"):
        candidate = normalize_media_url(video.get(key))
        if candidate:
            video_url = candidate
            break
    cover = ""
    for key in ("url1", "pic_url", "url2", "smallurl"):
        candidate = normalize_media_url(video.get(key))
        if candidate and candidate != video_url:
            cover = candidate
            break
    if not video_url and not cover:
        return None
    return {
        "type": "video",
        "url": video_url,
        "thumb_url": cover,
        "width": _to_int(video.get("cover_width") or video.get("width")),
        "height": _to_int(video.get("cover_height") or video.get("height")),
        "duration_ms": _to_int(video.get("video_time") or video.get("duration")),
        "local_path": "",
        "thumb_local_path": "",
    }


def _parse_pictures_and_videos(msg: dict) -> list[dict]:
    media: list[dict] = []
    for source in (msg, msg.get("rt_con") if isinstance(msg.get("rt_con"), dict) else {}):
        if not isinstance(source, dict):
            continue
        for pic in source.get("pic") or []:
            if isinstance(pic, dict):
                converted = _pic_to_media(pic)
                if converted:
                    media.append(converted)
        videos = source.get("video") or []
        if isinstance(videos, dict):
            videos = [videos]
        for video in videos:
            if isinstance(video, dict):
                converted = _video_to_media(video)
                if converted:
                    media.append(converted)
    return _dedupe_media(media)


def _parse_comment_media(comment: dict) -> list[dict]:
    media = []
    rich_info = comment.get("rich_info") or comment.get("pic") or []
    if isinstance(rich_info, dict):
        rich_info = [rich_info]
    for pic in rich_info:
        if not isinstance(pic, dict):
            continue
        url = ""
        for key in ("burl", "url2", "url3", "url1", "url"):
            candidate = normalize_media_url(pic.get(key))
            if candidate:
                url = candidate
                break
        if url:
            media.append({
                "type": "image",
                "url": url,
                "thumb_url": normalize_media_url(pic.get("smallurl") or pic.get("url1")),
                "width": _to_int(pic.get("width")),
                "height": _to_int(pic.get("height")),
                "local_path": "",
                "thumb_local_path": "",
            })
    return _dedupe_media(media)


def _parse_comment(comment: dict, parent_id: Any = None, anchor_ts: int | None = None) -> dict:
    timestamp = _parse_timestamp_value(
        comment.get("create_time"),
        comment.get("createTime2") or comment.get("createTime") or "",
        anchor_ts=anchor_ts,
    )
    return {
        "id": comment.get("tid") or comment.get("commentid") or "",
        "uin": str(comment.get("uin") or (comment.get("user") or {}).get("uin", "")),
        "nickname": comment.get("name") or (comment.get("user") or {}).get("nickname", ""),
        "display_name": "",
        "reply_to_uin": str(comment.get("reply_uin") or ""),
        "reply_to_display_name": "",
        "parent_id": parent_id,
        "content": comment.get("content") or "",
        "time": comment.get("createTime2") or comment.get("createTime") or format_timestamp(timestamp),
        "timestamp": timestamp,
        "media": _parse_comment_media(comment),
    }


def _parse_comments(commentlist: Any, anchor_ts: int | None = None) -> list[dict]:
    if not isinstance(commentlist, list):
        return []
    comments = []
    for comment in commentlist:
        if not isinstance(comment, dict):
            continue
        root = _parse_comment(comment, anchor_ts=anchor_ts)
        comments.append(root)
        replies = comment.get("list_3") or comment.get("replies") or []
        if isinstance(replies, dict):
            replies = [replies]
        for reply in replies:
            if isinstance(reply, dict):
                child = _parse_comment(reply, parent_id=root["id"], anchor_ts=anchor_ts)
                if child.get("reply_to_uin") == "" and reply.get("reply_uin"):
                    child["reply_to_uin"] = str(reply.get("reply_uin"))
                comments.append(child)
    return comments


def _parse_likes(msg: dict) -> list[dict]:
    likes = []
    source = msg.get("likeman") or msg.get("likes") or msg.get("like_list") or []
    if isinstance(source, dict):
        source = list(source.values())
    if not isinstance(source, list):
        return likes
    for like in source:
        if isinstance(like, dict):
            uin = str(like.get("uin") or like.get("user_uin") or "")
            nickname = like.get("name") or like.get("nickname") or ""
        else:
            uin = str(like)
            nickname = ""
        if uin or nickname:
            likes.append({"uin": uin, "nickname": nickname, "display_name": ""})
    return likes


def _parse_repost(msg: dict) -> dict | None:
    rt = msg.get("rt_con")
    content = ""
    if isinstance(rt, dict):
        content = rt.get("content") or ""
    elif isinstance(rt, str):
        content = rt
    rt_tid = str(msg.get("rt_tid") or "")
    rt_uin = str(msg.get("rt_uin") or "")
    rt_name = str(msg.get("rt_uinname") or "")
    if not (content or rt_tid or rt_uin):
        return None
    return {
        "tid": rt_tid,
        "uin": rt_uin,
        "nickname": rt_name,
        "display_name": "",
        "text": content,
        "timestamp": parse_time_text(str(msg.get("rt_createTime") or "")),
        "media": [],
    }


def parse_emotion_dict(msg: dict, source: str = "msglist_v6") -> dict:
    """把单条说说 JSON 对象归一化为内部结构。"""
    timestamp = _parse_timestamp_value(
        msg.get("created_time") or msg.get("abstime"),
        msg.get("createTime") or msg.get("createTime2") or "",
    )
    comments = _parse_comments(msg.get("commentlist") or msg.get("conlist"), anchor_ts=timestamp)
    likes = _parse_likes(msg)
    media = _parse_pictures_and_videos(msg)
    repost = _parse_repost(msg)
    if repost and not repost["media"]:
        repost["media"] = list(media) if msg.get("rt_con") else []
    content = msg.get("content") or ""
    if not isinstance(content, str):
        content = str(content)
    comment_count = _to_int(msg.get("cmtnum"))
    if comment_count == 0:
        comment_count = len(comments)
    like_count = _to_int(msg.get("likenum") or msg.get("likecount"))
    if like_count == 0:
        like_count = len(likes)
    return {
        "tid": str(msg.get("tid") or msg.get("cur_key") or ""),
        "uin": str(msg.get("uin") or ""),
        "nickname": msg.get("nickname") or msg.get("name") or "",
        "display_name": "",
        "timestamp": timestamp,
        "datetime": format_timestamp(timestamp),
        "text": content,
        "repost": repost,
        "media": media,
        "likes": likes,
        "like_count": like_count,
        "comments": comments,
        "comment_count": comment_count,
        "stats": {
            "like": like_count,
            "comment": comment_count,
            "forward": _to_int(msg.get("fwdnum")),
        },
        "source_name": msg.get("source_name") or msg.get("source") or "",
        "location": msg.get("location") or "",
        "source": source,
        "detail_loaded": source == "detail",
    }


def parse_messages_response(data: Any, target_uin: str) -> list[dict]:
    """解析 emotion_cgi_msglist_v6 返回对象。"""
    if not isinstance(data, dict):
        return []
    msglist = data.get("msglist") or []
    if not isinstance(msglist, list):
        return []
    items = []
    for msg in msglist:
        if not isinstance(msg, dict) or not msg.get("tid"):
            continue
        item = parse_emotion_dict(msg, source="msglist_v6")
        if not item["uin"]:
            item["uin"] = str(target_uin)
        items.append(item)
    return items


def _safe_soup(html_content: str) -> BeautifulSoup | None:
    if not html_content:
        return None
    try:
        return BeautifulSoup(html_content, "html.parser")
    except Exception:
        return None


def _extract_feed_html_media(soup: BeautifulSoup) -> list[dict]:
    media: list[dict] = []
    used_images: set[str] = set()

    for anchor in soup.select("a.img-item[data-pickey]"):
        raw = decode_escaped_text(anchor.get("data-pickey") or "")
        if "," not in raw:
            continue
        original = normalize_media_url(raw.split(",", 1)[1])
        if not original:
            continue
        used_images.add(original)
        media.append({
            "type": "image",
            "url": original,
            "thumb_url": normalize_media_url(anchor.find("img").get("src")) if anchor.find("img") else "",
            "width": _to_int(anchor.get("data-width")),
            "height": _to_int(anchor.get("data-height")),
            "local_path": "",
            "thumb_local_path": "",
        })

    # 视频封面与视频地址
    video_divs = soup.select("div.f-video-wrap, div.img-box.f-video-wrap")
    video_url = ""
    video_cover = ""
    for video_div in video_divs:
        for attr in ("url3", "data-url3", "video-url", "data-video-url"):
            candidate = normalize_media_url(video_div.get(attr))
            if candidate:
                video_url = candidate
                break
        img = video_div.select_one("img")
        if img:
            video_cover = normalize_media_url(img.get("src") or img.get("data-src"))
    cover_img = soup.select_one("div.video-img img")
    if cover_img and not video_cover:
        video_cover = normalize_media_url(cover_img.get("src") or cover_img.get("data-src"))
    if video_url or video_cover:
        media.append({
            "type": "video",
            "url": video_url,
            "thumb_url": video_cover,
            "width": 0,
            "height": 0,
            "local_path": "",
            "thumb_local_path": "",
        })

    for img in soup.select("div.img-box img, a.img-item img"):
        src = normalize_media_url(img.get("src") or img.get("data-src") or img.get("trueSrc"))
        if not src or src in used_images:
            continue
        if "qzonestyle.gtimg.cn" in src or "qzonestyle." in src:
            continue
        used_images.add(src)
        media.append({
            "type": "image",
            "url": src,
            "thumb_url": src,
            "width": _to_int(img.get("data-width") or img.get("width")),
            "height": _to_int(img.get("data-height") or img.get("height")),
            "local_path": "",
            "thumb_local_path": "",
        })
    return _dedupe_media(media)


def _clean_comment_content(item: BeautifulSoup, nickname: str) -> str:
    content_div = item.select_one("div.comments-content")
    if not content_div:
        return ""
    for op in content_div.select("div.comments-op"):
        op.decompose()
    text = content_div.get_text(" ", strip=True)
    if nickname and text.startswith(nickname):
        text = text[len(nickname):].lstrip(" :：")
    text = re.sub(r"^回复\s+[^:：]+[:：]\s*", "", text)
    return text.strip()


def _extract_feed_comments(soup: BeautifulSoup, anchor_ts: int) -> list[dict]:
    comments = []
    for item in soup.select("li.comments-item"):
        nickname = item.get("data-nick") or ""
        if not nickname:
            nick_tag = item.select_one(".comments-content a.nickname, .comments-content a.name")
            if nick_tag:
                nickname = nick_tag.get_text(strip=True)
        time_span = item.select_one("span.state")
        time_text = time_span.get_text(strip=True) if time_span else ""
        content = _clean_comment_content(item, nickname)
        if not content:
            continue
        comment_tid = item.get("data-tid") or ""
        parent_id = None
        parent_div = item.find_parent("div", class_="mod-comments-sub")
        if parent_div:
            parent_li = parent_div.find_parent("li", class_="comments-item")
            if parent_li:
                parent_id = parent_li.get("data-tid") or None
        timestamp = parse_time_text(time_text, anchor_ts=anchor_ts or None)
        media = []
        for img in item.select(".comments-thumbnails img, .comments-content img"):
            src = normalize_media_url(img.get("src") or img.get("data-src"))
            if src and "qlogo" not in src:
                media.append({
                    "type": "image",
                    "url": src,
                    "thumb_url": src,
                    "width": 0,
                    "height": 0,
                    "local_path": "",
                    "thumb_local_path": "",
                })
        comments.append({
            "id": comment_tid,
            "uin": str(item.get("data-uin") or ""),
            "nickname": nickname,
            "display_name": "",
            "reply_to_uin": "",
            "reply_to_display_name": "",
            "parent_id": parent_id,
            "content": content,
            "time": time_text or format_timestamp(timestamp),
            "timestamp": timestamp,
            "media": _dedupe_media(media),
        })
    return comments


def _parse_single_feed(feed: dict, target_uin: str | None = None) -> dict | None:
    if not isinstance(feed, dict):
        return None
    appid = str(feed.get("appid") or "")
    if appid and appid != "311":
        return None
    html_content = decode_escaped_text(str(feed.get("html") or ""))
    if not html_content.strip():
        return None
    soup = _safe_soup(html_content)
    if soup is None:
        return None
    feed_data = soup.select_one('i[name="feed_data"]') or soup.select_one('[name="feed_data"]')
    author_uin = str(feed.get("uin") or feed.get("opuin") or "")
    tid = str(feed.get("key") or "")
    orig_tid = ""
    orig_uin = ""
    if feed_data:
        data_uin = str(feed_data.get("data-uin") or feed_data.get("data-opuin") or "")
        data_tid = str(feed_data.get("data-tid") or "")
        if data_uin:
            author_uin = data_uin
        if data_tid:
            tid = data_tid
        orig_tid = str(feed_data.get("data-origtid") or "")
        orig_uin = str(feed_data.get("data-origuin") or "")
    if not author_uin or not tid:
        return None
    if target_uin and author_uin != str(target_uin):
        return None

    anchor_ts = _parse_timestamp_value(
        feed.get("abstime") or (feed_data.get("data-abstime") if feed_data else ""),
        str(feed.get("feedstime") or feed.get("createTime") or ""),
    )
    timestamp = anchor_ts
    if not timestamp:
        timestamp = parse_time_text(str(feed.get("feedstime") or ""))

    content_divs = soup.select("div.f-info")
    direct_div = None
    for div in content_divs:
        if div.find_parent(class_=re.compile(r"txt-box|f-quote|f-info-quote")):
            continue
        direct_div = div
        break
    if direct_div is None and content_divs:
        direct_div = content_divs[0]
    text = direct_div.get_text(" ", strip=True) if direct_div else ""
    author_nickname = ""
    if not text:
        text_box = soup.select_one("div.txt-box div.inner") or soup.select_one("div.txt-box")
        if text_box:
            name_tag = text_box.select_one("a.nickname, a.f-name")
            if name_tag:
                author_nickname = name_tag.get_text(strip=True)
            text = text_box.get_text(" ", strip=True)
            if author_nickname and text.startswith(author_nickname):
                text = text[len(author_nickname):].lstrip(" :：")
    if not author_nickname and direct_div:
        name_tag = direct_div.select_one("a.nickname, a.f-name") or soup.select_one("div.f-nick a.f-name")
        if name_tag:
            author_nickname = name_tag.get_text(strip=True)

    quote_div = soup.select_one("div.f-quote, div.f-info-quote")
    if quote_div is None and direct_div is not None:
        quote_div = soup.select_one("div.txt-box")
    quote_text = quote_div.get_text(" ", strip=True) if quote_div else ""
    if "：" in quote_text:
        quote_text = quote_text.split("：", 1)[1].strip()
    repost = None
    if quote_text or (orig_tid and orig_tid != tid):
        quote_name = ""
        if quote_div:
            name_tag = quote_div.select_one(".f-name, a.nickname")
            if name_tag:
                quote_name = name_tag.get_text(strip=True)
        repost = {
            "tid": orig_tid,
            "uin": orig_uin,
            "nickname": quote_name,
            "display_name": "",
            "text": quote_text,
            "timestamp": 0,
            "media": [],
        }

    media = _extract_feed_html_media(soup)
    comments = _extract_feed_comments(soup, anchor_ts=timestamp)
    comment_count = _to_int(feed.get("cmtnum") or feed.get("commentcnt"))
    if comment_count == 0:
        comment_count = len(comments)
    like_count = _to_int(feed.get("likecount") or feed.get("likenum") or feed.get("likecnt"))
    return {
        "tid": tid,
        "uin": author_uin,
        "nickname": author_nickname or str(feed.get("nickname") or ""),
        "display_name": "",
        "timestamp": timestamp,
        "datetime": format_timestamp(timestamp),
        "text": text,
        "repost": repost,
        "media": media,
        "likes": [],
        "like_count": like_count,
        "comments": comments,
        "comment_count": comment_count,
        "stats": {"like": like_count, "comment": comment_count, "forward": 0},
        "source_name": "",
        "location": "",
        "source": "feeds3",
        "detail_loaded": False,
    }


def parse_feeds_response(data: Any, target_uin: str | None = None) -> list[dict]:
    """解析 feeds3_html_more 返回对象中的 HTML 动态列表。"""
    if not isinstance(data, dict):
        return []
    root = data.get("data")
    feeds = []
    if isinstance(root, dict):
        feeds = root.get("data") or []
        if isinstance(feeds, dict):
            feeds = feeds.get("data") or []
    elif isinstance(root, list):
        feeds = root
    items = []
    for feed in feeds:
        parsed = _parse_single_feed(feed, target_uin=target_uin)
        if parsed:
            items.append(parsed)
    return items


def extract_feed_meta(data: Any) -> dict:
    """提取 feeds3 响应中的分页元数据。"""
    root = data.get("data") if isinstance(data, dict) else None
    main = root.get("main") if isinstance(root, dict) else None
    if not isinstance(main, dict):
        main = {}
    has_more = bool(main.get("hasMoreFeeds"))
    external = main.get("externparam") or ""
    return {"has_more": has_more, "externparam": external}


def parse_feed_cursor(externparam: Any, current_page: int) -> tuple[int, int]:
    """从 externparam 提取下一页页码与 begintime。"""
    if not externparam:
        return current_page + 1, 0
    if isinstance(externparam, dict):
        basetime = _to_int(externparam.get("basetime") or externparam.get("baseTime"))
        pagenum = _to_int(externparam.get("pagenum")) or current_page + 1
        return pagenum, basetime
    text = unquote(str(externparam))
    base_match = re.search(r"basetime[\"']?\s*[:=]\s*[\"']?(\d+)", text, re.I)
    page_match = re.search(r"pagenum[\"']?\s*[:=]\s*[\"']?(\d+)", text, re.I)
    basetime = int(base_match.group(1)) if base_match else 0
    pagenum = int(page_match.group(1)) if page_match else current_page + 1
    return pagenum, basetime


def needs_detail(item: dict) -> bool:
    """判断是否需要用详情接口补全占位内容。"""
    if _is_placeholder(item.get("text", "")):
        return True
    repost = item.get("repost") or {}
    if _is_placeholder(repost.get("text", "")):
        return True
    return False


def merge_detail(item: dict, detail_item: dict) -> dict:
    """用详情接口结果补全正文、转发和媒体字段。"""
    merged = dict(item)
    detail_text = detail_item.get("text") or ""
    if detail_text and not _is_placeholder(detail_text):
        merged["text"] = detail_text
    detail_repost = detail_item.get("repost")
    if detail_repost and (detail_repost.get("text") or detail_repost.get("tid")):
        merged_repost = dict(merged.get("repost") or {})
        merged_repost.update({
            "tid": detail_repost.get("tid") or merged_repost.get("tid", ""),
            "uin": detail_repost.get("uin") or merged_repost.get("uin", ""),
            "nickname": detail_repost.get("nickname") or merged_repost.get("nickname", ""),
            "text": detail_repost.get("text") or merged_repost.get("text", ""),
        })
        merged["repost"] = merged_repost
    if detail_item.get("media"):
        merged["media"] = _dedupe_media(list(merged.get("media") or []) + list(detail_item["media"]))
    if detail_item.get("comments") and not merged.get("comments"):
        merged["comments"] = detail_item["comments"]
    if detail_item.get("comment_count"):
        merged["comment_count"] = detail_item["comment_count"]
        merged.setdefault("stats", {})["comment"] = detail_item["comment_count"]
    merged["detail_loaded"] = True
    return merged
