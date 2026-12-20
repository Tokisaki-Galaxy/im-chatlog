# -*- coding: utf-8 -*-
"""QQ 空间客户端、解析器与 CLI 离线测试"""

from __future__ import annotations

import json
from urllib.parse import parse_qs, urlparse

import httpx
import pytest

from im_chatlog.qqnt.qzone import auth
from im_chatlog.qqnt.qzone.client import (
    DETAIL_URL,
    FEEDS_URL,
    LIST_URL,
    TRAFFIC_URL,
    QzoneClient,
)
from im_chatlog.qqnt.qzone.parser import (
    extract_feed_meta,
    merge_detail,
    parse_emotion_dict,
    parse_feed_cursor,
    parse_feeds_response,
    parse_jsonp,
    parse_messages_response,
    parse_time_text,
)
from im_chatlog.qqnt.qzone.renderer import render_qzone_html
from im_chatlog.qqnt.qzone.service import QzoneService


def make_feed_html(tid: str, uin: str, text: str, abstime: int, comment: str = "") -> str:
    comment_html = ""
    if comment:
        comment_html = (
            "<div class='comments-list'><ul>"
            f"<li class='comments-item bor3' data-uin='456' data-tid='1' data-nick='Bob'>"
            f"<div class='comments-content'><a class='nickname'>Bob</a>: {comment}"
            "<div class='comments-op'>reply</div></div>"
            "<span class='state'>昨天 12:30</span></li></ul></div>"
        )
    return (
        f"<div id='feed_{uin}_311_0_{abstime}_0_1'>"
        f"<i name='feed_data' data-tid='{tid}' data-uin='{uin}' data-abstime='{abstime}'></i>"
        f"<a class='f-name'>Alice</a><div class='f-info'>{text}</div>"
        "<div class='img-box'><a class='img-item' "
        "data-pickey='tid,https://photo.store.qq.com/orig.jpg' "
        "data-width='1080' data-height='720'>"
        "<img src='https://a1.qpic.cn/thumb.jpg'></a></div>"
        f"{comment_html}</div>"
    )


def jsonp(callback: str, payload: dict) -> str:
    return f"{callback}({json.dumps(payload, ensure_ascii=False)});"


def test_cookie_helpers_and_session_roundtrip(tmp_path):
    cookies = auth.parse_cookie_string("uin=o00123; p_skey=abc123; skey=def; foo=bar")
    assert auth.normalize_uin(cookies["uin"]) == "123"
    assert auth.calc_gtk("abc123") == 1900538817
    session = auth.session_from_cookies(cookies)
    assert session.uin == "123"
    path = tmp_path / "qzone.json"
    saved = auth.save_session(session, path)
    assert saved == path
    loaded = auth.load_session(path)
    assert loaded is not None
    assert loaded.uin == "123"
    assert loaded.cookies["p_skey"] == "abc123"
    assert auth.clear_session(path) is True
    assert auth.load_session(path) is None


def test_cookie_file_variants(tmp_path):
    cookie_txt = tmp_path / "cookies.txt"
    cookie_txt.write_text(
        ".qq.com\tTRUE\t/\tFALSE\t0\tuin\to123\n"
        ".qzone.qq.com\tTRUE\t/\tFALSE\t0\tp_skey\tkey123\n",
        encoding="utf-8",
    )
    parsed = auth.parse_cookie_file(cookie_txt)
    assert parsed["uin"] == "o123"
    assert parsed["p_skey"] == "key123"
    json_file = tmp_path / "cookies.json"
    json_file.write_text(json.dumps({"cookies": {"uin": "456", "p_skey": "k"}}), encoding="utf-8")
    assert auth.parse_cookie_file(json_file)["uin"] == "456"


def test_jsonp_and_time_parser():
    data = parse_jsonp("_preloadCallback({\"code\":0,\"value\":undefined});")
    assert data == {"code": 0, "value": None}
    real_shape = parse_jsonp("{code:0,data:{main:{hasMoreFeeds:true},data:[undefined]}}")
    assert real_shape["data"]["main"]["hasMoreFeeds"] is True
    anchor = 1700000000
    assert parse_time_text("2026-10-29 12:26", anchor_ts=anchor) > 0
    assert parse_time_text("昨天 12:30", anchor_ts=anchor) > 0
    assert parse_time_text("12:30", anchor_ts=anchor) > 0
    assert parse_time_text("", anchor_ts=anchor) == 0


