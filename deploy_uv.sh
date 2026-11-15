#!/usr/bin/env bash
set -Eeuo pipefail

# MiniCookingAgent-Dev 一键部署脚本（网络生成模型 + 本地 embedding）
#
# 用法：
#   bash deploy_uv.sh
#   bash deploy_uv.sh --start
#   bash deploy_uv.sh --start-production
#   bash deploy_uv.sh --skip-model
#
# 可覆盖的镜像变量：
#   UV_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
#   UV_PYTHON_INSTALL_MIRROR=https://registry.npmmirror.com/-/binary/python-build-standalone/
#   NPM_REGISTRY=https://registry.npmmirror.com
#   MODEL_SOURCE=modelscope
#   MODELSCOPE_MODEL_ID=AI-ModelScope/gte-large-zh
#   HF_ENDPOINT=https://hf-mirror.com

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
FRONTEND_DIR="$ROOT_DIR/frontend"
VENV_DIR="$ROOT_DIR/.venv"
PYTHON_VERSION="${PYTHON_VERSION:-3.11}"
UV_INDEX_URL="${UV_INDEX_URL:-}"
UV_PYTHON_INSTALL_MIRROR="${UV_PYTHON_INSTALL_MIRROR:-https://registry.npmmirror.com/-/binary/python-build-standalone/}"
UV_EXTRA_INDEX_URL="${UV_EXTRA_INDEX_URL:-}"
NPM_REGISTRY="${NPM_REGISTRY:-}"
HF_ENDPOINT="${HF_ENDPOINT:-https://hf-mirror.com}"
MODEL_SOURCE="${MODEL_SOURCE:-modelscope}"
MODELSCOPE_MODEL_ID="${MODELSCOPE_MODEL_ID:-AI-ModelScope/gte-large-zh}"
MODEL_REPO="${MODEL_REPO:-thenlper/gte-large-zh}"
MODEL_DIR="${MODEL_DIR:-$ROOT_DIR/models/gte-large-zh}"
UV_BIN="${UV_BIN:-}"
UV_CONCURRENT_DOWNLOADS="${UV_CONCURRENT_DOWNLOADS:-8}"
UV_CONCURRENT_BUILDS="${UV_CONCURRENT_BUILDS:-4}"
UV_LINK_MODE="${UV_LINK_MODE:-copy}"

WITH_MODEL=1
START_AFTER=0
START_MODE="dev"
BUILD_FRONTEND=0
SKIP_FRONTEND=0
SKIP_BACKEND=0
NO_PARALLEL=0

log() {
  printf '\033[1;32m[deploy]\033[0m %s\n' "$*"
}

warn() {
  printf '\033[1;33m[warn]\033[0m %s\n' "$*" >&2
}

die() {
  printf '\033[1;31m[error]\033[0m %s\n' "$*" >&2
  exit 1
}

