#!/usr/bin/env bash
# Fresh-install smoke test: builds the images, starts the stack from a generated .env under a
# throwaway compose project, and drives it the way a browser would (through the WEB port).
#
#   bash scripts/smoke.sh
#
# Isolation: everything runs in compose project fp-smoke-<random> with its own env file (the
# repo's .env is never read), its own volumes and network, and loopback ports SMOKE_API_PORT
# (18120) and SMOKE_WEB_PORT (13120). Cleanup runs on every exit and only ever names that
# project. Needs docker compose v2, curl, python3 (standard library) and bash.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROJECT="${SMOKE_PROJECT:-fp-smoke-$RANDOM$RANDOM}"
API_PORT="${SMOKE_API_PORT:-18120}"
WEB_PORT="${SMOKE_WEB_PORT:-13120}"
ORIGIN="https://finpilot.smoke.example"
HSTS="${SMOKE_HSTS:-false}" # SMOKE_HSTS=true checks that HSTS_ENABLED reaches the web container
EMAIL="smoke@example.com"
WORK="$(mktemp -d "${TMPDIR:-/tmp}/finpilot-smoke.XXXXXX")"
ENVF="$WORK/env"
WEB="http://127.0.0.1:$WEB_PORT"
API="http://127.0.0.1:$API_PORT"
STEP=0
STARTED=0

case "$PROJECT" in fp-smoke-*) ;; *) echo "refusing: SMOKE_PROJECT must start with fp-smoke-" >&2; exit 2 ;; esac

dc() { docker compose -p "$PROJECT" --env-file "$ENVF" -f "$ROOT/docker-compose.yml" "$@"; }

cleanup() {
    local code=$?
    set +e
    if [ "$STARTED" = 1 ]; then
        if [ "$code" != 0 ]; then
            echo "--- smoke failed: last container logs ---" >&2
            dc --profile backup logs --no-color --tail 40 >&2
        fi
        dc --profile backup down --volumes --rmi local --remove-orphans >/dev/null 2>&1
    fi
    rm -rf "$WORK"
    if [ "$code" = 0 ]; then echo "SMOKE PASSED ($STEP checks, project $PROJECT)"; else echo "SMOKE FAILED (project $PROJECT removed)" >&2; fi
    exit "$code"
}
trap cleanup EXIT
trap 'exit 130' INT TERM

step() { STEP=$((STEP + 1)); printf '[%02d] %s\n' "$STEP" "$*"; }
fail() { echo "FAIL: $*" >&2; exit 1; }
need() { command -v "$1" >/dev/null 2>&1 || fail "$1 is required"; }

port_free() { ! (exec 3<>"/dev/tcp/127.0.0.1/$1") 2>/dev/null; }

# ---- HTTP helpers: a cookie "jar" kept in $WORK/cookie, Origin sent like a browser does ----
CODE=""
# http METHOD URL [curl args...]: sets CODE, writes headers to $WORK/h and the body to $WORK/b.
# Set-Cookie is applied to the jar by hand so the Secure (__Host-) cookie also works over plain http.
http() {
    local method="$1" url="$2"
    shift 2
    local args=(-sS -o "$WORK/b" -D "$WORK/h" -w '%{http_code}' -X "$method" --max-time 60)
    [ -s "$WORK/cookie" ] && args+=(-H "Cookie: $(cat "$WORK/cookie")")
    CODE="$(curl "${args[@]}" "$@" "$url")" || fail "curl failed for $method $url"
    local set
    set="$(tr -d '\r' <"$WORK/h" | grep -i '^set-cookie:' | head -1 | sed 's/^[Ss]et-[Cc]ookie: *//' || true)"
    if [ -n "$set" ]; then
        if printf '%s' "$set" | grep -qi 'max-age=0\|expires=thu, 01 jan 1970'; then : >"$WORK/cookie"; else printf '%s' "${set%%;*}" >"$WORK/cookie"; fi
    fi
}
expect() { [ "$CODE" = "$1" ] || { echo "--- response body ---" >&2; head -c 600 "$WORK/b" >&2; echo >&2; fail "$2: expected HTTP $1, got $CODE"; }; }
header() { tr -d '\r' <"$WORK/h" | grep -i "^$1:" | head -1 | sed "s/^[^:]*: *//" || true; }
has_header() { [ -n "$(header "$1")" ]; }
json() { python3 -c "import json,sys; from decimal import Decimal; d=json.load(open(sys.argv[1]), parse_float=Decimal); print(eval(sys.argv[2], {'d': d, 'Decimal': Decimal, 'len': len, 'sorted': sorted}))" "$WORK/b" "$1"; }
assert_json() { [ "$(json "$1")" = "True" ] || { head -c 800 "$WORK/b" >&2; echo >&2; fail "$2"; }; }
JSON=(-H 'Content-Type: application/json')
BROWSER=(-H "Origin: $ORIGIN")

