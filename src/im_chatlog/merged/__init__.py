# -*- coding: utf-8 -*-
"""跨平台合并导出模块。

把 QQ NT 与微信的私聊记录规范化为统一的 :class:`MergedMessage`，
再按时间线合并输出，避免把平台差异泄漏到导出层。
"""

from .models import MergedMessage
from .service import MergeExportResult, MergeExportService

__all__ = ["MergedMessage", "MergeExportResult", "MergeExportService"]
