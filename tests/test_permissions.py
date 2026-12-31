"""Permissions: groups give functions in rooms. The check sits on the log."""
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
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <<< {str(detail)[:500]}"))
    if not cond: fails.append(name)

def sql(q, actor="ada"):
    with psycopg.connect(os.environ["INVENTORY_DSN"], autocommit=True) as conn:
        conn.execute("SELECT set_config('app.actor', %s, false)", (actor,))
        cur = conn.execute(q)
        return cur.fetchall() if cur.description else []
one = lambda q, actor="ada": sql(q, actor)[0][0]
def refused(q, actor):
    try:
        sql(q, actor); return ""
    except psycopg.Error as exc:
        return str(exc).splitlines()[0]

accounts.ensure("ada", admin=True)
accounts.ensure("tina", "lars", "lena", "enzo", "nobody")
with redirect_stdout(io.StringIO()):
    assert fleet_load.main(["load", os.path.join(HERE, "..", "docs", "fleet-load", "example"), "--as", "ada"]) == 0

def browser(user, role="warehouse"):
    c = inv.app.test_client()
    with c.session_transaction() as s:
        s["user"] = user; s["csrf"] = "t"; s["role"] = role
    return c
B = {n: browser(n, "technician" if n == "tina" else "warehouse") for n in ("ada", "tina", "lars", "lena", "enzo", "nobody")}

def post(who, url, back="/", **form):
    form["csrf"] = "t"
    r = B[who].post(url, data=form, follow_redirects=True, headers={"Referer": "http://localhost" + back})
    html = r.get_data(as_text=True)
    flash = [re.sub(r"<[^>]+>", "", f).strip() for f in re.findall(r'<p class="flash[^"]*"[^>]*>(.*?)</p>', html, re.S)]
    return html, " ".join(flash), r.request.path
page = lambda who, url: B[who].get(url).get_data(as_text=True)
ident = lambda where: one(f"SELECT id FROM assets WHERE {where}")
room = lambda name: one(f"SELECT id FROM locations WHERE name = '{name}'")
cage, stockroom = room("Colo A cage 1"), room("Stock room")
host, rack = ident("tag = 'SRV-0101'"), ident("tag = 'RK-0007'")
shelf = one("SELECT id FROM locations WHERE name = 'Shelf 1'")
drive_model = one("SELECT id FROM commodities WHERE name = 'Halden 3.84TB NVMe'")

# --- how an installation starts: nothing is narrowed
check("an installation starts with one group that covers everything everywhere",
      sql("SELECT name, everywhere, joins_new FROM groups WHERE name <> 'Administrators'") == [("Everyone", True, True)]
      and one("SELECT count(*) FROM group_functions WHERE function <> 'admin'") == 4)
check("every account is in it, including ones made later",
      one("SELECT count(*) FROM group_members m JOIN groups g ON g.id = m.group_id WHERE g.name = 'Everyone'") == 6)
check("so everyone may do everything, as before", all(one(f"SELECT may('tina', ARRAY['{f}'], {cage})")
                                                       for f in ("technician", "logistics", "lead", "engineer")))
h = page("tina", "/account")
check("a person can see what they may do and where", "What you can do" in h and "Field logistics" in h and "everywhere" in h)

# --- the groups page is the administrator's
check("only an administrator opens the groups page", B["tina"].get("/groups").status_code == 403
      and B["ada"].get("/groups").status_code == 200)
h, f, _ = post("tina", "/groups/save", name="Mine", where="everywhere", function="lead", member="tina")
check("someone who is not an administrator cannot make a group", one("SELECT count(*) FROM groups WHERE name = 'Mine'") == 0, f)
msg = refused("SELECT save_group(NULL, 'Mine', true, false, ARRAY['lead'], NULL, ARRAY['tina'])", "tina")
check("and the database refuses it too, not only the page", "only an administrator" in msg, msg)

# --- narrow it: four groups, by function and place
everyone = one("SELECT id FROM groups WHERE name = 'Everyone'")
h, f, _ = post("ada", "/groups/save", name="Cage technicians", where="rooms", room=str(cage), function="technician", member="tina")
check("an administrator makes a group for one room", "Group Cage technicians made" in f
      and sql("SELECT everywhere FROM groups WHERE name = 'Cage technicians'") == [(False,)], f)
post("ada", "/groups/save", name="Stock room logistics", where="rooms", room=str(stockroom), function="logistics", member="lars")
post("ada", "/groups/save", name="Leads", where="everywhere", function="lead", member="lena")
post("ada", "/groups/save", name="Engineers", where="everywhere", function="engineer", member="enzo")
h, f, _ = post("ada", "/groups/save", id=str(everyone), name="Everyone", where="everywhere", joins_new="yes")
check("and takes every function out of the group everyone is in", "Group Everyone saved" in f
      and one(f"SELECT count(*) FROM group_functions WHERE group_id = {everyone}") == 0
      and one(f"SELECT count(*) FROM group_members WHERE group_id = {everyone}") == 0, f)
check("each change to a group is on the log, with what it now gives",
      one("SELECT count(*) FROM movements WHERE kind = 'group_changed'") == 5
      and "Cage technicians made: technician; in Colo A cage 1; members tina" in
      one("SELECT note FROM movements WHERE kind = 'group_changed' ORDER BY id LIMIT 1"),
      sql("SELECT note FROM movements WHERE kind = 'group_changed' ORDER BY id"))
h = page("ada", "/groups")
check("the groups page points out who can now do nothing", "nobody</strong> is read only" in h, re.findall(r"Worth a look.*?</section>", h, re.S))
check("and what nobody holds in a room", re.search(r"In <strong>Stock room</strong>, nobody holds: technician", h) is not None
      and re.search(r"In <strong>Colo A cage 1</strong>, nobody holds: field logistics", h) is not None,
      re.findall(r"In <strong>.*?</p>", h))
h = page("tina", "/account")
check("a technician now sees one function, in one room", "Technician" in h and "Colo A cage 1" in h
      and "Field logistics" not in h and "everywhere" not in h)
check("someone in no group is told they can only look", "<strong>Read only.</strong> You have no function yet." in page("nobody", "/account"))

# --- reading is open to all
for who in ("nobody", "tina"):
    codes = [B[who].get(u).status_code for u in ("/", "/locations", f"/loc/{stockroom}", f"/asset/{host}", "/reviews",
                                                 "/base-models", "/dashboard", "/history", "/job")]
    check(f"{who} can still read every page", codes == [200] * 9, codes)

# --- a page offers only what the person may do --------------------------------
def offers(who, url, *actions):
    h = page(who, url)
    return [f'action="{a}"' in h for a in actions], h
bin0 = one("SELECT bin_id FROM assets WHERE serial = 'HD3A7003'")
loose = one("SELECT b.id FROM bins b JOIN commodities c ON c.id = b.commodity_id WHERE c.tracking = 'quantity'")
spare0 = ident("serial = 'HD3A7003'")
got, h = offers("lars", f"/loc/{stockroom}", f"/loc/{stockroom}/child", f"/loc/{stockroom}/rename")
check("field logistics is offered changes to a room they cover", got == [True, True] and "Read only" not in h, got)
got, h = offers("lars", f"/loc/{cage}", f"/loc/{cage}/child", f"/loc/{cage}/rename")
check("but not to one they do not, and the page says why",
      got == [False, False] and "<strong>Read only.</strong> Needs field logistics in Colo A cage 1.</p>" in h, got)
check("the room itself is still all there to read", "Row 3" in h and "Data eradication" in h)
got, h = offers("nobody", f"/loc/{stockroom}", f"/loc/{stockroom}/child")
check("someone with no function is offered nothing on a room", got == [False] and "Read only" in h)
got, h = offers("lars", "/locations", "")
check("adding a room is not offered to a group that covers named rooms", "Add room" not in h and "needs field logistics everywhere" in h)
got, h = offers("lars", f"/bin/{loose}", f"/bin/{loose}/add", f"/bin/{loose}/pick")
check("field logistics is offered stock changes and picking on a bin in their room", got == [True, True], got)
got, h = offers("tina", f"/bin/{loose}", f"/bin/{loose}/add", f"/bin/{loose}/pick")
check("a technician who does not cover that room is offered nothing there", got == [False, False], got)
got, h = offers("nobody", f"/bin/{loose}", f"/bin/{loose}/add", f"/bin/{loose}/pick")
check("someone with no function is offered neither, and is told why", got == [False, False]
      and "Needs field logistics or technician in Stock room." in h, got)
part = ident("serial = 'KS9F5001'")
got, h = offers("tina", f"/asset/{part}", f"/asset/{part}/to-cart", f"/asset/{part}/condition")
check("a technician is offered pulling a part from a host in a room they cover", got == [True, True], got)
got, h = offers("tina", f"/asset/{spare0}", f"/asset/{spare0}/install", f"/asset/{spare0}/to-cart")
check("but nothing on a spare in a room they do not cover", got == [False, False], got)
got, h = offers("lars", f"/asset/{spare0}", f"/asset/{spare0}/install", f"/asset/{spare0}/to-cart", f"/asset/{spare0}/dispose", f"/asset/{spare0}/tag")
check("field logistics is offered moving, disposal and its details, but not installing", got == [False, True, True, True], got)
got, h = offers("lars", f"/asset/{host}", f"/asset/{host}/to-cart", f"/asset/{host}/condition", f"/asset/{host}/tag")
check("and nothing on a host in a room they do not cover", got == [False, False, False]
      and "<strong>Read only.</strong> You have no function in Colo A cage 1." in h and "Installed in it" in h, got)