# ---- preflight --------------------------------------------------------------------------
need docker; need curl; need python3
docker compose version >/dev/null 2>&1 || fail "docker compose v2 is required"
port_free "$API_PORT" || fail "port $API_PORT is in use (set SMOKE_API_PORT)"
port_free "$WEB_PORT" || fail "port $WEB_PORT is in use (set SMOKE_WEB_PORT)"

step "generate .env with scripts/init-env.sh"
"$ROOT/scripts/init-env.sh" --origin "$ORIGIN" --out "$ENVF" \
    --set API_PORT="$API_PORT" --set WEB_PORT="$WEB_PORT" --set HSTS_ENABLED="$HSTS" \
    --set TRUST_PROXY_HEADERS=true >/dev/null
chmod 600 "$ENVF"

step "docker compose up -d --build --wait (project $PROJECT)"
STARTED=1
dc up -d --build --wait --wait-timeout 420 >"$WORK/up.log" 2>&1 || { cat "$WORK/up.log" >&2; fail "stack did not become healthy"; }
for svc in db api web; do
    [ "$(dc ps --format '{{.Health}}' "$svc")" = healthy ] || fail "$svc is not healthy"
done

step "python -m app.cli check-config accepts the generated .env (as in the README)"
dc run --rm --no-deps -T api python -m app.cli check-config >"$WORK/cc.log" 2>&1 || { cat "$WORK/cc.log" >&2; fail "check-config reported problems"; }

step "check-config names every problem and exits non-zero on a broken environment"
if dc run --rm --no-deps -T -e COOKIE_SECURE=false -e APP_ORIGINS= api python -m app.cli check-config >"$WORK/cc.log" 2>&1; then
    fail "check-config accepted a broken environment"
fi
grep -q 'configuration problems' "$WORK/cc.log" && grep -q COOKIE_SECURE "$WORK/cc.log" && grep -q APP_ORIGINS "$WORK/cc.log" || { cat "$WORK/cc.log" >&2; fail "check-config did not name the variables"; }

PASSWORD="$(python3 -c 'import secrets; print(secrets.token_urlsafe(18))')"
step "create a user with --password-stdin"
printf '%s\n' "$PASSWORD" | dc exec -T api python -m app.cli create-user --email "$EMAIL" --display-name Smoke --password-stdin >/dev/null

step "web: /healthz is up and an unauthenticated page redirects to /login"
http GET "$WEB/healthz"; expect 200 healthz
http GET "$WEB/"; expect 307 "redirect"
case "$(header location)" in */login*) ;; *) fail "redirect target is '$(header location)'" ;; esac

step "page response: CSP with a per-request nonce, security headers, no powered-by, HSTS only when enabled"
http GET "$WEB/login"; expect 200 "/login"
CSP="$(header content-security-policy)"
for want in "default-src 'self'" "'strict-dynamic'" "object-src 'none'" "frame-ancestors 'none'" "base-uri 'self'"; do
    case "$CSP" in *"$want"*) ;; *) fail "CSP lacks $want: $CSP" ;; esac
done
case "$CSP" in *"unsafe-eval"*) fail "CSP allows unsafe-eval in production: $CSP" ;; esac
NONCE1="$(printf '%s' "$CSP" | sed -n "s/.*'nonce-\([^']*\)'.*/\1/p")"
[ -n "$NONCE1" ] || fail "no nonce in CSP"
grep -q "nonce=\"$NONCE1\"" "$WORK/b" || fail "the page's scripts do not carry the CSP nonce"
[ "$(header x-content-type-options)" = nosniff ] || fail "X-Content-Type-Options"
[ "$(header referrer-policy)" = no-referrer ] || fail "Referrer-Policy"
has_header permissions-policy || fail "Permissions-Policy"
[ "$(header cross-origin-opener-policy)" = same-origin ] || fail "Cross-Origin-Opener-Policy"
has_header x-powered-by && fail "X-Powered-By is exposed"
if [ "$HSTS" = true ]; then
    case "$(header strict-transport-security)" in max-age=*) ;; *) fail "HSTS_ENABLED=true did not reach the web app" ;; esac
