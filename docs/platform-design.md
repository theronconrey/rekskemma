# Ordering, ticketing, inventory and repairs: platform design

Dec 27, 2026

One platform covers ordering, ticketing, inventory and repairs, with the inventory record as the shared source of truth for every step.

## At a glance

![Part lifecycle: nine steps inside one inventory record](lifecycle.png)

The life of a part, from order to the location it leaves to\
Inventory record: the one source of truth\
Order\
Receive\
Stock\
Kit cart\
Move\
staged, then claimed\
Install\
Operate\
Repair\
Exit · record stays at the exit location\
tested and harvested parts return to stock\
back from a vendor\
Orders and tickets: one reference carried on every log entry

A part moves left to right through nine steps, and every step reads and writes the same inventory record. It is kitted onto a cart, and the cart is moved to where the work is, staged by one person and claimed by the next. It ends at an exit location, where its record stays, and it can come back from a vendor. Orders and tickets add a reference to the log; they hold no hardware data of their own.

## Principles

Six rules hold across every part of the platform.

- **One source of truth.** Ordering, ticketing and repairs read and write the same inventory records. None keeps its own copy of what hardware exists or where it is.
- **Identity is separate from position.** Labels carry permanent IDs. An asset is known by its tag: the one it already carries, or one it is given. A wrong tag can be corrected, and the correction is logged. Where something is, and what it is installed in, are links that change.
- **Drift is not an error.** A host that differs from its model is a fact to classify. Every change away from a host’s fingerprint is reviewed, and each difference is taken into a base model or rejected.
- **Approved state is marked.** Every expectation records who approved it and when, so a disagreement always has a reference side.
- **AI proposes, people approve.** AI can suggest, rank and draft. A named person makes each approval.
- **Nothing is deleted.** Items are retired or disposed of, IDs are never reused, and every change goes to an append-only log.

## Ordering

Ordering is partly built. A work order of the receiving kind can list what is due and count what arrives against it. A Receive page takes a delivery in against a ticket, an open order or no order at all, and marks whatever is not on the order.

- **An order is a list of expected lines.** Each line names what is due, how many, and where it is going.
- **Lines can name a part class.** Exact parts often cannot be ordered, so a line can ask for a class and any member satisfies it.
- **Receiving is done against a line.** A scanned arrival is matched to its order. An item with no matching line is held and flagged at the door.
- **Tags are issued at receiving.** A serialized item gets its permanent asset tag. Loose stock goes into a bin by quantity.
- **Shortfalls stay visible.** An order closes when every line is received or cancelled.

What exists today: `receive_asset()` creates the asset and its tag, and `app.reference` records the order number on the log entry.

## Inventory

The inventory is built and tested: a PostgreSQL schema that enforces its own rules, with a web app on top whose screens are waiting for a design review. The schema is `inventory_schema.sql`.

| Record | What it is | Rules the database enforces |
| --- | --- | --- |
| Location | A room, row, section, shelf or rack position, each knowing only its parent | Levels cannot be inverted. A location retires only when nothing active is inside it |
| Rack position | A place for one rack enclosure, laid out along a row | Sits only in a row. Holds one enclosure. Nothing sits under it |
| Exit location | A top-level place that assets leave to: a vendor, resale, a recycler, destruction | Marked as expected back (vendor) or final. Nothing sits under it |
| Bin | A labelled container on a shelf | Holds one type of commodity. Retires only when empty |
| Commodity | A catalog entry, tracked by quantity or by serial, with rack capacity or height in U where it applies | Tracking cannot change once stock exists. Data-bearing commodities must be serialized |
| Cart | A logical container holding any mix of items, with one responsible person | Only that person can change it. Hand-over is staged, then claimed, with contents frozen in between |
| Asset | One serialized item with a permanent tag, vendor, vendor model, serial, condition and owner | In exactly one place: a bin, a cart, installed, or at an exit location. A faulty asset cannot be installed |
| Log | Every change, with who, when and a work reference | Append-only |

### Racks and colo rooms

A room is laid out as rows, and each row as rack positions. The number of rows and positions is a property of the space. A room can hold rows of rack positions and inventory shelves side by side, so a colo cage can keep its own spares.

