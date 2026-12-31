# Plan 3: receiving against a ticket or a project

Written 30 December 2026. One task.

## What exists today

- A work order can be of the receiving kind or the project kind, can be paired
  with an outside ticket, and can list what it needs, line by line.
- Anything received while a work order is the one being worked on is recorded
  against it, and its lines count what has arrived. Under a project, what
  arrives is held for the project automatically.
- Receiving itself is done from a bin's page, one bin at a time, with nothing
  that shows the order.

What is missing is a place to stand at the door: pick what the delivery is for,
see what is due, and receive item after item against it. And a way to receive a
delivery nobody ordered.

## What is being built

**A Receive page**, `/receive`, in the navigation of the warehouse view.

1. **Start.** Three ways in, on one page:
   - **A ticket.** Type or scan its key. If a work order is already paired
     with it, that one is used. If not, and the ticket system is set up, a
     receiving work order is opened from the ticket and paired, the way the Job
     page does for a repair. If the ticket cannot be found, say so.
   - **An order that is open.** A list of open work orders of the receiving and
     project kinds, each with how many items are still due. The filter bar's
     Room and Person narrow it as they narrow Work.
   - **No order.** For a delivery nobody knows about. It asks for one line of
     what arrived and from whom, opens a receiving work order titled
     `Delivery with no order: <that line>`, and carries on. The order stays
     open in Work until someone pairs it with a ticket or closes it.
2. **Receiving against it,** `/receive/<work order>`:
   - **What is due:** each line with needed, received and still to come.
   - **Receive an item:** what it is, the bin it goes in, and then a tag and
     serial for a serialized item (tag optional, as today) or a quantity for
     loose stock. Choosing a line fills in what it is. One item or one count
     at a time; the page comes back ready for the next, keeping the bin.
   - **Not on the order:** anything received against this order that matches
     no line, and anything received beyond a line's count, listed with a mark.
     It is received all the same. Nothing is turned away at the door.
   - A link to the work order, and a **Done here** control that stops working
     on it and goes back to the start. It does not close the order.
3. **The work order's page** for a receiving or project order gets a
   `Receive against this` link, and shows the same "Not on the order" list when
   there is anything in it.

## Rules

- **The database is not changed.** Receiving uses the functions that exist
  (`receive_asset`, adding stock to a bin) with the work order set, exactly as
  the bin page does. What matches no line is worked out by a query in the app.
- **Who may.** Receiving needs field logistics in the room the bin is in; the
  database already refuses anyone else. The page offers the form only to
  someone who holds field logistics somewhere, and otherwise shows the Read
  only notice. Opening the page and reading it is open to everyone.
- **A bin holds one type.** The form offers only bins that can take the item:
  bins already holding it, and empty bins, in rooms where this person holds
  field logistics. The database's own refusal is shown as it is.
- **Starting a delivery makes it the work order being worked on,** as "Work on
  this" does; Done here undoes that.
- **A closed or cancelled order** cannot be received against; the page says so
  and links to the order.
- **Tickets.** With no ticket system set up, the ticket way in is not shown.
  Posting to the ticket about arrivals is not part of this.
- The Receive page follows the shape in plan 2: facts, one next step, a table,
  and nothing else open.

## What done looks like

Checked in `tests/test_receiving.py`:

1. `/receive` is in the warehouse view's navigation, and lists open receiving
   and project orders with what is still due. A closed one is not listed.
2. A ticket key that is already paired opens that order's receiving page. A
   new key opens and pairs a receiving work order. An unknown key says so and
   opens nothing. With no ticket system the way in is absent.
3. No order: a receiving work order is opened with the title above, by this
   person, and is the one being worked on.
4. Receiving a serialized item against a line creates the asset in the bin,
   with its tag, and the line's received count goes up by one. Receiving loose
   stock raises the bin and the line by the quantity.
5. Under a project order, what is received is held for the project.
6. An item that matches no line, and one beyond a line's count, are received
   and appear under "Not on the order", on the receiving page and on the work
   order's page.
7. The form keeps the bin for the next item.
8. Someone without field logistics anywhere sees the page and the Read only
   notice, and no form. Someone with it in another room is refused by the
   database for a bin in this room, and the page shows that refusal.
9. A closed order cannot be received against.
10. Done here stops working on the order and leaves it open.
11. Room and Person in the filter bar narrow the list of open orders, and the
    top line says so.
12. Every existing suite passes.

## What is not part of this

- Telling technicians that material has arrived.
- Holding an unexpected item apart, or a queue of flagged entries for a lead.
- Receiving many serials in one go, or from a file.
- Any change to the database or to what anyone may do.

## Checked against the plan

Checked 30 December 2026. Built by a second agent from this plan, then checked
against the plan, the code and a browser.

- **Inside the plan.** Seven routes under `/receive`, three templates, the
  navigation item, a link and a list on the work order's page. No change to
  the database. The Job page's ticket pairing was pulled into two shared
  helpers that both pages use, and the Job page's own checks still pass.
- **All twelve criteria** have named checks in `tests/test_receiving.py` (103
  checks). One existing check changed: the list of places in the navigation
  now has Receive after Work.
- **Every suite rerun** on a fresh database: all sixteen pass.
- **In a browser,** phone and desktop: the start page and an order's receiving
  page fit the shape of plan 2, nothing overflows, the Receive button is in
  reach on a phone.

Choices made where the plan was silent:

- **The bin field** takes a scan or a typed code and suggests the bins that
  can take the item. A bin outside the suggestions can still be sent, and the
  database's refusal is shown. It is not a closed list.
- **Past a line's count.** Receipts are counted in the order they came. A
  count that straddles the line is listed with only the part that goes past
  (needed 10, had 4, received 8: listed as 2). Something named by two lines is
  past the order only when it is past both.
- **A line that names a class of parts** offers each part in the class.
- **A ticket already paired with any work order,** a repair included, opens
  that order. A ticket that is closed is refused, as on the Job page. A ticket
  paired with a closed order opens that order's page, which says it is closed.
- **Arriving by a link** does not make the order the one being worked on; the
  first receipt does.
- With a ticket system, the ticket is the open step and "no order" is folded;
  with none, "no order" is the open step.
- A delivery with no order needs one line of what arrived, up to 96
  characters.
