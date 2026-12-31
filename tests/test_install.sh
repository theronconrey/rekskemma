#!/bin/sh
# Runs install.sh against the throwaway database with the system steps skipped:
# it checks the parts that can be checked without root, dnf or systemd.
#     ./pg.sh start && ./test_install.sh
set -eu
cd "$(dirname "$0")"
P="psql -h /tmp/pgtest -p 54329 -U postgres -X -q"
DSN="host=/tmp/pgtest port=54329 dbname=rk_install user=postgres"
$P -c "DROP DATABASE IF EXISTS rk_install" -c "CREATE DATABASE rk_install" 2>/dev/null
rm -rf /tmp/rk-install /tmp/rk-install.env /tmp/rk-install-tls /tmp/rk-own
export REKSKEMMA_TLS_DIR=/tmp/rk-install-tls REKSKEMMA_BACKUP_DIR=/tmp/rk-backups
rm -rf /tmp/rk-backups
fails=0
check() { if [ "$2" = ok ]; then echo "PASS $1"; else echo "FAIL $1"; fails=$((fails + 1)); fi; }
run() { REKSKEMMA_SKIP_SYSTEM=1 REKSKEMMA_PREFIX=/tmp/rk-install REKSKEMMA_ENV_FILE=/tmp/rk-install.env \
        REKSKEMMA_DSN="$DSN" REKSKEMMA_SOURCE="$1" sh; }

out=$(run "$(cd .. && pwd)" < ../install.sh 2>&1) && r=ok || r=no
check "piped into sh, it installs from a directory" $r
[ -f /tmp/rk-install/app/app.py ] && [ -x /tmp/rk-install/venv/bin/gunicorn ] && r=ok || r=no
check "the code and the Python packages are in place" $r
V=$(cat ../VERSION)
echo "$out" | grep -q "this is rekskemma $V" && [ "$(cat /tmp/rk-install/VERSION)" = "$V" ] && [ -s /tmp/rk-install/CHANGELOG.md ] && r=ok || r=no
check "it says which release it is, and leaves the number and the notes beside the code" $r
[ "$($P -d rk_install -tAc "SELECT count(*) FROM settings")" -ge 1 ] && r=ok || r=no
check "the schema is loaded" $r
/tmp/rk-install/fleet-load check ../docs/fleet-load/example 2>&1 | grep -q "Refused: 0" && r=ok || r=no
check "the fleet-load command is in place and checks the example" $r
[ "$(stat -c %a /tmp/rk-install.env)" = 640 ] && grep -q '^INVENTORY_SECRET_KEY=[0-9a-f]\{64\}$' /tmp/rk-install.env && r=ok || r=no
check "the settings file has a generated secret and is not world-readable" $r
secret=$(grep SECRET /tmp/rk-install.env)
out=$(run "$(cd .. && pwd)" < ../install.sh 2>&1) && echo "$out" | grep -q "what is in them is kept" && r=ok || r=no
check "run again, it keeps the database" $r
[ "$(grep SECRET /tmp/rk-install.env)" = "$secret" ] && r=ok || r=no
check "and keeps the settings" $r
out=$(REKSKEMMA_BIND=0.0.0.0 REKSKEMMA_PORT=8080 run "$(cd .. && pwd)" < ../install.sh 2>&1) \
    && grep -q '^REKSKEMMA_BIND=0.0.0.0$' /tmp/rk-install.env && grep -q '^REKSKEMMA_PORT=8080$' /tmp/rk-install.env \
    && [ "$(grep SECRET /tmp/rk-install.env)" = "$secret" ] && [ "$(stat -c %a /tmp/rk-install.env)" = 640 ] && r=ok || r=no
check "asked to listen elsewhere, it changes only that in the settings" $r
out=$(run "$(cd .. && pwd)" < ../install.sh 2>&1) \
    && grep -q '^REKSKEMMA_BIND=0.0.0.0$' /tmp/rk-install.env && [ "$(grep -c '^REKSKEMMA_BIND=' /tmp/rk-install.env)" = 1 ] \
    && echo "$out" | grep -q -- "--config gunicorn.conf.py" && r=ok || r=no
