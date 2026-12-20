# -*- coding: utf-8 -*-
"""QQ 空间离线 HTML 渲染"""

from __future__ import annotations

import html
import os
from pathlib import Path
from typing import Any

STYLE = """
:root { --bg: #f5f5f7; --card: #fff; --text: #222; --muted: #777; --accent: #12b7f5; }
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text);
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "Microsoft YaHei", sans-serif; }
.header { padding: 20px; text-align: center; background: #fff; border-bottom: 1px solid #e5e5e5; }
.header h1 { margin: 0 0 6px; font-size: 20px; }
.header p { margin: 0; color: var(--muted); font-size: 13px; }
.timeline { max-width: 720px; margin: 0 auto; padding: 16px; }
.card { background: var(--card); border-radius: 8px; padding: 16px; margin-bottom: 14px;
  box-shadow: 0 1px 3px rgba(0,0,0,.08); }
.meta { display: flex; justify-content: space-between; color: var(--muted); font-size: 12px; margin-bottom: 8px; }
.text { white-space: pre-wrap; line-height: 1.6; word-break: break-word; }
.repost { border-left: 3px solid var(--accent); padding: 8px 12px; margin: 10px 0;
  background: #f8fafc; color: #444; }
.media { display: grid; grid-template-columns: repeat(auto-fill, minmax(150px, 1fr));
  gap: 8px; margin-top: 10px; }
.media img, .media video { width: 100%; max-height: 320px; object-fit: cover; border-radius: 6px; display: block; }
.likes { margin-top: 10px; color: #4a6fa5; font-size: 13px; }
.comments { margin-top: 10px; border-top: 1px solid #eee; padding-top: 8px; font-size: 13px; }
.comment { margin: 4px 0; line-height: 1.5; }
.comment b { color: #4a6fa5; }
.comment .time { color: var(--muted); margin-left: 6px; font-size: 12px; }
.stats { margin-top: 10px; color: var(--muted); font-size: 12px; }
"""


def _esc(value: Any) -> str:
    return html.escape(str(value or ""), quote=True)


def _media_src(media: dict, key: str, output_dir: Path | None) -> str:
    local = media.get(key) or ""
    if local and output_dir:
        try:
            rel = os.path.relpath(local, output_dir)
            if not rel.startswith(".."):
                return rel.replace("\\", "/")
        except ValueError:
            pass
    return media.get("url" if key == "local_path" else "thumb_url") or local


def _render_media(item: dict, output_dir: Path | None) -> str:
    blocks = []
    for media in item.get("media") or []:
        if media.get("type") == "video":
            src = media.get("local_path") or media.get("url") or ""
            if not src:
                continue
            poster = _media_src(media, "thumb_local_path", output_dir) or media.get("thumb_url") or ""
            link = _esc(media.get("local_path") or media.get("url") or "")
            blocks.append(
                f"<a href='{link}'><video controls preload='metadata' poster='{_esc(poster)}'>"
                f"<source src='{_esc(_media_src(media, 'local_path', output_dir) or media.get('url') or '')}'>"
                "</video></a>"
            )
        else:
            src = _media_src(media, "local_path", output_dir) or media.get("url") or ""
            if not src:
                continue
            link = media.get("local_path") or media.get("url") or ""
            blocks.append(f"<a href='{_esc(link)}'><img loading='lazy' src='{_esc(src)}' alt='图片'></a>")
    if not blocks:
        return ""
    return "<div class='media'>" + "".join(blocks) + "</div>"


def _render_repost(repost: dict) -> str:
    if not repost:
        return ""
    name = repost.get("display_name") or repost.get("nickname") or repost.get("uin") or ""
    text = repost.get("text") or ""
    if not (name or text):
        return ""
    return (
        f"<div class='repost'><div><b>{_esc(name)}</b></div>"
        f"<div class='text'>{_esc(text)}</div></div>"
    )


def render_qzone_html(payload: dict, output_dir: Path | str | None = None) -> str:
    """生成单文件离线 HTML。"""
    base = Path(output_dir).resolve() if output_dir else None
    target = payload.get("target") or {}
    title = target.get("display_name") or target.get("uin") or "QQ 空间"
    subtitle = f"共 {payload.get('count', 0)} 条动态"
    if payload.get("since") or payload.get("until"):
        subtitle += f" · {payload.get('since') or '最早'} 至 {payload.get('until') or '最新'}"

    cards = []
    for item in payload.get("items") or []:
        author = item.get("display_name") or item.get("nickname") or item.get("uin") or ""
        text = item.get("text") or ""
        media_html = _render_media(item, base)
        repost_html = _render_repost(item.get("repost") or {})
        likes = item.get("likes") or []
        likes_html = ""
        if likes:
            names = "、".join(
                like.get("display_name") or like.get("nickname") or like.get("uin") or ""
                for like in likes
            )
            likes_html = f"<div class='likes'>赞: {_esc(names)}</div>"
        comments_html = []
        for comment in item.get("comments") or []:
            cname = comment.get("display_name") or comment.get("nickname") or comment.get("uin") or ""
            ctime = comment.get("time") or ""
            content = comment.get("content") or ""
            reply_to = comment.get("reply_to_display_name") or ""
            if reply_to:
                content = f"回复 {reply_to}: {content}"
            comments_html.append(
                f"<div class='comment'><b>{_esc(cname)}</b>: {_esc(content)}"
                f"<span class='time'>{_esc(ctime)}</span></div>"
            )
        stats = item.get("stats") or {}
        stats_parts = []
        if item.get("like_count"):
            stats_parts.append(f"赞 {item.get('like_count')}")
        if item.get("comment_count"):
            stats_parts.append(f"评论 {item.get('comment_count')}")
        if stats.get("forward"):
            stats_parts.append(f"转发 {stats.get('forward')}")
        stats_html = (
            f"<div class='stats'>{_esc(' · '.join(stats_parts))}</div>" if stats_parts else ""
        )
        cards.append(
            "<article class='card'>"
            f"<div class='meta'><span>{_esc(author)}</span>"
            f"<span>{_esc(item.get('datetime') or '')}</span></div>"
            f"<div class='text'>{_esc(text)}</div>"
            f"{repost_html}{media_html}{likes_html}"
            f"<div class='comments'>{''.join(comments_html)}</div>"
            f"{stats_html}</article>"
        )
    return (
        "<!DOCTYPE html><html lang='zh-CN'><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width, initial-scale=1'>"
        f"<title>{_esc(title)} - QQ空间</title><style>{STYLE}</style></head><body>"
        f"<header class='header'><h1>{_esc(title)}</h1><p>{_esc(subtitle)}</p></header>"
        f"<main class='timeline'>{''.join(cards) or '<article class=card>暂无可见动态</article>'}</main>"
        "</body></html>"
    )


def write_qzone_html(payload: dict, output_dir: Path | str, filename: str | None = None) -> Path:
    out_dir = Path(output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    target = payload.get("target") or {}
    if filename:
        safe_name = filename if filename.endswith(".html") else f"{filename}.html"
    else:
        name = target.get("display_name") or target.get("uin") or "timeline"
        safe_name = f"qzone_{name}.html"
    safe_name = "".join(ch if ch not in '\\/:*?"<>|' else "_" for ch in safe_name)
    out_path = out_dir / safe_name
    out_path.write_text(render_qzone_html(payload, output_dir=out_dir), encoding="utf-8")
    return out_path
