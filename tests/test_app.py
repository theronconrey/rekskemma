import os, re, socket, sys, threading
os.environ["INVENTORY_DSN"] = "host=/tmp/pgtest port=54329 dbname=postgres user=postgres"
os.environ["INVENTORY_SECRET_KEY"] = "test"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import app as inv
import accounts  # noqa: E402
import psycopg

fails = []
def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <<< {detail[:300]}"))
    if not cond: fails.append(name)

def client(user, role="warehouse"):
    accounts.ensure(user)
    c = inv.app.test_client()
    with c.session_transaction() as s:
        s["user"] = user; s["csrf"] = "t"; s["role"] = role
    return c

def post(c, url, **form):
    form["csrf"] = "t"
    parts = url.strip("/").split("/")
    page = "/" + "/".join(parts[:2]) if len(parts) == 3 and parts[0] != "label" else "/"
    r = c.post(url, data=form, follow_redirects=True, headers={"Referer": "http://localhost" + page})
    return r, r.get_data(as_text=True)

def flashes(html):
    return re.findall(r'<p class="flash (\w+)" role="status">(.*?)</p>', html, re.S)

def loc(name):
    return sql(f"SELECT id FROM locations WHERE name = '{name}'")[0][0]

def sql(q):
    with psycopg.connect(os.environ["INVENTORY_DSN"]) as conn:
        return conn.execute(q).fetchall()

a = client("alice")

# not signed in -> login; missing csrf -> 400
anon = inv.app.test_client()
r = anon.get("/"); check("anonymous is sent to sign-in", r.status_code == 302 and "/login" in r.location)
r = a.post("/carts", data={}); check("POST without CSRF token is refused", r.status_code == 400)
r = anon.post("/login", data={"name": "  Dave  ", "csrf": "x"}); check("login POST without session token refused", r.status_code == 400)

# locations
r, h = post(a, "/locations", name="Room 1"); check("add room", ("ok", "Added room Room 1.") in flashes(h) and "<h1>Room 1" in h, h)
r, h = post(a, "/loc/1/child", kind="row", name="Row A"); check("add row", "Added row Row A." in h, h)
r, h = post(a, "/loc/2/child", kind="section", name="Section 4"); check("add section", "Added section" in h, h)
r, h = post(a, "/loc/3/child", kind="shelf", name="Shelf 3"); check("add shelf", "Added shelf" in h, h)
r, h = post(a, "/loc/4/child", kind="row", name="Bad"); check("row under shelf refused", any(c == "error" for c, _ in flashes(h)), h)
r, h = post(a, "/loc/4/bins", count="3"); check("add 3 bins", "Added 3 bins" in h, h)
h = a.get("/loc/4").get_data(as_text=True)
check("shelf page lists bins with positions", "000001" in h and ">01<" in h and ">03<" in h and "Room 1 / Row A / Section 4 / Shelf 3" in h, h)
r, h = post(a, "/locations", name="Room 2")
R2 = loc("Room 2")
r, h = post(a, f"/loc/{R2}/child", kind="shelf", name="Freestanding"); check("shelf directly in a room", "Added shelf" in h, h)
FS = loc("Freestanding")
r, h = post(a, f"/loc/{FS}/bins", count="2")  # bins 4,5

# commodities
r, h = post(a, "/commodities", name="SFP28 optic"); check("add commodity shows on-screen QR", "<svg" in h and "CID:000001" in h, h)
r, h = post(a, "/commodities", name="C13 cable", unit="each")

