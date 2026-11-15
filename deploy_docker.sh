#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGE_NAME="${IMAGE_NAME:-minicooking-agent-dev:latest}"
PYTHON_IMAGE="${PYTHON_IMAGE:-python:3.11-slim-bookworm}"
NODE_IMAGE="${NODE_IMAGE:-node:20-bookworm-slim}"
APT_MIRROR="${APT_MIRROR:-mirrors.aliyun.com}"
UV_INDEX_URL="${UV_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}"
UV_EXTRA_INDEX_URL="${UV_EXTRA_INDEX_URL:-}"
UV_CONCURRENT_DOWNLOADS="${UV_CONCURRENT_DOWNLOADS:-8}"
UV_CONCURRENT_BUILDS="${UV_CONCURRENT_BUILDS:-4}"
NPM_REGISTRY="${NPM_REGISTRY:-https://registry.npmmirror.com}"
MODEL_SOURCE="${MODEL_SOURCE:-modelscope}"
MODELSCOPE_MODEL_ID="${MODELSCOPE_MODEL_ID:-AI-ModelScope/gte-large-zh}"
MODEL_REPO="${MODEL_REPO:-thenlper/gte-large-zh}"
HF_ENDPOINT="${HF_ENDPOINT:-https://hf-mirror.com}"
PROGRESS="${DOCKER_BUILD_PROGRESS:-plain}"
NO_CACHE=0
PULL=0

log() {
  printf '\033[1;32m[docker-build]\033[0m %s\n' "$*"
}

die() {
  printf '\033[1;31m[error]\033[0m %s\n' "$*" >&2
  exit 1
}

usage() {
  cat <<'EOF'
MiniCookingAgent Docker 镜像构建

用法：
  bash deploy_docker.sh [选项]

选项：
  --image NAME   镜像名，默认 minicooking-agent-dev:latest
  --no-cache     不使用 Docker 构建缓存
  --pull         构建前拉取最新基础镜像
  -h, --help     显示帮助

常用环境变量：
  PYTHON_IMAGE=python:3.11-slim-bookworm
  NODE_IMAGE=node:20-bookworm-slim
  APT_MIRROR=mirrors.aliyun.com
  UV_INDEX_URL=https://pypi.tuna.tsinghua.edu.cn/simple
  UV_EXTRA_INDEX_URL=
  NPM_REGISTRY=https://registry.npmmirror.com
  MODEL_SOURCE=modelscope|huggingface
  UV_CONCURRENT_DOWNLOADS=8
  UV_CONCURRENT_BUILDS=4
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --image)
      IMAGE_NAME="${2:-}"
      [[ -n "$IMAGE_NAME" ]] || die "--image 需要镜像名"
      shift 2
      ;;
    --no-cache)
      NO_CACHE=1
      shift
      ;;
    --pull)
      PULL=1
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

[[ "$(uname -s 2>/dev/null || true)" == Linux* ]] || die "仅支持 Linux/WSL 环境"
command -v docker >/dev/null 2>&1 || die "未安装 Docker Engine"
docker info >/dev/null 2>&1 || die "Docker 服务未运行，或当前用户无权访问 Docker"
command -v python3 >/dev/null 2>&1 || die "缺少 python3，无法执行部署制品检查"
python3 "$ROOT_DIR/scripts/build_asr_corpus_artifact.py" --root "$ROOT_DIR" || \
  die "ASR 领域语料制品生成失败"
python3 "$ROOT_DIR/scripts/deployment_preflight.py" \
  --runtime docker \
  --skip-env || die "Docker 构建前检查失败"

build_args=(
  --progress "$PROGRESS"
  --build-arg "PYTHON_IMAGE=$PYTHON_IMAGE"
  --build-arg "NODE_IMAGE=$NODE_IMAGE"
  --build-arg "APT_MIRROR=$APT_MIRROR"
  --build-arg "UV_INDEX_URL=$UV_INDEX_URL"
  --build-arg "UV_EXTRA_INDEX_URL=$UV_EXTRA_INDEX_URL"
  --build-arg "UV_CONCURRENT_DOWNLOADS=$UV_CONCURRENT_DOWNLOADS"
  --build-arg "UV_CONCURRENT_BUILDS=$UV_CONCURRENT_BUILDS"
  --build-arg "NPM_REGISTRY=$NPM_REGISTRY"
  --build-arg "MODEL_SOURCE=$MODEL_SOURCE"
  --build-arg "MODELSCOPE_MODEL_ID=$MODELSCOPE_MODEL_ID"
  --build-arg "MODEL_REPO=$MODEL_REPO"
  --build-arg "HF_ENDPOINT=$HF_ENDPOINT"
  --tag "$IMAGE_NAME"
)
[[ "$NO_CACHE" == "1" ]] && build_args+=(--no-cache)
[[ "$PULL" == "1" ]] && build_args+=(--pull)

log "开始构建镜像：$IMAGE_NAME"
log "BuildKit 将并行安装后端依赖、构建前端并下载 embedding 模型"
log "Python 基础镜像：$PYTHON_IMAGE"
log "PyPI 镜像：$UV_INDEX_URL"
log "npm 镜像：$NPM_REGISTRY"
log "模型来源：$MODEL_SOURCE"

DOCKER_BUILDKIT=1 docker build "${build_args[@]}" "$ROOT_DIR"

docker image inspect "$IMAGE_NAME" >/dev/null
log "镜像构建完成：$IMAGE_NAME"
log "下一步执行：bash start_docker.sh --image '$IMAGE_NAME'"
