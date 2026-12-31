"""The filter bar: one bar on every page, four selections that follow you, and what each narrows.

Each section below is one line of "What done looks like" in docs/plans/filter-bar.md.
Run on a fresh database:

    ./pg.sh start && python3 test_filter.py
"""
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
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <<< {str(detail)[:700]}"))
    if not cond: fails.append(name)

def sql(q, actor="ada"):
    with psycopg.connect(os.environ["INVENTORY_DSN"], autocommit=True) as conn:
        conn.execute("SELECT set_config('app.actor', %s, false)", (actor,))
        cur = conn.execute(q)
        return cur.fetchall() if cur.description else []
one = lambda q, actor="ada": sql(q, actor)[0][0]

accounts.ensure("ada", admin=True)
accounts.ensure("tina")
with redirect_stdout(io.StringIO()):
    assert fleet_load.main(["load", os.path.join(HERE, "..", "docs", "fleet-load", "example"), "--as", "ada"]) == 0

def browser(user, role):
    c = inv.app.test_client()
    with c.session_transaction() as s:
        s["user"] = user; s["csrf"] = "t"; s["role"] = role
    return c
page = lambda c, url: c.get(url, follow_redirects=True).get_data(as_text=True)
def post(c, url, back="/", **form):
    form["csrf"] = "t"
    r = c.post(url, data=form, follow_redirects=True, headers={"Referer": "http://localhost" + back})
    return r.get_data(as_text=True), r.request.path
def stored(c):
    with c.session_transaction() as s:
        return dict(s.get("filters") or {})
def choose(c, **chosen):
    """Set the bar through an address, as a person would. Anything not given is cleared."""
    q = "&".join(f"{k}={chosen.get(k, '')}" for k in ("room", "by", "days", "retired"))
    c.get("/account?" + q)
strip = lambda h: h[h.index('<div class="strip">'):h.index("<main")]
def line(h):
    """The line at the top of a page that names what is narrowing it, or None."""
    found = re.search(r'<p class="narrowed">(.*?)</p>', h)
    return found.group(1) if found else None
def part(h, start, end=None):
    """The page from one heading to the next."""
    h = h[h.index(start):]
    return h[:h.index(end)] if end and end in h else h

def quiet(q):
    """Write test data straight in, past the triggers that keep the log and the reviews honest."""
    with psycopg.connect(os.environ["INVENTORY_DSN"], autocommit=True) as conn:
        conn.execute("SET session_replication_role = replica")
        cur = conn.execute(q)
        return cur.fetchall() if cur.description else []

# --- Two rooms that hold different things, two people, old and new, retired and not -----------------
cage = one("SELECT id FROM locations WHERE name = 'Colo A cage 1'")
stock = one("SELECT id FROM locations WHERE name = 'Stock room'")
shelf = one("SELECT id FROM locations WHERE name = 'Shelf 1'")
ident = lambda where: one(f"SELECT id FROM assets WHERE {where}")
commodity = lambda name: one(f"SELECT id FROM commodities WHERE name = '{name}'")
cage_host, cage_host2 = ident("tag = 'SRV-0101'"), ident("tag = 'SRV-0102'")
base = one(f"SELECT base_model_id FROM assets WHERE id = {cage_host2}")
other_base = one(f"SELECT base_model_id FROM assets WHERE id = {cage_host}")

# a rack and a host in the stock room, on the same base model as SRV-0102
row_s = one(f"INSERT INTO locations (kind, name, parent_id) VALUES ('row', 'Row S', {stock}) RETURNING id")
sql(f"SELECT count(*) FROM add_rack_positions({row_s}, 1)")
position = one(f"SELECT id FROM locations WHERE parent_id = {row_s}")
bins = [r[0] for r in sql(f"INSERT INTO bins (location_id) SELECT {shelf} FROM generate_series(1, 2) RETURNING id")]
rack_s = one(f"SELECT receive_asset({commodity('Northwind R42 rack')}, 'RKS1', {bins[0]})")
sql(f"SELECT install_asset({rack_s}, p_location => {position})")
stock_host = one(f"SELECT receive_asset({commodity('Northwind S2 server')}, 'NW2S0001', {bins[1]}, p_tag => 'SRV-S001')")
sql(f"SELECT set_host_base({stock_host}, {base})")
sql(f"SELECT install_asset({stock_host}, {rack_s}, p_unit => 10)")
check("the data has a host in each of two rooms",
      sql(f"SELECT asset_room({cage_host}), asset_room({cage_host2}), asset_room({stock_host})") == [(cage, cage, stock)])
# the base model both SRV-0102 and the new host are on expects one more part, so a host in each room differs
quiet(f"UPDATE base_model_requirements SET expected_count = expected_count + 1 WHERE base_model_id = {base}")
drifting = sorted(r[0] for r in sql("SELECT DISTINCT asset_id FROM host_drift WHERE state <> 'within'"))
check("and a host in each room is outside its expected contents", drifting == sorted([cage_host2, stock_host]), drifting)

# work orders: one about a host in each room, one about no host; opened by two people
wo_cage = one(f"SELECT open_work_order('other', 'Recable the cage host', {cage_host})", "tina")
wo_stock = one(f"SELECT open_work_order('other', 'Burn in the stock host', {stock_host})", "ada")
wo_none = one("SELECT open_work_order('audit', 'Count the cables')", "tina")
wo_none_ada = one("SELECT open_work_order('audit', 'Order more labels')", "ada")
# jobs, all tina's: about a host in each room, and about no host
job_cage = one(f"SELECT open_work_order('break_fix', 'Cage fan failing', {cage_host2})", "tina")
job_stock = one(f"SELECT open_work_order('break_fix', 'Stock PSU failing', {stock_host})", "tina")
job_none = one("SELECT open_work_order('break_fix', 'Loose job with no host')", "tina")