# stock
r, h = post(a, "/bin/1/add", commodity_id="1", qty="20"); check("add stock to empty bin", ("ok", "Added 20.") in flashes(h), h)
r, h = post(a, "/bin/2/add", commodity_id="2", qty="50")
h = a.get("/bin/1").get_data(as_text=True); check("bin page shows quantity and commodity", '<p class="big">20</p>' in h and "SFP28 optic" in h, h)
r, h = post(a, "/bin/1/add", commodity_id="2", qty="1"); check("second type in a stocked bin refused", any("still holds stock" in m for _, m in flashes(h)), h)
r, h = post(a, "/bin/1/remove", qty="999"); check("remove more than held refused, friendly", ("error", "That bin does not hold enough stock.") in flashes(h), h)
r, h = post(a, "/bin/1/add", qty="abc"); check("non-numeric quantity refused", ("error", "Enter a whole number greater than zero.") in flashes(h), h)
r, h = post(a, "/bin/3/add", qty="5", commodity_id=""); check("stock without commodity refused, friendly", ("error", "Choose a commodity for this bin first.") in flashes(h), h)

# scanning
for text, want in [("BIN:000001", "/bin/1"), ("bin-2", "/bin/2"), ("LOC:000004", "/loc/4"), ("CID000001", "/commodity/1"), ("  cart:7 ", "/cart/7")]:
    r = a.post("/scan", data={"code": text, "csrf": "t"}); check(f"scan {text!r} -> {want}", r.status_code == 302 and r.location.endswith(want), r.location)
r, h = post(a, "/scan", code="hello"); check("unrecognised scan gives an error", any("not a code I recognise" in m for _, m in flashes(h)), h)
r = a.get("/bin/999"); check("unknown bin is a 404 page", r.status_code == 404 and "Nothing matches" in r.get_data(as_text=True))

# transfer between bins
r, h = post(a, "/bin/1/transfer", code="BIN:000003", qty="2"); check("transfer to empty bin", "Transferred 2 to bin 3." in h, h)
r, h = post(a, "/bin/1/transfer", code="LOC:000004", qty="2"); check("transfer to a location code refused", any("bin code is needed" in m for _, m in flashes(h)), h)
r, h = post(a, "/bin/1/transfer", code="BIN:000002", qty="2"); check("transfer into bin of another type refused", any(c == "error" for c, _ in flashes(h)), h)

# carts
r, h = post(a, "/bin/1/pick", cart_id="new", qty="8"); check("pick into a new cart", "Picked 8 into cart 1." in h, h)
r, h = post(a, "/cart/1/pick", code="BIN:000002", qty="30"); check("pick second type from cart page", "Picked 30 from bin 2." in h and "C13 cable" in h, h)
r, h = post(a, "/cart/1/pick", code="BIN:000001", qty="500"); check("over-pick refused, friendly", ("error", "That bin does not hold enough stock.") in flashes(h), h)
b = client("bob"); c = client("carol")
r, h = post(b, "/cart/1/pick", code="BIN:000001", qty="1"); check("bob cannot pick into alice's cart", any("responsibility of alice" in m for _, m in flashes(h)), h)
r, h = post(b, "/cart/1/claim"); check("claim before staging refused", any("has not been staged" in m for _, m in flashes(h)), h)
r, h = post(a, "/cart/1/stage", staged_for="Bob", destination_id=str(R2)); check("stage for bob headed to Room 2", "Cart staged for bob." in h and "Contents are frozen" in h and "headed for Room 2" in h, h)
r, h = post(a, "/cart/1/pick", code="BIN:000001", qty="1"); check("staged cart is frozen", any("staged and waiting" in m for _, m in flashes(h)), h)
h = b.get("/").get_data(as_text=True); check("bob's home lists the claimable cart", "Staged carts I can claim" in h and "from alice · 38 items" in h and "Cart 1" in h, h)
h = a.get("/").get_data(as_text=True); check("alice's home shows her staged cart with item count", "38 items · for bob" in h, h)
h = a.get("/carts").get_data(as_text=True); check("carts list shows item count", '<td class="num">38</td>' in h, h)
h = c.get("/").get_data(as_text=True); check("carol's home does not list it", "from alice" not in h, h)
r, h = post(c, "/cart/1/claim"); check("carol cannot claim a cart staged for bob", any("was staged for bob" in m for _, m in flashes(h)), h)
r, h = post(a, f"/loc/{R2}/retire"); check("destination room cannot retire while cart inbound", any(c2 == "error" for c2, _ in flashes(h)), h)
r, h = post(b, "/cart/1/claim"); check("bob claims", "You are now responsible for cart 1." in h and "responsible: <strong>bob</strong> (you)" in h, h)
r, h = post(b, "/cart/1/put", commodity_id="1", code="BIN:000004", qty="6"); check("put optics away in Room 2", "Put 6 away in bin 4." in h, h)
r, h = post(b, "/cart/1/put", commodity_id="2", code="BIN:000004", qty="5"); check("cables into the optics bin refused", any(c2 == "error" for c2, _ in flashes(h)), h)
r, h = post(b, "/cart/1/put", commodity_id="2", code="BIN:000005", qty="30"); check("put cables away", "Put 30 away in bin 5." in h, h)
r, h = post(b, "/cart/1/use", commodity_id="1", qty="2", note="rack 12 uplinks"); check("use parts on a job", "Recorded 2 used." in h and "rack 12 uplinks" in h, h)
r, h = post(b, "/cart/1/use", commodity_id="1", qty="1"); check("use more than the cart holds refused", any("holds only 0" in m for _, m in flashes(h)), h)
r, h = post(b, "/cart/1/close"); check("close empty cart", "Cart 1 closed." in h, h)

