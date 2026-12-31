"""A job from a host, fitting a host, the base model pages and the room's eradication rule."""
import io, os, re, sys
from contextlib import redirect_stdout
HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["INVENTORY_DSN"] = "host=/tmp/pgtest port=54329 dbname=postgres user=postgres"
os.environ["INVENTORY_SECRET_KEY"] = "test"
os.environ.pop("INVENTORY_TICKETS_URL", None)
sys.path.insert(0, os.path.join(HERE, "..", "app"))
import app as inv
import fleet_load
import accounts  # noqa: E402
import psycopg

fails = []
def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <<< {str(detail)[:500]}"))
    if not cond: fails.append(name)

def sql(q, actor="alice"):
    with psycopg.connect(os.environ["INVENTORY_DSN"], autocommit=True) as conn:
        conn.execute("SELECT set_config('app.actor', %s, false)", (actor,))
        cur = conn.execute(q)
        return cur.fetchall() if cur.description else []
one = lambda q: sql(q)[0][0]

accounts.ensure("alice", "tina")
accounts.ensure("ada", admin=True)
with redirect_stdout(io.StringIO()):
    assert fleet_load.main(["load", os.path.join(HERE, "..", "docs", "fleet-load", "example"), "--as", "alice"]) == 0

def browser(user, role):
    c = inv.app.test_client()
    with c.session_transaction() as s:
        s["user"] = user; s["csrf"] = "t"; s["role"] = role
    return c
tina, alice, ada = browser("tina", "technician"), browser("alice", "warehouse"), browser("ada", "warehouse")

def post(c, url, back="/", **form):
    form["csrf"] = "t"
    r = c.post(url, data=form, follow_redirects=True, headers={"Referer": "http://localhost" + back})
    html = r.get_data(as_text=True)
    flash = [re.sub(r"<[^>]+>", "", f).strip() for f in re.findall(r'<p class="flash[^"]*"[^>]*>(.*?)</p>', html, re.S)]
    return html, " ".join(flash), r.request.path
page = lambda c, url: c.get(url).get_data(as_text=True)
ident = lambda where: one(f"SELECT id FROM assets WHERE {where}")
host, rack = ident("tag = 'SRV-0101'"), ident("tag = 'RK-0007'")

# --- 1. a job from the host --------------------------------------------------
h = page(tina, "/job")
check("with no ticket system the job page leads with starting from the host",
      "Start from the host" in h and 'name="what"' in h and h.index("Start from the host") < h.index("Find a job by its number"))
h, f, path = post(tina, "/job/host", back="/job", host="srv-0101", what="Drive in bay 1 failing")
wo = one("SELECT max(id) FROM work_orders")
check("a job starts from a host's tag", path == f"/job/{wo}" and sql(f"""SELECT kind, asset_id, external_key, opened_by, title
      FROM work_orders WHERE id = {wo}""") == [("break_fix", host, None, "tina", "Drive in bay 1 failing")], (path, f))
check("the job page says it has no ticket and can be finished here",
      f"Job {wo}" in h and "Started here by tina, with no ticket" in h and "Finish this job" in h and "SRV-0101" in h)
h, f, path = post(tina, "/job/host", back="/job", host="NW2A0101", what="again")
check("starting again on the same host reuses the open job", path == f"/job/{wo}" and "already open" in f
      and one("SELECT count(*) FROM work_orders") == 1, f)
h, f, path = post(tina, "/job/host", back="/job", host="nothing-like-this", what="x")
check("a host that is not on record is refused", "No asset has the serial" in f and one("SELECT count(*) FROM work_orders") == 1, f)
check("the open job is listed on the job page by its number", f">Job {wo}</a>" in page(tina, "/job") and "SRV-0101" in page(tina, "/job"))
h, f, path = post(tina, f"/job/{wo}/swap", back=f"/job/{wo}", **{"out": "HD3A7001", "in": "HD3A7003"})
check("work is recorded under it like any job", "Recorded as a repair" in f
      and one(f"SELECT count(*) FROM host_changes WHERE work_order_id = {wo} AND kind = 'repair'") == 1, f)