usage() {
  cat <<'EOF'
MiniCookingAgent-Dev 一键部署脚本（uv 版）

用法：
  bash deploy_uv.sh [选项]

选项：
  --with-model       下载 gte-large-zh embedding 模型到 models/gte-large-zh（默认开启）
  --skip-model       跳过 embedding 模型下载
  --start            部署完成后以开发模式启动（兼容旧参数）
  --start-dev        部署完成后启动 Vite + Uvicorn reload
  --start-production 构建前端并以单端口生产模式启动
  --build-frontend   执行前端类型检查和生产构建
  --skip-frontend    跳过前端 npm ci
  --skip-backend     跳过后端 uv pip install
  --no-parallel      不并行安装前后端依赖，改为顺序执行
  -h, --help         显示帮助

常用镜像变量：
  UV_INDEX_URL             Python 包镜像，默认 官方 PyPI
  UV_PYTHON_INSTALL_MIRROR Python 解释器下载镜像，默认 npmmirror 加速
  NPM_REGISTRY             npm 镜像，默认 官方 registry
  MODEL_SOURCE             模型下载来源：modelscope 或 huggingface，默认 modelscope
  MODELSCOPE_MODEL_ID      ModelScope 模型 ID，默认 AI-ModelScope/gte-large-zh
  HF_ENDPOINT              HuggingFace 镜像，仅 MODEL_SOURCE=huggingface 时使用
  PYTHON_VERSION           uv 创建虚拟环境用的 Python 版本，默认 3.11

示例：
  bash deploy_uv.sh
  bash deploy_uv.sh --skip-model
  bash deploy_uv.sh --start-production
  MODEL_SOURCE=huggingface bash deploy_uv.sh
  UV_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple bash deploy_uv.sh
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --with-model)
      WITH_MODEL=1
      shift
      ;;
    --skip-model)
      WITH_MODEL=0
      shift
      ;;
    --start)
      START_AFTER=1
      START_MODE="dev"
      shift
      ;;
    --start-dev)
      START_AFTER=1
      START_MODE="dev"
      shift
      ;;
    --start-production)
      START_AFTER=1
      START_MODE="production"
      BUILD_FRONTEND=1
      shift
      ;;
    --build-frontend)
      BUILD_FRONTEND=1
      shift
      ;;
    --skip-frontend)
      SKIP_FRONTEND=1
      shift
      ;;
    --skip-backend)
      SKIP_BACKEND=1
      shift
      ;;
    --no-parallel)
      NO_PARALLEL=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      die "未知参数：$1"
      ;;
  esac
done

need_cmd() {
  command -v "$1" >/dev/null 2>&1 || die "缺少命令：$1"
}

install_nodejs_if_missing() {
  if command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1; then
    verify_node_version
    return
  fi

  log "未检测到 Node.js，正在安装..."

  local node_installed=0

  # 尝试方式 1: apt-get install
  if command -v apt-get >/dev/null 2>&1; then
    log "方式1：通过 apt-get 安装系统自带 Node.js..."
    apt-get update -qq 2>/dev/null
    apt-get install -y -qq nodejs npm 2>/dev/null && node_installed=1
  fi

  # 方式1 失败？尝试方式 2: nvm 安装
  if [[ "$node_installed" != "1" ]] && command -v curl >/dev/null 2>&1; then
    log "方式2：通过 nvm 安装 Node.js 22.x..."
    export NVM_DIR="$HOME/.nvm"
    if [[ ! -d "$NVM_DIR" ]]; then
      curl -fsSL https://raw.githubusercontent.com/nvm-sh/nvm/v0.40.0/install.sh | bash 2>&1 | tail -3
    fi
    if [[ -s "$NVM_DIR/nvm.sh" ]]; then
      \. "$NVM_DIR/nvm.sh"
      nvm install 22 2>&1 | tail -5
      nvm use 22 2>&1 | tail -3
      command -v node >/dev/null 2>&1 && node_installed=1
    fi
  fi

  # 全部失败
  if [[ "$node_installed" != "1" ]]; then
    die "Node.js 安装失败。请手动安装：curl -fsSL https://deb.nodesource.com/setup_22.x | bash - && apt-get install -y nodejs"
  fi

  verify_node_version
  log "Node.js $(node --version) / npm $(npm --version) 安装完成"
}

verify_node_version() {
  local major
  major="$(node -p 'Number(process.versions.node.split(".")[0])' 2>/dev/null || printf 0)"
  [[ "$major" =~ ^[0-9]+$ ]] && (( major >= 18 )) || \
    die "Node.js 版本过低：$(node --version 2>/dev/null || printf unknown)，需要 18 或更高版本"
}

