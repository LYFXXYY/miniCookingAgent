"""Offline BM25 and dense-index builder for Excel recipes."""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
from dataclasses import asdict
from functools import lru_cache
from pathlib import Path
from typing import Callable

import numpy as np
from scipy import sparse
from sklearn.feature_extraction.text import CountVectorizer

from backend.asr_corpus import DEFAULT_ARTIFACT_MAX_CHARS, build_corpus_from_records

from .source import ExcelRecipeRecord, load_excel_recipe_records


PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
DEFAULT_MODEL_PATH = Path(
    os.getenv("MINICOOK_EMBEDDING_MODEL_DIR") or PROJECT_ROOT / "models" / "gte-large-zh"
)
INDEX_SCHEMA_VERSION = "1.0"
FIELD_LABELS = {
    "profile": "菜谱概况",
    "full_recipe": "完整做法",
    "prep": "备菜过程",
    "cooking_process": "下锅过程",
    "tips": "烹饪提示",
}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _default_model_fingerprint() -> str:
    digest = hashlib.sha256()
    for path in sorted(item for item in DEFAULT_MODEL_PATH.rglob("*") if item.is_file()):
        stat = path.stat()
        digest.update(str(path.relative_to(DEFAULT_MODEL_PATH)).encode("utf-8"))
        digest.update(f"\0{stat.st_size}\0{stat.st_mtime_ns}".encode("ascii"))
    return f"gte-large-zh:{digest.hexdigest()}"


def _profile_text(record: ExcelRecipeRecord) -> str:
    return "\n".join(
        (
            f"菜名：{record.dish_name}",
            f"菜系：{record.cuisine}",
            f"技法：{record.technique}",
            f"口味：{record.taste}",
            f"主要食材：{record.main_ingredients}",
            f"配料：{record.auxiliary_ingredients}",
            f"调味品：{record.seasonings}",
            f"用餐时间：{'、'.join(record.meal_times)}",
        )
    ).strip()


def _step_chunks(text: str, *, max_chars: int = 360) -> list[str]:
    value = str(text or "").strip()
    if not value:
        return []
    if len(value) <= max_chars:
        return [value]
    parts = [item.strip() for item in re.split(r"(?<=；)|(?<=。)|(?<=;)\s*", value) if item.strip()]
    chunks: list[str] = []
    current = ""
    for part in parts:
        if current and len(current) + len(part) > max_chars:
            chunks.append(current)
            current = part
        else:
            current += part
    if current:
        chunks.append(current)
    return chunks or [value]


def _record_chunks(record: ExcelRecipeRecord) -> dict[str, list[str]]:
    return {
        "profile": [_profile_text(record)],
        "full_recipe": _step_chunks(record.cooking_method),
        "prep": _step_chunks(record.prep_process),
        "cooking_process": _step_chunks(record.cooking_process),
        "tips": _step_chunks(record.cooking_tips),
    }


@lru_cache(maxsize=1)
def _embedding_model():
    if not DEFAULT_MODEL_PATH.is_dir():
        raise FileNotFoundError(f"本地 embedding 模型不存在：{DEFAULT_MODEL_PATH}")
    from sentence_transformers import SentenceTransformer
    import torch

    requested = os.getenv("EXCEL_RAG_EMBEDDING_DEVICE", "cuda").strip().lower()
    if requested == "cuda" and not torch.cuda.is_available():
        requested = "cpu"

    return SentenceTransformer(
        str(DEFAULT_MODEL_PATH),
        device=requested,
        model_kwargs={"attn_implementation": "eager"},
    )


def _default_encode_documents(texts: list[str]) -> np.ndarray:
    model = _embedding_model()
    batch_size = int(os.getenv("EXCEL_RAG_EMBEDDING_BATCH_SIZE", "32"))
    stream_size = int(os.getenv("EXCEL_RAG_EMBEDDING_STREAM_SIZE", "512"))
    batches: list[np.ndarray] = []
    for start in range(0, len(texts), stream_size):
        batches.append(
            model.encode(
                texts[start:start + stream_size],
                batch_size=batch_size,
                normalize_embeddings=True,
                show_progress_bar=False,
            ).astype("float32")
        )
        print(f"[excel-rag] embedded {min(start + stream_size, len(texts))}/{len(texts)}", flush=True)
    return np.concatenate(batches, axis=0)