- **Enclosure.** A rack enclosure is an asset with a capacity in U. It stands at one rack position, and a position holds one enclosure.
- **Devices.** A server or switch has a height in U and is installed in an enclosure at its lowest U. It must fit and must not overlap another device.
- **Parts.** GPUs, drives and memory are installed in a host by slot. Each asset records only its immediate parent; the full path is worked out on read.
- **Moves.** Moving an enclosure to another position moves everything inside it.

A level above the room (site or building) is not modelled.

### Leaving is a transfer to a location

An asset never becomes placeless. Sending it to a vendor, selling it, recycling it or destroying it transfers it to an exit location, and it stays on record there with everything installed inside it. An asset at a vendor location can come back into a bin. An asset at a final location cannot change again.

### Data eradication

The state of the drive decides whether it can leave, wherever the drive is.

- **Recording a wipe.** A wipe is recorded on the drive in the rack, in a server out of the rack, in a bin or on a cart. The log notes where it was.
- **Leaving.** An unwiped drive cannot go to a vendor or a final location. Neither can a server that holds one. Destruction of an unwiped drive needs a second person named as witness.
- **Lapse.** A wipe record ends when the drive next goes into service in a rack.
- **Switch per room.** Each room has a setting for whether eradication is required, on by default. Where it is off, drives leave without a wipe or a witness, and the log marks each exit as unwiped. Turning it on or off is logged.
- **On a cart.** A cart has no location, so an asset on a cart counts as in the room it was last placed in.

## Fingerprints and drift

Each host carries a fingerprint: exactly what its base model says it should contain. Every change away from it is reviewed by a person, who decides each difference on its own. A difference is a fact to decide on, not an error. This is built in the schema and the app, and tested.

The reason is practical. In a bespoke fleet the original part often cannot be ordered, and models change year by year. So the list of acceptable parts is not fixed in advance. It grows as substitutes are validated and accepted.

### The record: a lineage of base models

- **Base model.** The expected contents of one kind of host: an exact count of each part class, and the models accepted for each class.
- **No host-only exceptions.** A host holds exactly what its base model says. A host that legitimately differs moves to a base model that says so, so every difference in the fleet has a name.
- **Lineage.** A base model made from a review has the base the host came from as its parent. The list of base models shows each one, its parent, how it differs and how many hosts are on it.
- **Sprawl is shown, not hidden.** Many base models with a few hosts each is what a real fleet looks like. It is the fleet’s evolution, recorded. The platform shows it and uses AI to help manage the detail.
- **Frozen history.** A base that hosts use cannot be edited; a new base is made from it.

### The matching rule: exact counts and accepted models

- **Part class.** A class says what a part must be functionally, such as 64 GB memory of a given type, and lists the commodities that count toward it.
- **Exact count.** An expectation is one count of a class, such as 8. There are no ranges. A host that legitimately differs moves to a base model that says so.
- **Same model.** Two parts are the same model when their vendor and vendor model match.
- **Accepted models.** Each base model has a list of accepted models per class. It starts with what a person sets up and grows only through accepted reviews.
- **Reach of an acceptance.** A model accepted on one host is valid for every host on the same base model. It is not accepted on sibling base models.

### States

| State | Meaning | What follows |
| --- | --- | --- |
| Within | The class holds exactly the expected count, in accepted models | Nothing |
| Below | Fewer than expected | A review opens, unless the host is still being built |
| Above | More than expected | A review opens |
| Unplanned | Installed parts that no expected class covers | A review opens. The part needs a class before it can be accepted |
| New model | A part in an expected class whose model is not yet accepted | A review opens |

No state blocks the physical work. A host counts as built the first time it fully matches its fingerprint. Before that, missing parts alone open no review.

### Reviews

1. **Opened by the system.** A change that takes a host away from its fingerprint opens a review by itself. A host has one open review at a time, updated if it changes again. A host still being built can ask for one by hand.
2. **Recommended.** AI or a person recommends a decision for each difference, with a reason.
3. **Decided by a person, per difference.** One review can hold a new drive model and an added card, and each gets its own decision. Whoever recommended cannot decide. Nor can the person whose change opened the review, unless the installation allows it.
4. **Exit 1: compatible, same base model.** Offered only for a new model. The model is accepted for every host on that base.
5. **Exit 2: compatible, different base model.** The host moves to a base model that describes it. If one already matches, the lead switches to it and a duplicate is refused. Otherwise the lead names a new one, whose parent is the old base.
6. **Exit 3: rejected.** Needs a note or a ticket link. A replacement request opens, the ticket is told, and the host stays on a put-back list until it matches its base model again. A rejected model is remembered: the next person fitting it is warned, and the work is still allowed and reviewed.
7. **Restored.** If the host goes back to its fingerprint before a decision, the review closes by itself.

