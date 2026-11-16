"""前端代理目标必须由环境变量决定，避免与 1.7b 版同时运行时静默连到另一个后端。"""

from pathlib import Path


VITE_CONFIG = Path(__file__).resolve().parent.parent / "frontend" / "vite.config.ts"


def test_vite_proxy_target_is_env_driven() -> None:
    config = VITE_CONFIG.read_text(encoding="utf-8")

    for route in (
        "/auth",
        "/chat",
        "/sessions",
        "/documents",
        "/retrieval",
        "/comparisons",
        "/asr",
    ):
        assert f"'{route}'" in config

    assert "VITE_API_TARGET" in config
    assert "http://127.0.0.1:8000" not in config
    assert "ws://127.0.0.1:8000" not in config
