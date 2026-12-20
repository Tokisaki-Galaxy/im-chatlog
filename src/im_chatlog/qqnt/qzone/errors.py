# -*- coding: utf-8 -*-
"""QQ 空间模块异常类型"""


class QzoneError(Exception):
    """QQ 空间访问基础异常"""


class QzoneAuthError(QzoneError):
    """登录态缺失或失效"""


class QzoneRateLimitError(QzoneError):
    """接口限流"""


class QzonePermissionError(QzoneError):
    """空间权限受限"""


class QzoneParseError(QzoneError):
    """响应解析失败"""


class QzoneNetworkError(QzoneError):
    """网络请求失败"""
