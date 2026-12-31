#!/bin/sh
# Put a backup back. The database as it is now is not destroyed: it is kept under
# another name, so a restore can itself be undone.
#   restore.sh FILE
set -eu
umask 077
DSN="${INVENTORY_DSN:?INVENTORY_DSN is not set}"
SKIP="${REKSKEMMA_SKIP_SYSTEM:-0}"
file="${1:-}"
die() { printf 'Nothing was changed. %s\n' "$*" >&2; exit 1; }
admin() { if [ "$SKIP" = 1 ]; then "$@"; else runuser -u postgres -- "$@"; fi; }
sql() { admin env PGOPTIONS="-c client_min_messages=warning" psql -X -q -tA -v ON_ERROR_STOP=1 -d postgres -c "$1"; }

[ -n "$file" ] || die "Say which backup: restore FILE"
[ -f "$file" ] || die "$file is not a file."
case "$DSN" in
    dbname=*" "*|*=*=*) die "This works with the database the installer made. For another, use pg_restore yourself." ;;
    dbname=*) db="${DSN#dbname=}" ;;
    *) die "This works with the database the installer made. For another, use pg_restore yourself." ;;
esac
case "$db" in *[!a-z0-9_]*|"") die "The database name $db is not one this can handle." ;; esac
[ "$SKIP" = 1 ] || [ "$(id -u)" = 0 ] || die "Run it as root."
# A copy the database's own account can read, and nobody else: it holds the
# whole database, password hashes included.
# Written first and handed over second: where fs.protected_regular is on, as on
# Fedora, not even root may write to another account's file in /tmp.
work="$(mktemp)"; trap 'rm -f "$work" "$work.err"' EXIT
chmod 600 "$work"
cat "$file" > "$work" || die "The backup could not be copied to $work."
[ "$SKIP" = 1 ] || chown postgres "$work" || die "The copy of the backup could not be handed to the database's account."
admin pg_restore --list "$work" >/dev/null 2>&1 || die "$file is not a rekskemma backup that can be read."
owner="$(sql "SELECT pg_get_userbyid(datdba) FROM pg_database WHERE datname = '$db'")"
[ -n "$owner" ] || die "There is no database called $db."
stamp="$(date +%Y%m%d_%H%M%S)"
new="${db}_restoring"; old="${db}_before_$stamp"

# 1. Build the backup beside the live database. Nothing is touched if this fails.
sql "DROP DATABASE IF EXISTS $new"
admin createdb --owner "$owner" "$new"
if ! admin pg_restore --no-owner --role "$owner" --exit-on-error --dbname "$new" "$work" >/dev/null 2>"$work.err"; then
    msg="$(head -n 3 "$work.err")"; rm -f "$work.err"
    sql "DROP DATABASE IF EXISTS $new"
    die "The backup could not be read into a database: $msg"
fi
rm -f "$work.err"
[ "$(admin psql -X -q -tA -d "$new" -c "SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tablename = 'movements'")" = 1 ] || {
    sql "DROP DATABASE IF EXISTS $new"; die "That backup does not hold rekskemma's tables."; }

# 2. Swap them. The app is stopped for this, which takes a moment.
running=0
if [ "$SKIP" != 1 ] && systemctl is-active --quiet rekskemma; then running=1; systemctl stop rekskemma; fi
sql "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$db' AND pid <> pg_backend_pid()" >/dev/null
if ! sql "ALTER DATABASE $db RENAME TO $old"; then
    sql "DROP DATABASE IF EXISTS $new"
    [ "$running" = 0 ] || systemctl start rekskemma
    die "The live database is in use and could not be set aside."
fi
sql "ALTER DATABASE $new RENAME TO $db"
[ "$running" = 0 ] || systemctl start rekskemma

echo "Restored $file."
echo "The database as it was is kept as $old. Once you are sure, remove it with:"
echo "  sudo -u postgres dropdb $old"
echo "To undo this restore instead, stop rekskemma and rename that database back."
echo "If the backup came from an older rekskemma, run the installer again: it brings"
echo "the database up to date."
