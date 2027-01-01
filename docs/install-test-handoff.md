# rekskemma: install test handoff

As of 31 December 2026. Six rounds on one Fedora 45 machine have installed,
updated and restored rekskemma; what they found is at the end. 0.1.1 is the
first public release. It adds security headers and changes nothing in the
database. This is the pass for it: about ten minutes, in two parts.

## Part 1: 0.1.1 over what is installed

On the machine that already has rekskemma, from a copy of the code:

```bash
cd ~/rekskemma
sudo sh install.sh 2>&1 | tee ~/r8-update.log
curl -skI https://ADDRESS:8000/login | tee ~/r8-headers.log
```

Use the address the installer prints. Expect:

1. "this is rekskemma 0.1.1", with the release that was there named beside it,
   "the database is already up to date" and "keeping the certificate".
2. In the headers: `Content-Security-Policy` with `frame-ancestors 'none'`,
   `X-Frame-Options: DENY`, `X-Content-Type-Options: nosniff` and
   `Referrer-Policy: same-origin`. **No** `Strict-Transport-Security`: the
   certificate was made on the machine.
3. In a browser, signed in: choose a room in the filter bar. The page reloads
   by itself with the room chosen, as before. Open the browser's console
   (F12): no errors about a blocked script or style on any page you visit.
4. On a bin's page, under Other changes, "Print bin label". With no printer set
   up it shows a preview; its Back link returns to the bin.

## Part 2: the one-line install, once the repository is public

This could never be tried while the repository was private. On a **clean**
Fedora machine or a fresh virtual machine:

```bash
curl -fsSL https://raw.githubusercontent.com/theronconrey/rekskemma/main/install.sh | sudo REKSKEMMA_VERSION=0.1.1 sh 2>&1 | tee ~/r8-oneline.log
```

Expect "from https://github.com/theronconrey/rekskemma/archive/refs/tags/v0.1.1.tar.gz",
"this is rekskemma 0.1.1", and at the end "Done", a setup code, and
"Version:   rekskemma 0.1.1". Then the newest code over it, with no number:

```bash
curl -fsSL https://raw.githubusercontent.com/theronconrey/rekskemma/main/install.sh | sudo sh 2>&1 | tee ~/r8-newest.log
```

Expect "from .../refs/heads/main.tar.gz" and a number ending `-dev`, with the
release that was there named beside it.

Send back: the four logs, and a yes or no for each numbered point in part 1 and
each of the two installs in part 2, with what you saw where it differed.

## The full procedure, from a clean machine

This is round 3's procedure with its own flaws corrected. It has two parts.
Part A is a clean machine. Part B updates a machine that already runs
rekskemma. Expect about 30 minutes for A and 15 for B.

## Before you start

1. **Part A needs a throwaway machine:** a fresh virtual machine of a current
   Fedora. Take a snapshot of it first if you can.
2. **You need root** (`sudo`), and internet access for `dnf` and `pip`.
3. **You need the code.** The repository is private. Use the archive handed
   over with this document, named `rekskemma-main-DATE-TIME.tar.gz`. The
   commands below pick the newest one in the folder you run them from.
4. **You need a second computer with a browser** on the same network, for the
   HTTPS checks.
5. **Passwords are yours to choose and type.** Nothing here asks you to send one
   back. Do not put one in the report.

## Part A: a clean machine

### A1. Record the machine

```bash
cat /etc/os-release | head -4
uname -r
getenforce
python3 --version
systemctl is-active firewalld
```

### A2. Install, on this machine only

```bash
mkdir -p ~/rekskemma && tar -xzf "$(ls -1 rekskemma-main-*.tar.gz | tail -n 1)" -C ~/rekskemma --strip-components=1
cd ~/rekskemma
sudo sh install.sh 2>&1 | tee ~/a-run-1.log
echo "exit code: ${PIPESTATUS[0]}"
```

