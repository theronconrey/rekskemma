#!/bin/bash
# start|stop a throwaway PostgreSQL for tests, loaded with the schema
PGBIN=${PGBIN:-/usr/lib/postgresql/16/bin}; D=/tmp/pgtest
HERE=$(cd "$(dirname "$0")" && pwd)
case "$1" in
start)
  su postgres -c "$PGBIN/pg_ctl -D $D/data -m fast stop" >/dev/null 2>&1 || true
  rm -rf $D; mkdir -p $D; cp "$HERE/../schema/inventory_schema.sql" $D/; chown -R postgres $D
  su postgres -c "$PGBIN/initdb -D $D/data >/dev/null 2>&1 && $PGBIN/pg_ctl -D $D/data -o '-p 54329 -k $D -c listen_addresses=' -l $D/log -w start >/dev/null && psql -h $D -p 54329 -d postgres -v ON_ERROR_STOP=1 -q -f $D/inventory_schema.sql && echo SCHEMA_OK" ;;
stop) su postgres -c "$PGBIN/pg_ctl -D $D/data -m fast stop" >/dev/null ;;
esac
