#!/bin/sh
# rekskemma installer for RHEL, Fedora and their relatives.
#
#     curl -fsSL <where this file is published>/install.sh | sudo sh
#
# It installs PostgreSQL if needed, creates a service account and a database,
# puts rekskemma in /opt/rekskemma, and starts it under systemd. Run it again to
# update the code: it keeps your database and your settings.
#
# Read it before you run it. It is one file and it does only what is listed in
# main() at the bottom.
#
# Settings, as environment variables:
#   REKSKEMMA_SOURCE   where the code comes from: a URL to a .tar.gz, a .tar.gz
#                      file, or a directory holding a checkout. Default: the
#                      checkout this file is in, or the main branch when piped
#   REKSKEMMA_VERSION  a release to install, such as 0.1.0. It is downloaded by
#                      its tag. Without it you get the checkout this file is in,
#                      or the newest code on the main branch when piped
#   REKSKEMMA_BIND     address to listen on (default 127.0.0.1: this machine only)
#   REKSKEMMA_PORT     port to listen on (default 8000)
#                      Both are remembered in the settings file, so an update
#                      keeps them unless you give new ones
#   REKSKEMMA_PREFIX   where the code goes (default /opt/rekskemma)
#
# It listens on this machine only unless you say otherwise. The first visit is a
# setup page that makes the first account; it asks for a code this installer prints.

set -eu

SOURCE="${REKSKEMMA_SOURCE:-}"
# A release asked for by number. It is checked here, before anything is touched,
# because it becomes part of an address.
WANTED="${REKSKEMMA_VERSION:-}"; WANTED="${WANTED#v}"
case "$WANTED" in
    "") ;;
    *[!0-9.]*|.*|*.|*..*) printf '\nrekskemma install stopped: REKSKEMMA_VERSION is a release number such as 0.1.0, not "%s"\n' "$REKSKEMMA_VERSION" >&2; exit 1 ;;
    *.*.*) ;;
    *) printf '\nrekskemma install stopped: REKSKEMMA_VERSION is a release number such as 0.1.0, not "%s"\n' "$REKSKEMMA_VERSION" >&2; exit 1 ;;
esac
if [ -z "$SOURCE" ]; then
    # Run from a checkout (sh install.sh), the code beside this file is used.
    # Piped from curl there is no file, so the main branch is downloaded.
    # A release asked for by number is downloaded by its tag, unless the code
    # beside this file is already that release.
    here="$(cd "$(dirname "$0")" 2>/dev/null && pwd || true)"
    beside=""
    if [ -f "$0" ] && [ -f "$here/app/app.py" ] && [ -f "$here/schema/inventory_schema.sql" ]; then beside="$here"; fi
    if [ -z "$WANTED" ]; then
        SOURCE="${beside:-https://github.com/theronconrey/rekskemma/archive/refs/heads/main.tar.gz}"
    elif [ -n "$beside" ] && [ "$(head -n 1 "$beside/VERSION" 2>/dev/null | tr -cd '0-9A-Za-z.-')" = "$WANTED" ]; then
        SOURCE="$beside"
    else
        SOURCE="https://github.com/theronconrey/rekskemma/archive/refs/tags/v$WANTED.tar.gz"
    fi
fi
PREFIX="${REKSKEMMA_PREFIX:-/opt/rekskemma}"
ENV_FILE="${REKSKEMMA_ENV_FILE:-/etc/rekskemma.env}"
# The listen address and port are settings, kept in the settings file. Give them
# here to change them; leave them out and an update keeps what is already there.
kept() { [ -f "$ENV_FILE" ] && sed -n "s/^$1=//p" "$ENV_FILE" | tail -n 1 || true; }
BIND="${REKSKEMMA_BIND:-$(kept REKSKEMMA_BIND)}"
PORT="${REKSKEMMA_PORT:-$(kept REKSKEMMA_PORT)}"
# An install from before these were settings has them only in its systemd unit.
old_unit="$(sed -n 's/.*--bind \([0-9a-f.:]*\):\([0-9][0-9]*\) .*/\1 \2/p' /etc/systemd/system/rekskemma.service 2>/dev/null | head -n 1 || true)"
if [ -n "$old_unit" ]; then
    BIND="${BIND:-${old_unit% *}}"
    PORT="${PORT:-${old_unit#* }}"