# reviews: waiting, decided lately and decided long ago, in each room, opened by each person
def review(host, by, state="open", days_ago=0, note=None):
    decided = "NULL, NULL" if state in ("open", "restored") else f"'ada', now() - interval '{days_ago} days'"
    closed = "NULL" if state == "open" else f"now() - interval '{days_ago} days'"
    return quiet(f"""INSERT INTO host_reviews (host_asset_id, base_model_id, state, found, opened_by, opened_at,
                                              decided_by, decided_at, closed_at, decision_note)
                     VALUES ({host}, {base}, '{state}', 'differs', '{by}', now() - interval '{days_ago} days',
                             {decided}, {closed}, {"'" + note + "'" if note else "NULL"}) RETURNING id""")[0][0]
rv_cage = review(cage_host, "tina")                     # waiting, cage, tina's change
rv_stock = review(stock_host, "ada")                    # waiting, stock room, ada's change
review(cage_host2, "tina", "accepted", 2, "cage tina lately")
review(cage_host2, "ada", "accepted", 3, "cage ada lately")
review(cage_host2, "tina", "accepted", 40, "cage tina long ago")
review(stock_host, "tina", "rejected", 4, "stock tina lately")
# put-backs: one in each room, asked for by each person
quiet(f"""INSERT INTO replacement_requests (review_id, host_asset_id, wanted, note, requested_by)
          VALUES ({rv_cage}, {cage_host}, 'cage put back by ada', 'n', 'ada'),
                 ({rv_cage}, {cage_host2}, 'cage put back by tina', 'n', 'tina'),
                 ({rv_stock}, {stock_host}, 'stock put back by ada', 'n', 'ada')""")
# a change between base models waiting for an engineer: in no room, so never narrowed
quiet(f"""INSERT INTO base_model_steps (from_base_model_id, to_base_model_id, proposed_by)
          VALUES ({other_base}, {base}, 'ada')""")
# carts: one each
cart_tina = one("INSERT INTO carts (opened_by, responsible) VALUES ('tina', 'tina') RETURNING id", "tina")
cart_ada = one("INSERT INTO carts (opened_by, responsible) VALUES ('ada', 'ada') RETURNING id", "ada")
# the log: tina renames a shelf in the stock room today; an old entry of ada's in the cage, 40 days back
sql(f"UPDATE locations SET name = 'Shelf one' WHERE id = {shelf}", "tina")
sql(f"INSERT INTO locations (kind, name, parent_id) VALUES ('row', 'Row old', {cage})", "ada")
quiet("UPDATE movements SET at = at - interval '40 days' WHERE location_id = (SELECT id FROM locations WHERE name = 'Row old')")
sql(f"INSERT INTO locations (kind, name, parent_id) VALUES ('row', 'Row new', {cage})", "ada")
# retired: a room, a commodity and a base model
quiet("INSERT INTO locations (kind, name, retired_at) VALUES ('room', 'Old hall', now())")
quiet("INSERT INTO commodities (name, tracking, retired_at) VALUES ('Old blanking panel', 'quantity', now())")
quiet(f"""INSERT INTO base_models (commodity_id, name, retired_at)
          SELECT commodity_id, 'Old base', now() FROM base_models WHERE id = {base}""")
old_hall = one("SELECT id FROM locations WHERE name = 'Old hall'")
cables, nvme, dimms = commodity("Cat6a patch cable 2m"), commodity("Halden 3.84TB NVMe"), commodity("Kestrel 64GB DDR5")

ada, tina = browser("ada", "warehouse"), browser("tina", "technician")
PAGES = ["/", "/job", "/work", "/reviews", "/dashboard", "/locations", "/commodities", f"/commodity/{nvme}", "/carts",
         "/history", "/base-models", f"/base-model/{base}", f"/asset/{cage_host}", f"/bin/{bins[0]}", f"/loc/{cage}",
         f"/cart/{cart_ada}", f"/work/{wo_cage}", f"/job/{job_cage}", "/setup", "/accounts", "/groups", "/account"]

# === 1. the bar is on every signed-in page, and no page has a filter form of its own ================
bad = []
for url in PAGES:
    r = ada.get(url)
    h = r.get_data(as_text=True)
    s = strip(h) if r.status_code == 200 and '<div class="strip">' in h else ""
    order = [s.find(x) for x in ('name="room"', 'name="by"', 'name="days"', 'type="checkbox" name="retired"')]
    if not (s.count("<form") == 2 and h.count('class="filters"') == 1 and -1 < order[0] < order[1] < order[2] < order[3]
            and s.find('class="scan"') < s.find('class="filters"')):
        bad.append((url, r.status_code, order))
check("the bar is in the strip of every signed-in page, with room, person, period and retired in that order", not bad, bad)
h = strip(page(ada, "/carts"))
check("room offers all rooms and then each room that is not retired, by name",
      re.findall(r"<option[^>]*>([^<]*)</option>", part(h, 'name="room"', "</select>"))
      == ["All rooms", "Colo A cage 1", "Stock room"]
      and one("SELECT count(*) FROM locations WHERE kind = 'room' AND retired_at IS NOT NULL") == 2, part(h, 'name="room"', "</select>"))
