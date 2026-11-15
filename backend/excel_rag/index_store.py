"""Runtime loading for Excel RAG artifacts."""

from __future__ import annotations

import json
import os
from dataclasses import fields
from functools import lru_cache
from pathlib import Path

from .source import ExcelRecipeRecord


PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_INDEX_DIR = Path(
    os.getenv("MINICOOK_EXCEL_RAG_INDEX_DIR") or PROJECT_ROOT / "backend" / ".cache" / "excel_rag"
)


@lru_cache(maxsize=8)
def load_index_records(index_dir: str) -> tuple[ExcelRecipeRecord, ...]:
    path = Path(index_dir) / "records.jsonl"
    if not path.is_file():
        raise FileNotFoundError(f"Excel RAG 索引不存在：{path}")
    allowed = {item.name for item in fields(ExcelRecipeRecord)}
    records: list[ExcelRecipeRecord] = []
    with path.open("r", encoding="utf-8") as stream:
        for line in stream:
            payload = json.loads(line)
            payload = {key: value for key, value in payload.items() if key in allowed}
            payload["meal_times"] = tuple(payload.get("meal_times") or [])
            records.append(ExcelRecipeRecord(**payload))
    return tuple(records)


def resolve_index_dir(index_dir: Path | str | None = None) -> Path:
    return Path(index_dir or DEFAULT_INDEX_DIR).resolve()
