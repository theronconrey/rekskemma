"""Demo data: a warehouse and three colos, with seven weeks of work.

    ./pg.sh start && python3 seed_demo.py          # into the throwaway test database
    python3 seed_demo.py "host=... dbname=..."     # into a database you name

Load it into an empty database that has the schema. It is for demos and for
trying the dashboards, never for a database that holds real records: to make the
weeks look like weeks, it moves the timestamps of what it has just written into
the past, which the schema otherwise forbids. It needs a superuser to do that.

What it builds
    Warehouse        spares and loose cables in bins
    Colo A cage 1    2 storage servers, 1 compute server, a spares shelf
    Colo B cage 4    2 storage servers, 1 compute server, a spares shelf
    Colo C suite 2   1 storage server, 2 compute servers, a spares shelf; wipes not required
What happens, oldest first
    6 weeks ago  models, base models and rooms are set up
    5 weeks ago  everything is received, carried out by staged carts, and built
    4 weeks ago  like-for-like repairs; cables used
    3 weeks ago  first Seagate drive: reviewed, model accepted. A second network card: new base model
    2 weeks ago  Seagate again: a repair. An engineer confirms the new base model, so a second card
                 on another host moves it across with no review.
                 A GPU removed: rejected, replacement requested
    1 week ago   the GPU goes back. A Toshiba drive: review left open. More stock received. A faulty drive leaves
    this week    a network card removed: review left open
"""
import os
import sys

import psycopg

DSN = sys.argv[1] if len(sys.argv) > 1 else os.environ.get(
    "INVENTORY_DSN", "host=/tmp/pgtest port=54329 dbname=postgres user=postgres")
conn = psycopg.connect(DSN, autocommit=True)


def q(sql, *args):
    cur = conn.execute(sql, args)
    return cur.fetchall() if cur.description else []


def one(sql, *args):
    return q(sql, *args)[0][0]


def actor(name):
    q("SELECT set_config('app.actor', %s, false)", name)


def aid(serial):
    return one("SELECT id FROM assets WHERE serial = %s", serial)


# --- weeks: do the work now, then move what was written back in time ----------
STAMPS = q("""SELECT c.table_name, c.column_name FROM information_schema.columns c
              JOIN information_schema.tables t ON t.table_name = c.table_name AND t.table_schema = c.table_schema
              WHERE c.table_schema = 'public' AND t.table_type = 'BASE TABLE'
                AND c.data_type = 'timestamp with time zone'""")


class weeks_ago:
    def __init__(self, n):
        self.n = n

    def __enter__(self):
        self.start = one("SELECT clock_timestamp()")

    def __exit__(self, kind, *rest):
        if kind:
            return False
        q("SET session_replication_role = replica")
        for table, column in STAMPS:
            conn.execute(f'UPDATE "{table}" SET "{column}" = "{column}" - make_interval(days => %s) '
                         f'WHERE "{column}" >= %s', (self.n * 7, self.start))
        q("SET session_replication_role = DEFAULT")
        q("SELECT take_snapshot(current_date - %s::int)", self.n * 7)
        print(f"  {self.n} week(s) ago: done")


# --- layout -------------------------------------------------------------------
ROOMS, FREE_BINS, BIN_OF, RACK_POS = {}, {}, {}, {}


def room(name, wipes=True):
    rid = one("INSERT INTO locations (kind, name, wipe_required) VALUES ('room', %s, %s) RETURNING id", name, wipes)
    shelf = one("INSERT INTO locations (kind, name, parent_id) VALUES ('shelf', 'Spares', %s) RETURNING id", rid)
    q("INSERT INTO bins (location_id) SELECT %s FROM generate_series(1, 12)", shelf)
    FREE_BINS[name] = [r[0] for r in q("SELECT id FROM bins WHERE location_id = %s ORDER BY id", shelf)]
    ROOMS[name] = rid
    return rid


def rack_row(name):
    row = one("INSERT INTO locations (kind, name, parent_id) VALUES ('row', 'Row A', %s) RETURNING id", ROOMS[name])
    RACK_POS[name] = [r[0] for r in q("SELECT add_rack_positions(%s, 2)", row)]


def bin_for(room_name, commodity):
    """One commodity per bin: the room's bin for this commodity, taken on first use."""
    key = (room_name, commodity)
    if key not in BIN_OF:
        BIN_OF[key] = FREE_BINS[room_name].pop(0)
    return BIN_OF[key]


