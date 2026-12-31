"""The lead's review queue, through the web app. Run on a fresh database:

    ./pg.sh start && python3 test_reviews.py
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

fails = []


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <<< {str(detail)[-500:]}"))
    if not cond:
        fails.append(name)


def client(user, role="technician"):
    accounts.ensure(user)
    c = inv.app.test_client()
    with c.session_transaction() as s:
        s["user"], s["csrf"], s["role"] = user, "t", role
    return c


def post(c, path, back="/reviews", **form):
    form["csrf"] = "t"
    r = c.post(path, data=form, follow_redirects=True, headers={"Referer": "http://localhost" + back})
    html = r.get_data(as_text=True)
    return html, re.findall(r'<p class="flash (\w+)" role="status">(.*?)</p>', html, re.S)


def ok(f):
    return bool(f) and all(kind == "ok" for kind, _ in f)


def sql(q):
    with psycopg.connect(os.environ["INVENTORY_DSN"], autocommit=True) as conn:
        cur = conn.execute(q)
        return cur.fetchall() if cur.description else []


def one(q):
    return sql(q)[0][0]


def notes(key):
    with urllib.request.urlopen(f"{TICKET_URL}/tickets/{key}/updates") as response:
        return [u["text"] for u in json.loads(response.read())]


def decide(c, review, choices, **form):
    """Post one decision per difference. choices maps a word in the difference to an exit."""
    host = one(f"SELECT host_asset_id FROM host_reviews WHERE id={review}")
    for n, (key, line) in enumerate(sql(f"SELECT diff_key, line FROM host_differences WHERE asset_id={host} ORDER BY line"), 1):
        form[f"k_{n}"] = key
        for word, exit_ in choices.items():
            if word in line:
                form[f"d_{n}"] = exit_
    return post(c, f"/reviews/{review}/decide", **form)


seed_fleet.load(os.environ["INVENTORY_DSN"])
sql("SET app.actor = 'wendy'; SELECT receive_asset(3,'HT-1',3,'new',NULL,'Hitachi','HUH72')")
bob, olga = client("bob"), client("olga")

h = olga.get("/reviews").get_data(as_text=True)
check("an empty queue says so", "Nothing is waiting for a decision." in h and ">Reviews<" in h, h)

# --- exit 1: compatible part, same base model
post(bob, "/job", back="/job", key="DCOPS-101")
wo = one("SELECT id FROM work_orders WHERE external_key='DCOPS-101'")
post(bob, f"/job/{wo}/swap", back=f"/job/{wo}", **{"out": "WD-1", "in": "SG-1"})
rid = one("SELECT id FROM host_reviews WHERE state='open'")

h = olga.get("/reviews").get_data(as_text=True)
check("the queue shows one card: host, place, what changed, who and which ticket",
      "SV-01" in h and "Colo cage 12" in h and "new model seagate st18000nm" in h
      and "Changed by bob" in h and "DCOPS-101" in h and 'Reviews <b class="count">1</b>' in h, h)
check("a new model offers all three exits and says how far each reaches",
      "Compatible, same base model" in h and "Compatible, different base model" in h and "Rejected" in h
      and "Any host on gen1 may hold this model" in h and ">Decide<" in h, h)
check("with no base model describing the host, it says a new one is needed",
      "needs a new one" in h and "Switch to" not in h, h)

h = bob.get("/reviews").get_data(as_text=True)
check("the person who made the change sees it but gets no button",
      "This was your change, so someone else decides it." in h and ">Decide<" not in h, h)
h, f = decide(bob, rid, {"new model": "accept_model"})
check("and the database refuses them too", f and f[0][0] == "error" and "someone other than" in f[0][1], f)

key = one("SELECT diff_key FROM host_differences WHERE asset_id=2")
sql("SET app.actor = 'ai-reviewer'; SELECT recommend_review(%d, '%s', 'Same capacity and interface')"
    % (rid, json.dumps({key: "accept_model"})))
h = olga.get("/reviews").get_data(as_text=True)
check("an AI recommendation is shown with its reason, marked as AI, and marked on the difference",
      "Same capacity and interface" in h and "an AI account" in h and "the decision is yours" in h
      and 'value="accept_model" required checked' in h and "recommended</span>" in h, h)
h, f = decide(client("ai-reviewer"), rid, {"new model": "accept_model"})
check("the account that recommended cannot decide", f and f[0][0] == "error", f)

h, f = decide(olga, rid, {})
check("a difference left undecided is refused", f and f[0][0] == "error" and "needs a decision" in f[0][1], f)
h, f = decide(olga, rid, {"new model": "reject"})
check("a rejection needs a note or a ticket link", f and f[0][0] == "error" and "note or a link" in f[0][1], f)
h, f = decide(olga, rid, {"new model": "accept_model"}, note="validated on SV-01")
check("a lead accepts the model for the base", ok(f) and "accepted for every host on this base model" in f[0][1], f)
check("the review is closed and the model is accepted for the base",
      sql(f"SELECT state, decided_by, decision_note FROM host_reviews WHERE id={rid}") == [("accepted", "olga", "validated on SV-01")]
      and one("SELECT count(*) FROM accepted_models WHERE model_key='seagate st18000nm'") == 1)
check("the ticket was told what was decided",
      f"Review {rid} decided by olga" in notes("DCOPS-101")[-1] and "compatible, same base model" in notes("DCOPS-101")[-1],
      notes("DCOPS-101"))
check("the queue is empty again and shows it under recently closed",
      "Nothing is waiting" in h and "Recently closed" in h and "Accepted" in h and "by olga" in h, h)

# --- exit 3: rejected with a ticket link. A replacement request opens and the host stays flagged
post(bob, "/job", back="/job", key="DCOPS-103")
wo3 = one("SELECT id FROM work_orders WHERE external_key='DCOPS-103'")
post(bob, f"/job/{wo3}/add", back=f"/job/{wo3}", **{"in": "NIC-1", "slot": "PCIe 2"})
rid2 = one("SELECT id FROM host_reviews WHERE state='open'")
h = olga.get("/reviews").get_data(as_text=True)
check("an added part cannot be accepted on the same base model",
      "NIC 100G: 1 installed, none expected" in h and 'value="accept_model"' not in h, h)
h, f = decide(olga, rid2, {"NIC": "reject"}, link="https://tickets.example/DCOPS-200")
check("a lead rejects with a ticket link", ok(f) and "replacement request is open" in f[0][1], f)
put_back = one("SELECT ticket_key FROM replacement_requests WHERE state='open'")
check("putting it back is raised as a new ticket",
      put_back is not None and f"Raised {put_back} to put it back." in f[0][1]
      and "put back a rejected change" in json.loads(urllib.request.urlopen(f"{TICKET_URL}/tickets/{put_back}").read())["title"], f)
check("the host is still out of its fingerprint, with a replacement request and no second review",
      sql("SELECT out_of_fingerprint, open_review_id, replacement_request_id IS NOT NULL FROM host_fingerprint_status WHERE serial='SV-01'")
      == [(True, None, True)])
check("the ticket was told to put it back, with the link",
      "needs to be put back" in notes("DCOPS-103")[-1] and "DCOPS-200" in notes("DCOPS-103")[-1], notes("DCOPS-103"))
check("the queue lists it under waiting to be put back, with its ticket",
      "Waiting to be put back" in h and "https://tickets.example/DCOPS-200" in h
      and f"ticket to put it back: <a href=" in h and put_back in h, h)
h = bob.get(f"/asset/2").get_data(as_text=True)
check("the host's own page says it is waiting to be put back", "Waiting to be put back." in h, h)
h, f = post(bob, f"/job/{wo3}/remove", back=f"/job/{wo3}", **{"out": "NIC-1"})
check("taking the part out closes the replacement request",
      ok(f) and one("SELECT count(*) FROM replacement_requests WHERE state='open'") == 0, f)

# --- exit 2: compatible, a new base model
post(bob, f"/job/{wo3}/add", back=f"/job/{wo3}", **{"in": "NIC-1", "slot": "PCIe 2"})
rid3 = one("SELECT id FROM host_reviews WHERE state='open'")
h, f = decide(olga, rid3, {"NIC": "base_model"})
check("a different base model needs a name", f and f[0][0] == "error" and "name a new base model" in f[0][1].lower(), f)
h, f = decide(olga, rid3, {"NIC": "base_model"}, new_base="gen1 with NIC", note="approved for storage nodes")
check("a lead defines a new base model and the host moves to it",
      ok(f) and "now on base model gen1 with NIC" in f[0][1]
      and one("SELECT base FROM host_fingerprint_status WHERE serial='SV-01'") == "gen1 with NIC", f)
check("the page lists every base model and how it differs from where it came from",
      "Base models" in h and "gen1 with NIC" in h and "NIC 0 -&gt; 1" in h, h)
check("the ticket was told of the move", "now on base model gen1 with NIC" in notes("DCOPS-103")[-1], notes("DCOPS-103"))
check("the new base model is provisional, and the lead is told so",
      "provisional until an engineer confirms it" in f[0][1]
      and one("SELECT status FROM base_models WHERE name='gen1 with NIC'") == "provisional"
      and '<span class="tag">provisional</span>' in h, f)

# --- an engineer confirms the step: from then on the same change needs no review
gen1, with_nic = one("SELECT id FROM base_models WHERE name='gen1'"), one("SELECT id FROM base_models WHERE name='gen1 with NIC'")
h = olga.get("/reviews").get_data(as_text=True)
check("the step waits for an engineer, and whoever proposed it gets no buttons",
      "Waiting for an engineer" in h and "<strong>gen1</strong> to <strong>gen1 with NIC</strong>" in h
      and "parts: NIC 0 -&gt; 1" in h and "You proposed this, so someone else confirms or rejects it." in h and ">Confirm<" not in h, h)
h, f = post(olga, f"/steps/{gen1}/{with_nic}/confirm")
check("and the database refuses them too", f and f[0][0] == "error" and "someone other than" in f[0][1], f)
erin = client("erin")
h, f = post(erin, f"/steps/{gen1}/{with_nic}/confirm", note="a supported build")
check("an engineer confirms it", ok(f) and "moves to gen1 with NIC by itself" in f[0][1]
      and one("SELECT status FROM base_models WHERE name='gen1 with NIC'") == "confirmed" and "Waiting for an engineer" not in h, f)

# --- a rejected model is remembered: the next fitter is warned, and the work still goes through
post(bob, "/job", back="/job", key="DCOPS-102")
wo2 = one("SELECT id FROM work_orders WHERE external_key='DCOPS-102'")
post(bob, f"/job/{wo2}/swap", back=f"/job/{wo2}", **{"out": "WD-3", "in": "HT-1"})
rid4 = one("SELECT id FROM host_reviews WHERE state='open'")
h, f = decide(olga, rid4, {"new model": "reject"}, note="firmware fault on this drive family")
check("a model is rejected with a note", ok(f), f)
h, f = post(bob, f"/job/{wo2}/swap", back=f"/job/{wo2}", **{"out": "HT-1", "in": "WD-3"})
check("putting the old drive back clears it",
      ok(f) and one("SELECT count(*) FROM replacement_requests WHERE state='open'") == 0, f)
h, f = post(bob, f"/job/{wo2}/swap", back=f"/job/{wo2}", **{"out": "WD-3", "in": "HT-1"})
check("fitting the rejected model again is allowed, warned about, and reviewed",
      ok(f) and "Take note: hitachi huh72 was rejected for base model gen1 by olga" in f[0][1]
      and "firmware fault" in f[0][1] and one("SELECT count(*) FROM host_reviews WHERE state='open'") == 1, f)
h = olga.get("/reviews").get_data(as_text=True)
check("the review says the model was rejected before", "was rejected for this base model before, by olga" in h, h)
post(bob, f"/job/{wo2}/swap", back=f"/job/{wo2}", **{"out": "HT-1", "in": "WD-3"})

# --- a one-person site: the setting lets the same person decide
post(bob, f"/job/{wo2}/remove", back=f"/job/{wo2}", **{"out": "GPU-2"})
rid5 = one("SELECT id FROM host_reviews WHERE state='open'")
sql("UPDATE settings SET value='true' WHERE key='allow_self_review'")
h = bob.get("/reviews").get_data(as_text=True)
check("with self-review allowed, the person who made the change gets the button", ">Decide<" in h, h)
h, f = decide(bob, rid5, {"GPU": "base_model"}, new_base="gen1 no GPU", note="one-person site")
check("and can decide", ok(f) and one("SELECT base FROM host_fingerprint_status WHERE serial='SV-02'") == "gen1 no GPU", f)

# --- an engineer rejects a step: the hosts are reverted, and putting them back is a ticket
no_gpu = one("SELECT id FROM base_models WHERE name='gen1 no GPU'")
h = erin.get("/reviews").get_data(as_text=True)
check("an engineer sees the step, what it changes, and what rejecting would revert",
      "<strong>gen1</strong> to <strong>gen1 no GPU</strong>" in h and "parts: GPU 1 -&gt; 0" in h
      and "Reject and revert 1 host<" in h, h)
h, f = post(erin, f"/steps/{gen1}/{no_gpu}/reject", note="")
check("a rejection needs a reason", f and f[0][0] == "error", f)
h, f = post(erin, f"/steps/{gen1}/{no_gpu}/reject", note="not supported without a GPU")
back = one("SELECT ticket_key FROM replacement_requests WHERE state='open'")
check("rejecting reverts the host and raises a ticket to put it back",
      ok(f) and "Reverted: " + one("SELECT tag FROM assets WHERE serial='SV-02'") in f[0][1] and back is not None and f"Raised {back}" in f[0][1]
      and sql("SELECT base, out_of_fingerprint, open_review_id FROM host_fingerprint_status WHERE serial='SV-02'") == [("gen1", True, None)]
      and sql("SELECT status, retired_at IS NOT NULL FROM base_models WHERE name='gen1 no GPU'") == [("rejected", True)], f)
check("the review that took the step now reads as rejected, with the engineer's reason",
      sql(f"SELECT state FROM host_reviews WHERE id={rid5}") == [("rejected",)]
      and "Overturned by erin: not supported without a GPU" in one(f"SELECT decision_note FROM host_reviews WHERE id={rid5}"))

# --- switch to: a base model that already describes the host is offered, and another is refused.
# With the ticket system down the decision still stands.
server.shutdown()
server.server_close()
sql("UPDATE settings SET value='false' WHERE key='allow_self_review'")
post(bob, f"/job/{wo}/remove", back=f"/job/{wo}", **{"out": "NIC-1"})
rid6 = one("SELECT id FROM host_reviews WHERE state='open'")
h = olga.get("/reviews").get_data(as_text=True)
check("the card offers the base model that already describes the host",
      "Switch to <strong>gen1</strong>" in h and f'value="switch:{gen1}" checked' in h, h)
h, f = decide(olga, rid6, {"NIC": "base_model"}, base="new", new_base="gen1 plain")
check("making another base model for the same thing is refused",
      f and f[0][0] == "error" and "already describes this host" in f[0][1], f)
h, f = decide(olga, rid6, {"NIC": "base_model"}, base=f"switch:{gen1}")
check("switching stands with the ticket system down, and the message says the ticket was not updated",
      ok(f) and "now on base model gen1." in f[0][1] and "ticket could not be updated" in f[0][1]
      and one(f"SELECT state FROM host_reviews WHERE id={rid6}") == "accepted"
      and one("SELECT count(*) FROM base_models") == 3, f)

print(f"\n{len(fails)} failed: {fails}" if fails else "\nALL PASSED")
sys.exit(1 if fails else 0)