def test_parse_emotion_dict_and_comments():
    msg = {
        "tid": "t1",
        "uin": 123,
        "nickname": "Alice",
        "created_time": 1795671721,
        "content": "hi",
        "cmtnum": 1,
        "likenum": 1,
        "fwdnum": 2,
        "pic": [{"url1": "https://a.qpic.cn/1.jpg",
                 "url2": "https://photo.store.qq.com/orig.jpg", "width": 100, "height": 200}],
        "commentlist": [{
            "tid": 1, "uin": 456, "name": "Bob", "content": "comment",
            "create_time": 1795671800,
            "list_3": [{
                "tid": 2, "uin": 123, "name": "Alice", "content": "reply",
                "create_time": 1795671900, "reply_uin": 456,
            }],
        }],
        "likeman": [{"uin": 789, "name": "Carol"}],
        "source_name": "iPhone",
    }
    item = parse_emotion_dict(msg)
    assert item["tid"] == "t1"
    assert item["media"][0]["url"] == "https://photo.store.qq.com/orig.jpg"
    assert len(item["comments"]) == 2
    assert item["comments"][1]["parent_id"] == 1
    assert item["comments"][1]["reply_to_uin"] == "456"
    assert item["likes"][0]["nickname"] == "Carol"
    assert item["stats"]["forward"] == 2
    parsed = parse_messages_response({"msglist": [msg]}, "123")
    assert parsed[0]["nickname"] == "Alice"


def test_parse_emotion_dict_ignores_conlist_as_comments():
    item = parse_emotion_dict({
        "tid": "t1", "uin": 123, "commentlist": None, "cmtnum": 0,
        "conlist": [{"con": "body part", "type": 2}],
    })
    assert item["comments"] == []
    assert item["comment_count"] == 0


def test_parse_feeds_html_and_cursor():
    html = make_feed_html("tid-1", "123", "Hello", 1795671721, comment="nice")
    payload = {
        "code": 0,
        "data": {
            "main": {"hasMoreFeeds": True, "externparam": "basetime=1795600000&pagenum=2"},
            "data": [{"appid": 311, "uin": "123", "key": "tid-1", "html": html}],
        },
    }
    items = parse_feeds_response(payload)
    assert len(items) == 1
    item = items[0]
    assert item["tid"] == "tid-1"
    assert item["text"] == "Hello"
    assert item["media"][0]["url"] == "https://photo.store.qq.com/orig.jpg"
    assert item["comments"][0]["content"] == "nice"
    meta = extract_feed_meta(payload)
    assert meta["has_more"] is True
    assert parse_feed_cursor(meta["externparam"], 1) == (2, 1795600000)


def test_placeholder_detail_merge():
    html = make_feed_html("tid-1", "123", "功能内测中，内容暂不支持查看", 1795671721)
    payload = {
        "code": 0,
        "data": {
            "main": {"hasMoreFeeds": False, "externparam": ""},
            "data": [{"appid": 311, "uin": "123", "key": "tid-1", "html": html}],
        },
    }
    item = parse_feeds_response(payload)[0]
    detail = parse_emotion_dict({
        "tid": "tid-1", "uin": "123", "content": "recovered",
        "pic": [{"url1": "https://a.qpic.cn/recovered.jpg"}],
    }, source="detail")
    merged = merge_detail(item, detail)
    assert merged["text"] == "recovered"
    assert merged["detail_loaded"] is True


def make_service(handler, uin: str = "123"):
    session = auth.session_from_cookies({"uin": uin, "p_skey": "abc123"})
    http_client = httpx.Client(transport=httpx.MockTransport(handler))
    client = QzoneClient(session, client=http_client, delay=0)
    return QzoneService(session, client=client), http_client


def test_service_collect_messages():
    response = {
        "code": 0,
        "logininfo": {"name": "Alice"},
        "msglist": [{
            "tid": "t1", "uin": 123, "nickname": "Alice", "created_time": 1795671721,
            "content": "hi", "cmtnum": 0,
            "pic": [{"url1": "https://a.qpic.cn/1.jpg"}],
        }],
    }

    def handler(request):
        assert request.url.path.endswith("emotion_cgi_msglist_v6")
        return httpx.Response(200, text=jsonp("_preloadCallback", response))

    service, http_client = make_service(handler)
    try:
        payload = service.collect(target_uin="123", quiet=True)
    finally:
        http_client.close()
    assert payload["count"] == 1
    assert payload["items"][0]["text"] == "hi"
    assert payload["items"][0]["media"][0]["url"] == "https://a.qpic.cn/1.jpg"
    assert payload["target"]["display_name"] == "Alice"


