#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGE_NAME="${IMAGE_NAME:-minicooking-agent-dev:latest}"
CONTAINER_NAME="${CONTAINER_NAME:-minicooking-agent}"
HOST_PORT="${HOST_PORT:-5173}"
BIND_ADDRESS="${BIND_ADDRESS:-0.0.0.0}"
ENV_FILE="${ENV_FILE:-$ROOT_DIR/.env}"
DATA_VOLUME="${DATA_VOLUME:-minicooking-data}"
WAIT_SECONDS="${WAIT_SECONDS:-180}"
WAIT_FOR_HEALTH=1
ROLLBACK_CONTAINER=""
ROLLBACK_WAS_RUNNING="false"
HAD_OLD_CONTAINER=0
OLD_CONTAINER_RENAMED=0
REPLACEMENT_ACTIVE=0

log() {
  printf '\033[1;32m[docker-run]\033[0m %s\n' "$*"
}

warn() {
  printf '\033[1;33m[warn]\033[0m %s\n' "$*" >&2
}

die() {
  printf '\033[1;31m[error]\033[0m %s\n' "$*" >&2
  exit 1
}

env_value() {
  local key="$1"
  local line value first last
  line="$(grep -E "^[[:space:]]*${key}=" "$ENV_FILE" | tail -n 1 || true)"
  value="${line#*=}"
  value="${value#"${value%%[![:space:]]*}"}"
  value="${value%"${value##*[![:space:]]}"}"
  if (( ${#value} >= 2 )); then
    first="${value:0:1}"
    last="${value: -1}"
    if [[ ( "$first" == '"' && "$last" == '"' ) || ( "$first" == "'" && "$last" == "'" ) ]]; then
      value="${value:1:${#value}-2}"
      value="${value#"${value%%[![:space:]]*}"}"
      value="${value%"${value##*[![:space:]]}"}"
    fi
  fi
  printf '%s' "$value"
}

rollback_previous_container() {
  local restored=0
  if [[ "$HAD_OLD_CONTAINER" == "1" && "$OLD_CONTAINER_RENAMED" == "0" ]] && \
      docker container inspect "$ROLLBACK_CONTAINER" >/dev/null 2>&1; then
    # Covers a signal delivered after `docker rename` completed but before the
    # following shell assignment ran.
    OLD_CONTAINER_RENAMED=1
  fi
  if [[ "$HAD_OLD_CONTAINER" == "0" || "$OLD_CONTAINER_RENAMED" == "1" ]]; then
    docker rm -f "$CONTAINER_NAME" >/dev/null 2>&1 || true
  fi
  if [[ "$OLD_CONTAINER_RENAMED" == "1" ]] && \
      docker container inspect "$ROLLBACK_CONTAINER" >/dev/null 2>&1; then
    if docker rename "$ROLLBACK_CONTAINER" "$CONTAINER_NAME"; then
      restored=1
    else
      warn "旧容器恢复名称失败，请检查：$ROLLBACK_CONTAINER"
    fi
  fi
  if [[ "$restored" == "1" ]]; then
    if [[ "$ROLLBACK_WAS_RUNNING" == "true" ]]; then
      docker start "$CONTAINER_NAME" >/dev/null || \
        warn "旧容器名称已恢复，但重新启动失败：$CONTAINER_NAME"
    fi
    warn "新容器启动失败，已恢复旧容器：$CONTAINER_NAME"
  fi
  REPLACEMENT_ACTIVE=0
}

cleanup_on_exit() {
  local exit_code=$?
  trap - EXIT INT TERM HUP
  if [[ "$REPLACEMENT_ACTIVE" == "1" ]]; then
    warn "部署过程被中断，正在回滚容器状态..."
    rollback_previous_container
  fi
  exit "$exit_code"
}

fail_start() {
  local reason="$1"
  docker logs --tail 100 "$CONTAINER_NAME" >&2 || true
  rollback_previous_container
  die "$reason"
}

verify_application() {
  docker exec -i "$CONTAINER_NAME" python - <<'PY'
import json
import urllib.request

def get(path):
    with urllib.request.urlopen("http://127.0.0.1:8000" + path, timeout=8) as response:
        return json.load(response)

model = get("/health/model")
if not model.get("configured"):
    raise SystemExit("network model is not configured: " + ", ".join(model.get("missing") or []))
backends = get("/retrieval/status").get("backends") or {}
missing = [name for name in ("kg", "excel_hybrid") if not (backends.get(name) or {}).get("ready")]
if missing:
    raise SystemExit("retrieval backends are not ready: " + ", ".join(missing))
print("application readiness ok")
PY
}

usage() {
  cat <<'EOF'
MiniCookingAgent Docker 容器启动

用法：
  bash start_docker.sh [选项]

选项：
  --image NAME       镜像名，默认 minicooking-agent-dev:latest
  --name NAME        容器名，默认 minicooking-agent
  --port PORT        公网访问端口，默认 5173
  --bind ADDRESS     监听地址，默认 0.0.0.0
  --env-file PATH    环境文件，默认项目根目录 .env
  --data-volume NAME 数据卷，默认 minicooking-data
  --no-wait          启动后不等待健康检查
  -h, --help         显示帮助

脚本会替换同名容器，但不会删除命名数据卷。
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --image)
      IMAGE_NAME="${2:-}"
      [[ -n "$IMAGE_NAME" ]] || die "--image 需要镜像名"
      shift 2
      ;;
    --name)
      CONTAINER_NAME="${2:-}"
      [[ -n "$CONTAINER_NAME" ]] || die "--name 需要容器名"
      shift 2
      ;;
    --port)
      HOST_PORT="${2:-}"
      [[ "$HOST_PORT" =~ ^[0-9]+$ ]] || die "--port 必须是数字"
      shift 2
      ;;
    --bind)
      BIND_ADDRESS="${2:-}"
      [[ -n "$BIND_ADDRESS" ]] || die "--bind 需要监听地址"
      shift 2
      ;;
    --env-file)
      ENV_FILE="${2:-}"
      [[ -n "$ENV_FILE" ]] || die "--env-file 需要文件路径"
      shift 2
      ;;
    --data-volume)
      DATA_VOLUME="${2:-}"
      [[ -n "$DATA_VOLUME" ]] || die "--data-volume 需要数据卷名"
      shift 2
      ;;
    --no-wait)
      WAIT_FOR_HEALTH=0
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
docker image inspect "$IMAGE_NAME" >/dev/null 2>&1 || \
  die "镜像不存在：$IMAGE_NAME；请先执行 bash deploy_docker.sh"
