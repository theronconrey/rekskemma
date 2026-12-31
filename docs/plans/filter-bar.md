# Plan: one filter bar, the same on every page

Written 30 December 2026. Status: built and checked against this plan (see the
end). It replaces an earlier plan for a room filter alone.

## What is being built

One filter bar in the top strip. It is the same bar, with the same selections,
on every signed-in page. A selection made in it applies on every screen where it
means something, and it follows the person from page to page, between the
warehouse and technician views, and between a wide and a narrow screen, until
they clear it or sign out.

No page has filters of its own any more. The pickers that exist today on the
dashboard, history and base models are removed, and their jobs move into the
bar.

## The four selections

| Selection | Choices | Default |
| --- | --- | --- |
| **Room** | All rooms, then every room that is not retired, by name | All rooms |
| **Person** | Anyone, then every account and every other name in the log, by name | Anyone |
| **Period** | Any time, last 7 days, last 30 days, last 90 days | Any time |
| **Retired** | A tick box: include what has been retired | Off |

## The rules

**Each selection narrows what it can describe, and leaves the rest alone.**

- **Room** narrows anything that is in a room: stock, bins, places, hosts and
  parts, reviews and put-backs (by their host), work orders and jobs that are
  about a host, log entries that name a place. It never narrows what is in no
  room: carts, work orders with no host, base models, changes between base
  models, the catalogue, accounts, groups.
- **Person** narrows anything that is someone's: log entries (who made them),
  carts (who is responsible), work orders (who opened them), reviews (whose
  change opened them), put-backs (who asked). It does not narrow a list that is
  already the signed-in person's own.
- **Period** narrows anything that is a record of the past: log entries and
  recently decided reviews. On the dashboard it sets what change is measured
  against; with Any time the dashboard compares with 30 days ago, as it does
  today. It never narrows what is true now: open work, waiting reviews, stock.
- **Retired** adds retired things to the lists that can have them: base models,
  rooms and commodities, each marked as retired.

**A single thing that someone has opened is never hidden.** An asset, a bin, a
place, a cart, a work order or a base model opened by its link or by search is
shown in full whatever the bar says. Search goes anywhere.

## How the bar behaves

1. **One bar.** The four selections, in the order above, in the strip of every
   signed-in page, including pages where none of them applies. It is not on the
   sign-in or setup page.
2. **Setting it.** Any page address may carry `room=ID`, `by=NAME`, `days=N` or
   `retired=1`. The app stores what it is given in the session and redirects to
   the same address without those parameters, keeping any others. An empty value
   (`room=`, `by=`, `days=`, `retired=`) clears that selection. The bar is a GET
   form on the current address that submits when a selection changes, with an
   Apply button for when scripts are off. It always sends all four, so that
   unticking Retired clears it.
3. **Where it lives.** The session, under one key. Nothing in the database.
4. **What does not clear it:** moving between pages, switching between the
   warehouse and technician views, reloading. **What does:** changing the
   selection back, the Clear link, signing out.
5. **Values that are not valid.** A room that is not an unretired location of
   kind `room`, a period that is not 7, 30 or 90, or a retired value other than
   1 is ignored and leaves that selection as it was. A person may be any name
   up to 60 characters. A stored room that has since been retired is dropped
   without a message.
6. **Showing what is on.** A selection that is not at its default is visibly
   marked in the bar, and the bar then offers one Clear link that resets all
   four. Each page says, in one line at its top, which selections are narrowing
   it, and only those: for example `Colo A cage 1 · tina · last 30 days.` A page
   that nothing is narrowing says nothing.
7. **Permissions.** None. Reading is open to everyone; this only narrows a view.
8. **The navigation's review count** is never narrowed.

## What each page does

A blank cell means the selection does not apply to that page.

