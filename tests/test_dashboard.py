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


import subprocess


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <<< {str(detail)[-600:]}"))
    if not cond:
        fails.append(name)


def sql(q):
    with psycopg.connect(os.environ["INVENTORY_DSN"], autocommit=True) as conn:
        cur = conn.execute(q)
        return cur.fetchall() if cur.description else []


def one(q):
    return sql(q)[0][0]


# the demo data: a warehouse and three colos, with seven weeks of work
out = subprocess.run([sys.executable, os.path.join(os.path.dirname(os.path.abspath(__file__)), "seed_demo.py"),
                      os.environ["INVENTORY_DSN"]], capture_output=True, text=True)
check("the demo data loads", out.returncode == 0 and "Done." in out.stdout, out.stdout + out.stderr)

check("four rooms hold stock or hardware",
      [r[0] for r in sql("SELECT DISTINCT room FROM stock_by_room ORDER BY 1")]
      == ["Colo A cage 1", "Colo B cage 4", "Colo C suite 2", "Warehouse"])
check("the warehouse has 8 spare drives and 24 cables available",
      sql("SELECT commodity, available FROM stock_by_room WHERE room='Warehouse' AND commodity IN ('HDD 18TB','Cable DAC 3m') ORDER BY 1")
      == [("Cable DAC 3m", 24), ("HDD 18TB", 8)])
check("a colo shows what is installed, on a cart and on its shelf",
      sql("SELECT available, on_carts, installed FROM stock_by_room WHERE room='Colo A cage 1' AND commodity='HDD 18TB'") == [(1, 1, 8)])
check("the fleet is nine hosts across three base models, two of them differing",
      sql("SELECT base_model, came_from, hosts, differing FROM fleet_by_base_model ORDER BY 1")
      == [("compute gen1", None, 4, 0), ("storage gen1", None, 3, 2), ("storage gen1 dual NIC", "storage gen1", 2, 0)])
check("parts are counted by model",
      sql("SELECT model_key, installed FROM parts_by_model WHERE part_class='Drive 18TB' ORDER BY 1")
      == [("seagate st18000nm", 2), ("toshiba mg09", 1), ("wd wuh721818", 17)])
check("drift now: two hosts differ, two reviews wait, nothing to put back, three base models",
      sql("SELECT hosts_differing, hosts_with_base_model, open_reviews, waiting_put_back, base_models FROM drift_now") == [(2, 9, 2, 0, 3)])
weeks = sql("SELECT repairs, adds, removes, reviews_opened, accepted, rejected, restored, open_at_week_end, base_models_total FROM weekly_drift(7)")
check("the weeks tell the story, newest first", weeks == [
    (0, 0, 1, 1, 0, 0, 0, 2, 3),    # a card pulled, undecided
    (0, 2, 1, 1, 0, 0, 0, 1, 3),    # GPU back, a Toshiba drive in
    (1, 1, 1, 1, 0, 1, 0, 0, 3),    # Seagate is now a repair; second card follows a confirmed step; GPU removal rejected
    (0, 2, 1, 2, 2, 0, 0, 0, 3),    # first Seagate accepted; a new base model
    (2, 0, 0, 0, 0, 0, 0, 0, 2),    # like-for-like repairs
    (0, 54, 0, 0, 0, 0, 0, 0, 2),   # the build
    (0, 0, 0, 0, 0, 0, 0, 0, 2)], weeks)
check("a snapshot was kept for each week",
      one("SELECT count(DISTINCT taken_on) FROM snapshots") == 7)
check("the trend shows hosts moving between base models",
      sorted(sql("SELECT label, then_value, now_value, change FROM snapshot_trend('hosts', 35)"))
      == [("Compute server 2U / compute gen1", 4, 4, 0), ("Storage server 4U / storage gen1", 5, 3, -2),
          ("Storage server 4U / storage gen1 dual NIC", 0, 2, 2)])
check("and Seagate and Toshiba taking the place of WD",
      sorted(sql("SELECT label, change FROM snapshot_trend('parts', 35) WHERE change <> 0"))
      == [("Drive 18TB / seagate st18000nm", 2), ("Drive 18TB / toshiba mg09", 1), ("Drive 18TB / wd wuh721818", -3),
          ("NIC / mellanox cx6", 1)])
check("taking a snapshot twice in a day keeps one",
      one("SELECT take_snapshot()") == one("SELECT take_snapshot()")
      and one("SELECT count(*) FROM (SELECT 1 FROM snapshots WHERE taken_on = current_date GROUP BY metric, key HAVING count(*) > 1) x") == 0)