got, h = offers("lena", f"/asset/{spare0}", f"/asset/{spare0}/to-cart", f"/asset/{spare0}/install", f"/asset/{spare0}/tag")
check("a lead can correct an item's details but is not offered moving it", got == [False, False, True], got)
got, h = offers("lena", "/job", "/job/host")
check("starting a job is offered to technicians only", got == [False] and "Needs technician." in h
      and offers("tina", "/job", "/job/host")[0] == [True], got)
got, h = offers("lena", "/carts", "/carts")
check("opening a cart is offered to technicians and field logistics", 'Open a new cart' not in h and 'Open a new cart' in page("lars", "/carts"))
got, h = offers("tina", "/setup", "/setup/class")
check("the catalogue of classes is offered to engineers only", got == [False] and "Needs engineer." in h
      and offers("enzo", "/setup", "/setup/class")[0] == [True], got)

# --- technician: the right function, in the right room
spare = ident("serial = 'HD3A7003'")
wo = one("SELECT open_work_order('break_fix', 'drive', %s::bigint)" % host, "tina")
B["tina"].get(f"/job/{wo}")
h, f, _ = post("tina", f"/job/{wo}/swap", back=f"/job/{wo}", **{"out": "HD3A7001", "in": "HD3A7003"})
check("a technician cannot take a part from a room they have no rights in",
      "Not allowed. Needs technician or field logistics in Stock room." in f and one(f"SELECT status FROM assets WHERE id = {spare}") == "in_stock", f)
check("and the refused change left nothing half done", one("SELECT count(*) FROM host_changes WHERE work_order_id = %s" % wo) == 0
      and one(f"SELECT parent_asset_id FROM assets WHERE serial = 'HD3A7001'") == host,
      (sql("SELECT kind, work_order_id FROM host_changes"), one(f"SELECT parent_asset_id FROM assets WHERE serial = 'HD3A7001'"), host))
h, f, _ = post("ada", "/groups/save", id=str(one("SELECT id FROM groups WHERE name = 'Cage technicians'")), name="Cage technicians",
               where="rooms", room=[str(cage), str(stockroom)], function="technician", member="tina")
h, f, _ = post("tina", f"/job/{wo}/swap", back=f"/job/{wo}", **{"out": "HD3A7001", "in": "HD3A7003"})
check("given the stock room as well, the same swap goes through", "Recorded as a repair" in f, f)
got, h = offers("tina", f"/bin/{loose}", f"/bin/{loose}/add", f"/bin/{loose}/pick")
check("and the stock room's bins now offer the technician picking, not stock changes", got == [False, True], got)
msg = refused(f"SELECT receive_asset({drive_model}, 'new-1', (SELECT bin_id FROM assets WHERE serial = 'HD3A7002' LIMIT 1))", "tina")
bin1 = one("INSERT INTO bins (location_id) VALUES (%s) RETURNING id" % shelf, "lars")
msg = refused(f"SELECT receive_asset({drive_model}, 'new-1', {bin1})", "tina")
check("a technician cannot receive stock: that is field logistics", "Not allowed. Needs field logistics in Stock room." in msg, msg)
msg = refused("INSERT INTO locations (kind, name, parent_id) VALUES ('shelf', 'Shelf 9', %s)" % stockroom, "tina")
check("or make a place", "field logistics" in msg, msg)

# --- field logistics: stock, in their room only
new = one(f"SELECT receive_asset({drive_model}, 'new-1', {bin1})", "lars")
check("field logistics receives into their own room", one(f"SELECT status FROM assets WHERE id = {new}") == "in_stock")
msg = refused("INSERT INTO locations (kind, name, parent_id) VALUES ('row', 'Row 9', %s)" % cage, "lars")
check("but cannot make a place in a room they do not cover", "Needs field logistics in Colo A cage 1." in msg, msg)
msg = refused(f"SELECT install_asset({new}, {host}, 'Bay 2')", "lars")
check("and cannot put a part into a host: that is a technician's", "Needs technician in" in msg
      and one(f"SELECT status FROM assets WHERE id = {new}") == "in_stock", msg)
h, f, _ = post("lars", f"/bin/{bin1}/receive", back=f"/bin/{bin1}", serial="new-2")
check("the same rules hold through the app", "Received as asset" in f, f)
h, f, _ = post("tina", f"/bin/{bin1}/receive", back=f"/bin/{bin1}", serial="new-3")
check("with the refusal shown in plain words", f == "Not allowed. Needs field logistics in Stock room.", f)

# --- lead and engineer
nic = one("INSERT INTO commodities (name, tracking) VALUES ('Mystery NIC', 'serialized') RETURNING id")
cls = one("INSERT INTO part_classes (name) VALUES ('Network card') RETURNING id")
sql(f"INSERT INTO part_class_members (part_class_id, commodity_id) VALUES ({cls}, {nic})")
nicbin = one("INSERT INTO bins (location_id) VALUES (%s) RETURNING id" % shelf, "lars")
card = one(f"SELECT receive_asset({nic}, 'nic-1', {nicbin}, 'used')", "lars")
sql(f"SELECT set_config('app.work_order', '{wo}', false); SELECT install_asset({card}, {host}, 'PCIe 2')", "tina")
rid = one("SELECT id FROM host_reviews WHERE state = 'open'")
check("a technician's change still opens a review, which needs no function of its own", rid is not None)
import json
keys = [r[0] for r in sql(f"SELECT diff_key FROM host_differences WHERE asset_id = {host}")]
decision = json.dumps({k: "base_model" for k in keys})
got, h = offers("enzo", "/reviews", f"/reviews/{rid}/decide")
check("a review is shown to all but offered for decision only to a lead where the host is",
      got == [False] and "Needs lead where the host is" in h and "Mystery NIC" in h
      and offers("lena", "/reviews", f"/reviews/{rid}/decide")[0] == [True], got)
for who in ("lars", "enzo"):
    msg = refused(f"SELECT decide_review({rid}, '{decision}'::jsonb, 'ok', NULL, 'With card')", who)
    check(f"{who} cannot decide a review: that is a lead's", "Not allowed. Needs lead" in msg and one("SELECT state FROM host_reviews WHERE id = %s" % rid) == "open", msg)
sql(f"SELECT decide_review({rid}, '{decision}'::jsonb, 'runs with a card', NULL, 'With card')", "lena")
check("a lead decides it", one(f"SELECT state FROM host_reviews WHERE id = {rid}") == "accepted")
b_from, b_to = sql("SELECT from_base_model_id, to_base_model_id FROM steps_waiting")[0]
got, h = offers("lars", "/reviews", f"/steps/{b_from}/{b_to}/confirm")
check("a change between base models is shown to all but offered only to an engineer",
      got == [False] and "Needs engineer." in h
      and offers("enzo", "/reviews", f"/steps/{b_from}/{b_to}/confirm")[0] == [True], got)
for who in ("tina", "lars"):
    msg = refused(f"SELECT confirm_step({b_from}, {b_to}, 'fine')", who)
    check(f"{who} cannot confirm a change between base models: that is an engineer's", msg.endswith("Not allowed. Needs engineer."), msg)
sql(f"SELECT confirm_step({b_from}, {b_to}, 'supported')", "enzo")
check("an engineer confirms it", one("SELECT count(*) FROM steps_waiting") == 0)
h, f, _ = post("tina", "/setup/class", name="Sneaky class")
check("the catalogue of classes, which writes no log entry, is checked by the app",
      f == "Not allowed. Needs engineer." and one("SELECT count(*) FROM part_classes WHERE name = 'Sneaky class'") == 0, f)
h, f, _ = post("enzo", "/setup/class", name="GPU")
check("and open to an engineer", one("SELECT count(*) FROM part_classes WHERE name = 'GPU'") == 1, f)

# --- the room's rule is an administrator's, now in the database too
msg = refused(f"UPDATE locations SET wipe_required = false WHERE id = {cage}", "lena")
check("the database refuses a change to a room's eradication rule by anyone but an administrator",
      "only an administrator" in msg and one(f"SELECT wipe_required FROM locations WHERE id = {cage}") is True, msg)
sql(f"UPDATE locations SET wipe_required = false WHERE id = {cage}", "ada")
check("and takes it from an administrator", one(f"SELECT wipe_required FROM locations WHERE id = {cage}") is False)

# --- an administrator has no functions by being one
msg = refused(f"SELECT receive_asset({drive_model}, 'adm-1', {bin1})", "ada")
check("an administrator in no group with functions cannot change stock either", "Not allowed. Needs field logistics in Stock room." in msg, msg)

# --- what is not an account is not checked
check("the server console and scheduled jobs are not held to groups",
      one(f"SELECT receive_asset({drive_model}, 'sys-1', {bin1})", "server console") is not None)

