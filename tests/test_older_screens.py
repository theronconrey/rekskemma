"""The older screens: a bin, a cart, an asset and a work order, each in one shape.

Each part below is one page of docs/plans/older-screens.md, checked against
"What done looks like", lines 1 to 5. (Line 6 is checked in a browser.)
Run on a fresh database:

    ./pg.sh start && python3 test_older_screens.py

The helpers at the top are shared. Each page has its own part under a marked
heading; add a page's part below the ones already here, above the last two lines.
"""
import os, re, sys
from html.parser import HTMLParser
HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["INVENTORY_DSN"] = "host=/tmp/pgtest port=54329 dbname=postgres user=postgres"
os.environ["INVENTORY_SECRET_KEY"] = "test"
os.environ.pop("INVENTORY_TICKETS_URL", None)
sys.path.insert(0, os.path.join(HERE, "..", "app"))
import app as inv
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

def browser(user, view):
    """Someone signed in, in the "warehouse" or the "technician" view."""
    c = inv.app.test_client()
    with c.session_transaction() as s:
        s["user"] = user; s["csrf"] = "t"; s["role"] = view
    return c
page = lambda c, url: c.get(url).get_data(as_text=True)
def post(c, url, back="/", **form):
    form["csrf"] = "t"
    r = c.post(url, data=form, follow_redirects=True, headers={"Referer": "http://localhost" + back})
    h = r.get_data(as_text=True)
    return h, " ".join(re.sub(r"<[^>]+>", "", f).strip() for f in re.findall(r'<p class="flash[^"]*"[^>]*>(.*?)</p>', h, re.S))


# --- Reading a page's shape ---------------------------------------------------------------------------
# Only what is inside <main> counts: the frame around it (search, the filter bar, sign out) is not the page's.

class Shape(HTMLParser):
    """What a page is made of, in the order it comes.

    forms     one per form: address, the names of its fields, the heading of the card it is in,
              whether that card is the next step, the folds it is inside (the words on each fold's
              line, outermost first; none when it is open), and whether it is in a table
    buttons   one per button: its classes, its words, and whether it is inside a fold
    headings  the second-level headings
    order     ("heading", words), ("step", ""), ("form", address), ("notice", words), ("table", "")
    A <details> written already open is not a fold.
    """
    def __init__(self, html):
        super().__init__()
        self.forms, self.buttons, self.headings, self.order = [], [], [], []
        self.folds, self.sections, self.tables, self.form = [], [], 0, None
        self.text = None            # (what, pieces) while reading a heading, a fold's line, a notice or a button
        start = html.index("<main")
        self.feed(html[start:html.index("</main>", start)])

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        classes = (a.get("class") or "").split()
        if tag == "section":
            self.sections.append({"heading": None, "step": "step" in classes, "classes": classes})
            if "step" in classes: self.order.append(("step", ""))
        elif tag == "details":
            self.folds.append({"open": "open" in a, "line": ""})
        elif tag == "table":
            self.tables += 1
            if self.tables == 1: self.order.append(("table", ""))
        elif tag == "form":
            here = self.sections[-1] if self.sections else {"heading": None, "step": False}
            self.form = {"action": a.get("action", ""), "method": (a.get("method") or "get").lower(), "fields": [],
                         "heading": here["heading"], "step": here["step"], "table": self.tables > 0,
                         "folds": [f["line"] for f in self.folds if not f["open"]]}
            self.forms.append(self.form); self.order.append(("form", self.form["action"]))
        elif tag in ("input", "select", "textarea", "button"):
            if a.get("name") and self.form is not None and a["name"] not in self.form["fields"]:
                self.form["fields"].append(a["name"])
            if tag == "button":
                self.buttons.append({"classes": classes, "words": "", "fold": any(not f["open"] for f in self.folds),
                                     "form": self.form["action"] if self.form else None})
                self.text = ("button", [])
        if tag in ("h2", "summary") or (tag == "p" and "notice" in classes):
            self.text = ("notice" if tag == "p" else tag, [])

    def handle_data(self, data):
        if self.text: self.text[1].append(data)

    def handle_endtag(self, tag):
        if self.text and tag in ("h2", "summary", "p", "button"):
            what, words = self.text[0], " ".join("".join(self.text[1]).split())
            if (what, tag) in (("h2", "h2"), ("summary", "summary"), ("notice", "p"), ("button", "button")):
                self.text = None
                if what == "h2":
                    self.headings.append(words); self.order.append(("heading", words))
                    if self.sections: self.sections[-1]["heading"] = words
                elif what == "summary" and self.folds: self.folds[-1]["line"] = words
                elif what == "notice": self.order.append(("notice", words))
                elif what == "button": self.buttons[-1]["words"] = words
        if tag == "section" and self.sections: self.sections.pop()
        elif tag == "details" and self.folds: self.folds.pop()
        elif tag == "table": self.tables -= 1
        elif tag == "form": self.form = None

    # What the plan's lines ask of any of the four pages.
    def open_forms(self):
        """Forms that are not inside a fold and are not a contents table's row controls."""
        return [f for f in self.forms if not f["folds"] and not f["table"]]
    def step(self):
        """The heading of the next step, or None. More than one is returned as a list, which is wrong."""
        found = [f["heading"] for f in self.forms if f["step"]]
        return found[0] if len(found) == 1 else (found or None)
    def primary_outside_folds(self):
        """Buttons outside a fold that are neither secondary nor danger nor a text link."""
        return [b for b in self.buttons if not b["fold"] and not set(b["classes"]) & {"secondary", "danger", "link"}]
    def offered(self):
        """Every form on the page as (address, field names), sorted."""
        return sorted((f["action"], tuple(sorted(f["fields"]))) for f in self.forms)
    def where(self, what, words=None):
        """The place in the page's order of the first thing of this kind, or None."""
        for i, (kind, text) in enumerate(self.order):
            if kind == what and (words is None or text == words): return i
        return None


def shaped(name, s, step, before, read_only=False):
    """One page in one state, for one person, against lines 1 to 5 of "What done looks like".

    step       the heading of the next step this state should show, or None
    before     the forms this person could reach on the page before it was reshaped: (address, fields)
    read_only  this person is not allowed any change here
    Returns nothing; prints one line per check.
    """
    open_forms, primary = s.open_forms(), s.primary_outside_folds()
    if step:        # 1
        check(f"{name}: the next step is {step}, open, with the only primary button outside a fold",
              s.step() == step and len(open_forms) == 1 and open_forms[0]["step"]
              and len(primary) == 1 and primary[0]["form"] == open_forms[0]["action"],
              (s.step(), open_forms, primary))
        check(f"{name}: the step is above every other change, the table and the history",
              s.where("step") is not None and all(s.where("step") < i for i, (kind, text) in enumerate(s.order)
                                                  if kind in ("form", "table") or (kind == "heading" and text != step)), s.order)
    else:
        check(f"{name}: there is no next step, and no primary button outside a fold",
              s.step() is None and not open_forms and not primary, (s.step(), open_forms, primary))
    folded = [f for f in s.forms if f not in open_forms]        # 2
    check(f"{name}: at most one form is open, and every other is in a fold under Other changes",
          len(open_forms) <= 1 and all(f["heading"] == "Other changes" and len(f["folds"]) == 1 and f["folds"][0] for f in folded)
          and s.headings.count("Other changes") == (1 if folded else 0)
          and all(b["fold"] and set(b["classes"]) & {"secondary", "danger"} for b in s.buttons if b["form"] in [f["action"] for f in folded]),
          (open_forms, folded, s.headings))
    check(f"{name}: every form reached before is still here, same address, same fields",        # 3
          s.offered() == sorted((a, tuple(sorted(f))) for a, f in before), (s.offered(), sorted(before)))
    if read_only:       # 4
        check(f"{name}: someone not allowed sees Read only where the step would be, and no forms",
              not s.forms and not s.buttons and s.where("notice") is not None and s.order[s.where("notice")][1].startswith("Read only.")
              and all(s.where("notice") < i for i, (kind, _) in enumerate(s.order) if kind in ("table", "heading")), s.order)
    check(f"{name}: at most four second-level headings", len(s.headings) <= 4, s.headings)        # 5


# --- People: who may do what, and where ----------------------------------------------------------------
# ada and lars are field logistics, tina is a technician, nobody is in no group. Nothing else differs.
accounts.ensure("ada", admin=True)
accounts.ensure("lars", "tina", "nobody")
admin = browser("ada", "warehouse")
post(admin, "/locations", name="Store")
store = one("SELECT id FROM locations WHERE name = 'Store'")
post(admin, f"/loc/{store}/child", kind="shelf", name="Shelf 1")
shelf = one("SELECT id FROM locations WHERE name = 'Shelf 1'")
post(admin, "/groups/save", name="Stock", where="everywhere", function="logistics", member=["ada", "lars"])
post(admin, "/groups/save", name="Hands", where="everywhere", function="technician", member="tina")
post(admin, "/groups/save", id=str(one("SELECT id FROM groups WHERE name = 'Everyone'")), name="Everyone",
     where="everywhere", joins_new="yes")
check("the people are set up: two in field logistics, one technician, one in no group",
      [one(f"SELECT may('{p}', ARRAY['logistics'])") for p in ("ada", "lars", "tina", "nobody")] == [True, True, False, False]
      and [one(f"SELECT may('{p}', ARRAY['technician'])") for p in ("ada", "lars", "tina", "nobody")] == [False, False, True, False])
MAY = {"lars": {"logistics"}, "tina": {"technician"}, "nobody": set()}
VIEWS = ("warehouse", "technician")


# ======================================================================================================
# A bin
# ======================================================================================================
# The plan's table, first line that fits:
#   Retired                                                           none
#   Warehouse view, holds loose stock or is empty and not serialized  Add stock
#   Warehouse view, holds serialized items                            Receive a serialized item
#   Technician view, holds loose stock                                Pick into a cart
#   Otherwise                                                         none

post(admin, f"/loc/{shelf}/bins", count="6")
loose_bin, empty_bin, serial_bin, emptied_bin, serial_empty_bin, retired_bin = \
    [r[0] for r in sql(f"SELECT id FROM bins WHERE location_id = {shelf} ORDER BY id")]
