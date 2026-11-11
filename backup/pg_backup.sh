#!/bin/sh
# FinPilot database backup: scheduled pg_dump, encrypted with age to a PUBLIC key.
#
#   pg_backup.sh            loop: back up daily at BACKUP_HOUR (this is what the container runs)
#   pg_backup.sh --once     one backup now, prune, exit
#   pg_backup.sh --prune    only apply the retention policy
#   pg_backup.sh --healthcheck
#   pg_backup.sh --restore-stdin   test helper: AGE_KEY (the private key text) in the environment,
#                           an encrypted dump on stdin, restored into the EMPTY database PGDATABASE.
#                           Real restores are documented in backup/README.md and run elsewhere.
#   pg_backup.sh --self-test  retention test plus a dump -> encrypt -> decrypt -> restore round trip
#                           on throwaway databases (needs a reachable server and createdb rights)
#
# The container only ever holds the public key (BACKUP_AGE_RECIPIENT), so it cannot decrypt its
# own backups. Keep the matching private key somewhere else, see backup/README.md.
#
# Environment: PGHOST PGPORT PGUSER PGPASSWORD PGDATABASE (libpq), BACKUP_AGE_RECIPIENT,
# BACKUP_DIR (/backups), BACKUP_HOUR (2), BACKUP_KEEP_DAILY (14), BACKUP_KEEP_WEEKLY (8),
# BACKUP_KEEP_MONTHLY (12), BACKUP_RUN_ON_START (false).
set -eu

BACKUP_DIR="${BACKUP_DIR:-/backups}"
BACKUP_HOUR="${BACKUP_HOUR:-2}"
KEEP_DAILY="${BACKUP_KEEP_DAILY:-14}"
KEEP_WEEKLY="${BACKUP_KEEP_WEEKLY:-8}"
KEEP_MONTHLY="${BACKUP_KEEP_MONTHLY:-12}"
NAME_RE='^finpilot-[0-9]{8}-[0-9]{4}\.dump\.age$'

log() { printf '%s backup: %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*"; }
die() { log "ERROR: $*" >&2; exit 1; }

is_uint() { case "${1:-}" in '' | *[!0-9]*) return 1 ;; *) return 0 ;; esac; }

check_settings() {
    is_uint "$BACKUP_HOUR" && [ "$BACKUP_HOUR" -le 23 ] || die "BACKUP_HOUR must be 0-23, got '$BACKUP_HOUR'"
    is_uint "$KEEP_DAILY" && [ "$KEEP_DAILY" -ge 1 ] || die "BACKUP_KEEP_DAILY must be a number >= 1"
    is_uint "$KEEP_WEEKLY" || die "BACKUP_KEEP_WEEKLY must be a number >= 0"
    is_uint "$KEEP_MONTHLY" || die "BACKUP_KEEP_MONTHLY must be a number >= 0"
}

check_recipient() {
    r="${BACKUP_AGE_RECIPIENT:-}"
    [ -n "$r" ] || die "BACKUP_AGE_RECIPIENT is not set (an age public key, starts with age1)"
    case "$r" in
        AGE-SECRET-KEY-*) die "BACKUP_AGE_RECIPIENT holds a PRIVATE key. Give it the public key (age1...) and keep the private key off this server" ;;
        age1*) ;;
        *) die "BACKUP_AGE_RECIPIENT must be an age public key starting with age1" ;;
    esac
}