check("no ticket was needed and no review opened", one("SELECT count(*) FROM host_reviews") == 0)

# --- 2. fitting a host in a rack ----------------------------------------------
server = one("SELECT id FROM commodities WHERE name = 'Northwind S2 server'")
newbin = one("INSERT INTO bins (location_id) SELECT id FROM locations WHERE name = 'Shelf 1' RETURNING id")
fresh = one(f"SELECT receive_asset({server}, 'nw-new-1', {newbin}, 'new', NULL, NULL, NULL, 'SRV-0200')")
h, f, path = post(tina, f"/job/{wo}/fit", back=f"/job/{wo}", host="SRV-0200", rack="SRV-0101", unit="20")
check("fitting into something that is not a rack is refused", "is not a rack" in f and one(f"SELECT status FROM assets WHERE id = {fresh}") == "in_stock", f)
h, f, path = post(tina, f"/job/{wo}/fit", back=f"/job/{wo}", host="SRV-0200", rack="RK-0007", unit="eleven")
check("a unit that is not a number is refused", "counted from 1" in f, f)
h, f, path = post(tina, f"/job/{wo}/fit", back=f"/job/{wo}", host="SRV-0200", rack="RK-0007", unit="11")
check("a unit another host already takes up is refused by the rack's own rule",
      f != "" and "Recorded" not in f and one(f"SELECT status FROM assets WHERE id = {fresh}") == "in_stock", f)
h, f, path = post(tina, f"/job/{wo}/fit", back=f"/job/{wo}", host="SRV-0200", rack="RK-0007", unit="20")
check("a host is fitted in a rack from the job page", "SRV-0200 is fitted in rack RK-0007 at unit 20" in f
      and sql(f"SELECT status, parent_asset_id, start_unit FROM assets WHERE id = {fresh}") == [("installed", rack, 20)], f)
check("the fit is recorded under the job, by the technician",
      sql(f"SELECT actor, work_order_id FROM movements WHERE kind = 'asset_installed' AND asset_id = {fresh}") == [("tina", wo)])
h = page(tina, f"/job/{wo}")
check("the job page lists the fit beside the repair", "Fitted:" in h and "SRV-0200" in h and "in rack RK-0007 at unit 20" in h and "Repair:" in h)
check("the rack's page shows three hosts", page(alice, f"/asset/{rack}").count("Northwind S2 server") >= 3)

# --- 1 again: finishing ---------------------------------------------------------
h, f, path = post(tina, f"/job/{wo}/finish", back=f"/job/{wo}")
check("a job cannot be finished while the technician still holds a part from it",
      "still holding 1 part" in f and one(f"SELECT state FROM work_orders WHERE id = {wo}") != "done", f)
old = ident("serial = 'HD3A7001'")
check("the part that came out is recorded as with the technician", one(f"SELECT status FROM assets WHERE id = {old}") == "in_cart")
h, f2, path = post(tina, f"/asset/{old}/to-bin", back=f"/asset/{old}", code=f"BIN:{newbin:06d}")
check("it goes into a bin", one(f"SELECT status FROM assets WHERE id = {old}") == "in_stock", f2)
h, f, path = post(tina, f"/job/{wo}/finish", back=f"/job/{wo}")
check("the cart opened behind the scenes is closed with the job",
      one(f"SELECT count(*) FROM carts WHERE work_order_id = {wo} AND status <> 'closed'") == 0)
check("the job is finished from its page", path == "/job" and "Job finished." in f
      and sql(f"SELECT state, closed_by FROM work_orders WHERE id = {wo}") == [("done", "tina")], f)
