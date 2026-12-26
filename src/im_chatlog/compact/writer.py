# -*- coding: utf-8 -*-
"""紧凑 CSV 与摘要文件写出。"""

from __future__ import annotations

import csv
from pathlib import Path

from .models import CompactResult


def default_summary_path(csv_path: Path | str) -> Path:
    """由紧凑 CSV 路径推导摘要文件路径，兼容旧的 ``_preprocessed`` 后缀。"""
    path = Path(csv_path)
    stem = path.stem
    if stem.endswith("_preprocessed"):
        stem = stem[: -len("_preprocessed")]
    return path.with_name(f"{stem}_summary.txt")


def write_compact_csv(result: CompactResult, output_path: Path | str) -> Path:
    path = Path(output_path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as handle:
        writer = csv.writer(handle)
        writer.writerow(result.header)
        writer.writerows(result.rows)
    return path


def write_compact(
    result: CompactResult,
    output_path: Path | str,
    *,
    summary_path: Path | str | None = None,
    include_summary: bool = True,
) -> tuple[Path, Path | None]:
    """写出紧凑 CSV，并按需写出摘要文本。"""
    csv_path = write_compact_csv(result, output_path)
    if not include_summary:
        return csv_path, None

    target_summary = (
        Path(summary_path).resolve()
        if summary_path is not None
        else default_summary_path(csv_path)
    )
    target_summary.parent.mkdir(parents=True, exist_ok=True)
    with target_summary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(result.summary_text)
    return csv_path, target_summary