fi
BIND="${BIND:-127.0.0.1}"
PORT="${PORT:-8000}"
# HTTPS. REKSKEMMA_TLS is auto, self, own or off, and is kept like the address:
#   auto  HTTPS with a certificate made here whenever it listens beyond this
#         machine; plain HTTP when it listens on this machine only (the default)
#   self  always HTTPS, with a certificate made here
#   own   HTTPS with your certificate: give REKSKEMMA_CERT and REKSKEMMA_KEY
#   off   plain HTTP, for when something in front of it provides HTTPS
TLS="${REKSKEMMA_TLS:-}"
[ -z "${REKSKEMMA_CERT:-}${REKSKEMMA_KEY:-}" ] || TLS="${TLS:-own}"
TLS="${TLS:-$(kept REKSKEMMA_TLS)}"
TLS="${TLS:-auto}"
# Backups: one a night, the newest 14 kept. Give REKSKEMMA_BACKUP_DIR to put them
# somewhere else, ideally on another disk or machine; it is kept like the address.
BACKUP_DIR="${REKSKEMMA_BACKUP_DIR:-$(kept REKSKEMMA_BACKUP_DIR)}"
BACKUP_DIR="${BACKUP_DIR:-/var/lib/rekskemma/backups}"
TLS_DIR="${REKSKEMMA_TLS_DIR:-/etc/rekskemma-tls}"
CERT_FILE="$TLS_DIR/cert.pem"
KEY_FILE="$TLS_DIR/key.pem"
case "$BIND" in 127.*|::1|localhost) LOCAL_ONLY=1 ;; *) LOCAL_ONLY=0 ;; esac
case "$TLS" in
    auto) if [ "$LOCAL_ONLY" = 1 ]; then HTTPS=0; else HTTPS=1; fi ;;
    self|own) HTTPS=1 ;;
    off) HTTPS=0 ;;
    *) printf '\nrekskemma install stopped: REKSKEMMA_TLS must be auto, self, own or off, not %s\n' "$TLS" >&2; exit 1 ;;
esac
if [ "$HTTPS" = 1 ]; then SCHEME=https; else SCHEME=http; fi
SVC_USER=rekskemma          # the service account, and the database role of the same name
DB_NAME=rekskemma
# For trying the installer without touching the system: skips packages, the
# account, the database server and systemd. Needs REKSKEMMA_DSN for the schema.
SKIP_SYSTEM="${REKSKEMMA_SKIP_SYSTEM:-0}"
DSN="${REKSKEMMA_DSN:-dbname=$DB_NAME}"

say()  { printf '\n==> %s\n' "$*"; }
note() { printf '    %s\n' "$*"; }
die()  { printf '\nrekskemma install stopped: %s\n' "$*" >&2; exit 1; }
have() { command -v "$1" >/dev/null 2>&1; }
as_user() { u="$1"; shift; if [ "$SKIP_SYSTEM" = 1 ]; then "$@"; else runuser -u "$u" -- "$@"; fi; }

check_machine() {
    say "Checking this machine"
    [ "$SKIP_SYSTEM" = 1 ] && { note "system steps are being skipped"; return; }
    [ "$(id -u)" = 0 ] || die "run it as root, for example:  curl -fsSL <url>/install.sh | sudo sh"
    [ -r /etc/os-release ] || die "cannot tell which Linux this is (/etc/os-release is missing)"
    # shellcheck disable=SC1091
    . /etc/os-release
    case " ${ID:-} ${ID_LIKE:-} " in
        *" fedora "*|*" rhel "*|*" centos "*) note "${PRETTY_NAME:-$ID}" ;;
        *) die "this installer is for RHEL, Fedora and their relatives; this is ${PRETTY_NAME:-unknown}" ;;
    esac
    have dnf || die "dnf is not available"
    have systemctl || die "systemd is not available"
}

install_packages() {
    [ "$SKIP_SYSTEM" = 1 ] && return
    say "Installing PostgreSQL and Python"
    # rekskemma is tested on PostgreSQL 16, and has been installed on 18. Where the
    # distribution offers versions as modules (RHEL 9 defaults to 13), ask for 16
    # before anything is installed.
    if ! rpm -q postgresql-server >/dev/null 2>&1; then
        dnf -y -q module enable postgresql:16 >/dev/null 2>&1 || true
    fi
    dnf install -y -q postgresql-server python3 tar gzip openssl >/dev/null 2>&1 \
        || die "dnf could not install postgresql-server, python3 and openssl; run: dnf install postgresql-server python3 openssl"
    if [ ! -s /var/lib/pgsql/data/PG_VERSION ]; then
        note "creating the database cluster"
        postgresql-setup --initdb >/dev/null 2>&1 || die "the database cluster could not be created; run: postgresql-setup --initdb"
    fi
    systemctl enable --now postgresql >/dev/null 2>&1 || die "PostgreSQL would not start; see: journalctl -u postgresql"
    n=0
    until runuser -u postgres -- psql -tAc 'SELECT 1' >/dev/null 2>&1; do
        n=$((n + 1)); [ "$n" -lt 30 ] || die "PostgreSQL did not start; see: journalctl -u postgresql"
        sleep 1
    done
    pgv="$(runuser -u postgres -- psql -tAc 'SHOW server_version' 2>/dev/null || echo unknown)"
    note "PostgreSQL $pgv is running"
    case "$pgv" in
        16*|17*|18*) ;;
        *) note "NOTE: rekskemma is tested on PostgreSQL 16 and has been installed on 18. This is $pgv." ;;
    esac
}

