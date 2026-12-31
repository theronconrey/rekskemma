#!/bin/sh
# One backup of the rekskemma database, and the oldest ones cleared away.
#   INVENTORY_DSN            the database
#   REKSKEMMA_BACKUP_DIR     where backups go (default /var/lib/rekskemma/backups)
#   REKSKEMMA_BACKUP_KEEP    how many to keep (default 14)
set -eu
DSN="${INVENTORY_DSN:?INVENTORY_DSN is not set}"
DIR="${REKSKEMMA_BACKUP_DIR:-/var/lib/rekskemma/backups}"
KEEP="${REKSKEMMA_BACKUP_KEEP:-14}"
umask 077
mkdir -p "$DIR"
file="$DIR/rekskemma-$(date +%Y%m%d-%H%M%S).dump"
# Written under another name first, and read back, so a half-written or
# unreadable file is never left looking like a backup.
trap 'rm -f "$file.part"' EXIT
pg_dump --format=custom --no-owner --file "$file.part" "$DSN"
pg_restore --list "$file.part" >/dev/null
mv "$file.part" "$file"
ls -1t "$DIR"/rekskemma-*.dump 2>/dev/null | tail -n "+$((KEEP + 1))" | while read -r old; do rm -f "$old"; done
echo "$file"