# --- groups: the rest of their rules
msg = refused("SELECT save_group(NULL, 'Leads', true, false, ARRAY['lead'], NULL, NULL)", "ada")
check("two groups cannot share a name", "already a group called" in msg, msg)
msg = refused("SELECT save_group(NULL, 'X', false, false, ARRAY['owner'], NULL, NULL)", "ada")
check("a function that does not exist is refused", "is not a function" in msg, msg)
msg = refused(f"SELECT save_group(NULL, 'X', false, false, ARRAY['lead'], ARRAY[{shelf}]::bigint[], NULL)", "ada")
check("a group covers rooms, not shelves", "not a room" in msg, msg)
msg = refused("SELECT save_group(NULL, 'X', false, false, ARRAY['lead'], NULL, ARRAY['ghost'])", "ada")
check("a member must be an account", "no account called ghost" in msg, msg)
accounts.ensure("newcomer")
check("a new account joins the groups marked for it, and only those",
      sql("SELECT g.name FROM group_members m JOIN groups g ON g.id = m.group_id WHERE m.account = 'newcomer'") == [("Everyone",)])
newroom = one("INSERT INTO locations (kind, name) VALUES ('room', 'Colo B cage 4') RETURNING id", "server console")
check("a group that covers everywhere covers a room made later; one that names rooms does not",
      one(f"SELECT may('lena', ARRAY['lead'], {newroom})") is True and one(f"SELECT may('tina', ARRAY['technician'], {newroom})") is False)
leads = one("SELECT id FROM groups WHERE name = 'Leads'")
h, f, _ = post("ada", f"/groups/{leads}/delete", back="/groups")
check("removing a group takes away what it gave", "Group Leads removed" in f and one(f"SELECT may('lena', ARRAY['lead'])") is False
      and "Leads removed" in one("SELECT note FROM movements WHERE kind = 'group_changed' ORDER BY id DESC LIMIT 1"), f)
h = page("ada", "/accounts")
check("the accounts page shows each person's groups", "Cage technicians" in h and "Engineers" in h)

# ===========================================================================
# Administration is a function a group gives (docs/plans/admin-and-engineer.md,
# task A). The checks are named after that plan's "What done looks like".
# ===========================================================================
admins = one("SELECT id FROM groups WHERE name = 'Administrators'")
members_of = lambda gid: [r[0] for r in sql(f"SELECT account FROM group_members WHERE group_id = {gid} ORDER BY account")]

# --- admin 3: in a group that gives it, an account administers at once; out of it, not
check("admin 3: someone in no group that gives administration does not administer",
      one("SELECT is_admin('tina')") is False and B["tina"].get("/groups").status_code == 403)
h, f, _ = post("ada", "/groups/save", name="Night admins", where="rooms", room=str(cage), function="admin", member="tina")
night = one("SELECT id FROM groups WHERE name = 'Night admins'")
check("admin 3: put in a group that gives administration, an account administers at once",
      "Group Night admins made" in f and one("SELECT is_admin('tina')") is True, f)
check("admin 3: and a browser already signed in is let in without signing in again",
      [B["tina"].get(u).status_code for u in ("/groups", "/accounts")] == [200, 200])
check("admin 3: the change to the group is on the log as a group change",
      sql("SELECT actor, kind, note FROM movements ORDER BY id DESC LIMIT 1")
      == [("ada", "group_changed", "Night admins made: administration; in Colo A cage 1; members tina")],
      sql("SELECT actor, kind, note FROM movements ORDER BY id DESC LIMIT 1"))

# --- admin 4: the group's rooms do not limit administration
was = one(f"SELECT wipe_required FROM locations WHERE id = {stockroom}")
sql(f"UPDATE locations SET wipe_required = NOT wipe_required WHERE id = {stockroom}", "tina")
check("admin 4: a group that covers one room gives administration in every room",
      sql(f"SELECT room_id FROM group_rooms WHERE group_id = {night}") == [(cage,)]
      and one(f"SELECT wipe_required FROM locations WHERE id = {stockroom}") is (not was))
sql("SELECT set_setting('allow_self_review', 'true'); SELECT set_setting('allow_self_review', 'false')", "tina")
check("admin 4: and for what is in no room at all, such as a setting",
      one("SELECT count(*) FROM movements WHERE kind = 'setting_changed' AND actor = 'tina'") == 2)
check("admin 4: a group that covers no rooms gives it too",
      one(f"SELECT NOT everywhere FROM groups WHERE id = {admins}") is True
      and one(f"SELECT count(*) FROM group_rooms WHERE group_id = {admins}") == 0 and one("SELECT is_admin('ada')") is True)

# --- administration is not one of the four work functions
h, f, _ = post("ada", "/groups/save", id=str(night), name="Night admins", where="rooms", room=str(cage), function="admin", member="nobody")
check("admin 3: taken out of the group, it ends at once",
      "Group Night admins saved" in f and one("SELECT is_admin('tina')") is False and one("SELECT is_admin('nobody')") is True, f)
check("admin 3: and the browser still signed in is shut out at once",
      [B["tina"].get(u).status_code for u in ("/groups", "/accounts")] == [403, 403] and B["tina"].get("/").status_code == 200)
msg = refused(f"UPDATE locations SET wipe_required = NOT wipe_required WHERE id = {stockroom}", "tina")
check("admin 3: the database stops taking an administrator's change from them too", "only an administrator" in msg, msg)
check("admin 4: administration gives none of the four work functions, in the group's room or anywhere",
      one(f"SELECT may('nobody', ARRAY['technician', 'logistics', 'lead', 'engineer'], {cage})") is False
      and one("SELECT may('nobody', ARRAY['technician', 'logistics', 'lead', 'engineer'])") is False
      and one("SELECT count(*) FROM account_rights WHERE account = 'nobody'") == 0)
msg = refused("INSERT INTO locations (kind, name, parent_id) VALUES ('row', 'Row 8', %s)" % cage, "nobody")
got, h = offers("nobody", f"/loc/{cage}", f"/loc/{cage}/child", f"/loc/{cage}/rename")
check("admin 4: so someone who only administers is refused work, and is not offered it",
      "Not allowed. Needs field logistics in Colo A cage 1." in msg and got == [False, False]
      and "<strong>Read only.</strong> Needs field logistics in Colo A cage 1.</p>" in h, (msg, got))

# --- admin 8: what the three pages show
h = page("ada", "/groups")
check("admin 8: the groups page offers Administration beside the four functions",
      h.count('name="function" value="admin"') == h.count('name="function" value="lead"') > 0 and "<strong>Administration</strong>" in h)
check("admin 8: with a line saying it covers the whole installation and ignores rooms",
      "Covers the whole installation and ignores the rooms below." in h)
check("admin 8: and shows it on a group that gives it",
      re.search(r"<h2>Night admins</h2>\s*<p>\s*<span class=\"tag within\">Administration</span>", h) is not None
      and "Administration covers the whole installation, whatever rooms this group covers." in h)
h = page("nobody", "/account")
check("admin 8: the account page says Administer: the whole installation",
      "Administer: the whole installation" in h and "<strong>Read only.</strong> You have no function yet." in h)
check("admin 8: and does not say it to someone who does not administer", "Administer:" not in page("tina", "/account"))
h = page("ada", "/accounts")
check("admin 8: the accounts page shows who administers and through which group",
      '<span class="tag">administrator</span> through Administrators' in h
      and '<span class="tag">administrator</span> through Night admins' in h
      and h.count('<span class="tag">administrator</span>') == 2, re.findall(r"administrator</span>[^<]*", h))
h, f, _ = post("ada", "/accounts/lena/set", back="/accounts", change="admin")
check("admin 8: its control makes an administrator, through the group that gives only administration",
      f == "lena is now an administrator." and one("SELECT is_admin('lena')") is True and "lena" in members_of(admins)
      and sql("SELECT kind, note FROM movements ORDER BY id DESC LIMIT 1") == [("account_changed", "lena: made an administrator")], f)
h, f, _ = post("ada", "/accounts/lena/set", back="/accounts", change="not_admin")
check("admin 8: and takes administration away again",
      f == "lena is no longer an administrator." and one("SELECT is_admin('lena')") is False and "lena" not in members_of(admins)
      and sql("SELECT kind, note FROM movements ORDER BY id DESC LIMIT 1") == [("account_changed", "lena: no longer an administrator")], f)

# a group that takes new accounts and gives administration: allowed, asked about first
n = one("SELECT count(*) FROM movements")
h, f, where = post("ada", "/groups/save", name="Open door", where="everywhere", function=["admin", "lead"], joins_new="yes")
check("admin 8: a group that takes new accounts and would give Administration is not saved at first",
      one("SELECT count(*) FROM groups WHERE name = 'Open door'") == 0 and one("SELECT count(*) FROM movements") == n)
check("admin 8: the page warns that every new account would administer, and offers to save anyway",
      "<strong>Not saved yet.</strong> Open door would give Administration and take each new account." in h
      and "Every account made from now on would be an administrator of the whole installation." in h
      and "<button>Save anyway</button>" in h and 'name="confirmed" value="yes"' in h
      and all(f'name="{k}" value="{v}"' in h for k, v in (("name", "Open door"), ("function", "admin"), ("function", "lead"),
                                                            ("joins_new", "yes"), ("where", "everywhere"))), h[-900:])
h, f, _ = post("ada", "/groups/save", name="Open door", where="everywhere", function=["admin", "lead"], joins_new="yes", confirmed="yes")
door = one("SELECT id FROM groups WHERE name = 'Open door'")
accounts.ensure("walkin")
check("admin 8: saved anyway, it is allowed, and every new account administers",
      "Group Open door made" in f and one("SELECT is_admin('walkin')") is True, f)