install_uv_if_missing() {
  if command -v uv >/dev/null 2>&1; then
    UV_BIN="$(command -v uv)"
    return
  fi

  log "未检测到 uv，正在安装 uv..."
  if command -v curl >/dev/null 2>&1; then
    # uv 官方一键安装脚本
    curl -fsSL https://astral.sh/uv/install.sh | bash 2>&1 | tail -5
  elif command -v pipx >/dev/null 2>&1; then
    pipx install uv
  elif command -v python3 >/dev/null 2>&1; then
    python3 -m pip install uv
  else
    die "无法自动安装 uv。请手动安装：curl -fsSL https://astral.sh/uv/install.sh | bash"
  fi

  resolve_uv_bin
}

resolve_uv_bin() {
  if [[ -n "$UV_BIN" && -x "$UV_BIN" ]]; then
    return
  fi
  if command -v uv >/dev/null 2>&1; then
    UV_BIN="$(command -v uv)"
    return
  fi
  local candidate
  for candidate in \
    "$HOME/.local/bin/uv" \
    "$HOME/.cargo/bin/uv" \
    "$HOME/AppData/Roaming/uv/uv.exe"; do
    if [[ -x "$candidate" ]]; then
      UV_BIN="$candidate"
      return
    fi
  done
  die "uv 已尝试安装，但当前 shell 找不到 uv。请设置 UV_BIN=/path/to/uv 后重试。"
}

venv_python() {
  # Linux/WSL 优先 (bin/python)，Windows 兜底 (Scripts/python.exe)
  if [[ -x "$VENV_DIR/bin/python" ]]; then
    printf '%s\n' "$VENV_DIR/bin/python"
  elif [[ -x "$VENV_DIR/Scripts/python.exe" ]]; then
    printf '%s\n' "$VENV_DIR/Scripts/python.exe"
  else
    # 未创建 venv 时返回预期的 Linux 路径
    printf '%s\n' "$VENV_DIR/bin/python"
  fi
}

venv_python_for_shell() {
  local py
  py="$(venv_python)"
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -u "$py"
  else
    printf '%s\n' "$py"
  fi
}

path_for_python_literal() {
  local value="$1"
  if command -v cygpath >/dev/null 2>&1; then
    cygpath -w "$value"
  elif command -v wslpath >/dev/null 2>&1 && [[ "$(venv_python)" == *.exe ]]; then
    wslpath -w "$value"
  else
    printf '%s\n' "$value"
  fi
}

setup_env_file() {
  if [[ ! -f "$ROOT_DIR/.env" && -f "$ROOT_DIR/.env.example" ]]; then
    cp "$ROOT_DIR/.env.example" "$ROOT_DIR/.env"
    log "已从 .env.example 创建 .env，请配置网络模型 API。"
  fi
}

setup_backend() {
  if [[ "$SKIP_BACKEND" == "1" ]]; then
    log "跳过后端依赖安装。"
    return
  fi

  install_uv_if_missing
  resolve_uv_bin

  log "创建/复用 uv 虚拟环境：$VENV_DIR（Python $PYTHON_VERSION）"
  UV_PYTHON_INSTALL_MIRROR="$UV_PYTHON_INSTALL_MIRROR" \
    "$UV_BIN" venv "$VENV_DIR" --python "$PYTHON_VERSION" 2>/dev/null || \
    die "uv 创建虚拟环境失败。可尝试：UV_PYTHON_INSTALL_MIRROR= bash deploy_uv.sh（不使用镜像直连）"

  if [[ -n "$UV_INDEX_URL" ]]; then
    local index_args=(--index-url "$UV_INDEX_URL")
    local mirror_label="$UV_INDEX_URL"
  else
    local index_args=()
    local mirror_label="官方 PyPI（默认）"
  fi

  local install_args=(
    pip install
    --python "$(venv_python)"
    "${index_args[@]}"
    --upgrade
    -r "$ROOT_DIR/requirements.txt"
  )
  if [[ -n "$UV_EXTRA_INDEX_URL" ]]; then
    install_args+=(--extra-index-url "$UV_EXTRA_INDEX_URL")
  fi

  log "安装后端依赖（uv，镜像：$mirror_label）"
  UV_LINK_MODE="$UV_LINK_MODE" \
    "$UV_BIN" "${install_args[@]}"
}