create_account_and_database() {
    [ "$SKIP_SYSTEM" = 1 ] && return
    say "Creating the service account and the database"
    if id "$SVC_USER" >/dev/null 2>&1; then
        note "account $SVC_USER already exists"
    else
        useradd --system --home-dir "$PREFIX" --shell /sbin/nologin "$SVC_USER"
        note "created account $SVC_USER"
    fi
    if [ "$(runuser -u postgres -- psql -tAc "SELECT 1 FROM pg_roles WHERE rolname = '$SVC_USER'")" != 1 ]; then
        runuser -u postgres -- createuser "$SVC_USER"
    fi
    if [ "$(runuser -u postgres -- psql -tAc "SELECT 1 FROM pg_database WHERE datname = '$DB_NAME'")" = 1 ]; then
        note "database $DB_NAME already exists; it is kept as it is"
    else
        runuser -u postgres -- createdb --owner "$SVC_USER" "$DB_NAME"
        note "created database $DB_NAME"
    fi
}

# write_command NAME WHO PROGRAM...: a command in $PREFIX that runs PROGRAM as WHO
# with the database and backup settings from the settings file.
write_command() {
    cmd_name="$1"; cmd_who="$2"; shift 2
    # shellcheck disable=SC2016   # these lines are written out, to be expanded when the command runs
    {
        printf '#!/bin/sh\n'
        printf 'INVENTORY_DSN="$(sed -n '"'"'s/^INVENTORY_DSN=//p'"'"' "%s" 2>/dev/null | tail -n 1)"\n' "$ENV_FILE"
        printf 'REKSKEMMA_BACKUP_DIR="$(sed -n '"'"'s/^REKSKEMMA_BACKUP_DIR=//p'"'"' "%s" 2>/dev/null | tail -n 1)"\n' "$ENV_FILE"
        printf 'REKSKEMMA_BACKUP_DIR="${REKSKEMMA_BACKUP_DIR:-%s}"\n' "$BACKUP_DIR"
        printf '[ -n "$INVENTORY_DSN" ] || { echo "Run it with sudo: the settings in %s are readable by root only." >&2; exit 1; }\n' "$ENV_FILE"
        printf 'export INVENTORY_DSN REKSKEMMA_BACKUP_DIR\n'
        if [ "$SKIP_SYSTEM" = 1 ]; then
            printf 'export REKSKEMMA_SKIP_SYSTEM=1\nexec'
        elif [ "$cmd_who" = root ]; then
            printf 'exec'
        else
            printf 'exec runuser -u %s -- env INVENTORY_DSN="$INVENTORY_DSN" REKSKEMMA_BACKUP_DIR="$REKSKEMMA_BACKUP_DIR"' "$cmd_who"
        fi
        for word in "$@"; do printf ' "%s"' "$word"; done
        printf ' "$@"\n'
    } > "$PREFIX/$cmd_name"
    chmod 755 "$PREFIX/$cmd_name"
}

