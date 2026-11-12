#!/usr/bin/env bash
# Create .env from .env.example with fresh random secrets.
#
#   scripts/init-env.sh --origin https://finpilot.example.com
#   scripts/init-env.sh --origin http://localhost:3010 --set ENVIRONMENT=development --set COOKIE_SECURE=false
#
# Refuses to overwrite an existing file. Needs only bash and python3 (standard library).
set -euo pipefail

root="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
out="$root/.env"
origin=""
declare -a sets=()

usage() {
    echo "usage: scripts/init-env.sh --origin URL [--out FILE] [--set KEY=VALUE]..." >&2
    exit 2
}

while [ $# -gt 0 ]; do
    case "$1" in
        --origin) origin="${2:-}"; shift 2 ;;
        --out) out="${2:-}"; shift 2 ;;
        --set) sets+=("${2:-}"); shift 2 ;;
        *) usage ;;
    esac
done
[ -n "$origin" ] || usage
[ ! -e "$out" ] || { echo "error: $out already exists, not overwriting it" >&2; exit 1; }

secret() { python3 -c "$1"; }
password="$(secret 'import secrets; print(secrets.token_urlsafe(32))')"
app_password="$(secret 'import secrets; print(secrets.token_urlsafe(32))')"
backup_password="$(secret 'import secrets; print(secrets.token_urlsafe(32))')"
fernet="$(secret 'import base64, os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())')"

set_value() { # set_value KEY VALUE: replace the KEY= line (values here never contain '|' or newlines)
    local key="$1" value="$2"
    grep -q "^${key}=" "$out" || { echo "error: $key is not a setting in .env.example" >&2; exit 1; }
    sed -i "s|^${key}=.*|${key}=${value}|" "$out"
}

umask 077
cp "$root/.env.example" "$out"
set_value POSTGRES_PASSWORD "$password"
set_value APP_DB_PASSWORD "$app_password"
set_value BACKUP_DB_PASSWORD "$backup_password"
set_value TOKEN_ENCRYPTION_KEY "$fernet"
set_value APP_ORIGINS "$origin"
for pair in "${sets[@]+"${sets[@]}"}"; do
    set_value "${pair%%=*}" "${pair#*=}"
done
echo "wrote $out (mode 600). Back up TOKEN_ENCRYPTION_KEY: losing it makes stored credentials unreadable."