check("admin 8: the groups page says so on that group", "Every new account joins this group, so every new account administers." in page("ada", "/groups"))
h, f, _ = post("ada", "/groups/save", id=str(door), name="Open door", where="everywhere", function=["admin", "lead"], joins_new="yes", member="walkin")
check("admin 8: a group already saved that way is not asked about again", "Group Open door saved" in f, f)
h, f, _ = post("ada", "/groups/save", name="Plain", where="everywhere", function="admin")
check("admin 8: a group that gives Administration and takes no new accounts is saved without a question", "Group Plain made" in f, f)
sql(f"SELECT delete_group({door}); SELECT delete_group((SELECT id FROM groups WHERE name = 'Plain'))")

# --- admin 6: a mixed group is the groups page's to change
ops = one("SELECT save_group(NULL, 'Ops', true, false, ARRAY['admin', 'logistics'], NULL, ARRAY['lars'])")
check("admin 6: a group may give administration and other functions together",
      one("SELECT is_admin('lars')") is True and one(f"SELECT may('lars', ARRAY['logistics'], {cage})") is True)
msg = refused("SELECT set_account('lars', NULL, false)", "ada")
check("admin 6: set_account will not take administration from someone who has it through a mixed group, and names the group",
      msg == "lars administers through the group Ops, which gives other functions too; change that group on the Groups page"
      and one("SELECT is_admin('lars')") is True, msg)
sql(f"INSERT INTO group_members (group_id, account) VALUES ({admins}, 'lars')")
n = one("SELECT count(*) FROM movements")
h, f, _ = post("ada", "/accounts/lars/set", back="/accounts", change="not_admin")
check("admin 6: in a plain group as well, the refusal changes nothing, and the page gives it in plain words",
      f == "Lars administers through the group Ops, which gives other functions too; change that group on the Groups page."
      and "lars" in members_of(admins) and "lars" in members_of(ops) and one("SELECT count(*) FROM movements") == n, f)
h = page("ada", "/accounts")
check("admin 6: the accounts page says where the fix is instead of offering what would be refused",
      "Administers through Ops, which gives other functions too." in h
      and '<span class="tag">administrator</span> through Administrators, Ops' in h, re.findall(r"administrator</span>[^<]*", h))

# --- admin 7: create_account(p_admin => true)
sql("SELECT create_account('zoe', 'x', true)")
check("admin 7: create_account(p_admin => true) makes an administrator",
      one("SELECT is_admin('zoe')") is True
      and sql("SELECT actor, kind, note FROM movements ORDER BY id DESC LIMIT 1") == [("ada", "account_created", "zoe, an administrator")])
check("admin 7: in the lowest-numbered group that gives administration and nothing else, not a mixed one",
      "zoe" in members_of(admins) and "zoe" not in members_of(ops) and "zoe" not in members_of(night) and admins < night)
sql("SELECT create_account('yan', 'x')")
check("admin 7: without it, the new account does not administer", one("SELECT is_admin('yan')") is False)

# --- admin 5: there is always an administrator
h, f, _ = post("ada", f"/groups/{ops}/delete", back="/groups")
check("admin 5: while someone else administers, a group that gives administration can be removed",
      "Group Ops removed" in f and one("SELECT is_admin('lars')") is True, f)
sql(f"SELECT delete_group({night}); SELECT set_account('lars', NULL, false); SELECT set_account('zoe', false)")
check("admin 6: with the mixed group gone, set_account takes administration away",
      one("SELECT is_admin('lars')") is False and "lars" not in members_of(admins))
check("admin 5: an account that is switched off does not administer, though it is in the group",
      members_of(admins) == ["ada", "zoe"] and one("SELECT is_admin('zoe')") is False
      and sql("SELECT name FROM accounts WHERE is_admin(name)") == [("ada",)])
n = one("SELECT count(*) FROM movements")
only = "ada is the only administrator; make someone else one first"
nobody_left = ("that would leave nobody administering: Administrators is the only group that gives administration to an "
               "account that can sign in. Give administration to someone through another group first")
msg = refused("SELECT set_account('ada', NULL, false)", "ada")
check("admin 5: the last administrator cannot give administration up through set_account, and is told why", msg == only, msg)
msg = refused("SELECT set_account('ada', false)", "ada")
check("admin 5: or be switched off", msg == only, msg)
msg = refused(f"SELECT save_group({admins}, 'Administrators', false, false, ARRAY['lead'], NULL, ARRAY['ada', 'zoe'])", "ada")
check("admin 5: the last group that gives administration cannot have it taken out of its functions", msg == nobody_left, msg)
msg = refused(f"SELECT save_group({admins}, 'Administrators', false, false, ARRAY['admin'], NULL, ARRAY[]::text[])", "ada")
check("admin 5: or lose its last member", msg == nobody_left, msg)
msg = refused(f"SELECT save_group({admins}, 'Administrators', false, false, ARRAY['admin'], NULL, ARRAY['zoe'])", "ada")
check("admin 5: or be left with only members who are switched off", msg == nobody_left, msg)
msg = refused(f"SELECT delete_group({admins})", "ada")
check("admin 5: or be removed", msg == nobody_left, msg)
h, f, _ = post("ada", f"/groups/{admins}/delete", back="/groups")
check("admin 5: the groups page gives the refusal in plain words", f == "That would leave nobody administering: " + nobody_left.split(": ", 1)[1] + ".", f)
h, f, _ = post("ada", "/groups/save", id=str(admins), name="Administrators", where="rooms", member="ada")
check("admin 5: for a save as for a removal", f.startswith("That would leave nobody administering: Administrators is the only group"), f)
check("admin 5: every one of those refusals left things as they were",
      one("SELECT is_admin('ada')") is True and members_of(admins) == ["ada", "zoe"]
      and sql(f"SELECT function FROM group_functions WHERE group_id = {admins}") == [("admin",)]
      and one("SELECT active FROM accounts WHERE name = 'ada'") is True and one("SELECT count(*) FROM movements") == n)
sql("SELECT set_account('zoe', true)")
sql("SELECT set_account('ada', NULL, false)")
check("admin 5: once someone else administers, the same change goes through",
      one("SELECT is_admin('zoe')") is True and one("SELECT is_admin('ada')") is False and B["ada"].get("/groups").status_code == 403)
msg = refused("SELECT set_account('zoe', false)", "zoe")
check("admin 5: and the rule now holds for whoever is left", msg == "zoe is the only administrator; make someone else one first", msg)

# ===========================================================================
# The engineer's scope, by part and by model (docs/plans/admin-and-engineer.md,
# task B). The checks are named after that plan's "What done looks like".
# ===========================================================================
console = "server console"       # not an account, so nothing it does is checked
accounts.ensure("dora", "mel", "bo", "una")
for n in ("zoe", "dora", "mel", "bo", "una"):
    B[n] = browser(n)
with B["zoe"].session_transaction() as signed_in:     # zoe was switched off and on, which signed her other browsers out
    signed_in["epoch"] = one("SELECT session_epoch FROM accounts WHERE name = 'zoe'")
sql("SELECT save_group(NULL, 'Leads', true, false, ARRAY['lead'], NULL, ARRAY['lena'])", "zoe")

# Two host models, each with a base model, and seven hosts that match theirs.
storage = one("INSERT INTO commodities (name, tracking, height_units) VALUES ('Storage server', 'serialized', 2) RETURNING id", console)
compute = one("INSERT INTO commodities (name, tracking, height_units) VALUES ('Compute server', 'serialized', 1) RETURNING id", console)
drive_c = one("INSERT INTO commodities (name, tracking) VALUES ('Scope drive', 'serialized') RETURNING id", console)
dimm_c = one("INSERT INTO commodities (name, tracking) VALUES ('Scope DIMM', 'serialized') RETURNING id", console)
drives = one("INSERT INTO part_classes (name) VALUES ('drives') RETURNING id", console)
memory = one("INSERT INTO part_classes (name) VALUES ('memory') RETURNING id", console)
sql(f"INSERT INTO part_class_members VALUES ({drives}, {drive_c}), ({memory}, {dimm_c})", console)
st_v1 = one(f"INSERT INTO base_models (commodity_id, name) VALUES ({storage}, 'Storage v1') RETURNING id", console)
cp_v1 = one(f"INSERT INTO base_models (commodity_id, name) VALUES ({compute}, 'Compute v1') RETURNING id", console)
sql(f"""INSERT INTO base_model_requirements (base_model_id, part_class_id, expected_count)
        VALUES ({st_v1}, {drives}, 1), ({st_v1}, {memory}, 1), ({cp_v1}, {drives}, 1);
        SELECT accept_model({st_v1}, {drives}, {drive_c}, 'Acme', 'D1'), accept_model({st_v1}, {memory}, {dimm_c}),
               accept_model({cp_v1}, {drives}, {drive_c}, 'Acme', 'D1')""", console)
new_bin = lambda: one(f"INSERT INTO bins (location_id) VALUES ({shelf}) RETURNING id", console)
host_bin, drive_bin, dimm_bin, cp_bin = new_bin(), new_bin(), new_bin(), new_bin()
count = [0]
def fit(into, what, vendor_model="D1"):
    """Put one more drive or DIMM into a host."""
    count[0] += 1
    if what == "drive":
        part = one(f"SELECT receive_asset({drive_c}, 'scope-d{count[0]}', {drive_bin}, 'new', NULL, 'Acme', '{vendor_model}')", console)
    else:
        part = one(f"SELECT receive_asset({dimm_c}, 'scope-m{count[0]}', {dimm_bin})", console)
    sql(f"SELECT install_asset({part}, {into}, 'Slot {count[0]}')", console)
