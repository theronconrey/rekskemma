"""Drives assets, expected contents and work orders through the web app.
Run on a fresh database. Leaves a project in progress, for screenshots."""
import os, re, sys
os.environ["INVENTORY_DSN"] = "host=/tmp/pgtest port=54329 dbname=postgres user=postgres"
os.environ["INVENTORY_SECRET_KEY"] = "test"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import app as inv, psycopg
import accounts  # noqa: E402

fails = []
def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <<< {str(detail)[-400:]}"))
    if not cond: fails.append(name)
def client(user, role):
    accounts.ensure(user)
    c = inv.app.test_client()
    with c.session_transaction() as s: s["user"] = user; s["csrf"] = "t"; s["role"] = role
    return c
def post(c, path, back="/", **form):
    form["csrf"] = "t"
    r = c.post(path, data=form, follow_redirects=True, headers={"Referer": "http://localhost" + back})
    h = r.get_data(as_text=True)
    return h, re.findall(r'<p class="flash (\w+)" role="status">(.*?)</p>', h, re.S)
def ok(f): return bool(f) and all(c == "ok" for c, _ in f)
def err(f, text): return any(c == "error" and text in m for c, m in f)
def get(c, url):
    r = c.get(url); return r.status_code, r.get_data(as_text=True)
def sql(q):
    with psycopg.connect(os.environ["INVENTORY_DSN"]) as conn: return conn.execute(q).fetchall()
def one(q): return sql(q)[0][0]
def comm(n): return one(f"SELECT id FROM commodities WHERE name = '{n}'")
def aid(s): return one(f"SELECT id FROM assets WHERE serial = upper('{s}')")
def ast(s): return f"AST:{aid(s):06d}"

w, t, b = client("wendy", "warehouse"), client("tina", "technician"), client("bob", "technician")

# layout
post(w, "/locations", name="Warehouse"); post(w, "/loc/1/child", kind="shelf", name="Shelf A"); post(w, "/loc/2/bins", count="6")
post(w, "/locations", name="Data hall"); post(w, "/loc/3/child", kind="row", name="Row 7")

# commodities, serialized and loose
for name, extra in [("Server X1", dict(tracking="serialized", manufacturer="Acme", part_number="X1-2U")),
                    ("DIMM A", dict(tracking="serialized")), ("DIMM B", dict(tracking="serialized")),
                    ("NVMe 4TB", dict(tracking="serialized", data_bearing="1")), ("C13 cable", dict(tracking="quantity"))]:
    h, f = post(w, "/commodities", name=name, **extra); check(f"add commodity {name}", ok(f), f)
h, f = post(w, "/commodities", name="Bad drive", tracking="quantity", data_bearing="1")
check("data-bearing must be serialized", f and f[0][0] == "error", f)
check("serialized commodity stored", sql("SELECT tracking, data_bearing, manufacturer FROM commodities WHERE name='NVMe 4TB'") == [("serialized", True, None)])

# a rack enclosure standing at a rack position in the row
h, f = post(w, "/commodities", name="Rack 42U", tracking="serialized", enclosure_units="42"); check("add rack commodity", ok(f), f)
h, f = post(w, "/loc/4/child", back="/loc/4", kind="rack_position", name="01"); check("add rack position", ok(f), f)
h, f = post(w, "/bin/6/receive", back="/bin/6", serial="rk1", commodity_id=comm("Rack 42U")); check("receive rack", ok(f), f)
h, f = post(w, f"/asset/{aid('rk1')}/install", back="/", code="LOC:000004"); check("rack cannot stand in a row", err(f, "rack position"), f)
h, f = post(w, f"/asset/{aid('rk1')}/install", back="/", code="LOC:000005"); check("rack at its rack position", ok(f), f)
for u in ("/loc/5", "/loc/4", "/locations"):
    s_, h = get(w, u); check(f"GET {u}", s_ == 200, s_)

# models and part classes
for n in ("Memory 64GB", "NVMe drive"):
    h, f = post(w, "/setup/class", back="/setup", name=n); check(f"add class {n}", ok(f), f)