check("person offers anyone, and then every account and every other name in the log",
      re.findall(r"<option[^>]*>([^<]*)</option>", part(h, 'name="by"', "</select>")) == ["Anyone", "ada", "tina"]
      and one("SELECT count(*) FROM movements WHERE actor = 'tina'") > 0, part(h, 'name="by"', "</select>"))
sql("INSERT INTO locations (kind, name) VALUES ('room', 'Loading dock')", "server console")
accounts.ensure("zed")
check("a name that is only in the log, and an account that has done nothing, are both offered",
      re.findall(r"<option[^>]*>([^<]*)</option>", part(strip(page(ada, "/carts")), 'name="by"', "</select>"))
      == ["Anyone", "ada", "server console", "tina", "zed"])
check("period offers any time and the last 7, 30 and 90 days",
      re.findall(r"<option[^>]*>([^<]*)</option>", part(h, 'name="days"', "</select>"))
      == ["Any time", "Last 7 days", "Last 30 days", "Last 90 days"])
check("the bar is a form on the page's own address that submits on a change and has an Apply button",
      '<form class="filters" method="get" action="/carts">' in h and h.count(' data-submit-on-change') == 4 and 'onchange=' not in h
      and "Apply</button>" in h)
check("the bar always sends all four, so that unticking retired clears it",
      '<input type="hidden" name="retired" value="">' in h
      and h.index('<input type="hidden" name="retired" value="">') < h.index('type="checkbox" name="retired"'))
h = strip(page(ada, "/commodities?sort=name"))
check("the bar carries the page's other parameters", '<input type="hidden" name="sort" value="name">' in h, h)
nobody = inv.app.test_client()
check("the sign-in page has no bar", 'class="filters"' not in page(nobody, "/login") and 'name="room"' not in page(nobody, "/login"))
check("the setup page has no bar", 'class="filters"' not in inv.app.jinja_env.get_template("first_run.html").render(
    needs_code=False, minimum=10, get_flashed_messages=lambda **k: [], url_for=lambda *a, **k: "", session={},
    csrf_field=lambda: ""))
templates = os.path.join(HERE, "..", "app", "templates")
own = [f for f in os.listdir(templates) if f != "base.html"
       and re.search(r'class="filters"|block filters|method="get"', open(os.path.join(templates, f)).read())]
check("no page has a filter form of its own", own == [], own)

# === 2. each parameter on any address sets its selection and redirects without it ====================
c = browser("ada", "warehouse")
r = c.get(f"/work?room={cage}&sort=new")
check("room on an address sets the room and goes to the same address without it, keeping the rest",
      r.status_code == 302 and r.headers["Location"] == "/work?sort=new" and stored(c) == {"room": cage}, (r.headers, stored(c)))
r = c.get("/history?by=tina&page=2")
check("by on an address sets the person", r.status_code == 302 and r.headers["Location"] == "/history?page=2"
      and stored(c) == {"room": cage, "by": "tina"}, (r.headers, stored(c)))
r = c.get(f"/asset/{cage_host}?days=30")
check("days on an address sets the period, on a page it does not narrow too", r.status_code == 302
      and r.headers["Location"] == f"/asset/{cage_host}" and stored(c)["days"] == 30, (r.headers, stored(c)))
r = c.get("/groups?retired=1")
check("retired on an address sets retired", r.status_code == 302 and r.headers["Location"] == "/groups"
      and stored(c) == {"room": cage, "by": "tina", "days": 30, "retired": True}, (r.headers, stored(c)))
c2 = browser("ada", "warehouse")
r = c2.get(f"/dashboard?room={stock}&by=ada&days=7&retired=&retired=1&x=1&y=2")
check("all four together, as the bar sends them", r.headers["Location"] == "/dashboard?x=1&y=2"
      and stored(c2) == {"room": stock, "by": "ada", "days": 7, "retired": True}, (r.headers, stored(c2)))
r = c2.post(f"/role?room={cage}", data={"csrf": "t"})
check("a form that is posted does not set anything", stored(c2)["room"] == stock)
r = nobody.get(f"/login?room={cage}")
check("nor does the sign-in page", r.status_code == 200 and stored(nobody) == {})

# === 3. the selections follow you, and what clears them =============================================
full = {"room": cage, "by": "tina", "days": 30, "retired": True}
def bar_shows(h):
    s = strip(h)
    return (f'<option value="{cage}" selected>' in s and '<option value="tina" selected>' in s
            and '<option value="30" selected>' in s and 'name="retired" value="1" checked' in s)
check("all four are still set on the next page", bar_shows(page(c, "/carts")) and bar_shows(page(c, "/setup")) and stored(c) == full)
h, path = post(c, "/role")
check("and after switching between the warehouse and technician views", "technician view" in h and bar_shows(h) and stored(c) == full, stored(c))
post(c, "/role")
check("and after a reload", bar_shows(page(c, "/history")) and bar_shows(page(c, "/history")) and stored(c) == full)
c.get("/work?room=")
check("an empty room clears the room and nothing else", stored(c) == {"by": "tina", "days": 30, "retired": True}, stored(c))
c.get("/work?by=")
check("an empty by clears the person", stored(c) == {"days": 30, "retired": True}, stored(c))
c.get("/work?days=")
check("an empty days clears the period", stored(c) == {"retired": True}, stored(c))
c.get("/work?retired=")
check("an empty retired, which is what the bar sends when it is unticked, clears retired", stored(c) == {}, stored(c))
choose(c, **{**full, "retired": 1})
h = page(c, "/history?page=2")
clear = re.search(r'<a class="clear" href="([^"]+)">Clear</a>', strip(h))
r = c.get(clear.group(1).replace("&amp;", "&")) if clear else None
check("the Clear link clears all four and stays on the page", clear and stored(c) == {} and r.headers["Location"] == "/history?page=2",
      clear and clear.group(1))