fetch_code() {
    say "Getting rekskemma"
    WORK="$(mktemp -d)"
    trap 'rm -rf "$WORK"' EXIT
    if [ -d "$SOURCE" ]; then
        note "from the directory $SOURCE"
        SRC="$SOURCE"
    else
        if [ -f "$SOURCE" ]; then
            note "from the file $SOURCE"
            cp "$SOURCE" "$WORK/src.tar.gz"
        else
            note "from $SOURCE"
            have curl || die "curl is needed to download the code"
            curl -fsSL "$SOURCE" -o "$WORK/src.tar.gz" \
                || case "$SOURCE" in
                    */refs/tags/v"$WANTED".tar.gz) die "release $WANTED could not be downloaded from $SOURCE. Either there is no release of that number, or the repository is private. Nothing was installed. To install code you already have, run its own install.sh, or set REKSKEMMA_SOURCE to it" ;;
                    *) die "could not download $SOURCE. If the repository is private, download it yourself and set REKSKEMMA_SOURCE to the file" ;;
                   esac
        fi
        mkdir "$WORK/src"
        tar -xzf "$WORK/src.tar.gz" -C "$WORK/src" --strip-components=1 || die "the download is not a .tar.gz of rekskemma"
        SRC="$WORK/src"
    fi
    [ -f "$SRC/schema/inventory_schema.sql" ] && [ -f "$SRC/app/app.py" ] \
        || die "that does not look like rekskemma: schema/inventory_schema.sql or app/app.py is missing"
    # Which release this is. Code from before releases were numbered has no VERSION file.
    VERSION="$(head -n 1 "$SRC/VERSION" 2>/dev/null | tr -cd '0-9A-Za-z.-' || true)"
    [ -n "$VERSION" ] || VERSION="unnumbered"
    [ -z "$WANTED" ] || [ "$WANTED" = "$VERSION" ] \
        || die "release $WANTED was asked for, but this code says it is $VERSION. Nothing was installed"
    was="$(head -n 1 "$PREFIX/VERSION" 2>/dev/null | tr -cd '0-9A-Za-z.-' || true)"
    if [ -n "$was" ] && [ "$was" != "$VERSION" ]; then note "this is rekskemma $VERSION; $was is installed now"
    else note "this is rekskemma $VERSION"; fi

    mkdir -p "$PREFIX"
    rm -rf "$PREFIX/app.new" "$PREFIX/schema.new"
    cp -R "$SRC/app" "$PREFIX/app.new"
    cp -R "$SRC/schema" "$PREFIX/schema.new"
    rm -rf "$PREFIX/app.new/__pycache__"
    rm -rf "$PREFIX/app" "$PREFIX/schema"
    mv "$PREFIX/app.new" "$PREFIX/app"
    mv "$PREFIX/schema.new" "$PREFIX/schema"
    for f in LICENSE NOTICE TRADEMARKS.md VERSION CHANGELOG.md; do
        [ -f "$SRC/$f" ] && cp "$SRC/$f" "$PREFIX/$f"
    done
    # Short commands for the jobs done on the server. Each finds the database in
    # the settings file, which only root can read, so each is run with sudo.
    write_command fleet-load "$SVC_USER" "$PREFIX/venv/bin/python" "$PREFIX/app/fleet_load.py"
    write_command recover    "$SVC_USER" "$PREFIX/venv/bin/python" "$PREFIX/app/recover.py"
    write_command backup     "$SVC_USER" /bin/sh "$PREFIX/app/backup.sh"
    write_command restore    root        /bin/sh "$PREFIX/app/restore.sh"
    note "code is in $PREFIX"
}

install_python_packages() {
    say "Installing the Python packages"
    [ -x "$PREFIX/venv/bin/python" ] || python3 -m venv "$PREFIX/venv"
    "$PREFIX/venv/bin/pip" install --quiet --disable-pip-version-check -r "$PREFIX/app/requirements.txt"
    note "done"
}

load_schema() {
    say "Setting up the database"
    # The code and the commands belong to root. The service account reads and runs
    # them but cannot change them, so taking over the web app does not hand over
    # anything that root later runs.
    rm -rf "$PREFIX/.gunicorn"
    "$PREFIX/venv/bin/python" -m compileall -q "$PREFIX/app" >/dev/null 2>&1 || true
    if [ "$SKIP_SYSTEM" != 1 ]; then
        chown -R root:root "$PREFIX"
        chmod -R go-w,a+rX "$PREFIX"
    fi
    if [ "$(as_user "$SVC_USER" psql "$DSN" -tAc "SELECT 1 FROM pg_tables WHERE schemaname = 'public' AND tablename = 'movements'")" = 1 ]; then
        note "the database already holds rekskemma's tables; what is in them is kept"
        migrate
    else
        as_user "$SVC_USER" psql "$DSN" -v ON_ERROR_STOP=1 -q -f "$PREFIX/schema/inventory_schema.sql" >/dev/null \
            || die "the schema did not load"
        note "schema loaded"
    fi
}