def receive(commodity, serial, vendor=None, model=None, where="Warehouse"):
    return one("SELECT receive_asset(%s::bigint, %s::text, %s::bigint, 'new', NULL, %s::text, %s::text)",
               C[commodity], serial, bin_for(where, commodity), vendor, model)


def decide(host, decision, note=None, new_base=None, switch_to=None, link=None):
    review = one("SELECT id FROM host_reviews WHERE host_asset_id = %s AND state = 'open'", aid(host))
    choices = one("SELECT jsonb_object_agg(diff_key, %s::text) FROM host_differences WHERE asset_id = %s",
                  decision, aid(host))
    return one("SELECT decide_review(%s::bigint, %s::jsonb, %s::text, %s::text, %s::text, %s::bigint)",
               review, psycopg.types.json.Jsonb(choices), note, link, new_base, switch_to)


# --- catalogue ----------------------------------------------------------------
setup = weeks_ago(6)
setup.__enter__()
actor("erin")   # an engineer sets up models and base models
C = {}
for name, tracking, data, enclosure, height, maker, part in [
        ("Rack 42U", "serialized", False, 42, None, "APC", "AR3300"),
        ("Storage server 4U", "serialized", False, None, 4, "Supermicro", "SSG-640"),
        ("Compute server 2U", "serialized", False, None, 2, "Supermicro", "SYS-220"),
        ("HDD 18TB", "serialized", True, None, None, None, None),
        ("GPU", "serialized", False, None, None, "Nvidia", "H1"),
        ("NIC 100G", "serialized", False, None, None, "Mellanox", "CX6"),
        ("DIMM 64GB", "serialized", False, None, None, "Samsung", "M321R8"),
        ("Cable DAC 3m", "quantity", False, None, None, None, None)]:
    C[name] = one("""INSERT INTO commodities (name, tracking, data_bearing, enclosure_units, height_units,
                                              manufacturer, part_number)
                     VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
                  name, tracking, data, enclosure, height, maker, part)
PC = {}
for name, member in [("Drive 18TB", "HDD 18TB"), ("GPU", "GPU"), ("NIC", "NIC 100G"), ("Memory 64GB", "DIMM 64GB")]:
    PC[name] = one("INSERT INTO part_classes (name) VALUES (%s) RETURNING id", name)
    q("INSERT INTO part_class_members VALUES (%s, %s)", PC[name], C[member])
BASE = {}
for name, host, needs in [("storage gen1", "Storage server 4U", [("Drive 18TB", 4), ("NIC", 1)]),
                          ("compute gen1", "Compute server 2U", [("Memory 64GB", 4), ("GPU", 1)])]:
    BASE[name] = one("INSERT INTO base_models (commodity_id, name) VALUES (%s, %s) RETURNING id", C[host], name)
    for cls, count in needs:
        q("INSERT INTO base_model_requirements (base_model_id, part_class_id, expected_count) VALUES (%s, %s, %s)",
          BASE[name], PC[cls], count)
q("SELECT accept_model(%s, %s, %s, 'WD', 'WUH721818')", BASE["storage gen1"], PC["Drive 18TB"], C["HDD 18TB"])
q("SELECT accept_model(%s, %s, %s)", BASE["storage gen1"], PC["NIC"], C["NIC 100G"])
q("SELECT accept_model(%s, %s, %s)", BASE["compute gen1"], PC["Memory 64GB"], C["DIMM 64GB"])
q("SELECT accept_model(%s, %s, %s)", BASE["compute gen1"], PC["GPU"], C["GPU"])

room("Warehouse")
for colo, wipes in [("Colo A cage 1", True), ("Colo B cage 4", True), ("Colo C suite 2", False)]:
    room(colo, wipes)
    rack_row(colo)
VENDOR = one("INSERT INTO locations (kind, name, exit_kind) VALUES ('external', 'Drive vendor RMA', 'vendor') RETURNING id")

SITES = {  # colo -> (letter, technician, [(host serial, base model)])
    "Colo A cage 1": ("A", "tina", [("ST-A1", "storage gen1"), ("ST-A2", "storage gen1"), ("CP-A1", "compute gen1")]),
    "Colo B cage 4": ("B", "bob", [("ST-B1", "storage gen1"), ("ST-B2", "storage gen1"), ("CP-B1", "compute gen1")]),
    "Colo C suite 2": ("C", "carl", [("ST-C1", "storage gen1"), ("CP-C1", "compute gen1"), ("CP-C2", "compute gen1")]),
}
SPARES = {  # what each colo's spares shelf gets: (commodity, serial stem, vendor, model, how many)
    "A": [("HDD 18TB", "WD", "WD", "WUH721818", 2), ("HDD 18TB", "SG", "Seagate", "ST18000NM", 1),
          ("DIMM 64GB", "DM", None, None, 1), ("NIC 100G", "NIC", None, None, 1)],
    "B": [("HDD 18TB", "WD", "WD", "WUH721818", 1), ("HDD 18TB", "SG", "Seagate", "ST18000NM", 1),
          ("DIMM 64GB", "DM", None, None, 1), ("NIC 100G", "NIC", None, None, 2)],
    "C": [("HDD 18TB", "WD", "WD", "WUH721818", 1), ("HDD 18TB", "TS", "Toshiba", "MG09", 1),
          ("GPU", "GPU", None, None, 1)],
}

print("Loading demo data")
setup.__exit__(None)
with weeks_ago(5):
    # Field logistics receives everything at the warehouse.
    actor("wendy")
    for colo, (letter, tech, hosts) in SITES.items():
        receive("Rack 42U", f"RK-{letter}1")
        for serial, base in hosts:
            kind = "Storage server 4U" if serial.startswith("ST") else "Compute server 2U"
            q("SELECT set_host_base(%s::bigint, %s::bigint)", receive(kind, serial), BASE[base])
            if serial.startswith("ST"):
                for n in range(1, 5):
                    receive("HDD 18TB", f"WD-{serial}-{n}", "WD", "WUH721818")
                receive("NIC 100G", f"NIC-{serial}")
            else:
                for n in range(1, 5):
                    receive("DIMM 64GB", f"DM-{serial}-{n}")
                receive("GPU", f"GPU-{serial}")
        for commodity, stem, vendor, model, count in SPARES[letter]:
            for n in range(1, count + 1):
                receive(commodity, f"{stem}-SP-{letter}{n}", vendor, model)
    for n in range(1, 5):
        receive("HDD 18TB", f"WD-WH-{n}", "WD", "WUH721818")
    for n in range(1, 3):
        receive("GPU", f"GPU-WH-{n}")
    cables = bin_for("Warehouse", "Cable DAC 3m")
    q("UPDATE bins SET commodity_id = %s, quantity = 60 WHERE id = %s", C["Cable DAC 3m"], cables)

    # One staged cart per colo: logistics builds it, the technician claims it and builds the cage.
    for colo, (letter, tech, hosts) in SITES.items():
        actor("wendy")
        cart = one("SELECT open_cart()")
        for (serial,) in q("""SELECT serial FROM assets WHERE status = 'in_stock'
                              AND (serial LIKE %s OR serial LIKE %s) ORDER BY id""", f"%-{letter}_", f"%-__-{letter}%"):
            q("SELECT asset_to_cart(%s::bigint, %s::bigint)", aid(serial), cart)
        q("SELECT pick_to_cart(%s::bigint, %s::bigint, 12)", cart, cables)
        q("SELECT stage_cart(%s::bigint, %s::text, %s::bigint)", cart, tech, ROOMS[colo])
        actor(tech)
        q("SELECT claim_cart(%s::bigint)", cart)
        rack = aid(f"RK-{letter}1")
        q("SELECT install_asset(%s::bigint, p_location => %s::bigint)", rack, RACK_POS[colo][0])
        unit = 10
        for serial, base in hosts:
            host = aid(serial)
            q("SELECT install_asset(%s::bigint, %s::bigint, p_unit => %s::int)", host, rack, unit)
            unit += 4
            if serial.startswith("ST"):
                for n in range(1, 5):
                    q("SELECT install_asset(%s::bigint, %s::bigint, %s::text)", aid(f"WD-{serial}-{n}"), host, f"Bay {n}")
                q("SELECT install_asset(%s::bigint, %s::bigint, 'PCIe 1')", aid(f"NIC-{serial}"), host)
            else:
                for n in range(1, 5):
                    q("SELECT install_asset(%s::bigint, %s::bigint, %s::text)", aid(f"DM-{serial}-{n}"), host, f"DIMM {n}")
                q("SELECT install_asset(%s::bigint, %s::bigint, 'PCIe 1')", aid(f"GPU-{serial}"), host)
        # Spares and cables go onto the cage's own shelf: technicians hold the stock functions there.
        for commodity, stem, vendor, model, count in SPARES[letter]:
            for n in range(1, count + 1):
                q("SELECT asset_to_bin(%s::bigint, %s::bigint)", aid(f"{stem}-SP-{letter}{n}"), bin_for(colo, commodity))
        q("SELECT use_from_cart(%s::bigint, %s::bigint, 8, 'cabling the new hosts')", cart, C["Cable DAC 3m"])
        q("SELECT put_away(%s::bigint, %s::bigint, %s::bigint, 4)", cart, C["Cable DAC 3m"],
          bin_for(colo, "Cable DAC 3m"))
        q("SELECT close_cart(%s::bigint)", cart)

CART = {}
for colo, (letter, tech, hosts) in SITES.items():   # each technician keeps a cart for parts that come out
    actor(tech)
    CART[tech] = one("SELECT open_cart()")

with weeks_ago(4):
    actor("tina")
    q("SELECT swap_asset(%s::bigint, %s::bigint, %s::bigint, NULL, 'faulty')", aid("WD-ST-A1-2"), aid("WD-SP-A1"), CART["tina"])
    q("SELECT pick_to_cart(%s::bigint, %s::bigint, 2)", CART["tina"], bin_for("Colo A cage 1", "Cable DAC 3m"))
    q("SELECT use_from_cart(%s::bigint, %s::bigint, 2, 'replaced damaged cables')", CART["tina"], C["Cable DAC 3m"])
    actor("bob")
    q("SELECT swap_asset(%s::bigint, %s::bigint, %s::bigint, NULL, 'faulty')", aid("DM-CP-B1-3"), aid("DM-SP-B1"), CART["bob"])

with weeks_ago(3):
    actor("tina")   # the first Seagate in a storage server: a review
    q("SELECT swap_asset(%s::bigint, %s::bigint, %s::bigint, NULL, 'faulty')", aid("WD-ST-A2-1"), aid("SG-SP-A1"), CART["tina"])
    actor("olga")
    decide("ST-A2", "accept_model", "Same capacity and interface; validated in ST-A2")
    actor("bob")    # a second network card: a different platform
    q("SELECT install_asset(%s::bigint, %s::bigint, 'PCIe 2')", aid("NIC-SP-B1"), aid("ST-B1"))
    actor("olga")
    decide("ST-B1", "base_model", "Second uplink for the replication network", new_base="storage gen1 dual NIC")

with weeks_ago(2):
    actor("bob")    # Seagate again: now a repair, no review
    q("SELECT swap_asset(%s::bigint, %s::bigint, %s::bigint, NULL, 'faulty')", aid("WD-ST-B2-4"), aid("SG-SP-B1"), CART["bob"])
    actor("erin")   # the engineer confirms the dual-card base model: that change is now approved
    q("SELECT confirm_step(%s::bigint, %s::bigint, 'A supported build')", BASE["storage gen1"],
      one("SELECT id FROM base_models WHERE name = 'storage gen1 dual NIC'"))
    actor("bob")    # so the same change on another host needs no review: it moves across by itself
    q("SELECT install_asset(%s::bigint, %s::bigint, 'PCIe 2')", aid("NIC-SP-B2"), aid("ST-B2"))
    actor("carl")   # a GPU taken out of a compute server
    q("SELECT asset_to_cart(%s::bigint, %s::bigint)", aid("GPU-CP-C1"), CART["carl"])
    actor("olga")
    decide("CP-C1", "reject", "This platform needs its GPU", link="https://tickets.example/DCOPS-311")

with weeks_ago(1):
    actor("carl")   # the GPU goes back, which closes the replacement request
    q("SELECT install_asset(%s::bigint, %s::bigint, 'PCIe 1')", aid("GPU-CP-C1"), aid("CP-C1"))
    q("SELECT swap_asset(%s::bigint, %s::bigint, %s::bigint, NULL, 'faulty')", aid("WD-ST-C1-3"), aid("TS-SP-C1"), CART["carl"])
    actor("wendy")
    for n in range(5, 9):
        receive("HDD 18TB", f"WD-WH-{n}", "WD", "WUH721818")
    actor("tina")   # a failed drive is wiped and goes back to the vendor
    q("SELECT sanitize_asset(%s::bigint, 'purge')", aid("WD-ST-A1-2"))
    q("SELECT send_asset_out(%s::bigint, %s::bigint, 'RMA-1001')", aid("WD-ST-A1-2"), VENDOR)

with weeks_ago(0):
    actor("tina")   # a network card pulled, not yet decided
    q("SELECT asset_to_cart(%s::bigint, %s::bigint)", aid("NIC-ST-A1"), CART["tina"])

q("SELECT refresh_drift_flows()")
print("Done.", one("SELECT count(*) FROM assets"), "assets,", one("SELECT count(*) FROM movements"), "log entries,",
      one("SELECT count(*) FROM host_reviews"), "reviews,", one("SELECT count(DISTINCT taken_on) FROM snapshots"), "snapshot days")
