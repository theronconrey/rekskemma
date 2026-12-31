"""Receiving against a ticket or a project: the Receive page, and receiving item after item against an order.

Each section below is one line of "What done looks like" in docs/plans/receiving.md, and every
check's name starts with the number of the line it covers. Run on a fresh database:

    ./pg.sh start && python3 test_receiving.py
"""
import io, json, os, re, sys, urllib.request
from contextlib import redirect_stdout
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import fake_tickets   # noqa: E402

server, TICKET_URL = fake_tickets.start()
os.environ["INVENTORY_DSN"] = "host=/tmp/pgtest port=54329 dbname=postgres user=postgres"
os.environ["INVENTORY_SECRET_KEY"] = "test"
os.environ["INVENTORY_TICKETS_URL"] = TICKET_URL
os.environ["INVENTORY_TICKETS_NAME"] = "fake"
sys.path.insert(0, os.path.join(HERE, "..", "app"))
import app as inv
import fleet_load
import tickets
import accounts  # noqa: E402
import psycopg

fails = []
def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <<< {str(detail)[:700]}"))
    if not cond: fails.append(name)

def sql(q, actor="ada"):
    with psycopg.connect(os.environ["INVENTORY_DSN"], autocommit=True) as conn:
        conn.execute("SELECT set_config('app.actor', %s, false)", (actor,))
        cur = conn.execute(q)
        return cur.fetchall() if cur.description else []
one = lambda q, actor="ada": sql(q, actor)[0][0]

accounts.ensure("ada", admin=True)
accounts.ensure("lars", "carl", "tina", "nobody")
with redirect_stdout(io.StringIO()):
    assert fleet_load.main(["load", os.path.join(HERE, "..", "docs", "fleet-load", "example"), "--as", "ada"]) == 0

def browser(user, view="warehouse"):
    c = inv.app.test_client()
    with c.session_transaction() as s:
        s["user"] = user; s["csrf"] = "t"; s["role"] = view
    return c
B = {n: browser(n) for n in ("ada", "lars", "carl", "tina", "nobody")}
page = lambda who, url: B[who].get(url, follow_redirects=True).get_data(as_text=True)
def post(who, url, **form):
    """Send a form. Returns the page it ends on, what the page said at the top, and that page's address."""
    form["csrf"] = "t"
    r = B[who].post(url, data=form, follow_redirects=True, headers={"Referer": "http://localhost/receive"})
    html = r.get_data(as_text=True)
    flash = [re.sub(r"<[^>]+>", "", f).strip() for f in re.findall(r'<p class="flash[^"]*"[^>]*>(.*?)</p>', html, re.S)]
    return html, " ".join(flash), r.request.full_path.rstrip("?")
def working_on(who):
    with B[who].session_transaction() as s:
        return s.get("work_order")
def stop(who):
    with B[who].session_transaction() as s:
        s.pop("work_order", None)
def choose(who, **chosen):
    """Set the filter bar through an address, as a person would. Anything not given is cleared."""
    B[who].get("/account?" + "&".join(f"{k}={chosen.get(k, '')}" for k in ("room", "by", "days", "retired")))
main = lambda h: h[h.index("<main"):h.index("</main>")]
nav = lambda h: re.findall(r'<a href="([^"]+)"( aria-current="page")?>\s*<svg', h)
def line(h):
    found = re.search(r'<p class="narrowed">(.*?)</p>', h)
    return found.group(1) if found else None
def part(h, start, end=None):
    """The page from one heading to the next."""
    if start not in h: return ""
    h = h[h.index(start):]
    return h[:h.index(end)] if end and end in h else h
def open_forms(h):
    """The forms in a page that are open: not in a fold, and not a row's control in a table."""
    m = re.sub(r"<details>.*?</details>", "", main(h), flags=re.S)
    m = re.sub(r"<table>.*?</table>", "", m, flags=re.S)
    return re.findall(r'<form[^>]*action="([^"]*)"', m)
listed = lambda h: [int(n) for n in re.findall(r'<td><a href="/receive/(\d+)">', part(main(h), "<h2>Orders that are open</h2>"))]
due = lambda h, wo: (re.search(rf'<a href="/receive/{wo}">.*?<td class="num">(.*?)</td>', main(h), re.S) or [None, ""])[1]
offered = lambda h: [int(n) for n in re.findall(r'<option value="BIN:0*(\d+)">', main(h))]
def progress(wo, item):
    return sql(f"SELECT needed, received FROM work_order_progress WHERE work_order_id = {wo} AND item = '{item}'")[0]
def off(h):
    """The rows under "Not on the order": (what it is, how many, why)."""
    rows = re.findall(r"<tr>\s*<td>(.*?)</td>\s*<td class=\"num\">(\d+)</td>\s*<td><span[^>]*>(.*?)</span></td>",
                      part(main(h), "<h3>Not on the order</h3>", "</table>"), re.S)
    return [(re.sub(r"<[^>]+>", "", a).strip(), int(n), why) for a, n, why in rows]