setup_frontend() {
  if [[ "$SKIP_FRONTEND" == "1" ]]; then
    log "跳过前端依赖安装。"
    return
  fi

  install_nodejs_if_missing

  if [[ -n "$NPM_REGISTRY" ]]; then
    log "配置 npm 镜像：$NPM_REGISTRY"
    npm config set registry "$NPM_REGISTRY" >/dev/null
  else
    log "使用默认 npm 官方 registry"
  fi

  log "安装前端依赖（npm ci）"
  (
    cd "$FRONTEND_DIR"
    if [[ -n "$NPM_REGISTRY" ]]; then
      npm ci --registry "$NPM_REGISTRY" --prefer-offline --no-audit --fund=false
    else
      npm ci --prefer-offline --no-audit --fund=false
    fi
  )
}

install_python_package_if_missing() {
  local module_name="$1"
  local package_name="$2"
  local py
  py="$(venv_python_for_shell)"

  if "$py" - "$module_name" <<'PY' >/dev/null 2>&1
import importlib.util
import sys

raise SystemExit(0 if importlib.util.find_spec(sys.argv[1]) is not None else 1)
PY
  then
    return
  fi

  install_uv_if_missing
  resolve_uv_bin
  log "安装模型下载依赖：$package_name"
  local package_index_args=()
  if [[ -n "$UV_INDEX_URL" ]]; then
    package_index_args=(--index-url "$UV_INDEX_URL")
  fi
  UV_LINK_MODE="$UV_LINK_MODE" \
  UV_CONCURRENT_DOWNLOADS="$UV_CONCURRENT_DOWNLOADS" \
  UV_CONCURRENT_BUILDS="$UV_CONCURRENT_BUILDS" \
    "$UV_BIN" pip install \
    --python "$(venv_python)" \
    "${package_index_args[@]}" \
    "$package_name"
}

download_model_from_modelscope() {
  local py="$1"
  local model_dir_for_python="$2"

  install_python_package_if_missing "modelscope" "modelscope"

  log "从 ModelScope 下载 embedding 模型：$MODELSCOPE_MODEL_ID -> $MODEL_DIR"
  "$py" - <<PY
from modelscope import snapshot_download

path = snapshot_download(
    "$MODELSCOPE_MODEL_ID",
    local_dir=r"$model_dir_for_python",
)
print("model ready:", path)
PY
}

download_model_from_huggingface() {
  local py="$1"
  local model_dir_for_python="$2"

  install_python_package_if_missing "huggingface_hub" "huggingface-hub"

  log "从 HuggingFace 下载 embedding 模型：$MODEL_REPO -> $MODEL_DIR"
  HF_ENDPOINT="$HF_ENDPOINT" "$py" - <<PY
from huggingface_hub import snapshot_download

snapshot_download(
    repo_id="$MODEL_REPO",
    local_dir=r"$model_dir_for_python",
    local_dir_use_symlinks=False,
    resume_download=True,
)
print("model ready:", r"$model_dir_for_python")
PY
}

download_model() {
  if [[ "$WITH_MODEL" != "1" ]]; then
    log "跳过 embedding 模型下载。"
    return
  fi

  local py
  local model_dir_for_python
  py="$(venv_python_for_shell)"
  if [[ ! -x "$py" ]]; then
    die "未找到虚拟环境 Python：$py。默认会下载模型，请不要同时使用 --skip-backend，或先创建 .venv。"
  fi
  if [[ -f "$MODEL_DIR/config.json" && -f "$MODEL_DIR/modules.json" ]]; then
    log "embedding 模型已存在，跳过下载：$MODEL_DIR"
    return
  fi
  model_dir_for_python="$(path_for_python_literal "$MODEL_DIR")"
  mkdir -p "$(dirname "$MODEL_DIR")"

  case "$MODEL_SOURCE" in
    modelscope)
      download_model_from_modelscope "$py" "$model_dir_for_python"
      ;;
    huggingface|hf)
      download_model_from_huggingface "$py" "$model_dir_for_python"
      ;;
    *)
      die "未知 MODEL_SOURCE：$MODEL_SOURCE（可选：modelscope / huggingface）"
      ;;
  esac
}

