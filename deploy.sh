#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
CONFIG_FILE="$ROOT_DIR/.deploy.env"

if [[ -f "$CONFIG_FILE" ]]; then
  # 这是管理员维护的受信任 shell 配置，只放部署参数，不放 API 密钥。
  # shellcheck disable=SC1090
  source "$CONFIG_FILE"
fi
export UV_INDEX_URL="${UV_INDEX_URL:-}"
export UV_PYTHON_INSTALL_MIRROR="${UV_PYTHON_INSTALL_MIRROR:-}"
export NPM_REGISTRY="${NPM_REGISTRY:-}"
export APT_MIRROR="${APT_MIRROR:-}"
export MODEL_SOURCE="${MODEL_SOURCE:-}"
export HF_ENDPOINT="${HF_ENDPOINT:-}"

DEPLOY_RUNTIME="${DEPLOY_RUNTIME:-docker}"
PUBLIC_IP="${PUBLIC_IP:-}"
APP_PORT="${APP_PORT:-}"
AUTH_USER="${AUTH_USER:-demo}"
ENV_FILE="${ENV_FILE:-.env}"
ENABLE_ASR="${ENABLE_ASR:-true}"
PASSWORD_FILE="${PASSWORD_FILE:-}"
READY_WAIT_SECONDS="${READY_WAIT_SECONDS:-180}"
SKIP_BUILD=0
INSTALL_NGINX=1

log() { printf '\033[1;32m[one-click]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[warn]\033[0m %s\n' "$*" >&2; }
die() { printf '\033[1;31m[error]\033[0m %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
MiniCookingAgent Linux 一键生产部署

用法：
  sudo bash deploy.sh [选项]

选项：
  --runtime docker|native  运行方式，默认 docker
  --public-ip IP           公网 IPv4；安装 Nginx 时必填
  --app-port PORT          本机应用端口；docker 默认 5174，native 默认 8000
  --auth-user USER         网页 Basic Auth 用户，默认 demo
  --env-file FILE          模型密钥配置文件，默认 .env
  --password-file FILE     首次创建 Basic Auth 时从该文件读取密码
  --skip-build             Docker 模式复用已有镜像
  --no-nginx               只部署应用，不安装 Nginx/HTTPS/鉴权
  --no-asr                 不要求语音识别配置，也不写公网 ASR Origin
  -h, --help               显示帮助

部署参数也可以放在项目根目录 .deploy.env；模型和 ASR 密钥只能放在 .env。
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --runtime) DEPLOY_RUNTIME="${2:-}"; shift 2 ;;
    --public-ip) PUBLIC_IP="${2:-}"; shift 2 ;;
    --app-port) APP_PORT="${2:-}"; shift 2 ;;
    --auth-user) AUTH_USER="${2:-}"; shift 2 ;;
    --env-file) ENV_FILE="${2:-}"; shift 2 ;;
    --password-file) PASSWORD_FILE="${2:-}"; shift 2 ;;
    --skip-build) SKIP_BUILD=1; shift ;;
    --no-nginx) INSTALL_NGINX=0; shift ;;
    --no-asr) ENABLE_ASR=false; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "未知参数：$1" ;;
  esac
done

[[ "$(uname -s 2>/dev/null || true)" == Linux* ]] || die "该入口仅支持 Linux"
[[ "$DEPLOY_RUNTIME" == "docker" || "$DEPLOY_RUNTIME" == "native" ]] || \
  die "--runtime 只能是 docker 或 native"
if [[ -z "$APP_PORT" ]]; then
  [[ "$DEPLOY_RUNTIME" == "docker" ]] && APP_PORT=5174 || APP_PORT=8000
fi
[[ "$APP_PORT" =~ ^[0-9]+$ ]] && (( APP_PORT > 0 && APP_PORT < 65536 )) || \
  die "--app-port 无效"