mem, nv = one("SELECT id FROM part_classes WHERE name='Memory 64GB'"), one("SELECT id FROM part_classes WHERE name='NVMe drive'")
for c_, n in [(mem, "DIMM A"), (mem, "DIMM B"), (nv, "NVMe 4TB")]:
    h, f = post(w, "/setup/member", back="/setup", class_id=c_, commodity_id=comm(n)); check(f"member {n}", ok(f), f)
h, f = post(w, "/setup/base", back="/setup", commodity_id=comm("Server X1"), name="X1 gen1"); check("add base", ok(f), f)
h, f = post(w, "/setup/requirement", back="/setup", base_id=1, class_id=mem, count=2); check("requirement memory", ok(f), f)
h, f = post(w, "/setup/requirement", back="/setup", base_id=1, class_id=nv, count=1); check("requirement drive", ok(f), f)
s, h = get(w, "/setup"); check("setup page lists classes and base", s == 200 and "DIMM A, DIMM B" in h and "Memory 64GB x 2" in h, h)

# a project paired with a ticket
h, f = post(w, "/work", back="/work", kind="project", title="Row 7 build", system="jira", key="DCOPS-101", url="https://jira.example/browse/DCOPS-101")
check("open project", ok(f) and "Row 7 build" in h, f)
for item, q in [(f"c:{comm('Server X1')}", 2), (f"p:{mem}", 4), (f"p:{nv}", 2), (f"c:{comm('C13 cable')}", 10)]:
    h, f = post(w, "/work/1/line", back="/work/1", item=item, qty=q); check(f"line {item}", ok(f), f)
for _ in range(2):
    h, f = post(w, "/work/1/target", back="/work/1", base_id=1, code="LOC:000004"); check("target", ok(f), f)
h, f = post(w, "/work/1/start", back="/work/1"); check("work on it", ok(f) and "You are working on this" in h and "workband" in h, f)

# receive under the project: all of it is held
h, f = post(w, "/bin/1/add", back="/bin/1", commodity_id=comm("C13 cable"), qty=10); check("receive cables", ok(f), f)
for serial, bin_, name in [("s1", 2, "Server X1"), ("s2", 2, "Server X1"), ("a1", 3, "DIMM A"), ("a2", 3, "DIMM A"), ("a3", 3, "DIMM A"),
                           ("b1", 4, "DIMM B"), ("n1", 5, "NVMe 4TB"), ("n2", 5, "NVMe 4TB")]:
    h, f = post(w, f"/bin/{bin_}/receive", back=f"/bin/{bin_}", serial=serial, commodity_id=comm(name)); check(f"receive {serial}", ok(f), f)
h, f = post(w, "/bin/3/receive", back="/bin/3", serial="a1"); check("duplicate serial refused", f and f[0][0] == "error", f)
s, h = get(w, "/bin/3")
check("serialized bin page", "Items in this bin" in h and "A1" in h and "Add stock" not in h and "Pick into a cart" not in h and "Receive a serialized item" in h and "held for work 1" in h, h)
s, h = get(w, "/bin/1"); check("loose bin shows what is held", "10 held for" in h and "Add stock" in h, h)
s, h = get(w, "/work/1")
check("progress counts receipts", "received 10 · held 10" in h and "Host not yet received" in h and "Before it can close" in h, h)
s, h = get(w, f"/commodity/{comm('DIMM A')}"); check("commodity page lists every item", "Every item" in h and "A3" in h and "Receive one" in h, h)
s, h = get(t, f"/commodity/{comm('DIMM A')}"); check("technician cannot receive", "Every item" in h and "Receive one" not in h)