def add_ticket(key, title):
    body = json.dumps({"key": key, "title": title}).encode()
    urllib.request.urlopen(urllib.request.Request(TICKET_URL + "/tickets", data=body, method="POST")).read()

# --- Who may do what, and where --------------------------------------------------------------------------
# ada and lars hold field logistics everywhere; carl holds it in the cage only; tina is a technician
# everywhere and holds no field logistics; nobody holds no function at all.
cage = one("SELECT id FROM locations WHERE name = 'Colo A cage 1'")
stock = one("SELECT id FROM locations WHERE name = 'Stock room'")
shelf = one("SELECT id FROM locations WHERE name = 'Shelf 1'")
everyone = one("SELECT id FROM groups WHERE name = 'Everyone'")
sql(f"SELECT save_group({everyone}, 'Everyone', true, true, ARRAY[]::text[], NULL, ARRAY[]::text[])")
sql("SELECT save_group(NULL, 'Logistics', true, false, ARRAY['logistics'], NULL, ARRAY['ada', 'lars'])")
sql(f"SELECT save_group(NULL, 'Cage logistics', false, false, ARRAY['logistics'], ARRAY[{cage}]::bigint[], ARRAY['carl'])")
sql("SELECT save_group(NULL, 'Technicians', true, false, ARRAY['technician'], NULL, ARRAY['tina'])")
may = lambda who, room: one(f"SELECT may('{who}', ARRAY['logistics'], {room})")
check("the people are who the checks need: field logistics everywhere, in the cage only, a technician, and no function",
      [may("lars", stock), may("carl", cage), may("carl", stock), may("tina", stock), may("nobody", "NULL")]
      == [True, True, False, False, False] and one("SELECT may('tina', ARRAY['technician'])"))

commodity = lambda name: one(f"SELECT id FROM commodities WHERE name = '{name}'")
drive, memory, server_model, cable = (commodity(n) for n in ("Halden 3.84TB NVMe", "Kestrel 64GB DDR5",
                                                             "Northwind S2 server", "Cat6a patch cable 2m"))
cable_bin = one(f"SELECT id FROM bins WHERE commodity_id = {cable} AND quantity > 0")
e1, e2, e3, e4, e5 = (r[0] for r in sql(f"INSERT INTO bins (location_id) SELECT {shelf} FROM generate_series(1, 5) RETURNING id"))
cage_host = one("SELECT id FROM assets WHERE tag = 'SRV-0101'")

# Orders: a receiving order with two lines, a project with a line that names a class of parts, a closed one,
# one of another kind, and one about a host in the cage.
wo_recv = one("SELECT open_work_order('receiving', 'Drives and cables from Halden')", "lars")
sql(f"INSERT INTO work_order_lines (work_order_id, commodity_id, quantity) VALUES ({wo_recv}, {drive}, 2), ({wo_recv}, {cable}, 10)")
wo_proj = one("SELECT open_work_order('project', 'Build out row 4')", "ada")
memory_class = one("SELECT id FROM part_classes WHERE name = '64 GB DDR5 RDIMM'")
sql(f"INSERT INTO work_order_lines (work_order_id, part_class_id, quantity) VALUES ({wo_proj}, {memory_class}, 1)")
sql(f"INSERT INTO work_order_lines (work_order_id, commodity_id, quantity) VALUES ({wo_proj}, {cable}, 5)")
wo_closed = one("SELECT open_work_order('receiving', 'Last month''s delivery')", "lars")
sql(f"SELECT close_work_order({wo_closed}, 'done', true)", "lars")
wo_other = one("SELECT open_work_order('audit', 'Count the cables')", "lars")
wo_cage = one(f"SELECT open_work_order('receiving', 'Spares for the cage host', {cage_host})", "lars")
wo_paired = one("SELECT open_work_order('receiving', 'Order PO-77', NULL, 'fake', 'PO-77', NULL)", "ada")

# --- 1. In the navigation; lists open receiving and project orders with what is still due ------------------
h = page("lars", "/receive")
places = [p[0] for p in nav(h)]
check("1: Receive is in the warehouse view's navigation, after Work, with an icon",
      places[:3] == ["/job", "/work", "/receive"] and "<span>Receive</span>" in h, places)
check("1: and it is marked as the page you are on, here and on an order's receiving page",
      [p[0] for p in nav(h) if p[1]] == ["/receive"]
      and [p[0] for p in nav(page("lars", f"/receive/{wo_recv}")) if p[1]] == ["/receive"], nav(h))