| Page | Room | Person | Period | Retired |
| --- | --- | --- | --- | --- |
| Home `/` | Open work about a host in the room, or about no host. Hosts outside their expected contents in the room | Open work opened by them | | |
| Job `/job` | Your open jobs about a host in the room, or about no host | | | |
| Work `/work` | As home's open work | Opened by them | | |
| Reviews `/reviews` | Waiting, to be put back, and recently decided: host in the room | Waiting and recently decided: their change opened it. To be put back: they asked | Recently decided: decided in the period | |
| Dashboard `/dashboard` | "Available in each location" only. The other sections stay fleet-wide and the page says so in one line | | What change is measured against | |
| Locations `/locations` | That room only | | | Retired rooms too, marked |
| Commodities `/commodities` | In bins and installed are counted in the room. On carts and out with vendors show a dash | | | Retired commodities too, marked |
| A commodity `/commodity/<id>` | Bins and serialized items in the room | | | |
| Carts `/carts` | | Carts they are responsible for | | |
| History `/history` | Entries that name the room, by the test the page uses today | Entries they made | Entries in the period | |
| Base models `/base-models` | | | | Retired base models too, marked |
| A base model `/base-model/<id>` | "Hosts on it" in the room | | | |
| An asset, a bin, a place, a cart, a work order, a job's page | | | | |
| Models and classes, accounts, groups, your account | | | | |

"In the room" for an asset means the schema's own answer, `asset_room()`. An
asset that has left for a vendor is in no room and is left out of a list
narrowed by room.

## What done looks like

Each line is checked by a test in `tests/test_filter.py`.

1. The bar, with all four selections in order, is in the strip on every
   signed-in page in the table, and not on the sign-in or setup page. No page
   has a filter form of its own.
2. Each of `room`, `by`, `days` and `retired` on any page address sets its
   selection and redirects to the same address without it, keeping other
   parameters.
3. All four are still set on the next page, after switching view and after a
   reload. Each is cleared by its empty value, all four by the Clear link, and
   all four by signing out and in again.
4. Values that are not valid are ignored, and a stored room that is retired is
   dropped.
5. For every filled cell in the table: with data that differs by room, person,
   date and retired state, the page shows what matches and not what does not,
   and still shows what the rule says is never narrowed.
6. Two selections at once narrow together on a page where both apply.
7. Each page's top line names exactly the selections narrowing that page, and
   says nothing when none does. A selection off its default is marked in the
   bar, and the Clear link appears only then.
8. A single asset, bin, place, cart and work order that the selections would
   leave out still opens in full.
9. Search from the strip still finds a tag the selections would leave out.
10. The dashboard under Any time compares with 30 days ago, and under a period
    compares with that period.
11. Every existing suite still passes, with checks changed only where this plan
    changes behaviour on purpose.

## What is not part of this

- No change to the database, and no migration.
- No selections beyond these four. No saved selections per account.
- No change to what anyone may do.
- No narrowing of the dashboard's fleet-wide sections.
- No change to the phone layout beyond the bar appearing in the strip.

## Checked against the plan

Checked 30 December 2026. The work was built by a second agent from this plan,
then checked by the first against the plan, the code and a browser.

- **Stayed inside the plan.** Changes are in `app/app.py`, ten templates, the
  stylesheet and the tests. Nothing in `schema/`, no migration, no change to the
  installer, no new dependency, no script beyond submit-on-change.
- **All eleven criteria** have named checks in `tests/test_filter.py` (132
  checks), including one for every filled cell of the table. All pass.
- **Every suite rerun on a fresh database** by the checker: the thirteen that
  existed and the new one all pass.
- **Existing checks that changed,** each because this plan changes behaviour on
  purpose: checks that set a filter now follow the redirect; the dashboard takes
  a room's id, not its name; an odd period is ignored, where it used to fall
  back to 30 days; three checks look for "Retire this" because the word Retired
  is now in the bar on every page; the base models' own "show retired" link is
  gone.
- **In a browser,** at 1440 and 390 wide, with all four set: no page overflows,
  each page's top line names only what narrows it, the marks and Clear show.

Choices made where the plan was silent:

- The top line says `retired included` for Retired.
- The dashboard's top line names the period only when one is chosen.
- A person is matched exactly as the log has the name. History used to lower
  the case first.
- A recently decided review that was closed with no decision counts by when it
  closed.
- The commodities list has no installed or vendor columns, so none were added.
  Under a room, those figures show on a commodity's own page.
- A value that is ignored is still taken off the address.

Left as found, and now on the roadmap:

- On a phone the bar takes about a third of the first screen. The plan left
  the phone layout alone.
- The list of people is read from the whole log on every page.
