"""Asset tags: an item keeps the tag it carries, and the tag finds it."""
import os, re, sys
os.environ["INVENTORY_DSN"] = "host=/tmp/pgtest port=54329 dbname=postgres user=postgres"
os.environ["INVENTORY_SECRET_KEY"] = "test"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import app as inv
import accounts  # noqa: E402
import psycopg

fails = []
def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <<< {str(detail)[:300]}"))
    if not cond: fails.append(name)

def sql(q):
    with psycopg.connect(os.environ["INVENTORY_DSN"], autocommit=True) as conn:
        cur = conn.execute("SELECT set_config('app.actor', 'alice', false)")
        cur = conn.execute(q)
        return cur.fetchall() if cur.description else []

def refused(q):
    try:
        sql(q); return ""
    except psycopg.Error as exc:
        return str(exc).splitlines()[0]

accounts.ensure("alice")
c = inv.app.test_client()
with c.session_transaction() as s:
    s["user"] = "alice"; s["csrf"] = "t"; s["role"] = "warehouse"

def post(url, page, **form):
    form["csrf"] = "t"
    r = c.post(url, data=form, follow_redirects=True, headers={"Referer": "http://localhost" + page})
    return r.get_data(as_text=True)

room = sql("INSERT INTO locations (kind, name) VALUES ('room', 'Stock') RETURNING id")[0][0]
shelf = sql(f"INSERT INTO locations (kind, name, parent_id) VALUES ('shelf', 'S1', {room}) RETURNING id")[0][0]
bin_ = sql(f"INSERT INTO bins (location_id) VALUES ({shelf}) RETURNING id")[0][0]
drive = sql("""INSERT INTO commodities (name, tracking, data_bearing) VALUES ('Drive', 'serialized', true)
               RETURNING id""")[0][0]

# an item with no tag is given its number, padded
a1 = sql(f"SELECT receive_asset({drive}, 'sn1', {bin_})")[0][0]
check("an item without a tag gets its padded number", sql(f"SELECT tag FROM assets WHERE id = {a1}")[0][0] == f"{a1:06d}")

# an item that carries a tag keeps it, in capitals
a2 = sql(f"SELECT receive_asset({drive}, 'sn2', {bin_}, 'used', NULL, NULL, NULL, ' it-00417 ')")[0][0]
check("an existing tag is kept, trimmed and in capitals", sql(f"SELECT tag FROM assets WHERE id = {a2}")[0][0] == "IT-00417")
msg = refused(f"SELECT receive_asset({drive}, 'sn3', {bin_}, 'used', NULL, NULL, NULL, 'IT-00417')")
check("a tag cannot be used twice", "already on record" in msg, msg)
check("the refused item was not created", sql("SELECT count(*) FROM assets WHERE serial = 'SN3'")[0][0] == 0)
msg = refused(f"UPDATE assets SET tag = 'OTHER' WHERE id = {a2}")
check("a tag cannot be changed", msg != "", msg)

# a loaded tag that looks like the next number does not stop the next receive
nxt = sql("SELECT max(id) + 2 FROM assets")[0][0]
a3 = sql(f"SELECT receive_asset({drive}, 'sn4', {bin_}, 'used', NULL, NULL, NULL, '{nxt:06d}')")[0][0]
a4 = sql(f"SELECT receive_asset({drive}, 'sn5', {bin_})")[0][0]
t4 = sql(f"SELECT tag FROM assets WHERE id = {a4}")[0][0]
check("a number already taken as a tag is stepped past", a4 == nxt and t4 == f"{nxt:06d}-1", (a3, a4, t4))

# the app: receive with a tag, find by it, show it
html = post(f"/bin/{bin_}/receive", f"/bin/{bin_}", serial="sn6", tag="hw-9001")
check("receiving through the app keeps the tag", "Received as asset HW-9001" in html, re.findall(r'class="flash.*?</p>', html, re.S))
a5 = sql("SELECT id FROM assets WHERE tag = 'HW-9001'")[0][0]
with inv.app.test_request_context():
    inv.g.clear() if hasattr(inv.g, "clear") else None
    check("a tag finds its asset, in any case", inv.find_asset("hw-9001", "a tag") == a5)
    check("a printed code still finds an asset", inv.find_asset(f"AST:{a1:06d}", "a tag") == a1)
    check("a serial still finds an asset", inv.find_asset("sn2", "a tag") == a2)
    check("a tag wins over a number", inv.parse_code(f"{nxt:06d}", "AST") == ("AST", a3))
    check("a bare number is still an asset number", inv.parse_code(str(a1), "AST") == ("AST", a1))
    check("a tag is not taken for a bin", inv.parse_code(str(bin_), "BIN") == ("BIN", bin_))
page = c.get(f"/asset/{a5}").get_data(as_text=True)
check("the asset page shows the tag", "HW-9001" in page)
listing = c.get(f"/bin/{bin_}").get_data(as_text=True)
check("the bin lists items by tag", "IT-00417" in listing and "HW-9001" in listing)
html = post(f"/bin/{bin_}/receive", f"/bin/{bin_}", serial="sn7", tag="hw-9001")
check("the app refuses a tag already in use", "already on record" in html, re.findall(r'class="flash.*?</p>', html, re.S))
log = c.get(f"/asset/{a5}").get_data(as_text=True)
check("the history names the asset by tag", "as asset HW-9001" in log, re.findall(r"Received[^<]*", log))

print("\nALL PASSED" if not fails else f"\n{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
