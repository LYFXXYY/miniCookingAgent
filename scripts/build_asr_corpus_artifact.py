"""Generate the small ASR vocabulary from a prebuilt Excel-RAG records file."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from types import SimpleNamespace

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from backend.asr_corpus import DEFAULT_ARTIFACT_MAX_CHARS, build_corpus_from_records
from scripts.deployment_preflight import read_env_file


def main() -> int:
    parser = argparse.ArgumentParser(description="从 records.jsonl 生成 ASR 领域语料")
    parser.add_argument("--root", type=Path, default=PROJECT_ROOT)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    env = read_env_file((args.env_file or root / ".env").resolve())
    configured = Path(env.get("MINICOOK_EXCEL_RAG_INDEX_DIR", "backend/.cache/excel_rag"))
    index_dir = configured if configured.is_absolute() else (root / configured).resolve()
    source = index_dir / "records.jsonl"
    target = index_dir / "asr_corpus.txt"
    if target.is_file() and target.stat().st_size > 0 and not args.force:
        print(f"[asr-corpus] 已存在：{target}")
        return 0
    if not source.is_file():
        raise SystemExit(f"records.jsonl 不存在：{source}")
    records = []
    with source.open(encoding="utf-8") as stream:
        for line in stream:
            if line.strip():
                records.append(SimpleNamespace(**json.loads(line)))
    corpus = build_corpus_from_records(records, max_chars=DEFAULT_ARTIFACT_MAX_CHARS)
    if not corpus:
        raise SystemExit("records.jsonl 未生成有效 ASR 语料")
    target.write_text(corpus, encoding="utf-8")
    print(f"[asr-corpus] 已生成：{target}（{len(corpus)} 字符）")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
