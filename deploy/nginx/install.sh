#!/usr/bin/env bash
set -Eeuo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PUBLIC_IP="${PUBLIC_IP:-}"
APP_PORT="${APP_PORT:-5174}"
AUTH_USER="${AUTH_USER:-demo}"
AUTH_PASSWORD_FILE="${AUTH_PASSWORD_FILE:-}"
CERTBOT_EMAIL="${CERTBOT_EMAIL:-}"
NGINX_CONFIG="/etc/nginx/conf.d/minicookingagent.conf"
NGINX_BACKUP="/etc/nginx/conf.d/minicookingagent.conf.before-minicook"
PASSWORD_RECORD="/root/minicookingagent-demo-password.txt"
ROLLBACK_ACTIVE=0
http_temp=""
https_temp=""

log() { printf '\033[1;32m[nginx-deploy]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[warn]\033[0m %s\n' "$*" >&2; }
die() { printf '\033[1;31m[error]\033[0m %s\n' "$*" >&2; exit 1; }

usage() {
  cat <<'EOF'
用法：sudo bash deploy/nginx/install.sh --public-ip IP [选项]

选项：
  --public-ip IP      公网 IPv4，必填
  --app-port PORT     本机应用端口，默认 5174
  --auth-user USER    Basic Auth 用户名，默认 demo
  --password-file FILE 从 root-only 文件读取首次密码
EOF
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --public-ip) PUBLIC_IP="${2:-}"; shift 2 ;;
    --app-port) APP_PORT="${2:-}"; shift 2 ;;
    --auth-user) AUTH_USER="${2:-}"; shift 2 ;;
    --password-file) AUTH_PASSWORD_FILE="${2:-}"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) die "未知参数：$1" ;;
  esac
done

[[ "${EUID:-$(id -u)}" == "0" ]] || die "Nginx/证书部署需要 root，请使用 sudo"
[[ "$PUBLIC_IP" =~ ^([0-9]{1,3}\.){3}[0-9]{1,3}$ ]] || die "--public-ip 必须是 IPv4 地址"
[[ "$APP_PORT" =~ ^[0-9]+$ ]] && (( APP_PORT > 0 && APP_PORT < 65536 )) || die "--app-port 无效"
[[ -n "$AUTH_USER" ]] || die "--auth-user 不能为空"

install_packages() {
  if command -v nginx >/dev/null 2>&1 && command -v htpasswd >/dev/null 2>&1; then
    return
  fi
  log "安装 Nginx、Basic Auth 和基础工具..."
  if command -v apt-get >/dev/null 2>&1; then
    apt-get update
    DEBIAN_FRONTEND=noninteractive apt-get install -y nginx apache2-utils curl openssl ca-certificates
  elif command -v dnf >/dev/null 2>&1; then
    dnf --disableexcludes=all install -y nginx httpd-tools curl openssl ca-certificates
  else
    die "仅支持 apt-get 或 dnf，请先手动安装 nginx、htpasswd、curl、openssl"
  fi
}

resolve_uv() {
  if command -v uv >/dev/null 2>&1; then command -v uv; return; fi
  for candidate in /root/.local/bin/uv /root/.cargo/bin/uv; do
    [[ -x "$candidate" ]] && { printf '%s\n' "$candidate"; return; }
  done
  curl -fsSL https://astral.sh/uv/install.sh | sh
  [[ -x /root/.local/bin/uv ]] || die "uv 安装完成后仍不可用"
  printf '%s\n' /root/.local/bin/uv
}

install_certbot() {
  if [[ -x /usr/local/bin/certbot ]] && /usr/local/bin/certbot --version 2>/dev/null | grep -Eq 'certbot (5\.[4-9]|[6-9]\.)'; then
    return
  fi
  local uv_bin
  uv_bin="$(resolve_uv)"
  log "安装固定 Certbot 5.4.0..."
  UV_TOOL_BIN_DIR=/usr/local/bin \
  UV_TOOL_DIR=/opt/uv-tools \
  UV_INDEX_URL="${UV_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple}" \
    "$uv_bin" tool install --force certbot==5.4.0
}

render_config() {
  local template="$1" destination="$2"
  sed \
    -e "s/__PUBLIC_IP__/$PUBLIC_IP/g" \
    -e "s/__APP_PORT__/$APP_PORT/g" \
    "$template" > "$destination"
}

