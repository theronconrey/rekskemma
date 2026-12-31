# rekskemma web app

The web app for rekskemma: inventory and carts, serialized assets, the
technician's job page, the lead's and engineer's review page, and a dashboard.
Python (Flask) on PostgreSQL, for RHEL or Fedora.

The rules live in the database (`../schema/inventory_schema.sql`); the app is a thin
front end on top. Read the comment block at the top of the schema for the full rule
list.

## What is in here

| File | Purpose |
| --- | --- |
| `../schema/inventory_schema.sql` | Tables, rules, functions and the change log |
| `app.py` | The web app |
| `tickets.py` | The seam to a ticket system: fetch a ticket, post an update, raise one, ask if it is closed |
| `templates/`, `static/` | Pages and styling |
| `static/brand/` | The logo, favicons and manifest, copied from `../branding/`. Copy them again if the brand kit changes |
| `requirements.txt` | Python packages |
| `../install.sh` | The installer |

## Hardware set-up

**Scanner.** Leave the Zebra scanner in USB HID keyboard mode and program it to
send Enter after each scan (a setting barcode in the scanner's quick start
guide). It then types the code into the page and submits it. No driver or SDK.

**Printer.** Give the Zebra printer a fixed IP address. The app sends ZPL to its
raw port (9100). Labels are laid out for 2 x 1 inch stock at 300 dpi; adjust
`label_zpl()` in `app.py` for other sizes. The layout has not been checked on a
physical printer yet, so print one and nudge the positions before a big run.

## Install on RHEL or Fedora

One command, as root, from the top of this repository:

```bash
sudo sh install.sh
```

Or, once the repository is published, without a checkout:

```bash
curl -fsSL https://raw.githubusercontent.com/theronconrey/rekskemma/main/install.sh | sudo sh
```

It installs PostgreSQL if needed, creates a `rekskemma` service account and
database, puts the code in `/opt/rekskemma`, writes `/etc/rekskemma.env`, and
starts the app and a daily snapshot timer under systemd. Run it again to update:
it keeps the settings and brings the database up to date.

| Setting | Default | Meaning |
| --- | --- | --- |
| `REKSKEMMA_BIND` | `127.0.0.1` | Address to listen on. The default is this machine only. Remembered in `/etc/rekskemma.env` |
| `REKSKEMMA_PORT` | `8000` | Port to listen on. Remembered in `/etc/rekskemma.env` |
| `REKSKEMMA_SOURCE` | the main branch on GitHub | A URL to a `.tar.gz`, a `.tar.gz` file, or a checkout directory |
| `REKSKEMMA_PREFIX` | `/opt/rekskemma` | Where the code goes |

The installer has installed and then updated one real machine, Fedora 45 with
SELinux enforcing (PostgreSQL 18.3, Python 3.15), and its other steps are checked by
`tests/test_install.sh`. **It has not yet been run on RHEL**, so expect to fix
something the first time there. `../docs/install-test-handoff.md` is the test
procedure.

After it finishes, edit `/etc/rekskemma.env` to set `INVENTORY_PRINTER_HOST` for
a label printer, and `INVENTORY_TICKETS_URL` and `INVENTORY_TICKETS_NAME` for a
ticket system that speaks the small protocol described in `tickets.py`. Then
`sudo systemctl restart rekskemma`.

## Things to know once it is running

- **What every page carries.** A page may load only what rekskemma itself
  serves and cannot be shown inside another site's frame. Pages for someone
  signed in are not kept in the browser's cache.
- **Refusing plain HTTP.** Browsers are told to use HTTPS only (for a day at a
  time) when the installer was given a certificate with `REKSKEMMA_CERT`, or
  when `INVENTORY_HSTS=1` is set behind a web server that provides HTTPS. It is
  not sent with the certificate the installer makes, because a browser would
  then refuse to let anyone past its warning.

