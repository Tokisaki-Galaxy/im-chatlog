# -*- coding: utf-8 -*-
"""微信朋友圈导出流水线服务 (Sns Export Pipeline)

负责查询 SnsTimeLine 数据库、XML 结构化解析、时间边界过滤、媒体下载/解密以及 HTML 静态页面渲染。
"""

from __future__ import annotations

import datetime
from dataclasses import dataclass
from pathlib import Path
from zoneinfo import ZoneInfo

from ..common.contact_resolver import ContactProfile, ContactResolver
from ..common.time_utils import DEFAULT_TZ, format_timestamp, parse_date_boundary
from ..db import WeChatStore
from .html_renderer import render_sns_html
from .media_fetcher import download_and_decrypt_sns_media
from .parser import parse_sns_item


@dataclass
class SnsExportResult:
    """朋友圈导出结果"""
    total_count: int
    html_path: Path
    media_count: int
    target_profile: ContactProfile | None


@dataclass
class SnsCollectionResult:
    """朋友圈结构化采集结果"""
    target_profile: ContactProfile | None
    items: list[dict]
    url_to_local: dict[str, str]
    media_count: int
    output_dir: Path
    start_date: str | None
    end_date: str | None


class SnsExportService:
    """微信朋友圈数据提取与离线网页渲染流水线"""

    def __init__(
        self,
        db_dir: Path | str | None = None,
        tz: ZoneInfo = DEFAULT_TZ,
        key: str | bytes | None = None,
        store: WeChatStore | None = None,
    ):
        self.store = store or WeChatStore.from_config(db_dir=db_dir, key=key)
        self.db_dir = self.store.db_dir
        self.tz = tz
        self.contact_resolver = ContactResolver(self.store)
        self.sns_relpath = "sns/sns.db"

    def collect(
        self,
        target: str | None = None,
        export_all: bool = False,
        start_date: str | None = None,
        end_date: str | None = None,
        output_dir: Path | str | None = None,
        target_name_override: str | None = None,
        download_media: bool = False,
        quiet: bool = False,
    ) -> SnsCollectionResult:
        """采集并解析朋友圈动态，可选下载媒体，不渲染 HTML。"""
        if not (self.db_dir / self.sns_relpath).is_file():
            raise FileNotFoundError(f"未找到朋友圈数据库: {self.db_dir / self.sns_relpath}")

        # 1. 查找目标联系人
        target_info = None
        if not export_all:
            if not target:
                raise ValueError("请指定联系人 target 或设置 export_all=True 导出全量朋友圈")
            target_info = self.contact_resolver.find_contact(target)
            disp_override = (target_name_override or "").strip()
            if disp_override:
                target_info.display_name = disp_override

            if not quiet:
                print("=" * 50)
                print(f"定位到朋友圈联系人: {target_info.display_name}")
                print(f"  微信ID: {target_info.username}")
                print(f"  备注名: {target_info.remark or '(无)'}")
                print(f"  昵称:   {target_info.nick_name or '(无)'}")
                print("=" * 50)
        elif not quiet:
            print("模式: 导出全量好友朋友圈动态")

        # 2. 日期边界解析
        now = datetime.datetime.now(tz=self.tz)
        start_ts = 0
        end_ts = 9999999999
        if start_date:
            start_dt = parse_date_boundary(start_date, is_end=False, default_year=now.year, tz=self.tz)
            start_ts = int(start_dt.timestamp())
        if end_date:
            end_dt = parse_date_boundary(end_date, is_end=True, default_year=now.year, tz=self.tz)
            end_ts = int(end_dt.timestamp())

        # 3. 读取 SnsTimeLine 数据库
        with self.store.connect(self.sns_relpath) as conn:
            cur = conn.cursor()
            if target_info:
                cur.execute(
                    "SELECT tid, content FROM SnsTimeLine WHERE user_name = ? ORDER BY tid DESC",
                    (target_info.username,),
                )
            else:
                cur.execute("SELECT tid, content FROM SnsTimeLine ORDER BY tid DESC")

            rows = cur.fetchall()

        items = []
        for tid, content in rows:
            parsed = parse_sns_item(tid, content, tz=self.tz)
            if parsed and start_ts <= parsed["timestamp"] <= end_ts:
                items.append(parsed)

        # 倒序排列 (最新在前)
        items.sort(key=lambda x: x["timestamp"], reverse=True)
        if not quiet:
            print(f"提取到符合条件的朋友圈动态: {len(items)} 条")

        out_path = Path(output_dir).resolve() if output_dir else Path.cwd() / "exports"
        url_to_local: dict[str, str] = {}
        media_count = 0
        if download_media and items:
            media_dir = out_path / "sns_media"
            url_to_local = download_and_decrypt_sns_media(items, media_dir, quiet=quiet)
            media_count = len(url_to_local)

        return SnsCollectionResult(
            target_profile=target_info,
            items=items,
            url_to_local=url_to_local,
            media_count=media_count,
            output_dir=out_path,
            start_date=start_date,
            end_date=end_date,
        )

    def build_machine_payload(self, collection: SnsCollectionResult) -> dict:
        """把采集结果转换为适合 Agent 读取的 JSON 结构。"""
        contact_map = self.contact_resolver.get_contact_map()

        def display_name_for(username: str, fallback: str = "") -> str:
            if collection.target_profile and username == collection.target_profile.username:
                return collection.target_profile.display_name or username
            profile = contact_map.get(username)
            if profile and profile.display_name:
                return profile.display_name
            return fallback or username

        items_payload = []
        for item in collection.items:
            username = item["username"]
            media_payload = []
            for m in item["media_list"]:
                raw_url = m.get("url", "")
                thumb_url = m.get("thumb", "")
                media_payload.append({
                    "type": "image" if m["type"] == 2 else ("video" if m["type"] == 6 else "other"),
                    "type_code": m["type"],
                    "id": m.get("id", ""),
                    "url": raw_url,
                    "thumb_url": thumb_url,
                    "local_path": collection.url_to_local.get(raw_url) or collection.url_to_local.get(thumb_url),
                    "thumb_local_path": collection.url_to_local.get(thumb_url),
                    "width": m.get("width", 0),
                    "height": m.get("height", 0),
                    "size_bytes": m.get("total_size", 0),
                })

            likes_payload = [
                {
                    "username": like["username"],
                    "display_name": display_name_for(like["username"], like.get("nickname") or ""),
                }
                for like in item["like_list"]
            ]

            comments_payload = []
            for comment in item["comment_list"]:
                comment_ts = comment.get("create_time", 0)
                comment_time = format_timestamp(comment_ts, tz=self.tz)[1] if comment_ts else ""
                comments_payload.append({
                    "username": comment["username"],
                    "display_name": display_name_for(comment["username"], comment.get("nickname") or ""),
                    "reply_username": comment.get("reply_username", ""),
                    "reply_display_name": (
                        display_name_for(comment.get("reply_username", ""), comment.get("reply_nickname") or "")
                        if (comment.get("reply_username") or comment.get("reply_nickname"))
                        else ""
                    ),
                    "content": comment["content"],
                    "timestamp": comment_ts,
                    "time": comment_time,
                })

            items_payload.append({
                "tid": item["tid"],
                "username": username,
                "display_name": display_name_for(username),
                "timestamp": item["timestamp"],
                "datetime": item["full_time"],
                "text": item["title"],
                "description": item["desc"],
                "content_style": item["content_style"],
                "media": media_payload,
                "likes": likes_payload,
                "comments": comments_payload,
            })

        target_payload = None
        if collection.target_profile is not None:
            target = collection.target_profile
            target_payload = {
                "username": target.username,
                "display_name": target.display_name,
                "remark": target.remark,
                "nick_name": target.nick_name,
            }

        return {
            "target": target_payload,
            "since": collection.start_date,
            "until": collection.end_date,
            "count": len(collection.items),
            "media_count": collection.media_count,
            "items": items_payload,
        }

    def export(
        self,
        target: str | None = None,
        export_all: bool = False,
        start_date: str | None = None,
        end_date: str | None = None,
        output_dir: Path | str | None = None,
        output_name: str | None = None,
        target_name_override: str | None = None,
        download_media: bool = False,
    ) -> SnsExportResult:
        """运行完整的朋友圈提取流水线并渲染离线 HTML 网页。"""
        collection = self.collect(
            target=target,
            export_all=export_all,
            start_date=start_date,
            end_date=end_date,
            output_dir=output_dir,
            target_name_override=target_name_override,
            download_media=download_media,
            quiet=False,
        )
        target_info = collection.target_profile
        out_path = collection.output_dir
        out_path.mkdir(parents=True, exist_ok=True)

        if output_name:
            filename = output_name if output_name.endswith(".html") else f"{output_name}.html"
        else:
            filename = f"sns_{target_info.display_name}.html" if target_info else "sns_timeline.html"

        out_html = out_path / filename

        user_header_info = {
            "display": target_info.display_name if target_info else "微信朋友圈",
            "username": target_info.username if target_info else "",
        }
        contact_map = self.contact_resolver.get_contact_map()
        avatar_map = {
            k: v.avatar_base64
            for k, v in contact_map.items()
            if v.avatar_base64
        }

        render_sns_html(
            items=collection.items,
            user_info=user_header_info,
            contact_map=contact_map,
            avatar_map=avatar_map,
            out_html=out_html,
            url_to_local=collection.url_to_local,
        )

        print(f"[导出成功] HTML 网页已保存至: {out_html}")
        return SnsExportResult(
            total_count=len(collection.items),
            html_path=out_html,
            media_count=collection.media_count,
            target_profile=target_info,
        )