check("1: the technician view's navigation does not have it, and the page still opens from there",
      "/receive" not in [p[0] for p in nav(browser("lars", "technician").get("/").get_data(as_text=True))]
      and browser("lars", "technician").get("/receive").status_code == 200)
check("1: the list has the open receiving and project orders, newest first",
      listed(h) == [wo_paired, wo_cage, wo_proj, wo_recv], listed(h))
check("1: each says how many items are still due", "12 still due" in due(h, wo_recv) and "6 still due" in due(h, wo_proj)
      and "nothing listed" in due(h, wo_paired), (due(h, wo_recv), due(h, wo_proj), due(h, wo_paired)))
check("1: a closed order is not listed", wo_closed not in listed(h) and "Last month" not in main(h))
check("1: an open order of another kind is not listed", wo_other not in listed(h))
check("1: the page keeps the shape: one open step, the table, and the rest folded",
      open_forms(h) == ["/receive/ticket"] and main(h).count("<h2>") == 3 and "<h2>Other changes</h2>" in h
      and '<summary>A delivery with no order</summary>' in h, (open_forms(h), re.findall(r"<h2>.*?</h2>", main(h))))

# --- 2. A ticket: one already paired, a new one, an unknown one; and no ticket system -----------------------
h, f, at = post("lars", "/receive/ticket", key="po-77")
check("2: a ticket key that is already paired opens that order's receiving page",
      at == f"/receive/{wo_paired}" and "Order PO-77" in main(h) and working_on("lars") == wo_paired, (at, f))
before = one("SELECT count(*) FROM work_orders")
h, f, at = post("lars", "/receive/ticket", key="DCOPS-104")
new = sql("SELECT id, kind, title, external_system, external_key, opened_by, state FROM work_orders ORDER BY id DESC LIMIT 1")[0]
check("2: a new key opens a receiving work order from the ticket and pairs it",
      one("SELECT count(*) FROM work_orders") == before + 1
      and new[1:] == ("receiving", "Check cabling in cage 12", "fake", "DCOPS-104", "lars", "open"), new)
check("2: and goes to its receiving page, as the one being worked on",
      at == f"/receive/{new[0]}" and working_on("lars") == new[0] and "fake DCOPS-104" in main(h), at)
h, f, at = post("lars", "/receive/ticket", key="DCOPS-104")
check("2: the same key again finds that order and opens no second one",
      at == f"/receive/{new[0]}" and one("SELECT count(*) FROM work_orders") == before + 1, at)
stop("lars")
h, f, at = post("lars", "/receive/ticket", key="NOPE-1")
check("2: an unknown key says so and opens nothing", "There is no ticket" in f and "NOPE-1" in f and at == "/receive"
      and one("SELECT count(*) FROM work_orders") == before + 1 and working_on("lars") is None, (f, at))
h, f, at = post("lars", "/receive/ticket", key="DCOPS-090")
check("2: a ticket that is closed says so and opens nothing", f == "Ticket DCOPS-090 is closed." and at == "/receive"
      and one("SELECT count(*) FROM work_orders") == before + 1, (f, at))
check("2: with a ticket system the way in is on the page, and names the system",
      'action="/receive/ticket"' in page("lars", "/receive") and "looked up in fake" in page("lars", "/receive"))
real = inv.TICKETS
inv.TICKETS = tickets.NoTickets()
h = page("lars", "/receive")
check("2: with no ticket system the ticket way in is absent", 'action="/receive/ticket"' not in h and "Ticket number" not in main(h)
      and "Start from a ticket" not in h)
check("2: then a delivery with no order is the open step, and the list of orders is still there",
      open_forms(h) == ["/receive/none"] and "<h2>Other changes</h2>" not in h and wo_recv in listed(h), open_forms(h))
h, f, at = post("lars", "/receive/ticket", key="DCOPS-102")
check("2: with no ticket system a key sent anyway opens nothing", "No ticket system is connected" in f
      and one("SELECT count(*) FROM work_orders") == before + 1, f)
inv.TICKETS = real

# --- 3. No order ----------------------------------------------------------------------------------------
h, f, at = post("lars", "/receive/none", what="Two pallets   from Halden, driver had no papers")
unordered = sql("SELECT id, kind, title, opened_by, state, external_key FROM work_orders ORDER BY id DESC LIMIT 1")[0]
check("3: no order: a receiving work order is opened, titled Delivery with no order and the line given",
      unordered[1:3] == ("receiving", "Delivery with no order: Two pallets from Halden, driver had no papers")
      and unordered[4:] == ("open", None), unordered)
check("3: it is opened by this person", unordered[3] == "lars", unordered)
check("3: it is the one being worked on, and its receiving page is where it goes",
      working_on("lars") == unordered[0] and at == f"/receive/{unordered[0]}" and "You are working on this" in main(h), at)