# other work cannot take it
h, f = post(t, "/work", back="/work", kind="break_fix", title="Replace memory in rack 12 host"); check("open break-fix", ok(f), f)
post(t, "/work/2/start", back="/work/2")
h, f = post(t, "/bin/1/pick", back="/bin/1", cart_id="new", qty=1); check("break-fix cannot pick held stock", err(f, "reserved"), f)
h, f = post(t, f"/asset/{aid('a3')}/to-cart", back=f"/asset/{aid('a3')}", cart_id="new"); check("break-fix cannot take a held asset", f and f[0][0] == "error", f)
h, f = post(t, "/work/2/borrow", back="/work/2", code=ast("a3"), approver="tina"); check("cannot approve your own borrow", f and f[0][0] == "error", f)
h, f = post(t, "/work/2/borrow", back="/work/2", code=ast("a3"), approver="wendy"); check("borrow with approval", ok(f), f)
h, f = post(t, f"/asset/{aid('a3')}/to-cart", back=f"/asset/{aid('a3')}", cart_id="new"); check("then it can be taken", ok(f), f)
tcart = one("SELECT max(id) FROM carts")
check("refused picks left no empty carts", one("SELECT count(*) FROM carts") == 1, one("SELECT count(*) FROM carts"))
check("cart is the break-fix kit", one(f"SELECT work_order_id FROM carts WHERE id={tcart}") == 2)

# wendy kits, stages; bob claims
h, f = post(w, "/carts", back="/carts"); kit = one("SELECT max(id) FROM carts")
h, f = post(w, f"/cart/{kit}/pick", back=f"/cart/{kit}", code="BIN:000001", qty=10); check("kit cables", ok(f), f)
for sn in ("s1", "s2", "a1", "a2", "b1", "n1", "n2"):
    h, f = post(w, f"/cart/{kit}/add-asset", back=f"/cart/{kit}", code=ast(sn)); check(f"kit {sn}", ok(f), f)
s, h = get(w, f"/cart/{kit}"); check("cart shows serialized items and its work order", "Serialized items" in h and "Kit for" in h and "Row 7 build" in h and "Put away into a bin" in h, h)
h, f = post(w, f"/cart/{kit}/stage", back=f"/cart/{kit}", staged_for="bob", destination_id=3); check("stage", ok(f), f)
h, f = post(b, f"/cart/{kit}/claim", back=f"/cart/{kit}"); check("claim", ok(f), f)
post(b, "/work/1/start", back="/work/1")

# bob installs
h, f = post(b, "/target/1/assign", back="/work/1", code=ast("s1")); check("link host 1", ok(f), f)
h, f = post(b, "/target/2/assign", back="/work/1", code=ast("s2")); check("link host 2", ok(f), f)
for sn, where, slot in [("s1", ast("rk1"), "U10"), ("s2", ast("rk1"), "U12"), ("a1", ast("s1"), "DIMM 1"), ("a2", ast("s1"), "DIMM 2"),
                        ("n1", ast("s1"), "Bay 1"), ("b1", ast("s2"), "DIMM 1"), ("n2", ast("s2"), "Bay 1")]:
    h, f = post(b, f"/asset/{aid(sn)}/install", back=f"/asset/{aid(sn)}", code=where, slot=slot); check(f"install {sn}", ok(f), f)
h, f = post(b, f"/cart/{kit}/use", back=f"/cart/{kit}", commodity_id=comm("C13 cable"), qty=9, note="power for row 7"); check("use cables", ok(f), f)
stages = sql("SELECT stage FROM work_order_target_status WHERE work_order_id=1 ORDER BY target_id")
check("one verified, one installed", stages == [("verified",), ("installed",)], stages)

s, h = get(b, f"/asset/{aid('s2')}")
check("host page: expected contents with a difference", "Expected contents" not in h and 'tag below">Missing: ' in h and 'tag within">Expected' in h and "Installed in it" in h, h)
check("technician host page can ask a lead but cannot move the base model", "Move to another base model" not in h and "Dispose of it" not in h and "Condition" in h and "Ask a lead to decide" in h)
s, h = get(w, f"/asset/{aid('s2')}"); check("warehouse host page has them", "Move to another base model" in h and "Print asset tag" in h)
s, h = get(w, "/"); check("home lists open work and drifting hosts", "Open work" in h and "Hosts outside their expected contents" in h and f"{aid('s2'):06d}" in h, h)
s, h = get(b, "/"); check("technician home: work, no drift list", "Open work" in h and "Hosts outside" not in h)