rollback_nginx() {
  set +e
  warn "部署失败，正在恢复先前的 Nginx 配置..."
  if [[ -f "$NGINX_BACKUP" ]]; then
    cp -p "$NGINX_BACKUP" "$NGINX_CONFIG"
  else
    rm -f -- "$NGINX_CONFIG"
  fi
  nginx -t >/dev/null 2>&1 && systemctl reload nginx >/dev/null 2>&1
}

cleanup_on_exit() {
  local status=$?
  trap - EXIT INT TERM HUP
  [[ -n "$http_temp" ]] && rm -f -- "$http_temp"
  [[ -n "$https_temp" ]] && rm -f -- "$https_temp"
  if [[ "$status" != "0" && "$ROLLBACK_ACTIVE" == "1" ]]; then
    rollback_nginx
  fi
  exit "$status"
}
trap cleanup_on_exit EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

install_packages
install_certbot
install -d -m 0755 /var/www/letsencrypt /etc/nginx/conf.d
if [[ -f "$NGINX_CONFIG" ]]; then
  cp -p "$NGINX_CONFIG" "$NGINX_BACKUP"
else
  rm -f -- "$NGINX_BACKUP"
fi
ROLLBACK_ACTIVE=1

http_temp="$(mktemp)"
https_temp="$(mktemp)"
render_config "$ROOT_DIR/deploy/nginx/minicookingagent-http.conf.example" "$http_temp"
install -m 0644 "$http_temp" "$NGINX_CONFIG"
nginx -t
systemctl enable --now nginx
systemctl reload nginx

certificate="/etc/letsencrypt/live/$PUBLIC_IP/fullchain.pem"
if [[ ! -s "$certificate" ]]; then
  log "签发 Let’s Encrypt 短期 IP 证书..."
  cert_args=(
    certonly --preferred-profile shortlived --webroot
    --webroot-path /var/www/letsencrypt --ip-address "$PUBLIC_IP"
    --agree-tos --non-interactive
  )
  if [[ -n "$CERTBOT_EMAIL" ]]; then
    cert_args+=(--email "$CERTBOT_EMAIL")
  else
    cert_args+=(--register-unsafely-without-email)
  fi
  /usr/local/bin/certbot "${cert_args[@]}"
else
  log "复用现有证书：$certificate"
fi

auth_file=/etc/nginx/.htpasswd-minicook
if [[ -n "$AUTH_PASSWORD_FILE" ]]; then
  [[ -s "$AUTH_PASSWORD_FILE" ]] || die "密码文件不存在或为空：$AUTH_PASSWORD_FILE"
  log "使用密码文件创建 Basic Auth 用户：$AUTH_USER"
  htpasswd -cBi "$auth_file" "$AUTH_USER" < "$AUTH_PASSWORD_FILE"
elif [[ ! -s "$auth_file" ]] || ! grep -Fq "${AUTH_USER}:" "$auth_file"; then
  log "创建 Basic Auth 用户：$AUTH_USER"
  if [[ -t 0 ]]; then
    htpasswd -cB "$auth_file" "$AUTH_USER"
  else
    umask 077
    generated_password="$(openssl rand -hex 10)"
    printf '%s\n' "$generated_password" > "$PASSWORD_RECORD"
    unset generated_password
    htpasswd -cBi "$auth_file" "$AUTH_USER" < "$PASSWORD_RECORD"
    warn "已生成演示密码，root 可读取：$PASSWORD_RECORD"
  fi
fi
if getent group nginx >/dev/null 2>&1; then
  chgrp nginx "$auth_file"
  chmod 0640 "$auth_file"
elif getent group www-data >/dev/null 2>&1; then
  chgrp www-data "$auth_file"
  chmod 0640 "$auth_file"
else
  warn "未找到 nginx/www-data 用户组，htpasswd 暂设为只读公开权限以保证 Nginx 可读取"
  chmod 0644 "$auth_file"
fi

render_config "$ROOT_DIR/deploy/nginx/minicookingagent-https.conf.example" "$https_temp"
install -m 0644 "$https_temp" "$NGINX_CONFIG"
nginx -t
systemctl reload nginx

install -m 0755 "$ROOT_DIR/deploy/nginx/renew-ip-certificate.sh" /usr/local/sbin/minicookingagent-renew-cert
install -m 0644 "$ROOT_DIR/deploy/nginx/minicookingagent-cert-renew.service" /etc/systemd/system/
install -m 0644 "$ROOT_DIR/deploy/nginx/minicookingagent-cert-renew.timer" /etc/systemd/system/
systemctl daemon-reload
systemctl enable --now minicookingagent-cert-renew.timer

ROLLBACK_ACTIVE=0
log "Nginx/HTTPS/WSS 部署完成：https://$PUBLIC_IP/"