# Bring an existing database up to this version: each file in schema/migrations/
# that it has not had, in order, each in one transaction so a failure changes nothing.
migrate() {
    have="$(as_user "$SVC_USER" psql "$DSN" -tAc "SELECT coalesce(max(version), 0) FROM schema_version" 2>/dev/null || echo 0)"
    have="${have:-0}"
    applied=0
    for f in "$PREFIX"/schema/migrations/[0-9]*.sql; do
        [ -f "$f" ] || continue
        n="$(basename "$f" | sed 's/^0*\([0-9][0-9]*\)_.*/\1/')"
        [ "$n" -gt "$have" ] || continue
        as_user "$SVC_USER" psql "$DSN" -v ON_ERROR_STOP=1 -q --single-transaction -f "$f" >/dev/null \
            || die "the database could not be brought up to date: $(basename "$f") failed. Nothing in it was changed by that step"
        note "updated the database: $(basename "$f" .sql)"
        applied=$((applied + 1))
    done
    [ "$applied" -gt 0 ] || note "the database is already up to date"
}

# A code that the setup page asks for, so that the first person to reach a new
# install is the person who installed it. Only needed while nobody has an account.
setup_code() {
    if [ "$(as_user "$SVC_USER" psql "$DSN" -tAc "SELECT count(*) FROM accounts" 2>/dev/null || echo 0)" != 0 ]; then
        SETUP_CODE=""
        return
    fi
    SETUP_CODE="$(kept INVENTORY_SETUP_CODE)"
    if [ -z "$SETUP_CODE" ]; then
        SETUP_CODE="$("$PREFIX/venv/bin/python" -c 'import secrets; a="ABCDEFGHJKLMNPQRSTUVWXYZ23456789"; print("-".join("".join(secrets.choice(a) for _ in range(4)) for _ in range(3)))')"
        printf 'INVENTORY_SETUP_CODE=%s\n' "$SETUP_CODE" >> "$ENV_FILE"
    fi
}

# The lines of the settings file that say where and how to listen.
listen_settings() {
    printf 'REKSKEMMA_BIND=%s\nREKSKEMMA_PORT=%s\nREKSKEMMA_TLS=%s\n' "$BIND" "$PORT" "$TLS"
    [ "$HTTPS" = 1 ] && printf 'REKSKEMMA_CERTFILE=%s\nREKSKEMMA_KEYFILE=%s\n' "$CERT_FILE" "$KEY_FILE"
    printf 'REKSKEMMA_BACKUP_DIR=%s\n' "$BACKUP_DIR"
    return 0
}

# The names and addresses this machine answers to, for the certificate.
cert_names() {
    host="$(hostname 2>/dev/null || echo localhost)"
    full="$(hostname -f 2>/dev/null || echo "$host")"
    names="DNS:localhost,IP:127.0.0.1,DNS:$host"
    [ "$full" = "$host" ] || names="$names,DNS:$full"
    [ -z "${REKSKEMMA_HOSTNAME:-}" ] || names="$names,DNS:$REKSKEMMA_HOSTNAME"
    for ip in $(hostname -I 2>/dev/null || true) $BIND; do
        case "$ip" in
            127.0.0.1|0.0.0.0|::|localhost) ;;
            *[!0-9a-fA-F.:]*) ;;
            *) case ",$names," in *",IP:$ip,"*) ;; *) names="$names,IP:$ip" ;; esac ;;
        esac
    done
    printf '%s' "$names"
}

fingerprint() { openssl x509 -in "$CERT_FILE" -noout -fingerprint -sha256 2>/dev/null | sed 's/.*=//'; }

