"""The technician's flow, from a ticket number, through the web app.
Uses the fake ticket service. Run on a fresh database:

    ./pg.sh start && python3 test_job.py
"""
import json
import os
import re
import sys
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "app"))

import fake_tickets   # noqa: E402
import seed_fleet     # noqa: E402

server, TICKET_URL = fake_tickets.start()
os.environ["INVENTORY_DSN"] = "host=/tmp/pgtest port=54329 dbname=postgres user=postgres"
os.environ["INVENTORY_SECRET_KEY"] = "test"
os.environ["INVENTORY_TICKETS_URL"] = TICKET_URL
os.environ["INVENTORY_TICKETS_NAME"] = "fake"

import psycopg        # noqa: E402
import app as inv     # noqa: E402
import accounts  # noqa: E402
import tickets        # noqa: E402

fails = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <<< {str(detail)[-500:]}"))
    if not cond:
        fails.append(name)


def client(user, role="technician"):
    accounts.ensure(user)
    c = inv.app.test_client()
    with c.session_transaction() as s:
        s["user"] = user
        s["csrf"] = "t"
        s["role"] = role
    return c


def post(c, path, back="/job", **form):
    form["csrf"] = "t"
    r = c.post(path, data=form, follow_redirects=True, headers={"Referer": "http://localhost" + back})
    html = r.get_data(as_text=True)
    return html, re.findall(r'<p class="flash (\w+)" role="status">(.*?)</p>', html, re.S), r


def ok(f):
    return bool(f) and all(kind == "ok" for kind, _ in f)


def err(f, text):
    return any(kind == "error" and text in msg for kind, msg in f)


def sql(q):
    with psycopg.connect(os.environ["INVENTORY_DSN"]) as conn:
        return conn.execute(q).fetchall()


def one(q):
    return sql(q)[0][0]


def aid(serial):
    return one(f"SELECT id FROM assets WHERE serial = upper('{serial}')")


def notes(key):
    with urllib.request.urlopen(f"{TICKET_URL}/tickets/{key}/updates") as response:
        return [u["text"] for u in json.loads(response.read())]


seed_fleet.load(os.environ["INVENTORY_DSN"])
check("seed: both hosts match their fingerprint and no review is open",
      one("SELECT count(*) FROM host_fingerprint_status WHERE out_of_fingerprint") == 0
      and one("SELECT count(*) FROM host_reviews") == 0)

bob = client("bob")

# --- starting from a ticket number
r = bob.get("/job")
h = r.get_data(as_text=True)
check("the job page asks for a ticket number and names the ticket system",
      r.status_code == 200 and 'name="key"' in h and "looked up in fake" in h, h)
check("search on the job page does not compete for the cursor",
      "autofocus" not in h[h.index('<div class="strip">'):h.index("<main")] and "autofocus" in h[h.index("<main"):])

h, f, r = post(bob, "/job", key="NOPE-1")
check("an unknown ticket is refused in plain words", err(f, "There is no ticket"), f)
h, f, r = post(bob, "/job", key="DCOPS-090")
check("a closed ticket is refused", err(f, "is closed"), f)
check("neither opened a work order", one("SELECT count(*) FROM work_orders") == 0)

h, f, r = post(bob, "/job", key="dcops-101")
wo = one("SELECT id FROM work_orders WHERE external_key = 'DCOPS-101'")
check("a ticket number opens the job page", r.request.path == f"/job/{wo}", r.request.path)
check("a work order is paired with the ticket and its host",
      sql(f"SELECT kind, external_system, external_key, asset_id, opened_by FROM work_orders WHERE id={wo}")
      == [("break_fix", "fake", "DCOPS-101", aid("SV-01"), "bob")])
check("the job page shows the ticket's words, the host and what is in it",
      "drive in bay 2 failing SMART" in h and "Host is drained." in h and "SV-01" in h and "WD-2" in h
      and "Colo cage 12" in h and f"rack {aid('RK-1'):06d}" in h and "Record what you did" in h, h)
h, f, r = post(bob, "/job", key="DCOPS-101")
check("the same ticket again reuses the work order",
      r.request.path == f"/job/{wo}" and one("SELECT count(*) FROM work_orders") == 1)

