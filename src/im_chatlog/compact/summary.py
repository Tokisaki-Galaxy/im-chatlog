# -*- coding: utf-8 -*-
"""紧凑摘要文本与 token 估算。"""

from __future__ import annotations

from typing import Any


def generate_summary_text(
    summary: dict[str, Any],
    *,
    title: str = "对话",
    show_platforms: bool = False,
) -> str:
    """按统一格式生成面向模型阅读的摘要文本。"""
    lines: list[str] = []
    lines.append(f"==== {title} LLM 紧凑预处理统计摘要 ====")
    lines.append("")
    if summary.get("range"):
        lines.append(f"时间范围: {summary['range'][0]} ~ {summary['range'][1]}")
    lines.append(f"输出总行数: {summary['rows']} (主对话 + 转发子消息)")
    lines.append(f"切分独立会话数: {summary['sessions']}")
    stats = summary.get("stats", {})
    lines.append(
        f"转发块数: {stats.get('fwd_blocks', 0)} | 转发子消息数: {stats.get('fwd_sub', 0)}"
    )
    quote = summary.get("quote", {})
    lines.append(
        f"引用消息: 精确命中 {quote.get('exact', 0)} | "
        f"疑似命中 {quote.get('like', 0)} | "
        f"未命中 {quote.get('none', 0)}"
    )
    lines.append("")
    lines.append("---- 主对话发送者分布 ----")
    for sender, count in summary.get("main_senders", {}).items():
        pct = count / summary["rows"] * 100 if summary["rows"] else 0
        lines.append(f"{sender}: {count} 条 ({pct:.1f}%)")

    if show_platforms and summary.get("platforms"):
        lines.append("")
        lines.append("---- 平台分布 ----")
        total = sum(summary["platforms"].values())
        for platform, count in summary["platforms"].items():
            pct = count / total * 100 if total else 0
            lines.append(f"{platform}: {count} 条 ({pct:.1f}%)")

    lines.append("")
    token_estimate = summary.get("token_estimate", {})
    chars_per_token = token_estimate.get("chars_per_token", 1.6)
    raw_tokens = token_estimate.get("raw", 0)
    out_tokens = token_estimate.get("out", 0)
    reduction = (1 - out_tokens / raw_tokens) * 100 if raw_tokens else 0
    lines.append(f"---- Token 压缩预估 (按 {chars_per_token:g} 字符/Token 折算) ----")
    lines.append(f"原始文本字符: {summary['raw_chars']} (~{raw_tokens} Token)")
    lines.append(f"紧凑处理字符: {summary['out_chars']} (~{out_tokens} Token)")
    lines.append(f"估算节省 Token: {reduction:.1f}%")
    return "\n".join(lines) + "\n"