check("3: it stays open in Work", "Delivery with no order: Two pallets" in main(page("lars", "/work")))
count = one("SELECT count(*) FROM work_orders")
h, f, at = post("lars", "/receive/none", what="  ")
check("3: with nothing said about what arrived, nothing is opened", one("SELECT count(*) FROM work_orders") == count and "Enter" in f, f)
stop("lars")

# --- 4. Receiving against a line: a serialized item, then loose stock ---------------------------------------
h, f, at = post("lars", f"/receive/{wo_recv}/start")
check("4: starting on an open order makes it the one being worked on and opens its receiving page",
      at == f"/receive/{wo_recv}" and working_on("lars") == wo_recv and "You are working on this" in main(h), at)
check("4: what is due lists each line with needed, received and still to come",
      all(t in part(main(h), "<h2>What is due</h2>") for t in ("Needed", "Received", "Still to come", "Halden 3.84TB NVMe", "Cat6a patch cable 2m"))
      and re.findall(r'<td class="num">(?:<span[^>]*>)?(\d+)', part(main(h), "<h2>What is due</h2>")) == ["2", "0", "2", "10", "0", "10"],
      part(main(h), "<h2>What is due</h2>")[:600])
check("4: the lines come first under What it is, then everything else",
      re.search(r'<optgroup label="On the order">\s*<option value="%d"[^>]*>Halden 3.84TB NVMe</option>' % drive, h) is not None
      and f'<option value="{server_model}">Northwind S2 server</option>' in part(h, '<optgroup label="Not on the order">'),
      part(h, "<select name=\"item\"")[:500])
check("4: the receiving page has one open form, and a link to the work order",
      open_forms(h) == [f"/receive/{wo_recv}"] and f'<a href="/work/{wo_recv}">' in main(h), open_forms(h))
moves = one("SELECT count(*) FROM movements")
h, f, at = post("lars", f"/receive/{wo_recv}", item=str(drive), shown="", choose="1")
check("4: choosing a line fills in what it is and receives nothing yet",
      at == f"/receive/{wo_recv}?item={drive}" and one("SELECT count(*) FROM movements") == moves
      and f'<option value="{drive}" selected>' in h and 'name="serial"' in h and 'name="tag"' in h and 'name="qty"' not in main(h), at)
check("4: a serialized item is offered the bins that hold it and the empty ones, and not a bin of another type",
      set(offered(h)) >= {e1, e2, e3} and cable_bin not in offered(h)
      and one(f"SELECT id FROM bins WHERE commodity_id = {drive} AND quantity > 0") in offered(h), offered(h))
h, f, at = post("lars", f"/receive/{wo_recv}", item=str(drive), shown=str(drive), code=f"BIN:{e1:06d}", serial="hdrcv0001", tag="rcv-0001")
asset = sql("SELECT id, bin_id, commodity_id, status, serial FROM assets WHERE tag = 'RCV-0001'")
check("4: receiving a serialized item against a line creates the asset in the bin, with its tag",
      len(asset) == 1 and asset[0][1:] == (e1, drive, "in_stock", "HDRCV0001") and "Received Halden 3.84TB NVMe as asset RCV-0001." in f, (asset, f))
check("4: and the line's received count goes up by one", progress(wo_recv, "Halden 3.84TB NVMe") == (2, 1), progress(wo_recv, "Halden 3.84TB NVMe"))
check("4: the receipt is recorded against the work order", one(f"""SELECT work_order_id FROM movements
      WHERE kind = 'asset_received' AND asset_id = {asset[0][0]}""") == wo_recv)
h, f, at = post("lars", f"/receive/{wo_recv}", item=str(drive), shown=str(drive), code=f"BIN:{e1:06d}", serial="hdrcv0002")
check("4: the tag is optional: without one the item is given a tag",
      one("SELECT tag FROM assets WHERE serial = 'HDRCV0002'") not in (None, "") and "Received Halden 3.84TB NVMe as asset" in f, f)
h, f, at = post("lars", f"/receive/{wo_recv}", item=str(cable), shown=str(drive), code=f"BIN:{e1:06d}")
check("4: choosing loose stock asks for a quantity and no serial",
      at.startswith(f"/receive/{wo_recv}?item={cable}") and 'name="qty"' in main(h) and 'name="serial"' not in main(h), at)
check("4: loose stock is offered the bin that holds it and the empty ones, and not a bin of another type",
      cable_bin in offered(h) and e2 in offered(h) and e1 not in offered(h), offered(h))
had = one(f"SELECT quantity FROM bins WHERE id = {cable_bin}")
h, f, at = post("lars", f"/receive/{wo_recv}", item=str(cable), shown=str(cable), code=f"BIN:{cable_bin:06d}", qty="4")
check("4: receiving loose stock raises the bin by the quantity",
      one(f"SELECT quantity FROM bins WHERE id = {cable_bin}") == had + 4 and f == "Received 4 Cat6a patch cable 2m.", f)