set_up_https() {
    [ "$HTTPS" = 1 ] || return 0
    say "Setting up HTTPS"
    have openssl || die "openssl is not installed; run: dnf install openssl"
    mkdir -p "$TLS_DIR"
    if [ "$TLS" = own ]; then
        if [ -n "${REKSKEMMA_CERT:-}" ] || [ -n "${REKSKEMMA_KEY:-}" ]; then
            [ -f "${REKSKEMMA_CERT:-}" ] && [ -f "${REKSKEMMA_KEY:-}" ] \
                || die "give both REKSKEMMA_CERT and REKSKEMMA_KEY, as files that exist"
            a="$(openssl x509 -in "$REKSKEMMA_CERT" -noout -pubkey 2>/dev/null | openssl sha256)" \
                || die "$REKSKEMMA_CERT is not a certificate in PEM form"
            b="$(openssl pkey -in "$REKSKEMMA_KEY" -pubout 2>/dev/null | openssl sha256)" \
                || die "$REKSKEMMA_KEY is not a private key in PEM form without a passphrase"
            [ -n "$a" ] && [ "$a" = "$b" ] || die "that key does not belong to that certificate"
            openssl x509 -in "$REKSKEMMA_CERT" -noout -checkend 0 >/dev/null 2>&1 \
                || die "that certificate has already expired"
            # The whole file is copied, so a chain after the certificate comes with it.
            cat "$REKSKEMMA_CERT" > "$CERT_FILE"
            ( umask 077; cat "$REKSKEMMA_KEY" > "$KEY_FILE" )
            echo own > "$TLS_DIR/names"
            note "using your certificate; a copy is in $TLS_DIR"
        elif [ -s "$CERT_FILE" ] && [ -s "$KEY_FILE" ]; then
            note "keeping your certificate in $TLS_DIR"
            openssl x509 -in "$CERT_FILE" -noout -checkend 2592000 >/dev/null 2>&1 \
                || note "it expires within 30 days: run again with REKSKEMMA_CERT and REKSKEMMA_KEY to replace it"
        else
            die "REKSKEMMA_TLS=own needs REKSKEMMA_CERT and REKSKEMMA_KEY"
        fi
    else
        # Made here. Made again when it is within 30 days of expiring, or when the
        # names and addresses this machine answers to are no longer the ones in it.
        names="$(cert_names)"
        why=""
        if [ ! -s "$CERT_FILE" ] || [ ! -s "$KEY_FILE" ]; then why=new
        elif [ "${REKSKEMMA_TLS_RENEW:-0}" = 1 ]; then why="asked for"
        elif ! openssl x509 -in "$CERT_FILE" -noout -checkend 2592000 >/dev/null 2>&1; then why="the old one was about to expire"
        elif [ ! -f "$TLS_DIR/names" ]; then echo "$names" > "$TLS_DIR/names"      # made before names were recorded
        else
            # A name or an address this machine has now and the certificate lacks. One that
            # has gone is no reason, and nor is an IPv6 address: those come and go by themselves,
            # and every new certificate is another warning in every browser.
            had=",$(cat "$TLS_DIR/names"),"
            for n in $(printf '%s' "$names" | tr ',' ' '); do
                case "$n" in IP:*:*) continue ;; esac
                case "$had" in *",$n,"*) ;; *) why="this machine's name or address changed" ;; esac
            done
            [ -n "$why" ] || names="$(cat "$TLS_DIR/names")"
        fi
        if [ -z "$why" ]; then
            note "keeping the certificate in $TLS_DIR"
        else
            ( umask 077
              openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes \
                  -days "${REKSKEMMA_TLS_DAYS:-825}" -subj "/CN=$(hostname 2>/dev/null || echo rekskemma)" \
                  -addext "subjectAltName=$names" \
                  -addext "keyUsage=critical,digitalSignature" -addext "extendedKeyUsage=serverAuth" \
                  -keyout "$KEY_FILE" -out "$CERT_FILE" >/dev/null 2>&1 ) \
                || die "openssl could not make a certificate"
            echo "$names" > "$TLS_DIR/names"
            if [ "$why" = new ]; then
                note "made a certificate for this machine, good for ${REKSKEMMA_TLS_DAYS:-825} days"
            else
                note "made a new certificate ($why), good for ${REKSKEMMA_TLS_DAYS:-825} days"
                note "its fingerprint is new, so browsers will warn once more"
            fi
        fi
    fi
    chmod 750 "$TLS_DIR"; chmod 644 "$CERT_FILE" "$TLS_DIR/names"; chmod 640 "$KEY_FILE"
    [ "$SKIP_SYSTEM" = 1 ] || chown -R root:"$SVC_USER" "$TLS_DIR"
    note "fingerprint (SHA-256): $(fingerprint)"
}