choose(c, **{**full, "retired": 1})
check("(the selections are set again)", stored(c) == full)
real = inv.app.test_client()        # signs in with a password, so that signing out and in is the real thing
real.get("/login")
with real.session_transaction() as s:
    s["csrf"] = "t"
real.post("/login", data={"csrf": "t", "name": "tina", "password": accounts.PASSWORD, "role": "technician"})
real.get(f"/work?room={cage}&by=tina&days=30&retired=1")
before = stored(real)
real.post("/logout", data={"csrf": "t"})
real.get("/login")
with real.session_transaction() as s:
    s["csrf"] = "t"
r = real.post("/login", data={"csrf": "t", "name": "tina", "password": accounts.PASSWORD, "role": "technician"})
check("signing out and in again clears all four", before == full and r.status_code == 302 and stored(real) == {}
      and "selected" not in strip(page(real, "/work")), (before, stored(real)))

# === 4. values that are not valid are ignored, and a retired room is dropped =========================
choose(c, **{**full, "retired": 1})
for value in ("abc", "999999", str(old_hall), str(shelf), "-1", "99999999999999999999999"):
    c.get(f"/work?room={value}")
check("a room that is not an unretired room is ignored and leaves the room as it was", stored(c) == full, stored(c))
c.get("/work?days=5"); c.get("/work?days=abc"); c.get("/work?days=31")
check("a period that is not 7, 30 or 90 is ignored", stored(c) == full, stored(c))
c.get("/work?retired=yes"); c.get("/work?retired=0")
check("a retired value other than 1 is ignored", stored(c) == full, stored(c))
c.get("/work?by=" + "x" * 61)
check("a name of more than 60 characters is ignored", stored(c) == full, stored(c))
c.get("/work?by=" + "x" * 60)
check("a person may be any name of up to 60 characters", stored(c)["by"] == "x" * 60
      and f'<option value="{"x" * 60}" selected>' in strip(page(c, "/work")))
r = c.get("/work?room=abc&x=1")
check("an ignored value is still taken off the address", r.headers["Location"] == "/work?x=1")
dock = one("SELECT id FROM locations WHERE name = 'Loading dock'")
choose(c, room=dock, by="tina")
check("(a room is chosen)", stored(c) == {"room": dock, "by": "tina"})
sql(f"UPDATE locations SET retired_at = now() WHERE id = {dock}")
h = page(c, "/work")
check("a stored room that has since been retired is dropped without a message, and the rest is kept",
      stored(c) == {"by": "tina"} and "Loading dock" not in h and 'class="flash' not in h and line(h) == "tina.", (stored(c), line(h)))
with c.session_transaction() as s:
    s["filters"] = {"room": "x", "by": 7, "days": 8, "retired": "yes"}
h = page(c, "/history")
check("a session that holds nonsense narrows nothing", line(h) is None and 'class="on"' not in strip(h))

# === 5. every filled cell of the table ===============================================================
choose(ada); choose(tina)
in_cage, by_tina = {"room": cage}, {"by": "tina"}

# --- home
h = page(ada, "/")
check("with nothing chosen, home shows all open work and the hosts differing in both rooms",
      all(t in h for t in ("Recable the cage host", "Burn in the stock host", "Count the cables"))
      and "SRV-0102" in h and "SRV-S001" in h and f"Cart {cart_ada}" in h, drifting)
choose(ada, **in_cage); h = page(ada, "/")
check("home, room: open work about a host in the room or about no host, and not about a host elsewhere",
      "Recable the cage host" in h and "Count the cables" in h and "Order more labels" in h and "Burn in the stock host" not in h)
check("home, room: hosts outside their expected contents in the room only", "SRV-0102" in h and "SRV-S001" not in h)
check("home, room: carts are in no room and stay", f"Cart {cart_ada}" in h)
choose(ada, **by_tina); h = page(ada, "/")
check("home, person: open work opened by them", "Recable the cage host" in h and "Count the cables" in h
      and "Burn in the stock host" not in h and "Order more labels" not in h)
check("home, person: my own carts and the hosts list are not narrowed", f"Cart {cart_ada}" in h and "SRV-S001" in h)

# --- job
choose(tina); h = page(tina, "/job")
check("with nothing chosen, the job page lists all your open jobs",
      all(t in h for t in ("Cage fan failing", "Stock PSU failing", "Loose job with no host")))
choose(tina, **in_cage); h = page(tina, "/job")
check("job, room: your open jobs about a host in the room or about no host",
      "Cage fan failing" in h and "Loose job with no host" in h and "Stock PSU failing" not in h)
choose(tina, by="ada", days=7, retired=1); h = page(tina, "/job")
check("job: person, period and retired do not narrow your own jobs",
      all(t in h for t in ("Cage fan failing", "Stock PSU failing", "Loose job with no host")) and line(h) is None)