# Which files to keep: newest file of each of the last N days, N weeks (Monday based) and N
# months that have any backup. Input: file names, newest first. Output: "keep NAME"/"delete NAME".
retention_plan() {
    awk -v KD="$KEEP_DAILY" -v KW="$KEEP_WEEKLY" -v KM="$KEEP_MONTHLY" '
    function days(y, m, d,   yy, mm, era, yoe, doy, doe) {
        yy = y - (m <= 2); era = int(yy / 400); yoe = yy - era * 400
        mm = m + (m > 2 ? -3 : 9); doy = int((153 * mm + 2) / 5) + d - 1
        doe = yoe * 365 + int(yoe / 4) - int(yoe / 100) + doy
        return era * 146097 + doe - 719468
    }
    {
        y = substr($0, 10, 4) + 0; m = substr($0, 14, 2) + 0; d = substr($0, 16, 2) + 0
        day = sprintf("%04d%02d%02d", y, m, d)
        week = int((days(y, m, d) + 3) / 7)
        month = sprintf("%04d%02d", y, m)
        keep = 0
        if (!(day in sd)) { sd[day] = 1; if (nd < KD) { nd++; keep = 1 } }
        if (!(week in sw)) { sw[week] = 1; if (nw < KW) { nw++; keep = 1 } }
        if (!(month in sm)) { sm[month] = 1; if (nm < KM) { nm++; keep = 1 } }
        print (keep ? "keep " : "delete ") $0
    }'
}

prune() {
    plan="$(ls -1 "$BACKUP_DIR" | grep -E "$NAME_RE" | sort -r | retention_plan)"
    [ -n "$plan" ] || return 0
    printf '%s\n' "$plan" | while read -r verdict file; do
        if [ "$verdict" = delete ]; then
            rm -f -- "$BACKUP_DIR/$file"
            log "pruned $file"
        fi
    done
}

backup_once() {
    check_recipient
    : "${PGDATABASE:?PGDATABASE must be set}"
    stamp="$(date -u +%Y%m%d-%H%M)"
    final="$BACKUP_DIR/finpilot-$stamp.dump.age"
    partial="$final.partial"
    rc_file="$(mktemp)"
    # The dump is piped straight into age: no plaintext copy ever touches the disk.
    if ( pg_dump --format=custom --no-owner "$PGDATABASE" || echo $? > "$rc_file"; ) | age -r "$BACKUP_AGE_RECIPIENT" -o "$partial" \
        && [ ! -s "$rc_file" ] && [ -s "$partial" ]; then
        mv -f -- "$partial" "$final"
        rm -f "$rc_file"
        printf 'ok %s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "finpilot-$stamp.dump.age" > "$BACKUP_DIR/.last_success"
        log "wrote finpilot-$stamp.dump.age ($(wc -c < "$final") bytes)"
    else
        rm -f "$partial" "$rc_file"
        die "dump or encryption failed, no backup written"
    fi
    prune
}

seconds_since_modified() {
    now="$(date +%s)"
    mtime="$(stat -c %Y "$1")"
    echo $((now - mtime))
}

healthcheck() {
    # Healthy while the last success (or, before the first run, the start of the loop) is under 36 h old.
    for f in "$BACKUP_DIR/.last_success" "$BACKUP_DIR/.started"; do
        if [ -f "$f" ] && [ "$(seconds_since_modified "$f")" -lt 129600 ]; then
            exit 0
        fi
    done
    exit 1
}

loop() {
    check_settings
    check_recipient
    log "started: daily at $BACKUP_HOUR:00 UTC, keeping $KEEP_DAILY daily / $KEEP_WEEKLY weekly / $KEEP_MONTHLY monthly"
    touch "$BACKUP_DIR/.started"
    trap 'log "stopping"; exit 0' TERM INT
    if [ "${BACKUP_RUN_ON_START:-false}" = true ]; then
        backup_once || true
        date -u +%Y%m%d > "$BACKUP_DIR/.last_run_day"
    fi
    while true; do
        today="$(date -u +%Y%m%d)"
        hour="$(date -u +%H)"
        hour="${hour#0}"
        hour="${hour:-0}"
        last="$(cat "$BACKUP_DIR/.last_run_day" 2> /dev/null || true)"
        if [ "$hour" -ge "$BACKUP_HOUR" ] && [ "$last" != "$today" ]; then
            backup_once || log "backup failed, will retry in the next cycle"
            echo "$today" > "$BACKUP_DIR/.last_run_day"
        fi
        sleep 60 &
        wait $! || true
    done
}