A lead decides on one page. It shows each difference with its choices, the base model that already matches if there is one, the put-back list and every base model.

### Approved changes

A base model named in a review starts provisional, and an engineer confirms or rejects the step that led to it. This is built and tested.

- **Provisional.** The host moves to the new base model at once, so the work is not held up.
- **Confirm.** An engineer confirms the step from the old base model to the new one. Every later host making the same change needs no review. Its base model updates by itself when the change is complete, or when its work order closes.
- **Reject.** Needs a reason. The hosts go back to the base model they came from, a replacement request opens for each, and the new base model is retired.
- **One person.** An installation with a single user can confirm its own base models at once.

### Worked example

This sequence was run as a test against the schema.

1. Two servers on one base are built: 2 WD drives and 1 GPU each. No review opens during the build.
2. A WD drive is swapped for the same WD model. It is a repair, with no review.
3. A WD drive is swapped for a Seagate for the first time. A review opens.
4. An AI account recommends accepting. It cannot decide. A person accepts, and Seagate becomes an accepted model for the base.
5. On the second server a WD drive is swapped for a Seagate. It is a repair, with no review.
6. A network card is added on its own. A review opens and is rejected with a ticket link. A replacement request stays open until the card comes out.
7. The card is added again and accepted. The host moves to a new base model, gen1 with NIC. A second host given the same card is switched to that base, and a duplicate base is refused.
8. A GPU is removed on its own. A review opens. Putting the same model back closes it as restored.

The natural systems behind this design, and what was learned from them, are in the section Biological comparisons and lessons learned.

## Biological comparisons and lessons learned

Five biological models shaped how the platform handles hardware drift, because each one tracks constant change without treating every change as a fault. They guided the design; they are not evidence that it works.

### The comparisons

