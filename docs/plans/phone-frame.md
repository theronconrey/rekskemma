# Plan 1: the frame on a phone

Written 30 December 2026. One task.

## What is wrong today

On a narrow screen the navigation is a wrapping row of up to eleven words and
the filter bar sits open under the search box. Together they take more than
half of the first screen before the page starts.

## What is being built

On a narrow screen (under 64rem, where the rail does not apply):

1. **The menu is folded.** The top shows the brand, the page you are on, and a
   Menu control. The navigation, the freshness card and the who/Switch/Sign out
   line show only when Menu is opened. Menu is closed on every page load.
2. **The filter bar is folded.** Under the search box there is one line. With
   everything at its default it reads `Filters`. With selections on, it reads
   `Filters:` and then every selection that is off its default, in the bar's
   order, in the same words the page's top line uses, for example
   `Filters: Colo A cage 1 · last 30 days`. Opening it shows the bar as it is
   today. It is closed on every page load.
3. **The review count is still visible with Menu closed**, beside the Menu
   control, when it is not zero.

On a wide screen nothing changes: the rail and the open bar are as they are.

## Rules

- **No scripts.** Both folds work with scripts off. Use a checkbox and its
  label (the control is the label; CSS shows the folded part when the box is
  ticked), scoped to the narrow layout by a media query. Do not use
  `<details>`, because a closed one cannot be forced open for the wide layout
  in every browser.
- **Reachable by keyboard and named for a screen reader.** The checkbox is
  hidden from sight, not from focus; the label shows focus; each control says
  what it opens.
- **The page's own top line** (which selections narrow this page) stays as it
  is, on both layouts.
- **Search stays open** on both layouts.
- One frame: the change is in `base.html` and `style.css`. No page template
  changes for this.

## What done looks like

Checked in `tests/test_frame.py` (markup) and by the checker in a browser
(layout):

1. Every signed-in page has the Menu control and the Filters control, each a
   label tied to a checkbox that is not ticked.
2. The Filters line reads `Filters` at defaults, and names every selection that
   is off its default otherwise, on a page that those selections do not narrow
   too.
3. The review count appears beside Menu when reviews are waiting.
4. The sign-in and setup pages have neither control.
5. At 390 wide: with both closed, the page's first heading starts within 200
   pixels of the top; nothing overflows sideways; opening Menu shows every
   navigation item; opening Filters shows all four selections, Apply and Clear.
6. At 1440 wide: the rail, the strip and the bar look and measure as before;
   neither control is visible.
7. Every existing suite passes, with checks changed only where this plan
   changes the markup on purpose.

## What is not part of this

- No change to what the navigation holds, to the filter bar's behaviour, or to
  the wide layout.
- No scripts, no new dependency, no change to the database.

## Checked against the plan

Checked 30 December 2026. Built by a second agent from this plan, then checked
against the plan, the code and a browser.

- **Inside the plan:** `base.html`, the stylesheet, one value in
  `filter_bar()`, and twelve new checks in `tests/test_frame.py`. No script,
  no page template touched, no existing check changed.
- **Every suite rerun** on a fresh database: all fourteen pass.
- **At 390 wide, both closed:** the first heading starts at 165 pixels on most
  pages and 194 on home, where it was past 400. Nothing overflows. Menu open
  shows all eleven places, the freshness card and the who line. Filters open
  shows the whole bar.
- **At 1440 wide:** the agent compared every box of the frame with the commit
  before on fourteen pages; all identical, and neither control shows.

Choices made where the plan was silent: the page you are on is the page's
title; the open menu is one place per line; a long Filters line wraps and is
not cut.

Not met in one state: with all four selections on, on a page they narrow, the
Filters line wraps and the page's own top line shows, and the heading starts at
about 218 pixels, not 200. Left as it is; cutting the line would hide what is
on.

Measured in Chromium only.