def _previous_embeddings(index_roots: list[Path], field: str) -> dict[str, np.ndarray]:
    """Load reusable vectors by content hash from a checkpoint or published index."""
    reusable: dict[str, np.ndarray] = {}
    for root in index_roots:
        field_dir = root / field
        chunks_path = field_dir / "chunks.jsonl"
        embeddings_path = field_dir / "embeddings.npy"
        if not chunks_path.is_file() or not embeddings_path.is_file():
            continue
        try:
            chunks = [json.loads(line) for line in chunks_path.read_text(encoding="utf-8").splitlines() if line]
            embeddings = np.load(embeddings_path, mmap_mode="r", allow_pickle=False)
            if len(chunks) != embeddings.shape[0]:
                continue
            for index, chunk in enumerate(chunks):
                chunk_hash = str(chunk.get("chunk_hash") or "")
                if chunk_hash and chunk_hash not in reusable:
                    reusable[chunk_hash] = np.asarray(embeddings[index], dtype="float32").copy()
        except (OSError, ValueError, json.JSONDecodeError):
            continue
    return reusable


def _normalize_embeddings(values: np.ndarray) -> np.ndarray:
    matrix = np.asarray(values, dtype="float32")
    if matrix.ndim != 2:
        raise ValueError("embedding encoder must return a two-dimensional array")
    norms = np.linalg.norm(matrix, axis=1, keepdims=True)
    return matrix / np.maximum(norms, 1e-12)


def _build_bm25(documents: list[str], output_dir: Path) -> None:
    vectorizer = CountVectorizer(analyzer="char", ngram_range=(1, 3), lowercase=False, dtype=np.float32)
    counts = vectorizer.fit_transform(documents).tocsr().astype("float32")
    row_lengths = np.asarray(counts.sum(axis=1)).reshape(-1).astype("float32")
    average_length = float(row_lengths.mean()) if len(row_lengths) else 1.0
    document_frequency = np.asarray((counts > 0).sum(axis=0)).reshape(-1).astype("float32")
    document_count = counts.shape[0]
    idf = np.log1p((document_count - document_frequency + 0.5) / (document_frequency + 0.5)).astype("float32")

    coo = counts.tocoo()
    k1, b = 1.5, 0.75
    denominator = coo.data + k1 * (1.0 - b + b * row_lengths[coo.row] / max(average_length, 1e-6))
    weighted = idf[coo.col] * (coo.data * (k1 + 1.0) / denominator)
    bm25 = sparse.csr_matrix((weighted, (coo.row, coo.col)), shape=counts.shape, dtype="float32")
    sparse.save_npz(output_dir / "bm25.npz", bm25, compressed=True)
    (output_dir / "bm25_vocabulary.json").write_text(
        json.dumps(vectorizer.vocabulary_, ensure_ascii=False, sort_keys=True), encoding="utf-8"
    )


def _atomic_publish(staging: Path, destination: Path) -> None:
    backup = destination.with_name(destination.name + ".previous")
    if backup.exists():
        shutil.rmtree(backup)
    if destination.exists():
        destination.replace(backup)
    staging.replace(destination)
    if backup.exists():
        shutil.rmtree(backup)


