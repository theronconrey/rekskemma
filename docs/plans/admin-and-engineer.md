# Plan 4: administration as a group function, and the engineer's scope

Written 30 December 2026. Two tasks, in this order. Each has its own migration.

Both follow decisions already made (`docs/decisions.md`): administration is a
function granted to a group; the engineer's function is scoped by part and by
model and may be held by different people for different parts. And the rule
from the first permissions build holds: **an update changes nothing until an
administrator tightens it.**

---

## Task A: administration is a function a group gives

### Today

`accounts.is_admin` is a flag on the account. Groups give the four work
functions only.

### After

- `admin` is a fifth function a group can give. It is not tied to rooms: a
  group that gives it gives it for the whole installation, whatever rooms the
  group covers. The groups page says so.
- An account administers when it is active and is in a group that gives
  `admin`. The schema's `is_admin(name)` answers by that rule, so everything
  that asks it (settings, accounts, groups, a room's wipe rule) follows without
  change.
- The flag `accounts.is_admin` is removed.
- **Migration 007** makes a group `Administrators` (not everywhere, does not
  take new accounts, gives `admin` only) holding every account that had the
  flag, then drops the flag. If a group of that name exists, the new one is
  `Administrators 2`, and so on.
- **Setup, recovery and the accounts page keep working.**
  `create_account(..., p_admin => true)` and `set_account(..., p_admin => true)`
  put the account in the lowest-numbered group that gives `admin` and nothing
  else, making `Administrators` if there is none.
  `set_account(..., p_admin => false)` takes the account out of every group
  that gives `admin` and nothing else; if it still administers through a group
  that gives other functions too, it refuses and names the group, because the
  fix is on the groups page.
- **There is always an administrator.** No change to an account, a group or a
  group's members may leave the installation with no active account that
  administers. `set_account`, `save_group` and `delete_group` refuse it in
  plain words. The first account made at setup administers, as today.
- **Logged as today.** Group changes are `group_changed`; account changes are
  `account_changed`.
- **The app.** The groups page offers Administration beside the four
  functions, with one line: it covers the whole installation and ignores
  rooms. The accounts page shows who administers and through which group, and
  its make/unmake control still works. "What you can do" on the account page
  says `Administer: the whole installation` when it applies. The recovery
  command's `--admin` still works.
- Giving `admin` to a group that takes new accounts is allowed; the groups
  page warns before saving that every new account would administer.

### What done looks like (in `tests/test_permissions.py` and `tests/test_accounts.py`)

1. On a database migrated from version 6, every account that had the flag
   administers, through `Administrators`; nobody else does; the column is gone.
2. A fresh database and a migrated one have the same schema (the installer
   test's comparison passes through 007).
3. Putting an account in a group that gives `admin` makes it an administrator
   at once; taking it out ends that at once, including for a signed-in session.
4. The group's rooms do not limit `admin`.
5. The last administrator cannot be removed: by `set_account`, by switching the
   account off, by editing the group's functions or members, or by deleting the
   group. Each refusal says why.
6. `set_account(p_admin => false)` on someone who administers through a mixed
   group refuses and names the group.
7. Setup's first account, `create_account(p_admin => true)` and
   `recover NAME --admin` each produce an administrator.
8. The groups, accounts and account pages show what is described above.
9. Every existing suite passes, with checks changed only where the flag is
   named.

---

## Task B: the engineer's scope, by part and by model

### Today

A group gives `engineer` or it does not. Whoever holds it may confirm or reject
any step between base models.

### After

- A group that gives `engineer` may be limited to **parts** (part classes) and
  to **models** (the host models that base models describe). Two new tables,
  `group_parts` and `group_models`. **None listed means any**, for each
  separately. So every group that exists keeps what it has.
- **The rule.** A step from one base model to another concerns one host model
  and the part classes whose expected count differs between the two. An account
  may confirm or reject it when, through one group that gives `engineer`, the
  host model is within the group's models and every one of those part classes
  is within the group's parts. Scopes are not added together across groups.
- **Where it is checked.** In the database, in `confirm_step` and
  `reject_step`, for an actor that is an account (as the log's check does).
  The refusal reads `Not allowed. Needs engineer for <part> on <model>.`,
  naming the first part class that is out of scope, or
  `Not allowed. Needs engineer for <model>.` when the model is.
- One function answers the question for the app too:
  `may_engineer(account, from_base, to_base)`.
- **Rooms** do not come into it; a step is in no room, as today.
- **Migration 008** adds the two tables and the function, and changes the two
  step functions and `save_group` (which takes the two lists and logs them).
  It adds no rows.
- **The app.** The groups page, for a group that gives `engineer`, offers the
  two lists with the line "Leave empty for any." Steps waiting on the reviews
  page offer Confirm and Reject only to someone the rule allows; anyone else
  sees `Read only. Needs engineer for <part> on <model>.` The account page's
  "What you can do" names the scope, for example
  `Engineer: drives, memory on Storage server`.
- The lead's part in a review is untouched. Whether a vendor model a lead
  accepts should wait for an engineer stays an open decision.

### What done looks like (in `tests/test_permissions.py`)

1. After the migration, with no lists set, everyone who could confirm a step
   still can.
2. A group limited to one part class may confirm a step that changes only that
   class, and is refused for a step that changes another, by the database and
   with the words above.
3. A group limited to one model is refused for a step on another model.
4. A step that changes two classes needs both in one group; holding one each
   through two groups is refused.
5. Reject follows the same rule as confirm.
6. A non-account actor (the server console, the loader) is not checked.
7. The reviews page offers the two controls only where allowed and shows the
   notice otherwise; the groups and account pages show the scope.
8. `save_group` logs the lists; a fresh and a migrated database match through
   008.
9. Every existing suite passes.

---

## What is not part of either task

- No bar on what an administrator may do, and no second approval. Whether
  logging is enough stays an open decision.
- No scope for leads, technicians or field logistics beyond rooms.
- No change to who may read.

## Checked against the plan

Each task was built by a second agent from this plan, then checked against the
plan, the code and the tests, before it was committed.

**Task A: administration** (30 December 2026).

- **Inside the plan.** Migration 007, the base schema brought to the same end
  state, the request guard, the groups, accounts and account pages, a confirm
  page, and the recovery command. The installer was not touched.
- **All nine criteria** have named checks: 60 new in
  `tests/test_permissions.py`, 11 in `tests/test_accounts.py`. Criterion 1 is
  checked on databases built at version 6 inside the test and then migrated.
- **Rerun by the checker:** all sixteen suites pass; the installer test passes
  (57 checks), including "a migrated database's structure is identical to a new
  one's" through 007; the SQL scenarios' refusal counts are unchanged.
- **Existing checks changed,** each because an Administrators group now
  exists or the flag is gone: three in `test_permissions.py` that counted
  every group, four in `test_accounts.py`, and the test helper that makes an
  administrator.

Choices made where the plan was silent, and where the build differs from its
letter:

- **The warning before saving.** Ticking Administration and "put each new
  account in this group" together is not saved at first. A page says every
  new account would administer and offers Save anyway. A group already saved
  that way is not asked about again.
- **A database nobody has set up** gets no Administrators group from the
  migration; setup's first account makes it. The plan said the migration
  always makes one.
- **Making someone an administrator who already is one,** through any group,
  does nothing. The plan read as always adding them to the plain group.
- Rights listed by room leave administration out, since it has no place.
- Making the Administrators group is logged, so setup now writes two entries.
- The three functions that can remove an administrator take one lock, so two
  administrators cannot remove each other in the same instant.
- Holding only administration gives none of the four work functions. It is
  checked.

Known limit: the rule that there is always an administrator lives in
`set_account`, `save_group` and `delete_group`. Someone writing to the tables
directly, at the server, is not stopped.

**Task B: the engineer's scope** (30 December 2026).

- **Inside the plan.** Migration 008: two tables, the rule as one function
  that gives the refusal's words or nothing, the two step functions and
  `save_group` changed. The groups, reviews and account pages. It adds no rows.
- **All nine criteria** have named checks: 80 new in
  `tests/test_permissions.py`, on seven real steps across two host models, and
  on a database built at version 6 and migrated. No existing check's condition
  changed.
- **Rerun by the checker:** all sixteen suites pass; the installer test passes
  (57 checks) with a migrated database identical to a new one through 008; the
  SQL scenarios' refusal counts are unchanged.

Choices made where the plan was silent:

- **Which part a refusal names** when each part is covered by some group but
  no one group covers all: the first part missing from the group that comes
  closest.
- **A step that changes no count,** such as one that only brings in a new
  vendor model, needs the host model in scope and no part.
- **Someone with no engineer function** sees exactly what they saw before.
- **A model in a group's list** may be any commodity; the page offers only
  host models that base models describe.
- The page, the log note and the account page take the scope's words from one
  function, and the page and the database take the refusal from one function,
  so they cannot disagree.
- The account page gives one line per limited group, since scopes are not
  added together.

Known limits, both on the roadmap:

- With "confirm your own base models" switched on, a review confirms a step at
  once and does not ask the scope.
- Rejecting a step still also needs a function in the host's room, because the
  host is moved back. That was so before.