# moves, retire
r, h = post(a, "/bin/2/move", code=f"LOC:{FS:06d}", position="A1"); check("move bin to another shelf", "Bin moved." in h and "Room 2 / Freestanding" in h and "position A1" in h, h)
r, h = post(a, "/bin/2/move", code="LOC:000001"); check("bin onto a room refused", any("only be placed on a shelf" in m for _, m in flashes(h)), h)
r, h = post(a, "/loc/2/move", code=f"LOC:{R2}"); check("move row to Room 2", "Moved." in h and "Room 2 / Row A" in h, h)
r, h = post(a, f"/loc/{R2}/move", code="LOC:000004"); check("room under a shelf refused", any(c2 == "error" for c2, _ in flashes(h)), h)
r, h = post(a, "/bin/1/retire"); check("retire non-empty bin refused, friendly", ("error", "A bin can only be retired when it is empty.") in flashes(h), h)
r, h = post(a, "/loc/4/rename", name="Shelf 3 (top)"); check("rename location", "Renamed to Shelf 3 (top)." in h, h)

# pages
for url, needle in [("/locations", "Room 1"), ("/commodities", "SFP28 optic"), ("/carts", "Carts"), ("/history", "Used 2 SFP28 optic from cart 1: rack 12 uplinks"),
                    (f"/loc/{R2}", "Stock here"), ("/commodity/1", "In bins: 18"), ("/cart/1", "closed")]:
    r = a.get(url); h = r.get_data(as_text=True); check(f"GET {url}", r.status_code == 200 and needle in h, h[-600:])

# labels: preview without a printer, then a fake printer on a socket
r, h = post(a, "/label/bin/1"); check("label preview without printer", "^XA" in h and "BIN:000001" in h and "nothing was printed" in h, h)
received = []
srv = socket.socket(); srv.bind(("127.0.0.1", 0)); srv.listen(1)
def serve():
    conn, _ = srv.accept(); data = b""
    while chunk := conn.recv(65536): data += chunk
    received.append(data); conn.close()
t = threading.Thread(target=serve); t.start()
inv.PRINTER_HOST, inv.PRINTER_PORT = "127.0.0.1", srv.getsockname()[1]
r, h = post(a, "/label/shelf-bins/4"); t.join(5)
z = received[0].decode() if received else ""
check("shelf labels sent to printer socket", "Sent 2 labels to the printer." in h and z.count("^XA") == 2 and "BIN:000001" in z and "BIN:000003" in z, h + z)
inv.PRINTER_PORT = 1
r, h = post(a, "/label/location/4"); check("unreachable printer reported, not a crash", any("Could not reach the printer" in m for _, m in flashes(h)), h)