write_settings() {
    say "Writing the settings"
    if [ -f "$ENV_FILE" ]; then
        # Kept as it is, apart from where and how to listen, which this run may have changed.
        before="$(grep -e '^REKSKEMMA_BIND=' -e '^REKSKEMMA_PORT=' -e '^REKSKEMMA_TLS=' \
                       -e '^REKSKEMMA_CERTFILE=' -e '^REKSKEMMA_KEYFILE=' -e '^REKSKEMMA_BACKUP_DIR=' "$ENV_FILE" | sort || true)"
        if [ "$before" != "$(listen_settings | sort)" ]; then
            tmp="$(mktemp)"
            grep -v -e '^REKSKEMMA_BIND=' -e '^REKSKEMMA_PORT=' -e '^REKSKEMMA_TLS=' \
                    -e '^REKSKEMMA_CERTFILE=' -e '^REKSKEMMA_KEYFILE=' -e '^REKSKEMMA_BACKUP_DIR=' "$ENV_FILE" > "$tmp" || true
            listen_settings >> "$tmp"
            cat "$tmp" > "$ENV_FILE"      # keeps the file's owner and permissions
            rm -f "$tmp"
            note "$ENV_FILE kept; it now listens on $SCHEME://$BIND:$PORT"
        else
            note "$ENV_FILE already exists; it is kept as it is"
        fi
        return
    fi
    secret="$("$PREFIX/venv/bin/python" -c 'import secrets; print(secrets.token_hex(32))')"
    old_umask="$(umask)"
    umask 027
    cat > "$ENV_FILE" <<EOF
# rekskemma settings. Restart after a change:  systemctl restart rekskemma
# Where and how to listen is set by the installer: run it again with
# REKSKEMMA_BIND, REKSKEMMA_PORT or REKSKEMMA_TLS to change these lines.
$(listen_settings)
INVENTORY_DSN=$DSN
INVENTORY_SECRET_KEY=$secret
# The setup page asks for INVENTORY_SETUP_CODE, added below, until the first account exists.
# Label printer (ZPL on port 9100). Leave unset if there is none.
#INVENTORY_PRINTER_HOST=
# A ticket system that speaks the small protocol in app/tickets.py. Leave unset for none.
#INVENTORY_TICKETS_URL=
#INVENTORY_TICKETS_NAME=
EOF
    umask "$old_umask"
    [ "$SKIP_SYSTEM" = 1 ] || chown root:"$SVC_USER" "$ENV_FILE"
    note "wrote $ENV_FILE"
}

install_services() {
    [ "$SKIP_SYSTEM" = 1 ] && return
    say "Installing the services"
    cat > /etc/systemd/system/rekskemma.service <<EOF
[Unit]
Description=rekskemma inventory and asset management
After=network-online.target postgresql.service
Wants=network-online.target

[Service]
User=$SVC_USER
Group=$SVC_USER
WorkingDirectory=$PREFIX/app
EnvironmentFile=$ENV_FILE
ExecStart=$PREFIX/venv/bin/gunicorn --config $PREFIX/app/gunicorn.conf.py app:app
Restart=on-failure

[Install]
WantedBy=multi-user.target
EOF
    # One snapshot a day feeds the dashboard's trends, and refreshes the drift diagram.
    cat > /etc/systemd/system/rekskemma-snapshot.service <<EOF
[Unit]
Description=rekskemma daily snapshot for the dashboard
After=postgresql.service

[Service]
Type=oneshot
User=$SVC_USER
ExecStart=/usr/bin/psql "$DSN" -qAtc "SELECT take_snapshot()"
EOF
    cat > /etc/systemd/system/rekskemma-snapshot.timer <<EOF
[Unit]
Description=rekskemma daily snapshot

[Timer]
OnCalendar=daily
Persistent=true

[Install]
WantedBy=timers.target
EOF
    # One backup a night, kept on this machine unless told otherwise.
    mkdir -p "$BACKUP_DIR"
    chown "$SVC_USER": "$BACKUP_DIR"
    chmod 700 "$BACKUP_DIR"
    cat > /etc/systemd/system/rekskemma-backup.service <<EOF
[Unit]
Description=rekskemma nightly backup
After=postgresql.service

[Service]
Type=oneshot
User=$SVC_USER
EnvironmentFile=$ENV_FILE
ExecStart=/bin/sh $PREFIX/app/backup.sh
EOF
    cat > /etc/systemd/system/rekskemma-backup.timer <<EOF
[Unit]
Description=rekskemma nightly backup

[Timer]
OnCalendar=*-*-* 02:30:00
RandomizedDelaySec=600
Persistent=true

[Install]
WantedBy=timers.target
EOF
    # Under SELinux, systemd may only start programs labelled as such.
    if have selinuxenabled && selinuxenabled 2>/dev/null && have chcon; then
        chcon -R -t bin_t "$PREFIX/venv/bin" 2>/dev/null || note "could not label $PREFIX/venv/bin for SELinux"
    fi
    chmod 644 /etc/systemd/system/rekskemma.service /etc/systemd/system/rekskemma-snapshot.service \
              /etc/systemd/system/rekskemma-snapshot.timer /etc/systemd/system/rekskemma-backup.service \
              /etc/systemd/system/rekskemma-backup.timer
    systemctl daemon-reload
    systemctl enable --now rekskemma-snapshot.timer rekskemma-backup.timer >/dev/null 2>&1
    systemctl enable rekskemma >/dev/null 2>&1
    systemctl restart rekskemma
    probe="$BIND"
    [ "$probe" = 0.0.0.0 ] && probe=127.0.0.1
    n=0
    # -k: this only asks whether it answers; with your own certificate the name may not be 127.0.0.1
    until curl -fsSk -o /dev/null "$SCHEME://$probe:$PORT/login" 2>/dev/null; do
        n=$((n + 1))
        [ "$n" -lt 20 ] || die "rekskemma did not answer on port $PORT; see: journalctl -u rekskemma"
        sleep 1
    done
    note "rekskemma is running"
}