Expect it to end with `==> Done`, an address beginning `http://127.0.0.1:8000/`,
a setup code, and lines about backups and being locked out. There is no
"Setting up HTTPS" step in this run, because it listens on this machine only.

```bash
curl -s -o /dev/null -w '%{http_code}\n' http://127.0.0.1:8000/login     # expect 302 or 200
systemctl is-active rekskemma rekskemma-snapshot.timer rekskemma-backup.timer   # expect active, three times
sudo grep -c '^REKSKEMMA_CERTFILE=' /etc/rekskemma.env                    # expect 0
```

### A3. Open it to the network: HTTPS comes on

```bash
sudo REKSKEMMA_BIND=0.0.0.0 sh install.sh 2>&1 | tee ~/a-run-2.log
echo "exit code: ${PIPESTATUS[0]}"
sudo firewall-cmd --add-port=8000/tcp      # not permanent: it goes at the next reboot or reload
```

Expect a `==> Setting up HTTPS` step, "made a certificate for this machine", an
address beginning `https://`, and a fingerprint: 32 pairs of characters with
colons between. Then, on the machine:

```bash
sudo curl -s -o /dev/null -w '%{http_code}\n' --cacert /etc/rekskemma-tls/cert.pem https://127.0.0.1:8000/login   # expect 302 or 200
curl -s -o /dev/null -w '%{http_code}\n' --max-time 5 http://127.0.0.1:8000/login    # expect 000 or 400: plain HTTP is refused
sudo ls -l /etc/rekskemma-tls                 # expect cert.pem rw-r--r-- and key.pem rw-r----- , both root rekskemma
sudo openssl x509 -in /etc/rekskemma-tls/cert.pem -noout -ext subjectAltName -enddate
sudo journalctl -u rekskemma -n 15 --no-pager
```

The names listed should include this machine's hostname and its address.

### A4. From the second computer

1. Browse to the `https://` address the installer printed.
2. The browser warns that the certificate is not trusted. **That is expected.**
   Open the certificate details and find its SHA-256 fingerprint.
3. Compare it with the one the installer printed. Note whether they match.
4. Accept, and continue. The setup page should load.
5. Enter the setup code, choose a name and a password of your own, and finish.
   You should land signed in.
6. In the browser's tools, look at the cookie named `__Host-rekskemma`. Note
   whether it is marked **Secure**.
7. Try the same address with `http://` in place of `https://`. It should fail
   to load.

### A5. Load the example fleet

The database is empty apart from your account, which is what the loader needs.
Use the name you chose in A4 in place of `NAME`. A name with a space in it needs
quotes: `--as "first last"`.

```bash
cp -r ~/rekskemma/docs/fleet-load/example /tmp/fleet && chmod -R a+rX /tmp/fleet
sudo /opt/rekskemma/fleet-load check /tmp/fleet
sudo /opt/rekskemma/fleet-load load /tmp/fleet --as NAME
sudo /opt/rekskemma/fleet-load load /tmp/fleet --as NAME      # a second time
```

Expect the check to end `Refused: 0. These files can be loaded.` and to find two
base models. Expect the load to end `Loaded: 5 places, 5 models, 9 racks, hosts
and parts, and 2 base models`. Expect the second load to say `Nothing was
loaded` because the database already has records.

In the browser: type the tag `SRV-0101` into the box at the top of any page. It
should open a server holding
two memory modules and a drive. Open the dashboard and the reviews page; both
should load, with no reviews waiting.

### A6. Back up, change something, restore

```bash
sudo /opt/rekskemma/backup                    # prints the file it wrote
sudo ls -l /var/lib/rekskemma/backups         # expect one file, rw-------, owned by rekskemma
```

In the browser, make a change you will recognise, such as a new room named
`After the backup`. Then put the backup back, using the file name printed above:

```bash
sudo /opt/rekskemma/restore /var/lib/rekskemma/backups/FILE 2>&1 | tee ~/a-restore.log
systemctl is-active rekskemma                 # expect active
sudo -u postgres psql -l | grep rekskemma     # expect rekskemma and rekskemma_before_...
```

In the browser, reload. Expect to be still signed in, the room `After the
backup` to be gone, and `SRV-0101` still there. Then run the nightly job by hand
and see that it also works under systemd:

```bash
sudo systemctl start rekskemma-backup.service
systemctl status rekskemma-backup.service --no-pager | head -8      # expect status=0/SUCCESS
sudo ls /var/lib/rekskemma/backups | wc -l                          # expect 2
systemctl list-timers rekskemma-backup.timer --no-pager
```

### A7. Locked out

```bash
sudo /opt/rekskemma/recover --list
sudo /opt/rekskemma/recover NAME
```

Expect a temporary password of three groups of five characters. In the browser
you should have been signed out. Sign in with the temporary password, then
change it to one of your own on the Account page. Do not report either password.

### A8. Reboot

```bash
sudo reboot
# once it is back:
systemctl is-active rekskemma rekskemma-snapshot.timer rekskemma-backup.timer postgresql
sudo curl -s -o /dev/null -w '%{http_code}\n' --cacert /etc/rekskemma-tls/cert.pem https://127.0.0.1:8000/login
```

The firewall port opened in A3 is gone after the reboot, which is intended for a
test machine. Add `--permanent` and reload if you want to keep it.

### A9. Diagnostics

Run this whether it worked or not.

```bash
{
  echo "### os";        cat /etc/os-release | head -4; uname -r
  echo "### selinux";   getenforce
  echo "### versions";  python3 --version; rpm -q postgresql-server openssl
  echo "### services";  systemctl status rekskemma rekskemma-snapshot.timer rekskemma-backup.timer --no-pager 2>&1 | head -60
  echo "### app log";   sudo journalctl -u rekskemma -n 80 --no-pager 2>&1
  echo "### backup log"; sudo journalctl -u rekskemma-backup -n 20 --no-pager 2>&1
  echo "### denials";   sudo ausearch --input-logs -m avc -ts boot 2>&1 | tail -40
  echo "### unit";      sudo cat /etc/systemd/system/rekskemma.service 2>&1
  echo "### files";     sudo ls -lZ /opt/rekskemma /etc/rekskemma-tls /var/lib/rekskemma/backups 2>&1
  echo "### settings";  sudo grep -v -e SECRET -e SETUP_CODE -e '^#' /etc/rekskemma.env 2>&1
} > ~/a-diagnostics.txt 2>&1
```

The settings line leaves out the signing secret and the setup code on purpose.
Do **not** attach `/etc/rekskemma.env` itself, or anything from
`/etc/rekskemma-tls`.

## Part B: update the machine that already runs it

That machine listens on the network over plain HTTP and holds demo data. The
update switches it to HTTPS by itself.

### B1. Keep a copy first

The version installed there has no backup command yet, so take one by hand:

```bash
( umask 077; sudo -u postgres pg_dump --format=custom rekskemma > ~/rekskemma-before-round-3.dump )   # it holds password hashes
ls -l ~/rekskemma-before-round-3.dump
sudo grep -e '^REKSKEMMA_BIND=' -e '^REKSKEMMA_PORT=' /etc/rekskemma.env
```

### B2. Update

```bash
rm -rf ~/rekskemma && mkdir -p ~/rekskemma && tar -xzf "$(ls -1 rekskemma-main-*.tar.gz | tail -n 1)" -C ~/rekskemma --strip-components=1
cd ~/rekskemma
sudo sh install.sh 2>&1 | tee ~/b-update.log
echo "exit code: ${PIPESTATUS[0]}"
```

Expect, in this order: the database's tables are kept; one database update is
applied, shown as `updated the database: 003_asset_tags`; `==> Setting up HTTPS` makes a certificate; the
settings file is kept and "now listens on https://..."; the address printed
begins `https://` on the same address and port as before; no setup code.