else
    has_header strict-transport-security && fail "HSTS is on although HSTS_ENABLED=false"
fi
http GET "$WEB/login"
NONCE2="$(header content-security-policy | sed -n "s/.*'nonce-\([^']*\)'.*/\1/p")"
[ -n "$NONCE2" ] && [ "$NONCE1" != "$NONCE2" ] || fail "the nonce did not change between requests"

step "API port: /docs, /redoc and /openapi.json are 404; API headers are locked down"
for path in /docs /redoc /openapi.json; do
    http GET "$API$path"; expect 404 "API $path"
done
http GET "$API/health"; expect 200 "API /health"
[ "$(header cache-control)" = no-store ] || fail "API Cache-Control"
case "$(header content-security-policy)" in *"default-src 'none'"*) ;; *) fail "API CSP" ;; esac
has_header x-request-id || fail "API X-Request-ID"

step "database least privilege: the api connects as a non-superuser role that owns the schema"
dc exec -T api python - >"$WORK/role.txt" 2>&1 <<'PY' || { cat "$WORK/role.txt" >&2; fail "could not query the database as the api role"; }
import asyncio, os
import asyncpg

async def main():
    url = os.environ["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")
    c = await asyncpg.connect(url)
    r = await c.fetchrow(
        "SELECT current_user AS u, r.rolsuper AS su, (r.rolcreaterole OR r.rolcreatedb) AS admin, "
        "(SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tableowner <> current_user) AS foreign_tables, "
        "(SELECT count(*) FROM pg_tables WHERE schemaname = 'public') AS tables "
        "FROM pg_roles r WHERE r.rolname = current_user"
    )
    print(r["u"], r["su"], r["admin"], r["foreign_tables"], r["tables"])

asyncio.run(main())
PY
read -r APP_ROLE APP_SU APP_ADMIN APP_FOREIGN APP_TABLES <"$WORK/role.txt"
SUPERUSER_="$(grep '^POSTGRES_USER=' "$ENVF" | cut -d= -f2)"
[ "$APP_SU" = False ] && [ "$APP_ADMIN" = False ] || fail "the api role '$APP_ROLE' is a superuser or can create roles/databases"
[ "$APP_ROLE" != "$SUPERUSER_" ] || fail "the api connects as the bootstrap superuser"
[ "$APP_FOREIGN" = 0 ] && [ "$APP_TABLES" -gt 20 ] || fail "the migrations did not run as the app role ($APP_FOREIGN of $APP_TABLES tables owned by someone else)"
BACKUP_ROLE_="$(grep '^BACKUP_DB_USER=' "$ENVF" | cut -d= -f2)"
PGDB0="$(grep '^POSTGRES_DB=' "$ENVF" | cut -d= -f2)"
dc exec -T db psql -U "$BACKUP_ROLE_" -d "$PGDB0" -qAt -c 'SELECT count(*) FROM users' >/dev/null || fail "the backup role cannot read"
if dc exec -T db psql -U "$BACKUP_ROLE_" -d "$PGDB0" -qAt -c 'CREATE TABLE smoke_should_fail (a int)' >/dev/null 2>&1; then
    fail "the backup role can write to the database"
fi

step "networks: the api reaches the database, the web container cannot (by name or by address)"
dc exec -T api python -c "import socket; socket.create_connection(('db', 5432), 5).close()" || fail "the api cannot reach db:5432"
DB_IP="$(docker inspect -f '{{range .NetworkSettings.Networks}}{{.IPAddress}} {{end}}' "$(dc ps -q db)" | awk '{print $1}')"
[ -n "$DB_IP" ] || fail "could not read the database container address"
NODE_PROBE="const s=require('net').connect({host:process.argv[1],port:5432,timeout:3000});s.on('connect',()=>{console.log('CONNECTED');process.exit(0)});s.on('error',e=>{console.log('refused:'+e.code);process.exit(1)});s.on('timeout',()=>{console.log('timeout');process.exit(1)})"
for target in db "$DB_IP"; do
    if dc exec -T web node -e "$NODE_PROBE" "$target" >"$WORK/probe.txt" 2>&1; then
        fail "the web container opened a connection to $target:5432"
    fi
done

