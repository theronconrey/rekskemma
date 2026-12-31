#!/usr/bin/env python3
"""Load an existing fleet from the intake format in docs/fleet-load/guide.md.

    fleet_load.py check DIR              read the files and report; writes nothing
    fleet_load.py load DIR --as NAME     check, then load into an empty database

The files are checked as a whole first. If any row is refused, nothing is
loaded. A load goes through the same database rules as every other change and
is one step: it either finishes or leaves nothing behind.
"""
import argparse
import csv
import os
import sys
from collections import Counter, defaultdict

SEP = " / "
LOCATION_KINDS = ["room", "row", "section", "shelf", "rack_position"]
RANK = {"room": 0, "row": 1, "section": 2, "shelf": 3, "rack_position": 3}
MODEL_KINDS = ["rack", "host", "part", "loose"]
CONDITIONS = ["new", "used", "tested", "faulty"]
FILES = {
    "locations.csv": ["kind", "path", "wipe_required"],
    "models.csv": ["model", "kind", "manufacturer", "part_number", "part_class", "data_bearing",
                   "rack_units", "height_units"],
    "assets.csv": ["ref", "tag", "model", "serial", "vendor", "vendor_model", "condition", "owner",
                   "at", "inside", "slot", "start_unit", "shelf", "bin"],
    "stock.csv": ["model", "shelf", "bin", "quantity"],
}
INTAKE = "Fleet load intake"


