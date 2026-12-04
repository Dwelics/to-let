#!/bin/sh
# Back up To-Let on this server: the database and the photos/videos, into
# scripts/deploy/backups/<date-time>/ (ADR-0010 D-58). Safe while the site runs.
#
#   sh scripts/deploy/backup.sh
#
# Copy the backups folder off the server regularly, AND keep a copy of scripts/deploy/.env
# somewhere safe and separate: without its PII keys the phone numbers in a backup can't be read.
set -eu
cd "$(dirname "$0")"
compose="docker compose -f compose.yml"
stamp=$(date +%Y-%m-%d-%H%M)
dir="backups/$stamp"
mkdir -p "$dir"
chmod 700 backups "$dir"

echo "Database..."
$compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom' > "$dir/db.dump"

echo "Photos and videos..."
docker run --rm -v tolet-server_storage-data:/data:ro -v "$PWD/$dir":/backup alpine:3.22 \
    tar czf /backup/storage.tgz -C /data .

echo "Done: scripts/deploy/$dir ($(du -sh "$dir" | cut -f1))."
