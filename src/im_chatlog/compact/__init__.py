# -*- coding: utf-8 -*-
"""平台无关的紧凑聊天记录处理层。"""

from .models import (
    CompactEvent,
    CompactForward,
    CompactForwardChild,
    CompactOptions,
    CompactResult,
)
from .processor import process_events
from .summary import generate_summary_text
from .writer import default_summary_path, write_compact, write_compact_csv

__all__ = [
    "CompactEvent",
    "CompactForward",
    "CompactForwardChild",
    "CompactOptions",
    "CompactResult",
    "process_events",
    "generate_summary_text",
    "default_summary_path",
    "write_compact",
    "write_compact_csv",
]