post(admin, "/commodities", name="C13 cable", unit="each")
cable = one("SELECT id FROM commodities WHERE name = 'C13 cable'")
drive = one("INSERT INTO commodities (name, tracking) VALUES ('Drive 4TB', 'serialized') RETURNING id")
post(admin, f"/bin/{loose_bin}/add", commodity_id=str(cable), qty="20")
post(admin, f"/bin/{serial_bin}/receive", commodity_id=str(drive), serial="d1")
post(admin, f"/bin/{emptied_bin}/add", commodity_id=str(cable), qty="3")
post(admin, f"/bin/{emptied_bin}/remove", qty="3")
post(admin, f"/bin/{serial_empty_bin}/receive", commodity_id=str(drive), serial="d2")
moved = one("SELECT id FROM assets WHERE serial ILIKE 'd2'")
sql(f"SELECT asset_to_bin({moved}::bigint, {serial_bin}::bigint, 'new'::text)")
post(admin, f"/bin/{retired_bin}/retire")

BINS = {    # name: (id, quantity, tracked by serial, retired)
    "holds loose stock": (loose_bin, 20, False, False),
    "empty, never used": (empty_bin, 0, False, False),
    "holds serialized items": (serial_bin, 2, True, False),
    "empty, last held loose stock": (emptied_bin, 0, False, False),
    "empty, last held serialized items": (serial_empty_bin, 0, True, False),
    "retired": (retired_bin, 0, False, True),
}
check("the bins are in the states their names say",
      [(q, t == "serialized", r) for q, t, r in sql(f"""SELECT b.quantity, c.tracking, b.retired_at IS NOT NULL FROM bins b
           LEFT JOIN commodities c ON c.id = b.commodity_id WHERE b.location_id = {shelf} ORDER BY b.id""")]
      == [(20, False, False), (0, False, False), (2, True, False), (0, False, False), (0, True, False), (0, False, True)],
      sql(f"SELECT id, quantity, commodity_id, retired_at FROM bins WHERE location_id = {shelf} ORDER BY id"))

def bin_forms_before(ident, quantity, serialized, retired, may, view):
    """The forms the bin page offered before it was reshaped, written down from the page as it was.

    Not retired, and then:
      /bin/N/add        csrf, qty (and commodity_id when empty)      warehouse view with field logistics, not serialized
      /bin/N/receive    csrf, serial, tag (and commodity_id when empty)  warehouse view with field logistics, serialized or empty
      /bin/N/pick       csrf, cart_id, qty                           holds loose stock, field logistics or technician
      /bin/N/transfer   csrf, code, qty                              holds loose stock, warehouse view with field logistics
      /bin/N/remove     csrf, qty                                    the same
      /label/bin/N      csrf                                         warehouse view with field logistics
      /bin/N/move       csrf, code, position                         the same
      /bin/N/position   csrf, position                               the same
      /bin/N/retire     csrf                                         the same
    """
    ops, may_pick = view == "warehouse" and "logistics" in may, bool(may & {"logistics", "technician"})
    empty, loose, forms = quantity == 0, quantity > 0 and not serialized, []
    if retired: return forms
    if ops and not serialized: forms.append((f"/bin/{ident}/add", ["csrf", "qty"] + ["commodity_id"] * empty))
    if ops and (serialized or empty): forms.append((f"/bin/{ident}/receive", ["csrf", "serial", "tag"] + ["commodity_id"] * empty))
    if loose and may_pick: forms.append((f"/bin/{ident}/pick", ["csrf", "cart_id", "qty"]))
    if loose and ops: forms += [(f"/bin/{ident}/transfer", ["csrf", "code", "qty"]), (f"/bin/{ident}/remove", ["csrf", "qty"])]
    if ops: forms += [(f"/label/bin/{ident}", ["csrf"]), (f"/bin/{ident}/move", ["csrf", "code", "position"]),
                      (f"/bin/{ident}/position", ["csrf", "position"]), (f"/bin/{ident}/retire", ["csrf"])]
    return forms

def bin_step(quantity, serialized, retired, may, view):
    """The plan's table for a bin. A step this person is not allowed is no step.

    An empty bin that last held serialized items fits no line of the table as written: Add stock was never
    offered on it. Receive a serialized item is the only stock change it offers, so that is its step."""
    if retired: return None
    if view == "warehouse" and "logistics" in may:
        return "Receive a serialized item" if serialized else "Add stock"
    if view == "technician" and quantity > 0 and not serialized and may & {"logistics", "technician"}:
        return "Pick into a cart"
    return None

for state, (ident, quantity, serialized, retired) in BINS.items():
    for who in ("lars", "tina", "nobody"):
        for view in VIEWS:
            s = Shape(page(browser(who, view), f"/bin/{ident}"))
            shaped(f"bin, {state}, {who} in the {view} view", s,
                   step=bin_step(quantity, serialized, retired, MAY[who], view),
                   before=bin_forms_before(ident, quantity, serialized, retired, MAY[who], view),
                   read_only=not MAY[who] and not retired)

# The table's rows, each named, so a row that stops matching says which.
at = lambda ident, who, view: Shape(page(browser(who, view), f"/bin/{ident}"))
check("bin table: retired shows no step in either view",
      at(retired_bin, "lars", "warehouse").step() is None and at(retired_bin, "lars", "technician").step() is None
      and not at(retired_bin, "lars", "warehouse").forms)
check("bin table: warehouse view, loose stock: Add stock", at(loose_bin, "lars", "warehouse").step() == "Add stock")
check("bin table: warehouse view, empty and not serialized: Add stock",
      at(empty_bin, "lars", "warehouse").step() == "Add stock" and at(emptied_bin, "lars", "warehouse").step() == "Add stock")
check("bin table: warehouse view, serialized items: Receive a serialized item",
      at(serial_bin, "lars", "warehouse").step() == "Receive a serialized item")
check("bin table: technician view, loose stock: Pick into a cart",
      at(loose_bin, "tina", "technician").step() == "Pick into a cart" and at(loose_bin, "lars", "technician").step() == "Pick into a cart")
check("bin table: otherwise none (technician view of an empty or a serialized bin)",
      [at(b, "tina", "technician").step() for b in (empty_bin, serial_bin, emptied_bin, serial_empty_bin)] == [None] * 4)
s = at(empty_bin, "lars", "warehouse")
check("an empty bin in the warehouse view has Add stock as the step and Receive a serialized item under Other changes",
      s.step() == "Add stock" and [f["folds"] for f in s.forms if f["action"].endswith("/receive")] == [["Receive a serialized item"]],
      [(f["action"], f["folds"]) for f in s.forms])

# The folded lines keep the names the page used.
s = at(loose_bin, "lars", "warehouse")
check("bin: each fold under Other changes is named as the page named that change before",
      [f["folds"][0] for f in s.forms if f["folds"]] == ["Pick into a cart", "Transfer to another bin", "Remove stock", "Print bin label",
                                                         "Move this bin to another shelf", "Change position on the shelf", "Retire"],
      [f["folds"] for f in s.forms])
check("bin: the page runs what it is, the step, Other changes, history",
      s.headings == ["Add stock", "Other changes", "Recent history"], s.headings)
s = at(serial_bin, "lars", "warehouse")
check("bin: with items in it, the table sits between the step and Other changes, and history is last",
      s.headings == ["Receive a serialized item", "Items in this bin", "Other changes", "Recent history"]
      and s.where("heading", "Items in this bin") < s.where("table") < s.where("heading", "Other changes") < s.where("heading", "Recent history"),
      s.order)

# Someone in the warehouse view who may pick but not change stock: the notice is where the step would be,
# and picking, which they could reach before, is still there, folded.
s = at(loose_bin, "tina", "warehouse")
check("bin: a technician in the warehouse view sees Read only in place of the step, and picking under Other changes",
      s.step() is None and s.where("notice") is not None and s.order[s.where("notice")][1] == "Read only. Needs field logistics in Store."
      and s.where("heading", "Other changes") is not None and s.where("notice") < s.where("heading", "Other changes")
      and [(f["action"], f["folds"]) for f in s.forms] == [(f"/bin/{loose_bin}/pick", ["Pick into a cart"])], s.order)
h = page(browser("nobody", "technician"), f"/bin/{loose_bin}")
check("bin: someone with no function is told what would change that", "<strong>Read only.</strong> Needs field logistics or technician in Store.</p>" in h)
h = page(browser("tina", "technician"), f"/bin/{empty_bin}")
check("bin: the technician view of an empty bin still says there is nothing to pick", "This bin is empty, so there is nothing to pick." in h)

# The forms still do what they did, from where they now are.
lars, tina = browser("lars", "warehouse"), browser("tina", "technician")
h, f = post(lars, f"/bin/{loose_bin}/add", back=f"/bin/{loose_bin}", qty="5")
check("bin: the step still adds stock", "Added 5." in f and one(f"SELECT quantity FROM bins WHERE id = {loose_bin}") == 25, f)
h, f = post(tina, f"/bin/{loose_bin}/pick", back=f"/bin/{loose_bin}", cart_id="new", qty="2")
check("bin: the technician's step still picks into a cart", "Picked 2 into cart" in f and one(f"SELECT quantity FROM bins WHERE id = {loose_bin}") == 23, f)
h, f = post(lars, f"/bin/{loose_bin}/remove", back=f"/bin/{loose_bin}", qty="3")
check("bin: a folded change still works", one(f"SELECT quantity FROM bins WHERE id = {loose_bin}") == 20, f)
h, f = post(lars, f"/bin/{empty_bin}/receive", back=f"/bin/{empty_bin}", commodity_id=str(drive), serial="d3")
check("bin: receiving from under Other changes still works, and the bin's step is then to receive another",
      one(f"SELECT quantity FROM bins WHERE id = {empty_bin}") == 1 and Shape(h).step() == "Receive a serialized item", f)


# ======================================================================================================
# A cart
# ======================================================================================================
# The plan's table, first line that fits:
#   Staged, and this person may claim it                          Claim this cart (or Take this cart back)
#   Open, mine, empty                                             Pick from a bin
#   Open, mine, has contents, technician view, has loose stock    Use on a job
#   Open, mine, has contents, warehouse view                      Hand over
#   Otherwise                                                     none
# Tina owns every cart here but one, which lars staged for her. Lars is "someone else".

