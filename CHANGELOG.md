# Releases

What each release holds, what it is known not to do, and how to get to it from
the one before. The newest is first. The number is in the file `VERSION`, at the
foot of the navigation in the app, and in what the installer prints.

Numbers have three parts. Before 1.0, the middle part goes up when a release
changes the database or what people see, and the last part for fixes alone. A
number that ends `-dev` is the code between releases: it is not a release, and
cannot be asked for by number.

## 0.2.0-dev, in progress

Nothing yet beyond 0.1.1.

## 0.1.1, 31 December 2026

The first public release. It is 0.1.0 with what follows.

- **Security headers on every response.** A page may load only what the app
  itself serves, cannot be put in a frame by another site, and is not kept in
  the browser's cache when it is for someone signed in. The app's one script is
  now a file; no page holds a script of its own.
- **Browsers are told to refuse plain HTTP** only where the certificate is one
  they trust: one handed to the installer, or `INVENTORY_HSTS=1` behind a web
  server that provides HTTPS. Never with the certificate the installer makes.
- **A personal project.** The copyright and the name and logo belong to Theron
  Conrey.
- **The label preview's Back link** is an ordinary link.
- The tests keep the two old schemas they need beside them, so they no longer
  depend on the repository's history.

From 0.1.0: run the installer again. There is no change to the database.

## 0.1.0, 31 December 2026

A private release, not published here. It was installed, updated and restored
on one real machine. Everything below is in 0.1.1 too.

### What is in it

- **Stock.** Commodities in bins on shelves in rooms. A bin holds one type.
  Every change is written to a log that cannot be edited.
- **Carts and hand-overs.** A cart is a record of who is responsible for what is
  on it. It is staged for someone and claimed by them.
- **Serialized assets.** Each has a tag, which may be the tag it already
  carries, and is found by tag or serial. Hosts, the parts in them, racks, and
  what leaves for a vendor or for disposal. Data eradication is a rule per room.
- **Base models and reviews.** What a host is expected to hold. A change that
  takes a host outside it is reviewed by a lead; a new base model waits for an
  engineer; a confirmed change needs no review on the next host.
- **Work orders,** paired with tickets in an outside system, and a technician's
  job page that starts from a ticket number.
- **Receiving** against a ticket, an open order, or a delivery nobody ordered.
- **Permissions.** Groups give functions (technician, field logistics, lead,
  engineer) in named rooms or everywhere, and administration for the whole
  installation. An engineer's function can be limited by part and by model.
  The database checks every change; pages offer only what a person may do.
- **Finding things.** One filter bar on every page, a dashboard with trends and
  a drift diagram, and a history of every change.
- **Loading an existing fleet** from one set of files, checked as a whole.
- **Running it.** An installer for Fedora that sets up the database, the
  service, HTTPS, nightly backups, and commands to restore a backup and to get
  back in when a password is lost. It also updates an older installation.

### What it has been run on

One real machine, over five rounds: Fedora 45 Server with SELinux enforcing,
PostgreSQL 18.3 and Python 3.15. The test suites run on PostgreSQL 16.

### Known not to work, or not tried

- **RHEL and its relatives** have never been tried.
- **A scanner, a label printer and a real ticket system** have never been
  tried. Scanning is typing; tickets have only met the test service.
- **A real fleet** has never been loaded; the loader has only seen made-up data.
- **Backups stay on the same machine.** Copying them elsewhere is yours to do.
- **Permissions start open.** Everyone can do everything except administer
  until an administrator narrows the group everyone starts in.
- **A lead who confirms their own base models,** where that setting is on, is
  not held to an engineer's scope.
- The rest is in `ROADMAP.md`.

### Getting to it

- **New:** run the installer. It prints a setup code; the first page asks for it
  and makes the first account.
- **From an earlier copy:** run the installer again. It keeps the settings and
  the database and applies the database changes the older copy lacks, up to
  number 8. Whoever administered still does, through a group called
  Administrators. Nobody gains or loses anything.
- **Demo data** has entries dated in the past and must not become a real
  record. Start real use from an empty database.