def test_service_falls_back_to_feeds3_on_rate_limit():
    feed_html = make_feed_html("tid-1", "123", "Hello", 1795671721)
    feed_payload = {
        "code": 0,
        "data": {
            "main": {"hasMoreFeeds": False, "externparam": ""},
            "data": [{"appid": 311, "uin": "123", "key": "tid-1", "html": feed_html}],
        },
    }

    def handler(request):
        if request.url.path.endswith("emotion_cgi_msglist_v6"):
            return httpx.Response(200, text=jsonp("_preloadCallback", {
                "code": -10000, "message": "使用人数过多，请稍后再试",
            }))
        assert request.url.path.endswith("feeds3_html_more")
        params = parse_qs(urlparse(str(request.url)).query)
        assert params["scope"] == ["0"]
        assert params["uinlist"] == ["123"]
        return httpx.Response(200, text=jsonp("_Callback", feed_payload))

    service, http_client = make_service(handler, uin="999")
    try:
        payload = service.collect(target_uin="123", quiet=True)
    finally:
        http_client.close()
    assert payload["count"] == 1
    assert payload["items"][0]["source"] == "feeds3"
    assert any("限流" in warning for warning in payload["warnings"])


def test_service_feeds3_cursor_pagination():
    page_feeds = {
        1: {
            "code": 0,
            "data": {
                "main": {"hasMoreFeeds": True, "externparam": "basetime=1795600000&pagenum=2"},
                "data": [{"appid": 311, "uin": "123", "key": "tid-1",
                          "html": make_feed_html("tid-1", "123", "one", 1795671721)}],
            },
        },
        2: {
            "code": 0,
            "data": {
                "main": {"hasMoreFeeds": False, "externparam": ""},
                "data": [{"appid": 311, "uin": "123", "key": "tid-2",
                          "html": make_feed_html("tid-2", "123", "two", 1795600000)}],
            },
        },
    }
    seen_params = []

    def handler(request):
        if request.url.path.endswith("emotion_cgi_msglist_v6"):
            return httpx.Response(200, text=jsonp("_preloadCallback", {
                "code": -10000, "message": "limit",
            }))
        assert request.url.path.endswith("feeds3_html_more")
        params = parse_qs(urlparse(str(request.url)).query)
        seen_params.append(params)
        page = int(params["pagenum"][0])
        return httpx.Response(200, text=jsonp("_Callback", page_feeds[page]))

    service, http_client = make_service(handler)
    try:
        payload = service.collect(target_uin="123", quiet=True)
    finally:
        http_client.close()
    assert payload["count"] == 2
    assert [params["pagenum"][0] for params in seen_params] == ["1", "2"]
    assert seen_params[1]["begintime"] == ["1795600000"]
    assert seen_params[0]["refresh"] == ["1"]
    assert seen_params[1]["refresh"] == ["0"]


def test_service_placeholder_detail_recovery():
    feed_html = make_feed_html("tid-1", "123", "功能内测中，内容暂不支持查看", 1795671721)
    feed_payload = {
        "code": 0,
        "data": {
            "main": {"hasMoreFeeds": False, "externparam": ""},
            "data": [{"appid": 311, "uin": "123", "key": "tid-1", "html": feed_html}],
        },
    }
    detail_payload = {
        "code": 0, "uin": "123", "tid": "tid-1", "content": "recovered",
        "pic": [{"url1": "https://a.qpic.cn/recovered.jpg"}],
    }

    def handler(request):
        if request.url.path.endswith("emotion_cgi_msglist_v6"):
            return httpx.Response(200, text=jsonp("_preloadCallback", {
                "code": -10000, "message": "limit",
            }))
        if request.url.path.endswith("feeds3_html_more"):
            return httpx.Response(200, text=jsonp("_Callback", feed_payload))
        assert request.url.path.endswith("emotion_cgi_msgdetail_v6")
        assert request.url.host == "h5.qzone.qq.com"
        return httpx.Response(200, json=detail_payload)

    service, http_client = make_service(handler)
    try:
        payload = service.collect(target_uin="123", quiet=True)
    finally:
        http_client.close()
    item = payload["items"][0]
    assert item["text"] == "recovered"
    assert item["detail_loaded"] is True
    assert any(media["url"] == "https://a.qpic.cn/recovered.jpg" for media in item["media"])