def new_cart(c):
    post(c, "/carts")
    return one("SELECT max(id) FROM carts")
tags = [r[0] for r in sql(f"SELECT tag FROM assets WHERE bin_id = {serial_bin} ORDER BY id")]
empty_cart, loose_cart, serial_cart, mixed_cart, anyone_cart, named_cart, closed_cart = [new_cart(tina) for _ in range(7)]
for c in (loose_cart, mixed_cart, anyone_cart, named_cart):
    post(tina, f"/cart/{c}/pick", code=f"BIN:{loose_bin:06d}", qty="2")
post(tina, f"/cart/{serial_cart}/add-asset", code=tags[0])
post(tina, f"/cart/{mixed_cart}/add-asset", code=tags[1])
post(tina, f"/cart/{anyone_cart}/stage", staged_for="", destination_id="")
post(tina, f"/cart/{named_cart}/stage", staged_for="ada", destination_id="")
post(tina, f"/cart/{closed_cart}/close")
for_tina_cart = new_cart(lars)
post(lars, f"/cart/{for_tina_cart}/pick", code=f"BIN:{loose_bin:06d}", qty="1")
post(lars, f"/cart/{for_tina_cart}/stage", staged_for="tina", destination_id="")

CARTS = {   # name: (id, status, responsible, staged for, has contents, has loose stock)
    "open and empty": (empty_cart, "open", "tina", None, False, False),
    "open with loose stock": (loose_cart, "open", "tina", None, True, True),
    "open with serialized items only": (serial_cart, "open", "tina", None, True, False),
    "open with loose stock and a serialized item": (mixed_cart, "open", "tina", None, True, True),
    "staged for anyone": (anyone_cart, "staged", "tina", None, True, True),
    "staged for someone else": (named_cart, "staged", "tina", "ada", True, True),
    "staged for tina by lars": (for_tina_cart, "staged", "lars", "tina", True, True),
    "closed": (closed_cart, "closed", "tina", None, False, False),
}
check("the carts are in the states their names say",
      all(sql(f"""SELECT c.status, c.responsible, c.staged_for,
                         EXISTS (SELECT 1 FROM cart_lines l WHERE l.cart_id = c.id AND l.quantity > 0),
                         EXISTS (SELECT 1 FROM cart_lines l JOIN commodities m ON m.id = l.commodity_id
                                 WHERE l.cart_id = c.id AND l.quantity > 0 AND m.tracking <> 'serialized')
                  FROM carts c WHERE c.id = {ident}""")[0] == tuple(rest) for ident, *rest in CARTS.values())
      and [one(f"SELECT count(*) FROM assets WHERE cart_id = {c}") for c in (serial_cart, mixed_cart, loose_cart)] == [1, 1, 0],
      sql("SELECT id, status, responsible, staged_for FROM carts ORDER BY id"))

def cart_forms_before(ident, status, responsible, staged_for, contents, loose, who, may, view):
    """The forms the cart page offered before it was reshaped, written down from the page as it was.

      /label/cart/N       csrf                               everyone, in every state (closed too, and with no function)
    With field logistics or technician, and then:
      /cart/N/claim       csrf                               staged, and responsible for it or it is staged for them or for anyone
      /cart/N/pick        csrf, code, qty                    open and theirs
      /cart/N/add-asset   csrf, code                         open and theirs
      /cart/N/put         csrf, commodity_id, code, qty      open and theirs, has loose stock
      /cart/N/use         csrf, commodity_id, qty, note      open and theirs, has loose stock, technician view
      /cart/N/stage       csrf, staged_for, destination_id   open and theirs
      /cart/N/close       csrf                               open and theirs, empty
    """
    forms, mine = [(f"/label/cart/{ident}", ["csrf"])], responsible == who
    if not may: return forms
    if status == "staged" and (mine or staged_for in (None, who)): forms.append((f"/cart/{ident}/claim", ["csrf"]))
    if status == "open" and mine:
        forms += [(f"/cart/{ident}/pick", ["csrf", "code", "qty"]), (f"/cart/{ident}/add-asset", ["csrf", "code"]),
                  (f"/cart/{ident}/stage", ["csrf", "staged_for", "destination_id"])]
        if loose: forms.append((f"/cart/{ident}/put", ["csrf", "commodity_id", "code", "qty"]))
        if loose and view == "technician": forms.append((f"/cart/{ident}/use", ["csrf", "commodity_id", "qty", "note"]))
        if not contents: forms.append((f"/cart/{ident}/close", ["csrf"]))
    return forms

def cart_step(status, responsible, staged_for, contents, loose, who, may, view):
    """The plan's table for a cart. A step this person is not allowed is no step."""
    mine = responsible == who
    if not may: return None
    if status == "staged":
        return ("Take this cart back" if mine else "Claim this cart") if mine or staged_for in (None, who) else None
    if status != "open" or not mine: return None
    if not contents: return "Pick from a bin"
    if view == "technician": return "Use on a job" if loose else None
    return "Hand over"

for state, (ident, *rest) in CARTS.items():
    for who in ("tina", "lars", "nobody"):
        for view in VIEWS:
            s = Shape(page(browser(who, view), f"/cart/{ident}"))
            shaped(f"cart, {state}, {who} in the {view} view", s,
                   step=cart_step(*rest, who, MAY[who], view),
                   before=cart_forms_before(ident, *rest, who, MAY[who], view))
            if not MAY[who] and rest[0] != "closed":
                # Line 4, as today: the cart page has always offered its label to everyone, so that one stays.
                check(f"cart, {state}, {who} in the {view} view: Read only where the step would be, and nothing but the label",
                      [f["action"] for f in s.forms] == [f"/label/cart/{ident}"] and s.forms[0]["folds"] == ["Print cart label"]
                      and s.where("notice") is not None and s.order[s.where("notice")][1] == "Read only. Needs field logistics or technician."
                      and all(s.where("notice") < i for i, (kind, _) in enumerate(s.order) if kind in ("table", "heading", "form")), s.order)

# The table's rows, each named, so a row that stops matching says which.
at = lambda ident, who, view: Shape(page(browser(who, view), f"/cart/{ident}"))
check("cart table: staged and may claim it: Claim this cart, for someone else in either view",
      [at(anyone_cart, "lars", v).step() for v in VIEWS] == ["Claim this cart"] * 2
      and [at(for_tina_cart, "tina", v).step() for v in VIEWS] == ["Claim this cart"] * 2)
check("cart table: staged and mine: Take this cart back",
      [at(c, "tina", v).step() for c in (anyone_cart, named_cart) for v in VIEWS] == ["Take this cart back"] * 4
      and at(for_tina_cart, "lars", "warehouse").step() == "Take this cart back")
check("cart table: open, mine, empty: Pick from a bin, in either view",
      [at(empty_cart, "tina", v).step() for v in VIEWS] == ["Pick from a bin"] * 2)
check("cart table: open, mine, has contents, technician view, has loose stock: Use on a job",
      at(loose_cart, "tina", "technician").step() == "Use on a job" and at(mixed_cart, "tina", "technician").step() == "Use on a job")
check("cart table: open, mine, has contents, warehouse view: Hand over",
      [at(c, "tina", "warehouse").step() for c in (loose_cart, serial_cart, mixed_cart)] == ["Hand over"] * 3)
check("cart table: otherwise none (serialized items only in the technician view, someone else's open cart, "
      "staged for another, closed)",
      [at(serial_cart, "tina", "technician").step(), at(loose_cart, "lars", "warehouse").step(),
       at(named_cart, "lars", "warehouse").step(), at(closed_cart, "tina", "technician").step()] == [None] * 4)

# The folded lines keep the names the page used, and the page keeps its order.
s = at(loose_cart, "tina", "technician")
check("cart: each fold under Other changes is named as the page named that change before",
      [f["folds"][0] for f in s.forms if f["folds"]] == ["Pick from a bin", "Add a serialized item", "Put away into a bin",
                                                         "Hand over", "Print cart label"], [f["folds"] for f in s.forms])
check("cart: the page runs what it is, the step, Contents, Other changes, History",
      s.headings == ["Use on a job", "Contents", "Other changes", "History"]
      and s.where("step") < s.where("table") < s.where("heading", "Other changes") < s.where("heading", "History"), s.order)
s = at(empty_cart, "tina", "warehouse")
check("cart: an empty cart has Pick from a bin as the step; adding a serialized item, handing over and closing are folded",
      s.step() == "Pick from a bin"
      and [f["folds"][0] for f in s.forms if f["folds"]] == ["Add a serialized item", "Hand over", "Close this empty cart", "Print cart label"],
      [f["folds"] for f in s.forms])
s = at(loose_cart, "tina", "warehouse")
check("cart: the warehouse view never offers Use on a job, as before",
      s.step() == "Hand over" and not [f for f in s.forms if f["action"].endswith("/use")], s.offered())
s = at(serial_cart, "tina", "technician")
check("cart: with only serialized items, the technician view has no step and every change is folded",
      s.step() is None and [f["folds"][0] for f in s.forms] == ["Pick from a bin", "Add a serialized item", "Hand over", "Print cart label"],
      [f["folds"] for f in s.forms])
h = page(browser("lars", "warehouse"), f"/cart/{anyone_cart}")
check("cart: claiming still says to check the contents first, and taking back does not",
      "Claiming makes you responsible for them." in h
      and "Claiming makes you responsible" not in page(browser("tina", "technician"), f"/cart/{anyone_cart}"))
s = at(closed_cart, "nobody", "technician")
check("cart: a closed cart shows no notice and only its label, as before",
      s.where("notice") is None and s.offered() == [(f"/label/cart/{closed_cart}", ("csrf",))], s.order)

# The forms still do what they did, from where they now are.
h, f = post(tina, f"/cart/{loose_cart}/use", back=f"/cart/{loose_cart}", commodity_id=str(cable), qty="1", note="rack 4")
check("cart: the step still records use on a job", "Recorded 1 used." in f
      and one(f"SELECT quantity FROM cart_lines WHERE cart_id = {loose_cart} AND commodity_id = {cable}") == 1, f)
h, f = post(tina, f"/cart/{loose_cart}/put", back=f"/cart/{loose_cart}", commodity_id=str(cable), code=f"BIN:{loose_bin:06d}", qty="1")
check("cart: a folded change still works, and the emptied cart's step is then to pick",
      one(f"SELECT count(*) FROM cart_lines WHERE cart_id = {loose_cart} AND quantity > 0") == 0 and Shape(h).step() == "Pick from a bin", f)
