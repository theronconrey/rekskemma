"""The fleet loader: checks files as a whole, then loads them in one step."""
import csv, io, os, shutil, sys, tempfile
from contextlib import redirect_stdout
HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["INVENTORY_DSN"] = "host=/tmp/pgtest port=54329 dbname=postgres user=postgres"
os.environ["INVENTORY_SECRET_KEY"] = "test"
sys.path.insert(0, os.path.join(HERE, "..", "app"))
import fleet_load
import accounts  # noqa: E402
import psycopg

EXAMPLE = os.path.join(HERE, "..", "docs", "fleet-load", "example")
fails = []
def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <<< {str(detail)[:400]}"))
    if not cond: fails.append(name)

def sql(q):
    with psycopg.connect(os.environ["INVENTORY_DSN"], autocommit=True) as conn:
        cur = conn.execute(q)
        return cur.fetchall() if cur.description else []

def run(*argv):
    out = io.StringIO()
    with redirect_stdout(out):
        code = fleet_load.main(list(argv))
    return code, out.getvalue()

def variant(**changes):
    """A copy of the example with rows added to, or lines replaced in, its files."""
    folder = tempfile.mkdtemp()
    for name in os.listdir(EXAMPLE):
        shutil.copy(os.path.join(EXAMPLE, name), folder)
    for name, change in changes.items():
        path = os.path.join(folder, name + ".csv")
        text = open(path).read()
        if callable(change):
            text = change(text)
        else:
            text += change + "\n"
        open(path, "w").write(text)
    return folder

def refusals(folder):
    return [r[2] for r in fleet_load.Fleet(folder).refused]

# --- checking -------------------------------------------------------------
code, out = run("check", EXAMPLE)
check("the example passes the check", code == 0 and "Refused: 0" in out, out)
check("the report counts what it would create", "1 racks, 2 hosts and 6 parts, 3 of them with their own tag" in out, out)
check("two servers that differ by one module give two base models", "Base models found: 2" in out, out)
check("checking writes nothing", sql("SELECT count(*) FROM locations")[0][0] == 0)

cases = [
    ("a tag used twice", dict(assets="10,SRV-0101,Northwind S2 server,X1,,,,,,1,,20,,"), "tag"),
    ("a serial used twice for one model", dict(assets="10,,Halden 3.84TB NVMe,hd3a7001,,,,,,2,Bay 2,,,"), "serial"),
    ("a ref used twice", dict(assets="9,,Halden 3.84TB NVMe,Z9,,,,,,2,Bay 2,,,"), "ref"),
    ("a part inside something that is not there", dict(assets="10,,Halden 3.84TB NVMe,Z9,,,,,,77,Bay 2,,,"), "not a ref"),
    ("two parts in one slot", dict(assets="10,,Halden 3.84TB NVMe,Z9,,,,,,2,bay 1,,,"), "slot"),
    ("a host that overlaps another in the rack", dict(assets="10,,Northwind S2 server,Z9,,,,,,1,,11,,"), "overlaps"),
    ("a host that does not fit in the rack", dict(assets="10,,Northwind S2 server,Z9,,,,,,1,,42,,"), "do not fit"),
    ("a host in a rack with no unit", dict(assets="10,,Northwind S2 server,Z9,,,,,,1,,,,"), "start_unit"),
    ("an item in two places", dict(assets="10,,Halden 3.84TB NVMe,Z9,,,,,,2,Bay 2,,Stock room / Shelf 1,"), "exactly one"),
    ("an item in no place", dict(assets="10,,Halden 3.84TB NVMe,Z9,,,,,,,,,,"), "exactly one"),
    ("a model that is not in the catalogue", dict(assets="10,,Mystery,Z9,,,,,,2,Bay 2,,,"), "not in models.csv"),
    ("loose stock listed as an asset", dict(assets="10,,Cat6a patch cable 2m,,,,,,,,,,Stock room / Shelf 1,"), "loose stock"),
    ("a server standing at a rack position", dict(assets="10,,Northwind S2 server,Z9,,,,,Colo A cage 1 / Row 3 / 07,,,,,"), "only a rack"),
    ("two racks at one position", dict(assets="10,,Northwind R42 rack,,,,,,Colo A cage 1 / Row 3 / 07,,,,,"), "already holds"),
    ("a shelf that is not there", dict(assets="10,,Halden 3.84TB NVMe,Z9,,,,,,,,,Nowhere / Shelf 9,"), "not in locations.csv"),
    ("a condition that is not known", dict(assets="10,,Halden 3.84TB NVMe,Z9,,,broken,,,2,Bay 2,,,"), "condition"),
    ("two models in one bin", dict(stock="Cat6a patch cable 2m,Stock room / Shelf 1,02,5"), "a bin holds one model"),
    ("a quantity that is not a count", dict(stock="Cat6a patch cable 2m,Stock room / Shelf 1,03,about 200"), "whole number"),
    ("a serialized model in the stock file", dict(stock="Halden 3.84TB NVMe,Stock room / Shelf 1,04,3"), "serialized"),
    ("a place whose parent is missing", dict(locations="shelf,Stock room / Row 9 / Shelf 2,"), "not in this file"),
    ("a rack position outside a row", dict(locations="rack_position,Stock room / 01,"), "directly in a row"),
    ("a row inside a shelf", dict(locations="row,Stock room / Shelf 1 / Row 1,"), "cannot sit inside"),
    ("a rack with no capacity", dict(models="Other rack,rack,,,,,,"), "rack_units"),
    ("a model listed twice", dict(models="northwind s2 server,host,,,,,,2"), "appears twice"),
    ("a wrong header", dict(stock=lambda t: t.replace("model,shelf", "item,shelf")), "header"),
]
for name, change, expect in cases:
    found = refusals(variant(**change))
    check(f"refused: {name}", len(found) >= 1 and any(expect in f for f in found), found)