| Natural system | What it does | What we took |
| --- | --- | --- |
| [Flu surveillance](https://www.cdc.gov/flu/php/viruses/change.html) | Small changes accumulate constantly (drift); a major change is rare (shift). [WHO reviews twice a year](https://www.who.int/teams/health-product-policy-and-standards/standards-and-specifications/norms-and-standards/vaccine-standardization/influenza) and updates vaccine strains when the evidence calls for it | Tell drift from shift, and re-baseline on a schedule |
| [Virus lineage naming](https://pmc.ncbi.nlm.nih.gov/articles/PMC10847047) | New lineages are proposed by the community, designated by curators and updated as data arrives | Name variants as they recur, and promote them |
| [Allostasis](https://pmc.ncbi.nlm.nih.gov/articles/PMC4166604) | The defended level of a variable changes as conditions change: stability through change | Let the expectation itself move, with approval |
| [DNA mismatch repair](https://pmc.ncbi.nlm.nih.gov/articles/PMC4600670) | In E. coli the new strand is briefly unmarked, so repair corrects it and keeps the marked parental strand | Mark the approved side, so a disagreement has a reference |
| [Immune danger theory](https://pmc.ncbi.nlm.nih.gov/articles/PMC3443751) | Responses are triggered by danger signals, not by foreignness. The theory is contested | Rank drift by signs of harm, not by difference |

### Three proposals

The comparisons produced three proposals. Two are in the schema and one is designed. Proposal B began as tolerance bands with count ranges. The ranges were removed, and a substitute part is now accepted through a review instead of being declared equivalent in advance.

| Proposal | Drawn from | The idea | Stage |
| --- | --- | --- | --- |
| A. Lineage of base models | Virus lineage naming, DNA mismatch repair | Each host is on a base model. A host that legitimately differs moves to a new base whose parent is the old one, so the fleet’s variation is a family tree | Built |
| B. Exact counts and accepted models | Allostasis | An expectation is an exact count of a part class. A new model is reviewed once, then accepted for every host on that base | Built |
| C. Triage by danger | Immune danger theory, flu surveillance | Rank drift by signs of harm, and review tolerated drift on a fixed cycle | Designed |

### Lessons learned

1. **Change is the normal state.** A host that differs from its model is a fact to classify. It is not a fault by default.
2. **Equivalence is earned, not assumed.** The first swap to a new model is reviewed. Once accepted, that model swaps freely on every host of the base. Count ranges were tried and removed, because they let adds and removes pass without a review.
3. **A disagreement needs a marked reference.** The approved expectation is the marked side. Biology has no approver, so the platform adds one, and a change proposed by AI needs a different account to approve it.
4. **Recurring change is named once.** In the test, a second host with the same added card was switched to the base made for the first.
5. **A baseline needs a review cycle.** Flu strains are reviewed twice a year. No cycle is set here yet.
6. **Difference is a weak signal of harm.** Drift should be ranked by fault signals, data-bearing parts and firmware. This is designed, not built.

### Where the comparisons stop

- **Analogy, not proof.** None of these models shows that the design works at scale. Only use will.
- **Contested theory.** Immune danger theory is disputed, so proposal C rests on the weakest of the five.
- **Hardware does not reproduce.** Nothing in these models predicts which variants will recur. The platform records them only when they do.

## Ticketing

Break-fix and other work is recorded as a work order and paired with an issue in the company’s ticket system. The platform is not a ticket system: a job starts from a ticket that lives somewhere else. The work order, a small ticket interface and the technician’s job flow are built and tested against a stand-in ticket service. No connector to a real ticket system is built.

- **Linked, not separate and not just tagged.** The ticket system stays the place people manage work. The platform stays the truth about hardware. A work order joins the two.
- **A work order is a record of work, not of hardware.** It holds a kind, a title, a state, an optional subject asset, and the outside system, key and URL. It holds no copy of where things are or what they contain.
- **The ticket system is swappable and optional.** The record names which system holds the paired issue, so Jira or ServiceNow fits the same slot. With no ticket system, the work order stands alone.
- **One direction per fact.** Hardware facts flow from the platform to the ticket. Work status flows from the ticket to the platform.
- **The log is the work’s history.** While a work order is in effect, every change is linked to it, so the work done under it is one query.
- **Closing needs evidence.** Done requires nothing left in carts for the work, every line installed, every target verified and the subject host within its expectation.
- **Block or warn is a choice.** A forced close is allowed and writes what was still open to the log.

One record covers every kind of work: break-fix, project install, receiving, decommission and audit. Each maps to whatever issue type the company uses.

### The ticket interface

The platform knows four things about tickets: fetch one, post an update, open one, and ask whether it is closed. That interface is one file, `app/tickets.py`. A real connector must pass the same contract tests the stand-in passes. With no ticket system configured, work orders stand alone.

### The job flow

This is the technician’s page, built for a laptop on a cart.

1. The technician types a ticket number. The platform fetches the ticket and opens a work order for its host, or reopens the one already there.
2. One form records what was done: a swap, an add or a remove, by asset tag or serial.
3. The page says what the record now shows: a repair, a review opened for a lead, or a host still waiting to be put back.
4. The ticket gets a line for each step. If the ticket system is down, the record still stands and the page says the ticket was not updated.
5. Fitting a model a lead has rejected gives a warning with the reason. The work still goes through.

The flow covers repairs, adds and removes on a host, and fitting a host in a rack. Where no ticket system is connected, a job starts from the host itself and is finished on its own page. An emergency “take a held spare now” path is not built.

## Project installs

A project install is a work order with two lists, and its progress is derived from scans, so visibility no longer stops at the warehouse. This is built in the schema and tested.

- **What it needs.** Lines, each a quantity of a commodity or of a part class.
- **What it builds.** Targets, each a host of a given base model at a location.

| Stage | What the platform saw |
| --- | --- |
| Received | The item came in at the door under the project |
| Reserved | It is in a bin, held for the project |
| Kitted | It is in a cart built for the project |
| Staged | The cart has been offered for hand-over |
| Claimed | The install team has taken the cart over |
| Installed | The asset is installed, or the loose stock used, under the project |
| Verified | The target host is within its expected fingerprint |

The project is done when every line is installed and every target is verified.

### Reservation

- **Held on arrival.** Stock received under a project is reserved for it automatically.
- **Other work cannot take it.** Taking it with no work order in effect is refused as well.
- **Borrowing needs a second person.** Break-fix can borrow from a project with a named approver other than the borrower. The loan shows as a shortfall on the project.
- **The hold follows the stock.** Reserved stock moved to another bin stays reserved.
- **Released at close.** Anything still held when the work closes is released.

### Worked example

This sequence was run as a test against the schema.

1. A project needs 2 servers, 4 memory modules, 2 drives and 10 cables, and builds 2 hosts. Everything is received and held for it.
2. A break-fix job tries to take a cable and a memory module. Both are refused.
3. With approval it borrows one of each. The project shows a shortfall of 1 cable and 1 module.
4. The warehouse builds the kit in a cart and stages it. The install team claims it.
5. The hosts are installed. One is verified; the other is short a module, so it is installed but not verified.
6. Closing the project is refused, naming 2 lines not fully installed and 1 target not verified.
7. The missing parts arrive and are installed. Both hosts verify and the project closes.

## Repairs

A repair is eight steps that read and write the same inventory records. Five are supported by the schema today; detection, software remediation and verification are not built.

1. **Detect.** A checker on each machine reports faults and the hardware it sees. Not built. The table for its reports exists: `asset_observations`.
2. **Compare.** Reports are checked against the records, and contents against the host’s expectation. Built: `asset_discrepancies` and `host_drift`.
3. **Remediate in software first.** Try the fixes that need no hands. Not built, and outside the inventory.
4. **Isolate the part.** Mark the specific asset faulty. Built: `set_asset_condition()`.
5. **Dispatch.** The repair request carries location, rack and slot from the same records. The data is built in `asset_whereabouts`; the work order names the host.
6. **Swap.** The faulty part comes out and a tested one goes into the same slot in one step. The same model, or a model already accepted for the base, is a repair: the fingerprint is maintained and nothing is reviewed. Built. A faulty asset cannot be installed again.
7. **Verify.** The checker confirms the host is whole before it returns to service. Not built.
8. **Account for the old part.** Transfer it to a vendor or a final exit location, or return it to stock graded used. A data-bearing part needs a recorded wipe first, or destruction with a witness, where the room requires eradication. Built.

Changing what a host holds is a remove, an add, or both. A swap to a model that is not yet accepted is recorded as a remove and an add, and it opens a review. So does an add on its own, such as a new card, and a remove on its own. Every change to a host is listed in `host_changes` as a repair, a remove or an add.

The decision about what to do next is a stage in this flow. It has no separate data of its own.

## Where AI fits

AI takes the judgment work that earlier platforms left to hand-written rules, and a person keeps every decision.

### What AI does

- **Proposes part classes.** It reads part data and suggests which parts are functionally equivalent.
- **Manages base models.** It spots base models that are near-duplicates and hosts that fit an existing base, so the lineage stays readable as it grows. Designed, not built.
- **Ranks drift.** It orders drift by likely harm and states its reasoning.
- **Drafts the change.** It drafts the decision for a person to make.
- **Recommends on reviews.** It recommends a decision for each difference in an open review, and a name for a new base model, with its reason. This is built: the recommendation is stored with the review.

### Limits

- **AI proposes, a person approves.** This is enforced: whoever recommends on a review cannot decide it, and a change marked as AI-proposed cannot be approved by the account that proposed it.
- **Every proposal is logged.** The log shows the origin, the account and the reason.
- **Data-bearing parts and firmware.** A drive can change with no review today, through an accepted model or a confirmed step. An earlier rule against automatic approval for these parts is set aside, and will be looked at again in a future release.
- **AI runs under its own named account.** The separation rule depends on sign-in, which is built: each account has its own password.

## Who it is for

The platform is for a single company that owns its hardware, and it is open source, so the design leaves room for environments other than the first one. It is designed around the functions people hold, not their job titles. How the work is described here is belief until people who do it have been watched using it.

- **Field and central functions.** Work is split by function, not by job title. Field functions are done at the rack and in stock rooms; central functions are done from a desk. How many people hold each differs by installation.
- **Permissions.** Everyone who signs in can read everything. To change something, one of a person's groups must give the function it needs, in the room it happens in. There are four functions: technician, field logistics, lead and engineer. A group covers named rooms, or everywhere. The check sits on the log, so it holds whichever screen or script makes the change. An installation starts with one group that gives everything everywhere, until an administrator narrows it. Groups are held locally; a directory comes later.
- **Three behaviours that may be new.** Scanning, carts as named custody, and a stricter meaning of done. Where an installation does not work this way already, each is a risk to adoption.
- **The measure.** Records match reality, and technicians are not slowed down.

## Dashboard

One page shows stock, the fleet and drift, now and over time. It is built and tested.

- **Stock by room.** What is available in each location.
- **Fleet and parts.** Hosts by base model, and parts by vendor model.
- **Drift by week.** Repairs, adds and removes, and reviews opened, accepted, rejected, restored and followed.
- **Trends.** A snapshot is taken once a day, so each measure can be followed over time.
- **Drift diagram.** A flow diagram traces hosts moving between base models over the last eight weeks.

## Installing and signing in

One command installs the platform on Fedora or RHEL, and the same command updates it. Both are built, and tested on one real machine.

- **Installer.** It sets up PostgreSQL, a service account, the app as a system service, a daily snapshot timer and a nightly backup timer. It remembers the address and port it was given. The code it installs belongs to root, so the service account can run it but not change it.
- **Database updates.** The schema carries a version. The installer applies the numbered migrations an older database needs, and the app refuses to run on a schema older than it expects.
- **HTTPS.** When it listens beyond its own machine the installer switches HTTPS on, with a certificate made there or one supplied. A certificate made there is replaced when it nears its end or the machine’s name or address changes.
- **First account.** The installer prints a setup code. Whoever enters it makes the first account, which is an administrator.
- **Accounts.** Accounts are local and have passwords. Five failed sign-ins lock an account for five minutes.
- **Administrators.** An administrator makes accounts, resets passwords and changes settings. Each of those acts is logged.
- **Backups and recovery.** A backup is taken each night and the newest 14 are kept, on the same machine. A restore keeps the database it replaces. Root on the server can give any account a new temporary password.
- **Administration and the engineer's scope.** Administration is a function a group gives, for the whole installation, and there is always at least one administrator. A group that gives the engineer function can be limited to some parts and some host models. A page offers only the changes the person may make there, and says why when it offers none.

## Status

Eleven areas are built and tested, and four exist in the schema only. One installation runs on Fedora 45 with PostgreSQL 18.3. Nothing has run on RHEL, on a real scanner or printer, or against a real ticket system. Everything not yet built is listed in `ROADMAP.md` in the repository, and only there.

| Area | Stage | Note |
| --- | --- | --- |
| Locations, bins, loose stock and carts | Built | Schema and web app, tested |
| Serialized assets, with vendor and vendor model | Built | Schema tested. The asset page is reworked around one next step; no screen yet for vendor fields |
| Fingerprints: lineage, exact counts and accepted models | Built | Schema and app tested. A host holds exactly what its base model says |
| Reviews of changes to a host | Built | Schema and app tested: three exits decided per difference, replacement requests and remembered rejections |
| Approved changes | Built | Schema and app tested: provisional base models, and an engineer’s confirm and reject |
| Repair, remove and add history per host | Built | Recorded through the technician’s job page and shown there; tested |
| Work orders, paired with an outside ticket | Built | Schema and app tested. A technician starts a job from a ticket number. The ticket interface is tested against a stand-in |
| Project installs and reservation | Built | Schema tested. The work order page is reworked around one next step |
| Dashboard, daily snapshots and the drift diagram | Built | Schema and app tested, on demo data |
| Sign-in, accounts and administrators | Built | Schema and app tested. In use on one real machine |
| Installer and database updates | Built | Tested here and on Fedora 45: a first install, a repeat run, a reboot and an update across a schema change |
| Rack positions and rack units | Schema only | Tested with racks, servers, a switch, GPUs and drives |
| Exit locations for vendors, resale, recycling and destruction | Schema only | Tested; the app creates them behind its existing forms |
| Data eradication: wipes in place and the per-room switch | Schema only | Tested |
| Reported hardware and discrepancy list | Schema only | Tested; nothing collects the reports yet |

## Decisions

Every decision is kept in one list, `docs/decisions.md` in the repository: five still open, eleven made provisionally with their current behaviour, and those the project's owner has settled.

## Sources

Twenty pages were opened and read: nine for this document, in the first table, and eleven on how large operators and existing tools track hardware, in the second. NIST SP 800-88 is named by AWS and Microsoft but was not itself reviewed.

| Source | Publisher | Used for |
| --- | --- | --- |
| [How flu viruses can change: drift and shift](https://www.cdc.gov/flu/php/viruses/change.html) | CDC | Drift versus shift |
| [Influenza vaccine standardization](https://www.who.int/teams/health-product-policy-and-standards/standards-and-specifications/norms-and-standards/vaccine-standardization/influenza) | WHO | Twice-yearly review of vaccine strains |
| [Automated agnostic designation of pathogen lineages](https://pmc.ncbi.nlm.nih.gov/articles/PMC10847047) | McBroome and others, Nature Microbiology, 2024 | Pango lineage proposal and designation |
| [Clarifying the roles of homeostasis and allostasis](https://pmc.ncbi.nlm.nih.gov/articles/PMC4166604) | Ramsay and Woods, Psychological Review, 2014 | Allostasis and moving set points |
| [New insights into the mechanism of DNA mismatch repair](https://pmc.ncbi.nlm.nih.gov/articles/PMC4600670) | Reyes and others, Chromosoma, 2015 | Strand discrimination in E. coli |
| [The danger theory: 20 years later](https://pmc.ncbi.nlm.nih.gov/articles/PMC3443751) | Pradeu and Cooper, Frontiers in Immunology, 2012 | Danger theory and its mixed reception |
| [Making Facebook self-healing](https://engineering.fb.com/2011/09/15/data-center-engineering/making-facebook-self-healing/) | Meta Engineering, 15 September 2011 | Automated remediation, flag for part replacement, check after repair |
| [How Facebook keeps its large-scale infrastructure hardware up and running](https://engineering.fb.com/2020/12/09/data-center-engineering/how-facebook-keeps-its-large-scale-infrastructure-hardware-up-and-running/) | Meta Engineering, 9 December 2020 | Software remediation before a repair ticket |
| [Software and hardware remediations at Meta](https://atscaleconference.com/software-and-hardware-remediations-at-meta/) | @Scale | Detection checks feeding remediation |

How operators and existing tools track hardware:

| Source | Publisher | Used for |
| --- | --- | --- |
| [Data center controls](https://aws.amazon.com/compliance/data-center/controls/) | AWS | Central inventory system, tracking after procurement, media decommissioning |
| [How data center security works](https://blog.google/inside-google/infrastructure/how-data-center-security-works/) | Google | Drive tracking by barcode and asset tag, erase and destruction |
| [Data center circularity](https://datacenters.google/circularity) | Google | Components harvested for reuse, 2024 figure |
| [Datacenter asset management](https://learn.microsoft.com/en-us/compliance/assurance/assurance-datacenter-asset-management) | Microsoft | Receiving, tagging, ownership, classification, transport custody, end-of-life media |
| [Circular datacenter infographic](https://datacenters.microsoft.com/wp-content/uploads/2025/04/Circular-Datacenter-Infographic-Final.pdf) | Microsoft, 2025 | Circular Centers and 2024 reuse figures |
| [Facebook Ops: each staffer manages 20,000 servers](https://datacenterknowledge.com/archives/2013/11/20/facebook-ops-staffer-manages-20000-servers) | Data Center Knowledge, 20 November 2013 | Components tracked by serial number, failure data |
| [How Facebook deals with PCIe faults](https://engineering.fb.com/2021/06/02/data-center-engineering/how-facebook-deals-with-pcie-faults-to-keep-our-data-centers-running-reliably/) | Meta Engineering, 2 June 2021 | Automated remediation, repair tickets, repair history |
| [Production monitoring of optics in Meta datacenters](https://designthesolution.org/wp-content/uploads/2025/09/final-production-monitoring-of-optics-in-meta-datacenters-anju-john-susu-he-absar-ulhassan-qing-wang-chet-powers.pdf) | John, He, Ulhassan, Wang and Powers | Asset database updated from switch-port serials |
| [Automating datacenter operations at Dropbox](https://dropbox.tech/infrastructure/automating-datacenter-operations-at-dropbox) | Dropbox, 16 January 2019 | Validation of new and repaired servers |
| [Hardware asset inventory guide](https://netboxlabs.com/docs/learn/guides/hardware-asset-inventory) | NetBox Labs | Device and device-type model, status values, discovery |
| [Hardware State Manager API](https://cray-hpe.github.io/docs-csm/en-16/api/smd) | HPE Cray | Inventory by location and by part, Redfish discovery |