check("4: and raises the line by the quantity", progress(wo_recv, "Cat6a patch cable 2m") == (10, 4), progress(wo_recv, "Cat6a patch cable 2m"))
check("4: what is due on the page follows",
      re.findall(r'<td class="num">(?:<span[^>]*>)?(\d+)', part(main(h), "<h2>What is due</h2>", "<h3>")) == ["2", "2", "0", "10", "4", "6"],
      part(main(h), "<h2>What is due</h2>")[:600])
check("4: nothing is held under a receiving order", one(f"SELECT count(*) FROM stock_reservations WHERE work_order_id = {wo_recv}") == 0
      and one(f"SELECT count(*) FROM assets WHERE reserved_work_order_id = {wo_recv}") == 0)

# --- 6 (before). Everything so far is on the order ---------------------------------------------------------
check("6: while everything received is on the order, there is no Not on the order list on either page",
      "Not on the order</h3>" not in page("lars", f"/receive/{wo_recv}") and "Not on the order</h3>" not in page("lars", f"/work/{wo_recv}"))

# --- 5. Under a project, what is received is held for it ----------------------------------------------------
h, f, at = post("ada", f"/receive/{wo_proj}/start")
check("5: a project's receiving page says what is received is held for it", "held for this project" in main(h))
check("5: a line that names a class of parts offers each part in the class under On the order",
      re.search(r'<optgroup label="On the order">.*?<option value="%d"[^>]*>Kestrel 64GB DDR5 \(64 GB DDR5 RDIMM\)</option>' % memory,
                part(h, '<select name="item"', '<optgroup label="Not on the order">'), re.S) is not None, part(h, '<select name="item"')[:500])
h, f, at = post("ada", f"/receive/{wo_proj}", item=str(memory), shown=str(memory), code=f"BIN:{e2:06d}", serial="KSRCV0001", tag="RCV-0002")
check("5: under a project order a serialized item received is held for the project",
      sql("SELECT bin_id, reserved_work_order_id FROM assets WHERE tag = 'RCV-0002'") == [(e2, wo_proj)], f)
check("5: and it counts on the line that names its class", progress(wo_proj, "64 GB DDR5 RDIMM") == (1, 1), progress(wo_proj, "64 GB DDR5 RDIMM"))
h, f, at = post("ada", f"/receive/{wo_proj}", item=str(cable), shown=str(cable), code=f"BIN:{e3:06d}", qty="3")
check("5: under a project order loose stock received is held for the project",
      sql(f"SELECT bin_id, quantity FROM stock_reservations WHERE work_order_id = {wo_proj}") == [(e3, 3)]
      and one(f"SELECT quantity FROM bins WHERE id = {e3}") == 3, f)
check("5: the work order's page says what is held", f'3 Cat6a patch cable 2m held in <a href="/bin/{e3}">' in page("ada", f"/work/{wo_proj}"))
stop("ada")

# --- 6. Not on the order: no line for it, and beyond a line's count -----------------------------------------
h, f, at = post("lars", f"/receive/{wo_recv}", item=str(server_model), shown=str(server_model), code=f"BIN:{e4:06d}", serial="NWRCV0001", tag="RCV-0003")
check("6: an item that matches no line is received all the same",
      sql("SELECT bin_id FROM assets WHERE tag = 'RCV-0003'") == [(e4,)] and "Received Northwind S2 server as asset RCV-0003." in f, f)
check("6: and the page says at once that it is not on the order", "It is not on the order. It is received all the same." in f, f)
h, f, at = post("lars", f"/receive/{wo_recv}", item=str(drive), shown=str(drive), code=f"BIN:{e1:06d}", serial="HDRCV0003", tag="RCV-0004")
check("6: an item beyond a line's count is received all the same",
      sql("SELECT bin_id FROM assets WHERE tag = 'RCV-0004'") == [(e1,)] and progress(wo_recv, "Halden 3.84TB NVMe") == (2, 3)
      and "It is not on the order." in f, f)
h, f, at = post("lars", f"/receive/{wo_recv}", item=str(cable), shown=str(cable), code=f"BIN:{cable_bin:06d}", qty="8")
check("6: loose stock that goes past a line's count is received in full", one(f"SELECT quantity FROM bins WHERE id = {cable_bin}") == had + 12
      and progress(wo_recv, "Cat6a patch cable 2m") == (10, 12), f)
want = [("Northwind S2 server RCV-0003", 1, "no line for it"), ("Halden 3.84TB NVMe RCV-0004", 1, "more than the order"),
        ("Cat6a patch cable 2m", 2, "more than the order")]