check "an update with nothing given keeps where it listens" $r
rm -rf /tmp/rk-install
out=$(REKSKEMMA_SKIP_SYSTEM=1 REKSKEMMA_PREFIX=/tmp/rk-install REKSKEMMA_ENV_FILE=/tmp/rk-install.env REKSKEMMA_DSN="$DSN" sh ../install.sh 2>&1) \
    && echo "$out" | grep -q "from the directory" && [ -f /tmp/rk-install/app/app.py ] && r=ok || r=no
check "run from a checkout with no source given, it uses that checkout" $r
grep -q '^INVENTORY_SETUP_CODE=[A-Z2-9]\{4\}-[A-Z2-9]\{4\}-[A-Z2-9]\{4\}$' /tmp/rk-install.env && echo "$out" | grep -q "Setup code:" && r=ok || r=no
check "with no accounts yet, it writes and prints a setup code" $r
code=$(grep '^INVENTORY_SETUP_CODE=' /tmp/rk-install.env)
out=$(run "$(cd .. && pwd)" < ../install.sh 2>&1) && [ "$(grep '^INVENTORY_SETUP_CODE=' /tmp/rk-install.env)" = "$code" ] && [ "$(grep -c '^INVENTORY_SETUP_CODE=' /tmp/rk-install.env)" = 1 ] && r=ok || r=no
check "and keeps the same code on the next run" $r
$P -d rk_install -c "INSERT INTO accounts (name, password_hash, created_by) VALUES ('ada', 'x', 'ada')"
out=$(run "$(cd .. && pwd)" < ../install.sh 2>&1) && ! echo "$out" | grep -q "Setup code:" && r=ok || r=no
check "once someone has an account, the code is no longer printed" $r

# An older database is brought up to date, and ends up the same as a new one.
if [ -s old-schemas/version-0.sql ]; then
    $P -c "DROP DATABASE IF EXISTS rk_old" -c "CREATE DATABASE rk_old" 2>/dev/null
    $P -d rk_old -v ON_ERROR_STOP=1 -f old-schemas/version-0.sql >/dev/null
    $P -d rk_old -c "INSERT INTO locations (kind, name) VALUES ('room', 'Kept room')"
    rm -rf /tmp/rk-old /tmp/rk-old.env
    out=$(REKSKEMMA_SKIP_SYSTEM=1 REKSKEMMA_PREFIX=/tmp/rk-old REKSKEMMA_ENV_FILE=/tmp/rk-old.env \
          REKSKEMMA_DSN="host=/tmp/pgtest port=54329 dbname=rk_old user=postgres" sh ../install.sh 2>&1) \
        && echo "$out" | grep -q "updated the database: 001_" && echo "$out" | grep -q "updated the database: 002_" && r=ok || r=no
    check "an older database is brought up to date, one step at a time" $r
    [ "$($P -d rk_old -tAc "SELECT max(version) FROM schema_version")" = "$($P -d rk_install -tAc "SELECT max(version) FROM schema_version")" ] \
        && [ "$($P -d rk_old -tAc "SELECT name FROM locations")" = "Kept room" ] && r=ok || r=no
    check "to the same version as a new one, with what was in it kept" $r
    D="pg_dump -h /tmp/pgtest -p 54329 -U postgres --schema-only --no-owner"
    $D rk_old | grep -v '^--\|^$\|^\\' > /tmp/rk-old.schema; $D rk_install | grep -v '^--\|^$\|^\\' > /tmp/rk-new.schema
    cmp -s /tmp/rk-old.schema /tmp/rk-new.schema && r=ok || r=no
    check "and its structure is identical to a new database's" $r
    out=$(REKSKEMMA_SKIP_SYSTEM=1 REKSKEMMA_PREFIX=/tmp/rk-old REKSKEMMA_ENV_FILE=/tmp/rk-old.env \
          REKSKEMMA_DSN="host=/tmp/pgtest port=54329 dbname=rk_old user=postgres" sh ../install.sh 2>&1) \
        && echo "$out" | grep -q "already up to date" && r=ok || r=no
    check "run again, there is nothing left to update" $r
    $P -c "DROP DATABASE IF EXISTS rk_old" 2>/dev/null; rm -rf /tmp/rk-old /tmp/rk-old.env /tmp/rk-old.schema /tmp/rk-new.schema
else
    echo "SKIP the upgrade checks need tests/old-schemas/version-0.sql"
fi