h, f = post(tina, f"/cart/{empty_cart}/pick", back=f"/cart/{empty_cart}", code=f"BIN:{loose_bin:06d}", qty="1")
check("cart: the step still picks from a bin, and the cart's step is then to use it on a job",
      "Picked 1 from bin" in f and Shape(h).step() == "Use on a job", f)
h, f = post(lars, f"/cart/{anyone_cart}/claim", back=f"/cart/{anyone_cart}")
check("cart: the step still claims a cart, and the new owner's step in the warehouse view is then to hand it over",
      one(f"SELECT responsible FROM carts WHERE id = {anyone_cart}") == "lars" and Shape(h).step() == "Hand over", f)
h, f = post(lars, f"/cart/{anyone_cart}/stage", back=f"/cart/{anyone_cart}", staged_for="tina", destination_id="")
check("cart: the step still hands a cart over, and the step is then to take it back",
      one(f"SELECT status FROM carts WHERE id = {anyone_cart}") == "staged" and Shape(h).step() == "Take this cart back", f)


# ======================================================================================================
# An asset
# ======================================================================================================
# The plan's table, first line that fits:
#   Disposed                                                      none
#   Out with a vendor, warehouse view                             It came back
#   A host with a base model (the contents table is the page)     none
#   In a cart, technician view, may install                       Install
#   In a cart, warehouse view                                     Put in a bin
#   In stock, movable                                             Pick into a cart
#   Installed, movable, technician view                           Pull into a cart
#   Otherwise                                                     none
# "Installed in it" is the page's "what is in it": its table, its review notices and its two controls (asking
# a lead to decide, setting a base model) are as they were, and are counted apart from the page's changes.
# Everything here is built for this part; nothing is taken from what the parts above left behind.

post(admin, f"/loc/{store}/child", kind="shelf", name="Shelf A")
a_shelf = one("SELECT id FROM locations WHERE name = 'Shelf A'")
a_row = one(f"INSERT INTO locations (kind, name, parent_id) VALUES ('row', 'Row A', {store}) RETURNING id")
rack_place = one(f"INSERT INTO locations (kind, name, parent_id) VALUES ('rack_position', 'Rack 1', {a_row}) RETURNING id")
memory, ssd, server, rack = [one(f"""INSERT INTO commodities (name, tracking, data_bearing, enclosure_units)
                                      VALUES ('{n}', 'serialized', {d}, {u}) RETURNING id""")
                             for n, d, u in (("Memory 32GB", "false", "NULL"), ("SSD 1TB", "true", "NULL"),
                                             ("Server R1", "false", "NULL"), ("Rack 42U", "false", "42"))]
memory_class = one("INSERT INTO part_classes (name) VALUES ('Memory') RETURNING id")
sql(f"INSERT INTO part_class_members (part_class_id, commodity_id) VALUES ({memory_class}, {memory})")
r1_base = one(f"INSERT INTO base_models (commodity_id, name) VALUES ({server}, 'R1 base') RETURNING id")
sql(f"INSERT INTO base_model_requirements (base_model_id, part_class_id, expected_count) VALUES ({r1_base}, {memory_class}, 1)")
accounts.ensure("enid")      # an engineer, only to set the base model up
post(admin, "/groups/save", name="Design", where="everywhere", function="engineer", member="enid")
sql(f"SELECT accept_model({r1_base}::bigint, {memory_class}::bigint, {memory}::bigint)", "enid")
a_bins = {c: one(f"INSERT INTO bins (location_id) VALUES ({a_shelf}) RETURNING id") for c in (memory, ssd, server, rack)}
def received(commodity, serial):
    return one(f"SELECT receive_asset({commodity}::bigint, '{serial}'::text, {a_bins[commodity]}::bigint, 'tested'::text)")
lars, tina = browser("lars", "warehouse"), browser("tina", "technician")
def done(result, what):
    """A step of the setup went through: stop here if it did not, so a wrong state is never checked."""
    assert "flash error" not in result[0] and "Not allowed" not in result[1], (what, result[1])

# Parts: in stock, in carts, installed, out, gone.
m_stock, m_faulty, m_held, m_cart, m_cart_faulty, m_lars_cart, m_staged, m_installed, m_in_host, m_out, m_gone = \
    [received(memory, f"mem{n}") for n in range(11)]
d_stock, d_cart = received(ssd, "ssd0"), received(ssd, "ssd1")
# Hosts: a rack, which no base model describes, and servers with and without their base model.
c_rack, h_plain, h_bare, h_built, h_building, h_review, h_cart, h_out = \
    [received(rack, "rk0")] + [received(server, f"srv{n}") for n in range(7)]

for h in (h_built, h_building, h_review, h_cart, h_out):
    sql(f"SELECT set_host_base({h}::bigint, {r1_base}::bigint)")
done(post(lars, f"/asset/{m_faulty}/condition", condition="faulty", note=""), "faulty in stock")
done(post(lars, "/work", kind="break_fix", title="Swap memory"), "a work order")
held_for = one("SELECT max(id) FROM work_orders")
sql(f"SELECT reserve_asset({held_for}::bigint, {m_held}::bigint)", "lars")
done(post(tina, "/carts"), "tina's cart"); tina_cart = one("SELECT max(id) FROM carts")
for a in (m_cart, m_cart_faulty, d_cart, h_cart):
    done(post(tina, f"/asset/{a}/to-cart", cart_id=str(tina_cart)), "into tina's cart")
done(post(tina, f"/asset/{m_cart_faulty}/condition", condition="faulty", note=""), "faulty in a cart")
done(post(lars, f"/asset/{m_lars_cart}/to-cart", cart_id="new"), "into lars's cart")
done(post(tina, f"/asset/{m_staged}/to-cart", cart_id="new"), "into a second cart of tina's")
staged_cart = one(f"SELECT cart_id FROM assets WHERE id = {m_staged}")
done(post(tina, f"/cart/{staged_cart}/stage", staged_for="", destination_id=""), "staged")
done(post(tina, f"/asset/{c_rack}/install", code=f"LOC:{rack_place}", slot=""), "the rack to its place")
for n, host in enumerate((h_bare, h_built)):
    done(post(tina, f"/asset/{host}/install", code=f"AST:{c_rack}", slot=f"Shelf {n + 1}"), "a server into the rack")
done(post(tina, f"/asset/{m_installed}/install", code=f"AST:{h_bare}", slot="A1"), "a part into the server with no base model")
done(post(tina, f"/asset/{m_in_host}/install", code=f"AST:{h_built}", slot="A1"), "a part into the server")
done(post(lars, f"/asset/{h_review}/review"), "asking a lead")
for a in (m_out, h_out):
    done(post(lars, f"/asset/{a}/send-out", to="Acme RMA 7"), "sent out")
done(post(lars, f"/asset/{m_gone}/dispose", method="recycled", witness=""), "disposed of")

ASSETS = {   # name: (id, status)
    "a part in stock": (m_stock, "in_stock"),
    "a faulty part in stock": (m_faulty, "in_stock"),
    "a part in stock, held for a work order": (m_held, "in_stock"),
    "a part that holds data, in stock": (d_stock, "in_stock"),
    "a part in tina's cart": (m_cart, "in_cart"),
    "a faulty part in tina's cart": (m_cart_faulty, "in_cart"),
    "a part that holds data, in tina's cart": (d_cart, "in_cart"),
    "a part in lars's cart": (m_lars_cart, "in_cart"),
    "a part in a staged cart": (m_staged, "in_cart"),
    "a part installed in a host with no base model": (m_installed, "installed"),
    "a part installed in a host with a base model": (m_in_host, "installed"),
    "a part out with a vendor": (m_out, "out"),
    "a part disposed of": (m_gone, "disposed"),
    "a rack holding hosts, no base model for its kind": (c_rack, "installed"),
    "a host in a rack with no base model yet": (h_bare, "installed"),
    "a host in stock with no base model yet": (h_plain, "in_stock"),
    "a host with a base model, in a rack, as expected": (h_built, "installed"),
    "a host with a base model, in stock, still being built": (h_building, "in_stock"),
    "a host with a base model, waiting for a lead": (h_review, "in_stock"),
    "a host with a base model, in tina's cart": (h_cart, "in_cart"),
    "a host with a base model, out with a vendor": (h_out, "out"),
}

def asset_facts(ident, who):
    """What the page's conditions turn on, read from the database for one asset and one person."""
    status, condition, held, base, commodity, data, cart_mine = sql(f"""
        SELECT a.status, a.condition, a.reserved_work_order_id, a.base_model_id, a.commodity_id, c.data_bearing,
               coalesce(ct.responsible = '{who}' AND ct.status = 'open', false)
        FROM assets a JOIN commodities c ON c.id = a.commodity_id LEFT JOIN carts ct ON ct.id = a.cart_id WHERE a.id = {ident}""")[0]
    return {"id": ident, "status": status, "faulty": condition == "faulty", "held": held, "base": base, "data": data,
            "cart_mine": cart_mine,
            "bases": one(f"SELECT count(*) FROM base_models WHERE commodity_id = {commodity} AND retired_at IS NULL") > 0,
            "building": one(f"SELECT count(*) FROM host_drift WHERE asset_id = {ident} AND state <> 'within'") > 0,
            "replacement": one(f"SELECT count(*) FROM replacement_requests WHERE host_asset_id = {ident} AND state = 'open'") > 0,
            "review": one(f"SELECT count(*) FROM host_reviews WHERE host_asset_id = {ident} AND state = 'open'") > 0}

