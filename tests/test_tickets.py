"""Runs the ticket contract against the fake service, and checks the
no-tickets source. Needs no database.

    python3 test_tickets.py
"""
import json
import os
import sys
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))

import fake_tickets                                          # noqa: E402
from ticket_contract import check_source, check_unreachable  # noqa: E402
from tickets import HttpTickets, NoTickets, source_from_env  # noqa: E402

fails = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <<< {detail}"))
    if not cond:
        fails.append(name)


server, url = fake_tickets.start()


def read_updates(key):
    with urllib.request.urlopen(f"{url}/tickets/{key}/updates") as response:
        return [u["text"] for u in json.loads(response.read())]


source = HttpTickets(url, name="fake")
fails += check_source(source, open_key="DCOPS-101", closed_key="DCOPS-090", missing_key="NOPE-1",
                      read_updates=read_updates)

t = source.fetch("DCOPS-101")
check("the fake names the host a ticket is about", t.asset == "SV-01", t.asset)
check("a ticket with no host has none", source.fetch("DCOPS-104").asset is None)
check("a key with a slash does not break the lookup", source.fetch("A/B") is None)

server.shutdown()
server.server_close()
fails += check_unreachable(HttpTickets(url, name="fake", timeout=1), "DCOPS-101")

none = NoTickets()
check("no tickets: not available", none.available is False)
check("no tickets: nothing is found", none.fetch("DCOPS-101") is None)
check("no tickets: posting does nothing and does not fail", none.post_update("DCOPS-101", "x") is None)
check("no tickets: nothing is closed", none.is_closed("DCOPS-101") is False)

os.environ.pop("INVENTORY_TICKETS_URL", None)
check("with no URL set, the app gets the no-tickets source", isinstance(source_from_env(), NoTickets))
os.environ["INVENTORY_TICKETS_URL"] = "http://127.0.0.1:1"
os.environ["INVENTORY_TICKETS_NAME"] = "jira"
env_source = source_from_env()
check("with a URL set, the app gets an HTTP source with the given name",
      isinstance(env_source, HttpTickets) and env_source.name == "jira", env_source)

print(f"\n{len(fails)} failed: {fails}" if fails else "\nALL PASSED")
sys.exit(1 if fails else 0)