- **The first visit is setup.** It asks for the setup code the installer
  printed (also `INVENTORY_SETUP_CODE` in `/etc/rekskemma.env`), then makes the
  first account, which administers. Administrators add everyone else from the
  Accounts page. Passwords are stored as salted hashes.
- **Permissions start open.** One group, Everyone, gives every function
  everywhere and takes in each new account. To narrow it, an administrator makes
  groups under Groups, then takes the functions out of Everyone. The Groups page
  points out anyone left with no function, and any function nobody holds in a
  room.
- **The check is in the database,** made when a change is logged. A script or a
  future screen is held to it as the pages are. Anything that is not an account,
  such as the scheduled jobs and the `recover` command, is not.
- **An administrator has no functions by being one.** To change stock or hosts
  they need a group like anyone else.
- **HTTPS is switched on whenever it listens beyond the machine.** The installer
  makes a certificate, good for 825 days and made again when the installer runs
  within 30 days of its end. A browser warns the first time; compare the
  fingerprint it shows with the one the installer printed. On this machine only
  (`127.0.0.1`) it stays plain HTTP, because nothing crosses a network.
- **Your own certificate:** `REKSKEMMA_CERT=/path/cert.pem REKSKEMMA_KEY=/path/key.pem sh install.sh`.
  Run that again to replace it. The key must have no passphrase.
- **`REKSKEMMA_TLS`** is `auto` (the default), `self`, `own` or `off`. Use `off`
  when a web server in front provides HTTPS, and set `INVENTORY_HTTPS=1` in the
  settings file so the session cookie is still marked secure.
- **The code belongs to root.** The service account reads and runs what is in
  `/opt/rekskemma` but cannot change it, and the commands there are run with `sudo`.
- **Backups.** One a night at about 02:30 into `/var/lib/rekskemma/backups`, the
  newest 14 kept. `sudo /opt/rekskemma/backup` takes one now. They are on the
  same machine as the database: copy them elsewhere, or a lost disk loses both.
  `REKSKEMMA_BACKUP_DIR=/path sh install.sh` moves them, and is remembered.
- **Restoring.** `sudo /opt/rekskemma/restore FILE` builds the backup beside the
  live database and then swaps them. The database as it was is kept under
  another name, so a restore can be undone. A backup holds the database only,
  not the settings file or the certificate.
- **Locked out.** `sudo /opt/rekskemma/recover NAME` gives an account a new
  temporary password, switches it on and clears any lock. `--admin` also makes
  it an administrator, and `--list` shows the accounts. It needs no password
  because it needs root on the server, and what it does is logged.
- **An address that begins `http://` stops working** on the port once HTTPS is on.
  There is no redirect.
- **Locked out?** As the service account, on the server:
  `psql -d rekskemma -c "UPDATE accounts SET locked_until = NULL, failed_logins = 0"`.
  If the only administrator's password is lost, ask for a reset procedure
  before guessing; there is no screen for it.
- **The dashboard keeps one snapshot a day** for its trends. The installer sets
  a daily timer for it, and one is also taken the first time anyone opens the
  dashboard that day.
- **The drift diagram** reads a materialized view. It is refreshed with the
  daily snapshot, and when the dashboard is opened if it is more than 15
  minutes old.
- **Updating brings the database up to date.** Run the installer again. It
  applies the steps in `schema/migrations/` that the database has not had, each
  in one transaction, and keeps what is in it. Take a backup first all the same:
  `pg_dump rekskemma > before-update.sql`.
- **Rules** such as who may decide their own review are on the Accounts page,
  for administrators. Every change there is logged.
- **Never load `tests/seed_demo.py` or run `tests/fake_tickets.py`** against
  this database. Both are for demos and tests.

For a quick look without systemd:

```bash
INVENTORY_DSN="dbname=inventory" venv/bin/flask --app app run --host 0.0.0.0 --port 8000
```

With `INVENTORY_PRINTER_HOST` unset, the print buttons show the ZPL instead of
printing.

## First use