flows = sql("""SELECT week_starting, from_base_model, from_differs, to_base_model, to_differs, hosts FROM drift_flows
               WHERE from_base_model IS NULL OR (from_base_model, from_differs) IS DISTINCT FROM (to_base_model, to_differs)
               ORDER BY week_starting, from_base_model NULLS FIRST, to_base_model, to_differs""")
moves = [(f[1], f[2], f[3], f[4], f[5]) for f in flows]
check("the drift flows trace each host's standing week by week", moves == [
    (None, False, "compute gen1", False, 4), (None, False, "storage gen1", False, 5),      # built
    ("storage gen1", False, "storage gen1 dual NIC", False, 1),                              # a new base model
    ("compute gen1", False, "compute gen1", True, 1),                                        # GPU removal rejected
    ("storage gen1", False, "storage gen1 dual NIC", False, 1),                              # followed a confirmed step
    ("compute gen1", True, "compute gen1", False, 1),                                        # GPU put back
    ("storage gen1", False, "storage gen1", True, 1),                                        # Toshiba, undecided
    ("storage gen1", False, "storage gen1", True, 1)], moves)                                # card pulled, undecided
check("every week accounts for all nine hosts once they are built",
      sql("SELECT DISTINCT sum(hosts) FROM drift_flows GROUP BY week_starting") == [(9,)])

# two people open the dashboard at the same moment on a day with no snapshot yet
import threading
errors = []


def snap():
    try:
        with psycopg.connect(os.environ["INVENTORY_DSN"], autocommit=True) as conn:
            conn.execute("SELECT take_snapshot()")
    except Exception as exc:   # noqa: BLE001
        errors.append(repr(exc))


for _ in range(5):
    sql("DELETE FROM snapshots WHERE taken_on = current_date")
    threads = [threading.Thread(target=snap) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
check("snapshots taken at the same moment take turns and do not collide", errors == []
      and one("SELECT count(*) FROM (SELECT 1 FROM snapshots WHERE taken_on = current_date GROUP BY metric, key HAVING count(*) > 1) x") == 0,
      errors[:2])

# the page
accounts.ensure("olga")
c = inv.app.test_client()
with c.session_transaction() as s:
    s["user"], s["csrf"], s["role"] = "olga", "t", "technician"
r = c.get("/dashboard")
h = r.get_data(as_text=True)
check("the dashboard page loads with its four sections", r.status_code == 200 and all(
    t in h for t in (">Drift<", ">Server models<", ">Parts<", ">Available in each location<")), h[:400])
check("it is in the navigation, marked as the page you are on", '<a href="/dashboard" aria-current="page">' in h and "<span>Dashboard</span>" in h)
check("every table sits in a container that scrolls, so none runs past its card",
      h.count("<table>") == h.count('<div class="scroll"><table>') and '<main class="wide">' in h, h[:200])
check("drift shows the counts and the change", "2 of 9" in h and '<span class="up">+2</span>' in h, h)
check("server models show the lineage", "storage gen1 dual NIC" in h and "<td>storage gen1</td>" in h, h)
check("parts show a fall as well as a rise", '<span class="down">-3</span>' in h and "seagate st18000nm" in h, h)
check("the Sankey is drawn, with a legend, a hatch for hosts that differ, and the moves as a table",
      '<svg class="sankey"' in h and h.count("<path d=") >= 10 and 'fill="url(#hatch)"' in h
      and "differs from its base model" in h and "The moves, as a table" in h
      and "<td>storage gen1</td><td>storage gen1 dual NIC</td>" in h, h[:300])
check("each block and band says what it is on hover",
      "2 hosts: storage gen1 to storage gen1, differs" not in h and "1 host: storage gen1 to storage gen1 dual NIC, week of" in h
      and "2 · storage gen1 dual NIC" in h, h[:300])
warehouse = one("SELECT id FROM locations WHERE name = 'Warehouse'")
h = c.get(f"/dashboard?room={warehouse}&days=7", follow_redirects=True).get_data(as_text=True)
check("one room can be picked, and the comparison period changed",
      "Colo B cage 4</td>" not in h and "Warehouse</td>" in h and f'<option value="{warehouse}" selected>' in h
      and '<option value="7" selected>' in h and 'class="filters"' in h, h)
h = c.get("/dashboard?days=5", follow_redirects=True).get_data(as_text=True)
check("an odd period is ignored, and the period stays as it was", '<option value="7" selected>' in h, h)
since = lambda h: re.search(r"Change is measured against ([^.]*)\.", h).group(1)
check("with no period chosen it compares with 30 days ago",
      since(c.get("/dashboard?days=", follow_redirects=True).get_data(as_text=True))
      == since(c.get("/dashboard?days=30", follow_redirects=True).get_data(as_text=True)))

server.shutdown()
print(f"\n{len(fails)} failed: {fails}" if fails else "\nALL PASSED")
sys.exit(1 if fails else 0)
