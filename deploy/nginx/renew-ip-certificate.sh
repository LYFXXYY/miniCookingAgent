#!/usr/bin/env bash
set -Eeuo pipefail

CERTBOT_BIN="${CERTBOT_BIN:-/usr/local/bin/certbot}"

"$CERTBOT_BIN" renew \
    --quiet \
    --no-random-sleep-on-renew \
    --deploy-hook "/usr/sbin/nginx -t && /usr/bin/systemctl reload nginx"