step "agent API stays off the web port: X-API-Key is 404 through web (except /api/ingest/), served on the API port"
http POST "$WEB/api/auth/login" "${JSON[@]}" "${BROWSER[@]}" -d '{"email":"nobody@example.com","password":"x"}'; expect 401 "a login through the web port still works"
READ_KEY="$(dc exec -T api python -m app.cli create-agent-key --email "$EMAIL" --name smoke-read --scope read | grep '^fp_r_' | tr -d '\r')"
INGEST_KEY="$(dc exec -T api python -m app.cli create-agent-key --email "$EMAIL" --name smoke-ingest --scope ingest --ingest-source viseca_push | grep '^fp_i_' | tr -d '\r')"
[ -n "$READ_KEY" ] && [ -n "$INGEST_KEY" ] || fail "could not create agent keys"
http GET "$WEB/api/agent/summary" -H "X-API-Key: $READ_KEY"; expect 404 "agent summary through the web port"
http GET "$API/api/agent/summary" -H "X-API-Key: $READ_KEY"; expect 200 "agent summary on the API port"
POSTED_AT="$(python3 -c 'import datetime; print(datetime.datetime.now(datetime.timezone.utc).isoformat())')"
NOTE="{\"event_id\":\"smoke-1\",\"app\":\"smoke.example\",\"title\":\"Smoke\",\"text\":\"nothing a parser knows\",\"posted_at\":\"$POSTED_AT\"}"
http POST "$WEB/api/ingest/notifications" "${JSON[@]}" -H "X-API-Key: $INGEST_KEY" -d "$NOTE"
case "$CODE" in 200 | 202) ;; *) fail "ingest through the web port: expected 200/202, got $CODE" ;; esac

step "request limits: oversized bodies are refused before auth (413), through web and on the API port"
head -c 200000 /dev/zero | tr '\0' 'a' >"$WORK/big.txt"
http POST "$WEB/api/auth/login" "${JSON[@]}" --data-binary "@$WORK/big.txt"; expect 413 "oversized login body through web"
http POST "$API/api/auth/login" "${JSON[@]}" --data-binary "@$WORK/big.txt"; expect 413 "oversized login body on the API port"
http POST "$API/api/auth/login" "${JSON[@]}" -H 'Transfer-Encoding: chunked' --data-binary "@$WORK/big.txt"; expect 413 "oversized chunked body on the API port"
http POST "$API/api/auth/login" -F "file=@$WORK/big.txt"; expect 415 "multipart on a non-upload route"

step "static security headers also reach requests that skip the proxy (router prefetch)"
http GET "$WEB/login" -H "Next-Router-Prefetch: 1"
[ "$(header x-content-type-options)" = nosniff ] || fail "prefetch response lacks X-Content-Type-Options"
[ "$(header referrer-policy)" = no-referrer ] || fail "prefetch response lacks Referrer-Policy"
has_header permissions-policy || fail "prefetch response lacks Permissions-Policy"

step "client address chain: the tunnel's CF-Connecting-IP reaches the backend; one client's lockout does not lock another"
for _ in 1 2 3 4 5; do
    http POST "$WEB/api/auth/login" "${JSON[@]}" "${BROWSER[@]}" -H "CF-Connecting-IP: 203.0.113.9" -d "{\"email\":\"$EMAIL\",\"password\":\"wrong-password-123\"}"; expect 401 "failed login from the attacker address"
done
http POST "$WEB/api/auth/login" "${JSON[@]}" "${BROWSER[@]}" -H "CF-Connecting-IP: 203.0.113.9" -d "{\"email\":\"$EMAIL\",\"password\":\"$PASSWORD\"}"; expect 401 "the locked client address is refused even with the right password"
http POST "$WEB/api/auth/login" "${JSON[@]}" "${BROWSER[@]}" -H "CF-Connecting-IP: 198.51.100.4" -d "{\"email\":\"$EMAIL\",\"password\":\"$PASSWORD\"}"; expect 200 "the owner from another address logs in"
http POST "$WEB/api/auth/logout" "${BROWSER[@]}"; expect 204 "logout after the chain check"