finish() {
    say "Done"
    if [ "$SKIP_SYSTEM" = 1 ]; then
        note "Code, Python packages, schema and settings are in place. No service was installed."
        [ -z "${SETUP_CODE:-}" ] || note "Setup code: $SETUP_CODE"
        note "Start it by hand:"
        note "  cd $PREFIX/app && env \$(grep -v '^#' $ENV_FILE | xargs) $PREFIX/venv/bin/gunicorn --config gunicorn.conf.py app:app"
        note ""
    fi
    if [ "$LOCAL_ONLY" = 1 ]; then
        note "Open  $SCHEME://127.0.0.1:$PORT/  on this machine."
        note "From another computer, without opening it to the network:"
        note "  ssh -L $PORT:127.0.0.1:$PORT <you>@$(hostname)     then browse to $SCHEME://127.0.0.1:$PORT/"
        note ""
        note "It listens on this machine only. To let other machines in, over HTTPS:"
        note "  sudo REKSKEMMA_BIND=0.0.0.0 sh install.sh"
        note "  sudo firewall-cmd --add-port=$PORT/tcp --permanent && sudo firewall-cmd --reload"
    else
        addr="$BIND"
        [ "$addr" = 0.0.0.0 ] && addr="$(hostname -I 2>/dev/null | awk '{print $1}')"
        note "Open  $SCHEME://${addr:-THIS-MACHINE}:$PORT/"
        note ""
        if [ "$HTTPS" = 1 ] && [ "$TLS" != own ]; then
            note "The connection is encrypted. The certificate was made on this machine, so a"
            note "browser cannot tell it is the right one and will warn the first time. Before"
            note "accepting, compare the fingerprint the browser shows with this one:"
            note ""
            note "    $(fingerprint)"
            note ""
            note "An address that begins http:// no longer works on this port."
            note "To use a certificate your browsers already trust:"
            note "  sudo REKSKEMMA_CERT=/path/cert.pem REKSKEMMA_KEY=/path/key.pem sh install.sh"
            note "If this machine's name or address changes, run the installer again: it makes a"
            note "new certificate. To make one at any time:  sudo REKSKEMMA_TLS_RENEW=1 sh install.sh"
        elif [ "$HTTPS" = 1 ]; then
            note "The connection is encrypted with your certificate."
            note "An address that begins http:// no longer works on this port."
        else
            note "It is listening on the network with HTTPS switched off: passwords cross the"
            note "network in the clear unless something in front of it provides HTTPS."
            note "To switch HTTPS on:  sudo REKSKEMMA_TLS=auto sh install.sh"
        fi
        note "To close it to the network again:  sudo REKSKEMMA_BIND=127.0.0.1 sh install.sh"
    fi
    if [ -n "${SETUP_CODE:-}" ]; then
        note ""
        note "Nobody has an account yet. The first page is setup, and it asks for this code:"
        note ""
        note "    $SETUP_CODE"
        note ""
        note "Whoever enters it makes the first account, which administers rekskemma."
    fi
    note ""
    note "Backups:   one a night in $BACKUP_DIR, the newest 14 kept. They are on"
    note "           this machine: copy them somewhere else, or a lost disk loses both."
    note "           Now: sudo $PREFIX/backup      Put one back: sudo $PREFIX/restore FILE"
    note "Locked out: sudo $PREFIX/recover NAME    gives an account a new temporary password"
    note "Settings:  $ENV_FILE        Logs:  journalctl -u rekskemma"
    note "Update:    run this installer again, with sudo. It keeps the database and the settings."
    note "Version:   rekskemma $VERSION"
}

main() {
    check_machine
    install_packages
    create_account_and_database
    fetch_code
    install_python_packages
    load_schema
    set_up_https
    write_settings
    setup_code
    install_services
    finish
}

# Everything above only defines functions, so a download cut off half-way runs nothing.
main "$@"