choose(tina)

# --- work
choose(ada, **in_cage); h = page(ada, "/work")
check("work, room: about a host in the room or about no host", "Recable the cage host" in h and "Cage fan failing" in h
      and "Count the cables" in h and "Burn in the stock host" not in h and "Stock PSU failing" not in h)
choose(ada, **by_tina); h = page(ada, "/work")
check("work, person: opened by them", "Recable the cage host" in h and "Stock PSU failing" in h
      and "Burn in the stock host" not in h and "Order more labels" not in h)
choose(ada, days=7, retired=1); h = page(ada, "/work")
check("work: period and retired do not narrow open work", "Burn in the stock host" in h and "Count the cables" in h and line(h) is None)

# --- reviews
def reviews(c):
    h = page(c, "/reviews")
    body = h[h.index("<h1>Reviews</h1>"):]
    return (part(body, "<h1>Reviews</h1>", "<h2>Waiting for an engineer</h2>"),
            part(body, "<h2>Waiting to be put back</h2>", "<h2>Base models</h2>") if "<h2>Waiting to be put back</h2>" in body else "",
            part(body, "<h2>Recently closed</h2>") if "<h2>Recently closed</h2>" in body else "", body)
choose(ada); waiting, back, closed, body = reviews(ada)
check("with nothing chosen, reviews shows every waiting review, put-back and recent decision",
      "SRV-0101" in waiting and "SRV-S001" in waiting and all(t in back for t in ("cage put back by ada", "cage put back by tina", "stock put back by ada"))
      and all(t in closed for t in ("cage tina lately", "cage ada lately", "cage tina long ago", "stock tina lately")), closed[-600:])
choose(ada, **in_cage); waiting, back, closed, body = reviews(ada)
check("reviews, room: waiting reviews whose host is in the room", "SRV-0101" in waiting and "SRV-S001" not in waiting)
check("reviews, room: put-backs whose host is in the room", "cage put back by ada" in back and "cage put back by tina" in back
      and "stock put back by ada" not in back)
check("reviews, room: recent decisions whose host is in the room", "cage tina lately" in closed and "cage ada lately" in closed
      and "cage tina long ago" in closed and "stock tina lately" not in closed)
check("reviews, room: changes between base models are in no room and stay", "<h2>Waiting for an engineer</h2>" in body)
check("the review count in the navigation is never narrowed", '<b class="count">2</b>' in page(ada, "/reviews"))
choose(ada, **by_tina); waiting, back, closed, body = reviews(ada)
check("reviews, person: waiting reviews their change opened", "SRV-0101" in waiting and "SRV-S001" not in waiting)
check("reviews, person: put-backs they asked for", "cage put back by tina" in back and "cage put back by ada" not in back
      and "stock put back by ada" not in back)
check("reviews, person: recent decisions on their changes", "cage tina lately" in closed and "stock tina lately" in closed
      and "cage tina long ago" in closed and "cage ada lately" not in closed)
choose(ada, days=30); waiting, back, closed, body = reviews(ada)
check("reviews, period: recent decisions made in the period", "cage tina lately" in closed and "cage ada lately" in closed
      and "stock tina lately" in closed and "cage tina long ago" not in closed)
check("reviews, period: what is waiting now is not narrowed", "SRV-0101" in waiting and "SRV-S001" in waiting
      and "stock put back by ada" in back and "cage put back by tina" in back)

# --- dashboard
def available(h):
    return re.findall(r"<tr><td>([^<]*)</td><td>([^<]*)</td><td class=\"num\">", part(h, "<h2>Available in each location</h2>"))
choose(ada); h = page(ada, "/dashboard")
check("with nothing chosen, the dashboard lists what is available in every room", {r[0] for r in available(h)} >= {"Colo A cage 1", "Stock room"}
      and "whole fleet" not in h, available(h))
choose(ada, room=stock); h = page(ada, "/dashboard")
check("dashboard, room: available in each location shows that room only", {r[0] for r in available(h)} == {"Stock room"}
      and ("Stock room", "Cat6a patch cable 2m") in available(h), available(h))
servers = part(h, "<h2>Server models</h2>", "<h2>Parts</h2>")
check("dashboard, room: the other sections stay fleet-wide, and the page says so in one line",
      re.search(r'<td class="num">2</td>', servers) and h.count("The other sections are for the whole fleet.") == 1
      and "Only “Available in each location” is narrowed to Stock room." in h, servers[:600])
# (the period on the dashboard is section 10)

# --- locations
def listed(h):
    return re.findall(r'<li><a href="/loc/\d+">([^<]*)</a>', h)
choose(ada); h = page(ada, "/locations")
check("with nothing chosen, locations lists every room that is not retired",
      listed(h) == ["Colo A cage 1", "Stock room"], listed(h))
choose(ada, **in_cage); h = page(ada, "/locations")
check("locations, room: that room only", listed(h) == ["Colo A cage 1"], listed(h))
choose(ada, retired=1); h = page(ada, "/locations")
check("locations, retired: retired rooms too, marked", listed(h) == ["Colo A cage 1", "Fleet load intake", "Loading dock", "Old hall", "Stock room"]
      and h.count('<span class="tag closed">retired</span>') == 3
      and re.search(r'Old hall</a>.*?<span class="tag closed">retired</span></li>', h, re.S), listed(h))