h = page("lars", f"/receive/{wo_recv}")
check("6: the receiving page lists them under Not on the order, each with a mark, and only them", off(h) == want, off(h))
check("6: what was within the order is not in that list", "RCV-0001" not in part(main(h), "<h3>Not on the order</h3>"))
h = page("lars", f"/work/{wo_recv}")
check("6: the work order's page shows the same list", off(h) == want, off(h))
check("6: on the work order's page it is a third-level heading inside What it needs, and the page keeps to four headings",
      h.index("<h2>What it needs</h2>") < h.index("<h3>Not on the order</h3>") < h.index("<h2>Before it can close</h2>")
      and main(h).count("<h2>") <= 4, re.findall(r"<h[23]>.*?</h[23]>", main(h)))
check("6: the work order's page for a receiving order has a Receive against this link, in the facts and not in a form",
      f'<a href="/receive/{wo_recv}">Receive against this</a>' in h[h.index("<h1>"):h.index("<h2>", h.index("<h1>"))]
      and "<form" not in h[h.index("<h1>"):h.index("<h2>", h.index("<h1>"))])
check("6: so has a project's page, and one of another kind has not",
      f'<a href="/receive/{wo_proj}">Receive against this</a>' in page("lars", f"/work/{wo_proj}")
      and "Receive against this" not in page("lars", f"/work/{wo_other}"))
check("6: an order where everything is within its lines has no such list", "Not on the order</h3>" not in page("lars", f"/work/{wo_proj}")
      and "Not on the order</h3>" not in page("lars", f"/receive/{wo_proj}"))
post("lars", f"/receive/{unordered[0]}", item=str(cable), shown=str(cable), code=f"BIN:{cable_bin:06d}", qty="2")
h = page("lars", f"/work/{unordered[0]}")
check("6: under a delivery with no order everything is not on the order, on both pages",
      off(h) == [("Cat6a patch cable 2m", 2, "no line for it")] == off(page("lars", f"/receive/{unordered[0]}"))
      and main(h).count("<h2>") <= 4, off(h))
post("lars", f"/receive/{wo_recv}/start")

# --- 7. The form keeps the bin for the next item -------------------------------------------------------------
h, f, at = post("lars", f"/receive/{wo_recv}", item=str(drive), shown=str(drive), code=f"BIN:{e1:06d}", serial="HDRCV0004")
check("7: after an item the page comes back to the same order, with what it is and the bin kept",
      at == f"/receive/{wo_recv}?item={drive}&bin={e1}" and f'<option value="{drive}" selected>' in h, at)
check("7: the form keeps the bin for the next item", f'name="code" list="bins-that-take-it" value="BIN:{e1:06d}"' in h,
      re.findall(r'<input name="code"[^>]*>', h))
check("7: the serial and the tag are empty again, ready for the next", re.search(r'<input name="serial"[^>]*value=', h) is None
      and re.search(r'<input name="tag"[^>]*value=', h) is None)
h, f, at = post("lars", f"/receive/{wo_recv}", item=str(cable), shown=str(cable), code=f"BIN:{cable_bin:06d}", qty="1")
check("7: loose stock keeps its bin too", f'value="BIN:{cable_bin:06d}"' in h and at.endswith(f"bin={cable_bin}"), at)
h, f, at = post("lars", f"/receive/{wo_recv}", item=str(drive), shown=str(cable), code=f"BIN:{cable_bin:06d}")
check("7: a bin is not kept for an item it cannot take", 'name="code" list="bins-that-take-it" value=""' in h, re.findall(r'<input name="code"[^>]*>', h))

# --- 8. Who may: no field logistics anywhere; field logistics in another room --------------------------------
for who in ("nobody", "tina"):
    r = B[who].get("/receive")
    h = r.get_data(as_text=True)
    check(f"8: {who}, with no field logistics anywhere, sees the Receive page and its list",
          r.status_code == 200 and wo_recv in listed(h), r.status_code)
    check(f"8: {who} sees the Read only notice and no form", '<p class="notice"><strong>Read only.</strong> Needs field logistics.</p>' in main(h)
          and "<form" not in main(h) and "<button" not in main(h), re.findall(r"<form[^>]*>", main(h)))
    r = B[who].get(f"/receive/{wo_recv}")
    h = r.get_data(as_text=True)
    check(f"8: {who} sees an order's receiving page, what is due and what is not on the order, with Read only and no form",
          r.status_code == 200 and "<strong>Read only.</strong> Needs field logistics." in main(h) and "<form" not in main(h)
          and "What is due" in h and off(h)[:3] == want, re.findall(r"<form[^>]*>", main(h)))
    r = B[who].get(f"/receive/{wo_recv}?item={drive}&bin={e1}")
    check(f"8: {who} gets no form by asking for an item in the address either", "<form" not in main(r.get_data(as_text=True)))