check("the assets are in the states their names say",
      all(asset_facts(i, "tina")["status"] == status for i, status in ASSETS.values())
      and [asset_facts(a, "tina")["cart_mine"] for a in (m_cart, m_cart_faulty, d_cart, h_cart, m_lars_cart, m_staged)] == [True] * 4 + [False] * 2
      and asset_facts(m_lars_cart, "lars")["cart_mine"] and not asset_facts(m_staged, "lars")["cart_mine"]
      and [bool(asset_facts(a, "tina")["base"]) for a in (h_built, h_building, h_review, h_cart, h_out, h_plain, c_rack)] == [True] * 5 + [False] * 2
      and [asset_facts(a, "tina")["bases"] for a in (h_plain, c_rack, m_stock)] == [True, False, False]
      and [asset_facts(a, "tina")["building"] for a in (h_built, h_building, h_review, h_cart)] == [False, True, True, True]
      and [asset_facts(a, "tina")["review"] for a in (h_built, h_building, h_review)] == [False, False, True]
      and asset_facts(m_held, "tina")["held"] == held_for and asset_facts(m_faulty, "tina")["faulty"] and asset_facts(m_cart_faulty, "tina")["faulty"]
      and asset_facts(d_stock, "tina")["data"] and not asset_facts(m_stock, "tina")["data"]
      and one(f"SELECT parent_asset_id FROM assets WHERE id = {m_in_host}") == h_built
      and one(f"SELECT parent_asset_id FROM assets WHERE id = {m_installed}") == h_bare
      and [one(f"SELECT parent_asset_id FROM assets WHERE id = {h}") for h in (h_bare, h_built)] == [c_rack] * 2,
      [(n, asset_facts(i, "tina")) for n, (i, _) in ASSETS.items()])

def asset_forms_before(f, may, view, working=False):
    """The forms the asset page offered before it was reshaped, written down from the page as it was.
    Returns two lists: the page's changes, and the controls of "Installed in it".

    "Movable" is in stock, installed, or in an open cart this person holds. Not disposed, and then:
      /asset/N/to-cart    csrf, cart_id           movable and not in a cart, field logistics or technician
      /asset/N/install    csrf, code, slot        movable and not installed, technician, not marked faulty
      /asset/N/to-bin     csrf, code              movable, field logistics or technician
      /asset/N/to-bin     csrf, code, condition   out with a vendor, warehouse view with field logistics ("It came back")
      /asset/N/condition  csrf, condition, note   field logistics or technician
    In the warehouse view, with any function:
      /label/asset/N      csrf
      /asset/N/release    csrf                    in stock or in a cart, held for a work order
      /asset/N/reserve    csrf                    in stock or in a cart, not held, and this person is working on a work order
      /asset/N/sanitize   csrf, method            in stock or in a cart
      /asset/N/tag        csrf, tag
      /asset/N/owner      csrf, owner
      /asset/N/send-out   csrf, to                not out with a vendor, field logistics
      /asset/N/dispose    csrf, method, witness   not installed, field logistics
    In "Installed in it", with any function:
      /asset/N/review     csrf                    has a base model, still being built, nothing waiting on a lead
      /asset/N/base       csrf, base_id           warehouse view, and there is a base model for its kind
    """
    n, status, ops, changes, contents = f["id"], f["status"], view == "warehouse", [], []
    if status == "disposed" or not may: return changes, contents
    may_move, movable = bool(may & {"logistics", "technician"}), status in ("in_stock", "installed") or f["cart_mine"]
    if movable and may_move:
        if status != "in_cart": changes.append((f"/asset/{n}/to-cart", ["csrf", "cart_id"]))
        if status != "installed" and "technician" in may and not f["faulty"]: changes.append((f"/asset/{n}/install", ["csrf", "code", "slot"]))
        changes.append((f"/asset/{n}/to-bin", ["csrf", "code"]))
    elif status == "out" and ops and "logistics" in may:
        changes.append((f"/asset/{n}/to-bin", ["csrf", "code", "condition"]))
    if may_move: changes.append((f"/asset/{n}/condition", ["csrf", "condition", "note"]))
    if ops:
        changes += [(f"/label/asset/{n}", ["csrf"]), (f"/asset/{n}/tag", ["csrf", "tag"]), (f"/asset/{n}/owner", ["csrf", "owner"])]
        if status in ("in_stock", "in_cart"):
            if f["held"]: changes.append((f"/asset/{n}/release", ["csrf"]))
            elif working: changes.append((f"/asset/{n}/reserve", ["csrf"]))
            changes.append((f"/asset/{n}/sanitize", ["csrf", "method"]))
        if status != "out" and "logistics" in may: changes.append((f"/asset/{n}/send-out", ["csrf", "to"]))
        if status != "installed" and "logistics" in may: changes.append((f"/asset/{n}/dispose", ["csrf", "method", "witness"]))
    if f["base"] and f["building"] and not f["replacement"] and not f["review"]: contents.append((f"/asset/{n}/review", ["csrf"]))
    if ops and f["bases"]: contents.append((f"/asset/{n}/base", ["csrf", "base_id"]))
    return changes, contents

def asset_step(f, may, view):
    """The plan's table for an asset. A step this person is not offered is no step."""
    status, ops, may_move = f["status"], view == "warehouse", bool(may & {"logistics", "technician"})
    if status == "disposed": return None
    if status == "out": return "It came back" if ops and "logistics" in may else None
    if f["base"] or not may_move: return None
    if status == "in_cart":
        if not f["cart_mine"]: return None
        if ops: return "Put in a bin"
        return "Install" if "technician" in may and not f["faulty"] else None
    if status == "in_stock": return "Pick into a cart"
    return "Pull into a cart" if not ops else None

def asset_shape(html):
    """The page's shape with "Installed in it" taken out of the count, and that section's own controls apart."""
    s = Shape(html)
    contents = [f for f in s.forms if f["heading"] == "Installed in it"]
    s.forms = [f for f in s.forms if f not in contents]
    s.buttons = [b for b in s.buttons if b["form"] not in [f["action"] for f in contents]]
    return s, contents

def asset_checked(name, html, f, may, view, working=False):
    whole = Shape(html)
    changes, controls = asset_forms_before(f, may, view, working)
    check(f"{name}: every form the page offered before is on it, the contents section's too",
          whole.offered() == sorted((a, tuple(sorted(x))) for a, x in changes + controls), (whole.offered(), sorted(changes + controls)))
    s, contents = asset_shape(html)
    shaped(name, s, step=asset_step(f, may, view), before=changes, read_only=not may and f["status"] != "disposed")
    lines = {f"/asset/{f['id']}/base": ["Move to another base model" if f["base"] else "Give it a base model"], f"/asset/{f['id']}/review": []}
    check(f"{name}: the controls of Installed in it are where they were: asking a lead open, the base model behind its line",
          sorted((c["action"], tuple(sorted(c["fields"]))) for c in contents) == sorted((a, tuple(sorted(x))) for a, x in controls)
          and all(c["folds"] == lines[c["action"]] and not c["step"] for c in contents)
          and not [b for b in whole.buttons if b["form"] == f"/asset/{f['id']}/review" and "secondary" not in b["classes"]],
          [(c["action"], c["folds"]) for c in contents])
    return s

for state, (ident, _) in ASSETS.items():
    for who in ("lars", "tina", "nobody"):
        for view in VIEWS:
            asset_checked(f"asset, {state}, {who} in the {view} view", page(browser(who, view), f"/asset/{ident}"),
                          asset_facts(ident, who), MAY[who], view)

# Someone working on a work order is offered to hold a part for it.
busy = browser("lars", "warehouse")
with busy.session_transaction() as session: session["work_order"] = held_for
for state, ident in (("a part in stock", m_stock), ("a part in lars's cart", m_lars_cart), ("a part in stock, held for a work order", m_held)):
    asset_checked(f"asset, {state}, lars in the warehouse view, working on a work order", page(busy, f"/asset/{ident}"),
                  asset_facts(ident, "lars"), MAY["lars"], "warehouse", working=True)

# The table's rows, each named, so a row that stops matching says which.
at = lambda ident, who, view: asset_shape(page(browser(who, view), f"/asset/{ident}"))[0]
check("asset table: disposed shows no step, no notice and no forms, for anyone in either view",
      all(at(m_gone, w, v).step() is None and not Shape(page(browser(w, v), f"/asset/{m_gone}")).forms
          and at(m_gone, w, v).where("notice") is None for w in ("lars", "tina", "nobody") for v in VIEWS))
check("asset table: out with a vendor, warehouse view: It came back, for a part and for a host with a base model",
      [at(a, "lars", "warehouse").step() for a in (m_out, h_out)] == ["It came back"] * 2)
check("asset table: out with a vendor, no step in the technician view, nor for someone who may not return it",
      [at(m_out, "lars", "technician").step(), at(m_out, "tina", "warehouse").step(), at(m_out, "tina", "technician").step()] == [None] * 3)
check("asset table: a host with a base model has no step, in stock, in a cart or in a rack, in either view",
      [at(h, w, v).step() for h in (h_built, h_building, h_review, h_cart) for w in ("lars", "tina") for v in VIEWS] == [None] * 16)
check("asset table: in a cart, technician view, may install: Install",
      at(m_cart, "tina", "technician").step() == "Install" and at(d_cart, "tina", "technician").step() == "Install")
check("asset table: in a cart, warehouse view: Put in a bin",
      at(m_cart, "tina", "warehouse").step() == "Put in a bin" and at(m_lars_cart, "lars", "warehouse").step() == "Put in a bin"
      and at(m_cart_faulty, "tina", "warehouse").step() == "Put in a bin")
check("asset table: in stock, movable: Pick into a cart, in either view, held or faulty or holding data or not",
      [at(a, w, v).step() for a in (m_stock, m_faulty, m_held, d_stock, h_plain) for w in ("lars", "tina") for v in VIEWS]
      == ["Pick into a cart"] * 20)
check("asset table: installed, movable, technician view: Pull into a cart",
      [at(a, w, "technician").step() for a in (m_installed, m_in_host, h_bare, c_rack) for w in ("lars", "tina")] == ["Pull into a cart"] * 8)
check("asset table: otherwise none (installed in the warehouse view; in a cart that is someone else's or staged; "
      "in a cart in the technician view and faulty, or without the technician function)",
      [at(m_installed, "lars", "warehouse").step(), at(c_rack, "tina", "warehouse").step(),
       at(m_lars_cart, "tina", "technician").step(), at(m_cart, "lars", "warehouse").step(), at(m_staged, "tina", "technician").step(),
       at(m_cart_faulty, "tina", "technician").step(), at(m_lars_cart, "lars", "technician").step()] == [None] * 7)

