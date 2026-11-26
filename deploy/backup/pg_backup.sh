#!/bin/sh
# Nightly Postgres backup for the docker-compose stack. Run on the host from
# cron (see docs/deployment.md). Optional settings go in
# /etc/default/bondah-backup:
#   BACKUP_DIR=/var/backups/bondah   local copies
#   KEEP_DAYS=7                      local retention
#   BACKUP_REMOTE=r2:bondah-backups/db   rclone destination; unset = local only
#   REMOTE_KEEP_DAYS=30              off-site retention
#   BACKUP_PING_URL=https://hc-ping.com/<uuid>   pinged on success, /fail on failure
set -eu

[ -f /etc/default/bondah-backup ] && . /etc/default/bondah-backup

BACKUP_DIR="${BACKUP_DIR:-/var/backups/bondah}"
KEEP_DAYS="${KEEP_DAYS:-7}"
REMOTE_KEEP_DAYS="${REMOTE_KEEP_DAYS:-30}"
BACKUP_REMOTE="${BACKUP_REMOTE:-}"
BACKUP_PING_URL="${BACKUP_PING_URL:-}"

# The repo root holds docker-compose.yml; this script lives in deploy/backup/.
cd "$(dirname "$0")/../.."

ping() {
    [ -n "$BACKUP_PING_URL" ] && curl -fsS -m 10 --retry 3 "$BACKUP_PING_URL$1" >/dev/null 2>&1 || true
}
fail() {
    echo "backup failed: $1" >&2
    ping /fail
    exit 1
}

mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

name="bondah-$(date -u +%Y%m%dT%H%M%SZ).dump"
tmp="$BACKUP_DIR/.$name.partial"

# Custom format is compressed and lets pg_restore pick single tables.
# POSTGRES_USER/POSTGRES_DB are read inside the db container.
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc --no-owner' > "$tmp" \
    || { rm -f "$tmp"; fail "pg_dump"; }

# A dump that pg_restore can't list is useless; catch it now, not at restore time.
docker compose exec -T db pg_restore --list < "$tmp" > /dev/null \
    || { rm -f "$tmp"; fail "dump is not readable by pg_restore"; }

mv "$tmp" "$BACKUP_DIR/$name"
chmod 600 "$BACKUP_DIR/$name"
echo "wrote $BACKUP_DIR/$name ($(du -h "$BACKUP_DIR/$name" | cut -f1))"

if [ -n "$BACKUP_REMOTE" ]; then
    rclone copy "$BACKUP_DIR/$name" "$BACKUP_REMOTE" || fail "upload to $BACKUP_REMOTE"
    rclone delete "$BACKUP_REMOTE" --min-age "${REMOTE_KEEP_DAYS}d" || echo "warning: remote pruning failed" >&2
    echo "uploaded to $BACKUP_REMOTE"
fi

find "$BACKUP_DIR" -name 'bondah-*.dump' -mtime +"$KEEP_DAYS" -delete

ping ""