restore_stdin() {
    : "${AGE_KEY:?AGE_KEY must hold the private key text}" "${PGDATABASE:?PGDATABASE must name an empty database}"
    keyfile="$(mktemp)"
    printf '%s\n' "$AGE_KEY" > "$keyfile"
    # pg_restore reads the decrypted dump from the pipe; the key file lives only in /tmp (tmpfs).
    if age -d -i "$keyfile" | pg_restore --no-owner --exit-on-error -d "$PGDATABASE"; then
        rm -f "$keyfile"
        log "restored into $PGDATABASE"
    else
        rm -f "$keyfile"
        die "restore failed"
    fi
}

# ---- self test -------------------------------------------------------------------------

fail() { printf 'SELF-TEST FAILED: %s\n' "$*" >&2; exit 1; }

self_test_retention() {
    dir="$(mktemp -d)"
    for stamp in 20260304-0200 20260303-0200 20260302-0200 20260301-1400 20260301-0200 20260215-0200 20260115-0200 20251215-0200; do
        : > "$dir/finpilot-$stamp.dump.age"
    done
    : > "$dir/unrelated.txt"
    BACKUP_DIR="$dir" KEEP_DAILY=2 KEEP_WEEKLY=1 KEEP_MONTHLY=3 prune > /dev/null
    left="$(ls -1 "$dir" | tr '\n' ' ')"
    want="finpilot-20260115-0200.dump.age finpilot-20260215-0200.dump.age finpilot-20260303-0200.dump.age finpilot-20260304-0200.dump.age unrelated.txt "
    rm -rf "$dir"
    [ "$left" = "$want" ] || fail "retention kept '$left', wanted '$want'"
    echo "ok: retention keeps the newest per day/week/month and nothing else"
}

self_test_roundtrip() {
    pg_isready -q || fail "no PostgreSQL server reachable (set PGHOST, PGUSER, PGPASSWORD)"
    work="$(mktemp -d)"
    src="fp_selftest_src_$$"
    dst="fp_selftest_dst_$$"
    cleanup() {
        psql -qAt -d postgres -c "DROP DATABASE IF EXISTS $src" -c "DROP DATABASE IF EXISTS $dst" > /dev/null 2>&1 || true
        rm -rf "$work"
    }
    trap cleanup EXIT
    age-keygen -o "$work/key.txt" 2> /dev/null
    recipient="$(age-keygen -y "$work/key.txt")"
    psql -qAt -d postgres -c "CREATE DATABASE $src" -c "CREATE DATABASE $dst" > /dev/null
    psql -q -d "$src" -v ON_ERROR_STOP=1 -c "CREATE TABLE t (id int primary key, v numeric(14,2) not null)" \
        -c "INSERT INTO t SELECT g, g * 1.25 FROM generate_series(1, 500) g" > /dev/null
    BACKUP_DIR="$work" BACKUP_AGE_RECIPIENT="$recipient" PGDATABASE="$src" backup_once > /dev/null
    file="$(ls -1 "$work"/finpilot-*.dump.age)"
    age -d -i "$work/key.txt" "$file" | pg_restore --list > /dev/null || fail "pg_restore --list failed"
    age -d -i "$work/key.txt" "$file" | pg_restore --no-owner -d "$dst" || fail "restore failed"
    a="$(psql -qAt -d "$src" -c 'SELECT count(*), sum(v) FROM t')"
    b="$(psql -qAt -d "$dst" -c 'SELECT count(*), sum(v) FROM t')"
    [ "$a" = "$b" ] && [ "$a" = "500|156562.50" ] || fail "row counts differ: source '$a', restored '$b'"
    echo "ok: dump, encrypt, decrypt, restore gives the same rows ($a)"
}

self_test() {
    check_settings
    self_test_retention
    self_test_roundtrip
    echo "self-test passed"
}

case "${1:-loop}" in
    loop) loop ;;
    --once) check_settings; backup_once ;;
    --prune) check_settings; prune ;;
    --healthcheck) healthcheck ;;
    --self-test) self_test ;;
    --restore-stdin) restore_stdin ;;
    *) die "unknown argument '$1' (see the header of this script)" ;;
esac