[[ "$READY_WAIT_SECONDS" =~ ^[0-9]+$ ]] && (( READY_WAIT_SECONDS > 0 )) || \
  die "READY_WAIT_SECONDS 必须是大于 0 的整数"
if [[ "$INSTALL_NGINX" == "1" ]]; then
  [[ "${EUID:-$(id -u)}" == "0" ]] || die "安装 Nginx/systemd 需要 root，请使用 sudo"
  [[ "$PUBLIC_IP" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || die "请通过 --public-ip 或 .deploy.env 配置公网 IPv4"
fi

install_base_tools() {
  if command -v python3 >/dev/null 2>&1 && command -v curl >/dev/null 2>&1; then return; fi
  [[ "${EUID:-$(id -u)}" == "0" ]] || die "缺少 python3/curl，请安装后重试，或使用 sudo 允许自动安装"
  log "安装部署所需的 python3、curl 和 CA 证书..."
  if command -v apt-get >/dev/null 2>&1; then
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install -y python3 curl ca-certificates
  elif command -v dnf >/dev/null 2>&1; then
    dnf --disableexcludes=all install -y python3 curl ca-certificates
  else
    die "无法自动安装基础工具：仅支持 apt-get 或 dnf"
  fi
}
install_base_tools

if [[ "$ENV_FILE" != /* ]]; then ENV_FILE="$ROOT_DIR/$ENV_FILE"; fi
[[ -f "$ENV_FILE" ]] || {
  if [[ "$ENV_FILE" == "$ROOT_DIR/.env" && -f "$ROOT_DIR/.env.example" ]]; then
    cp "$ROOT_DIR/.env.example" "$ENV_FILE"
    chmod 0600 "$ENV_FILE"
    die "已生成 .env；请填写 LLM/ASR 配置后重新执行"
  fi
  die "环境文件不存在：$ENV_FILE"
}

if [[ "$ENABLE_ASR" == "true" && -n "$PUBLIC_IP" ]]; then
  command -v python3 >/dev/null 2>&1 || die "缺少 python3，无法安全更新 ASR Origin"
  python3 - "$ENV_FILE" "https://$PUBLIC_IP" <<'PY'
import sys
from pathlib import Path

path = Path(sys.argv[1])
origin = sys.argv[2]
lines = path.read_text(encoding="utf-8").splitlines()
result = []
replaced = False
for line in lines:
    if line.lstrip().startswith("ASR_ALLOWED_ORIGINS="):
        result.append(f"ASR_ALLOWED_ORIGINS={origin}")
        replaced = True
    else:
        result.append(line)
if not replaced:
    result.extend(["", f"ASR_ALLOWED_ORIGINS={origin}"])
path.write_text("\n".join(result) + "\n", encoding="utf-8")
PY
  chmod 0600 "$ENV_FILE"
fi

if [[ "$ENABLE_ASR" == "true" ]]; then
  python3 "$ROOT_DIR/scripts/build_asr_corpus_artifact.py" --root "$ROOT_DIR" --env-file "$ENV_FILE"
fi

run_preflight() {
  local args=(python3 "$ROOT_DIR/scripts/deployment_preflight.py" --root "$ROOT_DIR" --env-file "$ENV_FILE" --runtime "$DEPLOY_RUNTIME")
  [[ "$ENABLE_ASR" == "true" ]] && args+=(--require-asr)
  "${args[@]}"
}

install_docker() {
  if command -v docker >/dev/null 2>&1; then return; fi
  log "安装 Docker Engine..."
  if command -v apt-get >/dev/null 2>&1; then
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install -y docker.io
  elif command -v dnf >/dev/null 2>&1; then
    if ! dnf --disableexcludes=all install -y docker; then
      log "系统仓库没有 Docker，配置 Docker CE 官方仓库..."
      dnf --disableexcludes=all install -y dnf-plugins-core
      dnf config-manager --add-repo https://download.docker.com/linux/centos/docker-ce.repo
      dnf --disableexcludes=all install -y docker-ce docker-ce-cli containerd.io docker-buildx-plugin
    fi
  else
    die "无法自动安装 Docker：仅支持 apt-get 或 dnf"
  fi
}

install_native_service() {
  local service_user python_path unit_temp
  service_user="${SERVICE_USER:-$(stat -c '%U' "$ROOT_DIR")}"
  python_path="$ROOT_DIR/.venv/bin/python"
  [[ -x "$python_path" ]] || die "虚拟环境 Python 不存在：$python_path"
  unit_temp="$(mktemp)"
  sed \
    -e "s|__SERVICE_USER__|$service_user|g" \
    -e "s|__PROJECT_ROOT__|$ROOT_DIR|g" \
    -e "s|__PYTHON__|$python_path|g" \
    -e "s|__ENV_FILE__|$ENV_FILE|g" \
    -e "s|__APP_PORT__|$APP_PORT|g" \
    "$ROOT_DIR/deploy/systemd/minicookingagent-native.service.example" > "$unit_temp"
  install -m 0644 "$unit_temp" /etc/systemd/system/minicookingagent.service
  rm -f -- "$unit_temp"
  systemctl daemon-reload
  systemctl enable --now minicookingagent.service
  systemctl restart minicookingagent.service
}

verify_native_application() {
  "$ROOT_DIR/.venv/bin/python" - "$APP_PORT" <<'PY'
import json
import sys
import urllib.request

base_url = f"http://127.0.0.1:{sys.argv[1]}"
def get(path):
    with urllib.request.urlopen(base_url + path, timeout=8) as response:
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

cd "$ROOT_DIR"
if [[ "$DEPLOY_RUNTIME" == "docker" ]]; then
  run_preflight
  install_docker
  if ! docker info >/dev/null 2>&1; then
    if [[ "${EUID:-$(id -u)}" == "0" ]] && command -v systemctl >/dev/null 2>&1; then
      systemctl enable --now docker
    fi
  fi
  docker info >/dev/null 2>&1 || die "Docker 服务未运行，或当前用户无权访问 Docker"
  if [[ "$SKIP_BUILD" == "0" ]]; then
    bash "$ROOT_DIR/deploy_docker.sh"
  fi
  bash "$ROOT_DIR/start_docker.sh" --port "$APP_PORT" --bind 127.0.0.1 --env-file "$ENV_FILE"
else
  bash "$ROOT_DIR/deploy_uv.sh" --build-frontend
  run_preflight
  install_native_service
  log "等待原生服务加载模型和索引，最长 ${READY_WAIT_SECONDS}s..."
  deadline=$((SECONDS + READY_WAIT_SECONDS))
  native_ready=0
  while (( SECONDS < deadline )); do
    if verify_native_application >/dev/null 2>&1; then
      native_ready=1
      break
    fi
    sleep 2
  done
  if [[ "$native_ready" != "1" ]]; then
    verify_native_application >&2 || true
    systemctl status minicookingagent.service --no-pager >&2 || true
    die "原生服务健康检查失败"
  fi
fi

if [[ "$INSTALL_NGINX" == "1" ]]; then
  nginx_args=(--public-ip "$PUBLIC_IP" --app-port "$APP_PORT" --auth-user "$AUTH_USER")
  [[ -n "$PASSWORD_FILE" ]] && nginx_args+=(--password-file "$PASSWORD_FILE")
  bash "$ROOT_DIR/deploy/nginx/install.sh" "${nginx_args[@]}"
  anonymous_status="$(curl -k -sS -o /dev/null -w '%{http_code}' "https://$PUBLIC_IP/" || true)"
  [[ "$anonymous_status" == "401" ]] || die "公网鉴权验收失败：匿名请求返回 HTTP $anonymous_status，预期 401"
  log "部署和验收完成：https://$PUBLIC_IP/"
else
  warn "已跳过 Nginx；应用仅监听 127.0.0.1:$APP_PORT"
fi