class Fleet:
    """The four files, read and checked."""

    def __init__(self, folder):
        self.folder = folder
        self.refused = []          # (file, line, reason)
        self.warnings = []
        self.rows = {name: self.read(name, columns) for name, columns in FILES.items()}
        if not any(r[0] is None for r in self.refused):
            self.check_locations()
            self.check_models()
            self.check_assets()
            self.check_stock()
            self.work_out_base_models()

    # -- reading ------------------------------------------------------------

    def refuse(self, name, line, reason):
        self.refused.append((name, line, reason))

    def read(self, name, columns):
        path = os.path.join(self.folder, name)
        if not os.path.exists(path):
            self.refuse(None, None, f"{name} is missing")
            return []
        with open(path, newline="", encoding="utf-8-sig") as handle:
            reader = csv.reader(handle)
            header = [h.strip() for h in next(reader, [])]
            if header != columns:
                self.refuse(None, None, f"{name}: the header must be exactly {','.join(columns)}")
                return []
            out = []
            for number, values in enumerate(reader, start=2):
                if not any(v.strip() for v in values):
                    continue
                if len(values) != len(columns):
                    self.refuse(name, number, f"has {len(values)} fields; {len(columns)} are needed")
                    continue
                row = {c: v.strip() for c, v in zip(columns, values)}
                row["_line"] = number
                out.append(row)
            return out

    @staticmethod
    def yes_no(text, default=None):
        text = text.lower()
        if text == "":
            return default
        if text in ("yes", "no"):
            return text == "yes"
        raise ValueError(f"\u201c{text}\u201d is not yes or no")

    @staticmethod
    def whole(text, what):
        if not text.isdigit() or int(text) < 1:
            raise ValueError(f"{what} must be a whole number above zero, not \u201c{text}\u201d")
        return int(text)

    # -- checks -------------------------------------------------------------

    def check_locations(self):
        name, self.places = "locations.csv", {}
        for r in self.rows[name]:
            line, kind, path = r["_line"], r["kind"], r["path"]
            parts = [p.strip() for p in path.split(SEP.strip())]
            path = SEP.join(parts)
            if kind not in LOCATION_KINDS:
                self.refuse(name, line, f"kind \u201c{kind}\u201d is not one of {', '.join(LOCATION_KINDS)}")
            elif not path or any(not p for p in parts):
                self.refuse(name, line, "the path is empty or has an empty part")
            elif path.lower() in {p.lower() for p in self.places}:
                self.refuse(name, line, f"\u201c{path}\u201d appears twice")
            elif parts[0] == INTAKE:
                self.refuse(name, line, f"\u201c{INTAKE}\u201d is a name the loader keeps for itself")
            else:
                try:
                    wipe = self.yes_no(r["wipe_required"], True)
                except ValueError as exc:
                    self.refuse(name, line, f"wipe_required: {exc}")
                    continue
                if kind != "room" and r["wipe_required"]:
                    self.refuse(name, line, "wipe_required is set per room; leave it empty here")
                    continue
                self.places[path] = {"kind": kind, "name": parts[-1], "parent": SEP.join(parts[:-1]) or None,
                                     "wipe": wipe, "line": line}
        for path, place in list(self.places.items()):
            parent = self.places.get(place["parent"]) if place["parent"] else None
            if place["kind"] == "room" and place["parent"]:
                problem = "a room is the top of a path; it cannot sit inside another place"
            elif place["kind"] != "room" and not place["parent"]:
                problem = f"a {place['kind']} must sit inside a room"
            elif place["parent"] and parent is None:
                problem = f"\u201c{place['parent']}\u201d is not in this file"
            elif place["kind"] == "rack_position" and parent["kind"] != "row":
                problem = "a rack position must sit directly in a row"
            elif parent and (parent["kind"] == "rack_position" or RANK[parent["kind"]] >= RANK[place["kind"]]):
                problem = f"a {place['kind']} cannot sit inside a {parent['kind']}"
            else:
                continue
            self.refuse(name, place["line"], problem)
            place["bad"] = True
        # a place under a refused place cannot be made either
        changed = True
        while changed:
            changed = False
            for place in self.places.values():
                parent = self.places.get(place["parent"]) if place["parent"] else None
                if not place.get("bad") and parent is not None and parent.get("bad"):
                    place["bad"] = changed = True
        self.places = {p: v for p, v in self.places.items() if not v.get("bad")}

    def place_of(self, text, kind, name, line, what):
        path = SEP.join(p.strip() for p in text.split(SEP.strip()))
        match = next((p for p in self.places if p.lower() == path.lower()), None)
        if match is None:
            self.refuse(name, line, f"{what} \u201c{text}\u201d is not in locations.csv")
        elif self.places[match]["kind"] != kind:
            self.refuse(name, line, f"{what} \u201c{text}\u201d is a {self.places[match]['kind']}, not a {kind.replace('_', ' ')}")
        else:
            return match
        return None

    def check_models(self):
        name, self.models = "models.csv", {}
        for r in self.rows[name]:
            line, kind = r["_line"], r["kind"]
            try:
                if not r["model"]:
                    raise ValueError("model is empty")
                if r["model"].lower() in self.models:
                    raise ValueError(f"model \u201c{r['model']}\u201d appears twice")
                if kind not in MODEL_KINDS:
                    raise ValueError(f"kind \u201c{kind}\u201d is not one of {', '.join(MODEL_KINDS)}")
                model = {"name": r["model"], "kind": kind, "manufacturer": r["manufacturer"] or None,
                         "part_number": r["part_number"] or None, "line": line, "used": 0,
                         "data_bearing": self.yes_no(r["data_bearing"], False),
                         "rack_units": self.whole(r["rack_units"], "rack_units") if r["rack_units"] else None,
                         "height_units": self.whole(r["height_units"], "height_units") if r["height_units"] else None,
                         "part_class": None}
                if kind == "rack" and not model["rack_units"]:
                    raise ValueError("a rack needs rack_units")
                if kind != "rack" and model["rack_units"]:
                    raise ValueError("rack_units is for racks only")
                if kind not in ("host", "part") and model["height_units"]:
                    raise ValueError("height_units is for hosts and parts only")
                if kind != "part" and (r["part_class"] or model["data_bearing"]):
                    raise ValueError("part_class and data_bearing are for parts only")
                if kind == "part":
                    model["part_class"] = r["part_class"] or r["model"]
                    model["own_class"] = not r["part_class"]
            except ValueError as exc:
                self.refuse(name, line, str(exc))
                continue
            self.models[r["model"].lower()] = model
        shared = defaultdict(list)
        for model in self.models.values():
            if model["kind"] == "part" and not model.get("own_class"):
                shared[model["part_class"].lower()].append(model)
        self.shared_classes = {members[0]["part_class"]: [m["name"] for m in members]
                               for members in shared.values() if len(members) > 1}

    def check_assets(self):
        name, self.assets = "assets.csv", {}
        refs, tags, serials, positions, slots = {}, {}, {}, {}, {}
        for r in self.rows[name]:
            line = r["_line"]
            try:
                if not r["ref"]:
                    raise ValueError("ref is empty")
                if r["ref"] in refs:
                    raise ValueError(f"ref \u201c{r['ref']}\u201d is also on line {refs[r['ref']]}")
                model = self.models.get(r["model"].lower())
                if model is None:
                    raise ValueError(f"model \u201c{r['model']}\u201d is not in models.csv")
                if model["kind"] == "loose":
                    raise ValueError(f"\u201c{r['model']}\u201d is loose stock; it belongs in stock.csv")
                tag, serial = r["tag"].upper(), r["serial"].upper()
                if tag and tag in tags:
                    raise ValueError(f"tag \u201c{r['tag']}\u201d is also on line {tags[tag]}")
                if serial and (model["name"], serial) in serials:
                    raise ValueError(f"serial \u201c{r['serial']}\u201d of this model is also on line "
                                     f"{serials[(model['name'], serial)]}")
                condition = r["condition"].lower() or "used"
                if condition not in CONDITIONS:
                    raise ValueError(f"condition \u201c{r['condition']}\u201d is not one of {', '.join(CONDITIONS)}")
                if sum(bool(r[k]) for k in ("at", "inside", "shelf")) != 1:
                    raise ValueError("give exactly one of at, inside or shelf")
                if bool(r["vendor"]) != bool(r["vendor_model"]):
                    raise ValueError("vendor and vendor_model go together")
                asset = {"ref": r["ref"], "tag": tag or None, "serial": serial or None, "model": model,
                         "condition": condition, "owner": r["owner"] or None, "vendor": r["vendor"] or None,
                         "vendor_model": r["vendor_model"] or None, "slot": r["slot"] or None, "line": line,
                         "at": None, "inside": r["inside"] or None, "shelf": None, "bin": r["bin"] or None,
                         "unit": self.whole(r["start_unit"], "start_unit") if r["start_unit"] else None}
                if r["at"]:
                    if model["kind"] != "rack":
                        raise ValueError("only a rack stands at a rack position; use inside or shelf")
                    asset["at"] = self.place_of(r["at"], "rack_position", name, line, "rack position")
                    if asset["at"] is None:
                        continue
                    if asset["at"] in positions:
                        raise ValueError(f"rack position \u201c{r['at']}\u201d already holds the rack on line "
                                         f"{positions[asset['at']]}")
                if r["shelf"]:
                    asset["shelf"] = self.place_of(r["shelf"], "shelf", name, line, "shelf")
                    if asset["shelf"] is None:
                        continue
                if model["kind"] == "rack" and r["inside"]:
                    raise ValueError("a rack stands at a rack position or sits on a shelf, not inside something")
                if (asset["slot"] or asset["unit"]) and not r["inside"]:
                    raise ValueError("slot and start_unit only apply with inside")
                if asset["bin"] and not r["shelf"]:
                    raise ValueError("bin only applies with shelf")
            except ValueError as exc:
                self.refuse(name, line, str(exc))
                continue
            refs[r["ref"]] = line
            if tag:
                tags[tag] = line
            if serial:
                serials[(model["name"], serial)] = line
            if asset["at"]:
                positions[asset["at"]] = line
            model["used"] += 1
            self.assets[r["ref"]] = asset
        # what each thing is inside: must exist, and must not loop
        bad = set()
        for ref, asset in self.assets.items():
            if not asset["inside"]:
                continue
            parent = self.assets.get(asset["inside"])
            if parent is None:
                self.refuse(name, asset["line"], f"inside \u201c{asset['inside']}\u201d is not a ref in this file, "
                                                 "or its row was refused")
                bad.add(ref)
                continue
            seen, up = {ref}, parent
            while up is not None and up["ref"] not in seen:
                seen.add(up["ref"])
                up = self.assets.get(up["inside"]) if up["inside"] else None
            if up is not None:
                self.refuse(name, asset["line"], "is inside itself, through " + " > ".join(sorted(seen)))
                bad.add(ref)
                continue
            if parent["model"]["kind"] == "rack":
                height, cap = asset["model"]["height_units"], parent["model"]["rack_units"]
                if height and not asset["unit"]:
                    self.refuse(name, asset["line"], f"is {height} units high; give its start_unit")
                    bad.add(ref)
                    continue
                if height and asset["unit"] + height - 1 > cap:
                    self.refuse(name, asset["line"], f"units {asset['unit']} to {asset['unit'] + height - 1} "
                                                     f"do not fit in a {cap} unit rack")
                    bad.add(ref)
                    continue
                if asset["unit"] and not height:
                    self.refuse(name, asset["line"], "start_unit is given but its model has no height_units")
                    bad.add(ref)
                    continue
                if height:
                    asset["slot"] = asset["slot"] or f"U{asset['unit']}"
                    for other in self.assets.values():
                        if (other is not asset and other["inside"] == asset["inside"] and other["unit"]
                                and other["ref"] not in bad and other["line"] < asset["line"]
                                and other["unit"] <= asset["unit"] + height - 1
                                and other["unit"] + other["model"]["height_units"] - 1 >= asset["unit"]):
                            self.refuse(name, asset["line"], f"overlaps the item on line {other['line']} in the rack")
                            bad.add(ref)
                            break
                    if ref in bad:
                        continue
            elif asset["unit"]:
                self.refuse(name, asset["line"], "start_unit only applies to something going into a rack")
                bad.add(ref)
                continue
            if asset["slot"]:
                key = (asset["inside"], asset["slot"].lower())
                if key in slots:
                    self.refuse(name, asset["line"], f"slot \u201c{asset['slot']}\u201d is also used on line {slots[key]}")
                    bad.add(ref)
                    continue
                slots[key] = asset["line"]
        # anything inside a refused item cannot be loaded either
        changed = True
        while changed:
            changed = False
            for ref, asset in self.assets.items():
                if ref not in bad and asset["inside"] in bad:
                    self.refuse(name, asset["line"], f"is inside \u201c{asset['inside']}\u201d, whose row was refused")
                    bad.add(ref)
                    changed = True
        for ref in bad:
            self.assets[ref]["model"]["used"] -= 1
            del self.assets[ref]

    def check_stock(self):
        name, self.stock, held = "stock.csv", [], {}
        for asset in self.assets.values():
            if asset["shelf"] and asset["bin"]:
                held.setdefault((asset["shelf"], asset["bin"].lower()), (asset["model"]["name"], "assets.csv", asset["line"]))
        for asset in self.assets.values():
            if asset["shelf"] and asset["bin"]:
                first = held[(asset["shelf"], asset["bin"].lower())]
                if first[0] != asset["model"]["name"]:
                    self.refuse("assets.csv", asset["line"], f"bin \u201c{asset['bin']}\u201d on that shelf already holds "
                                                             f"{first[0]} ({first[1]} line {first[2]}); a bin holds one model")
        for r in self.rows[name]:
            line = r["_line"]
            try:
                model = self.models.get(r["model"].lower())
                if model is None:
                    raise ValueError(f"model \u201c{r['model']}\u201d is not in models.csv")
                if model["kind"] != "loose":
                    raise ValueError(f"\u201c{r['model']}\u201d is serialized; each one belongs in assets.csv")
                quantity = self.whole(r["quantity"], "quantity")
                shelf = self.place_of(r["shelf"], "shelf", name, line, "shelf")
                if shelf is None:
                    continue
                key = (shelf, (r["bin"] or "\0" + model["name"]).lower())
                if key in held and held[key][0] != model["name"]:
                    raise ValueError(f"bin \u201c{r['bin']}\u201d on that shelf already holds {held[key][0]} "
                                     f"({held[key][1]} line {held[key][2]}); a bin holds one model")
                if key in held and held[key][1] == name:
                    raise ValueError(f"the same bin is counted on line {held[key][2]}; give one line per bin")
                held[key] = (model["name"], name, line)
            except ValueError as exc:
                self.refuse(name, line, str(exc))
                continue
            model["used"] += 1
            self.stock.append({"model": model, "shelf": shelf, "bin": r["bin"] or None, "quantity": quantity})
        for model in self.models.values():
            if not model["used"]:
                self.warnings.append(f"models.csv line {model['line']}: \u201c{model['name']}\u201d is not used by any row")

    def work_out_base_models(self):
        """Each distinct set of direct contents of a host model becomes one base model."""
        contents = defaultdict(list)
        for asset in self.assets.values():
            if asset["inside"] and asset["model"]["kind"] == "part":
                contents[asset["inside"]].append(asset)
        groups = defaultdict(list)
        for ref, asset in self.assets.items():
            if asset["model"]["kind"] != "host":
                continue
            counts = Counter(part["model"]["part_class"] for part in contents[ref])
            groups[(asset["model"]["name"], tuple(sorted(counts.items(), key=lambda kv: kv[0].lower())))].append(ref)
        self.base_models, numbering = [], Counter()
        for (model, counts), refs in sorted(groups.items(), key=lambda kv: (kv[0][0].lower(), -len(kv[1]), kv[0][1])):
            numbering[model] += 1
            accepted = {(part["model"]["part_class"], part["model"]["name"], part["vendor"], part["vendor_model"])
                        for ref in refs for part in contents[ref]}
            self.base_models.append({"model": model, "name": f"As found {numbering[model]:02d}", "counts": counts,
                                     "hosts": refs, "accepted": sorted(accepted, key=lambda a: tuple(x or "" for x in a))})
        empty = sum(len(b["hosts"]) for b in self.base_models if not b["counts"])
        if empty:
            self.warnings.append(f"{empty} host(s) are listed with no parts; their base model expects nothing")
        missing = sum(1 for a in self.assets.values() if not a["serial"] and a["model"]["kind"] != "rack")
        if missing:
            self.warnings.append(f"{missing} host(s) or part(s) have no serial")
        untagged = sum(1 for a in self.assets.values() if not a["tag"])
        if untagged:
            self.warnings.append(f"{untagged} item(s) carry no tag and will be given one")

    # -- report -------------------------------------------------------------

    def report(self):
        out = []
        kinds = Counter(a["model"]["kind"] for a in getattr(self, "assets", {}).values())
        if getattr(self, "assets", None) is not None:
            out.append("Would create")
            out.append(f"  {len(self.places)} places: " + ", ".join(
                f"{n} {k.replace('_', ' ')}{'s' if n != 1 else ''}"
                for k, n in Counter(p['kind'] for p in self.places.values()).items()))
            used = [m for m in self.models.values() if m["used"]]
            out.append(f"  {len(used)} models and {len({m['part_class'].lower() for m in used if m['part_class']})} part classes")
            out.append(f"  {kinds['rack']} racks, {kinds['host']} hosts and {kinds['part']} parts, "
                       f"{sum(1 for a in self.assets.values() if a['tag'])} of them with their own tag")
            out.append(f"  {len(self.stock)} bins of loose stock holding {sum(s['quantity'] for s in self.stock)} items")
            out.append("")
            out.append(f"Base models found: {len(self.base_models)}")
            for base in self.base_models:
                what = ", ".join(f"{n} x {c}" for c, n in base["counts"]) or "nothing"
                out.append(f"  {base['model']}, {base['name']}: {len(base['hosts'])} host(s) holding {what}")
            if self.shared_classes:
                out.append("")
                out.append("Part classes shared by more than one model (each is a claim that one can stand in for another)")
                for cls, members in self.shared_classes.items():
                    out.append(f"  {cls}: {', '.join(members)}")
        if self.warnings:
            out.append("")
            out.append("Worth a look")
            out.extend(f"  {w}" for w in self.warnings)
        out.append("")
        if self.refused:
            out.append(f"Refused: {len(self.refused)}. Nothing can be loaded until these are fixed.")
            for name, line, reason in sorted(self.refused, key=lambda r: (r[0] or "", r[1] or 0)):
                out.append(f"  {name} line {line}: {reason}" if name else f"  {reason}")
        else:
            out.append("Refused: 0. These files can be loaded.")
        return "\n".join(out)


