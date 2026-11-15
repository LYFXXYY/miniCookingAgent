import json


def _write(path, content="x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_docker_preflight_accepts_complete_artifacts_with_asr_corpus(tmp_path):
    from scripts.deployment_preflight import REQUIRED_FIELD_FILES, REQUIRED_ROOT_FILES, validate_deployment

    for relative in REQUIRED_ROOT_FILES:
        _write(tmp_path / relative)
    index_dir = tmp_path / "backend/.cache/excel_rag"
    _write(index_dir / "manifest.json", json.dumps({"fields": ["profile"]}))
    _write(index_dir / "records.jsonl", "{}\n")
    _write(index_dir / "asr_corpus.txt", "菜名：测试菜")
    for filename in REQUIRED_FIELD_FILES:
        _write(index_dir / "profile" / filename)
    env_file = tmp_path / ".env"
    _write(
        env_file,
        "\n".join(
            (
                "LLM_PROVIDER=qwen",
                "LLM_MODEL=qwen-plus",
                "LLM_BASE_URL=https://example.invalid/v1",
                "LLM_API_KEY=test-only-key",
                "ASR_WORKSPACE_ID=ws-test-workspace",
            )
        ),
    )

    errors, warnings = validate_deployment(
        tmp_path,
        env_file=env_file,
        runtime="docker",
        require_asr=True,
    )

    assert errors == []
    assert warnings == []


def test_asr_prefers_prebuilt_corpus_when_source_excel_is_absent(tmp_path, monkeypatch):
    from backend import asr_service

    corpus = "中餐菜谱领域词汇。\n菜名：红烧肉、清蒸鲈鱼"
    _write(tmp_path / "asr_corpus.txt", corpus)
    monkeypatch.setattr(asr_service, "resolve_index_dir", lambda: tmp_path)
    monkeypatch.setenv("MINICOOK_EXCEL_RAG_SOURCE", "missing.xlsx")
    asr_service._cached_corpus_artifact.cache_clear()

    assert asr_service.build_asr_corpus(12) == corpus[:12]