# --- a repair: same model, recorded in one go by serial
h, f, r = post(bob, f"/job/{wo}/swap", back=f"/job/{wo}", **{"out": "wd-2", "in": "WD-5", "condition": "faulty"})
check("same-model swap is recorded as a repair", ok(f) and "Recorded as a repair" in f[0][1], f)
check("the new part is in the old part's slot",
      sql("SELECT parent_asset_id, slot, status FROM assets WHERE serial='WD-5'") == [(aid("SV-01"), "Bay 2", "installed")])
check("the old part is with the technician, marked faulty, on a cart they never opened by hand",
      sql("""SELECT a.status, a.condition, c.responsible, c.work_order_id FROM assets a JOIN carts c ON c.id = a.cart_id
             WHERE a.serial='WD-2'""") == [("in_cart", "faulty", "bob", wo)])
check("no review was opened", one("SELECT count(*) FROM host_reviews") == 0)
check("the ticket was told", notes("DCOPS-101") == [f"Swapped WD-2 for WD-5 on {aid('SV-01'):06d} (serial SV-01)."], notes("DCOPS-101"))
check("the movement is logged under the work order",
      one(f"SELECT count(*) FROM movements WHERE work_order_id={wo} AND asset_id={aid('WD-5')}") >= 1)
check("the job page lists the repair and what the technician holds",
      "Repair:" in h and "You are holding" in h and "WD-2" in h, h)

# --- a different model: allowed, and a review opens for a lead
h, f, r = post(bob, f"/job/{wo}/swap", back=f"/job/{wo}", **{"out": "WD-1", "in": "SG-1"})
check("a swap to a new model is allowed and says a review was opened",
      ok(f) and "review has been opened for a lead" in f[0][1] and "carry on" in f[0][1], f)
check("one review is open on the host", sql("SELECT state FROM host_reviews") == [("open",)])
check("the ticket was told about the review",
      notes("DCOPS-101")[-1] == f"Swapped WD-1 for SG-1 on {aid('SV-01'):06d} (serial SV-01). A review was opened for a lead.", notes("DCOPS-101"))
check("the job page shows the review without blocking",
      "Waiting for a lead to review" in h and "Record what you did" in h, h)

# --- wrong input is refused in plain words and changes nothing
h, f, r = post(bob, f"/job/{wo}/swap", back=f"/job/{wo}", **{"out": "NOT-A-SERIAL", "in": "GPU-3"})
check("an unknown serial is refused", err(f, "No asset has the serial"), f)
h, f, r = post(bob, f"/job/{wo}/swap", back=f"/job/{wo}", **{"out": "GPU-3", "in": "GPU-3"})
check("swapping a part for itself is refused", f and f[0][0] == "error", f)
h, f, r = post(bob, f"/job/{wo}/swap", back=f"/job/{wo}", **{"out": "GPU-3", "in": "GPU-1"})
check("the part that came out must be installed", f and f[0][0] == "error" and "not installed" in f[0][1], f)
check("a refused swap leaves no extra cart", one("SELECT count(*) FROM carts") == 1, one("SELECT count(*) FROM carts"))

# --- an add on its own, from a ticket that names the host
h, f, r = post(bob, "/job", key="DCOPS-103")
wo3 = one("SELECT id FROM work_orders WHERE external_key = 'DCOPS-103'")
h, f, r = post(bob, f"/job/{wo3}/add", back=f"/job/{wo3}", **{"in": "NIC-1", "slot": "PCIe 2"})
check("an add is recorded (the host already has an open review, which is updated)",
      ok(f) and "Recorded" in f[0][1], f)
check("the card is installed in the ticket's host",
      sql("SELECT parent_asset_id, slot FROM assets WHERE serial='NIC-1'") == [(aid("SV-01"), "PCIe 2")])
check("the review now mentions the card", "NIC" in one("SELECT found FROM host_reviews WHERE state='open'"))
check("the ticket for the add was told", notes("DCOPS-103") == [f"Added NIC-1 on {aid('SV-01'):06d} (serial SV-01)."], notes("DCOPS-103"))