# The folded lines keep the names the page used, and the page keeps its order.
names = lambda s: [f["folds"][0] for f in s.forms if f["folds"]]
s = at(m_stock, "lars", "warehouse")
check("asset: each fold under Other changes is named as the page named that change before",
      names(s) == ["Put in a bin", "Condition", "Print asset tag", "Record sanitization", "Correct the tag", "Owner",
                   "Send to a vendor", "Dispose of it"], names(s))
check("asset: a part's page runs what it is, the step, Other changes, History",
      s.headings == ["Pick into a cart", "Other changes", "History"], s.headings)
s = at(m_cart, "tina", "warehouse")
check("asset: in a cart in the warehouse view the step is to put it in a bin, and installing is under Other changes",
      s.step() == "Put in a bin" and names(s) == ["Install", "Condition", "Print asset tag", "Record sanitization", "Correct the tag", "Owner"], names(s))
s = at(m_cart, "tina", "technician")
check("asset: in a cart in the technician view the step is to install it, and putting it in a bin is under Other changes",
      s.step() == "Install" and names(s) == ["Put in a bin", "Condition"], names(s))
s = at(m_installed, "tina", "warehouse")
check("asset: installed, in the warehouse view, pulling it is under Other changes by the name its button had",
      s.step() is None and names(s) == ["Pull into a cart", "Put in a bin", "Condition", "Print asset tag", "Correct the tag", "Owner"], names(s))
s = at(m_held, "lars", "warehouse")
check("asset: a held part's fold says which work order it is held for, as before",
      f"Stop holding it for work order {held_for}" in names(s) and "Hold it for the work you are on" not in names(s), names(s))
s = asset_shape(page(busy, f"/asset/{m_stock}"))[0]
check("asset: someone working on a work order holds a part for it from under Other changes",
      [f["folds"] for f in s.forms if f["action"].endswith("/reserve")] == [["Hold it for the work you are on"]], names(s))
h = page(browser("lars", "warehouse"), f"/asset/{m_stock}")
check("asset: with no work order chosen, the hold line still says to choose one first",
      "<summary>Hold it for the work you are on</summary>" in h and "Choose a work order to work on first." in h)
h = page(browser("tina", "technician"), f"/asset/{m_cart_faulty}")
check("asset: a faulty part in a cart still says it cannot be installed, behind the Install line, with no form to install it",
      "<summary>Install</summary>" in h and "Marked faulty, so it cannot be installed." in h and f"/asset/{m_cart_faulty}/install" not in h)

# What it is: where it is, who is responsible and what it is held for are facts at the top, not a section.
top = lambda h: h[h.index("<h1>"):h.index("<h2>", h.index("<h1>"))]       # from the page's heading to its first section heading
h = page(browser("lars", "warehouse"), f"/asset/{m_held}")
facts = top(h)
check("asset: where it is and what it is held for are in the facts above the first heading, with no form",
      "Where it is" not in h and f"Bin {a_bins[memory]:06d}" in facts and f"work order {held_for}</a>: Swap memory" in facts
      and "<form" not in facts, facts)
h = page(browser("tina", "technician"), f"/asset/{m_cart}")
check("asset: in a cart, the facts say which cart and who holds it",
      f"Cart {tina_cart}</a>, held by tina" in top(h))
h = page(browser("lars", "warehouse"), f"/asset/{m_out}")
check("asset: out with a vendor, the facts say who has it", "Out with Acme RMA 7" in top(h))
h = page(browser("lars", "warehouse"), f"/asset/{m_gone}")
check("asset: disposed of, the facts say how, and the page is only that and its history",
      "Disposed of: recycled" in top(h) and Shape(h).headings == ["History"], Shape(h).headings)

# What is in it: the contents section sits between the step and Other changes, as it was.
h = page(browser("lars", "technician"), f"/asset/{c_rack}")
s = Shape(h)
check("asset: a host's page runs what it is, the step, Installed in it, Other changes, History",
      s.headings == ["Pull into a cart", "Installed in it", "Other changes", "History"]
      and s.where("step") < s.where("heading", "Installed in it") < s.where("table") < s.where("heading", "Other changes")
      < s.where("heading", "History"), s.order)
h = page(browser("lars", "warehouse"), f"/asset/{h_building}")
s = Shape(h)
check("asset: a host with a base model has no step: Installed in it comes first, then Other changes, then History",
      s.headings == ["Installed in it", "Other changes", "History"] and "Base model: R1 base." in h
      and 'tag below">Missing: 1 of 1' in h, s.headings)
check("asset: on a host still being built, Ask a lead to decide is where it was, open and secondary, and the base model is behind its line",
      [(f["action"], f["heading"], f["folds"]) for f in s.forms][:2]
      == [(f"/asset/{h_building}/review", "Installed in it", []), (f"/asset/{h_building}/base", "Installed in it", ["Move to another base model"])]
      and "This host is still being built, so missing parts are not reviewed." in h
      and [b["classes"] for b in s.buttons if b["words"] == "Ask a lead to decide"] == [["secondary"]], [(f["action"], f["folds"]) for f in s.forms])
h = page(browser("lars", "warehouse"), f"/asset/{h_review}")
check("asset: a host waiting for a lead still says so, and offers no second request",
      "waiting for a lead to decide</a>" in h and f"/asset/{h_review}/review" not in h)
h = page(browser("lars", "warehouse"), f"/asset/{h_plain}")
s = Shape(h)
check("asset: a host with no base model yet still says so, with Give it a base model in Installed in it, and its step is to pick it",
      "This host has no base model yet, so nothing is expected of it." in h and s.step() == "Pick into a cart"
      and [(f["heading"], f["folds"]) for f in s.forms if f["action"].endswith("/base")] == [("Installed in it", ["Give it a base model"])], s.order)

# Someone with no function: the notice is where the step would be, above the contents, and nothing is offered.
h = page(browser("nobody", "technician"), f"/asset/{h_built}")
s = Shape(h)
check("asset: someone with no function sees Read only above a host's contents, and no forms",
      not s.forms and s.order[s.where("notice")][1] == "Read only. You have no function in Store."
      and s.where("notice") < s.where("heading", "Installed in it") and s.headings == ["Installed in it", "History"], s.order)
h = page(browser("tina", "warehouse"), f"/asset/{m_out}")
s = Shape(h)
check("asset: a technician is not offered It came back, as before, and is shown no notice",
      s.step() is None and s.where("notice") is None and not [f for f in s.forms if f["action"].endswith("/to-bin")], s.offered())

# The forms still do what they did, from where they now are.
h, f = post(tina, f"/asset/{m_cart}/install", back=f"/asset/{m_cart}", code=f"AST:{h_bare}", slot="A2")
check("asset: the step still installs a part, and its step in the technician view is then to pull it",
      one(f"SELECT parent_asset_id FROM assets WHERE id = {m_cart}") == h_bare and Shape(h).step() == "Pull into a cart", f)
h, f = post(tina, f"/asset/{m_cart}/to-cart", back=f"/asset/{m_cart}", cart_id=str(tina_cart))
check("asset: the step still pulls a part into a cart, and its step is then to install it",
      one(f"SELECT cart_id FROM assets WHERE id = {m_cart}") == tina_cart and Shape(h).step() == "Install", f)
h, f = post(lars, f"/asset/{m_lars_cart}/to-bin", back=f"/asset/{m_lars_cart}", code=f"BIN:{a_bins[memory]:06d}")
check("asset: the step still puts a part in a bin, and its step is then to pick it",
      one(f"SELECT bin_id FROM assets WHERE id = {m_lars_cart}") == a_bins[memory] and Shape(h).step() == "Pick into a cart", f)
h, f = post(lars, f"/asset/{m_stock}/to-cart", back=f"/asset/{m_stock}", cart_id="new")
check("asset: the step still picks a part into a cart, and its step in the warehouse view is then to put it in a bin",
      one(f"SELECT status FROM assets WHERE id = {m_stock}") == "in_cart" and Shape(h).step() == "Put in a bin", f)
h, f = post(lars, f"/asset/{m_out}/to-bin", back=f"/asset/{m_out}", code=f"BIN:{a_bins[memory]:06d}", condition="used")
check("asset: the step still brings a part back from a vendor, in the condition given",
      sql(f"SELECT status, condition FROM assets WHERE id = {m_out}") == [("in_stock", "used")] and Shape(h).step() == "Pick into a cart", f)
h, f = post(lars, f"/asset/{m_out}/condition", back=f"/asset/{m_out}", condition="faulty", note="bent pin")
check("asset: a folded change still works", "Marked faulty." in f and one(f"SELECT condition FROM assets WHERE id = {m_out}") == "faulty", f)
h, f = post(busy, f"/asset/{m_faulty}/reserve", back=f"/asset/{m_faulty}")
check("asset: holding a part from under Other changes still works, and the line then offers to stop",
      one(f"SELECT reserved_work_order_id FROM assets WHERE id = {m_faulty}") == held_for
      and f"<summary>Stop holding it for work order {held_for}</summary>" in h, f)
h, f = post(lars, f"/asset/{m_out}/dispose", back=f"/asset/{m_out}", method="recycled", witness="")
check("asset: disposing from under Other changes still works, and the page then offers nothing",
      one(f"SELECT status FROM assets WHERE id = {m_out}") == "disposed" and not Shape(h).forms, f)


# ======================================================================================================
# A work order
# ======================================================================================================
# The plan's table, first line that fits:
#   Closed                                             none
#   Active, this person is not working on it           Work on this
#   Active, working on it, nothing blocks closing      Close work order
#   Otherwise                                          none
# "Stop working on this" goes under Other changes. "What it needs", "What it builds" and "Before it can close"
# stay above Other changes; each row of "What it builds" that has no host yet keeps its own Link form, which is
# counted apart from the page's changes, as the asset page's contents controls are.
# Everything here is built for this part; nothing is taken from what the parts above left behind.

post(admin, f"/loc/{store}/child", kind="shelf", name="Shelf W")
w_shelf = one("SELECT id FROM locations WHERE name = 'Shelf W'")
w_cable = one("INSERT INTO commodities (name) VALUES ('W patch lead') RETURNING id")
w_server = one("INSERT INTO commodities (name, tracking) VALUES ('W server', 'serialized') RETURNING id")
w_loose_bin, w_host_bin = [one(f"INSERT INTO bins (location_id) VALUES ({w_shelf}) RETURNING id") for _ in range(2)]
lars, tina = browser("lars", "warehouse"), browser("tina", "technician")
done(post(lars, f"/bin/{w_loose_bin}/add", commodity_id=str(w_cable), qty="30"), "stock for the work orders")
w_hosts = [one(f"SELECT receive_asset({w_server}::bigint, 'wsrv{n}'::text, {w_host_bin}::bigint, 'tested'::text)") for n in range(3)]