### B3. Check

```bash
sudo grep -e '^REKSKEMMA_BIND=' -e '^REKSKEMMA_PORT=' -e '^REKSKEMMA_TLS=' /etc/rekskemma.env   # same address and port; TLS=auto
sudo curl -s -o /dev/null -w '%{http_code}\n' --cacert /etc/rekskemma-tls/cert.pem https://127.0.0.1:8000/login
sudo -u postgres psql rekskemma -tAc "SELECT max(version) FROM schema_version"     # expect 3
sudo -u postgres psql rekskemma -tAc "SELECT count(*), count(tag), min(tag), max(tag) FROM assets"
systemctl is-active rekskemma rekskemma-snapshot.timer rekskemma-backup.timer
```

In the last query the two counts should be equal: every asset has a tag. Use the
port from B1 if it is not 8000.

From the second computer: the old `http://` address should no longer load, and
the `https://` one should, after the same fingerprint check as A4. Sign in with
the existing account. The dashboard should show the demo data as before. Open
any asset; its tag is a six-digit number.

### B4. Diagnostics

The same block as A9, written to `~/b-diagnostics.txt`.

## If something fails

| What you see | Likely cause | Look at |
| --- | --- | --- |
| "openssl could not make a certificate" | An OpenSSL too old for `-addext`, or a hostname it will not accept | `openssl version`; `hostname`; `hostname -I` |
| "rekskemma did not answer on port ..." after HTTPS is set up | The service cannot read the key | `sudo journalctl -u rekskemma -n 30`; `sudo ls -lZ /etc/rekskemma-tls` |
| The same, with `denied` in the audit log | SELinux refused the read | `sudo ausearch --input-logs -m avc -ts recent` |
| The browser cannot connect at all | The firewall port is closed | `sudo firewall-cmd --list-ports` |
| `backup` says permission denied | The backup folder is not the service account's | `sudo ls -ld /var/lib/rekskemma/backups` |
| `restore` says the live database is in use | Something else is connected to it | `sudo -u postgres psql -c "SELECT pid, usename, application_name FROM pg_stat_activity WHERE datname = 'rekskemma'"` |
| `restore` stops half-way | It says "Nothing was changed" if so. Check which databases exist | `sudo -u postgres psql -l \| grep rekskemma` |

To put part B's machine back to plain HTTP: `sudo REKSKEMMA_TLS=off sh install.sh`.
The database update is not undone by that; the copy from B1 is the way back,
with the previous version's code.

## Clean up part A

Restore the snapshot, or:

```bash
sudo systemctl disable --now rekskemma rekskemma-snapshot.timer rekskemma-backup.timer
sudo rm -f /etc/systemd/system/rekskemma.service /etc/systemd/system/rekskemma-snapshot.* \
           /etc/systemd/system/rekskemma-backup.* /etc/rekskemma.env
sudo systemctl daemon-reload
sudo -u postgres psql -tAc "SELECT datname FROM pg_database WHERE datname LIKE 'rekskemma%'" \
    | while read -r d; do sudo -u postgres dropdb "$d"; done
sudo -u postgres dropuser rekskemma
sudo userdel rekskemma
sudo rm -rf /opt/rekskemma /etc/rekskemma-tls /var/lib/rekskemma /tmp/fleet
sudo rm -f /var/lib/systemd/timers/stamp-rekskemma-backup.timer /var/lib/systemd/timers/stamp-rekskemma-snapshot.timer
sudo firewall-cmd --remove-port=8000/tcp 2>/dev/null; sudo firewall-cmd --reload
# PostgreSQL itself is left installed. To remove it as well:
#   sudo systemctl disable --now postgresql && sudo dnf remove postgresql-server && sudo rm -rf /var/lib/pgsql/data
```

## What to send back