def test_service_with_likes_enrichment():
    messages = {
        "code": 0,
        "msglist": [{
            "tid": "t1", "uin": 123, "nickname": "Alice", "created_time": 1795671721,
            "content": "hi", "cmtnum": 2,
            "commentlist": [
                {"tid": 1, "uin": 456, "name": "Bob", "content": "nice", "create_time": 1795671800},
                {"tid": 2, "uin": 789, "name": "Carol", "content": "ok", "create_time": 1795671900},
            ],
        }],
    }
    traffic = {
        "code": 0,
        "data": [{
            "current": {
                "cntdata": {"like": 2},
                "likedata": {"cnt": 2, "ilike": 1, "list": [[456, "Bob", 0], [789, "Carol", 0]]},
                "newdata": {"LIKE": 2, "CS": 2, "PRD": 88, "ZS": 1},
            },
        }],
    }

    def handler(request):
        if request.url.path.endswith("emotion_cgi_msglist_v6"):
            return httpx.Response(200, text=jsonp("_preloadCallback", messages))
        assert request.url.path.endswith("qz_opcnt2")
        params = parse_qs(urlparse(str(request.url)).query)
        assert params["unikey"] == ["http://user.qzone.qq.com/123/mood/t1"]
        return httpx.Response(200, text=jsonp("_Callback", traffic))

    service, http_client = make_service(handler)
    try:
        payload = service.collect(target_uin="123", with_likes=True, quiet=True)
    finally:
        http_client.close()
    item = payload["items"][0]
    assert item["like_count"] == 2
    assert item["liked"] is True
    assert item["like_complete"] is True
    assert [like["display_name"] for like in item["likes"]] == ["Bob", "Carol"]
    assert item["stats"]["read"] == 88
    assert item["comment_count"] == 2
    assert len(item["comments"]) == 2


def test_renderer_escapes_content():
    payload = {
        "target": {"uin": "123", "display_name": "Alice"},
        "count": 1,
        "items": [{
            "tid": "t1", "uin": "123", "display_name": "Alice",
            "datetime": "2026-11-26 13:42:00", "text": "<script>alert(1)</script>",
            "media": [], "likes": [], "comments": [], "stats": {},
        }],
    }
    page = render_qzone_html(payload)
    assert "&lt;script&gt;" in page
    assert "<script>alert(1)</script>" not in page


def test_qzone_cli_login_status_query_parser_roundtrip(tmp_path, monkeypatch, capsys):
    session_path = tmp_path / "qzone.json"
    monkeypatch.setenv("IM_CHATLOG_QZONE_SESSION", str(session_path))
    from im_chatlog.qqnt.cli import main

    main(["qzone", "login", "--cookie", "uin=o123; p_skey=abc123", "--json"])
    login_out = json.loads(capsys.readouterr().out)
    assert login_out["ok"] is True
    assert login_out["uin"] == "123"
    assert session_path.is_file()

    main(["qzone", "status", "--json"])
    status_out = json.loads(capsys.readouterr().out)
    assert status_out["configured"] is True
    assert status_out["uin"] == "123"

    main(["qzone", "logout", "--json"])
    logout_out = json.loads(capsys.readouterr().out)
    assert logout_out["deleted"] is True

    from im_chatlog.qqnt.cli import build_parser

    args = build_parser().parse_args(["qzone", "-c", "123", "--json"])
    assert args.subcommand == "qzone"
    assert args.json is True
    args_login = build_parser().parse_args(["qzone", "login", "--json"])
    assert args_login.json is True
    args_status = build_parser().parse_args(["qzone", "status", "--json"])
    assert args_status.json is True


@pytest.mark.parametrize("path", [LIST_URL, FEEDS_URL, DETAIL_URL, TRAFFIC_URL])
def test_endpoint_constants(path):
    assert path.startswith("https://")