1. Sign in with your name.
2. Locations: add a room, then rows, sections and shelves inside it. Levels can
   be skipped (a shelf can sit directly in a room).
3. On a shelf, add bins and print their labels.
4. Commodities: add each commodity. Its page shows a QR code to scan from the screen.
5. Scan a bin, choose its commodity and add stock.

Scanning any code from any page opens that item: `BIN:`, `LOC:`, `CART:` or `CID:`.

## Two views

At sign-in you choose what you do. It only changes which screens you see, to
keep them simple; nothing is blocked yet, and you can switch at any time.

| | Warehouse operations | Datacenter technician |
| --- | --- | --- |
| Add, remove and transfer stock in bins | Yes | Hidden |
| Manage locations, bins and labels | Yes | Hidden |
| Add and edit commodities | Yes | Hidden (can browse to find stock) |
| Build carts: pick, put away, stage, claim | Yes | Yes |
| Record parts used on a job | Hidden | Yes |
| History | Yes | Cart history only |

## Serialized assets

The schema also tracks individually identified hardware (servers, drives,
DIMMs, optics): each item gets its own asset tag and carries the maker's serial
number, a condition grade and an owner. Assets sit in bins and carts like
loose stock, install inside one another (drive in server in rack), go out to
vendors and come back, and are disposed of under the data-bearing rules. See
the comment block at the top of `inventory_schema.sql` for the rules and the
function list.

It also holds a fingerprint for each host: what the host is expected to
contain, compared with what is installed. The expectation is a base model plus
that host's own approved changes, written as count ranges of part classes, so
an equivalent substitute is not drift. `host_drift` shows each host's state.

Work orders tie the work together: break-fix, project installs, receiving and
more. A work order can stand alone or be paired with a Jira or ServiceNow
issue. A project lists what it needs and what it builds; `work_order_progress`
and `work_order_target_status` show how far each has got, derived from scans.
Stock received under a project is reserved for it.

The web app does not have asset screens yet. Until it does, assets are worked
through the database functions, for example:

```sql
SET app.actor = 'alice';
SET app.reference = 'PO-1001';
SELECT receive_asset(3, 'NV-001', 12);        -- commodity, serial, bin -> asset tag
SELECT install_asset(41, 7, 'Bay 1');         -- asset, parent asset, slot
SELECT * FROM asset_whereabouts WHERE id = 41;
SELECT * FROM asset_discrepancies;            -- scans that disagree with the records
```

## Before real use

- **Sign-in is by name only.** It records who did what but checks nothing. The
  ownership rules (only the responsible person can change a cart) are only as
  strong as this. Put the app behind your real authentication and set
  `session["user"]` from it.
- **HTTPS** is set up by the installer; see above.
- **Back up the database.** `pg_dump inventory` on a timer is enough to start.

## Codes

| Prefix | Item | Printed? |
| --- | --- | --- |
| `BIN:000123` | Bin | Label on the bin; never changes |
| `LOC:000045` | Room, row, section or shelf | Label; reprint after a rename if you like |
| `CART:000007` | Cart | Optional label |
| `CID:000012` | Commodity | Shown on screen |

The app also accepts the codes without the colon, or with another separator, in
case the scanner's keyboard layout mistypes it.

## Screens added for assets, expected contents and work

- **Work** (both views): open work, open a work order, pair it with a ticket. "Work on this" records every scan under that work order until you stop.
- **Work order page**: what it needs (received, held, kitted, staged, claimed, installed, short), what it builds, what blocks closing, and holding or borrowing stock.
- **Asset page** (scan an `AST:` tag): where it is, what is installed in it, expected contents against what is installed, proposed changes with approve and reject, moves, condition, sanitization, vendor and disposal.
- **Models and part classes** (warehouse view, from Commodities): part classes, their members, base models and requirements.
- Bins that hold serialized items list each item and receive by serial. Carts take serialized items by scanning the asset tag.

The technician view hides receiving, approvals, disposal and setup. This is layout only. What a person may change is set by their groups.