found = refusals(variant(assets=lambda t: t.replace("2,SRV-0101,Northwind S2 server,NW2A0101,,,,Compute,,1,,10,,",
                                                    "2,SRV-0101,Northwind S2 server,NW2A0101,,,,Compute,,4,,,,")
                                            .replace("4,,Kestrel 64GB DDR5,KS9F5001,,,,,,2,DIMM A1,,,",
                                                     "4,,Kestrel 64GB DDR5,KS9F5001,,,,,,2,DIMM A1,,,")))
check("refused: an item inside itself", any("inside itself" in f for f in found), found)
found = refusals(variant(assets=lambda t: t.replace("2,SRV-0101,Northwind S2 server", "2,SRV-0101,Mystery")))
check("everything inside a refused host is refused with it", len(found) == 4, found)
code, out = run("check", variant(assets="10,SRV-0101,Northwind S2 server,X1,,,,,,1,,20,,",
                                 stock="Cat6a patch cable 2m,Stock room / Shelf 1,03,about 200"))
check("every refusal is reported at once, with file and line", code == 1 and "assets.csv line 11" in out
      and "stock.csv line 3" in out and "Refused: 2" in out, out)
code, out = run("check", variant(models="Kestrel 32GB DDR5,part,Kestrel,KM32D5R,64 GB DDR5 RDIMM,no,,",
                                 assets="10,,Kestrel 32GB DDR5,K32,,,,,,3,DIMM B1,,,"))
check("a class shared by two models is pointed out", "64 GB DDR5 RDIMM: Kestrel 64GB DDR5, Kestrel 32GB DDR5" in out, out)
check("sharing a class makes the two servers one base model", "Base models found: 1" in out, out)

# --- loading --------------------------------------------------------------
accounts.ensure("alice")
code, out = run("load", EXAMPLE)
check("a load needs an account to be recorded against", code == 2 and sql("SELECT count(*) FROM assets")[0][0] == 0, out)
code, out = run("load", EXAMPLE, "--as", "nobody")
check("an unknown account loads nothing", code == 1 and "Nothing was loaded" in out
      and sql("SELECT count(*) FROM locations")[0][0] == 0, out)
bad = variant(assets="10,SRV-0101,Northwind S2 server,X1,,,,,,1,,20,,")
code, out = run("load", bad, "--as", "alice")
check("files with a refusal load nothing", code == 1 and sql("SELECT count(*) FROM assets")[0][0] == 0, out)

faulty = variant(assets=lambda t: t.replace("8,,Halden 3.84TB NVMe,HD3A7002,,,,,,3,Bay 1,,,",
                                            "8,,Halden 3.84TB NVMe,HD3A7002,,,faulty,,,3,Bay 1,,,"))