def build_excel_rag_index(
    source_path: Path | str,
    index_dir: Path | str,
    *,
    encode_documents: Callable[[list[str]], np.ndarray] | None = None,
    embedding_fingerprint: str | None = None,
) -> dict[str, object]:
    """Build and atomically publish all Excel hybrid-retrieval artifacts."""
    source = Path(source_path).resolve()
    destination = Path(index_dir).resolve()
    staging = destination.with_name(destination.name + ".staging")
    # Keep a prior staging directory as a resumable per-field checkpoint. Content
    # hashes prevent stale vectors from being reused for changed chunks.
    staging.mkdir(parents=True, exist_ok=True)

    records = load_excel_recipe_records(source)
    encoder = encode_documents or _default_encode_documents
    if embedding_fingerprint:
        encoder_fingerprint = embedding_fingerprint
    elif encode_documents is None:
        encoder_fingerprint = _default_model_fingerprint()
    else:
        encoder_fingerprint = (
            f"injected:{getattr(encode_documents, '__module__', '')}."
            f"{getattr(encode_documents, '__qualname__', type(encode_documents).__name__)}"
        )
    with (staging / "records.jsonl").open("w", encoding="utf-8") as stream:
        for record in records:
            stream.write(json.dumps(asdict(record), ensure_ascii=False) + "\n")
    asr_corpus = build_corpus_from_records(records, max_chars=DEFAULT_ARTIFACT_MAX_CHARS)
    (staging / "asr_corpus.txt").write_text(asr_corpus, encoding="utf-8")

    chunks_by_field: dict[str, list[dict[str, object]]] = {field: [] for field in FIELD_LABELS}
    for record in records:
        for field, texts in _record_chunks(record).items():
            for part_index, raw_text in enumerate(texts):
                document = f"菜名：{record.dish_name}\n字段：{FIELD_LABELS[field]}\n内容：{raw_text}"
                chunk_hash = hashlib.sha256(
                    f"{encoder_fingerprint}\0{record.cook_id}\0{field}\0{part_index}\0{document}".encode("utf-8")
                ).hexdigest()
                chunks_by_field[field].append(
                    {
                        "chunk_id": f"{record.cook_id}:{field}:{part_index}",
                        "chunk_hash": chunk_hash,
                        "cook_id": record.cook_id,
                        "dish_name": record.dish_name,
                        "field": field,
                        "part_index": part_index,
                        "text": raw_text,
                        "document": document,
                    }
                )

    embedding_dimension = 0
    chunk_counts: dict[str, int] = {}
    for field, chunks in chunks_by_field.items():
        field_dir = staging / field
        field_dir.mkdir(parents=True, exist_ok=True)
        documents = [str(item["document"]) for item in chunks]
        chunk_counts[field] = len(chunks)
        if not documents:
            continue
        reusable = _previous_embeddings([staging, destination], field)
        rows: list[np.ndarray | None] = [reusable.get(str(item["chunk_hash"])) for item in chunks]
        missing_indexes = [index for index, value in enumerate(rows) if value is None]
        if missing_indexes:
            encoded = _normalize_embeddings(encoder([documents[index] for index in missing_indexes]))
            if encoded.shape[0] != len(missing_indexes):
                raise ValueError(f"embedding row count mismatch for field {field}")
            for encoded_index, row_index in enumerate(missing_indexes):
                rows[row_index] = encoded[encoded_index]
        embeddings = _normalize_embeddings(np.stack(rows))
        if embeddings.shape[0] != len(documents):
            raise ValueError(f"embedding row count mismatch for field {field}")
        embedding_dimension = embedding_dimension or int(embeddings.shape[1])
        if int(embeddings.shape[1]) != embedding_dimension:
            raise ValueError("embedding dimensions differ between fields")
        np.save(field_dir / "embeddings.npy", embeddings, allow_pickle=False)
        with (field_dir / "chunks.jsonl").open("w", encoding="utf-8") as stream:
            for item in chunks:
                stream.write(json.dumps(item, ensure_ascii=False) + "\n")
        _build_bm25(documents, field_dir)

    manifest: dict[str, object] = {
        "schema_version": INDEX_SCHEMA_VERSION,
        "source_path": str(source),
        "source_sha256": _sha256_file(source),
        "record_count": len(records),
        "chunk_counts": chunk_counts,
        "embedding_dimension": embedding_dimension,
        "embedding_fingerprint": encoder_fingerprint,
        "fields": list(FIELD_LABELS),
        "asr_corpus": {"filename": "asr_corpus.txt", "chars": len(asr_corpus)},
    }
    (staging / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    _atomic_publish(staging, destination)
    # A manual rebuild may happen in the same long-running developer process.
    # Drop read caches so the next query sees the atomically published files.
    from .index_store import load_index_records
    from .retriever import _load_field_index
    from backend.retrieval_backends import clear_catalog_cache

    load_index_records.cache_clear()
    _load_field_index.cache_clear()
    clear_catalog_cache()
    return manifest