# --- a remove on its own, on the other host, from a ticket
h, f, r = post(bob, "/job", key="DCOPS-102")
wo2 = one("SELECT id FROM work_orders WHERE external_key = 'DCOPS-102'")
h, f, r = post(bob, f"/job/{wo2}/remove", back=f"/job/{wo2}", **{"out": "GPU-2", "condition": "faulty"})
check("a remove opens a review on that host",
      ok(f) and "review has been opened" in f[0][1]
      and one(f"SELECT count(*) FROM host_reviews WHERE state='open' AND host_asset_id={aid('SV-02')}") == 1, f)
h, f, r = post(bob, f"/job/{wo2}/add", back=f"/job/{wo2}", **{"in": "GPU-3", "slot": "PCIe 1"})
check("putting the same model back restores the host and closes the review",
      ok(f) and "matches what it is approved to hold" in f[0][1]
      and sql(f"SELECT state FROM host_reviews WHERE host_asset_id={aid('SV-02')}") == [("restored",)], f)

# --- a ticket that names no host: the host comes from the part
h, f, r = post(bob, "/job", key="DCOPS-104")
wo4 = one("SELECT id FROM work_orders WHERE external_key = 'DCOPS-104'")
check("a ticket with no host still opens, and says so",
      one(f"SELECT asset_id FROM work_orders WHERE id={wo4}") is None and "does not name a host" in h, h)
h, f, r = post(bob, f"/job/{wo4}/add", back=f"/job/{wo4}", **{"in": "GPU-2"})
check("an add with no host asks for one", err(f, "Scan the host"), f)

# --- the ticket system is down: the work is still recorded
server.shutdown()
server.server_close()
r = bob.get(f"/job/{wo}")
h = r.get_data(as_text=True)
check("with the ticket system down the job page still opens and says so",
      r.status_code == 200 and "could not be reached" in h and "still record the work" in h, h)
h, f, r = post(bob, f"/job/{wo2}/swap", back=f"/job/{wo2}", **{"out": "WD-3", "in": "WD-2"})
check("a faulty part cannot go back in, ticket system or not", f and f[0][0] == "error" and "faulty" in f[0][1], f)
with psycopg.connect(os.environ["INVENTORY_DSN"], autocommit=True) as conn:
    conn.execute("SET app.actor = 'bob'")
    conn.execute(f"SELECT set_asset_condition({aid('WD-2')}, 'tested')")
h, f, r = post(bob, f"/job/{wo2}/swap", back=f"/job/{wo2}", **{"out": "WD-3", "in": "WD-2"})
check("with the ticket system down the swap is recorded and the message says the ticket was not updated",
      ok(f) and "Recorded as a repair" in f[0][1] and "ticket could not be updated" in f[0][1]
      and sql("SELECT status FROM assets WHERE serial='WD-2'") == [("installed",)], f)
h, f, r = post(bob, "/job", key="DCOPS-105")
check("a new ticket cannot be looked up while the system is down, and the message says why",
      err(f, "could not be reached"), f)

# --- no ticket system at all
inv.TICKETS = tickets.NoTickets()
r = bob.get("/job")
check("with no ticket system the job page says so", "No ticket system is connected" in r.get_data(as_text=True))
h, f, r = post(bob, "/job", key="DCOPS-106")
check("a new ticket number is refused with a way forward", err(f, "No ticket system is connected"), f)
h, f, r = post(bob, "/job", key="DCOPS-101")
check("a job already opened here can still be found", r.request.path == f"/job/{wo}", r.request.path)
h, f, r = post(bob, f"/job/{wo2}/remove", back=f"/job/{wo2}", **{"out": "WD-4"})
check("work is recorded with no ticket system", ok(f), f)

# --- the Job link is in the navigation for both views
for who, role in (("bob", "technician"), ("wendy", "warehouse")):
    h = client(who, role).get("/").get_data(as_text=True)
    check(f"the {role} view has a Job link", ">Job<" in h)

print(f"\n{len(fails)} failed: {fails}" if fails else "\nALL PASSED")
sys.exit(1 if fails else 0)