# --- HTTPS ---------------------------------------------------------------
E=/tmp/rk-install.env; T=/tmp/rk-install-tls; HERE_SRC="$(cd .. && pwd)"
fp() { openssl x509 -in $T/cert.pem -noout -fingerprint -sha256; }
grep -q '^REKSKEMMA_TLS=auto$' $E && grep -q "^REKSKEMMA_CERTFILE=$T/cert.pem$" $E && [ -s $T/key.pem ] \
    && [ "$(stat -c %a $T/key.pem)" = 640 ] && [ "$(grep -c '^REKSKEMMA_CERTFILE=' $E)" = 1 ] && r=ok || r=no
check "listening on the network, it makes a certificate and switches HTTPS on" $r
openssl x509 -in $T/cert.pem -noout -ext subjectAltName | grep -q "IP Address:127.0.0.1" \
    && openssl x509 -in $T/cert.pem -noout -ext subjectAltName | grep -q "DNS:$(hostname)" && r=ok || r=no
check "the certificate names this machine" $r
out=$(run "$HERE_SRC" < ../install.sh 2>&1) && echo "$out" | grep -q "Open  https://" && echo "$out" | grep -q "$(fp | sed 's/.*=//')" && r=ok || r=no
check "it says the address is https and prints the fingerprint to compare" $r
(cd /tmp/rk-install/app && env $(grep -v '^#' $E | xargs) REKSKEMMA_BIND=127.0.0.1 REKSKEMMA_PORT=18443 INVENTORY_DSN="$DSN" \
    /tmp/rk-install/venv/bin/gunicorn --config gunicorn.conf.py app:app >/tmp/rk-gunicorn.log 2>&1 &) ; n=0
until curl -fsS --cacert $T/cert.pem -o /dev/null https://127.0.0.1:18443/login 2>/dev/null; do n=$((n+1)); [ $n -lt 30 ] || break; sleep 0.5; done
[ "$(curl -s --cacert $T/cert.pem -o /dev/null -w '%{http_code}' https://127.0.0.1:18443/login)" = 200 ] && r=ok || r=no
check "started as installed, it answers over HTTPS and the certificate checks out" $r
curl -s -o /dev/null --max-time 5 http://127.0.0.1:18443/login && r=no || r=ok
[ "$(curl -s --max-time 5 -o /dev/null -w '%{http_code}' http://127.0.0.1:18443/login)" = 200 ] && r=no
check "the same port no longer serves plain HTTP" $r
curl -s --cacert $T/cert.pem -D - -o /dev/null https://127.0.0.1:18443/login | grep -i '^set-cookie: __Host-rekskemma=' | grep -qi 'secure' && r=ok || r=no
check "the session cookie is marked secure, under a name plain HTTP does not use" $r
took=$(python3 - <<'PY'
import socket, subprocess, time
idle = [socket.create_connection(("127.0.0.1", 18443)) for _ in range(6)]     # opened, nothing sent
time.sleep(1)
t = time.time()
code = subprocess.run(["curl", "-s", "--max-time", "20", "--cacert", "/tmp/rk-install-tls/cert.pem", "-o", "/dev/null",
                       "-w", "%{http_code}", "https://127.0.0.1:18443/login"], capture_output=True, text=True).stdout
print(code, int(time.time() - t))
PY
)
[ "$took" = "200 0" ] || [ "$took" = "200 1" ] && r=ok || r=no
check "connections left open and silent do not hold up a request" $r
pkill -f "rk-install/venv/bin/gunicorn" 2>/dev/null || true
before=$(fp)
out=$(run "$HERE_SRC" < ../install.sh 2>&1) && [ "$(fp)" = "$before" ] && echo "$out" | grep -q "keeping the certificate" && r=ok || r=no
check "run again, it keeps the certificate" $r
out=$(REKSKEMMA_TLS_RENEW=1 REKSKEMMA_TLS_DAYS=10 run "$HERE_SRC" < ../install.sh 2>&1); short=$(fp)
out=$(run "$HERE_SRC" < ../install.sh 2>&1) && [ "$(fp)" != "$short" ] && [ "$short" != "$before" ] \
    && openssl x509 -in $T/cert.pem -noout -checkend 2592000 >/dev/null && r=ok || r=no
