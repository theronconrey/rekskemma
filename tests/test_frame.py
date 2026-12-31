"""The page frame: navigation with a mark on the current page, the freshness card, search and filters."""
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
from datetime import datetime, timedelta, timezone

fails = []
def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <<< {str(detail)[:500]}"))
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
ada, tina = browser("ada", "warehouse"), browser("tina", "technician")
page = lambda c, url: c.get(url).get_data(as_text=True)
nav = lambda h: re.findall(r'<a href="([^"]+)"( aria-current="page")?>\s*<svg', h)

# --- navigation
h = page(ada, "/dashboard")
places = nav(h)
check("each place in the navigation has an icon and a label",
      [p[0] for p in places] == ["/job", "/work", "/receive", "/reviews", "/base-models", "/dashboard", "/locations", "/commodities",
                                 "/carts", "/history", "/accounts", "/groups"] and "<span>Base models</span>" in h, places)
check("the page you are on is marked, and only that one", [p[0] for p in places if p[1]] == ["/dashboard"], places)
cage = one("SELECT id FROM locations WHERE name = 'Colo A cage 1'")
check("a page inside a section marks its section", [p[0] for p in nav(page(ada, f"/loc/{cage}")) if p[1]] == ["/locations"])
places = nav(page(tina, "/"))
check("a technician who is not an administrator sees their own shorter list",
      [p[0] for p in places] == ["/job", "/work", "/reviews", "/base-models", "/dashboard", "/carts", "/commodities"], places)

# --- freshness
def fresh(h):
    card = h[h.index('class="fresh"'):]
    return dict(re.findall(r"<dt>(.*?)</dt><dd>(.*?)</dd>", card[:card.index("</aside>")]))
f = fresh(page(ada, "/"))
check("the freshness card says when the last change was, the snapshot, tickets and the page",
      list(f) == ["Last change", "Daily snapshot", "Tickets", "This page"] and f["Last change"] == "just now"
      and f["Daily snapshot"] == "today" and f["Tickets"] == "none" and re.fullmatch(r"\d\d:\d\d", f["This page"]), f)
sql("UPDATE snapshots SET taken_on = taken_on - 2", "server console")
check("an old snapshot is shown as old", fresh(page(ada, "/"))["Daily snapshot"] == "2 days ago")
sql("DELETE FROM snapshots", "server console")
check("and none at all is said plainly", fresh(page(ada, "/"))["Daily snapshot"] == "none yet")
now = datetime.now(timezone.utc)
check("times are said in a few words", [inv.ago(now - timedelta(seconds=s)) for s in (20, 300, 7200, 3600 * 30, 86400 * 3)]
      == ["just now", "5 min ago", "2 hours ago", "1 day ago", "3 days ago"] and inv.ago(None) == "never",
      [inv.ago(now - timedelta(seconds=s)) for s in (20, 300, 7200, 3600 * 30, 86400 * 3)])
check("someone not signed in is shown no navigation or card", 'class="fresh"' not in page(inv.app.test_client(), "/login")
      and "<svg" not in page(inv.app.test_client(), "/login"))

# --- search and filters in the strip
h = page(ada, "/locations")
strip = h[h.index('<div class="strip">'):h.index("<main")]
check("search is in the strip and takes the cursor on a working page", 'class="scan"' in strip and "autofocus" in strip)
for url in ("/dashboard", "/groups", "/account", "/job"):
    h = page(ada, url)
    strip = h[h.index('<div class="strip">'):h.index("<main")]
    check(f"search is on {url} too, without taking the cursor from the page", 'class="scan"' in strip and "autofocus" not in strip)
h = page(ada, "/dashboard")
strip = h[h.index('<div class="strip">'):h.index("<main")]
check("the dashboard's room and period filters are in the strip", 'class="filters"' in strip and 'name="room"' in strip
      and 'name="days"' in strip and "Compare with:" not in h)
follow = lambda c, url: c.get(url, follow_redirects=True).get_data(as_text=True)   # a selection is stored, then the page is shown
h = follow(ada, "/history?by=ada")
strip = h[h.index('<div class="strip">'):h.index("<main")]
check("history can be filtered by person", 'name="by"' in strip and '<option value="ada" selected>' in strip and "Received" in h)
sql("INSERT INTO locations (kind, name) VALUES ('room', 'Empty room')", "tina")
h = follow(ada, "/history?by=tina")
check("and shows only that person's entries", "Created location Empty room" in h and "Received" not in h, re.findall(r"<td>[^<]*</td>", h)[:6])
stock = one("SELECT id FROM locations WHERE name = 'Stock room'")
h_stock, h_cage = follow(ada, f"/history?by=&room={stock}"), follow(ada, f"/history?room={cage}")
check("history can be filtered by room", "Cat6a patch cable" in h_stock and "Cat6a patch cable" not in h_cage
      and f'<option value="{cage}" selected>' in h_cage, None)