assets = one("SELECT count(*) FROM assets")
h, f, at = post("carl", f"/receive/{wo_recv}", item=str(drive), shown="", choose="1")
check("8: someone with field logistics in another room is offered the form", open_forms(h) == [f"/receive/{wo_recv}"] and "Read only" not in main(h))
check("8: and is offered no bin in a room where they do not hold it",
      not set(offered(h)) & {e1, e2, e3, e4, e5, cable_bin}, offered(h))
h, f, at = post("carl", f"/receive/{wo_recv}", item=str(drive), shown=str(drive), code=f"BIN:{e1:06d}", serial="HDCARL001", tag="CARL-1")
check("8: for a bin in this room the database refuses them, and the page shows that refusal",
      f == "Not allowed. Needs field logistics in Stock room." and at.startswith(f"/receive/{wo_recv}"), (f, at))
check("8: nothing was received", one("SELECT count(*) FROM assets") == assets and sql("SELECT 1 FROM assets WHERE tag = 'CARL-1'") == [])
had = one(f"SELECT quantity FROM bins WHERE id = {cable_bin}")
h, f, at = post("carl", f"/receive/{wo_recv}", item=str(cable), shown=str(cable), code=f"BIN:{cable_bin:06d}", qty="5")
check("8: the same for loose stock", f == "Not allowed. Needs field logistics in Stock room."
      and one(f"SELECT quantity FROM bins WHERE id = {cable_bin}") == had, f)
h, f, at = post("lars", f"/receive/{wo_recv}", item=str(cable), shown=str(cable), code=f"BIN:{e1:06d}", qty="1")
check("8: a bin that holds another type is refused by the database, and that refusal is shown as it is",
      "still holds stock; empty it before changing its commodity" in f and one(f"SELECT commodity_id FROM bins WHERE id = {e1}") == drive, f)
stop("carl")

# --- 9. A closed order cannot be received against ----------------------------------------------------------
h = page("lars", f"/receive/{wo_closed}")
check("9: a closed order's receiving page says it cannot be received against, and links to the order",
      "<strong>This work order is done.</strong> Nothing can be received against it." in main(h)
      and f'<a href="/work/{wo_closed}">See the work order</a>' in main(h), main(h)[:600])
check("9: it offers no form", "<form" not in main(h) and "Read only" not in main(h))
moves = one("SELECT count(*) FROM movements")
h, f, at = post("lars", f"/receive/{wo_closed}", item=str(cable), shown=str(cable), code=f"BIN:{cable_bin:06d}", qty="1")
check("9: a closed order cannot be received against: a receipt sent anyway is refused and nothing is recorded",
      "Work order %d is done. Nothing can be received against it." % wo_closed in f and one("SELECT count(*) FROM movements") == moves
      and one(f"SELECT quantity FROM bins WHERE id = {cable_bin}") == had, f)
before = working_on("lars")
h, f, at = post("lars", f"/receive/{wo_closed}/start")
check("9: nor can it be started on", "Nothing can be received against it." in f and working_on("lars") == before, f)
wo_cancelled = one("SELECT open_work_order('receiving', 'Order that was called off', NULL, 'fake', 'PO-78', NULL)", "lars")
sql(f"SELECT close_work_order({wo_cancelled}, 'cancelled', true)", "lars")
h, f, at = post("lars", "/receive/ticket", key="PO-78")
check("9: a ticket paired with a cancelled order opens that order's page, which says so, and no new order",
      at == f"/receive/{wo_cancelled}" and "This work order is cancelled." in main(h) and "<form" not in main(h)
      and working_on("lars") == before and one("SELECT count(*) FROM work_orders WHERE external_key = 'PO-78'") == 1, (at, f))
check("9: the work order's page for a closed order has no Receive against this link",
      "Receive against this" not in page("lars", f"/work/{wo_closed}"))

# --- 10. Done here -----------------------------------------------------------------------------------------
post("lars", f"/receive/{wo_recv}/start")
h = page("lars", f"/receive/{wo_recv}")
check("10: Done here is on the receiving page, folded under Other changes",
      re.search(r"<summary>Done here</summary>\s*<form method=\"post\" action=\"/receive/%d/done\">" % wo_recv, main(h)) is not None
      and open_forms(h) == [f"/receive/{wo_recv}"], open_forms(h))
check("10: before it, the order is the one being worked on", working_on("lars") == wo_recv and "Working on" in h)
h, f, at = post("lars", f"/receive/{wo_recv}/done")
check("10: Done here stops working on the order and goes back to the start",
      working_on("lars") is None and at == "/receive" and 'class="workband"' not in h, (at, f))
check("10: and leaves it open", one(f"SELECT state FROM work_orders WHERE id = {wo_recv}") == "open" and wo_recv in listed(h)
      and "stays open" in f, f)