Fill this in and attach `a-run-1.log`, `a-run-2.log`, `a-restore.log`,
`a-diagnostics.txt`, `b-update.log` and `b-diagnostics.txt`. The run logs
contain a setup code; it stops working once the first account exists.

```
PART A
Machine and SELinux:                          
A2 plain install ended with "Done":           yes / no
A3 HTTPS came on, checks as expected:         yes / no   (list any that were not)
A4 fingerprint in browser matched installer:  yes / no    Browser: 
A4 session cookie marked Secure:              yes / no
A4 http:// address refused:                   yes / no
A5 check, load and second load as expected:   yes / no
A5 SRV-0101 found by tag in the browser:      yes / no
A6 backup written, restore removed the room:  yes / no
A6 still signed in after the restore:         yes / no
A6 nightly job ran under systemd:             yes / no
A7 temporary password worked, then changed:   yes / no
A8 everything back after reboot:              yes / no

PART B
B2 update ended with "Done":                  yes / no
B2 same address and port, now https:          yes / no
B3 checks as expected:                        yes / no   (list any that were not)
B3 existing account signs in, data intact:    yes / no

Anything changed by hand to get it working (exact commands, in order):

Anything confusing in the installer's or the commands' own messages:
```

## Known, and not part of this test

- **The browser warning** is expected with a certificate made on the machine. A
  certificate of your own removes it:
  `sudo REKSKEMMA_CERT=cert.pem REKSKEMMA_KEY=key.pem sh install.sh`.
- **Backups stay on the same machine.** Copying them elsewhere is not built.
- **Everyone signed in can do everything** until an administrator narrows the
  one group everyone starts in. Permissions are built; trying them out is not
  part of this test.
- **RHEL and its relatives** are put off to the next release.
- **Scanners, label printers and a real ticket system** are not tested here.

## What earlier rounds found

All six rounds ran on Fedora 45 Server with SELinux enforcing, PostgreSQL 18.3
and Python 3.15.3.

- **Rounds 1 and 2:** a dashboard error when two workers took the first snapshot
  at once, tables wider than the page, a listen address forgotten on update, and
  a setup code with a non-ASCII character crashing the comparison.
- **Round 3:** every step passed, including the first clean install of a version
  with accounts, HTTPS, the fleet load, a restore and a reboot. It found:
  - two silent connections stalling the whole app for 30 seconds;
  - a browser locked out after HTTPS was switched back to plain HTTP;
  - the service account able to rewrite commands that root runs;
  - a restore leaving a copy of the database readable by every user while it ran;
  - a certificate kept after the machine's address changed;
  - the Accounts page offering the only administrator changes that are refused.

All were fixed.

- **Round 4:** the update across five database changes passed, and so did the
  round 3 fixes: code owned by root, threaded workers, the renamed cookie, back
  to plain HTTP and in again, the Accounts page. The new screens passed in a
  browser, except that Receive left no trace in the database and was confirmed
  only when repeated in round 5. It found:
  - `restore` failing on Fedora, which will not let even root write to another
    account's file in `/tmp`. The script handed its copy to the database's
    account and then wrote to it. It now writes first. The tests had skipped
    that step; they now run it as root with the same setting switched on;
  - the handoff's own restore command finding no backup, because the shell
    expanded `*` before `sudo`;
  - a certificate that would be replaced whenever an IPv6 address changed.

All were fixed.

- **Round 5:** the restore passed, with the installed command and with this
  handoff's own command line. Its copy was private throughout and none was
  left. The browser stayed signed in. The certificate was kept when the
  installer ran again and when an IPv6 address changed. Nothing was found.
- **Round 6:** a fresh install of 0.1.0, an update to it, and the number in the
  browser all passed. It found that a release asked for by number was always
  downloaded, even when the code beside the installer was that release, and
  that the installer's closing lines suggested a command that cannot work
  while the repository is private. The installer now uses the code beside it
  when it is the release asked for, says plainly when a release cannot be
  downloaded, and suggests nothing.
