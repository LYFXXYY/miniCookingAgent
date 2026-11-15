"""BM25 + dense + RRF retrieval over indexed Excel field chunks."""

from __future__ import annotations

import json
import os
from functools import lru_cache
from pathlib import Path
from typing import Callable, Iterable

import numpy as np
from scipy import sparse
from sklearn.feature_extraction.text import CountVectorizer

from .index_builder import DEFAULT_MODEL_PATH


RRF_K = 60


@lru_cache(maxsize=1)
def _load_embedding_model():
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


def _default_encode_query(text: str) -> np.ndarray:
    return _load_embedding_model().encode(
        [text], normalize_embeddings=True, show_progress_bar=False
    ).astype("float32")[0]


@lru_cache(maxsize=20)
def _load_field_index(field_dir_text: str) -> tuple[list[dict], sparse.csr_matrix, dict[str, int], np.ndarray]:
    field_dir = Path(field_dir_text)
    with (field_dir / "chunks.jsonl").open("r", encoding="utf-8") as stream:
        chunks = [json.loads(line) for line in stream if line.strip()]
    bm25 = sparse.load_npz(field_dir / "bm25.npz").tocsr()
    vocabulary = json.loads((field_dir / "bm25_vocabulary.json").read_text(encoding="utf-8"))
    embeddings = np.load(field_dir / "embeddings.npy", mmap_mode="r", allow_pickle=False)
    return chunks, bm25, vocabulary, embeddings


def _rank(scores: np.ndarray, *, top_k: int, positive_only: bool) -> list[int]:
    if scores.size == 0:
        return []
    order = np.argsort(-scores)[: min(top_k, scores.size)]
    return [
        int(index) for index in order
        if np.isfinite(float(scores[int(index)]))
        and (not positive_only or float(scores[int(index)]) > 0)
    ]


def hybrid_search(
    query: str,
    *,
    index_dir: Path,
    field: str = "profile",
    allowed_cook_ids: Iterable[str] | None = None,
    encode_query: Callable[[str], np.ndarray] | None = None,
    channel_top_k: int = 30,
    limit: int = 10,
) -> tuple[list[dict], dict]:
    """Return RRF-ranked chunks plus a serializable retrieval trace."""
    field_dir = index_dir / field
    chunks, bm25, vocabulary, embeddings = _load_field_index(str(field_dir.resolve()))
    allowed = {str(item) for item in (allowed_cook_ids or []) if str(item)}

    vectorizer = CountVectorizer(
        analyzer="char", ngram_range=(1, 3), lowercase=False, vocabulary=vocabulary, dtype=np.float32
    )
    query_counts = vectorizer.transform([query])
    query_counts.data[:] = 1.0
    bm25_scores = (bm25 @ query_counts.T).toarray().reshape(-1).astype("float32")

    encoder = encode_query or _default_encode_query
    query_embedding = np.asarray(encoder(query), dtype="float32").reshape(-1)
    query_embedding /= max(float(np.linalg.norm(query_embedding)), 1e-12)
    if embeddings.shape[1] != query_embedding.shape[0]:
        raise ValueError(
            f"query embedding dimension {query_embedding.shape[0]} does not match index {embeddings.shape[1]}"
        )
    dense_scores = np.asarray(embeddings @ query_embedding, dtype="float32")

    if allowed:
        mask = np.asarray([str(item.get("cook_id")) in allowed for item in chunks], dtype=bool)
        bm25_scores = np.where(mask, bm25_scores, -np.inf)
        dense_scores = np.where(mask, dense_scores, -np.inf)

    bm25_order = _rank(bm25_scores, top_k=channel_top_k, positive_only=True)
    dense_order = _rank(dense_scores, top_k=channel_top_k, positive_only=False)
    fused: dict[int, float] = {}
    bm25_rank = {index: rank for rank, index in enumerate(bm25_order, start=1)}
    dense_rank = {index: rank for rank, index in enumerate(dense_order, start=1)}
    for ranking in (bm25_order, dense_order):
        for rank, index in enumerate(ranking, start=1):
            fused[index] = fused.get(index, 0.0) + 1.0 / (RRF_K + rank)

    results: list[dict] = []
    for index, rrf_score in sorted(fused.items(), key=lambda item: (-item[1], item[0]))[:limit]:
        item = dict(chunks[index])
        item.update(
            {
                "rrf_score": float(rrf_score),
                "bm25_rank": bm25_rank.get(index),
                "bm25_score": float(bm25_scores[index]) if np.isfinite(bm25_scores[index]) else None,
                "dense_rank": dense_rank.get(index),
                "dense_score": float(dense_scores[index]) if np.isfinite(dense_scores[index]) else None,
                "dual_channel": index in bm25_rank and index in dense_rank,
            }
        )
        results.append(item)

    return results, {
        "field": field,
        "bm25_top_k": channel_top_k,
        "dense_top_k": channel_top_k,
        "rrf_k": RRF_K,
        "bm25_hits": len(bm25_order),
        "dense_hits": len(dense_order),
        "fused_hits": len(fused),
    }