step "login through the web port: wrong password 401, missing Origin 403, correct login sets the cookie"
http POST "$WEB/api/auth/login" "${JSON[@]}" "${BROWSER[@]}" -d "{\"email\":\"$EMAIL\",\"password\":\"wrong-password-123\"}"; expect 401 "wrong password"
http POST "$WEB/api/auth/login" "${JSON[@]}" -d "{\"email\":\"$EMAIL\",\"password\":\"$PASSWORD\"}"; expect 403 "login without Origin"
http POST "$WEB/api/auth/login" "${JSON[@]}" -H "Origin: https://evil.example" -d "{\"email\":\"$EMAIL\",\"password\":\"$PASSWORD\"}"; expect 403 "login from a foreign Origin"
http POST "$WEB/api/auth/login" "${JSON[@]}" "${BROWSER[@]}" -d "{\"email\":\"$EMAIL\",\"password\":\"$PASSWORD\"}"; expect 200 "login"
assert_json "d['status'] == 'ok'" "login status"
[ -s "$WORK/cookie" ] || fail "no session cookie was set"
case "$(cat "$WORK/cookie")" in __Host-fp_session=*) ;; *) fail "session cookie is not __Host-fp_session" ;; esac
tr -d '\r' <"$WORK/h" | grep -i '^set-cookie:' | grep -qi 'httponly' || fail "cookie is not HttpOnly"
tr -d '\r' <"$WORK/h" | grep -i '^set-cookie:' | grep -qi 'secure' || fail "cookie is not Secure"
tr -d '\r' <"$WORK/h" | grep -i '^set-cookie:' | grep -qi 'samesite=strict' || fail "cookie is not SameSite=Strict"
OLD_COOKIE="$(cat "$WORK/cookie")"

step "authenticated GET /api/auth/me; the web app serves no /docs or /openapi.json either"
http GET "$WEB/api/auth/me"; expect 200 "me"
assert_json "d['email'] == '$EMAIL' and d['totp_enabled'] is False" "me payload"
for path in /docs /openapi.json /api/openapi.json /api/docs; do
    http GET "$WEB$path"; expect 404 "web $path"
done

step "import a synthetic camt.053 statement (creates the account), Origin required"
http POST "$WEB/api/import/csv" -F "file=@$ROOT/backend/tests/fixtures/camt053/minimal.xml;type=application/xml" -F use_ai=false; expect 403 "import without Origin"
http POST "$WEB/api/import/csv" "${BROWSER[@]}" -F "file=@$ROOT/backend/tests/fixtures/camt053/minimal.xml;type=application/xml" -F use_ai=false; expect 200 "import"
assert_json "d['format'] == 'camt053' and d['imported'] == 3" "import result"

step "accounts list shows the account created by the import"
http GET "$WEB/api/dashboard/accounts"; expect 200 "accounts"
assert_json "len(d) == 1 and d[0]['currency'] == 'CHF'" "one CHF account"
ACCOUNT_ID="$(json "d[0]['id']")"

step "create a transaction: missing Origin 403, correct Origin 200"
TXN="{\"account_id\":\"$ACCOUNT_ID\",\"date\":\"2026-03-20\",\"merchant\":\"Smoke Test Cafe\",\"amount\":\"-19.99\",\"currency\":\"CHF\"}"
http POST "$WEB/api/dashboard/transactions" "${JSON[@]}" -d "$TXN"; expect 403 "transaction without Origin"
http POST "$WEB/api/dashboard/transactions" "${JSON[@]}" "${BROWSER[@]}" -d "$TXN"; expect 200 "transaction"
assert_json "d['amount'] == Decimal('-19.99')" "created amount"

step "transaction list returns all four rows with exact decimal amounts"
http GET "$WEB/api/dashboard/transactions?limit=100"; expect 200 "transactions"
assert_json "sorted(t['amount'] for t in d) == [Decimal('-19.99'), Decimal('-12.30'), Decimal('-0.10'), Decimal('1000.05')]" "amounts"

step "monthly stats add up exactly (income 1000.05, expenses 32.39)"
http GET "$WEB/api/dashboard/stats/monthly?year=2026&month=3"; expect 200 "stats"
assert_json "d['summary']['txn_count'] == 4 and d['summary']['income'] == Decimal('1000.05') and abs(d['summary']['expenses']) == Decimal('32.39')" "stats totals"

step "logout ends the session; the old cookie is dead server side"
http POST "$WEB/api/auth/logout" "${BROWSER[@]}"; expect 204 "logout"
[ ! -s "$WORK/cookie" ] || fail "the cookie was not cleared"
http GET "$WEB/api/auth/me"; expect 401 "me after logout (no cookie)"
printf '%s' "$OLD_COOKIE" >"$WORK/cookie"
http GET "$WEB/api/auth/me"; expect 401 "me with the replayed cookie"
http GET "$WEB/api/dashboard/transactions"; expect 401 "transactions with the replayed cookie"