# two views: same pages, different sections shown
t = client("tina", "technician"); w = a
def has(c, url, *needles): h = c.get(url).get_data(as_text=True); return [n in h for n in needles]
check("tech bin page: pick only", has(t, "/bin/1", "Pick into a cart", "Add stock", "Transfer to another bin", "Remove stock", "Print bin label", "Retire this") == [True, False, False, False, False, False])
check("warehouse bin page: everything", all(has(w, "/bin/1", "Pick into a cart", "Add stock", "Transfer to another bin", "Remove stock", "Print bin label", "Retire this")))
check("tech nav: carts and find stock only", has(t, "/", ">Carts<", ">Find stock<", ">Locations<", ">History<") == [True, True, False, False])
check("warehouse nav: all four", all(has(w, "/", ">Locations<", ">Commodities<", ">Carts<", ">History<")))
check("tech shelf page: no management", has(t, "/loc/4", "Bins on this shelf", "Add bins", "Print labels", "Rename", "Retire this") == [True, False, False, False, False])
check("tech commodities: browse only", has(t, "/commodities", "SFP28 optic", "Add a commodity") == [True, False])
check("tech commodity page: QR, no edit", has(t, "/commodity/1", "<svg", "Edit name or unit") == [True, False])
r, h = post(t, "/bin/1/pick", cart_id="new", qty="2"); tcart = sql("SELECT max(id) FROM carts")[0][0]
check("tech cart page has use-on-a-job", has(t, f"/cart/{tcart}", "Use on a job", "Put away into a bin", "Hand over") == [True, True, True])
r, h = post(t, f"/cart/{tcart}/stage", staged_for="alice")
r, h = post(w, f"/cart/{tcart}/claim")
check("warehouse cart page hides use-on-a-job", has(w, f"/cart/{tcart}", "Use on a job", "Put away into a bin", "Hand over") == [False, True, True])
r, h = post(w, f"/cart/{tcart}/put", commodity_id="1", code="BIN:000001", qty="2"); r, h = post(w, f"/cart/{tcart}/close")
r = t.post("/role", data={"csrf": "t"}, follow_redirects=True); h = r.get_data(as_text=True)
check("switch view", "Now showing the warehouse operations view." in h and ">Locations<" in h, h)
norole = inv.app.test_client()
with norole.session_transaction() as s0: s0["user"] = "old"; s0["csrf"] = "t"
check("session without a view is sent to sign-in", norole.get("/").status_code == 302)
accounts.ensure("zed")
with norole.session_transaction() as s0: s0["csrf"] = "t"     # the stale session was cleared; a fresh form has a new token
r = norole.post("/login", data={"csrf": "t", "name": "Zed", "password": "wrong", "role": "technician"}, follow_redirects=True)
check("a wrong password is refused", "do not match" in r.get_data(as_text=True))
r = norole.post("/login", data={"csrf": "t", "name": "Zed", "password": accounts.PASSWORD}, follow_redirects=True)
check("sign-in needs a view chosen", "Choose what you do" in r.get_data(as_text=True))
r = norole.post("/login", data={"csrf": "t", "name": "Zed", "password": accounts.PASSWORD, "role": "technician"}, follow_redirects=True)
check("sign-in as technician", ">zed</a> · Technician" in r.get_data(as_text=True), r.get_data(as_text=True)[:900])

# totals: 20 optics - 2 used = 18; 50 cables
tot = sql("SELECT name, in_bins, in_carts FROM commodity_totals ORDER BY 1")
check("totals conserved", tot == [("C13 cable", 50, 0), ("SFP28 optic", 18, 0)], str(tot))
actors = sql("SELECT DISTINCT actor FROM movements ORDER BY 1")
check("log records the signed-in user", actors == [("alice",), ("bob",), ("tina",)], str(actors))

print(f"\n{len(fails)} failed" if fails else "\nALL PASSED")
sys.exit(1 if fails else 0)