def a_host(serial, model, base, where, *parts):
    h = one(f"SELECT receive_asset({model}, '{serial}', {where})", console)
    sql(f"SELECT install_asset({h}, {rack}, p_unit => {16 + 2 * count[0]})", console)
    sql(f"SELECT set_host_base({h}, {base})", console)
    for what in parts:
        fit(h, what)
    return h
def step_from(h, name):
    """The lead decides the review open on a host as a new base model. The step to it then waits."""
    review = one(f"SELECT id FROM host_reviews WHERE host_asset_id = {h} AND state = 'open'")
    said = json.dumps({k: "base_model" for (k,) in sql(f"SELECT diff_key FROM host_differences WHERE asset_id = {h}")})
    sql(f"SELECT decide_review({review}, '{said}'::jsonb, 'scope test', NULL, '{name}')", "lena")
    return sql(f"""SELECT s.from_base_model_id, s.to_base_model_id FROM base_model_steps s
                   JOIN base_models b ON b.id = s.to_base_model_id WHERE b.name = '{name}' AND s.status = 'provisional'""")[0]
st = [a_host(f"ST-{n}", storage, st_v1, host_bin, "drive", "dimm") for n in range(1, 7)]
cp = a_host("CP-1", compute, cp_v1, cp_bin, "drive")
check("engineer: the hosts made for these checks match their base models, so no review is open",
      one("SELECT count(*) FROM host_reviews WHERE state = 'open'") == 0
      and one(f"SELECT count(*) FROM assets WHERE id IN ({', '.join(map(str, st + [cp]))}) AND fingerprint_matched_at IS NOT NULL") == 7)
fit(st[0], "drive");                      s_drives = step_from(st[0], "Storage 2 drives")
fit(st[1], "dimm");                       s_memory = step_from(st[1], "Storage 2 memory")
fit(st[2], "drive"); fit(st[2], "dimm");  s_both = step_from(st[2], "Storage 2 of each")
fit(cp, "drive");                         s_compute = step_from(cp, "Compute 2 drives")
# a drive of a model not accepted, swapped in for the one that was: counts stay as they were
sql(f"SELECT asset_to_bin((SELECT id FROM assets WHERE parent_asset_id = {st[3]} AND commodity_id = {drive_c}), {drive_bin})", console)
fit(st[3], "drive", "D2");                s_same = step_from(st[3], "Storage other drive")
fit(st[4], "drive"); fit(st[4], "drive"); s_three = step_from(st[4], "Storage 3 drives")
fit(st[5], "dimm"); fit(st[5], "dimm");   s_mem3 = step_from(st[5], "Storage 3 memory")
changed = lambda s: sorted(r[0] for r in sql(f"SELECT pc.name FROM step_parts({s[0]}, {s[1]}) c JOIN part_classes pc ON pc.id = c"))
steps = {"drives": s_drives, "memory": s_memory, "both": s_both, "compute": s_compute, "same": s_same, "three": s_three,
         "mem3": s_mem3}
check("engineer: seven real steps wait, each proposed by a lead's decision in a review",
      one("SELECT count(*) FROM steps_waiting WHERE proposed_by = 'lena'") == 7
      and [changed(s) for s in steps.values()] == [["drives"], ["memory"], ["drives", "memory"], ["drives"], [], ["drives"], ["memory"]]
      and sql("SELECT DISTINCT host_model FROM steps_waiting ORDER BY 1") == [("Compute server",), ("Storage server",)],
      [changed(s) for s in steps.values()])
may_e = lambda who, s: one(f"SELECT may_engineer('{who}', {s[0]}, {s[1]})")
why = lambda who, s: one(f"SELECT engineer_refusal('{who}', {s[0]}, {s[1]})")
status = lambda s: one(f"SELECT status FROM base_model_steps WHERE from_base_model_id = {s[0]} AND to_base_model_id = {s[1]}")
confirm = lambda who, s: refused(f"SELECT confirm_step({s[0]}, {s[1]}, 'ok')", who)
reject = lambda who, s: refused(f"SELECT reject_step({s[0]}, {s[1]}, 'not supported')", who)
scope_rows = lambda gid: (sorted(r[0] for r in sql(f"SELECT part_class_id FROM group_parts WHERE group_id = {gid}")),
                          sorted(r[0] for r in sql(f"SELECT commodity_id FROM group_models WHERE group_id = {gid}")))
last_note = lambda: one("SELECT note FROM movements WHERE kind = 'group_changed' ORDER BY id DESC LIMIT 1")
P = "Not allowed. Needs engineer for {} on {}."
M = "Not allowed. Needs engineer for {}."

# --- engineer 1: with no lists set, nothing has changed for anyone
engineers = one("SELECT id FROM groups WHERE name = 'Engineers'")
check("engineer 1: no group has a list of parts or of models until an administrator sets one",
      one("SELECT count(*) FROM group_parts") == 0 and one("SELECT count(*) FROM group_models") == 0)
check("engineer 1: so an engineer may confirm or reject every step that waits",
      all(may_e("enzo", s) for s in steps.values()) and all(why("enzo", s) is None for s in steps.values()))
check("engineer 1: a group with no lists reads as any part on any model",
      one(f"SELECT engineer_scope({engineers})") == "any part on any model")
h = page("enzo", "/reviews")
check("engineer 1: and the reviews page offers an engineer both controls on every step",
      all(f'action="/steps/{s[0]}/{s[1]}/{act}"' in h for s in steps.values() for act in ("confirm", "reject"))
      and "Read only" not in h.split("Waiting for an engineer")[1])
for who in ("tina", "lars"):
    check(f"engineer 1: {who}, with no engineer function, is refused by the log's check in the words it had before",
          confirm(who, s_drives) == "Not allowed. Needs engineer." and reject(who, s_drives) == "Not allowed. Needs engineer."
          and why(who, s_drives) == "Not allowed. Needs engineer." and may_e(who, s_drives) is False, confirm(who, s_drives))
h = page("tina", "/reviews")
check("engineer 1: and the reviews page tells them so as it did before",
      h.count('<p class="muted"><strong>Read only.</strong> Needs engineer.</p>') == 7 and "/steps/" not in h)
check("engineer 1: an engineer's account page reads as it did, with no scope named",
      "Engineer:" not in page("enzo", "/account") and "<strong>Engineer</strong>" in page("enzo", "/account"))

# --- engineer 8: save_group takes the two lists, checks them and logs them
h, f, _ = post("zoe", "/groups/save", name="Drive engineers", where="everywhere", function="engineer", part=str(drives), member="dora")
g_drives = one("SELECT id FROM groups WHERE name = 'Drive engineers'")
check("engineer 8: the groups page saves a group limited to one part",
      "Group Drive engineers made" in f and scope_rows(g_drives) == ([drives], []), f)
check("engineer 8: save_group logs the list of parts, and any model where no model is listed",
      last_note() == "Drive engineers made: engineer; everywhere; engineer for drives on any model; members dora", last_note())
g_compute = one(f"SELECT save_group(NULL, 'Compute engineers', true, false, ARRAY['engineer'], NULL, ARRAY['mel'], NULL, ARRAY[{compute}])", "zoe")
check("engineer 8: and the list of models, with any part where no part is listed",
      scope_rows(g_compute) == ([], [compute])
      and last_note() == "Compute engineers made: engineer; everywhere; engineer for any part on Compute server; members mel", last_note())
g_memory = one(f"SELECT save_group(NULL, 'Memory engineers', false, false, ARRAY['engineer'], NULL, ARRAY['bo'], ARRAY[{memory}], NULL)", "zoe")
g_storage = one(f"""SELECT save_group(NULL, 'Storage engineers', true, false, ARRAY['engineer', 'lead'], NULL, ARRAY['una'],
                                      ARRAY[{memory}, {drives}, {drives}], ARRAY[{storage}])""", "zoe")
check("engineer 8: both lists together, each in order of name",
      scope_rows(g_storage) == (sorted([drives, memory]), [storage])
      and last_note() == "Storage engineers made: engineer, lead; everywhere; engineer for drives, memory on Storage server; members una", last_note())
plain = one("SELECT save_group(NULL, 'Plain engineers', true, false, ARRAY['engineer'], NULL, NULL)", "zoe")
check("engineer 8: a group that gives engineer with no lists is logged as any part on any model",
      last_note() == "Plain engineers made: engineer; everywhere; engineer for any part on any model; members none", last_note())
sql(f"SELECT save_group({plain}, 'Plain engineers', true, false, ARRAY['lead'], NULL, NULL, ARRAY[{drives}], ARRAY[{storage}])", "zoe")
check("engineer 8: lists given for a group that does not give engineer are not kept, and not logged",
      scope_rows(plain) == ([], []) and last_note() == "Plain engineers changed: lead; everywhere; members none", last_note())