check "a certificate within 30 days of expiring is made again" $r
before=$(fp)
out=$(REKSKEMMA_HOSTNAME=inventory.example.test run "$HERE_SRC" < ../install.sh 2>&1) && [ "$(fp)" != "$before" ] \
    && echo "$out" | grep -q "name or address changed" && openssl x509 -in $T/cert.pem -noout -ext subjectAltName | grep -q "inventory.example.test" && r=ok || r=no
check "when the machine's name changes, a new certificate is made and it says so" $r
before=$(fp)
out=$(REKSKEMMA_HOSTNAME=inventory.example.test run "$HERE_SRC" < ../install.sh 2>&1) && [ "$(fp)" = "$before" ] && r=ok || r=no
check "and kept while the name stays the same" $r
rm -f $T/names; before=$(fp)
out=$(REKSKEMMA_HOSTNAME=inventory.example.test run "$HERE_SRC" < ../install.sh 2>&1) && [ "$(fp)" = "$before" ] && [ -s $T/names ] && r=ok || r=no
check "a certificate made by an earlier version is kept, not replaced" $r
# An address that has gone, and IPv6 addresses coming or going, are no reason for a new one.
sed -i -e 's/,IP:[0-9a-fA-F:]*:[0-9a-fA-F:]*//g' -e 's/$/,IP:192.0.2.77,IP:2001:db8::77/' $T/names; before=$(fp)
out=$(REKSKEMMA_HOSTNAME=inventory.example.test run "$HERE_SRC" < ../install.sh 2>&1) && [ "$(fp)" = "$before" ] \
    && echo "$out" | grep -q "keeping the certificate" && r=ok || r=no
check "an address that has gone, or an IPv6 address that changed, does not replace the certificate" $r
echo "$out" | grep -q "sudo REKSKEMMA_TLS_RENEW=1 sh install.sh" && ! echo "$out" | grep "sh install.sh" | grep -v "sudo " | grep -q . \
    && echo "$out" | grep -q "sudo /tmp/rk-install/restore FILE" && r=ok || r=no
check "every command it suggests begins with sudo" $r
out=$(REKSKEMMA_BIND=127.0.0.1 run "$HERE_SRC" < ../install.sh 2>&1) && ! grep -q '^REKSKEMMA_CERTFILE=' $E \
    && grep -q '^REKSKEMMA_TLS=auto$' $E && echo "$out" | grep -q "http://127.0.0.1:8080/" && r=ok || r=no
check "listening on this machine only, it stays plain HTTP" $r
out=$(REKSKEMMA_BIND=0.0.0.0 run "$HERE_SRC" < ../install.sh 2>&1) && grep -q '^REKSKEMMA_CERTFILE=' $E && r=ok || r=no
check "opened to the network again, HTTPS comes back by itself" $r
out=$(REKSKEMMA_TLS=off run "$HERE_SRC" < ../install.sh 2>&1) && ! grep -q '^REKSKEMMA_CERTFILE=' $E && grep -q '^REKSKEMMA_TLS=off$' $E \
    && echo "$out" | grep -q "passwords cross the" && r=ok || r=no
check "HTTPS can be switched off, with a warning" $r
out=$(run "$HERE_SRC" < ../install.sh 2>&1) && grep -q '^REKSKEMMA_TLS=off$' $E && r=ok || r=no
check "and that choice is kept on the next run" $r
mkdir -p /tmp/rk-own
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 30 -subj /CN=inv.example.test \
    -keyout /tmp/rk-own/key.pem -out /tmp/rk-own/cert.pem >/dev/null 2>&1
openssl ecparam -name prime256v1 -genkey -noout -out /tmp/rk-own/other.pem 2>/dev/null
out=$(REKSKEMMA_CERT=/tmp/rk-own/cert.pem REKSKEMMA_KEY=/tmp/rk-own/other.pem run "$HERE_SRC" < ../install.sh 2>&1) && r=no \
    || { echo "$out" | grep -q "does not belong" && grep -q '^REKSKEMMA_TLS=off$' $E && r=ok || r=no; }
check "a key that does not belong to the certificate is refused, and nothing changes" $r
out=$(REKSKEMMA_CERT=/tmp/rk-own/cert.pem REKSKEMMA_KEY=/tmp/rk-own/key.pem run "$HERE_SRC" < ../install.sh 2>&1) \
    && grep -q '^REKSKEMMA_TLS=own$' $E && cmp -s /tmp/rk-own/cert.pem $T/cert.pem && [ "$(stat -c %a $T/key.pem)" = 640 ] && r=ok || r=no