empty = one("SELECT id FROM locations WHERE name = 'Empty room'")
check("a filter that matches nothing says so", "Nothing matches." in follow(ada, f"/history?room={empty}&by=ada"))
follow(ada, "/history?room=&by=")
check("a filter that is not a room is ignored", "Received" in follow(ada, "/history?room=abc"))
h = page(ada, "/base-models")
check("a page has the one filter bar and no filter form of its own", h.count('class="filters"') == 1 and h.count('method="get"') == 1)
import json
b1 = one("SELECT id FROM base_models ORDER BY id LIMIT 1")
sql(f"UPDATE base_models SET retired_at = now() WHERE id = (SELECT max(id) FROM base_models) AND NOT EXISTS (SELECT 1 FROM assets WHERE base_model_id = (SELECT max(id) FROM base_models))")
sql("INSERT INTO base_models (commodity_id, name, retired_at) SELECT commodity_id, 'Old one', now() FROM base_models LIMIT 1")
h = page(ada, "/base-models")
strip = h[h.index('<div class="strip">'):h.index("<main")]
check("retired base models are a filter in the strip", 'name="retired"' in strip and "Old one" not in h
      and "Old one" in follow(ada, "/base-models?retired=1"))

# --- the two folds for a narrow screen: Menu and Filters
def fold(h, name):
    """The checkbox and the label tied to it, as (the box's tag, the label's words), or None."""
    m = re.search(rf'(<input type="checkbox" id="fold-{name}"[^>]*>)\s*<label for="fold-{name}"[^>]*>(.*?)</label>', h, re.S)
    return (m.group(1), re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", m.group(2))).strip()) if m else None
follow(ada, "/history?room=&by=&days=&retired=")
missing = []
for c, urls in ((ada, ("/", "/job", "/work", "/reviews", "/base-models", "/dashboard", "/locations", f"/loc/{cage}", "/commodities",
                       "/carts", "/history", "/accounts", "/groups", "/account")),
                (tina, ("/", "/job", "/work", "/reviews", "/base-models", "/dashboard", "/carts", "/commodities", "/account"))):
    for url in urls:
        h = follow(c, url)
        menu, filters = fold(h, "menu"), fold(h, "filters")
        if not (menu and filters and "checked" not in menu[0] and "checked" not in filters[0]
                and menu[1] == "Menu" and filters[1] == "Filters"
                and h.count('id="fold-menu"') == 1 and h.count('id="fold-filters"') == 1
                and h.index('id="fold-menu"') < h.index("<nav") < h.index('<div class="strip">')
                and h.index('class="scan"') < h.index('id="fold-filters"') < h.index('<form class="filters"')):
            missing.append((url, menu, filters))
check("every signed-in page has Menu and Filters, each a label tied to a box that is not ticked", not missing, missing)
h = page(ada, "/dashboard")
check("Menu comes before the navigation it opens, with the page you are on beside it",
      '<span class="here">Dashboard</span>' in h[:h.index('id="fold-menu"')])
check("neither fold uses a script or a details element", h.count("<script") == 1 and "app.js" in h and "onchange=" not in h
      and "<details" not in h[:h.index("<main")])
check("the Filters line reads Filters with everything at its default", fold(h, "filters")[1] == "Filters")
follow(ada, f"/history?room={cage}&by=&days=30&retired=")
h = page(ada, "/groups")
check("the Filters line names every selection that is on, on a page they do not narrow too",
      fold(h, "filters")[1] == "Filters: Colo A cage 1 \u00b7 last 30 days" and 'class="narrowed"' not in h, fold(h, "filters"))
h = page(ada, "/dashboard")
line = re.search(r'<p class="narrowed">(.*?)</p>', h)
check("and in the same words as the page's own top line, which stays",
      line and fold(h, "filters")[1] == "Filters: " + line.group(1).rstrip("."), (line and line.group(1), fold(h, "filters")))
follow(ada, f"/history?room={cage}&by=tina&days=30&retired=1")
check("all four selections are named, in the bar's order",
      fold(page(ada, "/account"), "filters")[1] == "Filters: Colo A cage 1 \u00b7 tina \u00b7 last 30 days \u00b7 retired included",
      fold(page(ada, "/account"), "filters"))
follow(ada, "/history?room=&by=&days=&retired=")
check("and cleared, it reads Filters again", fold(page(ada, "/account"), "filters")[1] == "Filters")

h = page(ada, "/dashboard")
check("with no reviews waiting there is no count beside Menu", fold(h, "menu")[1] == "Menu" and 'class="count"' not in h)
host, base = sql("SELECT id, base_model_id FROM assets WHERE base_model_id IS NOT NULL ORDER BY id LIMIT 1")[0]
sql(f"INSERT INTO host_reviews (host_asset_id, base_model_id, found, opened_by) VALUES ({host}, {base}, 'differs', 'tina')")
h = page(ada, "/dashboard")
label = re.search(r'<label for="fold-menu"[^>]*>(.*?)</label>', h, re.S).group(1)
check("a review waiting is counted beside Menu, and still in the navigation",
      '<b class="count">1</b>' in label and fold(h, "menu")[1] == "Menu 1 review waiting"
      and 'Reviews <b class="count">1</b>' in h[h.index("<nav"):h.index("</nav>")], label)
check("a technician sees the count beside Menu too", fold(page(tina, "/"), "menu")[1] == "Menu 1 review waiting")

nobody = inv.app.test_client()
h = page(nobody, "/login")
check("the sign-in page has neither Menu nor Filters", "fold-menu" not in h and "fold-filters" not in h
      and 'class="fold' not in h and "Sign in" in h, h)
with inv.app.test_request_context("/first-run"):
    h = inv.app.jinja_env.get_template("first_run.html").render(code_needed=False, name="", csrf_field=lambda: "",
                                                                 get_flashed_messages=lambda **k: [])
check("the setup page has neither Menu nor Filters", "fold-menu" not in h and "fold-filters" not in h and 'class="fold' not in h, h)

# --- what every response carries
import glob
def headers(c, url): return c.get(url).headers
for who, c, url in (("a signed-in page", ada, "/dashboard"), ("the sign-in page", inv.app.test_client(), "/login"),
                    ("a file", inv.app.test_client(), "/static/style.css"), ("a page that is not there", ada, "/no-such-page")):
    hd = headers(c, url); policy = hd.get("Content-Security-Policy", "")
    check(f"{who} may load only what the app serves, and may not be framed",
          "default-src 'self'" in policy and "frame-ancestors 'none'" in policy and "form-action 'self'" in policy
          and "object-src 'none'" in policy and "base-uri 'none'" in policy and "unsafe" not in policy
          and hd.get("X-Frame-Options") == "DENY", dict(hd))
    check(f"{who} says its type is not to be guessed, and keeps its address to itself",
          hd.get("X-Content-Type-Options") == "nosniff" and hd.get("Referrer-Policy") == "same-origin", dict(hd))
check("what someone signed in is shown is not kept by the browser", headers(ada, "/dashboard").get("Cache-Control") == "no-store"
      and headers(ada, "/history").get("Cache-Control") == "no-store")
check("a file, and a page for nobody in particular, may be kept", headers(ada, "/static/style.css").get("Cache-Control") != "no-store"
      and headers(inv.app.test_client(), "/login").get("Cache-Control") != "no-store")
bad = []
for f in sorted(glob.glob(os.path.join(HERE, "..", "app", "templates", "*.html"))):
    s = open(f).read()
    if re.search(r"<script(?![^>]*\bsrc=)|\son[a-z]+\s*=\s*[\"']|\sstyle\s*=\s*[\"']|<style|javascript:", s): bad.append(os.path.basename(f))
check("no template holds a script, a handler or a style of its own, which the policy would refuse", not bad, bad)
h = page(ada, "/dashboard")
check("the one script is a file the app serves, and it is there", h.count("<script") == 1 and 'src="/static/app.js"' in h
      and inv.app.test_client().get("/static/app.js").status_code == 200)
check("the controls that submit when changed are marked for it, and still have a button", h.count(" data-submit-on-change") == 4
      and "<button" in h[h.index('<form class="filters"'):h.index("</form>", h.index('<form class="filters"'))])
check("plain HTTP is not ruled out by default", "Strict-Transport-Security" not in headers(ada, "/dashboard"))
P = inv.pins_https
check("nor with the certificate the installer makes itself",
      not P({"REKSKEMMA_CERTFILE": "/x/cert.pem", "REKSKEMMA_TLS": "self"}) and not P({"REKSKEMMA_CERTFILE": "/x/cert.pem", "REKSKEMMA_TLS": "auto"})
      and not P({"REKSKEMMA_CERTFILE": "/x/cert.pem"}))
check("it is with a certificate handed to the installer, or when asked for behind a web server that provides HTTPS",
      P({"REKSKEMMA_CERTFILE": "/x/cert.pem", "REKSKEMMA_TLS": "own"}) and P({"INVENTORY_HTTPS": "1", "INVENTORY_HSTS": "1"}))
check("and never without HTTPS, whatever is asked", not P({"INVENTORY_HSTS": "1"}) and not P({"REKSKEMMA_TLS": "own"}) and not P({}))
inv.PIN_HTTPS = True
check("then every response says so, for a day", headers(ada, "/dashboard").get("Strict-Transport-Security") == "max-age=86400"
      and headers(inv.app.test_client(), "/login").get("Strict-Transport-Security") == "max-age=86400")
inv.PIN_HTTPS = False

# --- which release this is
want = open(os.path.join(HERE, "..", "VERSION")).read().strip()
h = page(ada, "/dashboard")
check("the release number is at the foot of the navigation, the one in the VERSION file",
      re.search(r'<div class="who">.*?<span class="version">rekskemma ' + re.escape(want) + r'</span>\s*</div>', h, re.S) and inv.VERSION == want, want)
check("it is a number of three parts, with -dev after it between releases", re.fullmatch(r"\d+\.\d+\.\d+(-dev)?", want), want)
check("someone not signed in is not told which release it is", "rekskemma " + want not in page(inv.app.test_client(), "/login"))
check("the release notes name this release first", re.search(r"^## " + re.escape(want) + r"\b", open(os.path.join(HERE, "..", "CHANGELOG.md")).read(), re.M))

print("\nALL PASSED" if not fails else f"\n{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