verify_install() {
  local py
  py="$(venv_python_for_shell)"

  log "验证后端关键依赖..."
  "$py" - <<'PY'
import importlib.util

mods = [
    "fastapi",
    "uvicorn",
    "websockets",
    "openai",
    "langchain_core",
    "ddgs",
    "networkx",
    "openpyxl",
    "sentence_transformers",
    "torch",
    "sklearn",
]

missing = [name for name in mods if importlib.util.find_spec(name) is None]
if missing:
    raise SystemExit("missing modules: " + ", ".join(missing))
print("backend deps ok")
PY

  if [[ "$WITH_MODEL" == "1" ]]; then
    [[ -f "$MODEL_DIR/config.json" ]] || die "模型目录缺少 config.json：$MODEL_DIR"
    [[ -f "$MODEL_DIR/modules.json" ]] || die "模型目录缺少 modules.json：$MODEL_DIR"
  elif [[ ! -f "$MODEL_DIR/config.json" ]]; then
    warn "未检测到 gte-large-zh 模型。需要向量召回时运行：bash deploy_uv.sh --with-model"
  fi
}

run_parallel_installs() {
  local backend_log="$ROOT_DIR/.deploy-backend.log"
  local frontend_log="$ROOT_DIR/.deploy-frontend.log"
  rm -f "$backend_log" "$frontend_log"

  log "开始并行安装后端和前端依赖..."

  (
    set -Eeuo pipefail
    setup_backend
  ) >"$backend_log" 2>&1 &
  local backend_pid=$!

  (
    set -Eeuo pipefail
    setup_frontend
  ) >"$frontend_log" 2>&1 &
  local frontend_pid=$!

  local failed=0
  if ! wait "$backend_pid"; then
    failed=1
    warn "后端依赖安装失败，日志如下："
    cat "$backend_log" >&2 || true
  fi

  if ! wait "$frontend_pid"; then
    failed=1
    warn "前端依赖安装失败，日志如下："
    cat "$frontend_log" >&2 || true
  fi

  if [[ "$failed" != "0" ]]; then
    die "依赖安装失败。完整日志：$backend_log / $frontend_log"
  fi

  log "依赖安装完成。日志：$backend_log / $frontend_log"
}

run_installs() {
  if [[ "$NO_PARALLEL" == "1" ]]; then
    log "按顺序安装依赖（--no-parallel）..."
    setup_backend
    setup_frontend
  else
    run_parallel_installs
  fi
}

build_frontend() {
  [[ "$BUILD_FRONTEND" == "1" ]] || return
  [[ "$SKIP_FRONTEND" != "1" ]] || die "--build-frontend/--start-production 不能与 --skip-frontend 同时使用"
  log "执行前端类型检查和生产构建..."
  npm --prefix "$FRONTEND_DIR" run build
}

start_app() {
  local py
  py="$(venv_python_for_shell)"
  log "启动项目：$(basename "$py") start.py --$START_MODE"
  exec "$py" "$ROOT_DIR/start.py" "--$START_MODE"
}

main() {
  cd "$ROOT_DIR"
  setup_env_file
  run_installs
  download_model
  verify_install
  build_frontend

  if [[ "$START_MODE" == "production" ]]; then
    "$(venv_python_for_shell)" "$ROOT_DIR/scripts/deployment_preflight.py" \
      --runtime native \
      --env-file "$ROOT_DIR/.env"
  fi

  log "部署完成。"
  log "启动项目：$(venv_python_for_shell) start.py"

  if [[ "$START_AFTER" == "1" ]]; then
    start_app
  fi
}

main "$@"
