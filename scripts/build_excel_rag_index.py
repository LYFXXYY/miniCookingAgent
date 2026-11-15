"""Build or incrementally refresh the Excel recipe hybrid index."""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.excel_rag.index_builder import build_excel_rag_index
from backend.excel_rag.index_store import DEFAULT_INDEX_DIR


_configured_source = os.getenv("MINICOOK_EXCEL_RAG_SOURCE", "").strip()
DEFAULT_SOURCE = (
    (ROOT / _configured_source).resolve()
    if _configured_source and not Path(_configured_source).is_absolute()
    else Path(_configured_source)
    if _configured_source
    else ROOT / "config" / "拆分火力过程-来自寻医问道-可以上知识图谱-26-07-10.xlsx"
)


def main() -> int:
    parser = argparse.ArgumentParser(description="构建 Excel 菜谱 BM25 + GTE 向量索引")
    parser.add_argument("--source", type=Path, default=DEFAULT_SOURCE)
    parser.add_argument("--index-dir", type=Path, default=DEFAULT_INDEX_DIR)
    args = parser.parse_args()
    manifest = build_excel_rag_index(args.source, args.index_dir)
    print(json.dumps(manifest, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
