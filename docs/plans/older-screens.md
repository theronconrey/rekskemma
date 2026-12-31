# Plan 2: rework the older screens

Written 30 December 2026. Four tasks, one per page: a bin, a cart, an asset, a
work order.

## What is wrong today

These four pages are the oldest in the app. Each lists every change it can make as
its own section with its own heading and form, all open, all the same weight.
A bin page can show six forms; an asset page a dozen. The thing a person came
to do is somewhere in the pile.

## The shape every one of the four takes

From the top:

1. **What it is.** The heading with its state, then one short block of facts:
   what, where, who is responsible, what it is held for. No form here.
2. **The next step.** At most one. It is the change this person is most likely
   here to make, given the page's state, the view they are in and what they are
   allowed. It is open, has the page's only primary button, and sits above
   everything else that changes anything. If no step is likely or allowed,
   there is none.
3. **What is in it,** where there is anything: one table.
4. **Other changes.** One section with that heading. Every other change the
   person is allowed sits here, each folded behind one line that names it.
   Printing a label is here too.
5. **History,** last.

A "Read only" notice, where one is due, takes the place of the next step.

## The next step, page by page

The first line that fits wins. "Technician view" and "warehouse view" are the
two views the app already has.

**A bin**

| When | Next step |
| --- | --- |
| Retired | none |
| Warehouse view, holds loose stock or is empty and not serialized | Add stock |
| Warehouse view, holds serialized items, or is empty and last held them | Receive a serialized item |
| Technician view, holds loose stock | Pick into a cart |
| Otherwise | none |

An empty bin in the warehouse view shows Add stock as the step and Receive a
serialized item under Other changes.

**A cart**

| When | Next step |
| --- | --- |
| Staged, and this person may claim it | Claim this cart (or Take this cart back) |
| Open, mine, empty | Pick from a bin |
| Open, mine, has contents, technician view, has loose stock | Use on a job |
| Open, mine, has contents, warehouse view | Hand over |
| Otherwise | none |

**An asset**

| When | Next step |
| --- | --- |
| Disposed | none |
| Out with a vendor, warehouse view | It came back |
| A host with a base model (the contents table is the page) | none |
| In a cart, technician view, may install | Install |
| In a cart, warehouse view | Put in a bin |
| In stock, movable | Pick into a cart |
| Installed, movable, technician view | Pull into a cart |
| Otherwise | none |

**A work order**

| When | Next step |
| --- | --- |
| Closed | none |
| Active, this person is not working on it | Work on this |
| Active, working on it, nothing blocks closing | Close work order |
| Otherwise | none |

"Stop working on this" goes under Other changes.

## Rules

- **Templates and styles only.** No route is added, removed or renamed. Every
  form that a person can reach today can still be reached by the same person,
  posts to the same address and sends the same fields. Nothing about what is
  allowed changes; a change that is not offered today is not offered after.
- The route may pass the template one more value (which step is next) if the
  template cannot work it out from what it already has. Nothing else in
  `app.py` changes.
- **One shared pattern.** The first task (the bin) adds the styles and any
  Jinja macro for the next step and for Other changes; the other three use
  them and add none of their own unless something is truly missing.
- **Words.** Each folded line names the change in a few plain words, as the
  page does today. No new jargon.
- The asset page's contents table and the review notices on it are as they
  are. The work order's "What it needs", "What it builds" and "Before it can
  close" stay as tables or lists above Other changes.
- Works with scripts off: folds are `<details>`.

## What done looks like

Each task writes checks for its page in `tests/test_older_screens.py` (one
file, each task adds its own part). For its page:

1. For every row of its table: a page in that state shows that step, open, and
   it is the only primary button on the page outside a fold.
2. In every state, at most one form is open outside the contents table's own
   row controls; every other form is inside a fold under the one heading
   "Other changes".
3. Every form the same person could reach before is still on the page, with the
   same address and field names. (List them from the page before changing it,
   and check each.)
4. A person who is not allowed sees the Read only notice where the step would
   be, and no forms, as today.
5. The page has at most four second-level headings.
6. At 390 wide the next step's button is within the first 600 pixels (the
   checker confirms this in a browser).
7. Every existing suite passes, with checks changed only where this plan moves
   or folds something on purpose.

## What is not part of this

- No change to the database, to routes, to what anyone may do, or to any other
  page.
- No new changes offered. No redesign of the host contents table, the job
  pages, or the lists.

## Checked against the plan

Each page was built by a second agent from this plan, then checked against the
plan, the code and a browser, with every suite rerun, before it was committed.

**A bin** (30 December 2026). `bin.html`, the shared macros in `_shape.html`,
one block of styles, and `tests/test_older_screens.py`: six bin states, three
people, both views, 180 checks. `app.py` untouched; no existing check changed.
Before the new page went in, the agent ran the "every form is still here"
checks against the old page: all passed, so the list of forms is the page as
it was. On a phone the step's button sits about 430 pixels down.

- The plan's table was amended for one state it missed: an empty bin that last
  held serialized items never offered Add stock, so its step is Receive.
- A step counts only if the person is allowed it. A technician in the
  warehouse view sees Read only where the step would be, and Pick under Other
  changes.
- Buttons inside folds are secondary, so the step has the page's only primary
  button. Print bin label is folded.

**A cart** (30 December 2026). `cart.html` and 242 more checks: eight cart
states, three people, both views. Nothing else touched; no existing check
changed. The "every form is still here" checks passed against the old page
first. On a phone the step's button sits about 350 pixels down.

- Print cart label has always been open to everyone, on every cart. It still
  is, folded. So someone with no function sees Read only and that one fold,
  not "no forms".
- A technician whose cart holds only serialized items has no step: the page
  already tells them to open an item to install it.
- "Add a serialized item" and "Close this empty cart" were tucked inside other
  sections; each is now its own fold.

**An asset** (30 December 2026). `asset.html` and 890 more checks: 21 states,
three people, both views. Nothing else touched; no existing check changed. The
"every form is still here" checks passed against the old page first. A part's
whole page is now about a screen and a half on a phone; the step's button sits
about 380 to 460 pixels down.

- "Installed in it" is unchanged, down to the markup. Its two controls, Ask a
  lead to decide and setting a base model, stay inside it.
- "Where it is" lost its heading and joined the facts at the top.
- A faulty part in a cart has no Install step; the fold says why.
- A person holding field logistics in the technician view, with a part in
  their own cart, has no step, since they may not install.
- Not tested, and as it was before: "It came back" asks for field logistics
  anywhere, not in the asset's room.

**A work order** (30 December 2026). `work_order.html` and 527 more checks:
seven states, three people, both views, working on it or not. Nothing else
touched; no existing check changed. The "every form is still here" checks
passed against the old page first. On a phone the step's button sits about
300 pixels down.

- Four headings at most: "What it needs", "What it builds" and "Held and in
  carts" share one card, the first with the heading and the others under it.
  "Before it can close" keeps its own. History stays the fold "Everything done
  under it".
- Someone with no function now sees Read only where the step would be, which
  this page never showed, with Work on this folded. The six empty fold lines
  they used to see are gone.
- As the step, Close work order is the plain primary button; in the fold it
  stays marked as dangerous. Its "close even if something is outstanding" box
  stays, so the form's fields are the same.
- Not covered by a check: a repair whose host is outside its expected
  contents, and the "serialized items held" line.

**All four together.** `tests/test_older_screens.py` holds 1,840 checks. No
route, no line of `app.py` and no existing check changed across the four
tasks.