# --- commodities
def counts(h):
    return {name: (bins_, carts) for name, bins_, carts in re.findall(
        r'<td><a href="/commodity/\d+">([^<]*)</a>.*?</td>\s*<td class="num">([^<]*)</td>\s*<td class="num">([^<]*)</td>', h)}
choose(ada); all_rooms = counts(page(ada, "/commodities"))
check("with nothing chosen, commodities counts everywhere and leaves out the retired",
      all_rooms["Cat6a patch cable 2m"] == ("40", "0") and "Old blanking panel" not in all_rooms, all_rooms)
choose(ada, room=stock); in_stock = counts(page(ada, "/commodities"))
choose(ada, **in_cage); in_the_cage = counts(page(ada, "/commodities"))
check("commodities, room: in bins is counted in the room", in_stock["Cat6a patch cable 2m"][0] == "40"
      and in_the_cage["Cat6a patch cable 2m"][0] == "0" and in_stock["Halden 3.84TB NVMe"][0] == "1"
      and in_the_cage["Halden 3.84TB NVMe"][0] == "0", (in_stock, in_the_cage))
check("commodities, room: on carts shows a dash", all(v[1] == "—" for v in in_the_cage.values()) and len(in_the_cage) == len(all_rooms), in_the_cage)
with inv.app.test_request_context("/commodities"):
    cage_totals = {r["name"]: r for r in inv.rows(inv.ROOM_TOTALS + " ORDER BY c.name", cage, cage)}
    stock_totals = {r["name"]: r for r in inv.rows(inv.ROOM_TOTALS + " ORDER BY c.name", stock, stock)}
check("commodities, room: installed is counted in the room, and out with vendors is left empty",
      cage_totals["Kestrel 64GB DDR5"]["installed"] == 3 and stock_totals["Kestrel 64GB DDR5"]["installed"] == 0
      and stock_totals["Northwind S2 server"]["installed"] == 1 and cage_totals["Northwind S2 server"]["installed"] == 2
      and cage_totals["Kestrel 64GB DDR5"]["out_with_vendors"] is None,
      (cage_totals["Kestrel 64GB DDR5"], stock_totals["Northwind S2 server"]))
choose(ada, retired=1); h = page(ada, "/commodities")
check("commodities, retired: retired commodities too, marked", "Old blanking panel" in counts(h)
      and h.count('<span class="tag closed">retired</span>') == 1
      and re.search(r'Old blanking panel</a> <span class="tag closed">retired</span>', h), counts(h))

# --- a commodity
choose(ada); h = page(ada, f"/commodity/{nvme}")
check("with nothing chosen, a commodity shows its bins and items everywhere",
      "<h2>In bins: 1</h2>" in h and all(s in h for s in ("HD3A7001", "HD3A7002", "HD3A7003")) and "Installed: 2 · Out with vendors: 0" in h)
choose(ada, room=stock); h = page(ada, f"/commodity/{nvme}")
check("a commodity, room: bins in the room", "<h2>In bins: 1</h2>" in h and "Stock room / Shelf one" in part(h, "<h2>In bins", "<h2>In carts"))
check("a commodity, room: serialized items in the room", "HD3A7003" in h and "HD3A7001" not in h and "HD3A7002" not in h
      and "Installed: 0 · Out with vendors: —" in h)
choose(ada, **in_cage); h = page(ada, f"/commodity/{nvme}")
check("a commodity, the other room: its items and no bins", "<h2>In bins: 0</h2>" in h and "None in any bin." in h and "HD3A7001" in h
      and "HD3A7002" in h and "HD3A7003" not in h and "Installed: 2" in h)
check("a commodity, room: carts are in no room and stay", "<h2>In carts: 0</h2>" in h)

# --- carts
choose(ada); h = page(ada, "/carts")
check("with nothing chosen, carts lists every open cart", f"Cart {cart_tina}<" in h and f"Cart {cart_ada}<" in h)
choose(ada, **by_tina); h = page(ada, "/carts")
check("carts, person: carts they are responsible for", f"Cart {cart_tina}<" in h and f"Cart {cart_ada}<" not in h)
choose(ada, room=cage, days=7, retired=1); h = page(ada, "/carts")
check("carts: room, period and retired do not narrow carts", f"Cart {cart_tina}<" in h and f"Cart {cart_ada}<" in h and line(h) is None)

# --- history
choose(ada); h = page(ada, "/history")
check("with nothing chosen, history shows everything", all(t in h for t in ("Shelf one", "Row old", "Row new", "Cat6a patch cable"))
      and "that match" not in h)
choose(ada, room=stock); h = page(ada, "/history")
check("history, room: entries that name the room", "Shelf one" in h and "Cat6a patch cable" in h and "Row new" not in h
      and "Row old" not in h and "that match" in h)
choose(ada, **by_tina); h = page(ada, "/history")
check("history, person: entries they made", "Shelf one" in h and "Row new" not in h and "Cat6a patch cable" not in h
      and set(re.findall(r'<td class="who">([^<]*)</td>', h)) == {"tina"})
choose(ada, days=30); h = page(ada, "/history")
check("history, period: entries in the period", "Row new" in h and "Shelf one" in h and "Row old" not in h)
choose(ada, days=90); h = page(ada, "/history")
check("history, a longer period reaches further back", "Row new" in h and "Row old" in h)