sql(f"SELECT save_group({plain}, 'Plain engineers', true, false, ARRAY['engineer'], NULL, NULL, ARRAY[{drives}], ARRAY[{storage}])", "zoe")
sql(f"SELECT save_group({plain}, 'Plain engineers', true, false, ARRAY['technician'], NULL, NULL)", "zoe")
check("engineer 8: and lists a group had are cleared when engineer is taken from it", scope_rows(plain) == ([], []))
sql(f"SELECT save_group({plain}, 'Plain engineers', true, false, ARRAY['engineer'], NULL, NULL, ARRAY[{drives}], ARRAY[{storage}])", "zoe")
n = one("SELECT count(*) FROM movements")
msg = refused(f"SELECT save_group({plain}, 'Plain engineers', true, false, ARRAY['engineer'], NULL, NULL, ARRAY[999999], NULL)", "zoe")
check("engineer 8: a part that is not a part class is refused", msg == "an engineer's parts are part classes; one of those is not a part class", msg)
msg = refused(f"SELECT save_group({plain}, 'Plain engineers', true, false, ARRAY['engineer'], NULL, NULL, NULL, ARRAY[999999])", "zoe")
check("engineer 8: a model that is not a model is refused, and neither refusal changed the group",
      msg == "an engineer's models are host models; one of those is not a model"
      and scope_rows(plain) == ([drives], [storage]) and one("SELECT count(*) FROM movements") == n, msg)
sql(f"SELECT delete_group({plain})", "zoe")
check("engineer 8: removing a group removes its lists with it",
      one(f"SELECT count(*) FROM group_parts WHERE group_id = {plain}") == 0 and one(f"SELECT count(*) FROM group_models WHERE group_id = {plain}") == 0)

# --- engineer 2: a group limited to one part class
check("engineer 2: a group limited to one part may decide a step that changes only that part, on any model",
      may_e("dora", s_drives) and may_e("dora", s_compute) and may_e("dora", s_three))
check("engineer 2: and may not decide one that changes another part",
      may_e("dora", s_memory) is False and why("dora", s_memory) == P.format("memory", "Storage server"), why("dora", s_memory))
msg = confirm("dora", s_memory)
check("engineer 2: the database refuses the confirmation, in those words, and the step still waits",
      msg == "Not allowed. Needs engineer for memory on Storage server." and status(s_memory) == "provisional", msg)
check("engineer 2: a step that changes that part and another names the other",
      may_e("dora", s_both) is False and confirm("dora", s_both) == P.format("memory", "Storage server"), confirm("dora", s_both))
check("engineer 2: a step that changes no part's count needs only the model, so a limit to parts does not bar it",
      changed(s_same) == [] and may_e("dora", s_same) and may_e("bo", s_same) and may_e("mel", s_same) is False
      and why("mel", s_same) == M.format("Storage server"), why("mel", s_same))
h, f, _ = post("dora", f"/steps/{s_memory[0]}/{s_memory[1]}/confirm", back="/reviews", note="fine")
check("engineer 2: through the app the refusal is shown as the database gave it",
      f == "Not allowed. Needs engineer for memory on Storage server." and status(s_memory) == "provisional", f)
msg = confirm("dora", s_drives)
check("engineer 2: the database takes the confirmation of the step within the group's parts",
      msg == "" and status(s_drives) == "confirmed"
      and sql("SELECT actor, kind FROM movements ORDER BY id DESC LIMIT 1") == [("dora", "step_confirmed")], msg)

# --- engineer 3: a group limited to one model
check("engineer 3: a group limited to one model may decide a step on that model, whatever part it changes", may_e("mel", s_compute))
for name in ("memory", "both", "three"):
    msg = confirm("mel", steps[name])
    check(f"engineer 3: and is refused for a step on another model ({name}), which names the model",
          msg == "Not allowed. Needs engineer for Storage server." and may_e("mel", steps[name]) is False
          and status(steps[name]) == "provisional", msg)
check("engineer 3: a group limited to parts and to a model needs both to fit",
      may_e("una", s_memory) and may_e("una", s_both) and may_e("una", s_compute) is False
      and why("una", s_compute) == M.format("Compute server"), why("una", s_compute))

# --- engineer 4: what two groups cover is not added together
sql(f"INSERT INTO group_members (group_id, account) VALUES ({g_drives}, 'bo')")
check("engineer 4: bo holds drives through one group and memory through another",
      sql("SELECT g.name FROM group_members m JOIN groups g ON g.id = m.group_id JOIN group_functions f ON f.group_id = g.id"
          " AND f.function = 'engineer' WHERE m.account = 'bo' ORDER BY 1") == [("Drive engineers",), ("Memory engineers",)])
check("engineer 4: each group still covers a step that changes only its own part", may_e("bo", s_memory) and may_e("bo", s_three))
msg = confirm("bo", s_both)
check("engineer 4: a step that changes both is refused: no one group has both",
      may_e("bo", s_both) is False and msg == P.format("memory", "Storage server") and status(s_both) == "provisional", msg)
check("engineer 4: the same two parts in one group are enough", may_e("una", s_both) and why("una", s_both) is None)
sql(f"SELECT save_group({g_memory}, 'Memory engineers', false, false, ARRAY['engineer'], NULL, ARRAY['bo'], ARRAY[{memory}], ARRAY[{compute}])", "zoe")
check("engineer 4: nor is one group's model added to another group's parts",
      may_e("bo", s_memory) is False and why("bo", s_memory) == P.format("memory", "Storage server"), why("bo", s_memory))
sql(f"SELECT save_group({g_memory}, 'Memory engineers', false, false, ARRAY['engineer'], NULL, ARRAY['bo'], ARRAY[{memory}], NULL)", "zoe")
sql(f"SELECT save_group({g_memory}, 'Memory engineers', false, false, ARRAY['engineer'], NULL, ARRAY['bo'], NULL, NULL)", "zoe")
check("engineer 4: one group with no lists is enough by itself, whatever the person's other groups are limited to",
      may_e("bo", s_both) and may_e("bo", s_compute))
sql(f"SELECT save_group({g_memory}, 'Memory engineers', false, false, ARRAY['engineer'], NULL, ARRAY['bo'], ARRAY[{memory}], NULL)", "zoe")

# --- engineer 7: what the pages show
def step_html(h, s):
    """The part of the reviews page that is about one step."""
    blocks = [b for b in h.split('<div class="step">')[1:]]
    name = one(f"SELECT name FROM base_models WHERE id = {s[1]}")
    return next(b.split("</section>")[0] for b in blocks if f"<strong>{name}</strong>" in b)
h = page("dora", "/reviews")
check("engineer 7: the reviews page offers Confirm and Reject on a step the person's scope takes in",
      all(f'action="/steps/{s[0]}/{s[1]}/{act}"' in step_html(h, s) for s in (s_compute, s_three, s_same) for act in ("confirm", "reject"))
      and all("Read only" not in step_html(h, s) for s in (s_compute, s_three, s_same)))
check("engineer 7: and on one it does not, shows the notice with the part and the model, and neither control",
      all('<p class="notice"><strong>Read only.</strong> Needs engineer for memory on Storage server.</p>' in step_html(h, s)
          and "<form" not in step_html(h, s) for s in (s_memory, s_both)), step_html(h, s_memory))
check("engineer 7: the step itself is still there to read", "<strong>Storage 2 memory</strong>" in step_html(h, s_memory) and "parts: memory 1 -&gt; 2" in step_html(h, s_memory), step_html(h, s_memory))
h = page("mel", "/reviews")
check("engineer 7: where the model is out of scope the notice names the model",
      '<p class="notice"><strong>Read only.</strong> Needs engineer for Storage server.</p>' in step_html(h, s_memory)
      and "<form" not in step_html(h, s_memory)
      and f'action="/steps/{s_compute[0]}/{s_compute[1]}/confirm"' in step_html(h, s_compute))
check("engineer 7: the page and the database say the same thing, for every step and person",
      all(("Read only.</strong> " + why(who, s)[len("Not allowed. "):] + "</p>" in step_html(page(who, "/reviews"), s)) if why(who, s)
          else ("Read only" not in step_html(page(who, "/reviews"), s))
          for who in ("dora", "mel", "bo", "una") for s in (s_memory, s_both, s_compute, s_same, s_three)))
h = page("zoe", "/groups")
form_of = lambda h, name: h.split(f"<h2>{name}</h2>")[1].split("</section>")[0]
check("engineer 7: the groups page offers the two lists under Engineer, with Leave empty for any",
      "Leave empty for any." in form_of(h, "New group") and "only when Engineer is ticked" in form_of(h, "New group")
      and f'name="part" value="{drives}" >' in form_of(h, "New group") and f'name="part" value="{memory}" >' in form_of(h, "New group")
      and f'name="model" value="{storage}" >' in form_of(h, "New group") and f'name="model" value="{compute}" >' in form_of(h, "New group")
      and form_of(h, "New group").index('value="engineer"') < form_of(h, "New group").index('name="part"')
      < form_of(h, "New group").index('name="model"') < form_of(h, "New group").index('value="admin"'), form_of(h, "New group")[:1500])
check("engineer 7: the models offered are the host models that base models describe, not every commodity",
      f'name="model" value="{drive_c}"' not in h and "Northwind S2 server" in form_of(h, "New group"))
check("engineer 7: a group's own lists are ticked in its form",
      f'name="part" value="{drives}" checked>' in form_of(h, "Storage engineers") and f'name="part" value="{memory}" checked>' in form_of(h, "Storage engineers")
      and f'name="model" value="{storage}" checked>' in form_of(h, "Storage engineers") and f'name="model" value="{compute}" >' in form_of(h, "Storage engineers")
      and f'name="part" value="{drives}" checked>' in form_of(h, "Drive engineers") and "checked" not in form_of(h, "Drive engineers").split('name="model"', 1)[1].split("</div>")[0])
