"""A host's page: one table of what is installed, set against its base model. And naming by tag."""
import io, os, re, sys
from contextlib import redirect_stdout
HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["INVENTORY_DSN"] = "host=/tmp/pgtest port=54329 dbname=postgres user=postgres"
os.environ["INVENTORY_SECRET_KEY"] = "test"
sys.path.insert(0, os.path.join(HERE, "..", "app"))
import app as inv
import fleet_load
import accounts  # noqa: E402
import psycopg

fails = []
def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <<< {str(detail)[:500]}"))
    if not cond: fails.append(name)

def sql(q):
    with psycopg.connect(os.environ["INVENTORY_DSN"], autocommit=True) as conn:
        conn.execute("SELECT set_config('app.actor', 'alice', false)")
        cur = conn.execute(q)
        return cur.fetchall() if cur.description else []

accounts.ensure("alice")
with redirect_stdout(io.StringIO()):
    assert fleet_load.main(["load", os.path.join(HERE, "..", "docs", "fleet-load", "example"), "--as", "alice"]) == 0
c = inv.app.test_client()
with c.session_transaction() as s:
    s["user"] = "alice"; s["csrf"] = "t"; s["role"] = "warehouse"

def post(url, page, **form):
    form["csrf"] = "t"
    return c.post(url, data=form, follow_redirects=True, headers={"Referer": "http://localhost" + page}).get_data(as_text=True)

