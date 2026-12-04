#!/bin/sh
# Put a backup back (scripts/deploy/backup.sh made it). REPLACES today's database and storage.
#
#   sh scripts/deploy/restore.sh scripts/deploy/backups/2026-12-04-0300
#
# The .env file must be the one the backup was made with (its PII keys read the phone numbers).
set -eu
backup=$(cd "${1:?which backup folder?}" && pwd)
cd "$(dirname "$0")"
compose="docker compose -f compose.yml"
[ -f "$backup/db.dump" ] && [ -f "$backup/storage.tgz" ] || { echo "Not a backup folder: $backup"; exit 1; }

printf 'This replaces the database and all photos with the backup from %s. Type YES: ' "$backup"
read -r answer
[ "$answer" = "YES" ] || { echo "Nothing changed."; exit 1; }

echo "Stopping the site..."
$compose stop caddy web worker

echo "Database..."
$compose exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --clean --if-exists --no-owner' < "$backup/db.dump"

echo "Photos and videos..."
$compose stop storage
docker run --rm -v tolet-server_storage-data:/data -v "$backup":/backup:ro alpine:3.22 \
    sh -c 'rm -rf /data/* /data/.[!.]* 2>/dev/null; tar xzf /backup/storage.tgz -C /data'

echo "Starting the site..."
$compose up -d --wait
echo "Done."