def load(fleet, conn, actor):
    """Write a checked fleet to an empty database. The caller owns the transaction."""
    def one(sql, *params):
        return conn.execute(sql, params).fetchone()[0]

    if not conn.execute("SELECT 1 FROM accounts WHERE name = %s AND active", (actor,)).fetchone():
        raise ValueError(f"\u201c{actor}\u201d is not an active account; the load is recorded against one")
    for table in ("locations", "commodities", "assets", "bins"):
        if one(f"SELECT count(*) FROM {table}"):
            raise ValueError(f"this database already has records in {table}; a fleet is loaded into an empty one")
    conn.execute("SELECT set_config('app.actor', %s, true)", (actor,))

    places = {}
    for path, place in sorted(fleet.places.items(), key=lambda kv: kv[0].count(SEP)):
        places[path] = one("""INSERT INTO locations (kind, name, parent_id, wipe_required)
                              VALUES (%s, %s, %s, %s) RETURNING id""",
                           place["kind"], place["name"], places.get(place["parent"]),
                           place["wipe"] if place["kind"] == "room" else True)
    models, classes = {}, {}
    for model in fleet.models.values():
        if not model["used"]:
            continue
        loose = model["kind"] == "loose"
        models[model["name"]] = one(
            """INSERT INTO commodities (name, tracking, manufacturer, part_number, data_bearing,
                                        enclosure_units, height_units)
               VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id""",
            model["name"], "quantity" if loose else "serialized", model["manufacturer"], model["part_number"],
            bool(model["data_bearing"]), model["rack_units"], model["height_units"])
        if model["part_class"]:
            key = model["part_class"].lower()
            if key not in classes:
                classes[key] = one("INSERT INTO part_classes (name) VALUES (%s) RETURNING id", model["part_class"])
            conn.execute("INSERT INTO part_class_members (part_class_id, commodity_id) VALUES (%s, %s)",
                         (classes[key], models[model["name"]]))

    # Everything is received before it is placed, as it would be at a dock. Items
    # that are installed pass through one intake bin, which is retired afterwards.
    room = one("INSERT INTO locations (kind, name, wipe_required) VALUES ('room', %s, false) RETURNING id", INTAKE)
    shelf = one("INSERT INTO locations (kind, name, parent_id) VALUES ('shelf', 'Intake', %s) RETURNING id", room)
    intake = one("INSERT INTO bins (location_id) VALUES (%s) RETURNING id", shelf)
    bins = {}

    def bin_for(shelf_path, label, model_name):
        key = (shelf_path, (label or "\0" + model_name).lower())
        if key not in bins:
            bins[key] = one("INSERT INTO bins (location_id, position) VALUES (%s, %s) RETURNING id",
                            places[shelf_path], label)
        return bins[key]

    ids = {}
    def depth(asset):
        n = 0
        while asset["inside"]:
            asset, n = fleet.assets[asset["inside"]], n + 1
        return n

    for asset in sorted(fleet.assets.values(), key=lambda a: (depth(a), a["line"])):
        try:
            model = asset["model"]["name"]
            target = bin_for(asset["shelf"], asset["bin"], model) if asset["shelf"] else intake
            first = "used" if asset["condition"] == "faulty" and not asset["shelf"] else asset["condition"]
            new = ids[asset["ref"]] = one(
                "SELECT receive_asset(%s::bigint, %s::text, %s::bigint, %s::text, %s::text, %s::text, %s::text, %s::text)",
                models[model], asset["serial"], target, first, asset["owner"], asset["vendor"],
                asset["vendor_model"], asset["tag"])
            if asset["at"]:
                conn.execute("SELECT install_asset(%s::bigint, NULL, NULL, %s::bigint, NULL)", (new, places[asset["at"]]))
            elif asset["inside"]:
                conn.execute("SELECT install_asset(%s::bigint, %s::bigint, %s::text, NULL, %s::int)",
                             (new, ids[asset["inside"]], asset["slot"], asset["unit"]))
            if first != asset["condition"]:
                conn.execute("SELECT set_asset_condition(%s::bigint, 'faulty', 'as found at the fleet load')", (new,))
        except Exception as exc:
            raise ValueError(f"assets.csv line {asset['line']}: the database refused it: "
                             f"{str(exc).splitlines()[0]}") from exc
    for line in fleet.stock:
        target = bin_for(line["shelf"], line["bin"], line["model"]["name"])
        conn.execute("UPDATE bins SET commodity_id = %s, quantity = quantity + %s WHERE id = %s",
                     (models[line["model"]["name"]], line["quantity"], target))

    for base in fleet.base_models:
        base_id = one("INSERT INTO base_models (commodity_id, name) VALUES (%s, %s) RETURNING id",
                      models[base["model"]], base["name"])
        for part_class, count in base["counts"]:
            conn.execute("""INSERT INTO base_model_requirements (base_model_id, part_class_id, expected_count, note)
                            VALUES (%s, %s, %s, 'as found at the fleet load')""",
                         (base_id, classes[part_class.lower()], count))
        for part_class, model, vendor, vendor_model in base["accepted"]:
            conn.execute("SELECT accept_model(%s::bigint, %s::bigint, %s::bigint, %s::text, %s::text)",
                         (base_id, classes[part_class.lower()], models[model], vendor, vendor_model))
        for ref in base["hosts"]:
            conn.execute("SELECT set_host_base(%s::bigint, %s::bigint)", (ids[ref], base_id))

    conn.execute("UPDATE bins SET retired_at = now() WHERE id = %s", (intake,))
    conn.execute("UPDATE locations SET retired_at = now() WHERE id = %s", (shelf,))
    conn.execute("UPDATE locations SET retired_at = now() WHERE id = %s", (room,))
    reviews = one("SELECT count(*) FROM host_reviews WHERE state = 'open'")
    if reviews:
        raise ValueError(f"{reviews} host(s) did not match the base model worked out for them; nothing was loaded")
    return {"places": len(places), "models": len(models), "assets": len(ids), "base_models": len(fleet.base_models)}