# ---- backup service: encrypted dump of the real data restores into an empty database ----
step "backup: self-test (retention and round trip on throwaway databases)"
dc --profile backup run --rm --no-deps -T -e PGUSER="$SUPERUSER_" -e PGPASSWORD="$(grep '^POSTGRES_PASSWORD=' "$ENVF" | cut -d= -f2)" backup --self-test >"$WORK/bk.log" 2>&1 || { cat "$WORK/bk.log" >&2; fail "backup self-test failed"; }

step "backup: a dump of the real database, encrypted to a public key, restores with the same row counts"
# The app keeps writing (job runner, queued work) while it runs, so stop it first: the
# database must stand still between the dump and the row count for the comparison to be exact.
dc stop web api >/dev/null 2>&1 || fail "could not stop the app before the backup check"
KEY="$(dc --profile backup run --rm --no-deps -T --entrypoint age-keygen backup 2>/dev/null)"
RECIPIENT="$(printf '%s\n' "$KEY" | sed -n 's/^# public key: //p')"
printf '%s\n' "$KEY" | grep -q '^AGE-SECRET-KEY-' && [ -n "$RECIPIENT" ] || fail "could not generate an age key"
printf '%s\n' "$KEY" >"$WORK/age.key"
echo "BACKUP_AGE_RECIPIENT=$RECIPIENT" >>"$ENVF"
echo "BACKUP_RUN_ON_START=true" >>"$ENVF"
dc --profile backup up -d --wait --wait-timeout 120 backup >"$WORK/up2.log" 2>&1 || { cat "$WORK/up2.log" >&2; fail "backup service did not start"; }
for _ in $(seq 1 30); do dc exec -T backup test -f /backups/.last_success 2>/dev/null && break; sleep 1; done
dc exec -T backup test -f /backups/.last_success || fail "backup service wrote no backup"
FILE="$(dc exec -T backup sh -c 'ls -1 /backups | grep dump.age | head -1' | tr -d '\r')"
dc exec -T backup cat "/backups/$FILE" >"$WORK/dump.age"
[ -s "$WORK/dump.age" ] || fail "empty backup file"
dc exec -T backup sh -c 'env | grep -c AGE-SECRET-KEY' >/dev/null 2>&1 && fail "a private key is present in the backup container"
PGUSER_="$(grep '^POSTGRES_USER=' "$ENVF" | cut -d= -f2)"
PGDB_="$(grep '^POSTGRES_DB=' "$ENVF" | cut -d= -f2)"
dc exec -T db psql -U "$PGUSER_" -d postgres -qAt -c 'CREATE DATABASE restore_check' >/dev/null
AGE_KEY="$(cat "$WORK/age.key")" dc --profile backup run --rm --no-deps -T -e AGE_KEY -e PGDATABASE=restore_check \
    -e PGUSER="$SUPERUSER_" -e PGPASSWORD="$(grep '^POSTGRES_PASSWORD=' "$ENVF" | cut -d= -f2)" backup \
    --restore-stdin <"$WORK/dump.age" >"$WORK/restore.log" 2>&1 || { cat "$WORK/restore.log" >&2; fail "restore failed"; }
COUNTS_SQL="SELECT string_agg(relname || '=' || n, ',' ORDER BY relname) FROM (SELECT c.relname, (xpath('/row/c/text()', query_to_xml(format('SELECT count(*) AS c FROM %I.%I', n.nspname, c.relname), false, true, '')))[1]::text::int AS n FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace WHERE c.relkind = 'r' AND n.nspname = 'public') s"
ORIG="$(dc exec -T db psql -U "$PGUSER_" -d "$PGDB_" -qAt -c "$COUNTS_SQL")"
REST="$(dc exec -T db psql -U "$PGUSER_" -d restore_check -qAt -c "$COUNTS_SQL")"
[ -n "$ORIG" ] && [ "$ORIG" = "$REST" ] || fail "row counts differ: original '$ORIG' vs restored '$REST'"
case "$ORIG" in *transactions=4*) ;; *) fail "unexpected counts: $ORIG" ;; esac
dc exec -T db psql -U "$PGUSER_" -d postgres -qAt -c 'DROP DATABASE restore_check' >/dev/null

step "teardown: down -v for this project only"
STARTED=0
dc --profile backup down --volumes --rmi local --remove-orphans >/dev/null 2>&1 || fail "compose down failed"
LEFT="$(docker ps -a --filter "label=com.docker.compose.project=$PROJECT" -q | wc -l)"
[ "$LEFT" = 0 ] || fail "$LEFT containers of $PROJECT are left"
