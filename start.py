"""Start the network-API backend and the Vue development frontend."""

from __future__ import annotations

import argparse
import importlib.util
import os
import signal
import subprocess
import sys
from pathlib import Path

from dotenv import load_dotenv


ROOT = Path(__file__).resolve().parent
FRONTEND_DIR = ROOT / "frontend"
load_dotenv(ROOT / ".env")


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="启动 MiniCookingAgent")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dev", action="store_true", help="启动 Vite 和 Uvicorn reload（默认）")
    mode.add_argument("--production", action="store_true", help="由 FastAPI 提供已构建前端")
    parser.add_argument("--backend-only", action="store_true", help="只启动 FastAPI 后端")
    parser.add_argument("--no-reload", action="store_true", help="关闭 uvicorn 自动重载")
    return parser


def _ensure_backend_runtime() -> None:
    modules = {
        "fastapi": "fastapi",
        "uvicorn": "uvicorn",
        "websockets": "websockets",
        "openai": "openai",
        "dotenv": "python-dotenv",
        "langchain_core": "langchain-core",
        "networkx": "networkx",
        "openpyxl": "openpyxl",
    }
    missing = [package for module, package in modules.items() if importlib.util.find_spec(module) is None]
    if missing:
        raise SystemExit(
            "当前 Python 缺少依赖："
            + ", ".join(missing)
            + "\n请先执行 bash deploy_uv.sh。"
        )


def _ensure_frontend_runtime(npm: str) -> None:
    if (FRONTEND_DIR / "node_modules").is_dir():
        return
    print("[start] 安装前端依赖...", flush=True)
    subprocess.check_call([npm, "ci"], cwd=FRONTEND_DIR)


def _ensure_frontend_build() -> None:
    index = FRONTEND_DIR / "dist" / "index.html"
    if not index.is_file():
        raise SystemExit("缺少 frontend/dist/index.html，请先执行 npm --prefix frontend run build。")


def _run_production_preflight() -> None:
    from scripts.deployment_preflight import validate_deployment

    errors, warnings = validate_deployment(
        ROOT,
        env_file=ROOT / ".env",
        runtime="native",
    )
    for warning in warnings:
        print(f"[start][warn] {warning}", flush=True)
    if errors:
        raise SystemExit("生产启动检查失败：\n- " + "\n- ".join(errors))


def _show_model_configuration() -> None:
    required = ("LLM_PROVIDER", "LLM_MODEL", "LLM_BASE_URL", "LLM_API_KEY")
    missing = [name for name in required if not os.getenv(name, "").strip()]
    if missing:
        print(
            "[model] 网络模型尚未完整配置，聊天请求会返回配置错误："
            + ", ".join(missing),
            flush=True,
        )
        return
    print(
        "[model] "
        f"provider={os.getenv('LLM_PROVIDER')} "
        f"model={os.getenv('LLM_MODEL')} "
        f"base_url={os.getenv('LLM_BASE_URL')}",
        flush=True,
    )


def _raise_keyboard_interrupt(_signum: int, _frame: object) -> None:
    """Translate service-manager termination into the normal shutdown path."""

    raise KeyboardInterrupt


def main() -> None:
    args = _parser().parse_args()
    production = bool(args.production)
    _ensure_backend_runtime()
    npm = "npm.cmd" if sys.platform == "win32" else "npm"
    if production:
        _ensure_frontend_build()
        _run_production_preflight()
    elif not args.backend_only:
        _ensure_frontend_runtime(npm)
    _show_model_configuration()

    backend_command = [
        sys.executable,
        "-m",
        "uvicorn",
        "backend.app:app",
        "--host",
        os.getenv("HOST", "0.0.0.0"),
        "--port",
        os.getenv("PORT", "8000"),
    ]
    if not production and not args.no_reload:
        backend_command.append("--reload")
    backend = subprocess.Popen(backend_command, cwd=ROOT, env=os.environ.copy())
    frontend = None
    if not production and not args.backend_only:
        frontend = subprocess.Popen(
            [
                npm,
                "run",
                "dev",
                "--",
                "--host",
                os.getenv("FRONTEND_HOST", "0.0.0.0"),
                "--port",
                os.getenv("FRONTEND_PORT", "5173"),
            ],
            cwd=FRONTEND_DIR,
        )

    print(f"[start] 后端：http://127.0.0.1:{os.getenv('PORT', '8000')}", flush=True)
    if production:
        print(f"[start] 前端由后端同端口提供：{os.getenv('PORT', '8000')}", flush=True)
    elif frontend is not None:
        print(
            f"[start] 前端：http://127.0.0.1:{os.getenv('FRONTEND_PORT', '5173')}",
            flush=True,
        )
    previous_sigterm = None
    if hasattr(signal, "SIGTERM"):
        previous_sigterm = signal.getsignal(signal.SIGTERM)
        signal.signal(signal.SIGTERM, _raise_keyboard_interrupt)
    try:
        return_code = backend.wait()
        if return_code:
            raise SystemExit(return_code)
    except KeyboardInterrupt:
        print("\n[start] 正在停止服务...", flush=True)
    finally:
        if previous_sigterm is not None:
            signal.signal(signal.SIGTERM, previous_sigterm)
        if backend.poll() is None:
            backend.terminate()
        if frontend is not None and frontend.poll() is None:
            frontend.terminate()
        try:
            backend.wait(timeout=5)
        except subprocess.TimeoutExpired:
            backend.kill()
        if frontend is not None:
            try:
                frontend.wait(timeout=5)
            except subprocess.TimeoutExpired:
                frontend.kill()


if __name__ == "__main__":
    main()