h = page(tina, f"/job/{wo}")
check("a finished job can still be read but not added to", "Record what you did" not in h and "Finish this job" not in h and "done" in h)
h, f, path = post(tina, "/job/host", back="/job", host="SRV-0101", what="Second visit")
wo2 = one("SELECT max(id) FROM work_orders")
check("a new job can be started on the same host afterwards", wo2 != wo and path == f"/job/{wo2}")
nic = one("INSERT INTO commodities (name, tracking) VALUES ('Mystery NIC', 'serialized') RETURNING id")
nicbin = one("INSERT INTO bins (location_id) SELECT id FROM locations WHERE name = 'Shelf 1' RETURNING id")
one(f"SELECT receive_asset({nic}, 'nic-1', {nicbin}, 'used')")
h, f, path = post(tina, f"/job/{wo2}/add", back=f"/job/{wo2}", **{"in": "nic-1", "slot": "PCIe 2"})
check("an unexpected part opens a review", "review has been opened" in f and one("SELECT count(*) FROM host_reviews WHERE state = 'open'") == 1, f)
h, f, path = post(tina, f"/job/{wo2}/finish", back=f"/job/{wo2}")
check("a job finishes even while a lead's review is open, and says so",
      "Job finished." in f and "stays with a lead" in f and one(f"SELECT state FROM work_orders WHERE id = {wo2}") == "done"
      and one("SELECT count(*) FROM host_reviews WHERE state = 'open'") == 1, f)

class Connected:
    available, name = True, "fake"
real = inv.TICKETS
inv.TICKETS = Connected()
h = page(tina, "/job")
h2, f, path = post(tina, "/job/host", back="/job", host="SRV-0102", what="no ticket")
check("with a ticket system connected, jobs start from tickets only",
      "Start from the host" not in h and "start from a ticket in fake" in f.lower() and one("SELECT count(*) FROM work_orders") == 2, f)
inv.TICKETS = real

# --- 3. base models ---------------------------------------------------------------
h = page(alice, "/base-models")
check("the base models page lists each one under its host model, with what it holds and how many hosts",
      "<h2>Northwind S2 server</h2>" in h and "As found 01" in h and "As found 02" in h
      and "2 \u00d7 64 GB DDR5 RDIMM" in h and "1 \u00d7 3.84 TB NVMe U.2" in h, re.findall(r"<td>[^<]*</td>", h))
check("the navigation and the review page both lead to it",
      'href="/base-models"' in page(tina, "/") and 'href="/base-models"' in page(alice, "/reviews") and "2 base models" in page(alice, "/reviews"))
b2 = one("SELECT id FROM base_models WHERE name = 'As found 02'")
h = page(alice, f"/base-model/{b2}")
check("a base model's page shows what a host on it holds, exactly",
      "What a host on it holds" in h and re.search(r"64 GB DDR5 RDIMM</td><td class=\"num\">2<", h) is not None, h[:300])
check("and the models accepted on it, with who accepted them", "Kestrel 64GB DDR5" in h and "Halden 3.84TB NVMe" in h and "alice" in h)
check("and the hosts on it by tag, marking one in review", "SRV-0101" in h and "in review" in h and "SRV-0102" not in h)
check("a base model that does not exist is not found", alice.get("/base-model/9999").status_code == 404)
# a provisional one, proposed by a lead in the open review
cls = one("INSERT INTO part_classes (name) VALUES ('Network card') RETURNING id")
sql(f"INSERT INTO part_class_members (part_class_id, commodity_id) VALUES ({cls}, {nic})")
rid = one("SELECT id FROM host_reviews WHERE state = 'open'")
keys = [r[0] for r in sql(f"SELECT diff_key FROM host_differences WHERE asset_id = {host}")]
import json
sql(f"SELECT decide_review({rid}, '{json.dumps({k: 'base_model' for k in keys})}'::jsonb, 'runs with a card', NULL, 'As found 02 with card')", actor="alice")
h = page(alice, "/base-models")
check("a base model a lead proposed shows as provisional, under the one it came from, with what differs",
      "As found 02 with card" in h and "provisional" in h and "waiting for an engineer" in h
      and "Network card 0 -&gt; 1; also accepts Mystery NIC" in h and "commodity " not in h, re.findall(r"Differs by.*?</table>", h, re.S)[:1])