code, out = run("load", faulty, "--as", "alice")
check("the example loads", code == 0 and "Loaded: 5 places, 5 models, 9 racks, hosts and parts, and 2 base models" in out, out)
check("places are created under their rooms", sql("""SELECT path FROM location_paths p JOIN locations l USING (id)
      WHERE l.kind = 'rack_position'""")[0][0].endswith("07"))
check("the rooms carry their wipe rule", sql("SELECT wipe_required FROM locations WHERE name = 'Stock room'")[0][0] is False
      and sql("SELECT wipe_required FROM locations WHERE name = 'Colo A cage 1'")[0][0] is True)
check("an item keeps its tag", sql("SELECT serial FROM assets WHERE tag = 'SRV-0101'")[0][0] == "NW2A0101")
check("an item with no tag is given one", sql("SELECT count(*) FROM assets WHERE tag ~ '^[0-9]{6}$'")[0][0] == 6)
check("the rack stands at its position", sql("""SELECT l.name FROM assets a JOIN locations l ON l.id = a.location_id
      WHERE a.tag = 'RK-0007' AND a.status = 'installed'""")[0][0] == "07")
check("hosts are in the rack at their units", sql("""SELECT h.start_unit FROM assets h JOIN assets r ON r.id = h.parent_asset_id
      WHERE r.tag = 'RK-0007' ORDER BY 1""") == [(10,), (12,)])
check("parts are in their hosts and slots", sql("""SELECT p.slot FROM assets p JOIN assets h ON h.id = p.parent_asset_id
      WHERE h.tag = 'SRV-0101' ORDER BY 1""") == [("Bay 1",), ("DIMM A1",), ("DIMM B1",)])
check("a spare is in stock in its bin", sql("""SELECT b.position, a.condition FROM assets a JOIN bins b ON b.id = a.bin_id
      WHERE a.serial = 'HD3A7003'""") == [("02", "tested")])
check("loose stock is counted in its bin", sql("""SELECT b.quantity, b.position FROM bins b JOIN commodities c ON c.id = b.commodity_id
      WHERE c.tracking = 'quantity'""") == [(40, "01")])
check("a part found faulty in a host is loaded and marked", sql("SELECT status, condition FROM assets WHERE serial = 'HD3A7002'")
      == [("installed", "faulty")])
check("each host has the base model found for it", sql("""SELECT h.tag, b.name FROM assets h JOIN base_models b ON b.id = h.base_model_id
      ORDER BY 1""") == [("SRV-0101", "As found 02"), ("SRV-0102", "As found 01")])
check("every host matches its base model", sql("SELECT count(*) FROM host_drift WHERE state <> 'within'")[0][0] == 0
      and sql("SELECT count(*) FROM host_reviews")[0][0] == 0)
check("the drive models are accepted on the base models", sql("SELECT count(*) FROM accepted_models")[0][0] == 4)
check("the load is recorded against the account", sql("SELECT DISTINCT actor FROM movements WHERE kind = 'asset_received'")
      == [("alice",)])
check("the intake place is retired and empty", sql("""SELECT count(*) FROM locations WHERE name IN ('Fleet load intake', 'Intake')
      AND retired_at IS NOT NULL""")[0][0] == 2 and sql("SELECT count(*) FROM bins WHERE retired_at IS NOT NULL AND quantity = 0")[0][0] == 1)
check("the drive is data bearing and the room rule applies", sql("""SELECT asset_wipe_required(id) FROM assets
      WHERE serial = 'HD3A7001'""")[0][0] is True)
# a later swap behaves as on any other host: same model is a repair, no review
old, new, host = [sql(f"SELECT id FROM assets WHERE {w}")[0][0] for w in
                  ("serial = 'HD3A7001'", "serial = 'HD3A7003'", "tag = 'SRV-0101'")]
with psycopg.connect(os.environ["INVENTORY_DSN"], autocommit=True) as conn:
    conn.execute("SELECT set_config('app.actor', 'alice', false)")
    spare_bin = conn.execute(f"SELECT bin_id FROM assets WHERE id = {new}").fetchone()[0]
    conn.execute(f"SELECT swap_asset({old}, {new}, NULL, {spare_bin})")
check("a like-for-like swap on a loaded host opens no review", sql("SELECT count(*) FROM host_reviews")[0][0] == 0)

code, out = run("load", EXAMPLE, "--as", "alice")
check("a second load is refused", code == 1 and "already has records" in out
      and sql("SELECT count(*) FROM assets")[0][0] == 9, out)

print("\nALL PASSED" if not fails else f"\n{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
