#!/bin/bash
# Host-side usage snapshot for the disk_health card (todo/sa/todo_disk_and_lake_monitoring.md).
#
# It also feeds the health map (service_api/host_metrics.py) with pending OS updates and whether
# a restart is due.
#
# Docker disk usage and ~/db_backups are invisible from inside the containers, so this runs from
# the host's crontab and writes a small tab-separated file that sa-learner reads through a
# read-only bind mount (docker-compose.yml: ./host_usage -> /host_usage). Read-only on the host
# too: it only runs `docker system df`, `du` and a simulated `apt-get`; nothing is installed,
# pruned or deleted.
#
# Env overrides: OUT_DIR (default <repo>/host_usage), BACKUP_DIR (default ~/db_backups).
set -uo pipefail

REPO_DIR="$(cd "$(dirname "$0")/.." && pwd)"
OUT_DIR="${OUT_DIR:-$REPO_DIR/host_usage}"
BACKUP_DIR="${BACKUP_DIR:-$HOME/db_backups}"
OUT="$OUT_DIR/host_usage.tsv"

mkdir -p "$OUT_DIR"
TMP=$(mktemp "$OUT_DIR/.host_usage.XXXXXX")
trap 'rm -f "$TMP"' EXIT

DF=$(docker system df --format '{{.Type}}	{{.Size}}	{{.Reclaimable}}') || { echo "host_usage: docker system df failed" >&2; exit 1; }

{
    printf 'ts\t%s\n' "$(date +%s)"
    printf '%s\n' "$DF" | sed 's/^/docker\t/'
    COUNT=$(ls -1 "$BACKUP_DIR" 2>/dev/null | wc -l)
    BYTES=$(du -sb "$BACKUP_DIR" 2>/dev/null | cut -f1)
    printf 'backups\t%s\t%s\n' "$COUNT" "${BYTES:-0}"
    # Newest finished daily dump (db_backup_daily.sh renames into place only after verifying, so
    # a match is always a good file). 0/0 = none yet; the backup_health card ignores that.
    NEWEST=$(ls -1t "$BACKUP_DIR"/alfr3d_daily_*.sql.gz 2>/dev/null | head -1)
    DAILIES=$(ls -1 "$BACKUP_DIR"/alfr3d_daily_*.sql.gz 2>/dev/null | wc -l)
    MTIME=0
    [ -n "$NEWEST" ] && MTIME=$(stat -c %Y "$NEWEST" 2>/dev/null || echo 0)
    printf 'backup_newest\t%s\t%s\n' "$MTIME" "$DAILIES"
    # For the health map (Matrix > System). `apt-get -s` only simulates: it needs no root and
    # installs nothing. The third number is when the package lists were last refreshed, since a
    # machine that never refreshes them always looks up to date. Other package managers: no line.
    if command -v apt-get >/dev/null 2>&1; then
        PENDING=$(LC_ALL=C apt-get -s -o Debug::NoLocking=true dist-upgrade 2>/dev/null | grep '^Inst ')
        TOTAL=$(printf '%s' "$PENDING" | grep -c '^Inst ')
        SECURITY=$(printf '%s' "$PENDING" | grep -ci 'security')
        LISTS=$(stat -c %Y /var/lib/apt/lists 2>/dev/null || echo 0)
        printf 'updates\t%s\t%s\t%s\n' "$TOTAL" "$SECURITY" "$LISTS"
    fi
    # Ubuntu leaves a flag file; elsewhere a newer installed kernel than the running one says it.
    NEWEST_KERNEL=$(ls -1 /boot/vmlinuz-* 2>/dev/null | sed 's|.*/vmlinuz-||' | sort -V | tail -1)
    REBOOT=0
    [ -e /var/run/reboot-required ] && REBOOT=1
    [ -n "$NEWEST_KERNEL" ] && [ "$NEWEST_KERNEL" != "$(uname -r)" ] && REBOOT=1
    printf 'reboot\t%s\t%s\n' "$REBOOT" "$NEWEST_KERNEL"
} > "$TMP"

chmod 644 "$TMP"
mv "$TMP" "$OUT"
trap - EXIT