b3 = one("SELECT id FROM base_models WHERE name = 'As found 02 with card'")
h = page(alice, f"/base-model/{b3}")
check("its page says where it came from and that the change waits for an engineer",
      "came from" in h and "As found 02</a>" in h and "confirm or reject" in h and "Changes to and from it" in h and "proposed by alice" in h)
sql(f"SELECT reject_step({b2}, {b3}, 'not supported')", actor="ada")
h = page(alice, "/base-models")
check("a rejected base model leaves the list, and can be shown again",
      "As found 02 with card" not in h and 'name="retired"' in h
      and "As found 02 with card" in alice.get("/base-models?retired=1", follow_redirects=True).get_data(as_text=True))
alice.get("/base-models?retired=")

# --- 4. the room's rule for data eradication ---------------------------------------
room = one("SELECT id FROM locations WHERE name = 'Colo A cage 1'")
stock = one("SELECT id FROM locations WHERE name = 'Stock room'")
h = page(alice, "/locations")
check("the rooms list shows each room's rule", "drives wiped before leaving" in h and "drives may leave unwiped" in h)
h = page(alice, f"/loc/{room}")
check("a room's page states the rule, and offers no change to someone who is not an administrator",
      "Data eradication" in h and "Required" in h and "Change the rule" not in h and "An administrator sets this" in h)
check("a row inside the room has no rule of its own", "Data eradication" not in page(alice, f"/loc/{one('SELECT id FROM locations WHERE kind = $$row$$')}"))
h, f, path = post(alice, f"/loc/{room}/wipe", back=f"/loc/{room}", required="no", understood="yes")
check("someone who is not an administrator cannot change it", "Only an administrator" in f
      and one(f"SELECT wipe_required FROM locations WHERE id = {room}") is True, f)
h = page(ada, f"/loc/{room}")
check("an administrator is offered the change", "Change the rule" in h and "Stop requiring it in this room" in h)
h, f, path = post(ada, f"/loc/{room}/wipe", back=f"/loc/{room}", required="no")
check("switching it off needs the box ticked", "Tick the box" in f and one(f"SELECT wipe_required FROM locations WHERE id = {room}") is True, f)
drive = ident("serial = 'HD3A7002'")
check("while required, the drive in that room needs a wipe before it leaves", one(f"SELECT asset_wipe_required({drive})") is True)
h, f, path = post(ada, f"/loc/{room}/wipe", back=f"/loc/{room}", required="no", understood="yes")
check("an administrator can switch it off", "can now leave Colo A cage 1 without being wiped" in f
      and one(f"SELECT wipe_required FROM locations WHERE id = {room}") is False and "Not required" in h, f)
check("the change is on the log with the administrator's name",
      sql(f"SELECT actor, note FROM movements WHERE kind = 'location_setting' AND location_id = {room}")
      == [("ada", "data wipe requirement turned off")])
check("and it takes effect: the drive no longer needs a wipe to leave", one(f"SELECT asset_wipe_required({drive})") is False)
h, f, path = post(ada, f"/loc/{room}/wipe", back=f"/loc/{room}", required="no", understood="yes")
check("asking for what is already so changes nothing", "already set that way" in f
      and one(f"SELECT count(*) FROM movements WHERE kind = 'location_setting' AND location_id = {room}") == 1, f)
h, f, path = post(ada, f"/loc/{stock}/wipe", back=f"/loc/{stock}", required="yes")
check("switching it on needs no box, and is logged", "must now be wiped or destroyed before they leave Stock room" in f
      and one(f"SELECT wipe_required FROM locations WHERE id = {stock}") is True
      and one(f"SELECT count(*) FROM movements WHERE kind = 'location_setting' AND location_id = {stock}") == 1, f)
shelf = one("SELECT id FROM locations WHERE name = 'Shelf 1'")
h, f, path = post(ada, f"/loc/{shelf}/wipe", back=f"/loc/{shelf}", required="no", understood="yes")
check("the rule cannot be set on anything but a room", "set per room" in f, f)

print("\nALL PASSED" if not fails else f"\n{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
