"""The seam between rekskemma and a ticket system.

rekskemma is not a ticket system. A job starts from a ticket that lives
somewhere else; rekskemma looks it up, pairs a work order with it and posts
back what was done. This module is the whole of what rekskemma knows about
tickets: one small interface and the sources that implement it.

    NoTickets     no ticket system. Work orders stand alone.
    HttpTickets   a ticket service that speaks the small JSON protocol below.
                  The fake service in tests/ speaks it. A real system (Jira,
                  ServiceNow) is reached by a source of its own, or by a thin
                  adapter that speaks this protocol.

A source must pass tests/ticket_contract.py.

The JSON protocol
    GET  {base}/tickets/{key}
         200 {"key", "title", "description", "status", "closed", "url", "asset"}
         404 when there is no such ticket
         "asset" is optional: the serial or tag of the host the ticket is about.
    POST {base}/tickets/{key}/updates   body {"text", "author"}
         201 on success, 404 when there is no such ticket
    POST {base}/tickets                 body {"title", "description", "asset"}
         201 with the new ticket, in the same shape as GET. The service chooses the key.

Configuration (environment variables):
    INVENTORY_TICKETS_URL    base URL of an HttpTickets service; unset = no tickets
    INVENTORY_TICKETS_NAME   what to call the system on screen and in records
                             (default "tickets")
"""
import json
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Optional


class TicketError(Exception):
    """The ticket system could not be reached or gave an answer we cannot use."""


@dataclass
class Ticket:
    key: str
    title: str
    description: str = ""
    status: str = ""
    closed: bool = False
    url: Optional[str] = None
    asset: Optional[str] = None   # serial or tag of the host it is about, if it says


class TicketSource:
    """What rekskemma needs from a ticket system. Four operations, no more."""
    name = "none"        # stored on the work order as its external system
    available = False    # False means: do not offer ticket lookup at all

    def fetch(self, key: str) -> Optional[Ticket]:
        """The ticket with this key, or None if there is no such ticket.
        Raises TicketError if the system cannot be reached."""
        raise NotImplementedError

    def post_update(self, key: str, text: str, author: str = "") -> None:
        """Add a note to the ticket saying what was done.
        Raises TicketError if it could not be posted."""
        raise NotImplementedError

    def create(self, title: str, description: str = "", asset: Optional[str] = None) -> Optional[Ticket]:
        """Raise a new ticket and return it, or None when there is no ticket system.
        Used when a rejected change has to be put back: that is a job of its own.
        Raises TicketError if it could not be raised."""
        raise NotImplementedError

    def is_closed(self, key: str) -> bool:
        """Whether the ticket is closed. False if there is no such ticket."""
        ticket = self.fetch(key)
        return bool(ticket and ticket.closed)


class NoTickets(TicketSource):
    """No ticket system is configured. Nothing is found and nothing is posted."""

    def fetch(self, key):
        return None

    def post_update(self, key, text, author=""):
        return None

    def create(self, title, description="", asset=None):
        return None


class HttpTickets(TicketSource):
    available = True

    def __init__(self, base_url, name="tickets", timeout=5):
        self.base = base_url.rstrip("/")
        self.name = name
        self.timeout = timeout

    def _url(self, key, tail=""):
        return f"{self.base}/tickets/{urllib.parse.quote(key, safe='')}{tail}"

    def _call(self, request):
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                return response.status, response.read()
        except urllib.error.HTTPError as exc:
            return exc.code, b""
        except (urllib.error.URLError, OSError) as exc:
            raise TicketError(f"The ticket system could not be reached ({exc}).") from exc

    def fetch(self, key):
        key = (key or "").strip()
        if not key:
            return None
        status, body = self._call(urllib.request.Request(self._url(key)))
        if status == 404:
            return None
        if status != 200:
            raise TicketError(f"The ticket system answered {status}.")
        return self._read(body)

    def _read(self, body):
        try:
            data = json.loads(body)
            return Ticket(key=str(data["key"]), title=str(data["title"]),
                          description=str(data.get("description") or ""),
                          status=str(data.get("status") or ""),
                          closed=bool(data.get("closed")),
                          url=data.get("url") or None,
                          asset=(str(data["asset"]) if data.get("asset") else None))
        except (ValueError, KeyError, TypeError) as exc:
            raise TicketError("The ticket system sent an answer that could not be read.") from exc

    def post_update(self, key, text, author=""):
        body = json.dumps({"text": text, "author": author}).encode()
        request = urllib.request.Request(self._url(key, "/updates"), data=body, method="POST",
                                         headers={"Content-Type": "application/json"})
        status, _ = self._call(request)
        if status == 404:
            raise TicketError(f"There is no ticket {key}.")
        if status not in (200, 201, 204):
            raise TicketError(f"The ticket system answered {status}.")


    def create(self, title, description="", asset=None):
        body = json.dumps({"title": title, "description": description, "asset": asset}).encode()
        request = urllib.request.Request(f"{self.base}/tickets", data=body, method="POST",
                                         headers={"Content-Type": "application/json"})
        status, answer = self._call(request)
        if status not in (200, 201):
            raise TicketError(f"The ticket system answered {status}.")
        return self._read(answer)


def source_from_env():
    url = os.environ.get("INVENTORY_TICKETS_URL", "").strip()
    if not url:
        return NoTickets()
    return HttpTickets(url, os.environ.get("INVENTORY_TICKETS_NAME", "").strip() or "tickets")
