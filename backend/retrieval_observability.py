"""Status and comparable telemetry for retrieval backends."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from backend.excel_rag.index_store import resolve_index_dir
from backend.recipe import DEFAULT_KG_PATH
from backend.retrieval_backends.evidence_projector import PROJECTION_VERSION


RETRIEVAL_CONFIG_VERSION = f"comparison-hybrid-v1/projection-{PROJECTION_VERSION}"


def _file_version(path: Path, prefix: str) -> str:
    if not path.is_file():
        return "unavailable"
    stat = path.stat()
    raw = f"{path.resolve()}:{stat.st_size}:{stat.st_mtime_ns}".encode("utf-8")
    return f"{prefix}-{hashlib.sha256(raw).hexdigest()[:12]}"


def retrieval_backend_status() -> dict[str, dict[str, Any]]:
    kg_path = Path(DEFAULT_KG_PATH).resolve()
    index_dir = resolve_index_dir()
    manifest_path = index_dir / "manifest.json"
    records_path = index_dir / "records.jsonl"
    manifest: dict[str, Any] = {}
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            manifest = {}
    required_field_files = (
        "chunks.jsonl",
        "bm25.npz",
        "bm25_vocabulary.json",
        "embeddings.npy",
    )
    manifest_fields = [
        str(field)
        for field in manifest.get("fields") or []
        if str(field).strip()
    ]
    excel_ready = (
        records_path.is_file()
        and manifest_path.is_file()
        and bool(manifest_fields)
        and all(
            (index_dir / field / filename).is_file()
            for field in manifest_fields
            for filename in required_field_files
        )
    )
    excel_version = (
        str(manifest.get("source_sha256") or "")[:16]
        or _file_version(records_path, "excel")
    )
    return {
        "kg": {
            "backend": "kg",
            "label": "知识图谱检索",
            "ready": kg_path.is_file(),
            "data_version": _file_version(kg_path, "kg"),
            "projection_version": PROJECTION_VERSION,
            "retrieval_config_version": RETRIEVAL_CONFIG_VERSION,
        },
        "excel_hybrid": {
            "backend": "excel_hybrid",
            "label": "表格 RAG 检索",
            "ready": excel_ready,
            "data_version": excel_version if excel_ready else "unavailable",
            "built_at": (
                manifest_path.stat().st_mtime
                if manifest_path.is_file()
                else None
            ),
            "record_count": manifest.get("record_count"),
            "index_dir": str(index_dir),
            "build_command": (
                ".venv/bin/python scripts/build_excel_rag_index.py"
            ),
            "projection_version": PROJECTION_VERSION,
            "retrieval_config_version": RETRIEVAL_CONFIG_VERSION,
        },
    }


def comparison_metrics_from_trace(
    trace: dict[str, Any] | None,
    *,
    backend: str,
) -> dict[str, Any]:
    trace = trace if isinstance(trace, dict) else {}
    token_usage = trace.get("token_usage")
    token_usage = token_usage if isinstance(token_usage, dict) else {}
    recipe_calls = [
        item
        for item in trace.get("tool_calls") or []
        if isinstance(item, dict)
        and item.get("tool_name") in {"recipe_query_tool", "search_recipes"}
    ]
    retrieval_latency_ms = 0.0
    hits: list[dict[str, Any]] = []
    for call in recipe_calls:
        result = call.get("result")
        if not isinstance(result, dict):
            continue
        meta = result.get("meta")
        meta = meta if isinstance(meta, dict) else {}
        retrieval_latency_ms += float(meta.get("retrieval_latency_ms") or 0)
        data = result.get("data")
        if isinstance(data, dict):
            candidates = data.get("candidates")
            if isinstance(candidates, list):
                hits.extend(item for item in candidates if isinstance(item, dict))
            evidence = data.get("evidence")
            if isinstance(evidence, list):
                hits.extend(item for item in evidence if isinstance(item, dict))
            dish = data.get("dish") or data.get("dish_name")
            if dish and not hits:
                hits.append(
                    {
                        "dish": dish,
                        "score": data.get("score") or meta.get("confidence"),
                    }
                )
    status = retrieval_backend_status().get(backend, {})
    estimated_output = token_usage.get("completion_tokens_estimated")
    output_tokens = (
        token_usage.get("output_tokens")
        if token_usage.get("output_tokens") is not None
        else estimated_output
    )
    total_tokens = token_usage.get("total_tokens")
    if total_tokens is None and token_usage.get("source") == "estimated":
        total_tokens = output_tokens
    return {
        "retrieval_latency_ms": round(retrieval_latency_ms, 2),
        "input_tokens": token_usage.get("input_tokens"),
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
        "token_source": token_usage.get("source") or "estimated",
        "hits": hits[:20],
        "data_version": status.get("data_version"),
        "retrieval_config_version": RETRIEVAL_CONFIG_VERSION,
        "projection_version": status.get("projection_version"),
        "index_built_at": status.get("built_at"),
    }