# closing on evidence
h, f = post(w, "/work/1/close", back="/work/1", outcome="done"); check("close refused with reasons", f and f[0][0] == "error", f)
s, h = get(w, "/work/1"); check("blockers listed", "<li>" in h.split("Before it can close")[1][:600], h)

# condition and faulty
h, f = post(t, f"/asset/{aid('a3')}/condition", back=f"/asset/{aid('a3')}", condition="faulty", note="fails memtest"); check("mark faulty", ok(f), f)
s, h = get(t, f"/asset/{aid('a3')}"); check("faulty item cannot be installed", "Marked faulty, so it cannot be installed." in h, h)

# two more DIMMs arrive for the project
for sn in ("a4", "a5"):
    h, f = post(w, "/bin/3/receive", back="/bin/3", serial=sn, commodity_id=comm("DIMM A")); check(f"receive {sn}", ok(f), f)

# scan codes
for text, want in [(ast("s1"), f"/asset/{aid('s1')}"), ("WO:000001", "/work/1")]:
    r = w.post("/scan", data={"code": text, "csrf": "t"}); check(f"scan {text}", r.status_code == 302 and r.location.endswith(want), r.location)
r = w.post(f"/label/asset/{aid('s1')}", data={"csrf": "t"}); check("asset tag without a printer shows ZPL", b"^XA" in r.data or r.status_code == 302, r.status_code)
for u in ["/work", "/work/2", "/setup", f"/asset/{aid('n1')}", f"/asset/{aid('a3')}", f"/cart/{tcart}", "/history", "/commodities"]:
    for c_ in (w, t):
        s, h = get(c_, u); check(f"GET {u} {'ops' if c_ is w else 'tech'}", s == 200, s)

# leaving goes to a location: vendor and back, then destroyed
g1 = aid("a3")
h, f = post(t, f"/asset/{g1}/send-out", back=f"/asset/{g1}", to="Memory vendor RMA"); check("send out to a vendor location", ok(f), f)
check("it is at that location", sql(f"SELECT status, location_path FROM asset_whereabouts WHERE id={g1}") == [("out", "Memory vendor RMA")])
h, f = post(w, f"/asset/{g1}/to-bin", back=f"/asset/{g1}", code="BIN:000006", condition="faulty"); check("comes back", ok(f), f)
h, f = post(t, f"/asset/{g1}/dispose", back=f"/asset/{g1}", method="recycled"); check("recycle", ok(f), f)
check("it is at Recycled", sql(f"SELECT status, location_path FROM asset_whereabouts WHERE id={g1}") == [("disposed", "Recycled")])
s_, h = get(w, f"/asset/{g1}"); check("disposed asset page", s_ == 200, s_)
s_, h = get(w, "/loc/" + str(one("SELECT id FROM locations WHERE name='Recycled'"))); check("exit location page", s_ == 200, s_)

if "--finish" in sys.argv:
    # s2 will run one DIMM short: wendy asks for a review, a second person gives it a base model that says so
    s_, h = get(w, f"/asset/{aid('s2')}"); check("a host being built offers to ask a lead", "Ask a lead to decide" in h, h)
    h, f = post(w, f"/asset/{aid('s2')}/review", back=f"/asset/{aid('s2')}"); check("ask for a review", ok(f), f)
    rv = one("SELECT max(id) FROM host_reviews WHERE state='open'")
    form = {"new_base": "one DIMM short", "note": "Second DIMM on back order; approved to run on one"}
    for n, (key,) in enumerate(sql(f"SELECT diff_key FROM host_differences WHERE asset_id={aid('s2')}"), 1):
        form[f"k_{n}"], form[f"d_{n}"] = key, "base_model"
    h, f = post(client("olga", "warehouse"), f"/reviews/{rv}/decide", back="/reviews", **form); check("decide: new base model", ok(f), f)
    check("now verified", sql("SELECT stage FROM work_order_target_status WHERE work_order_id=1 ORDER BY target_id") == [("verified",), ("verified",)])
    h, f = post(w, "/work/1/close", back="/work/1", outcome="done", force="1"); check("close", ok(f), f)

print(f"\n{len(fails)} failed: {fails}" if fails else "\nALL PASSED")
sys.exit(1 if fails else 0)
