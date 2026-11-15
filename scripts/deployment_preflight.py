"""Dependency-free deployment validation shared by shell entrypoints."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


PLACEHOLDERS = {
    "",
    "replace-with-server-side-key",
    "your-api-key",
    "sk-xxx",
    "changeme",
}
REQUIRED_ENV = ("LLM_PROVIDER", "LLM_MODEL", "LLM_BASE_URL", "LLM_API_KEY")
REQUIRED_ROOT_FILES = (
    "requirements.txt",
    "frontend/package-lock.json",
    "config/2kg_chem+recipe_fire_12K.pkl",
    "backend/.cache/recipe_recommendation_vector_index.npz",
    "backend/.cache/recipe_semantic_index.npz",
)
REQUIRED_FIELD_FILES = (
    "bm25.npz",
    "bm25_vocabulary.json",
    "chunks.jsonl",
    "embeddings.npy",
)


def read_env_file(path: Path) -> dict[str, str]:
    """Read dotenv assignments without executing shell content."""
    values: dict[str, str] = {}
    if not path.is_file():
        return values
    for raw_line in path.read_text(encoding="utf-8-sig").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
            value = value[1:-1].strip()
        values[key] = value
    return values


def _resolve(root: Path, configured: str, default: str) -> Path:
    value = Path(configured or default)
    return value if value.is_absolute() else (root / value).resolve()


def validate_deployment(
    root: Path,
    *,
    env_file: Path,
    runtime: str,
    skip_env: bool = False,
    require_asr: bool = False,
) -> tuple[list[str], list[str]]:
    """Return deployment errors and non-blocking warnings."""
    root = root.resolve()
    errors: list[str] = []
    warnings: list[str] = []
    env = read_env_file(env_file)

    if not skip_env:
        if not env_file.is_file():
            errors.append(f"环境文件不存在：{env_file}")
        for key in REQUIRED_ENV:
            if env.get(key, "").strip().lower() in PLACEHOLDERS:
                errors.append(f"环境变量未配置：{key}")
        if require_asr:
            workspace = env.get("ASR_WORKSPACE_ID", "").strip()
            if not workspace or workspace == "ws-xxxxxxxxxxxxxxxx":
                errors.append("环境变量未配置：ASR_WORKSPACE_ID")
            if not (env.get("ASR_API_KEY", "").strip() or env.get("LLM_API_KEY", "").strip()):
                errors.append("环境变量未配置：ASR_API_KEY/LLM_API_KEY")

    for relative in REQUIRED_ROOT_FILES:
        path = root / relative
        if not path.is_file() or path.stat().st_size <= 0:
            errors.append(f"部署制品缺失或为空：{path}")

    index_dir = _resolve(
        root,
        env.get("MINICOOK_EXCEL_RAG_INDEX_DIR", ""),
        "backend/.cache/excel_rag",
    )
    manifest_path = index_dir / "manifest.json"
    records_path = index_dir / "records.jsonl"
    manifest: dict[str, object] = {}
    if not manifest_path.is_file():
        errors.append(f"Excel RAG manifest 缺失：{manifest_path}")
    else:
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            errors.append(f"Excel RAG manifest 无法解析：{manifest_path}")
    if not records_path.is_file() or records_path.stat().st_size <= 0:
        errors.append(f"Excel RAG records 缺失或为空：{records_path}")

    fields = [str(item).strip() for item in manifest.get("fields", []) if str(item).strip()]
    if not fields:
        errors.append("Excel RAG manifest 未声明 fields")
    for field in fields:
        for filename in REQUIRED_FIELD_FILES:
            path = index_dir / field / filename
            if not path.is_file() or path.stat().st_size <= 0:
                errors.append(f"Excel RAG 索引缺失或为空：{path}")

    corpus_path = index_dir / "asr_corpus.txt"
    if require_asr and (not corpus_path.is_file() or corpus_path.stat().st_size <= 0):
        errors.append(f"ASR 领域语料制品缺失：{corpus_path}")

    if runtime == "native":
        model_dir = _resolve(
            root,
            env.get("MINICOOK_EMBEDDING_MODEL_DIR", ""),
            "models/gte-large-zh",
        )
        for filename in ("config.json", "modules.json"):
            path = model_dir / filename
            if not path.is_file() or path.stat().st_size <= 0:
                errors.append(f"embedding 模型文件缺失：{path}")

    return errors, warnings


def main() -> int:
    parser = argparse.ArgumentParser(description="检查 MiniCookingAgent 部署配置与索引制品")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent.parent)
    parser.add_argument("--env-file", type=Path)
    parser.add_argument("--runtime", choices=("docker", "native"), default="docker")
    parser.add_argument("--skip-env", action="store_true")
    parser.add_argument("--require-asr", action="store_true")
    args = parser.parse_args()
    root = args.root.resolve()
    env_file = (args.env_file or root / ".env").resolve()
    errors, warnings = validate_deployment(
        root,
        env_file=env_file,
        runtime=args.runtime,
        skip_env=args.skip_env,
        require_asr=args.require_asr,
    )
    for warning in warnings:
        print(f"[preflight][warn] {warning}")
    if errors:
        for error in errors:
            print(f"[preflight][error] {error}")
        return 1
    print(f"[preflight] {args.runtime} 部署检查通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