def ticketed(c, address, back="/", **form):
    """post(), for the two forms that have a field called url, which post() keeps for the address."""
    r = c.post(address, data=dict(form, csrf="t"), follow_redirects=True, headers={"Referer": "http://localhost" + back})
    h = r.get_data(as_text=True)
    return h, " ".join(re.sub(r"<[^>]+>", "", f).strip() for f in re.findall(r'<p class="flash[^"]*"[^>]*>(.*?)</p>', h, re.S))
def opened(kind, title, **more):
    done(ticketed(lars, "/work", kind=kind, title=title, **more), title)
    return one("SELECT max(id) FROM work_orders")
def planned(wo, lines=0, targets=0):
    for _ in range(lines): done(post(lars, f"/work/{wo}/line", item=f"c:{w_cable}", qty="2"), "a line")
    for _ in range(targets): done(post(lars, f"/work/{wo}/target", base_id="", code=""), "a target")
    return [r[0] for r in sql(f"SELECT id FROM work_order_targets WHERE work_order_id = {wo} ORDER BY id")]

wo_plain = opened("other", "Tidy the store")                                    # open, nothing planned, nothing blocks
wo_fix = opened("break_fix", "Fan fault", code=f"AST:{w_hosts[0]}", system="jira", key="OPS-7", url="https://tickets.example/OPS-7")
wo_project = opened("project", "Fit out row W")                                 # lines, two targets, stock held, a cart
wo_targets = planned(wo_project, lines=2, targets=2)
done(post(lars, f"/target/{wo_targets[0]}/assign", code=f"AST:{w_hosts[1]}"), "one target linked")
done(post(lars, f"/work/{wo_project}/reserve", code=f"BIN:{w_loose_bin:06d}", qty="3"), "stock held")
done(post(lars, f"/work/{wo_project}/state", state="in_progress"), "in progress")
kit = browser("lars", "warehouse")
with kit.session_transaction() as session: session["work_order"] = wo_project
done(post(kit, "/carts"), "a cart for the project"); wo_cart = one("SELECT max(id) FROM carts")
done(post(kit, f"/cart/{wo_cart}/pick", code=f"BIN:{w_loose_bin:06d}", qty="1"), "something in the cart")
wo_going = opened("other", "Count the shelf")                                   # in progress, only stock held, nothing blocks
done(post(lars, f"/work/{wo_going}/reserve", code=f"BIN:{w_loose_bin:06d}", qty="2"), "stock held")
done(post(lars, f"/work/{wo_going}/state", state="in_progress"), "in progress")
wo_build = opened("project", "Build one host")                                  # one target and no lines
planned(wo_build, targets=1)
wo_done = opened("project", "Last month's install")                             # closed as done, with its plan still shown
done_targets = planned(wo_done, lines=1, targets=2)
done(post(lars, f"/target/{done_targets[0]}/assign", code=f"AST:{w_hosts[2]}"), "one target linked")
done(post(lars, f"/work/{wo_done}/close", outcome="done", force="1"), "closed as done")
wo_cancelled = opened("other", "Never mind")
done(post(lars, f"/work/{wo_cancelled}/close", outcome="cancelled"), "cancelled")

WORK = {    # name: (id, state, lines, targets, targets with no host, has blockers)
    "open, nothing planned": (wo_plain, "open", 0, 0, 0, False),
    "a break-fix about a host, paired with a ticket": (wo_fix, "open", 0, 0, 0, False),
    "a project in progress, lines and targets, one target linked": (wo_project, "in_progress", 2, 2, 1, True),
    "in progress, stock held, nothing blocking": (wo_going, "in_progress", 0, 0, 0, False),
    "a project with one target and no lines": (wo_build, "open", 0, 1, 1, True),
    "done": (wo_done, "done", 1, 2, 1, False),
    "cancelled": (wo_cancelled, "cancelled", 0, 0, 0, False),
}

def work_facts(wo):
    """What the page's conditions turn on, read from the database for one work order."""
    state, ticket, about = sql(f"SELECT state, external_key, asset_id FROM work_orders WHERE id = {wo}")[0]
    active = state in ("open", "in_progress")
    return {"id": wo, "state": state, "active": active, "ticket": ticket, "about": about,
            "lines": one(f"SELECT count(*) FROM work_order_lines WHERE work_order_id = {wo}"),
            "targets": [r[0] for r in sql(f"SELECT id FROM work_order_targets WHERE work_order_id = {wo} ORDER BY id")],
            "unlinked": [r[0] for r in sql(f"SELECT id FROM work_order_targets WHERE work_order_id = {wo} AND asset_id IS NULL ORDER BY id")],
            "blockers": one(f"SELECT work_order_blockers({wo}::bigint)") if active else []}

check("the work orders are in the states their names say",
      all((f["state"], f["lines"], len(f["targets"]), len(f["unlinked"]), bool(f["blockers"])) == tuple(rest)
          for f, rest in ((work_facts(i), rest) for i, *rest in WORK.values()))
      and work_facts(wo_fix)["ticket"] == "OPS-7" and work_facts(wo_fix)["about"] == w_hosts[0]
      and [work_facts(w)["ticket"] for w in (wo_plain, wo_project)] == [None, None]
      and one(f"SELECT work_order_id FROM carts WHERE id = {wo_cart}") == wo_project
      and one(f"SELECT coalesce(sum(quantity), 0) FROM stock_reservations WHERE work_order_id = {wo_going}") == 2,
      [(n, work_facts(i)) for n, (i, *_) in WORK.items()])

def work_forms_before(f, may, working):
    """The forms the work order page offered before it was reshaped, written down from the page as it was.
    Returns two lists: the page's changes, and the Link forms in the rows of "What it builds".

    Closed (done or cancelled): none. Active (open or in progress), and then:
      /work/N/start       csrf                                   not working on it; everyone, with a function or none
      /work/stop          csrf                                   working on it; everyone, with a function or none
    With any function ("Plan and stock", each behind its line):
      /work/N/line        csrf, item, qty                        Add something it needs
      /work/N/target      csrf, base_id, code                    Add a host it builds
      /work/N/reserve     csrf, code, qty                        Hold stock for it
      /work/N/borrow      csrf, code, from_wo, qty, approver     Borrow from other work
      /work/N/link        csrf, system, key, url                 Pair with a ticket
      /work/N/close       csrf, outcome, force                   Close it
    In "What it builds", with any function:
      /target/T/assign    csrf, code                             one for each target that has no host yet
    """
    n, changes, links = f["id"], [], []
    if not f["active"]: return changes, links
    changes.append(("/work/stop", ["csrf"]) if working else (f"/work/{n}/start", ["csrf"]))
    if not may: return changes, links
    changes += [(f"/work/{n}/line", ["csrf", "item", "qty"]), (f"/work/{n}/target", ["csrf", "base_id", "code"]),
                (f"/work/{n}/reserve", ["csrf", "code", "qty"]), (f"/work/{n}/borrow", ["csrf", "code", "from_wo", "qty", "approver"]),
                (f"/work/{n}/link", ["csrf", "system", "key", "url"]), (f"/work/{n}/close", ["csrf", "outcome", "force"])]
    links = [(f"/target/{t}/assign", ["csrf", "code"]) for t in f["unlinked"]]
    return changes, links

def work_step(f, may, working):
    """The plan's table for a work order. A step counts only for someone with a function."""
    if not f["active"] or not may: return None
    if not working: return "Work on this"
    return None if f["blockers"] else "Close work order"

def work_shape(html):
    """The page's shape with the Link forms of "What it builds" taken out of the count, and those forms apart."""
    s = Shape(html)
    links = [f for f in s.forms if f["action"].startswith("/target/")]
    s.forms = [f for f in s.forms if f not in links]
    s.buttons = [b for b in s.buttons if b["form"] not in [f["action"] for f in links]]
    return s, links

def work_page(wo, who, view, working=False):
    c = browser(who, view)
    if working:
        with c.session_transaction() as session: session["work_order"] = wo
    return page(c, f"/work/{wo}")

def work_checked(name, html, f, may, working):
    whole = Shape(html)
    changes, controls = work_forms_before(f, may, working)
    check(f"{name}: every form the page offered before is on it, the Link forms of What it builds too",
          whole.offered() == sorted((a, tuple(sorted(x))) for a, x in changes + controls), (whole.offered(), sorted(changes + controls)))
    s, links = work_shape(html)
    shaped(name, s, step=work_step(f, may, working), before=changes)
    builds = html[html.index("What it builds</h"):] if "What it builds</h" in html else ""
    builds = builds[:builds.index("</ul>")] if builds else ""
    check(f"{name}: each target with no host has its Link in its own row of What it builds, open and secondary, and no other has",
          sorted((c["action"], tuple(sorted(c["fields"]))) for c in links) == sorted((a, tuple(sorted(x))) for a, x in controls)
          and all(not c["folds"] and not c["step"] and f'action="{c["action"]}"' in builds for c in links)
          and all("secondary" in b["classes"] and b["words"] == "Link" for b in whole.buttons if (b["form"] or "").startswith("/target/"))
          and builds.count("<li>") == (len(f["targets"]) if builds else 0),
          [(c["action"], c["folds"]) for c in links])
    if not may and f["active"]:
        # Line 4, as today: working on a work order has always been open to everyone, so that one stays, folded.
        own = ("/work/stop", "Stop working on this") if working else (f"/work/{f['id']}/start", "Work on this")
        check(f"{name}: Read only where the step would be, and nothing but {own[1]}",
              [(x["action"], x["folds"]) for x in whole.forms] == [(own[0], [own[1]])]
              and s.where("notice") is not None and s.order[s.where("notice")][1] == "Read only. You have no function yet."
              and all(s.where("notice") < i for i, (kind, _) in enumerate(s.order) if kind in ("table", "heading", "form")), s.order)
    if not f["active"]:
        check(f"{name}: a closed work order has no step, no notice and no forms", not whole.forms and not whole.buttons
              and whole.where("notice") is None and "Other changes" not in whole.headings, whole.order)
    return s

