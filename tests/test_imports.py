# -*- coding: utf-8 -*-
from __future__ import annotations

import importlib

import pytest


@pytest.mark.parametrize(
    "module",
    [
        "im_chatlog.cli",
        "im_chatlog.config",
        "im_chatlog.db",
        "im_chatlog.db.cipher",
        "im_chatlog.db.database",
        "im_chatlog.db.vfs",
        "im_chatlog.db.wal",
        "im_chatlog.wechat.db",
        "im_chatlog.qqnt.db",
        "im_chatlog.opencode.service",
        "im_chatlog.opencode.cli",
    ],
)
def test_module_imports_standalone(module):
    """每个模块都必须能独立导入，不受导入顺序影响。"""
    imported = importlib.import_module(module)
    assert imported is not None


def test_qq_store_importable_before_resolver():
    db_module = importlib.import_module("im_chatlog.qqnt.db")
    assert hasattr(db_module, "QQStore")


def test_wechat_store_importable_first():
    importlib.import_module("im_chatlog.wechat.db")
    from im_chatlog.wechat.db import WeChatStore

    assert WeChatStore.__name__ == "WeChatStore"