check("engineer 7: and its summary shows the scope where it is narrower than any",
      '<p class="muted">Engineer for drives on any model only.</p>' in form_of(h, "Drive engineers")
      and '<p class="muted">Engineer for any part on Compute server only.</p>' in form_of(h, "Compute engineers")
      and '<p class="muted">Engineer for drives, memory on Storage server only.</p>' in form_of(h, "Storage engineers"))
check("engineer 7: a group that gives engineer for any part on any model, or does not give it, shows no scope",
      "Engineer for" not in form_of(h, "Engineers") and "Engineer for" not in form_of(h, "Leads"))
h, f, _ = post("zoe", "/groups/save", id=str(g_compute), name="Compute engineers", where="everywhere", function="engineer",
               part=[str(drives), str(memory)], model=[str(compute), str(storage)], member="mel")
check("engineer 7: a change on the groups page saves both lists",
      "Group Compute engineers saved" in f and scope_rows(g_compute) == (sorted([drives, memory]), sorted([storage, compute]))
      and last_note() == "Compute engineers changed: engineer; everywhere; engineer for drives, memory on Compute server, Storage server; members mel", last_note())
h, f, _ = post("zoe", "/groups/save", id=str(g_compute), name="Compute engineers", where="everywhere", function="lead",
               part=str(drives), model=str(compute), member="mel")
check("engineer 7: lists ticked without Engineer are not kept", scope_rows(g_compute) == ([], []) and may_e("mel", s_compute) is False)
h, f, _ = post("zoe", "/groups/save", id=str(g_compute), name="Compute engineers", where="everywhere", function="engineer",
               model=str(compute), member="mel")
check("engineer 7: and the group is put back as it was", scope_rows(g_compute) == ([], [compute]) and may_e("mel", s_compute))
h, f, _ = post("zoe", "/groups/save", name="Open scope", where="everywhere", function=["admin", "engineer"], joins_new="yes",
               part=str(drives), model=str(storage))
check("engineer 7: the question asked before a group that takes new accounts gives Administration carries the two lists",
      "<strong>Not saved yet.</strong>" in h and f'name="part" value="{drives}"' in h and f'name="model" value="{storage}"' in h
      and one("SELECT count(*) FROM groups WHERE name = 'Open scope'") == 0, h[-900:])
h, f, _ = post("zoe", "/groups/save", name="Open scope", where="everywhere", function=["admin", "engineer"], joins_new="yes",
               part=str(drives), model=str(storage), confirmed="yes")
g_open = one("SELECT id FROM groups WHERE name = 'Open scope'")
check("engineer 7: and saved anyway, the group has them", "Group Open scope made" in f and scope_rows(g_open) == ([drives], [storage]), f)
sql(f"SELECT delete_group({g_open})", "zoe")
h = page("dora", "/account")
check("engineer 7: the account page names the scope of the engineer function",
      "<p>Engineer: drives on any model." in h, re.findall(r"<p>Engineer:.*?</p>", h))
check("engineer 7: with parts and a model", "<p>Engineer: drives, memory on Storage server." in page("una", "/account"))
h = page("bo", "/account")
check("engineer 7: one line for each group, since what two groups cover is not added together",
      "<p>Engineer: drives on any model." in h and "<p>Engineer: memory on any model." in h, re.findall(r"<p>Engineer:.*?</p>", h))
check("engineer 7: and names none for someone who is not an engineer", "Engineer:" not in page("tina", "/account"))

# --- engineer 5: reject follows the same rule as confirm
for who, s, words in (("dora", s_memory, P.format("memory", "Storage server")), ("mel", s_memory, M.format("Storage server")),
                      ("bo", s_both, P.format("memory", "Storage server")), ("una", s_compute, M.format("Compute server"))):
    msg = reject(who, s)
    check(f"engineer 5: reject is refused where confirm is, in the same words ({who})",
          msg == words == confirm(who, s) and status(s) == "provisional", msg)
h, f, _ = post("dora", f"/steps/{s_both[0]}/{s_both[1]}/reject", back="/reviews", note="no")
check("engineer 5: through the app too", f == "Not allowed. Needs engineer for memory on Storage server." and status(s_both) == "provisional", f)
on_new = one(f"SELECT base_model_id FROM assets WHERE id = {st[2]}")
h, f, _ = post("una", f"/steps/{s_both[0]}/{s_both[1]}/reject", back="/reviews", note="not supported")
check("engineer 5: someone whose one group takes in the step rejects it, and the host goes back",
      f.startswith("Rejected. Reverted:") and status(s_both) == "rejected" and on_new == s_both[1]
      and one(f"SELECT base_model_id FROM assets WHERE id = {st[2]}") == s_both[0], f)
h, f, _ = post("dora", f"/steps/{s_three[0]}/{s_three[1]}/confirm", back="/reviews", note="fine")
check("engineer 5: and confirms one through the app", f.startswith("Confirmed.") and status(s_three) == "confirmed", f)
msg = reject("dora", s_same)
check("engineer 5: a step that changes no part's count is rejected by someone limited to other parts, the model being in scope",
      msg == "" and status(s_same) == "rejected", msg)

# --- engineer 6: an actor that is not an account is not checked
check("engineer 6: the server console is in no group at all", one(f"SELECT may_engineer('{console}', {s_memory[0]}, {s_memory[1]})") is False)
msg = confirm(console, s_memory)
check("engineer 6: yet the server console confirms a step, as before: it is not an account",
      msg == "" and status(s_memory) == "confirmed"
      and sql("SELECT actor, kind FROM movements ORDER BY id DESC LIMIT 1") == [(console, "step_confirmed")], msg)
msg = reject("rekskemma", s_compute)
check("engineer 6: and so does the loader's name, rejecting one", msg == "" and status(s_compute) == "rejected", msg)
sql("SELECT set_account('mel', false)", "zoe")
msg = confirm("mel", s_mem3)
check("engineer 6: an account that is switched off is not an account for this, as for the log's check",
      why("mel", s_mem3) == M.format("Storage server") and msg == "" and status(s_mem3) == "confirmed", msg)
check("engineer: every step made for these checks has been decided", one("SELECT count(*) FROM steps_waiting") == 0)

# --- admin 1 and admin 2: a database that was in use at version 6, brought up to date
import glob, subprocess
REPO = os.path.join(HERE, "..")
PSQL = ["psql", "-h", "/tmp/pgtest", "-p", "54329", "-U", "postgres", "-X", "-q", "-v", "ON_ERROR_STOP=1"]
class old_schema:                 # the schema as it was at version 6, kept beside the tests
    path = os.path.join(HERE, "old-schemas", "version-6.sql")
    returncode = 0 if os.path.exists(path) else 1
    stdout = open(path).read() if returncode == 0 else ""

def in_db(name, q, actor="ada"):
    with psycopg.connect(f"host=/tmp/pgtest port=54329 dbname={name} user=postgres", autocommit=True) as conn:
        conn.execute("SELECT set_config('app.actor', %s, false)", (actor,))
        cur = conn.execute(q)
        return cur.fetchall() if cur.description else []

def migrated(name, before):
    """A database as version 6 made it, with accounts made through its own functions,
    then every later migration applied the way the installer applies them."""
    subprocess.run(PSQL + ["-d", "postgres", "-c", f"DROP DATABASE IF EXISTS {name}", "-c", f"CREATE DATABASE {name}"],
                   check=True, capture_output=True)
    subprocess.run(PSQL + ["-d", name], input=old_schema.stdout, text=True, check=True, capture_output=True)
    in_db(name, before)
    had = in_db(name, "SELECT name FROM accounts WHERE is_admin ORDER BY name")
    for f in sorted(glob.glob(os.path.join(REPO, "schema", "migrations", "[0-9]*.sql"))):
        if int(os.path.basename(f).split("_")[0]) > 6:
            subprocess.run(PSQL + ["-d", name, "--single-transaction", "-f", f], check=True, capture_output=True)
    return [r[0] for r in had]

def schema_of(name):
    out = subprocess.run(["pg_dump", "-h", "/tmp/pgtest", "-p", "54329", "-U", "postgres", "--schema-only", "--no-owner", name],
                         check=True, capture_output=True, text=True).stdout
    return [line for line in out.splitlines() if line and not line.startswith(("--", "\\"))]

if old_schema.returncode != 0:
    print("SKIP admin 1, admin 2, engineer 1 and engineer 8: the checks on a migrated database need tests/old-schemas/version-6.sql")