def table(asset_id):
    """The rows of the contents table: [slot, item, tag, serial, flag]."""
    html = c.get(f"/asset/{asset_id}").get_data(as_text=True)
    card = html[html.index("<h2>Installed in it</h2>"):]
    card = card[:card.index("</table>")] if "</table>" in card else card
    out = []
    for tr in re.findall(r"<tr>(.*?)</tr>", card, re.S)[1:]:
        tr = re.sub(r'<span class="tight muted">.*?</span>', "", tr, flags=re.S)      # the narrow-screen copy of tag and serial
        out.append([re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", td)).strip() for td in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)])
    return html, out

ident = lambda where: sql(f"SELECT id FROM assets WHERE {where}")[0][0]
host, other, rack = ident("tag = 'SRV-0101'"), ident("tag = 'SRV-0102'"), ident("tag = 'RK-0007'")
shelf_bin = sql("SELECT bin_id FROM assets WHERE serial = 'HD3A7003'")[0][0]
dimm, drive = ident("serial = 'KS9F5001'"), ident("serial = 'HD3A7001'")
kestrel, halden = [sql(f"SELECT id FROM commodities WHERE name = '{n}'")[0][0] for n in ("Kestrel 64GB DDR5", "Halden 3.84TB NVMe")]

# --- one table, every part expected
html, rows = table(host)
check("there is one section for contents, not two", html.count("<h2>Installed in it</h2>") == 1 and "Expected contents" not in html)
check("each installed part is a row with its slot, tag and serial",
      [r[:1] + r[3:4] for r in rows] == [["Bay 1", "HD3A7001"], ["DIMM A1", "KS9F5001"], ["DIMM B1", "KS9F5002"]], rows)
check("a part with no tag of its own shows the one it was given", all(re.fullmatch(r"\d{6}", r[2]) for r in rows), rows)
check("on a host that matches, every row says Expected", [r[4] for r in rows] == ["Expected"] * 3, rows)
check("the base model is named above the table", "Base model: As found 02" in html)

# --- a rack has no base model: the same table, without the last column
html, rows = table(rack)
check("a rack lists its hosts by tag, with no base model column",
      [r[2] for r in rows] == ["SRV-0101", "SRV-0102"] and all(len(r) == 4 for r in rows) and "Against the base model" not in html, rows)

# --- missing: a part comes out
sql(f"SELECT asset_to_bin({drive}, {shelf_bin}, NULL)")
html, rows = table(host)
check("a part that is short gets a row of its own, saying how many",
      rows[-1] == ["—", "3.84 TB NVMe U.2", "—", "—", "Missing: 1 of 1"], rows)
check("the parts still there stay Expected", [r[4] for r in rows[:-1]] == ["Expected", "Expected"], rows)

# --- too many: the base model expects a count, so the whole group is flagged
sql(f"SELECT install_asset({drive}, {host}, 'Bay 1')")
extra = sql(f"SELECT receive_asset({kestrel}, 'ks-extra', (SELECT id FROM bins WHERE retired_at IS NOT NULL LIMIT 1))") if False else None
newbin = sql("INSERT INTO bins (location_id) SELECT id FROM locations WHERE name = 'Shelf 1' RETURNING id")[0][0]
extra = sql(f"SELECT receive_asset({kestrel}, 'ks-extra', {newbin}, 'used')")[0][0]
sql(f"SELECT install_asset({extra}, {host}, 'DIMM C1')")
html, rows = table(host)
flags = {r[0]: r[4] for r in rows}
check("too many of a part is said on every part of that kind, not on one",
      [flags[s] for s in ("DIMM A1", "DIMM B1", "DIMM C1")] == ["3 installed, 2 expected"] * 3 and flags["Bay 1"] == "Expected", rows)
sql(f"SELECT asset_to_bin({extra}, {newbin}, NULL)")

# --- a new model: the right kind of part, from a model nobody has accepted
rebrand = sql(f"SELECT receive_asset({kestrel}, 'rb-1', {newbin}, 'used', NULL, 'Rebrand', 'RB64')")[0][0]
sql(f"SELECT swap_asset({dimm}, {rebrand}, NULL, {newbin})")
html, rows = table(host)
flags = {r[0]: r[4] for r in rows}
check("a model not yet accepted is marked as a new model", flags["DIMM A1"] == "New model" and flags["DIMM B1"] == "Expected", rows)
check("and the page says it is waiting for a lead", "waiting for a lead to decide" in html)

# --- not expected at all
nic = sql("INSERT INTO commodities (name, tracking) VALUES ('Mystery NIC', 'serialized') RETURNING id")[0][0]
nicbin = sql("INSERT INTO bins (location_id) SELECT id FROM locations WHERE name = 'Shelf 1' RETURNING id")[0][0]
card = sql(f"SELECT receive_asset({nic}, 'nic-1', {nicbin}, 'used')")[0][0]
sql(f"SELECT install_asset({card}, {host}, 'PCIe 2')")
html, rows = table(host)
flags = {r[0]: r[4] for r in rows}
check("a part the base model does not call for is marked Not expected", flags["PCIe 2"] == "Not expected", rows)
check("the other flags are unchanged beside it", flags["DIMM A1"] == "New model" and flags["Bay 1"] == "Expected", rows)
check("the other host is untouched", [r[4] for r in table(other)[1]] == ["Expected", "Expected"])

# --- hosts are named by tag
page = c.get("/reviews").get_data(as_text=True)
check("the review page names the host by its tag, and its rack by tag", "Northwind S2 server SRV-0101" in page
      and "rack RK-0007" in page and "NW2A0101" not in page, re.findall(r"<h2><a[^>]*>([^<]*)", page))
page = c.get("/").get_data(as_text=True)
check("the home page names a drifting host by its tag", "SRV-0101" in page and "NW2A0101" not in page)
page = c.get(f"/asset/{drive}").get_data(as_text=True)
check("a part's page names the host it is in by tag", "Northwind S2 server SRV-0101" in page)

# --- correcting a tag
html = post(f"/asset/{host}/tag", f"/asset/{host}", tag=" srv-0111 ")
check("a tag can be corrected", "Tag corrected from SRV-0101 to SRV-0111" in html
      and sql(f"SELECT tag FROM assets WHERE id = {host}")[0][0] == "SRV-0111", re.findall(r'class="flash.*?</p>', html, re.S))
check("the correction is on the history with both tags",
      sql(f"SELECT actor, note FROM movements WHERE kind = 'asset_tag' AND asset_id = {host}") == [("alice", "SRV-0101 -> SRV-0111")]
      and "tag corrected: SRV-0101 -&gt; SRV-0111" in html, re.findall(r"tag corrected[^<]*", html))
with inv.app.test_request_context():
    check("the new tag finds it and the old one no longer does",
          inv.asset_by_tag("srv-0111") == host and inv.asset_by_tag("SRV-0101") is None)
html = post(f"/asset/{host}/tag", f"/asset/{host}", tag="SRV-0102")
check("a tag already on another item is refused", "already on another item" in html
      and sql(f"SELECT tag FROM assets WHERE id = {host}")[0][0] == "SRV-0111", re.findall(r'class="flash.*?</p>', html, re.S))
html = post(f"/asset/{host}/tag", f"/asset/{host}", tag="srv-0111")
check("the same tag again is refused", "already SRV-0111" in html, re.findall(r'class="flash.*?</p>', html, re.S))
try:
    sql(f"UPDATE assets SET tag = 'SNEAK' WHERE id = {host}"); ok = False
except psycopg.Error:
    ok = True
check("a tag still cannot be changed behind the log", ok and sql("SELECT count(*) FROM movements WHERE kind = 'asset_tag'")[0][0] == 1)
sql(f"SELECT set_asset_owner({host}, 'Compute two')")
check("other changes to the asset leave its tag alone", sql(f"SELECT tag FROM assets WHERE id = {host}")[0][0] == "SRV-0111")

print("\nALL PASSED" if not fails else f"\n{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
