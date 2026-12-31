"""What every ticket source must do. One set of checks, run against the fake
service now and against any real connector later, so the two cannot drift.

Use:
    from ticket_contract import check_source
    failures = check_source(source, open_key="DCOPS-101", closed_key="DCOPS-090",
                            missing_key="NOPE-1", read_updates=fn_or_None)
`read_updates(key)` returns the notes on a ticket as a list of texts, if the
system under test lets a test read them back; pass None to skip that check.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
from tickets import Ticket, TicketError   # noqa: E402


def check_source(source, open_key, closed_key, missing_key, read_updates=None):
    failures = []

    def check(name, cond, detail=""):
        print(("PASS " if cond else "FAIL ") + "contract: " + name + ("" if cond else f"  <<< {detail}"))
        if not cond:
            failures.append(name)

    check("has a name to record on work orders", isinstance(source.name, str) and source.name not in ("", "none"), source.name)
    check("says it is available", source.available is True)

    t = source.fetch(open_key)
    check("fetch returns a Ticket for a real key", isinstance(t, Ticket), t)
    if isinstance(t, Ticket):
        check("the ticket carries its key", t.key == open_key, t.key)
        check("the ticket has a title", bool(t.title))
        check("an open ticket is not closed", t.closed is False)
        check("closed is a true or false value", isinstance(t.closed, bool))
        check("description is text", isinstance(t.description, str))
    check("fetch tolerates spaces around the key", isinstance(source.fetch(f"  {open_key} "), Ticket))
    check("fetch returns None for an unknown key", source.fetch(missing_key) is None)
    check("fetch returns None for an empty key", source.fetch("") is None)

    c = source.fetch(closed_key)
    check("a closed ticket says so", isinstance(c, Ticket) and c.closed is True, c)
    check("is_closed is true for a closed ticket", source.is_closed(closed_key) is True)
    check("is_closed is false for an open ticket", source.is_closed(open_key) is False)
    check("is_closed is false for an unknown key", source.is_closed(missing_key) is False)

    note = "contract test note: part swapped"
    try:
        source.post_update(open_key, note, author="tester")
        posted = True
    except TicketError as exc:
        posted = False
        check("post_update succeeds on a real ticket", False, exc)
    if posted:
        check("post_update succeeds on a real ticket", True)
        if read_updates is not None:
            check("the note can be read back on the ticket", note in read_updates(open_key), read_updates(open_key))
    try:
        source.post_update(missing_key, "x", author="tester")
        check("post_update on an unknown key raises TicketError", False, "no error raised")
    except TicketError:
        check("post_update on an unknown key raises TicketError", True)

    made = source.create("contract test: put a host back", "Raised by the contract test.", asset=None)
    check("create returns the new Ticket with a key of the system's choosing",
          isinstance(made, Ticket) and bool(made.key) and made.title == "contract test: put a host back", made)
    if isinstance(made, Ticket):
        again = source.fetch(made.key)
        check("a ticket that was created can be fetched, and is open",
              isinstance(again, Ticket) and again.closed is False, again)
    return failures


def check_unreachable(source, key):
    """A source whose system is down must raise TicketError, not something else."""
    failures = []
    try:
        source.fetch(key)
        ok, detail = False, "no error raised"
    except TicketError:
        ok, detail = True, ""
    except Exception as exc:   # the wrong kind of error
        ok, detail = False, repr(exc)
    print(("PASS " if ok else "FAIL ") + "contract: an unreachable system raises TicketError" + ("" if ok else f"  <<< {detail}"))
    if not ok:
        failures.append("unreachable raises TicketError")
    return failures
