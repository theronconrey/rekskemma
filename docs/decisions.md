# Decisions

As of 28 December 2026. Every choice about rekskemma is recorded here and
nowhere else: 5 are open, 11 are provisional and 27 are decided.

- `docs/platform-design.md` says what the system is and why.
- `ROADMAP.md` says what is left to build.
- This file says what was chosen, and what still has to be.

## Open

These change what gets built.

| # | Question | Where it stands | Blocks |
| --- | --- | --- | --- |
| 1 | Is a new vendor model accepted by a lead final, or does it wait for an engineer the way a new base model does? | Final today | The engineer's scope, stage 2 |
| 2 | Are optional parts hidden by switches, or are they screens that can be ignored? | Nothing is hidden | Hiding unused parts, stage 3 |
| 3 | Do the hardware-owning team and the manager or auditor need anything for a first release? | Read-only views are assumed to be enough. Little is known about either | Stage 2 screens |
| 4 | Is logging an administrator's acts after the fact enough once more than one person uses an installation? | Every act is logged; nothing is barred | Permissions, stage 2 |
| 5 | When is the gap for changes made by a colo operator's staff worth closing? | Accepted for now. It is the largest known way for the record to drift | The checker, stage 4 |

## Provisional

Chosen so the build could continue. Each can change without reworking the rest.

| Decision | Current behaviour |
| --- | --- |
| When a host counts as built | The first time it fully matches its fingerprint. Before that, missing parts open no review, but a wrong model or an unexpected part does |
| Reviews per host | One open review at a time, updated if the host changes again |
| When a wipe record lapses | When the drive next goes into service in a rack |
| Destruction witness where eradication is not required | Not required |
| Moving a drive from a strict room to a lax one | Allowed, and it can then leave unwiped |
| Company-wide eradication default | None; the switch is per room and starts on |
| Asset owner at receiving | Optional |
| Where used cables went | A note on the log, not a rack position |
| Reach of an accepted model | The base model it was accepted on. A sibling base model reviews it again |
| Data-bearing parts and firmware changing with no review | Allowed. An accepted drive model swaps with no review, and a confirmed step moves a host with no review, drives included. The earlier rule, no automatic approval for these parts, is set aside. To be looked at again in a future release (decided 27 December 2026) |
| Who may decide a review | Not whoever recommended. Not the person whose change opened it, unless the installation allows self-review |

## Decided

Settled by the project's owner. The ones about who does what come from four
review rounds on 27 December 2026.

**Scope**

- **One company, one owner.** rekskemma is for a single company that owns its
  hardware. It is open source, so an installation uses the parts it needs.
- **Ticketing is outside.** A job starts from a ticket that lives in another
  system. rekskemma is not a ticket system.
- **Licence.** The code is under the Apache License 2.0. The name and logo are
  reserved; see `TRADEMARKS.md`.
- **Screens are not shown to users before they are built.** Feedback is gathered
  in the weeks after a release. The cost is that the first people to use a
  screen are the first to judge it.
- **Keep it light.** Do not build process on top of drift that can be tracked.

**Base models and reviews**

- **A repair is a remove and an add.** The same vendor and vendor model is a
  repair and is not reviewed. Any other change is.
- **Exact counts, no host-only exceptions.** A host that legitimately differs
  moves to a base model that says so.
- **AI recommends, a person approves.**
- **A lead proposes a base model; an engineer confirms or rejects it.** There is
  no merge step, because a duplicate is already refused.
- **Confirm approves the step** from one base model to another. Any host making
  the same change afterwards needs no review, and its base model updates by
  itself when the change is complete.
- **Reject comes with a reason and is a revert.** The hosts go back to the base
  model they came from and are tagged to be put back.
- **Put-backs are new tickets,** not a list someone chases.
- **First load.** An engineer sorts the base models an existing fleet produces,
  with AI proposing groups.
- **No bridge per source system.** rekskemma does not write an importer for each
  CMDB or DCIM product. It publishes one clear description of what goes where,
  and AI maps whatever a company has into it (28 December 2026).

**People**

- **Permissions are by group, place and function together.**
- **A place is a room.** A group covers named rooms, or everywhere, which
  includes rooms made later (29 December 2026).
- **Everyone can read everything.** A person with no rights in a room can still
  find its stock and hosts; they cannot change anything there (29 December 2026).
- **Permissions start open.** An installation, and one updated from before
  permissions existed, has one group that gives every function everywhere. An
  administrator narrows it when ready (29 December 2026).
- **The engineer's scope by part and model** is built (30 December 2026). A
  group that gives engineer can be limited to parts and to host models; none
  listed means any, so an update changes nothing; scopes are not added together
  across groups.
- **Administration is a function a group gives** (built 30 December 2026). It
  covers the whole installation whatever rooms the group covers, gives none of
  the work functions, and no change may leave the installation without an
  administrator.
- **A delivery with no order is received all the same.** It opens a receiving
  work order on the spot. Anything not on an order is taken in and marked, not
  turned away or held apart (30 December 2026).
- **The older pages show one next step.** A bin, cart, asset or work order page
  opens with the one change the person is most likely there to make; the rest
  fold under Other changes (30 December 2026).
- **Administration** belongs to whoever installs, starting from a local account.
  Admin rights are a function granted to a group.
- **The engineer's function** is scoped by part and by model, and may be held by
  different people for different parts.
- **Field logistics** replaces the receiver: receiving, keeping stock, building
  carts, coordinating moves between sites and everything that leaves. These are
  functions anyone may hold, done in stock rooms and docks only. Technicians can
  also build carts and coordinate moves.

**First release**

- **The existing asset tag is the identifier.** An item keeps the tag it already
  carries, and that is what people use to find it. An item with none is given
  one (28 December 2026).
- **Typing first.** Serials are typed; a scanner is optional and fills the same
  field.
- **Colo operator's staff.** Their changes are not captured. See open question 5.
- **One-person installation.** One question at setup sets the rules for a single
  user. A job starts from the host when there is no ticket system. Their own
  base models are confirmed at once.
- **Carts and hand-overs are separate.** A cart does not require a hand-over.

## How this file is kept

A question moves from Open to Decided when the project owner answers it, with
the date. A provisional choice moves to Decided when it is confirmed, or back to
Open when it is questioned. Nothing is removed.