[[ "$WAIT_SECONDS" =~ ^[0-9]+$ ]] && (( WAIT_SECONDS > 0 )) || \
  die "WAIT_SECONDS 必须是大于 0 的整数"

if [[ ! -f "$ENV_FILE" ]]; then
  if [[ "$ENV_FILE" == "$ROOT_DIR/.env" && -f "$ROOT_DIR/.env.example" ]]; then
    cp "$ROOT_DIR/.env.example" "$ENV_FILE"
    die "已从 .env.example 创建 .env，请填写网络模型 API 配置后重新运行"
  fi
  die "环境文件不存在：$ENV_FILE"
fi

for required_key in LLM_PROVIDER LLM_MODEL LLM_BASE_URL LLM_API_KEY; do
  required_value="$(env_value "$required_key")"
  if [[ -z "$required_value" ]]; then
    die "$ENV_FILE 缺少有效配置：$required_key"
  fi
done

api_key="$(env_value LLM_API_KEY)"
case "$api_key" in
  replace-with-server-side-key|your-api-key|sk-xxx|changeme)
    die "$ENV_FILE 中的 LLM_API_KEY 仍是示例占位值"
    ;;
esac

if docker container inspect "$CONTAINER_NAME" >/dev/null 2>&1; then
  HAD_OLD_CONTAINER=1
  ROLLBACK_CONTAINER="${CONTAINER_NAME}-rollback-$(date +%s)-$$"
  ROLLBACK_WAS_RUNNING="$(docker inspect --format '{{.State.Running}}' "$CONTAINER_NAME")"
  if docker container inspect "$ROLLBACK_CONTAINER" >/dev/null 2>&1; then
    die "回滚容器名称已存在，请稍后重试：$ROLLBACK_CONTAINER"
  fi
  log "暂存已有容器用于失败回滚：$ROLLBACK_CONTAINER"
fi

REPLACEMENT_ACTIVE=1
trap cleanup_on_exit EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

if [[ "$HAD_OLD_CONTAINER" == "1" ]]; then
  docker rename "$CONTAINER_NAME" "$ROLLBACK_CONTAINER"
  OLD_CONTAINER_RENAMED=1
  if [[ "$ROLLBACK_WAS_RUNNING" == "true" ]]; then
    docker stop "$ROLLBACK_CONTAINER" >/dev/null
  fi
fi

log "启动容器：$CONTAINER_NAME"
if ! docker run -d \
  --name "$CONTAINER_NAME" \
  --restart unless-stopped \
  --env-file "$ENV_FILE" \
  --publish "$BIND_ADDRESS:$HOST_PORT:8000" \
  --volume "$DATA_VOLUME:/app/data" \
  "$IMAGE_NAME" >/dev/null; then
  rollback_previous_container
  die "docker run 执行失败"
fi

if [[ "$WAIT_FOR_HEALTH" == "1" ]]; then
  log "等待健康检查，最长 ${WAIT_SECONDS}s..."
  deadline=$((SECONDS + WAIT_SECONDS))
  while (( SECONDS < deadline )); do
    status="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$CONTAINER_NAME" 2>/dev/null || true)"
    case "$status" in
      healthy)
        break
        ;;
      unhealthy|exited|dead)
        fail_start "容器启动失败，状态：$status"
        ;;
    esac
    sleep 3
  done

  status="$(docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$CONTAINER_NAME" 2>/dev/null || true)"
  if [[ "$status" != "healthy" ]]; then
    fail_start "等待 ${WAIT_SECONDS}s 后健康检查仍为：$status"
  fi
fi

if ! docker inspect --format '{{.State.Running}}' "$CONTAINER_NAME" | grep -qx true; then
  fail_start "新容器未保持运行"
fi

if [[ "$WAIT_FOR_HEALTH" == "1" ]] && ! verify_application; then
  fail_start "应用配置或检索后端未就绪"
fi

REPLACEMENT_ACTIVE=0
trap - EXIT INT TERM HUP

if [[ "$OLD_CONTAINER_RENAMED" == "1" ]]; then
  docker rm -f "$ROLLBACK_CONTAINER" >/dev/null
  log "新容器已通过检查，旧容器已清理；数据卷 $DATA_VOLUME 保留"
fi

log "容器状态：$(docker inspect --format '{{.State.Status}}' "$CONTAINER_NAME")"
log "访问地址：http://服务器IP:$HOST_PORT/"
log "查看日志：docker logs -f $CONTAINER_NAME"