# --- base models
choose(ada); h = page(ada, "/base-models")
check("with nothing chosen, base models leaves out the retired", "As found 01" in h and "Old base" not in h)
choose(ada, retired=1); h = page(ada, "/base-models")
check("base models, retired: retired base models too, marked", "As found 01" in h
      and re.search(r'Old base</a>\s*<span class="tag closed">retired</span>', h), part(h, "Old base")[:200] if "Old base" in h else h[-500:])
choose(ada, room=cage, by="tina", days=7); h = page(ada, "/base-models")
check("base models: room, person and period do not narrow them", "As found 01" in h and "As found 02" in h and line(h) is None)

# --- a base model
choose(ada); h = part(page(ada, f"/base-model/{base}"), "<h2>Hosts on it</h2>")
check("with nothing chosen, a base model lists its hosts everywhere", "SRV-0102" in h and "SRV-S001" in h)
choose(ada, **in_cage); whole = page(ada, f"/base-model/{base}"); h = part(whole, "<h2>Hosts on it</h2>")
check("a base model, room: hosts on it in the room", "SRV-0102" in h and "SRV-S001" not in h)
check("a base model, room: everything else on the page stays", "<h2>Changes to and from it</h2>" in whole and "As found" in whole)
choose(ada, room=stock); h = part(page(ada, f"/base-model/{other_base}"), "<h2>Hosts on it</h2>")
check("a base model with no host in the room says so", "No host on it is in this room." in h and "SRV-0101" not in h)

# === 6. two selections at once narrow together =======================================================
choose(ada, room=cage, by="tina"); h = page(ada, "/work")
check("work, room and person together: tina's work in the cage or with no host, and nothing else",
      "Recable the cage host" in h and "Cage fan failing" in h and "Count the cables" in h and "Stock PSU failing" not in h
      and "Burn in the stock host" not in h and "Order more labels" not in h)
choose(ada, room=stock, by="tina"); h = page(ada, "/history")
check("history, room and person together", "Shelf one" in h and "Cat6a patch cable" not in h and "Row new" not in h)
choose(ada, room=cage, by="ada", days=30); h = page(ada, "/history")
check("history, room, person and period together", "Row new" in h and "Row old" not in h and "Shelf one" not in h)
choose(ada, room=cage, by="tina", days=30); waiting, back, closed, body = reviews(ada)
check("reviews, all three together", "SRV-0101" in waiting and "SRV-S001" not in waiting and "cage put back by tina" in back
      and "cage put back by ada" not in back and "cage tina lately" in closed and "cage ada lately" not in closed
      and "cage tina long ago" not in closed and "stock tina lately" not in closed, closed[-500:])
choose(ada, room=stock, by="zed")
check("selections that match nothing say so", "Nothing matches." in page(ada, "/history"))
choose(ada, room=cage, retired=1); h = page(ada, "/locations")
check("locations, room and retired together: the room only", listed(h) == ["Colo A cage 1"], listed(h))
choose(ada, room=stock, retired=1); h = counts(page(ada, "/commodities"))
check("commodities, room and retired together", h["Old blanking panel"] == ("0", "—") and h["Cat6a patch cable 2m"] == ("40", "—"), h)

# === 7. the line at the top of each page, the marks in the bar, and Clear ============================
choose(ada, room=cage, by="tina", days=30, retired=1)
want = {"/": "Colo A cage 1 · tina.", "/job": "Colo A cage 1.", "/work": "Colo A cage 1 · tina.",
        "/reviews": "Colo A cage 1 · tina · last 30 days.", "/dashboard": "Colo A cage 1 · last 30 days.",
        "/locations": "Colo A cage 1 · retired included.", "/commodities": "Colo A cage 1 · retired included.",
        f"/commodity/{nvme}": "Colo A cage 1.", "/carts": "tina.", "/history": "Colo A cage 1 · tina · last 30 days.",
        "/base-models": "retired included.", f"/base-model/{base}": "Colo A cage 1.",
        f"/asset/{cage_host}": None, f"/bin/{bins[0]}": None, f"/loc/{cage}": None, f"/cart/{cart_ada}": None,
        f"/work/{wo_cage}": None, f"/job/{job_cage}": None, "/setup": None, "/accounts": None, "/groups": None, "/account": None}
got = {url: line(page(ada, url)) for url in want}
check("with all four chosen, each page's top line names exactly the selections narrowing that page",
      got == want and set(want) == set(PAGES), {u: (got[u], want[u]) for u in want if got[u] != want[u]})
h = page(ada, "/history")
check("the line is at the top of the page, above its heading", h.index('<p class="narrowed">') < h.index("<h1>History</h1>")
      and h.index("<main") < h.index('<p class="narrowed">'))
choose(ada, by="tina")
got = {url: line(page(ada, url)) for url in want}
check("with one chosen, only the pages it narrows say so",
      {u for u, v in got.items() if v} == {"/", "/work", "/reviews", "/carts", "/history"} and set(v for v in got.values() if v) == {"tina."}, got)
choose(ada)
got = {url: line(page(ada, url)) for url in want}
check("a page that nothing is narrowing says nothing", not any(got.values()), got)
s = strip(page(ada, "/setup"))
check("with everything at its default nothing in the bar is marked and there is no Clear link",
      'class="on"' not in s and "check on" not in s and "Clear" not in s and "selected" not in s and "checked" not in s, s)
marks = lambda s: [bool(re.search(p, s)) for p in (r'<label class="on">Room', r'<label class="on">Person',
                                                    r'<label class="on">Period', r'<label class="check on">')]