for state, (ident, *_) in WORK.items():
    for who in ("lars", "tina", "nobody"):
        for view in VIEWS:
            for working in (False, True):
                if working and not work_facts(ident)["active"]: continue      # nobody can be working on a closed one
                work_checked(f"work order, {state}, {who} in the {view} view, {'working on it' if working else 'not working on it'}",
                             work_page(ident, who, view, working), work_facts(ident), MAY[who], working)

# The table's rows, each named, so a row that stops matching says which.
at = lambda wo, who, view, working=False: work_shape(work_page(wo, who, view, working))[0]
people = [(w, v) for w in ("lars", "tina") for v in VIEWS]
check("work order table: closed shows no step, done or cancelled, for anyone in either view",
      [at(wo, w, v).step() for wo in (wo_done, wo_cancelled) for w in ("lars", "tina", "nobody") for v in VIEWS] == [None] * 12)
check("work order table: active, not working on it: Work on this, open or in progress, blocked or not",
      [at(wo, w, v).step() for wo in (wo_plain, wo_fix, wo_project, wo_going, wo_build) for w, v in people] == ["Work on this"] * 20)
check("work order table: active, working on it, nothing blocks closing: Close work order",
      [at(wo, w, v, True).step() for wo in (wo_plain, wo_fix, wo_going) for w, v in people] == ["Close work order"] * 12)
check("work order table: otherwise none (working on it, and something blocks closing)",
      [at(wo, w, v, True).step() for wo in (wo_project, wo_build) for w, v in people] == [None] * 8)
check("work order table: someone with no function has no step, working on it or not",
      [at(wo, "nobody", v, k).step() for wo in (wo_plain, wo_project) for v in VIEWS for k in (False, True)] == [None] * 8)
check("work order table: working on another work order is not working on this one",
      Shape(page(kit, f"/work/{wo_plain}")).step() == "Work on this")

# The folded lines keep the names the page used, and the page keeps its order.
PLAN = ["Add something it needs", "Add a host it builds", "Hold stock for it", "Borrow from other work", "Pair with a ticket"]
names = lambda s: [f["folds"][0] for f in s.forms if f["folds"]]
s = at(wo_plain, "lars", "warehouse")
check("work order: not working on it, each fold under Other changes is named as the page named that change before, closing last",
      names(s) == PLAN + ["Close it"], names(s))
check("work order: with nothing planned the page runs what it is, the step, Before it can close, Other changes",
      s.headings == ["Work on this", "Before it can close", "Other changes"], s.headings)
s = at(wo_plain, "lars", "warehouse", True)
check("work order: working on it with nothing blocking, closing is the step and is not also a fold, and stopping is folded",
      s.step() == "Close work order" and names(s) == ["Stop working on this"] + PLAN
      and [f["action"] for f in s.forms].count(f"/work/{wo_plain}/close") == 1, names(s))
check("work order: as the step, Close work order is the page's primary button; it is not marked danger there",
      [b["classes"] for b in s.buttons if b["words"] == "Close work order"] == [[]], [b for b in s.buttons if b["words"] == "Close work order"])
s = at(wo_project, "tina", "technician", True)
check("work order: working on it with something blocking, there is no step; stopping and closing are both folded, closing marked danger",
      s.step() is None and names(s) == ["Stop working on this"] + PLAN + ["Close it"]
      and [b["classes"] for b in s.buttons if b["words"] == "Close work order"] == [["danger"]], names(s))
h = work_page(wo_project, "lars", "warehouse")
s = Shape(h)
check("work order: a project's page runs the step, What it needs with What it builds and what is held under it, "
      "Before it can close, Other changes; four second-level headings",
      s.headings == ["Work on this", "What it needs", "Before it can close", "Other changes"]
      and "<h3>What it builds</h3>" in h and "<h3>Held and in carts</h3>" in h
      and h.index("<h2>What it needs</h2>") < h.index("<h3>What it builds</h3>") < h.index("<h3>Held and in carts</h3>")
      < h.index("<h2>Before it can close</h2>") < h.index("<h2>Other changes</h2>") < h.index("Everything done under it")
      and s.where("step") < s.where("table") < s.where("heading", "Before it can close") < s.where("heading", "Other changes"), s.order)
check("work order: What it needs is still its table, What it builds its list with one row linked and one not, and the blockers a list",
      '<th class="num">Needed</th>' in h and "W patch lead" in h and "Short is what is needed" in h
      and h.count("Host not yet received") == 1 and "Verified means installed" in h
      and all(f"<li>{b}</li>" in h.split("Before it can close")[1] for b in work_facts(wo_project)["blockers"])
      and len(work_facts(wo_project)["blockers"]) == 3, work_facts(wo_project)["blockers"])
check("work order: what is held and in carts is still told: the stock still held (one of the three went into the cart), and the cart that is its kit",
      f'2 W patch lead held in <a href="/bin/{w_loose_bin}">bin {w_loose_bin:06d}</a>' in h and f'<a href="/cart/{wo_cart}">Cart {wo_cart}</a>' in h, "")
h = work_page(wo_build, "lars", "warehouse")
check("work order: with targets and no lines, What it builds has the card's heading",
      Shape(h).headings == ["Work on this", "What it builds", "Before it can close", "Other changes"] and "What it needs" not in h, Shape(h).headings)
h = work_page(wo_going, "lars", "warehouse", True)
check("work order: with only stock held, Held and in carts has the card's heading",
      Shape(h).headings == ["Close work order", "Held and in carts", "Before it can close", "Other changes"]
      and "Nothing is outstanding. It can be closed as done." in h, Shape(h).headings)
top = lambda h: h[h.index("<h1>"):h.index("<h2>", h.index("<h1>"))]       # from the page's heading to its first section heading
h = work_page(wo_fix, "tina", "technician")
check("work order: a break-fix says which host it is about and which ticket it is paired with, in the facts, with no form",
      f'About <a href="/asset/{w_hosts[0]}">W server' in top(h) and '<a href="https://tickets.example/OPS-7" rel="noopener">jira OPS-7</a>' in top(h)
      and "<form" not in top(h) and 'name="key" value="OPS-7"' in h, top(h))
h = work_page(wo_plain, "tina", "technician")
check("work order: one not paired with a ticket names none, and offers pairing with empty fields",
      "Ticket:" not in top(h) and 'name="key" value=""' in h and "You are working on this" not in h, top(h))
h = work_page(wo_project, "tina", "technician", True)
check("work order: someone working on it is told so in the facts above the first heading",
      "<strong>You are working on this.</strong> Everything you scan is recorded under it." in top(h) and "<form" not in top(h), top(h))
h = work_page(wo_done, "lars", "warehouse")
s = Shape(h)
check("work order: a closed one still shows its plan and who closed it, with no Link in any row and nothing to change",
      s.headings == ["What it needs"] and "<h3>What it builds</h3>" in h and "Closed by lars" in top(h) and h.count("Host not yet received") == 1
      and "Before it can close" not in h and not s.forms and "Everything done under it" in h, s.order)
h = work_page(wo_cancelled, "nobody", "technician")
check("work order: a cancelled one with nothing planned is only what it is and its history",
      Shape(h).headings == [] and not Shape(h).forms and 'tag cancelled">cancelled' in h and "Read only" not in h, Shape(h).order)

# Someone with no function: the notice is where the step would be, and the plan's forms are not offered.
h = work_page(wo_project, "nobody", "warehouse")
s = Shape(h)
check("work order: someone with no function sees Read only above the plan, no Link in any row, and Work on this folded and secondary",
      s.order[s.where("notice")][1] == "Read only. You have no function yet." and s.where("notice") < s.where("table")
      and s.headings == ["What it needs", "Before it can close", "Other changes"] and "/target/" not in h
      and [(b["words"], b["classes"], b["fold"]) for b in s.buttons] == [("Work on this", ["secondary"], True)], s.order)
check("work order: none of the plan's lines is shown to someone with no function", not [n for n in PLAN + ["Close it"] if n in h], h)

# The forms still do what they did, from where they now are.
worker = browser("tina", "technician")
h, f = post(worker, f"/work/{wo_plain}/start", back=f"/work/{wo_plain}")
check("work order: the step still starts work on it, and the step is then to close it",
      "Working on work order" in f and Shape(h).step() == "Close work order", f)
h, f = post(worker, "/work/stop", back=f"/work/{wo_plain}")
check("work order: stopping from under Other changes still works, and the step is then to work on it",
      "No work order chosen." in f and Shape(h).step() == "Work on this", f)
h, f = post(worker, f"/work/{wo_plain}/line", back=f"/work/{wo_plain}", item=f"c:{w_cable}", qty="4")
check("work order: a folded change still works: a line is added, and What it needs appears",
      "Line added." in f and work_facts(wo_plain)["lines"] == 1 and "What it needs" in Shape(h).headings, f)
h, f = ticketed(worker, f"/work/{wo_plain}/link", back=f"/work/{wo_plain}", system="jira", key="OPS-9", url="")
check("work order: pairing with a ticket from under Other changes still works", work_facts(wo_plain)["ticket"] == "OPS-9" and "Ticket: jira OPS-9" in h, f)
h, f = post(worker, f"/target/{wo_targets[1]}/assign", back=f"/work/{wo_project}", code=f"AST:{w_hosts[0]}")
check("work order: Link in a row of What it builds still links a host, and the row then has no Link",
      not work_facts(wo_project)["unlinked"] and "/target/" not in h, f)
post(worker, f"/work/{wo_going}/start", back=f"/work/{wo_going}")
h, f = post(worker, f"/work/{wo_going}/close", back=f"/work/{wo_going}", outcome="done")
check("work order: the step still closes it as done, and the page then offers nothing",
      work_facts(wo_going)["state"] == "done" and not Shape(h).forms and Shape(h).step() is None, f)
h, f = post(worker, f"/work/{wo_build}/close", back=f"/work/{wo_build}", outcome="cancelled", force="1")
check("work order: closing from under Other changes still works, cancelled, with what was outstanding forced",
      work_facts(wo_build)["state"] == "cancelled" and not Shape(h).forms, f)


print("\nALL PASSED" if not fails else f"\n{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
