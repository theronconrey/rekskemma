#!/bin/sh
# run.sh file.sql : fresh database, run, print trimmed output
cd "$(dirname "$0")"; ./pg.sh start 2>&1 | tail -1 | grep -v SCHEMA_OK
psql -h /tmp/pgtest -p 54329 -U postgres -X -q -f "$1" 2>&1 | grep -v "^$\|CONTEXT\|PL/pgSQL\|SQL function\|SQL statement\|row)\|rows)\|^-*+[-+]*$\|^-*$\|DETAIL\|^LINE\|^ *^\|^HINT" | grep -v "^ *\(install_asset\|asset_to_cart\|receive_asset\|sanitize_asset\|dispose_asset\|claim_cart\|stage_cart\|pick_to_cart\|close_cart\|use_from_cart\|asset_to_bin\|set_asset_condition\|send_asset_out\|return_asset\)\( *|.*\)\? *$" | grep -v "^ *|\? *\(| *\)*$" | sed 's/psql:[a-z_]*.sql:[0-9]*: //' | cut -c1-175