else:
    people = """SELECT create_account('ada', 'x'); SELECT create_account('bob', 'x', true); SELECT create_account('cy', 'x');
                SELECT create_account('dee', 'x', true); SELECT create_account('eli', 'x');
                SELECT set_account('dee', false);
                SELECT save_group(NULL, 'Leads', true, false, ARRAY['lead'], NULL, ARRAY['cy', 'bob']);"""
    had = migrated("rk_v6", people)
    q = lambda text: in_db("rk_v6", text)
    check("admin 1: the version-6 database had the flag on three accounts, one of them switched off", had == ["ada", "bob", "dee"], had)
    check("admin 1: after the migration every account that had the flag administers",
          q("SELECT name FROM accounts WHERE is_admin(name) ORDER BY name") == [("ada",), ("bob",)]
          and q("SELECT is_admin('dee')") == [(False,)])
    check("admin 1: through a group called Administrators that gives administration only, in no rooms, and takes no new accounts",
          q("""SELECT g.name, g.everywhere, g.joins_new, g.created_by,
                      (SELECT array_agg(function) FROM group_functions WHERE group_id = g.id),
                      (SELECT count(*) FROM group_rooms WHERE group_id = g.id),
                      (SELECT array_agg(account ORDER BY account) FROM group_members WHERE group_id = g.id)
               FROM groups g WHERE EXISTS (SELECT 1 FROM group_functions f WHERE f.group_id = g.id AND f.function = 'admin')""")
          == [("Administrators", False, False, "rekskemma", ["admin"], 0, ["ada", "bob", "dee"])])
    check("admin 1: nobody else administers", q("SELECT name FROM accounts WHERE NOT is_admin(name) ORDER BY name") == [("cy",), ("dee",), ("eli",)])
    q("SELECT set_account('dee', true)")
    check("admin 1: the one that was switched off administers again once switched on, as the flag had it", q("SELECT is_admin('dee')") == [(True,)])
    check("admin 1: the column is gone",
          q("SELECT count(*) FROM information_schema.columns WHERE table_name = 'accounts' AND column_name = 'is_admin'") == [(0,)])
    check("admin 1: everyone keeps the groups and functions they had",
          q("SELECT account FROM group_members m JOIN groups g ON g.id = m.group_id WHERE g.name = 'Leads' ORDER BY 1") == [("bob",), ("cy",)]
          and q("SELECT count(*) FROM group_members m JOIN groups g ON g.id = m.group_id WHERE g.name = 'Everyone'") == [(5,)]
          and q("SELECT may('eli', ARRAY['technician'])") == [(True,)])
    check("admin 1: the migration's group is on the log",
          q("SELECT actor, kind, note FROM movements WHERE kind = 'group_changed' ORDER BY id DESC LIMIT 1")
          == [("rekskemma", "group_changed", "Administrators changed: administration; in no rooms; members ada, bob, dee")])
    check("admin 1: the migrated database is at the version the app needs",
          q("SELECT max(version) FROM schema_version") == [(inv.SCHEMA_NEEDED,)] and inv.SCHEMA_NEEDED >= 7)
    check("admin 2: a migrated database and a fresh one have the same schema", schema_of("rk_v6") == schema_of("postgres"))
    msg = ""
    try:
        q("SELECT set_account('bob', NULL, false); SELECT set_account('dee', false); SELECT set_account('ada', NULL, false)")
    except psycopg.Error as exc:
        msg = str(exc).splitlines()[0]
    check("admin 1: and the rule that there is always an administrator holds there", msg == only, msg)

    migrated("rk_v6b", people + "SELECT save_group(NULL, 'administrators', true, false, ARRAY['lead'], NULL, ARRAY['eli']);"
                                "SELECT save_group(NULL, 'Administrators 2', true, false, ARRAY['engineer'], NULL, NULL);")
    q = lambda text: in_db("rk_v6b", text)
    check("admin 1: where groups of that name exist, the new one takes the next free number and the others are left alone",
          q("""SELECT g.name, (SELECT array_agg(function) FROM group_functions WHERE group_id = g.id),
                      (SELECT array_agg(account ORDER BY account) FROM group_members WHERE group_id = g.id)
               FROM groups g WHERE lower(g.name) LIKE 'administrators%' ORDER BY g.id""")
          == [("administrators", ["lead"], ["eli"]), ("Administrators 2", ["engineer"], None),
              ("Administrators 3", ["admin"], ["ada", "bob", "dee"])]
          and q("SELECT name FROM accounts WHERE is_admin(name) ORDER BY name") == [("ada",), ("bob",)])
    # --- engineer 1 and engineer 8: the same, for the engineer's scope (migration 008)
    step = """INSERT INTO commodities (name, tracking) VALUES ('Old server', 'serialized');
              INSERT INTO part_classes (name) VALUES ('Old drive');
              INSERT INTO base_models (commodity_id, name, status) VALUES (1, 'Old one', 'confirmed'), (1, 'Old two', 'provisional');
              INSERT INTO base_model_requirements (base_model_id, part_class_id, expected_count) VALUES (1, 1, 1), (2, 1, 2);
              INSERT INTO base_model_steps (from_base_model_id, to_base_model_id, proposed_by) VALUES (1, 2, 'cy');
              SELECT save_group(NULL, 'Engineers', false, false, ARRAY['engineer'], NULL, ARRAY['bob']);
              SELECT save_group((SELECT id FROM groups WHERE name = 'Everyone'), 'Everyone', true, true, ARRAY['technician', 'engineer'], NULL, ARRAY['dee', 'eli']);"""
    could = "SELECT name FROM accounts WHERE may(name, ARRAY['engineer']) ORDER BY name"
    subprocess.run(PSQL + ["-d", "postgres", "-c", "DROP DATABASE IF EXISTS rk_v6d", "-c", "CREATE DATABASE rk_v6d"], check=True, capture_output=True)
    subprocess.run(PSQL + ["-d", "rk_v6d"], input=old_schema.stdout, text=True, check=True, capture_output=True)
    in_db("rk_v6d", people + step)
    before = in_db("rk_v6d", could)
    migrated("rk_v6e", people + step)
    q = lambda text, actor="ada": in_db("rk_v6e", text, actor)
    check("engineer 1: at version 6, three of the five accounts held engineer, one of them only through a group in no rooms",
          before == [("bob",), ("dee",), ("eli",)] and in_db("rk_v6d", "SELECT count(*) FROM steps_waiting") == [(1,)], before)
    check("engineer 1: the migration adds no rows, so no group is limited",
          q("SELECT (SELECT count(*) FROM group_parts), (SELECT count(*) FROM group_models)") == [(0, 0)]
          and q("SELECT DISTINCT engineer_scope(group_id) FROM group_functions WHERE function = 'engineer'") == [("any part on any model",)])
    check("engineer 1: after it, everyone who could confirm a step still can, and nobody else",
          q("SELECT name FROM accounts WHERE may_engineer(name, 1, 2) ORDER BY name") == before == q(could))
    msg = ""
    try:
        q("SELECT confirm_step(1, 2, 'no')", "ada")
    except psycopg.Error as exc:
        msg = str(exc).splitlines()[0]
    check("engineer 1: someone who could not is refused as before", msg == "Not allowed. Needs engineer.", msg)
    q("SELECT confirm_step(1, 2, 'as before')", "bob")
    check("engineer 1: and the database takes the confirmation from one who could",
          q("SELECT status, decided_by FROM base_model_steps") == [("confirmed", "bob")])
    check("engineer 8: the migrated database is at version 8, which is what the app needs",
          q("SELECT max(version), (SELECT name FROM schema_version ORDER BY version DESC LIMIT 1) FROM schema_version") == [(8, "engineer_scope")]
          and inv.SCHEMA_NEEDED == 8)
    check("engineer 8: a migrated database and a fresh one have the same schema through 008",
          schema_of("rk_v6e") == schema_of("postgres") and any("CREATE TABLE public.group_parts" in line for line in schema_of("rk_v6e")))
    check("engineer 8: only the save_group that takes the two lists is left",
          q("SELECT pg_get_function_identity_arguments(oid) FROM pg_proc WHERE proname = 'save_group'")
          == [("p_id bigint, p_name text, p_everywhere boolean, p_joins_new boolean, p_functions text[], p_rooms bigint[], "
               "p_members text[], p_parts bigint[], p_models bigint[]",)]
          == sql("SELECT pg_get_function_identity_arguments(oid) FROM pg_proc WHERE proname = 'save_group'"))
    q("SELECT save_group(NULL, 'Old drive engineers', true, false, ARRAY['engineer'], NULL, ARRAY['ada'], ARRAY[1], ARRAY[1])")
    check("engineer 8: and on the migrated database it stores and logs them",
          q("SELECT note FROM movements WHERE kind = 'group_changed' ORDER BY id DESC LIMIT 1")
          == [("Old drive engineers made: engineer; everywhere; engineer for Old drive on Old server; members ada",)])
    subprocess.run(PSQL + ["-d", "postgres", "-c", "DROP DATABASE IF EXISTS rk_v6d", "-c", "DROP DATABASE IF EXISTS rk_v6e"],
                   check=True, capture_output=True)
    migrated("rk_v6c", "SELECT 1")
    check("admin 1: a database nobody has set up yet gets no group, and setup's first account then administers",
          in_db("rk_v6c", "SELECT count(*) FROM groups WHERE name <> 'Everyone'", "sam") == [(0,)]
          and in_db("rk_v6c", "SELECT create_account('sam', 'x')", "sam") is not None
          and in_db("rk_v6c", "SELECT is_admin('sam')") == [(True,)])
    subprocess.run(PSQL + ["-d", "postgres", "-c", "DROP DATABASE IF EXISTS rk_v6", "-c", "DROP DATABASE IF EXISTS rk_v6b",
                           "-c", "DROP DATABASE IF EXISTS rk_v6c"], check=True, capture_output=True)

# --- engineer 9: nothing that was checked here before the engineer's scope has changed
check("engineer 9: every check this suite had before the engineer's scope still passes",
      not [f for f in fails if not f.startswith("engineer")], [f for f in fails if not f.startswith("engineer")])

print("\nALL PASSED" if not fails else f"\n{len(fails)} FAILED: {fails}")
sys.exit(1 if fails else 0)