def main(argv=None):
    parser = argparse.ArgumentParser(description="Load an existing fleet into rekskemma.")
    parser.add_argument("action", choices=["check", "load"])
    parser.add_argument("folder", help="the folder holding locations.csv, models.csv, assets.csv and stock.csv")
    parser.add_argument("--as", dest="actor", help="the account the load is recorded against (needed to load)")
    args = parser.parse_args(argv)
    if not os.path.isdir(args.folder):
        print(f"{args.folder} is not a folder.")
        return 2
    fleet = Fleet(args.folder)
    print(fleet.report())
    if fleet.refused:
        return 1
    if args.action == "check":
        return 0
    if not args.actor:
        print("\nTo load, say whose account it is recorded against: --as NAME")
        return 2
    import psycopg
    dsn = os.environ.get("INVENTORY_DSN")
    if not dsn:
        print("\nINVENTORY_DSN is not set, so there is no database to load into.")
        return 2
    try:
        with psycopg.connect(dsn) as conn:      # one transaction: all of it, or none
            done = load(fleet, conn, args.actor.strip().lower())
    except (ValueError, psycopg.Error) as exc:
        print(f"\nNothing was loaded. {str(exc).splitlines()[0]}")
        return 1
    print(f"\nLoaded: {done['places']} places, {done['models']} models, {done['assets']} racks, hosts and parts, "
          f"and {done['base_models']} base models, recorded against {args.actor.strip().lower()}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