for key, value, want_marks in (("room", cage, [True, False, False, False]), ("by", "tina", [False, True, False, False]),
                               ("days", 7, [False, False, True, False]), ("retired", 1, [False, False, False, True])):
    choose(ada, **{key: value})
    s = strip(page(ada, "/setup"))
    check(f"{key} off its default is marked in the bar, alone, and the Clear link appears, on a page it does not narrow too",
          marks(s) == want_marks and s.count(">Clear</a>") == 1, marks(s))
css = open(os.path.join(HERE, "..", "app", "static", "style.css")).read()
check("the mark is one that can be seen", ".filters label.on select" in css and ".filters label.check.on" in css)

# === 8. a single thing the selections would leave out still opens in full ============================
choose(ada, room=cage, by="tina", days=7)
quiet(f"UPDATE movements SET at = at - interval '20 days' WHERE asset_id = {stock_host} OR work_order_id = {wo_stock} OR cart_id = {cart_ada}")
h = page(ada, f"/asset/{stock_host}")
check("an asset in another room opens in full", "SRV-S001" in h and "NW2S0001" in h and "Received" in h and line(h) is None, h[-900:])
stock_bin = one(f"SELECT id FROM bins WHERE commodity_id = {cables}")
h = page(ada, f"/bin/{stock_bin}")
check("a bin in another room opens in full", f"Bin {stock_bin:06d}" in h and "Cat6a patch cable 2m" in h and line(h) is None)
h = page(ada, f"/loc/{stock}")
check("a place in another room opens in full", "<h1>Stock room" in h and "Shelf one" in h and "Row S" in h and line(h) is None)
h = page(ada, f"/loc/{old_hall}")
check("a retired room opens too, with retired left off", "<h1>Old hall" in h)
h = page(ada, f"/cart/{cart_ada}")
check("someone else's cart opens in full", f"Cart {cart_ada}" in h and "ada" in h and line(h) is None)
h = page(ada, f"/work/{wo_stock}")
check("a work order about a host in another room, opened by someone else, opens in full",
      "Burn in the stock host" in h and "SRV-S001" in h and line(h) is None)
h = page(ada, f"/job/{job_stock}")
check("so does a job", "Stock PSU failing" in h and line(h) is None)
old_base = one("SELECT id FROM base_models WHERE name = 'Old base'")
h = page(ada, f"/base-model/{old_base}")
check("and a retired base model", "Old base" in h and "retired" in h)

# === 9. search goes anywhere ========================================================================
h, path = post(ada, "/scan", code="SRV-S001")
check("search from the strip finds a tag in another room", path == f"/asset/{stock_host}" and "NW2S0001" in h, path)
h, path = post(ada, "/scan", code="srv-s001")
check("however the tag is typed", path == f"/asset/{stock_host}", path)
h, path = post(ada, "/scan", code=f"WO:{wo_stock:06d}")
check("and a work order's code", path == f"/work/{wo_stock}", path)
check("searching leaves the selections as they were", stored(ada) == {"room": cage, "by": "tina", "days": 7})

# === 10. the dashboard's period =====================================================================
choose(ada)
quiet("DELETE FROM snapshots")
sql("SELECT take_snapshot((current_date - 100)), take_snapshot((current_date - 40)), take_snapshot((current_date - 10))")
day = lambda n: one(f"SELECT to_char(current_date - {n}, 'DD Mon YYYY')")
against = lambda h: re.search(r"Change is measured against ([^.]*)\.", h).group(1)
h = page(ada, "/dashboard")
check("under any time the dashboard compares with 30 days ago", against(h) == day(40) and line(h) is None
      and '<option value="" selected>' not in strip(h) and "selected" not in strip(h), against(h))
choose(ada, days=7); h = page(ada, "/dashboard")
check("under the last 7 days it compares with 7 days ago", against(h) == day(10) and line(h) == "last 7 days.", against(h))
choose(ada, days=30); h = page(ada, "/dashboard")
check("under the last 30 days, with 30 days ago", against(h) == day(40) and line(h) == "last 30 days.", against(h))
choose(ada, days=90); h = page(ada, "/dashboard")
check("under the last 90 days, with 90 days ago", against(h) == day(100) and line(h) == "last 90 days.", against(h))
check("the dashboard has no period picker of its own", "days ago</option>" not in h and "Compared with" not in h)

# === and, from 5: an asset that has left for a vendor is in no room ==================================
gone_wo = one(f"SELECT open_work_order('other', 'Host gone to the vendor', {stock_host})", "tina")
vendor = one("INSERT INTO locations (kind, name, exit_kind) VALUES ('external', 'Northwind repairs', 'vendor') RETURNING id")
sql(f"SELECT send_asset_out({stock_host}, {vendor})")
check("(the host has left: it is in no room)", one(f"SELECT asset_room({stock_host})") is None)
choose(ada, room=stock); h = page(ada, "/work")
check("work about a host that has left for a vendor is left out of a list narrowed by room",
      "Host gone to the vendor" not in h and "Burn in the stock host" not in h and "Count the cables" in h)
check("and so is the host, from its base model's hosts in that room",
      "SRV-S001" not in part(page(ada, f"/base-model/{base}"), "<h2>Hosts on it</h2>"))
choose(ada); check("the work is listed when no room is chosen", "Host gone to the vendor" in page(ada, "/work"))
check("and the host still opens", "NW2S0001" in page(ada, f"/asset/{stock_host}"))

print("\nALL PASSED" if not fails else f"\n{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
