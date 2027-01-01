# Roadmap

As of 28 December 2026. Ordered by what stops the next group of people from
using rekskemma, not by size. There are no dates: a stage is finished when its
gate is met.

| Stage | Goal | Gate |
| --- | --- | --- |
| [Now](#where-it-stands) | A working core, installed on one real machine | Met |
| [1](#stage-1-safe-for-a-few-trusted-testers) | Safe for a few trusted testers | It can sit on a network without passwords crossing it in the clear, and holds real records |
| [2](#stage-2-ready-for-people-who-did-not-build-it) | Ready for people who did not build it | Each person can do their own work and nothing else, and the main job of every kind of person has a screen |
| [3](#stage-3-ready-to-go-public) | Ready to go public | A stranger can install a tagged release with one command and the name is protected |
| [4](#stage-4-the-larger-ideas) | The larger ideas | Each is its own decision |

## Where it stands

Built and tested:

- Inventory, carts and hand-overs, serialized assets, racks, exits, data eradication.
- Asset tags: an item keeps the tag it already carries, and is found by it.
- Loading an existing fleet from one intake format, checked as a whole and loaded in one step.
- Base models with no host-only exceptions, repairs, and reviews with three exits decided per difference.
- Approved changes: a lead proposes a base model, an engineer confirms or rejects the step, and a confirmed change needs no review on the next host.
- The technician's job page, from a ticket number, and a small ticket interface.
- A dashboard, daily snapshots for trends, and a drift diagram.
- Local accounts with passwords, a setup page, and rules on a screen.
- Permissions by group: four work functions by room, administration for the whole installation, and the engineer's scope by part and model.
- One filter bar on every page, a frame that folds on a phone, and the bin, cart, asset and work order pages reworked around one next step.
- Receiving against a ticket, an open order, or no order at all.
- An installer that also brings an older database up to date.
- The Fjord brand, the Apache License 2.0 for the code, and terms for the name and logo.

One real machine has been installed, updated across eight database changes, and
restored from a backup, over five rounds: Fedora 45, SELinux enforcing,
PostgreSQL 18.3, Python 3.15. Round 5 found nothing.

## Stage 1: safe for a few trusted testers

**Goal:** early testers using it on a trusted network, with real records.

- [x] **HTTPS, set up by the installer.** Switched on whenever it listens beyond the machine, with a certificate made there or one of your own.
- [x] **Try HTTPS on a real machine.** Passed in round 3 on Fedora 45 with SELinux enforcing; the fingerprint matched in Firefox.
- [x] **A fresh install of the current version on a real machine.** Passed in round 3, ending at the setup page.
- [x] **Recovery when the only administrator's password is lost.** `recover NAME`, run as root on the server.
- [x] **A backup and restore procedure.** A nightly backup, and `backup` and `restore` commands. Built and tested here.
- [x] **Try a restore once on a real machine.** Passed in round 3, by hand and under the nightly timer.
- [x] **Check the round 3 fixes on a real machine.** Passed in round 4 on Fedora 45, with the update across five database changes and the new screens. One failure: the restore.
- [x] **Check the restore fix on a real machine.** Round 4 found `restore` failing on Fedora, where not even root may write to another account's file in `/tmp`. Fixed, and the tests now run that step as root with the same setting on. Passed in round 5: the restore worked, its copy stayed private throughout, the browser stayed signed in, and the certificate was kept through a changed IPv6 address.
- [x] **Bring `docs/platform-design.md` up to date.** Done 28 December 2026, when the design, this roadmap and the decisions were given one job each.
- [ ] **Start real use from an empty database.** The demo data has backdated entries and must not become the real record.
- [x] **A way to load an existing fleet, with AI doing the mapping.** Real use starts with hardware that is already installed. There will be no bridge per CMDB or DCIM product. Three parts: one written description of what goes where, that an AI can follow; one intake format; and a loader that checks a file, reports what it would do, and loads it through the same rules as everything else. Each distinct configuration found becomes a base model for an engineer to sort. Built: the guide and format are in `docs/fleet-load/` and the loader is `app/fleet_load.py`.

## Stage 2: ready for people who did not build it

**Goal:** technicians, field logistics, leads and engineers doing real work, each seeing what is theirs.

Permissions come first, because most of the rest depends on them.

- [x] **Permissions by group, place and function.** Four functions, given by groups, in named rooms or everywhere. Checked by the database when a change is logged. Reading is open to all.
- [x] **Show only what a person may do.** Each page offers only the changes the person's groups allow in that room, and says why when it offers none. The database still decides what happens.
- [ ] **Check the catalogue in the database.** Part classes and what a base model expects write no log entry, so the app checks them and the database does not.
- [x] **The engineer's confirm and reject, scoped by part and by model.** A group that gives engineer can be limited to some parts and some host models; none listed means any. The database refuses a step outside the scope and says which part or model. The plan and what was checked: `docs/plans/admin-and-engineer.md`.
- [ ] **A lead who confirms their own base models, where that setting is on, is not held to an engineer's scope.** The scope is checked when a step is confirmed or rejected on its own, not when a review confirms it at once.
- [ ] **Should a new vendor model count as the part a step concerns?** Today a step that only brings in a new model changes no count, so it needs the host model in scope and no part.
- [x] **Administration as a function granted to a group.** The flag on the account is gone. An update moves every administrator into an Administrators group, and no change may leave the installation without one. The plan and what was checked: `docs/plans/admin-and-engineer.md`.

Then the work that still has no screen:

- [x] **Field logistics: receiving against a ticket or project,** including a delivery with no order. A Receive page: start from a ticket, an open order or nothing; receive item after item against the lines; what is not on the order is taken in and marked. The plan and what was checked: `docs/plans/receiving.md`.
- [ ] **Field logistics: telling technicians when material has arrived.**
- [x] **Technician: installs in the job flow.** A host fitted in a rack is recorded from the job page, with its unit.
- [ ] **Technician: take a held spare now and decide afterwards,** for a lone worker in an outage.
- [x] **Technician: start a job from a host** when there is no ticket system. The job is finished from its own page, once nothing from it is still in hand.
- [ ] **Lead: the queue of entries that were allowed but flagged.**
- [x] **Engineer: a page for base models.** A list by host model, and a page for each with what it holds, the models accepted and rejected, the changes to and from it, and its hosts.
- [ ] **Engineer: a look at each base model on a fixed cycle.** The design calls for it; no cycle is set.
- [x] **Administrator: a screen for each room's wipe rule.** On the room's page, changed by an administrator and logged. The database refuses anyone else.

And the older screens:

- [x] **Name an asset by its tag everywhere.** Pages name a host, and its rack, by tag. A ticket gets the tag and the serial, since it is read outside rekskemma. Parts in a repair note are still named by serial, which is what a technician scans.
- [x] **A way to correct a tag.** From the asset's page; the old and new tags go on its history.
- [x] **One table of what is installed on a host's page,** with each row marked expected, not expected or a new model, a row for each missing part, and too many of one part said on the whole group.
- [x] **A frame for wide screens.** A rail down the left with an icon and a label for each place and a freshness card; a strip across the top that stays put and holds search and the page's filters. Narrow screens keep the wrapping row of words.
- [x] **One filter bar on every page.** Room, person, period and retired, the same bar everywhere. A selection applies on every screen where it means something, follows you between pages and views until cleared, and each page says in one line which selections are narrowing it. A single thing that has been opened is never hidden. The plan and what was checked: `docs/plans/filter-bar.md`.
- [x] **The frame on a phone.** The menu and the filter bar fold away, each behind one control, with scripts off. The page starts within 200 pixels of the top, where it was past 400. The plan and what was checked: `docs/plans/phone-frame.md`.
- [ ] **The list of people in the filter bar** is read from the whole log on every page. Fine at a few thousand entries; a large log wants an index or a kept list.
- [x] **Rework the older screens** for bins, carts, assets and work orders. Each now runs: what it is, one next step, what is in it, other changes folded, history. The plan and what was checked: `docs/plans/older-screens.md`.
- [ ] **Screens for what exists only in the schema:** rack positions and rack units, exit locations, and the vendor and vendor model of an asset.
- [ ] **Project installs: push progress to the ticket,** and stop a commodity line and a class line from both counting the same part.
- [ ] **Check the design with people who do the work.** How the work is described rests on one person's account.

And two checks put off from stage 1:

- [ ] **Load a real fleet once.** The loader has only seen made-up data, and no AI has yet been handed the guide and a real export.
- [ ] **An install on RHEL or a relative.** The request for PostgreSQL 16 there has never run. Until it has, Fedora is the only system rekskemma is proven on.

## Stage 3: ready to go public

**Goal:** a stranger finds the repository and succeeds with it.

- [ ] **Have the trademark policy read by a lawyer, and consider registering the name.** The policy states terms; registration gives them force.
- [ ] **Search for existing uses of the name.**
- [x] **The copyright holder.** A personal project: Theron Conrey holds the copyright and the name and logo.
- [x] **A release number, and an installer that can install one.** The number is in `VERSION`, at the foot of the navigation and in what the installer prints. `REKSKEMMA_VERSION=0.1.0` installs that release by its tag. `CHANGELOG.md` holds the notes.
- [ ] **Run the tests on GitHub on every push.** There is no CI today; the tests run only where the code is written. A workflow would run the sixteen app suites, the seven database scenarios and the installer test on GitHub's Ubuntu runner, which carries PostgreSQL 16. It would not cover Fedora, SELinux or a real browser. Worth having before the repository is public.
- [x] **Release 0.1.0,** privately, on 31 December 2026, after six rounds on a real machine.
- [x] **Security headers,** and no inline script anywhere, for 0.1.1.
- [x] **Release 0.1.1 and make the repository public,** on 31 December 2026. The main branch has moved on to `0.2.0-dev`.
- [ ] **Try the one-line install and a release by its number on a real machine.** Both work from the public address with the system steps skipped, which is as far as they can be run where the code is written. The handoff's part 2 is the real try.
- [ ] **An RPM package.** The native way to ship on RHEL and Fedora, for organisations that will not pipe a script into a root shell.
- [ ] **A container image.** The easiest way to try it.
- [ ] **Run the test suites on PostgreSQL 17 and 18.** It works on 18; the suites have only run on 16.
- [ ] **Let an installation hide the parts it does not use.** Hand-overs, wipes, tickets, and reviews with base models as one unit.
- [ ] **A contributor guide,** including how changes to the schema become migrations.

## Stage 4: the larger ideas

Designed or discussed, not started. Each needs its own decision before it is built.

| Idea | What it would do | Depends on |
| --- | --- | --- |
| Sign-in through a directory | Accounts and groups come from LDAP or single sign-on; the setup account can be switched off | Permissions |
| Detect, remediate and verify | The three steps of the design's eight-step repair that are not built: a checker on each host reports faults and what it sees, fixes that need no hands are tried first, and the host is confirmed whole before it returns to service | A checker on each host |
| Capture changes made by others | Compare what a host reports about itself with the record, so work by a colo operator's own staff is caught | The same checker |
| Compare parts nested deeper | A host is compared on the parts installed directly in it. A part inside a part is not checked | A decision on how deep |
| AI proposes part classes | Read part data and suggest which parts are functionally equivalent | Real part data |
| A level above the room | Optional labels such as site, metro or region, for finding things. Not needed for moving them | Demand from a second installation |
| AI to manage base models | Group the base models a first load produces; spot near-duplicates as they multiply | Real fleet data |
| Triage reviews by danger | Rank open reviews by fault signals, data-bearing parts and firmware | Fault data |
| A real ticket connector | Jira or ServiceNow, passing the same contract tests as the stand-in | A system to test against |
| Scanning and label printing | Proven on real hardware | A scanner and a printer |
| Ordering | Purchase orders tied to receiving; restocking from consumption; a kit list per kind of host | Receiving |
| Wipe and destruction evidence | Wipe automation reports its result; a destruction certificate is held against each drive | A reporting route for automation |
| A stricter rule for data-bearing parts and firmware | Hold a drive or firmware change for a person even when the model is accepted or the step is confirmed. Allowed with no review today | A decision on what the rule should be |
| Accepting a model across a family | A model accepted on one base model is accepted on its siblings | A decision on how strict to be |

## Decisions

Five questions are still open and change what gets built. They are kept, with
every choice already made, in [`docs/decisions.md`](docs/decisions.md).

## How this file is kept

Three files, one job each. [`docs/platform-design.md`](docs/platform-design.md)
says what the system is and lists only what is built.
[`docs/decisions.md`](docs/decisions.md) holds every decision. This file is the
only list of what is left to build.

An item is ticked when it is built and tested, and a stage's gate is marked met
when someone has checked it on a real machine. Items move between stages when
priorities change; the reason goes in the commit message.