check "given a certificate and its key, it uses them" $r
out=$(run "$HERE_SRC" < ../install.sh 2>&1) && cmp -s /tmp/rk-own/cert.pem $T/cert.pem && echo "$out" | grep -q "keeping your certificate" && r=ok || r=no
check "and keeps them on the next run" $r
out=$(REKSKEMMA_TLS=sometimes run "$HERE_SRC" < ../install.sh 2>&1) && r=no || { echo "$out" | grep -q "must be auto, self, own or off" && r=ok || r=no; }
check "a setting it does not know is refused" $r
[ "$(grep SECRET $E)" = "$(grep SECRET $E | head -1)" ] && [ "$(grep -c '^INVENTORY_SECRET_KEY=' $E)" = 1 ] && [ "$(stat -c %a $E)" = 640 ] && r=ok || r=no
check "through all of that the rest of the settings file is untouched" $r

# --- getting back in, backups and restores ---------------------------------
I=/tmp/rk-install; PY=$I/venv/bin/python
$I/recover --list | grep -q "^  ada$" && r=ok || r=no
check "the recover command lists the accounts" $r
epoch=$($P -d rk_install -tAc "SELECT session_epoch FROM accounts WHERE name = 'ada'")
$P -d rk_install -c "UPDATE accounts SET active = false, failed_logins = 5, locked_until = now() + interval '5 minutes' WHERE name = 'ada'"
out=$($I/recover ADA) && temp=$(echo "$out" | sed -n 's/^Temporary password:  //p') && [ ${#temp} -ge 15 ] && r=ok || r=no
check "it gives an account a temporary password" $r
hash=$($P -d rk_install -tAc "SELECT password_hash FROM accounts WHERE name = 'ada'")
$PY -c "import sys; from werkzeug.security import check_password_hash as c; sys.exit(0 if c(sys.argv[1], sys.argv[2]) else 1)" "$hash" "$temp" && r=ok || r=no
check "which is the one that now signs in, and is stored only as a hash" $r
[ "$($P -d rk_install -tAc "SELECT active AND locked_until IS NULL AND failed_logins = 0 AND session_epoch > $epoch FROM accounts WHERE name = 'ada'")" = t ] && r=ok || r=no
check "the account is switched on, unlocked, and signed out everywhere" $r
$P -d rk_install -tAc "SELECT actor || ' ' || note FROM movements WHERE kind = 'account_changed' ORDER BY id DESC LIMIT 1" \
    | grep -q "server console ada: password reset, switched on, from the server" && r=ok || r=no
check "and the log says it was done from the server" $r
$P -d rk_install -tAc "SELECT note FROM movements" | grep -q "$temp" && r=no || r=ok
check "the password itself is not in the log" $r
out=$($I/recover ada --admin) && echo "$out" | grep -q "made an administrator" && $I/recover --list | grep -q "ada, administrator" && r=ok || r=no
check "asked to, it also makes the account an administrator" $r
out=$($I/recover nobody 2>&1) && r=no || { echo "$out" | grep -q "no account called nobody" && r=ok || r=no; }
check "an account that does not exist is refused" $r

first=$($I/backup) && [ -s "$first" ] && [ "$(stat -c %a "$first")" = 600 ] && pg_restore --list "$first" | grep -q "TABLE DATA public movements" && r=ok || r=no
check "the backup command writes a backup only its owner can read" $r
sleep 1; REKSKEMMA_BACKUP_KEEP=2 $I/backup >/dev/null; sleep 1; last=$(REKSKEMMA_BACKUP_KEEP=2 $I/backup)
[ "$(ls /tmp/rk-backups | wc -l)" = 2 ] && [ ! -e "$first" ] && [ -s "$last" ] && ! ls /tmp/rk-backups | grep -q part && r=ok || r=no
check "it keeps the newest and clears the oldest" $r
out=$($I/restore "$last" 2>&1) && r=no || { echo "$out" | grep -q "Nothing was changed" && r=ok || r=no; }
check "restore refuses a database it did not set up" $r
R() { INVENTORY_DSN=dbname=rk_install PGHOST=/tmp/pgtest PGPORT=54329 PGUSER=postgres REKSKEMMA_SKIP_SYSTEM=1 sh ../app/restore.sh "$@"; }
$P -d rk_install -c "INSERT INTO locations (kind, name) VALUES ('room', 'Made after the backup')"
out=$(R "$last" 2>&1) && ! echo "$out" | grep -q NOTICE && [ "$($P -d rk_install -tAc "SELECT count(*) FROM locations WHERE name = 'Made after the backup'")" = 0 ] \
    && [ "$($P -d rk_install -tAc "SELECT count(*) FROM accounts WHERE name = 'ada'")" = 1 ] && r=ok || r=no
check "a restore puts the database back as it was at the backup" $r
kept=$(echo "$out" | sed -n 's/^The database as it was is kept as \(.*\)\. Once.*/\1/p')
[ -n "$kept" ] && [ "$($P -d "$kept" -tAc "SELECT count(*) FROM locations WHERE name = 'Made after the backup'")" = 1 ] && r=ok || r=no
check "and keeps the database as it was, under another name" $r
[ "$($P -d rk_install -tAc "SELECT count(*) FROM pg_matviews WHERE matviewname = 'drift_flows'")" = 1 ] \
    && $P -d rk_install -tAc "SELECT take_snapshot()" >/dev/null && r=ok || r=no
check "the restored database works" $r
# The way it runs on a server: as root, with the copy handed to the database's account. Where
# fs.protected_regular is on, as on Fedora, root may not write to another account's file in /tmp,
# so the copy has to be written before it is handed over. Round 4 found this on a real machine.
if [ "$(id -u)" = 0 ] && command -v runuser >/dev/null 2>&1; then
    was=$(sysctl -n fs.protected_regular 2>/dev/null || echo ""); strict=off
    sysctl -qw fs.protected_regular=1 2>/dev/null && strict=on; sleep 1      # the database set aside is named to the second
    out=$(INVENTORY_DSN=dbname=rk_install PGHOST=/tmp/pgtest PGPORT=54329 PGUSER=postgres sh ../app/restore.sh "$last" 2>&1) \
        && echo "$out" | grep -q "^Restored" && ! ls /tmp/tmp.* >/dev/null 2>&1 && r=ok || r=no
    [ -z "$was" ] || sysctl -qw fs.protected_regular="$was" 2>/dev/null || true
    check "run as root with the copy handed to the database's account, a restore works (protected files $strict)" $r
else
    echo "SKIP the restore as root: this needs root and runuser"
fi
echo "not a backup" > /tmp/rk-backups/junk.dump
n=$($P -tAc "SELECT count(*) FROM pg_database WHERE datname LIKE 'rk_install%'")
out=$(R /tmp/rk-backups/junk.dump 2>&1) && r=no || { echo "$out" | grep -q "Nothing was changed" \
    && [ "$($P -tAc "SELECT count(*) FROM pg_database WHERE datname LIKE 'rk_install%'")" = "$n" ] && r=ok || r=no; }
check "a file that is not a backup is refused and nothing changes" $r
out=$(R 2>&1) && r=no || { echo "$out" | grep -q "Say which backup" && r=ok || r=no; }
check "restore with no file says what it needs" $r
$P -c "DROP DATABASE IF EXISTS $kept" 2>/dev/null

out=$(run /etc/hostname < ../install.sh 2>&1) && r=no || { echo "$out" | grep -q "not a .tar.gz" && r=ok || r=no; }
check "a source that is not rekskemma is refused" $r
out=$(head -c 6000 ../install.sh | REKSKEMMA_SKIP_SYSTEM=1 REKSKEMMA_PREFIX=/tmp/rk-cut sh 2>&1) || true
[ ! -e /tmp/rk-cut ] && r=ok || r=no
check "a download cut off half-way runs nothing" $r
# --- named releases ----------------------------------------------------------
# A copy of this code numbered as a release: between releases the code here ends in -dev.
REL=/tmp/rk-rel; rm -rf $REL; mkdir -p $REL; (cd .. && tar cf - --exclude=.git .) | tar xf - -C $REL; echo 7.7.7 > $REL/VERSION
out=$(REKSKEMMA_VERSION=7.7.7 run "$REL" < ../install.sh 2>&1) && echo "$out" | grep -q "this is rekskemma 7.7.7" && r=ok || r=no
check "asked for the release this code is, it installs" $r
out=$(REKSKEMMA_VERSION=v7.7.7 run "$REL" < ../install.sh 2>&1) && r=ok || r=no
check "the number may be given with a v in front" $r
out=$(REKSKEMMA_VERSION=9.9.9 run "$REL" < ../install.sh 2>&1) && r=no || { echo "$out" | grep -q "release 9.9.9 was asked for, but this code says it is 7.7.7" && r=ok || r=no; }
[ "$(cat /tmp/rk-install/VERSION)" = 7.7.7 ] || r=no
check "asked for another release than the code is, it stops and installs nothing" $r
out=$(REKSKEMMA_VERSION=0.2.0 REKSKEMMA_SKIP_SYSTEM=1 REKSKEMMA_PREFIX=/tmp/rk-install REKSKEMMA_ENV_FILE=/tmp/rk-install.env REKSKEMMA_DSN="$DSN" \
      REKSKEMMA_SOURCE="$(echo 0.2.0-dev > $REL/VERSION; echo $REL)" sh < ../install.sh 2>&1) && r=no \
    || { echo "$out" | grep -q "release 0.2.0 was asked for, but this code says it is 0.2.0-dev" && r=ok || r=no; }
check "code between releases is not the release whose number it is working towards" $r
rm -rf $REL
for bad in 'main' '1.2' '1..2' '0.1.0/../../x' '0.1.0;id' '0.2.0-dev'; do
    out=$(REKSKEMMA_VERSION="$bad" run "$HERE_SRC" < ../install.sh 2>&1) && r=no || { echo "$out" | grep -q "REKSKEMMA_VERSION is a release number" && r=ok || r=no; }
    check "a release number that is not one is refused: $bad" $r
done
# Which source is chosen, with none given: the top of the installer, run by itself from a copy.
pick() { rm -rf /tmp/rk-pick; mkdir -p /tmp/rk-pick/app /tmp/rk-pick/schema; : > /tmp/rk-pick/app/app.py; : > /tmp/rk-pick/schema/inventory_schema.sql
         [ -z "$2" ] || echo "$2" > /tmp/rk-pick/VERSION
         { sed -n '/^SOURCE=/,/^PREFIX=/p' ../install.sh | sed '$d'; echo 'echo "$SOURCE"'; } > /tmp/rk-pick/install.sh
         env -u REKSKEMMA_SOURCE REKSKEMMA_VERSION="$1" sh /tmp/rk-pick/install.sh 2>&1; }
[ "$(pick 0.1.0 0.1.0)" = /tmp/rk-pick ] && [ "$(pick v0.1.0 0.1.0)" = /tmp/rk-pick ] && r=ok || r=no
check "asked for the release the code beside it already is, it uses that code and downloads nothing" $r
[ "$(pick 9.9.9 0.1.0)" = "https://github.com/theronconrey/rekskemma/archive/refs/tags/v9.9.9.tar.gz" ] \
    && [ "$(pick 0.1.0 '')" = "https://github.com/theronconrey/rekskemma/archive/refs/tags/v0.1.0.tar.gz" ] && r=ok || r=no
check "asked for another release, or beside code with no number, it downloads the release by its tag" $r
[ "$(pick '' 0.1.0)" = /tmp/rk-pick ] && r=ok || r=no
check "asked for no release, it uses the code beside it" $r
rm -rf /tmp/rk-pick
grep -q 'release \$WANTED could not be downloaded' ../install.sh && ! grep -q 'For a named release' ../install.sh && r=ok || r=no
check "a release that cannot be downloaded is named in the refusal, and the closing lines promise no download" $r
echo 0.0.9 > /tmp/rk-install/VERSION
out=$(run "$HERE_SRC" < ../install.sh 2>&1) && echo "$out" | grep -q "this is rekskemma $V; 0.0.9 is installed now" && r=ok || r=no
check "over another release, it says which was there" $r
$P -c "DROP DATABASE IF EXISTS rk_install" 2>/dev/null
rm -rf /tmp/rk-install /tmp/rk-install.env /tmp/rk-install-tls /tmp/rk-own /tmp/rk-gunicorn.log /tmp/rk-backups
[ "$fails" = 0 ] && echo "ALL PASSED" || { echo "$fails failed"; exit 1; }