moves = one(f"SELECT count(*) FROM movements WHERE work_order_id = {wo_recv}")
h, f, at = post("lars", f"/receive/{wo_recv}", item=str(cable), shown=str(cable), code=f"BIN:{cable_bin:06d}", qty="1")
check("10: receiving on its page afterwards is still recorded against it, and makes it the one being worked on again",
      one(f"SELECT count(*) FROM movements WHERE work_order_id = {wo_recv}") == moves + 1 and working_on("lars") == wo_recv, f)
post("lars", f"/receive/{wo_recv}/done")

# --- 11. Room and Person narrow the list, and the top line says so --------------------------------------------
stock_host = one("SELECT id FROM assets WHERE tag = 'RCV-0003'")        # the server received into the stock room above
wo_stock = one(f"SELECT open_work_order('receiving', 'Rails for the stock room server', {stock_host})", "ada")
choose("lars")
h = page("lars", "/receive")
check("11: with nothing chosen every open receiving and project order is listed, and no line says otherwise",
      {wo_recv, wo_proj, wo_cage, wo_stock, wo_paired, unordered[0]} <= set(listed(h)) and line(h) is None, (listed(h), line(h)))
everything = set(listed(h))
choose("lars", room=cage)
h = page("lars", "/receive")
check("11: Room narrows the list as it narrows Work: orders about a host elsewhere go, orders about no host stay",
      wo_cage in listed(h) and wo_stock not in listed(h) and set(listed(h)) == everything - {wo_stock}, listed(h))
check("11: and the top line says so", line(h) == "Colo A cage 1.", line(h))
check("11: it is the same narrowing as Work's", (f"/work/{wo_cage}\"" in page("lars", "/work")) and (f"/work/{wo_stock}\"" not in page("lars", "/work")))
choose("lars", room=stock)
h = page("lars", "/receive")
check("11: the other room keeps the other order", wo_stock in listed(h) and wo_cage not in listed(h) and line(h) == "Stock room.", (listed(h), line(h)))
choose("lars", by="ada")
h = page("lars", "/receive")
mine = {r[0] for r in sql("""SELECT id FROM work_orders WHERE opened_by = 'ada' AND kind IN ('receiving', 'project')
                             AND state IN ('open', 'in_progress')""")}
check("11: Person narrows the list to the orders that person opened", set(listed(h)) == mine and wo_proj in mine and wo_recv not in mine, listed(h))
check("11: and the top line names the person", line(h) == "ada.", line(h))
choose("lars", room=cage, by="lars", days=7)
h = page("lars", "/receive")
check("11: Room and Person together", wo_cage in listed(h) and wo_stock not in listed(h) and wo_proj not in listed(h)
      and set(listed(h)) == {r[0] for r in sql(f"""SELECT id FROM work_orders WHERE opened_by = 'lars' AND kind IN ('receiving', 'project')
                                                   AND state IN ('open', 'in_progress') AND id <> {wo_stock}""")}, listed(h))
check("11: the top line names both, and not the period, which does not narrow this page", line(h) == "Colo A cage 1 · lars.", line(h))
h = page("lars", f"/receive/{wo_stock}")
check("11: an order someone has opened is never hidden by the bar", "Rails for the stock room server" in main(h) and line(h) is None, line(h))
choose("lars")

# --- 12. Every existing suite passes: run each tests/test_*.py on a fresh database. Here, only that nothing
#         this plan touched on the older pages has moved. -----------------------------------------------------
h = page("lars", "/job")
check("12: the Job page still starts from a ticket, through the same pairing", 'name="key"' in h and "looked up in fake" in h)
add_ticket("DCOPS-300", "SV-09: fan failing")
c = browser("tina", "technician")
r = c.post("/job", data={"csrf": "t", "key": "dcops-300"}, follow_redirects=True)
job = sql("SELECT id, kind, external_system, external_key, opened_by FROM work_orders WHERE external_key = 'DCOPS-300'")
check("12: a job opened from a ticket is still a break-fix paired with it", len(job) == 1 and job[0][1:] == ("break_fix", "fake", "DCOPS-300", "tina")
      and r.request.path == f"/job/{job[0][0]}", job)
h, f, at = post("lars", "/receive/ticket", key="DCOPS-300")
check("12: a ticket already paired with a job is used as it is for receiving, and no second order is opened",
      at == f"/receive/{job[0][0]}" and one("SELECT count(*) FROM work_orders WHERE external_key = 'DCOPS-300'") == 1, at)
check("12: a bin's page still receives as before", 'action="/bin/%d/receive"' % e5 in page("lars", f"/bin/{e5}"))

server.shutdown()
print(f"\n{len(fails)} failed: {fails}" if fails else "\nALL PASSED")
sys.exit(1 if fails else 0)
