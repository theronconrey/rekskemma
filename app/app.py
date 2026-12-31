"""Data center inventory: a scan-driven web front end for inventory_schema.sql.

The barcode scanner works as a keyboard: it types a code such as BIN:000123
into the focused field and presses Enter. No scanner driver or SDK is needed.

Configuration (environment variables):
    INVENTORY_DSN           PostgreSQL connection string (default "dbname=inventory")
    INVENTORY_SECRET_KEY    secret for signing session cookies (set this in production)
    INVENTORY_HTTPS         1 = served over HTTPS by something in front, so mark the cookie secure
    INVENTORY_PRINTER_HOST  Zebra printer address; unset = show the ZPL instead of printing
    INVENTORY_PRINTER_PORT  raw print port (default 9100)
    INVENTORY_TICKETS_URL   base URL of a ticket service (see tickets.py); unset = no tickets
    INVENTORY_TICKETS_NAME  what to call that system (default "tickets")

Run for development:
    flask --app app run --host 0.0.0.0 --port 8000
"""
from datetime import datetime, timezone
import json
import os
import re
import secrets
import socket
from functools import wraps
from urllib.parse import urlencode, urlparse

import psycopg
import segno
from flask import (Flask, abort, flash, g, redirect, render_template, request,
                   session, url_for)
from markupsafe import Markup
from werkzeug.security import check_password_hash, generate_password_hash
from psycopg.rows import dict_row

import tickets as ticket_seam

DSN = os.environ.get("INVENTORY_DSN", "dbname=inventory")
PRINTER_HOST = os.environ.get("INVENTORY_PRINTER_HOST", "")
PRINTER_PORT = int(os.environ.get("INVENTORY_PRINTER_PORT", "9100"))
# rekskemma is not a ticket system. This is where one is looked up, if there is one.
TICKETS = ticket_seam.source_from_env()

app = Flask(__name__)
app.secret_key = os.environ.get("INVENTORY_SECRET_KEY") or secrets.token_hex(32)
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax")
# Over HTTPS the session cookie is never sent on a plain connection. The installer
# sets REKSKEMMA_CERTFILE; INVENTORY_HTTPS=1 says the same when a proxy does the HTTPS.
# The cookie has a different name over HTTPS and over plain HTTP. A browser will
# not let a plain page replace a secure cookie, so with one name an installation
# switched from HTTPS back to HTTP could never sign anyone in again.
OVER_HTTPS = bool(os.environ.get("REKSKEMMA_CERTFILE")) or os.environ.get("INVENTORY_HTTPS") == "1"
if OVER_HTTPS:
    app.config.update(SESSION_COOKIE_SECURE=True, SESSION_COOKIE_NAME="__Host-rekskemma")
else:
    app.config.update(SESSION_COOKIE_NAME="rekskemma-session")


# Sent with every response. The policy lets a page load only what the app itself
# serves: no script, style, frame or form target from anywhere else, and no inline
# script. Nothing may put the app inside a frame.
POLICY = ("default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; form-action 'self'; "
          "base-uri 'none'; object-src 'none'")
# Telling browsers to refuse plain HTTP from now on is right only where the
# certificate is one they trust. With the certificate the installer makes itself,
# it would turn the browser's one-time warning into a wall nobody can click
# through. So: a certificate handed to the installer (REKSKEMMA_TLS=own), or
# INVENTORY_HSTS=1 behind a web server that provides HTTPS. A day, so an
# installation that goes back to plain HTTP is not locked out for long.
def pins_https(env):
    over = bool(env.get("REKSKEMMA_CERTFILE")) or env.get("INVENTORY_HTTPS") == "1"
    return over and (env.get("REKSKEMMA_TLS") == "own" or env.get("INVENTORY_HSTS") == "1")


PIN_HTTPS = pins_https(os.environ)


@app.after_request
def security_headers(response):
    response.headers.setdefault("Content-Security-Policy", POLICY)
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("Referrer-Policy", "same-origin")
    if PIN_HTTPS:
        response.headers.setdefault("Strict-Transport-Security", "max-age=86400")
    # What someone signed in is shown is not left in the cache of a shared laptop.
    if request.endpoint != "static" and session.get("user"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.after_request
def clear_old_cookie(response):
    """Earlier versions named the cookie "session". Over HTTPS it can be cleared."""
    if OVER_HTTPS and "session" in request.cookies:
        response.set_cookie("session", "", max_age=0, secure=True, httponly=True, samesite="Lax")
    return response

KINDS = ["room", "row", "section", "shelf", "rack_position"]

# Two kinds of user. This only decides what each page shows, to keep the
# screens simple; it is not a permission system and nothing is blocked.
ROLES = {"warehouse": "Warehouse operations", "technician": "Datacenter technician"}
CODE_NAMES = {"BIN": "bin", "LOC": "location", "CART": "cart", "CID": "commodity",
              "AST": "asset", "WO": "work order"}
CONDITIONS = ["new", "used", "tested", "faulty"]
DISPOSALS = {"destroyed": "Destroyed", "recycled": "Recycled", "sold": "Sold", "returned": "Returned to vendor"}
WORK_KINDS = {"break_fix": "Break-fix", "project": "Project install", "receiving": "Receiving",
              "decommission": "Decommission", "audit": "Audit", "other": "Other"}


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------

def db():
    """One connection per request. Every change the app makes is a single
    statement (often a call to a schema function), so autocommit is safe."""
    if "db" not in g:
        g.db = psycopg.connect(DSN, autocommit=True, row_factory=dict_row)
        # The schema reads this to record who made each change.
        g.db.execute("SELECT set_config('app.actor', %s, false)", (session.get("user", ""),))
        # Everything done while a work order is chosen is logged under it.
        work = session.get("work_order")
        if work:
            live = g.db.execute("""SELECT id, title, kind FROM work_orders
                                   WHERE id = %s AND state IN ('open', 'in_progress')""", (work,)).fetchone()
            if live:
                g.db.execute("SELECT set_config('app.work_order', %s, false)", (str(work),))
                g.current_work = live
            else:
                session.pop("work_order", None)
    return g.db


def under_work_order(wo_id):
    """Run the rest of this request under the given work order."""
    db().execute("SELECT set_config('app.work_order', %s, false)", (str(wo_id),))


@app.teardown_appcontext
def close_db(_exc):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


def rows(sql, *params):
    return db().execute(sql, params).fetchall()


def row(sql, *params):
    return db().execute(sql, params).fetchone()


def row_or_404(sql, *params):
    found = row(sql, *params)
    if found is None:
        abort(404)
    return found


# ---------------------------------------------------------------------------
# Codes, form helpers, errors
# ---------------------------------------------------------------------------

def code(prefix, ident):
    """The text encoded on a label or on-screen code, e.g. BIN:000123."""
    return f"{prefix}:{int(ident):06d}"


# The separator is optional and may be any punctuation, because a scanner in
# keyboard mode can mistype ':' on a non-US keyboard layout.
CODE_RE = re.compile(r"^(BIN|LOC|CART|CID|AST|WO)\W?0*(\d+)$", re.IGNORECASE)


def asset_by_tag(text):
    """The asset carrying this tag, or None."""
    found = row("SELECT id FROM assets WHERE tag = upper(btrim(%s))", text or "")
    return found["id"] if found else None


def tag_of(asset_id):
    """The tag people know an asset by. Looked up once per request."""
    if asset_id is None:
        return ""
    seen = g.setdefault("asset_tags", {})
    if asset_id not in seen:
        found = row("SELECT tag FROM assets WHERE id = %s", asset_id)
        seen[asset_id] = found["tag"] if found else f"{asset_id:06d}"
    return seen[asset_id]


def named(asset_id):
    """An asset as written into a ticket, which is read outside rekskemma: its tag,
    and its serial too when it has one."""
    found = row("SELECT tag, serial FROM assets WHERE id = %s", asset_id)
    if not found:
        return tag_of(asset_id)
    return f"{found['tag']} (serial {found['serial']})" if found["serial"] else found["tag"]


def parse_code(text, want=None):
    """Return (prefix, id) from a scanned or typed code. With `want`, a bare
    number is accepted and any other kind of code is refused."""
    text = (text or "").strip()
    if not text:
        raise ValueError("Scan or type a code.")
    if want in (None, "AST"):
        tagged = asset_by_tag(text)     # a tag is the identifier, so it is tried first
        if tagged:
            return "AST", tagged
    match = CODE_RE.match(text)
    if match:
        prefix, ident = match.group(1).upper(), int(match.group(2))
    elif want and text.isdigit():
        prefix, ident = want, int(text)
    else:
        raise ValueError(f"\u201c{text}\u201d is not a code I recognise.")
    if want and prefix != want:
        raise ValueError(f"That is a {CODE_NAMES[prefix]} code; a {CODE_NAMES[want]} code is needed here.")
    return prefix, ident


def form_qty(name="qty"):
    try:
        value = int(request.form.get(name, ""))
    except ValueError:
        value = 0
    if not 0 < value <= 1_000_000:
        raise ValueError("Enter a whole number greater than zero.")
    return value


def form_text(name, label, required=True, limit=80):
    value = " ".join(request.form.get(name, "").split())[:limit]
    if required and not value:
        raise ValueError(f"Enter {label}.")
    return value


CONSTRAINT_MESSAGES = {
    "bins_quantity_not_negative": "That bin does not hold enough stock.",
    "bins_stock_needs_commodity": "Choose a commodity for this bin first.",
    "bins_retire_only_when_empty": "A bin can only be retired when it is empty.",
    "locations_only_rooms_are_top_level": "Only rooms can be top level; everything else needs a parent.",
    "commodities_data_bearing_is_serialized": "A data-bearing commodity must be tracked by serial number.",
    "base_requirement_range": "The maximum must be at least the minimum, and above zero.",
    "fingerprint_line_range": "The maximum must be at least the minimum.",
    "part_classes_name_key": "A part class with that name already exists.",
    "base_models_commodity_id_name_key": "That model already has a base with that name.",
}


def friendly(exc):
    """Turn a database or input error into a sentence for the user."""
    if not isinstance(exc, psycopg.Error):
        return str(exc)
    if exc.diag.constraint_name in CONSTRAINT_MESSAGES:
        return CONSTRAINT_MESSAGES[exc.diag.constraint_name]
    if isinstance(exc, psycopg.errors.ForeignKeyViolation):
        return "That item does not exist."
    message = exc.diag.message_primary or str(exc)
    return message[:1].upper() + message[1:] + ("" if message.endswith(".") else ".")


FUNCTIONS = {      # what a group can give its members, in the rooms it covers
    "technician": ("Technician", "Work on hosts: repairs, adds, removes and fitting a host."),
    "logistics": ("Field logistics", "Stock: receiving, bins and places, carts, moves and what leaves."),
    "lead": ("Lead", "Decide reviews."),
    "engineer": ("Engineer", "Confirm or reject changes between base models, and keep the catalogue of classes."),
}


# Administration is the fifth thing a group can give. It is kept apart from
# FUNCTIONS on purpose: those four are what pages ask about with can() and
# ANY_FUNCTION, and holding administration alone must not answer for any of them.
ADMIN_FUNCTION = "admin"
ADMIN_LABEL = ("Administration", "Accounts, groups, settings and each room's rule for data eradication. "
                                 "Covers the whole installation and ignores the rooms below.")


def need(*functions):
    """Refuse unless the person signed in holds one of these functions somewhere.

    Most changes are checked by the database when they are logged. This is for
    the few that write no log entry, such as the catalogue of part classes."""
    if not row("SELECT may(%s, %s::text[]) AS ok", session["user"], list(functions))["ok"]:
        raise ValueError("Not allowed. Needs " + " or ".join(FUNCTIONS[f][0].lower() for f in functions) + ".")


ANY_FUNCTION = "technician logistics lead engineer"


def can(functions, room=None):
    """May the person signed in do this? `functions` is one or more, separated by
    spaces: any of them will do. `room` is a room's id; None asks whether they hold
    it anywhere; "everywhere" asks for a group that covers every room, which is
    what making a new room takes. Looked up once per request.

    This only decides what a page offers. The database decides what happens."""
    seen = g.setdefault("can", {})
    key = (functions, room)
    if key not in seen:
        wanted = functions.split()
        if room == "everywhere":
            seen[key] = row("""SELECT EXISTS (SELECT 1 FROM group_members m JOIN groups gr ON gr.id = m.group_id
                                              JOIN group_functions f ON f.group_id = gr.id
                                              WHERE m.account = %s AND gr.everywhere AND f.function = ANY (%s::text[])) AS ok""",
                            session["user"], wanted)["ok"]
        else:
            seen[key] = row("SELECT may(%s, %s::text[], %s::bigint) AS ok", session["user"], wanted, room)["ok"]
    return seen[key]


def room_of(kind, ident):
    """The room a location, bin or asset is in, or None when it has none."""
    if ident is None:
        return None
    seen = g.setdefault("room_of", {})
    if (kind, ident) not in seen:
        sql = {"location": "SELECT location_room(%s::bigint) AS room",
               "bin": "SELECT location_room((SELECT location_id FROM bins WHERE id = %s)) AS room",
               "asset": "SELECT coalesce(asset_room(%s::bigint), (SELECT last_room_id FROM assets WHERE id = %s)) AS room"}[kind]
        seen[(kind, ident)] = row(sql, *([ident] * sql.count("%s")))["room"]
    return seen[(kind, ident)]


def cannot(functions, room=None):
    """A line for a page that offers no changes: read only, and what would change that."""
    where = ""
    if room == "everywhere":
        where = " everywhere"
    elif room is not None:
        found = row("SELECT name FROM locations WHERE id = %s", room)
        where = f" in {found['name']}" if found else ""
    if functions == ANY_FUNCTION:
        needs = "You have no function" + (where or " yet")
    else:
        needs = "Needs " + " or ".join(FUNCTIONS[f][0].lower() for f in functions.split()) + where
    return Markup('<p class="notice"><strong>Read only.</strong> {}.</p>').format(needs)


def back():
    """The page the form was submitted from, if it is one of ours."""
    referrer = request.referrer
    if referrer and urlparse(referrer).netloc == request.host:
        return referrer
    return url_for("home")


def action(view):
    """Wrap a POST handler: run it, show its message or its error, go back.
    The handler returns a message, or (message, url) to go somewhere else."""
    @wraps(view)
    def wrapper(*args, **kwargs):
        target = None
        try:
            result = view(*args, **kwargs)
            message, target = result if isinstance(result, tuple) else (result, None)
            if message:
                flash(message, "ok")
        except (psycopg.Error, ValueError) as exc:
            flash(friendly(exc), "error")
        return redirect(target or back())
    return wrapper


# ---------------------------------------------------------------------------
# The filter bar
# ---------------------------------------------------------------------------
# One bar, the same on every page: a room, a person, a period and whether to
# include what is retired. The selections are kept in the session under one key.
# Each narrows the lists it can describe and leaves the rest alone, and none of
# them hides a single thing someone has opened.

SELECTIONS = ("room", "by", "days", "retired")      # the address parameters, in the bar's order
PERIODS = (7, 30, 90)
PERSON_MAX = 60


def live_room(ident):
    """The room with this id, if it is a room and not retired."""
    return row("SELECT id, name FROM locations WHERE id = %s AND kind = 'room' AND retired_at IS NULL", ident)


def selections():
    """What the bar is set to: room (its id and name), by (a name), days (7, 30 or
    90) and retired (true or false). Anything not chosen is None, or False for
    retired. A stored room that is no longer there is dropped without a word.
    Looked up once per request."""
    if "selections" not in g:
        stored = session.get("filters")
        stored = stored if isinstance(stored, dict) else {}
        room = stored.get("room")
        room = live_room(room) if isinstance(room, int) else None
        if room is None and "room" in stored:
            session["filters"] = {k: v for k, v in stored.items() if k != "room"}
        by, days = stored.get("by"), stored.get("days")
        g.selections = {"room": room,
                        "by": by if isinstance(by, str) and 0 < len(by) <= PERSON_MAX else None,
                        "days": days if days in PERIODS else None,
                        "retired": stored.get("retired") is True}
    return g.selections


def narrow(*which):
    """For a page: say which selections narrow it, and get their values. The
    answer has room (an id), by, days and retired; one the page did not name is
    None, or False for retired. Naming them also puts them in the line at the top
    of the page."""
    g.narrowing = which
    chosen = selections()
    return {"room": chosen["room"]["id"] if chosen["room"] and "room" in which else None,
            "by": chosen["by"] if "by" in which else None,
            "days": chosen["days"] if "days" in which else None,
            "retired": chosen["retired"] and "retired" in which}


def only(*tests):
    """SQL for the tests whose value is chosen, joined with AND, and its parameters.
    Each test is a condition with one %s, and the value for it."""
    live = [(test, value) for test, value in tests if value is not None]
    return " AND ".join(["true"] + [f"({test})" for test, _ in live]), [value for _, value in live]


# Work about a host in the room, and work about no host.
WORK_IN_ROOM = "w.asset_id IS NULL OR asset_room(w.asset_id) = %s::bigint"


def this_address(**add):
    """This page's address and query without the bar's parameters, plus anything given."""
    args = [(k, v) for k, v in request.args.items(multi=True) if k not in SELECTIONS] + list(add.items())
    return "/" + request.path.lstrip("/") + ("?" + urlencode(args) if args else "")


def choose():
    """room=ID, by=NAME, days=N or retired=1 on any page address sets that
    selection, and an empty value clears it. A value that will not do is ignored.
    Then on to the same address without them."""
    stored = session.get("filters")
    chosen = dict(stored) if isinstance(stored, dict) else {}
    for key in SELECTIONS:
        if key not in request.args:
            continue
        value = request.args.getlist(key)[-1].strip()     # the bar sends retired twice when ticked: empty, then 1
        if value == "":
            chosen.pop(key, None)
        elif key == "room":
            if value.isascii() and value.isdigit() and len(value) <= 18 and live_room(int(value)):
                chosen["room"] = int(value)
        elif key == "by":
            if len(value) <= PERSON_MAX:
                chosen["by"] = value
        elif key == "days":
            if value in [str(d) for d in PERIODS]:
                chosen["days"] = int(value)
        elif value == "1":
            chosen["retired"] = True
    if chosen:
        session["filters"] = chosen
    else:
        session.pop("filters", None)
    return redirect(this_address())


def filter_bar():
    """What base.html needs to draw the bar and the line under it."""
    chosen = selections()
    people = [p["name"] for p in rows("SELECT name FROM accounts UNION SELECT actor FROM movements ORDER BY 1")]
    if chosen["by"] and chosen["by"] not in people:
        people.append(chosen["by"])
    said = {"room": chosen["room"]["name"] if chosen["room"] else None, "by": chosen["by"],
            "days": f"last {chosen['days']} days" if chosen["days"] else None,
            "retired": "retired included" if chosen["retired"] else None}
    return {"room": chosen["room"]["id"] if chosen["room"] else None, "by": chosen["by"], "days": chosen["days"],
            "retired": chosen["retired"], "periods": PERIODS, "people": people,
            "rooms": rows("SELECT id, name FROM locations WHERE kind = 'room' AND retired_at IS NULL ORDER BY name"),
            "action": this_address().split("?")[0],
            "carry": [(k, v) for k, v in request.args.items(multi=True) if k not in SELECTIONS],
            "on": any(said.values()), "clear_url": this_address(room="", by="", days="", retired=""),
            "line": " \u00b7 ".join(said[k] for k in SELECTIONS if k in g.get("narrowing", ()) and said[k]),
            "chosen": " \u00b7 ".join(said[k] for k in SELECTIONS if said[k])}


# ---------------------------------------------------------------------------
# Sign-in and request guards
# ---------------------------------------------------------------------------
# Accounts are local: a name and a password, stored as a salted hash. The first
# account is made on the setup page by whoever installs, and administers. The
# name on an account is the name the log records against every change.

def read_version():
    """The release this code is, from the VERSION file beside app/. The installer
    copies that file; code from before releases were numbered has none."""
    try:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "VERSION")) as f:
            found = "".join(ch for ch in f.readline().strip() if ch.isalnum() or ch in ".-")
    except OSError:
        found = ""
    return found or "unnumbered"


VERSION = read_version()
SCHEMA_NEEDED = 8          # the schema_version this code expects
PASSWORD_MIN = 10
SETUP_CODE = os.environ.get("INVENTORY_SETUP_CODE", "").strip()   # set by the installer; empty = not asked for
OPEN_PAGES = ("static", "login", "first_run")
_ready = {"schema": False, "accounts": False}


def same(a, b):
    """Compare two secrets without leaking where they differ. compare_digest takes
    bytes for anything outside ASCII, and a mistyped code can hold any character."""
    return secrets.compare_digest(str(a).encode(), str(b).encode())


def check_password_ok(password, name):
    """Why this password will not do, or None. Length matters more than symbols."""
    if len(password) < PASSWORD_MIN:
        return f"Use at least {PASSWORD_MIN} characters. A few words together work well."
    if password.lower() == name.lower():
        return "The password cannot be the same as the name."
    return None


@app.before_request
def guard():
    if request.endpoint == "static":
        return None
    if not _ready["schema"]:
        try:
            have = row("SELECT coalesce(max(version), 0) AS v FROM schema_version")["v"]
        except psycopg.errors.UndefinedTable:
            have = 0
        if have < SCHEMA_NEEDED:
            return ("<h1>The database needs updating</h1><p>This version of rekskemma needs a newer database "
                    "than the one it found. Run the installer again; it brings the database up to date and "
                    "keeps what is in it.</p>", 503)
        _ready["schema"] = True
    if request.method == "POST":
        token = session.get("csrf")
        if not token or not same(request.form.get("csrf", ""), token):
            abort(400, "This form has expired. Go back, reload the page and try again.")
    if not _ready["accounts"]:
        _ready["accounts"] = bool(row("SELECT 1 AS x FROM accounts LIMIT 1"))
        if not _ready["accounts"]:
            return None if request.endpoint == "first_run" else redirect(url_for("first_run"))
    if request.endpoint == "first_run":
        return redirect(url_for("login"))
    account = None
    if "user" in session and session.get("role") in ROLES:
        # Asked on every request, so being put in or taken out of a group that gives
        # administration takes effect at once, for a browser already signed in too.
        account = row("SELECT name, is_admin(name) AS is_admin, session_epoch FROM accounts WHERE name = %s AND active",
                      str(session["user"]).lower())
        if account and account["session_epoch"] != session.get("epoch", 0):
            account = None     # the password changed, or the account was switched off and on again
    if account is None:
        if "user" in session:
            session.clear()
        return None if request.endpoint == "login" else redirect(url_for("login"))
    g.is_admin = account["is_admin"]
    if request.method == "GET" and request.endpoint not in OPEN_PAGES and any(k in request.args for k in SELECTIONS):
        return choose()
    return None


def ago(when):
    """How long ago, in a few words."""
    if when is None:
        return "never"
    seconds = int((datetime.now(timezone.utc) - when).total_seconds())
    if seconds < 90:
        return "just now"
    for size, name in ((86400, "day"), (3600, "hour"), (60, "min")):
        if seconds >= size:
            n = seconds // size
            return f"{n} {name}{'s' if n != 1 and name != 'min' else ''} ago"
    return "just now"


def freshness():
    """How current what is on screen is: shown beside the navigation."""
    last = row("SELECT at FROM movements ORDER BY id DESC LIMIT 1")
    snap = row("SELECT max(taken_on) AS day, current_date AS today FROM snapshots")
    if snap["day"] is None:
        snapshot = "none yet"
    elif snap["day"] == snap["today"]:
        snapshot = "today"
    else:
        days = (snap["today"] - snap["day"]).days
        snapshot = "yesterday" if days == 1 else f"{days} days ago"
    return {"change": ago(last["at"]) if last else "none yet", "snapshot": snapshot,
            "tickets": TICKETS.name if TICKETS.available else "none",
            "page": datetime.now().strftime("%H:%M")}


@app.context_processor
def role_context():
    role = session.get("role")
    if session.get("work_order") and "user" in session:
        db()
    waiting, bar = 0, None
    if g.get("is_admin") is not None and request.endpoint not in OPEN_PAGES:
        waiting = row("SELECT count(*) AS n FROM host_reviews WHERE state = 'open'")["n"]   # never narrowed
        bar = filter_bar()
    return {"bar": bar, "version": VERSION,
            "ops": role == "warehouse", "role_name": ROLES.get(role, ""), "is_admin": g.get("is_admin", False),
            "current_work": g.get("current_work"), "WORK_KINDS": WORK_KINDS, "open_reviews": waiting,
            "can": can, "room_of": room_of, "cannot": cannot, "ANY_FUNCTION": ANY_FUNCTION,
            "fresh": freshness() if role and g.get("is_admin") is not None and request.endpoint not in OPEN_PAGES else None}


def csrf_field():
    if "csrf" not in session:
        session["csrf"] = secrets.token_hex(16)
    return Markup(f'<input type="hidden" name="csrf" value="{session["csrf"]}">')


def qr(payload):
    """An inline SVG QR code for showing on screen. micro=False matters: short
    codes would otherwise become Micro QR, which many scanners do not read
    unless it is switched on."""
    return Markup(segno.make(payload, error="m", micro=False).svg_inline(border=4, omitsize=True))


app.jinja_env.globals.update(csrf_field=csrf_field, code=code, qr=qr, KINDS=KINDS, tag_of=tag_of)


@app.route("/first-run", methods=["GET", "POST"])
def first_run():
    """Setup: reached only while there are no accounts. Whoever installs makes the
    first account, which administers, and says how many people will use it."""
    if request.method == "POST":
        name = " ".join(request.form.get("name", "").split()).lower()[:40]
        password = request.form.get("password", "")
        problem = None
        if SETUP_CODE and not same(request.form.get("code", "").strip().upper(), SETUP_CODE.upper()):
            problem = "That is not the setup code the installer printed. It is also in the settings file on the server."
        elif not name:
            problem = "Enter a name for the account."
        elif password != request.form.get("again", ""):
            problem = "The two passwords are not the same."
        else:
            problem = check_password_ok(password, name)
        if problem is None and request.form.get("people") not in ("one", "team"):
            problem = "Say how many people will use it."
        if problem:
            flash(problem, "error")
        else:
            alone = "true" if request.form["people"] == "one" else "false"
            with db().transaction():
                db().execute("SELECT set_config('app.actor', %s, false)", (name,))
                db().execute("SELECT create_account(%s::text, %s::text, true)", (name, generate_password_hash(password)))
                # One person does every job: nobody else can decide their reviews or confirm their base models.
                db().execute("SELECT set_setting('allow_self_review', %s::text)", (alone,))
                db().execute("SELECT set_setting('confirm_own_base_models', %s::text)", (alone,))
                db().execute("SELECT record_sign_in(%s::text, true)", (name,))
            _ready["accounts"] = True
            session.clear()
            session["user"], session["role"], session["epoch"] = name, "technician", 0
            flash("rekskemma is set up. You are signed in as its administrator.", "ok")
            return redirect(url_for("accounts"))
    return render_template("first_run.html", needs_code=bool(SETUP_CODE), minimum=PASSWORD_MIN)


# What a wrong password is compared against when there is no such account, so
# that a made-up name takes as long to refuse as a real one.
NO_SUCH_ACCOUNT = generate_password_hash(secrets.token_hex(16))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        name = " ".join(request.form.get("name", "").split()).lower()[:40]
        password = request.form.get("password", "")
        role = request.form.get("role")
        account = row("""SELECT name, password_hash, session_epoch, active,
                                locked_until IS NOT NULL AND locked_until > now() AS locked
                         FROM accounts WHERE name = %s""", name) if name else None
        right = check_password_hash(account["password_hash"] if account else NO_SUCH_ACCOUNT, password)
        if account and account["locked"]:
            flash("Too many wrong passwords. Wait five minutes and try again.", "error")
        elif not (account and account["active"] and right):
            if account:
                db().execute("SELECT record_sign_in(%s::text, false)", (name,))
            flash("That name and password do not match.", "error")
        elif role not in ROLES:
            flash("Choose what you do.", "error")
        else:
            db().execute("SELECT record_sign_in(%s::text, true)", (name,))
            session.clear()     # a new session, so nothing set before sign-in carries over
            session["user"], session["role"], session["epoch"] = name, role, account["session_epoch"]
            return redirect(url_for("home"))
    return render_template("login.html", roles=ROLES)


@app.post("/role")
def switch_role():
    session["role"] = "technician" if session.get("role") == "warehouse" else "warehouse"
    flash(f"Now showing the {ROLES[session['role']].lower()} view.", "ok")
    return redirect(url_for("home"))


@app.post("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


@app.errorhandler(404)
def not_found(_exc):
    return render_template("message.html", title="Not found",
                           message="Nothing matches that code or address."), 404


@app.errorhandler(403)
def forbidden(error):
    return render_template("message.html", title="Not allowed", message=error.description), 403


@app.errorhandler(400)
def bad_request(exc):
    return render_template("message.html", title="Something went wrong",
                           message=exc.description), 400


# ---------------------------------------------------------------------------
# Home and scanning
# ---------------------------------------------------------------------------

CART_LIST = """
    SELECT c.*, coalesce((SELECT sum(quantity) FROM cart_lines WHERE cart_id = c.id), 0) AS item_count,
           p.path AS destination
    FROM carts c LEFT JOIN location_paths p ON p.id = c.destination_id
"""


@app.get("/")
def home():
    user = session["user"]
    mine = rows(CART_LIST + " WHERE c.status <> 'closed' AND c.responsible = %s ORDER BY c.id", user)
    claimable = rows(CART_LIST + """ WHERE c.status = 'staged' AND c.responsible <> %s
                                      AND (c.staged_for IS NULL OR c.staged_for = %s) ORDER BY c.id""",
                     user, user)
    chosen = narrow("room", "by")
    test, values = only((WORK_IN_ROOM, chosen["room"]), ("w.opened_by = %s", chosen["by"]))
    work = rows("""SELECT w.id, w.kind, w.title, w.state, w.external_key FROM work_orders w
                   WHERE w.state IN ('open', 'in_progress') AND """ + test + " ORDER BY w.id DESC LIMIT 8", *values)
    test, values = only(("asset_room(d.asset_id) = %s::bigint", chosen["room"]))
    drifting = rows("""SELECT d.asset_id, a.serial, c.name AS commodity, count(*) AS points
                       FROM host_drift d JOIN assets a ON a.id = d.asset_id
                       JOIN commodities c ON c.id = a.commodity_id
                       WHERE d.state <> 'within' AND """ + test + """ GROUP BY d.asset_id, a.serial, c.name
                       ORDER BY d.asset_id LIMIT 10""", *values)
    return render_template("home.html", mine=mine, claimable=claimable, work=work, drifting=drifting)


@app.post("/scan")
@action
def scan():
    prefix, ident = parse_code(request.form.get("code"))
    endpoint, arg = {"BIN": ("bin_page", "bin_id"), "LOC": ("location", "loc_id"),
                     "CART": ("cart", "cart_id"), "CID": ("commodity", "commodity_id"),
                     "AST": ("asset", "asset_id"), "WO": ("work_order", "wo_id")}[prefix]
    return None, url_for(endpoint, **{arg: ident})


# ---------------------------------------------------------------------------
# Locations
# ---------------------------------------------------------------------------

@app.get("/locations")
def locations():
    chosen = narrow("room", "retired")
    test, values = only(("id = %s::bigint", chosen["room"]))
    rooms = rows("""SELECT id, name, kind, wipe_required, retired_at FROM locations
                    WHERE parent_id IS NULL AND (retired_at IS NULL OR %s) AND """ + test + " ORDER BY name",
                 chosen["retired"], *values)
    return render_template("locations.html", rooms=rooms)


@app.post("/locations")
@action
def room_add():
    name = form_text("name", "a name")
    new = row("INSERT INTO locations (kind, name) VALUES ('room', %s) RETURNING id", name)
    return f"Added room {name}.", url_for("location", loc_id=new["id"])


@app.get("/loc/<int:loc_id>")
def location(loc_id):
    loc = row_or_404("""SELECT l.*, p.path FROM locations l JOIN location_paths p ON p.id = l.id
                        WHERE l.id = %s""", loc_id)
    children = rows("""SELECT id, kind, name FROM locations
                       WHERE parent_id = %s AND retired_at IS NULL
                       ORDER BY location_kind_rank(kind), name""", loc_id)
    bins = rows("""SELECT b.id, b.position, b.quantity, c.name AS commodity, c.unit
                   FROM bins b LEFT JOIN commodities c ON c.id = b.commodity_id
                   WHERE b.location_id = %s AND b.retired_at IS NULL
                   ORDER BY b.position NULLS LAST, b.id""", loc_id)
    stock = rows("""WITH RECURSIVE sub AS (
                        SELECT id FROM locations WHERE id = %s
                        UNION ALL
                        SELECT l.id FROM locations l JOIN sub ON l.parent_id = sub.id)
                    SELECT c.id, c.name, c.unit, sum(b.quantity) AS quantity, count(*) AS bins
                    FROM bins b JOIN sub ON sub.id = b.location_id
                    JOIN commodities c ON c.id = b.commodity_id
                    WHERE b.quantity > 0
                    GROUP BY c.id, c.name, c.unit ORDER BY c.name""", loc_id)
    child_kinds = [] if loc["kind"] in ("external", "rack_position") else KINDS[KINDS.index(loc["kind"]) + 1:]
    if loc["kind"] != "row":
        child_kinds = [k for k in child_kinds if k != "rack_position"]
    return render_template("location.html", loc=loc, children=children, bins=bins,
                           stock=stock, child_kinds=child_kinds)


@app.post("/loc/<int:loc_id>/child")
@action
def location_child(loc_id):
    name = form_text("name", "a name")
    kind = request.form.get("kind")
    if kind not in KINDS:
        raise ValueError("Choose what kind of location to add.")
    db().execute("INSERT INTO locations (kind, name, parent_id) VALUES (%s, %s, %s)", (kind, name, loc_id))
    return f"Added {kind} {name}."


@app.post("/loc/<int:loc_id>/bins")
@action
def location_bins(loc_id):
    count = form_qty("count")
    if count > 200:
        raise ValueError("Add at most 200 bins at a time.")
    db().execute("""INSERT INTO bins (location_id, position)
                    SELECT %s, lpad((n.taken + g)::text, 2, '0')
                    FROM generate_series(1, %s::int) g,
                         (SELECT count(*) AS taken FROM bins
                          WHERE location_id = %s AND retired_at IS NULL) n""",
                 (loc_id, count, loc_id))
    return f"Added {count} bin{'s' if count != 1 else ''}. Print their labels below."


@app.post("/loc/<int:loc_id>/rename")
@action
def location_rename(loc_id):
    name = form_text("name", "a name")
    db().execute("UPDATE locations SET name = %s WHERE id = %s", (name, loc_id))
    return f"Renamed to {name}."


@app.post("/loc/<int:loc_id>/move")
@action
def location_move(loc_id):
    _, parent = parse_code(request.form.get("code"), "LOC")
    db().execute("UPDATE locations SET parent_id = %s WHERE id = %s", (parent, loc_id))
    return "Moved. Everything inside it moved with it."


@app.post("/loc/<int:loc_id>/wipe")
@action
def location_wipe(loc_id):
    """Whether data must be eradicated before a drive leaves this room. An
    administrator's decision; the change is logged by the database."""
    if not g.get("is_admin"):
        raise ValueError("Only an administrator can change a room's rule for data eradication.")
    room = row_or_404("SELECT name, kind, wipe_required FROM locations WHERE id = %s", loc_id)
    if room["kind"] != "room":
        raise ValueError("The rule is set per room.")
    want = request.form.get("required") == "yes"
    if want == room["wipe_required"]:
        return "The rule is already set that way."
    if not want and request.form.get("understood") != "yes":
        raise ValueError("Tick the box to confirm that drives will be able to leave this room without being wiped.")
    db().execute("UPDATE locations SET wipe_required = %s WHERE id = %s", (want, loc_id))
    return (f"Drives must now be wiped or destroyed before they leave {room['name']}." if want
            else f"Drives can now leave {room['name']} without being wiped.")


@app.post("/loc/<int:loc_id>/retire")
@action
def location_retire(loc_id):
    parent = row_or_404("SELECT parent_id FROM locations WHERE id = %s", loc_id)["parent_id"]
    db().execute("UPDATE locations SET retired_at = now() WHERE id = %s AND retired_at IS NULL", (loc_id,))
    return "Location retired.", url_for("location", loc_id=parent) if parent else url_for("locations")


# ---------------------------------------------------------------------------
# Bins
# ---------------------------------------------------------------------------

@app.get("/bin/<int:bin_id>")
def bin_page(bin_id):
    this = row_or_404("""SELECT b.*, c.name AS commodity, c.unit, c.tracking, p.path
                         FROM bins b LEFT JOIN commodities c ON c.id = b.commodity_id
                         JOIN location_paths p ON p.id = b.location_id
                         WHERE b.id = %s""", bin_id)
    commodities = rows("SELECT id, name, tracking FROM commodities WHERE retired_at IS NULL ORDER BY name")
    my_carts = rows("SELECT id FROM carts WHERE status = 'open' AND responsible = %s ORDER BY id",
                    session["user"])
    assets = rows("""SELECT id, serial, condition, reserved_work_order_id FROM assets
                     WHERE bin_id = %s ORDER BY id""", bin_id)
    held = rows("""SELECT r.work_order_id, r.quantity, w.title FROM stock_reservations r
                   JOIN work_orders w ON w.id = r.work_order_id
                   WHERE r.bin_id = %s AND r.quantity > 0 ORDER BY r.work_order_id""", bin_id)
    return render_template("bin.html", bin=this, commodities=commodities, my_carts=my_carts,
                           assets=assets, held=held,
                           history=movements("m.bin_id = %s", bin_id, limit=15))


@app.post("/bin/<int:bin_id>/receive")
@action
def bin_receive(bin_id):
    this = row_or_404("SELECT commodity_id, quantity FROM bins WHERE id = %s", bin_id)
    commodity_id = this["commodity_id"] if this["quantity"] else request.form.get("commodity_id")
    if not commodity_id:
        raise ValueError("Choose a model.")
    new = row("SELECT receive_asset(%s::bigint, %s::text, %s::bigint, %s::text, NULL, NULL, NULL, %s::text) AS id",
              int(commodity_id), form_text("serial", "a serial", required=False), bin_id, "new",
              form_text("tag", "a tag", required=False, limit=40) or None)
    return f"Received as asset {tag_of(new['id'])}."


@app.post("/bin/<int:bin_id>/add")
@action
def bin_add(bin_id):
    amount = form_qty()
    commodity = request.form.get("commodity_id")
    if commodity:
        db().execute("UPDATE bins SET commodity_id = %s, quantity = quantity + %s WHERE id = %s",
                     (int(commodity), amount, bin_id))
    else:
        db().execute("UPDATE bins SET quantity = quantity + %s WHERE id = %s", (amount, bin_id))
    return f"Added {amount}."


@app.post("/bin/<int:bin_id>/remove")
@action
def bin_remove(bin_id):
    amount = form_qty()
    db().execute("UPDATE bins SET quantity = quantity - %s WHERE id = %s", (amount, bin_id))
    return f"Removed {amount}."


@app.post("/bin/<int:bin_id>/transfer")
@action
def bin_transfer(bin_id):
    amount = form_qty()
    _, target = parse_code(request.form.get("code"), "BIN")
    db().execute("SELECT transfer_stock(%s::bigint, %s::bigint, %s::int)", (bin_id, target, amount))
    return f"Transferred {amount} to bin {target}."


@app.post("/bin/<int:bin_id>/pick")
@action
def bin_pick(bin_id):
    amount = form_qty()
    cart_id = request.form.get("cart_id")
    with db().transaction():  # a refused pick must not leave an empty new cart behind
        if cart_id == "new":
            cart_id = row("SELECT open_cart() AS id")["id"]
        db().execute("SELECT pick_to_cart(%s::bigint, %s::bigint, %s::int)", (int(cart_id), bin_id, amount))
    return f"Picked {amount} into cart {cart_id}."


@app.post("/bin/<int:bin_id>/move")
@action
def bin_move(bin_id):
    _, shelf = parse_code(request.form.get("code"), "LOC")
    position = form_text("position", "a position", required=False, limit=20) or None
    db().execute("UPDATE bins SET location_id = %s, position = %s WHERE id = %s", (shelf, position, bin_id))
    return "Bin moved."


@app.post("/bin/<int:bin_id>/position")
@action
def bin_position(bin_id):
    position = form_text("position", "a position", required=False, limit=20) or None
    db().execute("UPDATE bins SET position = %s WHERE id = %s", (position, bin_id))
    return "Position updated."


@app.post("/bin/<int:bin_id>/retire")
@action
def bin_retire(bin_id):
    shelf = row_or_404("SELECT location_id FROM bins WHERE id = %s", bin_id)["location_id"]
    db().execute("UPDATE bins SET retired_at = now() WHERE id = %s AND retired_at IS NULL", (bin_id,))
    return f"Bin {bin_id} retired.", url_for("location", loc_id=shelf)


# ---------------------------------------------------------------------------
# Commodities
# ---------------------------------------------------------------------------

# commodity_totals for one room: in bins there, and installed there. Takes the room twice.
ROOM_TOTALS = """
    SELECT c.id AS commodity_id, c.name, c.unit, c.tracking, c.retired_at,
           coalesce((SELECT sum(b.quantity) FROM bins b
                     WHERE b.commodity_id = c.id AND location_room(b.location_id) = %s::bigint), 0) AS in_bins,
           NULL::bigint AS in_carts,
           (SELECT count(*) FROM assets a WHERE a.commodity_id = c.id AND a.status = 'installed'
              AND asset_room(a.id) = %s::bigint) AS installed,
           NULL::bigint AS out_with_vendors
    FROM commodities c
"""


@app.get("/commodities")
def commodities():
    chosen = narrow("room", "retired")
    if chosen["room"]:
        # What is in the room. Carts and vendors are in no room, so those counts are left empty.
        listing = rows(ROOM_TOTALS + " WHERE c.retired_at IS NULL OR %s ORDER BY c.name",
                       chosen["room"], chosen["room"], chosen["retired"])
    else:
        listing = rows("""SELECT t.*, c.unit, c.tracking, c.retired_at FROM commodity_totals t
                          JOIN commodities c ON c.id = t.commodity_id
                          WHERE c.retired_at IS NULL OR %s ORDER BY t.name""", chosen["retired"])
    return render_template("commodities.html", commodities=listing)


@app.post("/commodities")
@action
def commodity_add():
    need("logistics", "engineer")
    name = form_text("name", "a name")
    unit = form_text("unit", "a unit", required=False, limit=20) or "each"
    tracking = "serialized" if request.form.get("tracking") == "serialized" else "quantity"
    def units(field):
        text = (request.form.get(field) or "").strip()
        if text and not text.isdigit():
            raise ValueError("Rack units must be a whole number.")
        return int(text) if text else None
    new = row("""INSERT INTO commodities (name, unit, tracking, data_bearing, manufacturer, part_number,
                                          enclosure_units, height_units)
                 VALUES (%s, %s, %s, %s, %s, %s, %s, %s) RETURNING id""",
              name, unit, tracking, bool(request.form.get("data_bearing")),
              form_text("manufacturer", "a maker", required=False) or None,
              form_text("part_number", "a part number", required=False) or None,
              units("enclosure_units"), units("height_units"))
    return f"Added {name}.", url_for("commodity", commodity_id=new["id"])


@app.get("/commodity/<int:commodity_id>")
def commodity(commodity_id):
    this = row_or_404("""SELECT c.*, t.in_bins, t.in_carts, t.installed, t.out_with_vendors FROM commodities c
                         JOIN commodity_totals t ON t.commodity_id = c.id WHERE c.id = %s""", commodity_id)
    room = narrow("room")["room"]
    if room:    # the counts at the head of the sections are for the room too; carts keep theirs
        there = row(ROOM_TOTALS + " WHERE c.id = %s", room, room, commodity_id)
        this.update(in_bins=there["in_bins"], installed=there["installed"], out_with_vendors=None)
    test, values = only(("location_room(b.location_id) = %s::bigint", room))
    in_bins = rows("""SELECT b.id, b.quantity, b.position, p.path
                      FROM bins b JOIN location_paths p ON p.id = b.location_id
                      WHERE b.commodity_id = %s AND b.quantity > 0 AND """ + test + " ORDER BY p.path, b.position",
                   commodity_id, *values)
    in_carts = rows("""SELECT cl.cart_id, cl.quantity, c.responsible, c.status
                       FROM cart_lines cl JOIN carts c ON c.id = cl.cart_id
                       WHERE cl.commodity_id = %s AND cl.quantity > 0 ORDER BY cl.cart_id""",
                    commodity_id)
    assets = []
    if this["tracking"] == "serialized":
        test, values = only(("asset_room(id) = %s::bigint", room))
        assets = rows("""SELECT id, serial, status, condition, location_path, parent_asset_id, slot
                         FROM asset_whereabouts WHERE commodity_id = %s AND status <> 'disposed' AND """ + test + """
                         ORDER BY id LIMIT 100""", commodity_id, *values)
    return render_template("commodity.html", commodity=this, in_bins=in_bins, in_carts=in_carts,
                           assets=assets, conditions=CONDITIONS)


@app.post("/commodity/<int:commodity_id>/receive")
@action
def commodity_receive(commodity_id):
    _, target = parse_code(request.form.get("code"), "BIN")
    new = row("SELECT receive_asset(%s::bigint, %s::text, %s::bigint, %s::text, %s::text, NULL, NULL, %s::text) AS id",
              commodity_id, form_text("serial", "a serial", required=False),
              target, request.form.get("condition") or "new",
              form_text("owner", "an owner", required=False) or None,
              form_text("tag", "a tag", required=False, limit=40) or None)
    return f"Received as asset {tag_of(new['id'])}.", url_for("asset", asset_id=new["id"])


@app.post("/commodity/<int:commodity_id>/rename")
@action
def commodity_rename(commodity_id):
    need("logistics", "engineer")
    name = form_text("name", "a name")
    unit = form_text("unit", "a unit", required=False, limit=20) or "each"
    db().execute("UPDATE commodities SET name = %s, unit = %s WHERE id = %s", (name, unit, commodity_id))
    return "Commodity updated."


# ---------------------------------------------------------------------------
# Carts
# ---------------------------------------------------------------------------

@app.get("/carts")
def carts():
    test, values = only(("c.responsible = %s", narrow("by")["by"]))
    listing = rows(CART_LIST + " WHERE c.status <> 'closed' AND " + test + " ORDER BY c.id", *values)
    return render_template("carts.html", carts=listing)


@app.post("/carts")
@action
def cart_open():
    new = row("SELECT open_cart() AS id")
    return f"Opened cart {new['id']}.", url_for("cart", cart_id=new["id"])


@app.get("/cart/<int:cart_id>")
def cart(cart_id):
    this = row_or_404("""SELECT c.*, p.path AS destination FROM carts c
                         LEFT JOIN location_paths p ON p.id = c.destination_id
                         WHERE c.id = %s""", cart_id)
    lines = rows("""SELECT cl.commodity_id, cl.quantity, c.name, c.unit, c.tracking
                    FROM cart_lines cl JOIN commodities c ON c.id = cl.commodity_id
                    WHERE cl.cart_id = %s AND cl.quantity > 0 ORDER BY c.name""", cart_id)
    user = session["user"]
    return render_template(
        "cart.html", cart=this, lines=lines,
        loose=[line for line in lines if line["tracking"] != "serialized"],
        assets=rows("""SELECT a.id, a.serial, a.condition, c.name AS commodity FROM assets a
                       JOIN commodities c ON c.id = a.commodity_id WHERE a.cart_id = %s ORDER BY a.id""", cart_id),
        work=row("SELECT id, title FROM work_orders WHERE id = %s", this["work_order_id"]),
        mine=this["responsible"] == user,
        can_claim=this["status"] == "staged"
        and (this["responsible"] == user or this["staged_for"] in (None, user)),
        rooms=rows("SELECT id, name FROM locations WHERE kind = 'room' AND retired_at IS NULL ORDER BY name"),
        people=[r["actor"] for r in rows("SELECT DISTINCT actor FROM movements ORDER BY 1")],
        history=movements("m.cart_id = %s", cart_id, limit=30))


@app.post("/cart/<int:cart_id>/pick")
@action
def cart_pick(cart_id):
    amount = form_qty()
    _, source = parse_code(request.form.get("code"), "BIN")
    db().execute("SELECT pick_to_cart(%s::bigint, %s::bigint, %s::int)", (cart_id, source, amount))
    return f"Picked {amount} from bin {source}."


@app.post("/cart/<int:cart_id>/add-asset")
@action
def cart_add_asset(cart_id):
    _, asset_id = parse_code(request.form.get("code"), "AST")
    db().execute("SELECT asset_to_cart(%s::bigint, %s::bigint)", (asset_id, cart_id))
    return f"Asset {tag_of(asset_id)} is in the cart."


@app.post("/cart/<int:cart_id>/put")
@action
def cart_put(cart_id):
    amount = form_qty()
    commodity_id = int(request.form.get("commodity_id") or 0)
    _, target = parse_code(request.form.get("code"), "BIN")
    db().execute("SELECT put_away(%s::bigint, %s::bigint, %s::bigint, %s::int)",
                 (cart_id, commodity_id, target, amount))
    return f"Put {amount} away in bin {target}."


@app.post("/cart/<int:cart_id>/use")
@action
def cart_use(cart_id):
    amount = form_qty()
    commodity_id = int(request.form.get("commodity_id") or 0)
    note = form_text("note", "a note", required=False, limit=200) or None
    db().execute("SELECT use_from_cart(%s::bigint, %s::bigint, %s::int, %s::text)",
                 (cart_id, commodity_id, amount, note))
    return f"Recorded {amount} used."


@app.post("/cart/<int:cart_id>/stage")
@action
def cart_stage(cart_id):
    staged_for = form_text("staged_for", "a name", required=False, limit=40).lower() or None
    destination = request.form.get("destination_id")
    db().execute("SELECT stage_cart(%s::bigint, %s::text, %s::bigint)",
                 (cart_id, staged_for, int(destination) if destination else None))
    return f"Cart staged for {staged_for or 'anyone'}. You stay responsible until it is claimed."


@app.post("/cart/<int:cart_id>/claim")
@action
def cart_claim(cart_id):
    db().execute("SELECT claim_cart(%s::bigint)", (cart_id,))
    return f"You are now responsible for cart {cart_id}."


@app.post("/cart/<int:cart_id>/close")
@action
def cart_close(cart_id):
    db().execute("SELECT close_cart(%s::bigint)", (cart_id,))
    return f"Cart {cart_id} closed.", url_for("carts")


# ---------------------------------------------------------------------------
# History
# ---------------------------------------------------------------------------

def describe(m):
    """One movement-log row as a sentence."""
    kind, note = m["kind"], m["note"]
    amount = abs(m["quantity_delta"] or 0)
    what = m["commodity"] or "items"
    b, c, a = m["bin_id"], m["cart_id"], tag_of(m["asset_id"])
    if kind == "stock":
        gained = m["quantity_delta"] > 0
        if c:
            return (f"Put away {amount} {what} from cart {c} into bin {b}" if gained
                    else f"Picked {amount} {what} from bin {b} into cart {c}")
        if m["transfer_id"]:
            return f"Transferred {amount} {what} {'into' if gained else 'out of'} bin {b}"
        return f"Added {amount} {what} to bin {b}" if gained else f"Removed {amount} {what} from bin {b}"
    sentences = {
        "bin_created": f"Created bin {b}",
        "bin_moved": f"Moved bin {b} to another shelf",
        "bin_retired": f"Retired bin {b}",
        "bin_restored": f"Restored bin {b}",
        "bin_assigned": f"Set bin {b} to hold {m['commodity'] or 'nothing'}",
        "location_created": f"Created location {note}",
        "location_moved": f"Moved location {m['location_id']} to a new parent",
        "location_renamed": f"Renamed location: {note}",
        "location_retired": f"Retired location {m['location_id']}",
        "location_restored": f"Restored location {m['location_id']}",
        "cart_opened": f"Opened cart {c}",
        "cart_staged": f"Staged cart {c} ({note})",
        "cart_claimed": f"Claimed cart {c} ({note})",
        "cart_used": f"Used {amount} {what} from cart {c}" + (f": {note}" if note else ""),
        "cart_closed": f"Closed cart {c}",
        # Serialized assets (the schema supports them; screens come later).
        "asset_received": f"Received {what} as asset {a}",
        "asset_to_bin": f"Put asset {a} ({what}) in bin {b}",
        "asset_to_cart": f"Put asset {a} ({what}) in cart {c}",
        "asset_installed": f"Installed asset {a} ({what}) {note}",
        "asset_sent_out": f"Sent asset {a} ({what}) out {note}",
        "asset_returned": f"Asset {a} ({what}) came back {note}",
        "asset_sanitized": f"Sanitized asset {a} ({what}): {note}",
        "asset_condition": f"Asset {a} ({what}) condition {note}",
        "asset_owner": f"Asset {a} ({what}) owner {note}",
        "asset_tag": f"Asset {a} ({what}) tag corrected: {note}",
        "asset_disposed": f"Disposed of asset {a} ({what}): {note}",
        # Fingerprints: what a host is expected to contain.
        "host_base_set": f"Set the base model of asset {a}: {note}",
        "base_model_created": f"Made a new base model: {note}",
        "model_rejected": f"Rejected model {note}",
        "account_created": f"Added the account {note}",
        "account_changed": f"Changed the account {note}",
        "setting_changed": f"Changed the setting {note}",
        "group_changed": f"Group {note}",
        "step_proposed": f"Proposed a change of base model: {note}",
        "step_confirmed": f"Confirmed a change of base model: {note}",
        "step_rejected": f"Rejected a change of base model: {note}",
        "review_followed": f"Asset {a} followed a confirmed change: {note}",
        "replacement_requested": f"Asked for asset {a} to be put back: {note}",
        "replacement_closed": f"Asset {a} was put back: {note}",
        # Work orders and reservation.
        "work_order_opened": f"Opened work order {m.get('work_order_id')}: {note}",
        "work_order_linked": f"Paired work order {m.get('work_order_id')} with {note}",
        "work_order_state": f"Work order {m.get('work_order_id')} state {note}",
        "work_order_closed": f"Closed work order {m.get('work_order_id')}: {note}",
        "stock_reserved": f"Reserved {amount} {what} in bin {b} for work order {m.get('work_order_id')}",
        "stock_released": f"Released {amount} {what} in bin {b} from work order {m.get('work_order_id')}",
        "stock_borrowed": f"Borrowed stock, bin {b}: {amount} {what} {note}",
        "asset_reserved": f"Reserved asset {a} ({what}) for work order {m.get('work_order_id')}",
        "asset_released": f"Released asset {a} ({what}) from work order {m.get('work_order_id')}",
        "asset_borrowed": f"Borrowed asset {a} ({what}) {note}",
    }
    return sentences.get(kind, kind)


def movements(where="true", *params, limit=200):
    found = rows(f"""SELECT m.*, c.name AS commodity FROM movements m
                     LEFT JOIN commodities c ON c.id = m.commodity_id
                     WHERE {where} ORDER BY m.id DESC LIMIT {int(limit)}""", *params)
    return [{"at": m["at"].strftime("%Y-%m-%d %H:%M"), "actor": m["actor"], "text": describe(m)}
            for m in found]


@app.get("/history")
def history():
    chosen = narrow("room", "by", "days")
    test, values = only(
        # every way a log entry can name a place
        ("""%s::bigint IN (location_room(m.location_id), location_room(m.from_location_id), location_room(m.to_location_id),
                           location_room((SELECT location_id FROM bins WHERE id = m.bin_id)),
                           (SELECT last_room_id FROM assets WHERE id = m.asset_id))""", chosen["room"]),
        ("m.actor = %s", chosen["by"]),
        ("m.at > now() - make_interval(days => %s::int)", chosen["days"]))
    return render_template("history.html", history=movements(test, *values), narrowed=bool(values))


# ---------------------------------------------------------------------------
# Labels (ZPL straight to the printer's raw port)
# ---------------------------------------------------------------------------
# Sized for a 2 x 1 inch label on a 300 dpi printer (600 x 300 dots). Change
# ^PW/^LL and the ^FO positions for other stock.

def zpl_text(value):
    return re.sub(r"[\^~\\]", " ", str(value))[:40]


def label_zpl(payload, heading, detail=""):
    return ("^XA^CI28^PW600^LL300"
            f"^FO30,45^BQN,2,8^FDQA,{payload}^FS"
            f"^FO250,60^A0N,60,60^FD{zpl_text(heading)}^FS"
            f"^FO250,140^A0N,40,40^FB330,3,0,L^FD{zpl_text(detail)}^FS"
            "^XZ")


def send_labels(labels):
    """Print the labels, or show the ZPL when no printer is configured."""
    zpl = "\n".join(labels)
    if not PRINTER_HOST:
        return render_template("label.html", zpl=zpl, count=len(labels), back=back())
    try:
        with socket.create_connection((PRINTER_HOST, PRINTER_PORT), timeout=5) as printer:
            printer.sendall(zpl.encode("utf-8"))
    except OSError as exc:
        flash(f"Could not reach the printer at {PRINTER_HOST}: {exc}", "error")
    else:
        flash(f"Sent {len(labels)} label{'s' if len(labels) != 1 else ''} to the printer.", "ok")
    return redirect(back())


@app.post("/label/bin/<int:bin_id>")
def label_bin(bin_id):
    row_or_404("SELECT id FROM bins WHERE id = %s", bin_id)
    return send_labels([label_zpl(code("BIN", bin_id), "BIN", f"{bin_id:06d}")])


@app.post("/label/location/<int:loc_id>")
def label_location(loc_id):
    loc = row_or_404("SELECT kind, name FROM locations WHERE id = %s", loc_id)
    return send_labels([label_zpl(code("LOC", loc_id), loc["kind"].upper(), loc["name"])])


@app.post("/label/shelf-bins/<int:loc_id>")
def label_shelf_bins(loc_id):
    found = rows("""SELECT id FROM bins WHERE location_id = %s AND retired_at IS NULL
                    ORDER BY position NULLS LAST, id""", loc_id)
    if not found:
        abort(404)
    return send_labels([label_zpl(code("BIN", b["id"]), "BIN", f"{b['id']:06d}") for b in found])


@app.post("/label/cart/<int:cart_id>")
def label_cart(cart_id):
    row_or_404("SELECT id FROM carts WHERE id = %s", cart_id)
    return send_labels([label_zpl(code("CART", cart_id), "CART", f"{cart_id:06d}")])


# ---------------------------------------------------------------------------
# Serialized assets
# ---------------------------------------------------------------------------

ASSET = """
    SELECT a.*, c.name AS commodity, c.data_bearing, w.location_path,
           p.serial AS parent_serial, pcm.name AS parent_commodity, bm.name AS base_name,
           ct.responsible AS cart_responsible, ct.status AS cart_status, bp.path AS bin_path,
           rw.title AS reserved_title
    FROM assets a
    JOIN commodities c ON c.id = a.commodity_id
    JOIN asset_whereabouts w ON w.id = a.id
    LEFT JOIN assets p ON p.id = a.parent_asset_id
    LEFT JOIN commodities pcm ON pcm.id = p.commodity_id
    LEFT JOIN base_models bm ON bm.id = a.base_model_id
    LEFT JOIN carts ct ON ct.id = a.cart_id
    LEFT JOIN bins b ON b.id = a.bin_id
    LEFT JOIN location_paths bp ON bp.id = b.location_id
    LEFT JOIN work_orders rw ON rw.id = a.reserved_work_order_id
    WHERE a.id = %s
"""


def host_contents(host):
    """What is installed in an asset, one row each, set against its base model.

    A base model expects a count of each part class, not particular devices. So a
    part is marked on its own when it is not expected at all or is a model nobody
    has accepted; too many of a class is said on every part of that class; and
    each class that is short gets a row of its own, since there is no device to mark.
    """
    based = host["base_model_id"] is not None
    parts = rows("""
        SELECT a.id, a.tag, a.serial, a.slot, a.condition, c.name AS commodity, cls.part_class_id, pc.name AS part_class,
               EXISTS (SELECT 1 FROM host_expected e
                       JOIN part_class_members m ON m.part_class_id = e.part_class_id AND m.commodity_id = a.commodity_id
                       JOIN accepted_models am ON am.base_model_id = %s AND am.part_class_id = e.part_class_id
                                              AND am.model_key = model_key(a.vendor, a.vendor_model, a.commodity_id)
                       WHERE e.asset_id = a.parent_asset_id) AS accepted
        FROM assets a JOIN commodities c ON c.id = a.commodity_id
        LEFT JOIN LATERAL (SELECT min(e.part_class_id) AS part_class_id FROM host_expected e
                           JOIN part_class_members m ON m.part_class_id = e.part_class_id
                           WHERE e.asset_id = a.parent_asset_id AND m.commodity_id = a.commodity_id) cls ON true
        LEFT JOIN part_classes pc ON pc.id = cls.part_class_id
        WHERE a.parent_asset_id = %s AND a.status = 'installed'
        ORDER BY a.slot NULLS LAST, a.id""", host["base_model_id"], host["id"])
    counts = {d["part_class_id"]: d for d in rows(
        """SELECT part_class_id, part_class, expected_count, installed FROM host_drift
           WHERE asset_id = %s AND part_class_id IS NOT NULL AND state IN ('within', 'below', 'above')""", host["id"])}
    out = []
    for p in parts:
        flag = None
        if based:
            count = counts.get(p["part_class_id"])
            if p["part_class_id"] is None:
                flag = ("unplanned", "Not expected")
            elif not p["accepted"]:
                flag = ("new_model", "New model")
            elif count and count["installed"] > count["expected_count"]:
                flag = ("above", f"{count['installed']} installed, {count['expected_count']} expected")
            else:
                flag = ("within", "Expected")
        out.append({**p, "flag": flag, "missing": False})
    for count in sorted(counts.values(), key=lambda d: d["part_class"]):
        short = count["expected_count"] - count["installed"]
        if short > 0:
            out.append({"id": None, "tag": None, "serial": None, "slot": None, "condition": None, "missing": True,
                        "commodity": count["part_class"], "part_class": count["part_class"],
                        "flag": ("below", f"Missing: {short} of {count['expected_count']}")})
    return out


@app.get("/asset/<int:asset_id>")
def asset(asset_id):
    this = row_or_404(ASSET, asset_id)
    user = session["user"]
    in_my_cart = this["status"] == "in_cart" and this["cart_responsible"] == user and this["cart_status"] == "open"
    drift = rows("SELECT state FROM host_drift WHERE asset_id = %s", asset_id) if this["base_model_id"] else []
    return render_template(
        "asset.html", asset=this,
        # It can be moved from a bin, from where it is installed, or from a cart you hold.
        movable=this["status"] in ("in_stock", "installed") or in_my_cart,
        contents=host_contents(this), still_building=bool(drift) and any(d["state"] != "within" for d in drift),
        replacement=row("""SELECT id, wanted, note, link, requested_by FROM replacement_requests
                           WHERE host_asset_id = %s AND state = 'open' ORDER BY id DESC LIMIT 1""", asset_id),
        open_review=row("SELECT id FROM host_reviews WHERE host_asset_id = %s AND state = 'open'", asset_id),
        bases=rows("""SELECT id, name FROM base_models WHERE commodity_id = %s AND retired_at IS NULL
                      ORDER BY name""", this["commodity_id"]),
        classes=rows("SELECT id, name FROM part_classes WHERE retired_at IS NULL ORDER BY name"),
        my_carts=rows("SELECT id FROM carts WHERE status = 'open' AND responsible = %s ORDER BY id", user),
        conditions=CONDITIONS, disposals=DISPOSALS,
        history=movements("m.asset_id = %s", asset_id, limit=25))


@app.post("/asset/<int:asset_id>/tag")
@action
def asset_tag(asset_id):
    old = tag_of(asset_id)
    db().execute("SELECT set_asset_tag(%s::bigint, %s::text)", (asset_id, form_text("tag", "the tag", limit=40)))
    g.pop("asset_tags", None)
    return f"Tag corrected from {old} to {tag_of(asset_id)}. Relabel the item if its label is wrong."


@app.post("/asset/<int:asset_id>/to-cart")
@action
def asset_pick(asset_id):
    cart_id = request.form.get("cart_id")
    with db().transaction():
        if cart_id == "new":
            cart_id = row("SELECT open_cart() AS id")["id"]
        db().execute("SELECT asset_to_cart(%s::bigint, %s::bigint)", (asset_id, int(cart_id)))
    return f"Asset {tag_of(asset_id)} is in cart {cart_id}."


@app.post("/asset/<int:asset_id>/to-bin")
@action
def asset_store(asset_id):
    _, target = parse_code(request.form.get("code"), "BIN")
    condition = request.form.get("condition") or None
    if row_or_404("SELECT status FROM assets WHERE id = %s", asset_id)["status"] == "out":
        db().execute("SELECT return_asset(%s::bigint, %s::bigint, %s::text)",
                     (asset_id, target, condition or "tested"))
    else:
        db().execute("SELECT asset_to_bin(%s::bigint, %s::bigint, %s::text)", (asset_id, target, condition))
    return f"Asset {tag_of(asset_id)} is in bin {target}."


@app.post("/asset/<int:asset_id>/install")
@action
def asset_install(asset_id):
    prefix, target = parse_code(request.form.get("code"))
    slot = form_text("slot", "a slot", required=False, limit=30) or None
    if prefix == "AST":
        # "U12" or "12" for a rack-mounted device going into an enclosure is a rack unit.
        unit = re.fullmatch(r"[Uu]?\s*(\d{1,3})", slot or "")
        racked = row("""SELECT (pc.enclosure_units IS NOT NULL AND c.height_units IS NOT NULL) AS yes
                        FROM assets a JOIN commodities c ON c.id = a.commodity_id,
                             assets p JOIN commodities pc ON pc.id = p.commodity_id
                        WHERE a.id = %s AND p.id = %s""", asset_id, target)
        if racked and racked["yes"] and unit:
            db().execute("SELECT install_asset(%s::bigint, %s::bigint, NULL, NULL, %s::int)",
                         (asset_id, target, int(unit.group(1))))
        else:
            db().execute("SELECT install_asset(%s::bigint, %s::bigint, %s::text, NULL)", (asset_id, target, slot))
        return f"Installed in asset {tag_of(target)}."
    if prefix == "LOC":
        db().execute("SELECT install_asset(%s::bigint, NULL, NULL, %s::bigint)", (asset_id, target))
        return "Installed at that rack position."
    raise ValueError("Scan the asset it goes into, or the rack position for a rack enclosure.")


@app.post("/asset/<int:asset_id>/condition")
@action
def asset_condition(asset_id):
    condition = request.form.get("condition")
    db().execute("SELECT set_asset_condition(%s::bigint, %s::text, %s::text)",
                 (asset_id, condition, form_text("note", "a note", required=False, limit=200) or None))
    return f"Marked {condition}."


@app.post("/asset/<int:asset_id>/owner")
@action
def asset_owner(asset_id):
    db().execute("SELECT set_asset_owner(%s::bigint, %s::text)",
                 (asset_id, form_text("owner", "an owner", required=False) or None))
    return "Owner updated."


@app.post("/asset/<int:asset_id>/sanitize")
@action
def asset_sanitize(asset_id):
    db().execute("SELECT sanitize_asset(%s::bigint, %s::text)", (asset_id, form_text("method", "how it was sanitized")))
    return "Sanitization recorded."


def exit_location(name, exit_kind):
    """The external location with this name, made on first use. Assets leave to a location."""
    found = row("""SELECT id FROM locations WHERE kind = 'external' AND exit_kind = %s
                   AND lower(name) = lower(%s) AND retired_at IS NULL""", exit_kind, name)
    if found:
        return found["id"]
    return row("INSERT INTO locations (kind, name, exit_kind) VALUES ('external', %s, %s) RETURNING id",
               name, exit_kind)["id"]


@app.post("/asset/<int:asset_id>/send-out")
@action
def asset_send_out(asset_id):
    to = form_text("to", "who it is going to")
    db().execute("SELECT send_asset_out(%s::bigint, %s::bigint)", (asset_id, exit_location(to, "vendor")))
    return f"Sent out to {to}."


@app.post("/asset/<int:asset_id>/dispose")
@action
def asset_dispose(asset_id):
    method = request.form.get("method")
    if method not in DISPOSALS:
        raise ValueError("Choose how it is being disposed of.")
    db().execute("SELECT dispose_asset(%s::bigint, %s::bigint, %s::text)",
                 (asset_id, exit_location(DISPOSALS[method], method),
                  form_text("witness", "a witness", required=False, limit=40) or None))
    return f"Disposed of: {DISPOSALS.get(method, method).lower()}."


@app.post("/asset/<int:asset_id>/reserve")
@action
def asset_reserve(asset_id):
    if not g.get("current_work"):
        db()
    if not g.get("current_work"):
        raise ValueError("Choose a work order to work on first.")
    db().execute("SELECT reserve_asset(%s::bigint, %s::bigint)", (g.current_work["id"], asset_id))
    return f"Held for work order {g.current_work['id']}."


@app.post("/asset/<int:asset_id>/release")
@action
def asset_release(asset_id):
    db().execute("SELECT release_asset(%s::bigint)", (asset_id,))
    return "No longer held."


@app.post("/asset/<int:asset_id>/base")
@action
def asset_base(asset_id):
    db().execute("SELECT set_host_base(%s::bigint, %s::bigint)", (asset_id, int(request.form.get("base_id") or 0)))
    return "Base model set."


@app.post("/asset/<int:asset_id>/review")
@action
def asset_review(asset_id):
    review = row("SELECT request_review(%s::bigint) AS id", asset_id)["id"]
    return f"Review {review} is waiting for a lead."


@app.post("/label/asset/<int:asset_id>")
def label_asset(asset_id):
    this = row_or_404("""SELECT a.serial, c.name FROM assets a JOIN commodities c ON c.id = a.commodity_id
                         WHERE a.id = %s""", asset_id)
    return send_labels([label_zpl(code("AST", asset_id), tag_of(asset_id),
                                  f"{this['name']} {this['serial'] or ''}")])


# ---------------------------------------------------------------------------
# Models and part classes (what hosts are expected to contain)
# ---------------------------------------------------------------------------

@app.get("/setup")
def setup():
    return render_template(
        "setup.html",
        classes=rows("""SELECT pc.id, pc.name,
                               (SELECT string_agg(c.name, ', ' ORDER BY c.name) FROM part_class_members m
                                JOIN commodities c ON c.id = m.commodity_id WHERE m.part_class_id = pc.id) AS members
                        FROM part_classes pc WHERE pc.retired_at IS NULL ORDER BY pc.name"""),
        bases=rows("""SELECT b.id, b.name, c.name AS commodity, pb.name AS parent,
                             (SELECT count(*) FROM assets a WHERE a.base_model_id = b.id) AS hosts,
                             (SELECT string_agg(pc.name || ' x ' || r.expected_count, ', ' ORDER BY pc.name)
                              FROM base_model_requirements r JOIN part_classes pc ON pc.id = r.part_class_id
                              WHERE r.base_model_id = b.id) AS requirements
                      FROM base_models b JOIN commodities c ON c.id = b.commodity_id
                      LEFT JOIN base_models pb ON pb.id = b.parent_base_id
                      WHERE b.retired_at IS NULL ORDER BY c.name, b.name"""),
        serialized=rows("""SELECT id, name FROM commodities
                           WHERE tracking = 'serialized' AND retired_at IS NULL ORDER BY name"""))


@app.post("/setup/class")
@action
def setup_class():
    need("engineer")
    name = form_text("name", "a name")
    db().execute("INSERT INTO part_classes (name) VALUES (%s)", (name,))
    return f"Added part class {name}."


@app.post("/setup/member")
@action
def setup_member():
    need("engineer")
    db().execute("""INSERT INTO part_class_members (part_class_id, commodity_id) VALUES (%s, %s)
                    ON CONFLICT DO NOTHING""",
                 (int(request.form.get("class_id") or 0), int(request.form.get("commodity_id") or 0)))
    return "Added to the class."


@app.post("/setup/base")
@action
def setup_base():
    need("engineer")
    name = form_text("name", "a name")
    db().execute("INSERT INTO base_models (commodity_id, name) VALUES (%s, %s)",
                 (int(request.form.get("commodity_id") or 0), name))
    return f"Added base model {name}."


@app.post("/setup/requirement")
@action
def setup_requirement():
    need("engineer")
    db().execute("""INSERT INTO base_model_requirements (base_model_id, part_class_id, expected_count)
                    VALUES (%s, %s, %s)
                    ON CONFLICT (base_model_id, part_class_id)
                    DO UPDATE SET expected_count = EXCLUDED.expected_count""",
                 (int(request.form.get("base_id") or 0), int(request.form.get("class_id") or 0),
                  int(request.form.get("count") or 0)))
    # Setting up a base accepts the class's listed models to start with. Later models
    # are accepted only through a review.
    db().execute("""SELECT accept_model(%s::bigint, m.part_class_id, m.commodity_id)
                    FROM part_class_members m WHERE m.part_class_id = %s""",
                 (int(request.form.get("base_id") or 0), int(request.form.get("class_id") or 0)))
    return "Requirement saved."


# ---------------------------------------------------------------------------
# Work orders
# ---------------------------------------------------------------------------

@app.get("/work")
def work():
    chosen = narrow("room", "by")
    test, values = only((WORK_IN_ROOM, chosen["room"]), ("w.opened_by = %s", chosen["by"]))
    listing = rows("""SELECT w.*,
                             (SELECT count(*) FROM work_order_lines l WHERE l.work_order_id = w.id) AS line_count,
                             (SELECT coalesce(sum(p.shortfall), 0) FROM work_order_progress p
                              WHERE p.work_order_id = w.id) AS shortfall
                      FROM work_orders w WHERE w.state IN ('open', 'in_progress') AND """ + test + """
                      ORDER BY w.id DESC""", *values)
    return render_template("work.html", work=listing)


@app.post("/work")
@action
def work_open():
    kind = request.form.get("kind")
    subject = None
    if request.form.get("code", "").strip():
        _, subject = parse_code(request.form.get("code"), "AST")
    new = row("""SELECT open_work_order(%s::text, %s::text, %s::bigint, %s::text, %s::text, %s::text) AS id""",
              kind, form_text("title", "a title", limit=120), subject,
              form_text("system", "a system", required=False, limit=30) or None,
              form_text("key", "a key", required=False, limit=40) or None,
              form_text("url", "a link", required=False, limit=300) or None)
    return f"Opened work order {new['id']}.", url_for("work_order", wo_id=new["id"])


@app.get("/work/<int:wo_id>")
def work_order(wo_id):
    this = row_or_404("""SELECT w.*, a.serial AS asset_serial, c.name AS asset_commodity
                         FROM work_orders w LEFT JOIN assets a ON a.id = w.asset_id
                         LEFT JOIN commodities c ON c.id = a.commodity_id WHERE w.id = %s""", wo_id)
    active = this["state"] in ("open", "in_progress")
    return render_template(
        "work_order.html", wo=this, active=active,
        progress=rows("SELECT * FROM work_order_progress WHERE work_order_id = %s ORDER BY line_id", wo_id),
        targets=rows("""SELECT s.target_id, s.stage, s.asset_id, a.serial, bm.name AS base, lp.path
                        FROM work_order_target_status s
                        LEFT JOIN assets a ON a.id = s.asset_id
                        LEFT JOIN base_models bm ON bm.id = s.base_model_id
                        LEFT JOIN location_paths lp ON lp.id = s.location_id
                        WHERE s.work_order_id = %s ORDER BY s.target_id""", wo_id),
        held=rows("""SELECT r.bin_id, r.quantity, c.name FROM stock_reservations r
                     JOIN bins b ON b.id = r.bin_id LEFT JOIN commodities c ON c.id = b.commodity_id
                     WHERE r.work_order_id = %s AND r.quantity > 0 ORDER BY r.bin_id""", wo_id),
        held_assets=row("SELECT count(*) AS n FROM assets WHERE reserved_work_order_id = %s", wo_id)["n"],
        carts=rows(CART_LIST + " WHERE c.work_order_id = %s AND c.status <> 'closed' ORDER BY c.id", wo_id),
        blockers=row("SELECT work_order_blockers(%s::bigint) AS why", wo_id)["why"] if active else [],
        commodities=rows("SELECT id, name FROM commodities WHERE retired_at IS NULL ORDER BY name"),
        classes=rows("SELECT id, name FROM part_classes WHERE retired_at IS NULL ORDER BY name"),
        bases=rows("""SELECT b.id, b.name, c.name AS commodity FROM base_models b
                      JOIN commodities c ON c.id = b.commodity_id WHERE b.retired_at IS NULL ORDER BY 3, 2"""),
        off=not_on_order(wo_id) if this["kind"] in ("receiving", "project") else [],
        history=movements("m.work_order_id = %s", wo_id, limit=40))


@app.post("/work/<int:wo_id>/start")
@action
def work_start(wo_id):
    this = row_or_404("SELECT id, state FROM work_orders WHERE id = %s", wo_id)
    if this["state"] not in ("open", "in_progress"):
        raise ValueError(f"Work order {wo_id} is {this['state']}.")
    session["work_order"] = wo_id
    return f"Working on work order {wo_id}. Everything you scan is recorded under it."


@app.post("/work/stop")
@action
def work_stop():
    session.pop("work_order", None)
    return "No work order chosen."


@app.post("/work/<int:wo_id>/line")
@action
def work_line(wo_id):
    kind, _, ident = (request.form.get("item") or "").partition(":")
    if kind not in ("c", "p") or not ident.isdigit():
        raise ValueError("Choose what is needed.")
    db().execute("""INSERT INTO work_order_lines (work_order_id, commodity_id, part_class_id, quantity)
                    VALUES (%s, %s, %s, %s)""",
                 (wo_id, int(ident) if kind == "c" else None, int(ident) if kind == "p" else None, form_qty()))
    return "Line added."


@app.post("/work/<int:wo_id>/target")
@action
def work_target(wo_id):
    location = None
    if request.form.get("code", "").strip():
        _, location = parse_code(request.form.get("code"), "LOC")
    db().execute("INSERT INTO work_order_targets (work_order_id, base_model_id, location_id) VALUES (%s, %s, %s)",
                 (wo_id, int(request.form.get("base_id") or 0) or None, location))
    return "Target added."


@app.post("/target/<int:target_id>/assign")
@action
def target_assign(target_id):
    _, asset_id = parse_code(request.form.get("code"), "AST")
    db().execute("SELECT assign_target_asset(%s::bigint, %s::bigint)", (target_id, asset_id))
    return f"Asset {tag_of(asset_id)} linked to the target."


@app.post("/work/<int:wo_id>/reserve")
@action
def work_reserve(wo_id):
    prefix, ident = parse_code(request.form.get("code"))
    if prefix == "AST":
        db().execute("SELECT reserve_asset(%s::bigint, %s::bigint)", (wo_id, ident))
        return f"Asset {tag_of(ident)} held for this work."
    if prefix == "BIN":
        amount = form_qty()
        db().execute("SELECT reserve_stock(%s::bigint, %s::bigint, %s::int)", (wo_id, ident, amount))
        return f"Held {amount} in bin {ident} for this work."
    raise ValueError("Scan a bin (with a quantity) or an asset tag.")


@app.post("/work/<int:wo_id>/borrow")
@action
def work_borrow(wo_id):
    approver = form_text("approver", "who approved it", limit=40)
    prefix, ident = parse_code(request.form.get("code"))
    under_work_order(wo_id)
    if prefix == "AST":
        db().execute("SELECT borrow_reserved_asset(%s::bigint, %s::text)", (ident, approver))
        return f"Borrowed asset {tag_of(ident)}, approved by {approver}."
    if prefix == "BIN":
        amount = form_qty()
        db().execute("SELECT borrow_reserved_stock(%s::bigint, %s::bigint, %s::int, %s::text)",
                     (int(request.form.get("from_wo") or 0), ident, amount, approver))
        return f"Borrowed {amount} from bin {ident}, approved by {approver}."
    raise ValueError("Scan a bin (with a quantity) or an asset tag.")


@app.post("/work/<int:wo_id>/state")
@action
def work_state(wo_id):
    state = request.form.get("state")
    db().execute("SELECT set_work_order_state(%s::bigint, %s::text)", (wo_id, state))
    return f"Marked {state.replace('_', ' ')}."


@app.post("/work/<int:wo_id>/link")
@action
def work_link(wo_id):
    db().execute("SELECT link_work_order(%s::bigint, %s::text, %s::text, %s::text)",
                 (wo_id, form_text("system", "the ticket system", limit=30),
                  form_text("key", "the ticket key", limit=40),
                  form_text("url", "a link", required=False, limit=300) or None))
    return "Paired with the ticket."


@app.post("/work/<int:wo_id>/close")
@action
def work_close(wo_id):
    outcome = "cancelled" if request.form.get("outcome") == "cancelled" else "done"
    db().execute("SELECT close_work_order(%s::bigint, %s::text, %s::boolean)",
                 (wo_id, outcome, bool(request.form.get("force"))))
    if session.get("work_order") == wo_id:
        session.pop("work_order", None)
    return f"Work order {wo_id} closed as {outcome}."


# ---------------------------------------------------------------------------
# Receiving: standing at the door. Pick what the delivery is for, see what is
# due, and receive item after item against it.
# ---------------------------------------------------------------------------

# What came in at the door under a work order, as work_order_progress counts it.
RECEIPT = """m.kind = 'asset_received'
             OR (m.kind = 'stock' AND m.quantity_delta > 0 AND m.cart_id IS NULL AND m.transfer_id IS NULL)"""

# What was received under a work order and is not on it: a receipt of something no
# line names, and the part of a receipt that goes past the count of every line that
# names it. Receipts are counted in the order they came. Takes the work order three times.
NOT_ON_ORDER = """
    WITH receipts AS (
        SELECT m.id, m.at, m.actor, m.commodity_id, m.asset_id, m.bin_id,
               CASE WHEN m.kind = 'asset_received' THEN 1 ELSE m.quantity_delta END AS quantity
        FROM movements m WHERE m.work_order_id = %s AND (""" + RECEIPT + """)
    ), named AS (
        SELECT l.id AS line_id, l.quantity AS needed, l.commodity_id
        FROM work_order_lines l WHERE l.work_order_id = %s AND l.commodity_id IS NOT NULL
        UNION
        SELECT l.id, l.quantity, pm.commodity_id
        FROM work_order_lines l JOIN part_class_members pm ON pm.part_class_id = l.part_class_id
        WHERE l.work_order_id = %s
    ), counted AS (
        SELECT r.id, greatest(0, least(r.quantity, sum(r.quantity) OVER (PARTITION BY n.line_id ORDER BY r.id)
                                                   - n.needed)) AS beyond
        FROM receipts r JOIN named n ON n.commodity_id = r.commodity_id
    ), past AS (
        SELECT id, min(beyond) AS beyond FROM counted GROUP BY id
    )
    SELECT r.id, r.at, r.actor, r.commodity_id, r.asset_id, r.bin_id, r.quantity, c.name AS item, c.unit,
           p.id IS NULL AS no_line, coalesce(p.beyond, r.quantity)::integer AS extra
    FROM receipts r JOIN commodities c ON c.id = r.commodity_id LEFT JOIN past p ON p.id = r.id
    WHERE p.id IS NULL OR p.beyond > 0
    ORDER BY r.id
"""


def not_on_order(wo_id):
    return rows(NOT_ON_ORDER, wo_id, wo_id, wo_id)


def start_receiving(wo_id):
    """Make this the work order being worked on, and go to its receiving page."""
    session["work_order"] = wo_id
    return None, url_for("receive_order", wo_id=wo_id)


@app.get("/receive")
def receive():
    chosen = narrow("room", "by")
    test, values = only((WORK_IN_ROOM, chosen["room"]), ("w.opened_by = %s", chosen["by"]))
    orders = rows("""SELECT w.id, w.kind, w.title, w.state, w.external_system, w.external_key, w.opened_by,
                            (SELECT count(*) FROM work_order_lines l WHERE l.work_order_id = w.id) AS line_count,
                            (SELECT coalesce(sum(greatest(p.needed - p.received, 0)), 0) FROM work_order_progress p
                             WHERE p.work_order_id = w.id) AS due
                     FROM work_orders w
                     WHERE w.state IN ('open', 'in_progress') AND w.kind IN ('receiving', 'project') AND """ + test + """
                     ORDER BY w.id DESC""", *values)
    return render_template("receive.html", orders=orders, tickets=TICKETS)


@app.post("/receive/ticket")
@action
def receive_ticket():
    key = form_text("key", "a ticket number", limit=40)
    existing = paired_work_order(key, closed_too=True)
    if existing:
        if row("SELECT state IN ('open', 'in_progress') AS live FROM work_orders WHERE id = %s", existing)["live"]:
            return start_receiving(existing)
        return None, url_for("receive_order", wo_id=existing)     # that page says it is closed
    if not TICKETS.available:
        raise ValueError("No ticket system is connected. Choose an open order, or start a delivery with no order.")
    return start_receiving(open_from_ticket(key, "receiving"))


@app.post("/receive/none")
@action
def receive_unordered():
    what = form_text("what", "what arrived and from whom", limit=96)
    return start_receiving(row("SELECT open_work_order('receiving', %s) AS id", "Delivery with no order: " + what)["id"])


@app.post("/receive/<int:wo_id>/start")
@action
def receive_start(wo_id):
    this = row_or_404("SELECT state FROM work_orders WHERE id = %s", wo_id)
    if this["state"] not in ("open", "in_progress"):
        raise ValueError(f"Work order {wo_id} is {this['state']}. Nothing can be received against it.")
    return start_receiving(wo_id)


def bin_takes(bin_id, commodity_id):
    """Can this bin take this item from this person: not retired, empty or already
    holding it, and in a room where they hold field logistics."""
    return bool(row("""SELECT 1 AS ok FROM bins b
                       WHERE b.id = %s AND b.retired_at IS NULL AND (b.quantity = 0 OR b.commodity_id = %s)
                         AND may(%s, ARRAY['logistics'], location_room(b.location_id))""",
                    bin_id, commodity_id, session["user"]))


def whole(text):
    """A whole number from an address or a form, or None."""
    text = (text or "").strip()
    return int(text) if text.isascii() and text.isdigit() and len(text) <= 18 else None


@app.get("/receive/<int:wo_id>")
def receive_order(wo_id):
    wo = row_or_404("SELECT * FROM work_orders WHERE id = %s", wo_id)
    active = wo["state"] in ("open", "in_progress")
    due = rows("""SELECT item, needed, received, greatest(needed - received, 0) AS to_come
                  FROM work_order_progress WHERE work_order_id = %s ORDER BY line_id""", wo_id)
    # What it is: what the order names first (a line that names a class of parts
    # offers each part in the class), then everything else.
    listed, seen = [], set()
    for c in rows("""SELECT c.id, c.name, c.tracking, pc.name AS class
                     FROM work_order_lines l
                     LEFT JOIN part_classes pc ON pc.id = l.part_class_id
                     JOIN commodities c ON c.id = l.commodity_id
                          OR c.id IN (SELECT m.commodity_id FROM part_class_members m WHERE m.part_class_id = l.part_class_id)
                     WHERE l.work_order_id = %s AND c.retired_at IS NULL
                     ORDER BY l.id, c.name""", wo_id):
        if c["id"] not in seen:
            seen.add(c["id"])
            listed.append(c)
    others = [c for c in rows("SELECT id, name, tracking FROM commodities WHERE retired_at IS NULL ORDER BY name")
              if c["id"] not in seen]
    item, bins, kept = None, [], None
    if active and can("logistics"):
        wanted = whole(request.args.get("item"))
        item = next((c for c in listed + others if c["id"] == wanted), None)
    if item:
        # A bin holds one type: bins already holding it, then empty bins, where this person may receive.
        bins = rows("""SELECT b.id, b.quantity, b.position, p.path
                       FROM bins b JOIN location_paths p ON p.id = b.location_id
                       WHERE b.retired_at IS NULL AND (b.quantity = 0 OR b.commodity_id = %s)
                         AND may(%s, ARRAY['logistics'], location_room(b.location_id))
                       ORDER BY b.quantity = 0, p.path, b.position, b.id LIMIT 200""", item["id"], session["user"])
        kept = whole(request.args.get("bin"))
        if kept is not None and not bin_takes(kept, item["id"]):
            kept = None
    return render_template("receive_order.html", wo=wo, active=active, due=due, off=not_on_order(wo_id),
                           listed=listed, others=others, chosen=item, bins=bins, kept=kept)


@app.post("/receive/<int:wo_id>")
def receive_item(wo_id):
    """Receive one item, or one count of loose stock, against this work order.
    The page comes back ready for the next, keeping what it is and the bin."""
    wo = row_or_404("SELECT state FROM work_orders WHERE id = %s", wo_id)
    item, bin_id = whole(request.form.get("item")), None
    try:
        _, bin_id = parse_code(request.form.get("code"), "BIN")
    except ValueError:
        pass
    again = lambda: redirect(url_for("receive_order", wo_id=wo_id, **{k: v for k, v in (("item", item), ("bin", bin_id))
                                                                     if v is not None}))
    try:
        if wo["state"] not in ("open", "in_progress"):
            raise ValueError(f"Work order {wo_id} is {wo['state']}. Nothing can be received against it.")
        what = row("SELECT id, name, tracking FROM commodities WHERE id = %s AND retired_at IS NULL", item)
        if what is None:
            raise ValueError("Choose what it is.")
        # Choosing what it is only shows the form for it; nothing is received yet.
        if "choose" in request.form or request.form.get("shown") != str(item):
            return again()
        _, bin_id = parse_code(request.form.get("code"), "BIN")
        amount = None if what["tracking"] == "serialized" else form_qty()
        session["work_order"] = wo_id
        under_work_order(wo_id)       # so the receipt is recorded against it, as on a bin's page
        if amount is None:
            new = row("SELECT receive_asset(%s::bigint, %s::text, %s::bigint, %s::text, NULL, NULL, NULL, %s::text) AS id",
                      item, form_text("serial", "a serial", required=False), bin_id, "new",
                      form_text("tag", "a tag", required=False, limit=40) or None)
            message = f"Received {what['name']} as asset {tag_of(new['id'])}."
        else:
            done = db().execute("UPDATE bins SET commodity_id = %s, quantity = quantity + %s WHERE id = %s",
                                (item, amount, bin_id))
            if not done.rowcount:
                raise ValueError(f"There is no bin {bin_id}.")
            message = f"Received {amount} {what['name']}."
        last = row("SELECT max(m.id) AS id FROM movements m WHERE m.work_order_id = %s AND (" + RECEIPT + ")", wo_id)
        if any(r["id"] == last["id"] for r in not_on_order(wo_id)):
            message += " It is not on the order. It is received all the same."
        flash(message, "ok")
    except (psycopg.Error, ValueError) as exc:
        flash(friendly(exc), "error")
    return again()


@app.post("/receive/<int:wo_id>/done")
@action
def receive_done(wo_id):
    if session.get("work_order") == wo_id:
        session.pop("work_order", None)
    return f"Done here. Work order {wo_id} stays open.", url_for("receive")


# ---------------------------------------------------------------------------
# Jobs: the technician's flow. It starts from a ticket number, and records
# what was done in one go, after the work.
# ---------------------------------------------------------------------------

def find_asset(text, what):
    """An asset id from its tag, a printed code (AST:000123) or a maker's serial number."""
    text = (text or "").strip()
    if not text:
        raise ValueError(f"Scan or type {what}.")
    tagged = asset_by_tag(text)
    if tagged:
        return tagged
    match = CODE_RE.match(text)
    if match and match.group(1).upper() == "AST":
        found = row("SELECT id FROM assets WHERE id = %s", int(match.group(2)))
        if not found:
            raise ValueError(f"There is no asset {text}.")
        return found["id"]
    matches = rows("SELECT id FROM assets WHERE serial = upper(%s) AND status <> 'disposed'", text)
    if not matches:
        raise ValueError(f"No asset has the serial \u201c{text}\u201d. Receive it first, or scan its asset tag.")
    if len(matches) > 1:
        raise ValueError(f"More than one asset has the serial \u201c{text}\u201d. Scan its asset tag instead.")
    return matches[0]["id"]


def my_parts_cart(wo_id):
    """The cart that holds what this person has in hand for this job. The
    technician never has to think about it: it is opened when first needed."""
    found = row("""SELECT id FROM carts WHERE responsible = %s AND status = 'open' AND work_order_id = %s
                   ORDER BY id LIMIT 1""", session["user"], wo_id)
    return found["id"] if found else row("SELECT open_cart(%s::bigint) AS id", wo_id)["id"]


def open_review_id(host_id):
    found = row("SELECT id FROM host_reviews WHERE host_asset_id = %s AND state = 'open'", host_id)
    return found["id"] if found else None


def job_outcome(wo_id, host_id, review_before, done, swap=False, part=None):
    """Say what the record now shows, and tell the ticket. Returns the message."""
    host = row("""SELECT a.serial, a.base_model_id, w.external_key
                  FROM assets a LEFT JOIN work_orders w ON w.id = %s WHERE a.id = %s""",
               wo_id, host_id)
    review = open_review_id(host_id)
    waiting = row("""SELECT wanted FROM replacement_requests WHERE host_asset_id = %s AND state = 'open'
                     ORDER BY id DESC LIMIT 1""", host_id)
    if host["base_model_id"] is None:
        result = "Recorded."
    elif review is None and waiting:
        result = f"Recorded. A lead rejected a change to this host, and it still has to be put back: {waiting['wanted']}."
    elif review is None:
        result = ("Recorded as a repair." if swap else "Recorded.") + " The host matches what it is approved to hold."
    elif review != review_before:
        result = ("Recorded. The host now differs from what it is approved to hold, "
                  "so a review has been opened for a lead. You can carry on.")
    else:
        result = "Recorded. The open review on this host has been updated."
    warning = row("SELECT rejected_model_warning(%s::bigint, %s::bigint) AS w", host_id, part)["w"] if part else None
    if warning:
        result += f" Take note: {warning}. A lead will look at it again."
    if host["external_key"] and TICKETS.available:
        note = f"{done} on {named(host_id)}." + (
            " A review was opened for a lead." if review and review != review_before else "")
        try:
            TICKETS.post_update(host["external_key"], note, author=session["user"])
        except ticket_seam.TicketError as exc:
            result += f" The ticket could not be updated: {exc}"
    return result


@app.get("/job")
def job():
    test, values = only((WORK_IN_ROOM, narrow("room")["room"]))
    return render_template(
        "job.html", tickets=TICKETS,
        mine=rows("""SELECT DISTINCT w.id, w.title, w.external_key, w.asset_id
                     FROM work_orders w
                     WHERE w.state IN ('open', 'in_progress') AND (w.external_key IS NOT NULL OR w.kind = 'break_fix')
                       AND (w.opened_by = %s OR EXISTS (SELECT 1 FROM movements m
                                                        WHERE m.work_order_id = w.id AND m.actor = %s))
                       AND """ + test + """
                     ORDER BY w.id DESC LIMIT 8""", session["user"], session["user"], *values))


@app.post("/job/host")
@action
def job_from_host():
    """Start a job from the host itself, for an installation with no ticket system."""
    if TICKETS.available:
        raise ValueError(f"Jobs start from a ticket in {TICKETS.name}. Type the ticket number.")
    host = find_asset(request.form.get("host"), "the host")
    what = form_text("what", "what the job is", limit=120)
    existing = row("""SELECT id FROM work_orders WHERE asset_id = %s AND kind = 'break_fix' AND external_key IS NULL
                      AND state IN ('open', 'in_progress') ORDER BY id DESC LIMIT 1""", host)
    if existing:
        session["work_order"] = existing["id"]
        return f"A job is already open on {tag_of(host)}. This is it.", url_for("job_work", wo_id=existing["id"])
    new = row("SELECT open_work_order('break_fix', %s, %s::bigint) AS id", what, host)["id"]
    session["work_order"] = new
    return None, url_for("job_work", wo_id=new)


def paired_work_order(key, closed_too=False):
    """The work order paired with this ticket key, or None. One that is open comes
    first; a closed one is found only when asked for."""
    found = row("""SELECT id FROM work_orders WHERE lower(external_key) = lower(%s)
                   AND (state IN ('open', 'in_progress') OR %s)
                   ORDER BY state IN ('open', 'in_progress') DESC, id DESC LIMIT 1""", key, closed_too)
    return found["id"] if found else None


def open_from_ticket(key, kind):
    """Look the ticket up, open a work order of this kind from it and pair the two.
    Returns the work order's id. Says so when there is no such ticket, or it is closed."""
    try:
        # Ticket keys are usually upper case; accept one typed in lower case.
        ticket = TICKETS.fetch(key) or (TICKETS.fetch(key.upper()) if key != key.upper() else None)
    except ticket_seam.TicketError as exc:
        raise ValueError(str(exc)) from exc
    if ticket is None:
        raise ValueError(f"There is no ticket \u201c{key}\u201d.")
    if ticket.closed:
        raise ValueError(f"Ticket {ticket.key} is closed.")
    host = None
    if ticket.asset:
        try:
            host = find_asset(ticket.asset, "the host")
        except ValueError:
            host = None   # the ticket names something we do not hold; the technician can say which host
    return row("SELECT open_work_order(%s, %s, %s::bigint, %s, %s, %s) AS id",
               kind, ticket.title[:120], host, TICKETS.name, ticket.key, ticket.url)["id"]


@app.post("/job")
@action
def job_open():
    key = form_text("key", "a ticket number", limit=40)
    existing = paired_work_order(key)
    if existing:
        session["work_order"] = existing
        return None, url_for("job_work", wo_id=existing)
    if not TICKETS.available:
        raise ValueError("No ticket system is connected. Open a work order from Work instead.")
    new = open_from_ticket(key, "break_fix")
    session["work_order"] = new
    return None, url_for("job_work", wo_id=new)


@app.get("/job/<int:wo_id>")
def job_work(wo_id):
    wo = row_or_404("""SELECT w.*, a.serial AS host_serial, c.name AS host_model, wh.location_path, wh.rack_asset_id,
                              a.slot AS host_slot, a.base_model_id
                       FROM work_orders w LEFT JOIN assets a ON a.id = w.asset_id
                       LEFT JOIN commodities c ON c.id = a.commodity_id
                       LEFT JOIN asset_whereabouts wh ON wh.id = a.id WHERE w.id = %s""", wo_id)
    ticket, ticket_error = None, None
    if wo["external_key"] and TICKETS.available:
        try:
            ticket = TICKETS.fetch(wo["external_key"])
        except ticket_seam.TicketError as exc:
            ticket_error = str(exc)
    user = session["user"]
    return render_template(
        "job_work.html", wo=wo, ticket=ticket, ticket_error=ticket_error,
        active=wo["state"] in ("open", "in_progress"),
        parts=rows("""SELECT a.id, a.slot, a.serial, a.vendor, a.vendor_model, c.name AS commodity
                      FROM assets a JOIN commodities c ON c.id = a.commodity_id
                      WHERE a.parent_asset_id = %s AND a.status = 'installed'
                      ORDER BY a.slot NULLS LAST, a.id""", wo["asset_id"]) if wo["asset_id"] else [],
        review=row("SELECT id, found FROM host_reviews WHERE host_asset_id = %s AND state = 'open'",
                   wo["asset_id"]) if wo["asset_id"] else None,
        holding=rows("""SELECT a.id, a.serial, a.condition, c.name AS commodity
                        FROM assets a JOIN carts k ON k.id = a.cart_id
                        JOIN commodities c ON c.id = a.commodity_id
                        WHERE a.status = 'in_cart' AND k.status = 'open' AND k.responsible = %s
                        ORDER BY a.id""", user),
        fitted=rows("""SELECT a.id, a.start_unit, a.parent_asset_id AS rack FROM assets a
                       JOIN assets r ON r.id = a.parent_asset_id JOIN commodities rc ON rc.id = r.commodity_id
                       WHERE a.status = 'installed' AND rc.enclosure_units IS NOT NULL
                         AND EXISTS (SELECT 1 FROM movements m WHERE m.work_order_id = %s
                                     AND m.kind = 'asset_installed' AND m.asset_id = a.id)
                       ORDER BY a.id""", wo_id),
        done=rows("""SELECT h.kind, ro.serial AS removed, h.removed_model, ao.serial AS added, h.added_model
                     FROM host_changes h LEFT JOIN assets ro ON ro.id = h.removed_asset_id
                     LEFT JOIN assets ao ON ao.id = h.added_asset_id
                     WHERE h.work_order_id = %s ORDER BY h.at, h.change_id NULLS LAST, h.kind DESC""", wo_id))


def job_host(wo_id, fallback=None):
    """The host this job is about: the one on the work order, else the one given."""
    wo = row_or_404("SELECT asset_id, state FROM work_orders WHERE id = %s", wo_id)
    if wo["state"] not in ("open", "in_progress"):
        raise ValueError("This job is closed.")
    host = wo["asset_id"] or fallback
    if host is None:
        raise ValueError("Scan the host this was done on.")
    return host


@app.post("/job/<int:wo_id>/swap")
@action
def job_swap(wo_id):
    under_work_order(wo_id)
    old = find_asset(request.form.get("out"), "the part that came out")
    new = find_asset(request.form.get("in"), "the part that went in")
    parent = row("SELECT parent_asset_id FROM assets WHERE id = %s AND status = 'installed'", old)
    host = job_host(wo_id, parent["parent_asset_id"] if parent else None)
    condition = request.form.get("condition") if request.form.get("condition") in CONDITIONS else None
    before = open_review_id(host)
    with db().transaction():   # the cart is only kept if the swap goes through
        db().execute("SELECT swap_asset(%s::bigint, %s::bigint, %s::bigint, NULL, %s::text)",
                     (old, new, my_parts_cart(wo_id), condition))
    serials = row("""SELECT (SELECT coalesce(serial, 'asset ' || tag) FROM assets WHERE id = %s) AS o,
                            (SELECT coalesce(serial, 'asset ' || tag) FROM assets WHERE id = %s) AS n""", old, new)
    return job_outcome(wo_id, host, before, f"Swapped {serials['o']} for {serials['n']}", swap=True, part=new)


@app.post("/job/<int:wo_id>/add")
@action
def job_add(wo_id):
    under_work_order(wo_id)
    given = request.form.get("host", "").strip()
    host = job_host(wo_id, find_asset(given, "the host") if given else None)
    new = find_asset(request.form.get("in"), "the part that went in")
    before = open_review_id(host)
    db().execute("SELECT install_asset(%s::bigint, %s::bigint, %s::text)",
                 (new, host, form_text("slot", "a slot", required=False, limit=30) or None))
    serial = row("SELECT coalesce(serial, 'asset ' || tag) AS s FROM assets WHERE id = %s", new)["s"]
    return job_outcome(wo_id, host, before, f"Added {serial}", part=new)


@app.post("/job/<int:wo_id>/remove")
@action
def job_remove(wo_id):
    under_work_order(wo_id)
    old = find_asset(request.form.get("out"), "the part that came out")
    parent = row("SELECT parent_asset_id FROM assets WHERE id = %s AND status = 'installed'", old)
    if not parent or parent["parent_asset_id"] is None:
        raise ValueError("That part is not recorded as installed in a host.")
    host = job_host(wo_id, parent["parent_asset_id"])
    before = open_review_id(host)
    with db().transaction():
        db().execute("SELECT asset_to_cart(%s::bigint, %s::bigint)", (old, my_parts_cart(wo_id)))
        if request.form.get("condition") in CONDITIONS:
            db().execute("SELECT set_asset_condition(%s::bigint, %s::text)", (old, request.form["condition"]))
    serial = row("SELECT coalesce(serial, 'asset ' || tag) AS s FROM assets WHERE id = %s", old)["s"]
    return job_outcome(wo_id, host, before, f"Removed {serial}")


@app.post("/job/<int:wo_id>/fit")
@action
def job_fit(wo_id):
    """A host fitted in a rack: the install half of a job."""
    under_work_order(wo_id)
    wo = row_or_404("SELECT state, external_key FROM work_orders WHERE id = %s", wo_id)
    if wo["state"] not in ("open", "in_progress"):
        raise ValueError("This job is closed.")
    host = find_asset(request.form.get("host"), "the host you fitted")
    rack = find_asset(request.form.get("rack"), "the rack it went into")
    if not row("""SELECT 1 FROM assets r JOIN commodities c ON c.id = r.commodity_id
                  WHERE r.id = %s AND c.enclosure_units IS NOT NULL""", rack):
        raise ValueError(f"{tag_of(rack)} is not a rack. To put a part into a host, use “Added a part”.")
    unit = request.form.get("unit", "").strip()
    if unit and (not unit.isdigit() or int(unit) < 1):
        raise ValueError("The unit is the lowest one the host takes up, counted from 1 at the bottom.")
    db().execute("SELECT install_asset(%s::bigint, %s::bigint, NULL, NULL, %s::int)", (host, rack, int(unit) if unit else None))
    where = f"rack {tag_of(rack)}" + (f" at unit {unit}" if unit else "")
    result = f"Recorded. {tag_of(host)} is fitted in {where}."
    if wo["external_key"] and TICKETS.available:
        try:
            TICKETS.post_update(wo["external_key"], f"Fitted {named(host)} in {where}.", author=session["user"])
        except ticket_seam.TicketError as exc:
            result += f" The ticket could not be updated: {exc}"
    return result


@app.post("/job/<int:wo_id>/finish")
@action
def job_finish(wo_id):
    """Close a job that has no ticket to close it. A job from a ticket ends with its ticket."""
    wo = row_or_404("SELECT external_key FROM work_orders WHERE id = %s", wo_id)
    if wo["external_key"]:
        raise ValueError("This job ends when its ticket is closed.")
    why = row("SELECT work_order_blockers(%s::bigint) AS why", wo_id)["why"]
    # A host waiting on a lead's review does not keep the technician's job open.
    differs = [w for w in why if "outside its expected contents" in w]
    others = [w for w in why if w not in differs]
    held = row("""SELECT count(*) AS n FROM assets a JOIN carts k ON k.id = a.cart_id
                  WHERE k.work_order_id = %s AND k.status <> 'closed' AND a.status = 'in_cart'""", wo_id)["n"]
    if held:
        raise ValueError(f"You are still holding {held} part{'' if held == 1 else 's'} from this job. "
                         "Put each one in a bin first: open it under \u201cYou are holding\u201d.")
    if others:
        raise ValueError("This job cannot be finished yet: " + "; ".join(others) + ".")
    with db().transaction():
        # The cart opened for the technician behind the scenes is empty now, so it goes too.
        for cart in rows("""SELECT k.id FROM carts k WHERE k.work_order_id = %s AND k.status = 'open'
                            AND NOT EXISTS (SELECT 1 FROM cart_lines cl WHERE cl.cart_id = k.id AND cl.quantity > 0)
                            AND NOT EXISTS (SELECT 1 FROM assets a WHERE a.cart_id = k.id AND a.status = 'in_cart')""", wo_id):
            db().execute("SELECT close_cart(%s::bigint)", (cart["id"],))
        db().execute("SELECT close_work_order(%s::bigint, 'done', %s)", (wo_id, bool(differs)))
    if session.get("work_order") == wo_id:
        session.pop("work_order", None)
    return ("Job finished." + (" The host still differs from its base model, which stays with a lead to decide."
                               if differs else "")), url_for("job")


# ---------------------------------------------------------------------------
# Base models: every platform the fleet runs, for the engineer who answers for them.
# ---------------------------------------------------------------------------

# The models a base model accepts that the one it came from does not, by name.
MODELS_ADDED = """(SELECT string_agg(coalesce(nullif(concat_ws(' ', am.vendor, am.vendor_model), ''), ac.name, am.model_key),
                                     ', ' ORDER BY ac.name, am.vendor, am.vendor_model)
                   FROM accepted_models am LEFT JOIN commodities ac ON ac.id = am.commodity_id
                   WHERE am.base_model_id = l.id AND l.parent_base_id IS NOT NULL
                     AND NOT EXISTS (SELECT 1 FROM accepted_models o WHERE o.base_model_id = l.parent_base_id
                                     AND o.part_class_id = am.part_class_id AND o.model_key = am.model_key))"""

@app.get("/base-models")
def base_models():
    show_retired = narrow("retired")["retired"]
    return render_template(
        "base_models.html",
        waiting=row("SELECT count(*) AS n FROM steps_waiting")["n"],
        bases=rows("""SELECT l.id, l.name, l.status, l.parent, l.parent_base_id, l.hosts, l.counts_changed,
                             """ + MODELS_ADDED + """ AS models_added, l.retired_at, c.name AS host_model,
                             (SELECT string_agg(r.expected_count || ' \u00d7 ' || pc.name, ', ' ORDER BY pc.name)
                              FROM base_model_requirements r JOIN part_classes pc ON pc.id = r.part_class_id
                              WHERE r.base_model_id = l.id) AS holds
                      FROM base_model_lineage l JOIN commodities c ON c.id = l.commodity_id
                      WHERE l.retired_at IS NULL OR %s
                      ORDER BY c.name, coalesce(l.parent_base_id, l.id), l.id""", show_retired))


@app.get("/base-model/<int:base_id>")
def base_model(base_id):
    base = row_or_404("""SELECT l.id, l.name, l.status, l.parent, l.parent_base_id, l.hosts, l.counts_changed, l.retired_at,
                                """ + MODELS_ADDED + """ AS models_added, c.name AS host_model
                         FROM base_model_lineage l JOIN commodities c ON c.id = l.commodity_id WHERE l.id = %s""", base_id)
    room = narrow("room")["room"]
    in_room, room_values = only(("asset_room(a.id) = %s::bigint", room))
    return render_template(
        "base_model.html", base=base, room=room,
        requirements=rows("""SELECT pc.id, pc.name, r.expected_count, r.note FROM base_model_requirements r
                             JOIN part_classes pc ON pc.id = r.part_class_id
                             WHERE r.base_model_id = %s ORDER BY pc.name""", base_id),
        accepted=rows("""SELECT pc.name AS part_class, c.name AS commodity, am.vendor, am.vendor_model, am.accepted_by,
                                am.accepted_at, am.review_id
                         FROM accepted_models am JOIN part_classes pc ON pc.id = am.part_class_id
                         LEFT JOIN commodities c ON c.id = am.commodity_id
                         WHERE am.base_model_id = %s ORDER BY pc.name, c.name, am.vendor, am.vendor_model""", base_id),
        rejected=rows("""SELECT pc.name AS part_class, c.name AS commodity, rm.vendor, rm.vendor_model, rm.rejected_by,
                                rm.rejected_at, rm.note, rm.link
                         FROM rejected_models rm JOIN part_classes pc ON pc.id = rm.part_class_id
                         LEFT JOIN commodities c ON c.id = rm.commodity_id
                         WHERE rm.base_model_id = %s ORDER BY pc.name, c.name""", base_id),
        hosts=rows("""SELECT a.id, a.tag, a.serial, wh.location_path,
                             EXISTS (SELECT 1 FROM host_reviews r WHERE r.host_asset_id = a.id AND r.state = 'open') AS in_review
                      FROM assets a LEFT JOIN asset_whereabouts wh ON wh.id = a.id
                      WHERE a.base_model_id = %s AND a.status NOT IN ('out', 'disposed') AND """ + in_room + """
                      ORDER BY a.tag LIMIT 200""", base_id, *room_values),
        children=rows("""SELECT id, name, status, hosts, retired_at FROM base_model_lineage
                         WHERE parent_base_id = %s ORDER BY id""", base_id),
        steps=rows("""SELECT s.status, s.proposed_by, s.proposed_at, s.decided_by, s.decided_at, s.note,
                             f.id AS from_id, f.name AS from_name, t.id AS to_id, t.name AS to_name
                      FROM base_model_steps s JOIN base_models f ON f.id = s.from_base_model_id
                      JOIN base_models t ON t.id = s.to_base_model_id
                      WHERE %s IN (s.from_base_model_id, s.to_base_model_id) ORDER BY s.proposed_at""", base_id))


# ---------------------------------------------------------------------------
# Reviews: the lead's queue. Each difference in a review gets its own decision.
# ---------------------------------------------------------------------------

REVIEWS = """
    SELECT r.id, r.state, r.found, r.opened_by, r.opened_at, r.recommended, r.recommended_base, r.recommended_by,
           r.recommended_origin, r.recommendation_reason, r.decided_by, r.decided_at, r.decision_note, r.decision_link,
           r.host_asset_id, a.serial AS host_serial, c.name AS host_model, bm.name AS base, mb.name AS moved_to,
           wh.location_path, wh.rack_asset_id, w.id AS work_order_id, w.external_key, w.title AS work_title
    FROM host_reviews r
    JOIN assets a ON a.id = r.host_asset_id
    JOIN commodities c ON c.id = a.commodity_id
    JOIN base_models bm ON bm.id = r.base_model_id
    LEFT JOIN base_models mb ON mb.id = r.moved_to_base_id
    LEFT JOIN asset_whereabouts wh ON wh.id = a.id
    LEFT JOIN work_orders w ON w.id = r.work_order_id
"""

# The three exits, in the words a lead reads.
EXITS = {"accept_model": "Compatible, same base model",
         "base_model": "Compatible, different base model",
         "reject": "Rejected"}


def raise_put_back_tickets():
    """A rejected change has to be put back, and that is a job of its own: raise a
    ticket for each replacement request that has none. Best effort; a request with
    no ticket stays on the put-back list. Returns what to add to the message."""
    if not TICKETS.available:
        return ""
    raised, failed = [], ""
    for q in rows("""SELECT q.id, q.wanted, q.note, q.link, a.serial, a.id AS asset_id, wh.location_path
                     FROM replacement_requests q JOIN assets a ON a.id = q.host_asset_id
                     LEFT JOIN asset_whereabouts wh ON wh.id = a.id
                     WHERE q.state = 'open' AND q.ticket_key IS NULL ORDER BY q.id"""):
        host = named(q["asset_id"])
        why = " ".join(x for x in (q["note"], q["link"]) if x)
        try:
            ticket = TICKETS.create(f"{host}: put back a rejected change",
                                    f"A change to {host} was rejected and the host has to be put right. "
                                    f"What differs: {q['wanted']}. {why} "
                                    f"Location: {q['location_path'] or 'not recorded'}.", asset=q["serial"])
        except ticket_seam.TicketError as exc:
            failed = f" A ticket to put it back could not be raised: {exc}"
            break
        if ticket:
            db().execute("UPDATE replacement_requests SET ticket_key = %s, ticket_url = %s WHERE id = %s",
                         (ticket.key, ticket.url, q["id"]))
            raised.append(ticket.key)
    return (f" Raised {', '.join(raised)} to put it back." if raised else "") + failed


def tell_ticket_about_review(review_id, text):
    """Best effort: the decision stands whether or not the ticket hears of it."""
    found = row("""SELECT w.external_key FROM host_reviews r JOIN work_orders w ON w.id = r.work_order_id
                   WHERE r.id = %s""", review_id)
    if not found or not found["external_key"] or not TICKETS.available:
        return ""
    try:
        TICKETS.post_update(found["external_key"], text, author=session["user"])
        return ""
    except ticket_seam.TicketError as exc:
        return f" The ticket could not be updated: {exc}"


def steps_for(name):
    """The steps waiting for an engineer. Each carries `needs`: what keeps this
    person from confirming or rejecting it, in the database's own words, or None."""
    steps = rows("""SELECT s.*, engineer_refusal(%s, s.from_base_model_id, s.to_base_model_id) AS refusal
                    FROM steps_waiting s ORDER BY s.proposed_at""", name)
    for s in steps:
        s["needs"] = (s["refusal"] or "").removeprefix("Not allowed. ") or None
    return steps


@app.get("/reviews")
def reviews():
    chosen = narrow("room", "by", "days")
    host_in_room = ("asset_room(r.host_asset_id) = %s::bigint", chosen["room"])
    test, values = only(host_in_room, ("r.opened_by = %s", chosen["by"]))
    waiting = rows(REVIEWS + " WHERE r.state = 'open' AND " + test + " ORDER BY r.opened_at, r.id", *values)
    back_test, back_values = only(("asset_room(q.host_asset_id) = %s::bigint", chosen["room"]),
                                  ("q.requested_by = %s", chosen["by"]))
    past_test, past_values = only(host_in_room, ("r.opened_by = %s", chosen["by"]),
                                  ("coalesce(r.decided_at, r.closed_at, r.opened_at) > now() - make_interval(days => %s::int)",
                                   chosen["days"]))
    for r in waiting:
        r["differences"] = rows(
            """SELECT d.diff_key, d.kind, d.line,
                      (SELECT rm.rejected_by || coalesce(': ' || rm.note, '') || coalesce(' (' || rm.link || ')', '')
                       FROM rejected_models rm JOIN assets h ON h.id = d.asset_id AND rm.base_model_id = h.base_model_id
                       WHERE rm.model_key = d.model_key AND rm.part_class_id = d.part_class_id) AS rejected_before
               FROM host_differences d WHERE d.asset_id = %s ORDER BY d.line""", r["host_asset_id"])
        r["matches"] = rows("""SELECT b.id, b.name,
                                      (SELECT count(*) FROM assets a WHERE a.base_model_id = b.id
                                       AND a.status NOT IN ('out', 'disposed')) AS hosts
                               , b.status FROM (SELECT matching_bases(%s::bigint) AS m
                                     UNION
                                     -- or with each new model accepted as it is, and only the counts moving
                                     SELECT matching_bases(%s::bigint, (
                                         SELECT jsonb_object_agg(diff_key, CASE WHEN kind = 'new_model' THEN 'accept_model'
                                                                               ELSE 'base_model' END)
                                         FROM host_differences WHERE asset_id = %s HAVING bool_or(kind <> 'new_model')))) x
                               JOIN base_models b ON b.id = x.m ORDER BY b.id""",
                            r["host_asset_id"], r["host_asset_id"], r["host_asset_id"])
    return render_template(
        "reviews.html", me=session["user"], self_review=row("SELECT setting_on('allow_self_review') AS on")["on"],
        waiting=waiting, exits=EXITS,
        steps=steps_for(session["user"]),
        own_steps=row("SELECT setting_on('confirm_own_base_models') AS on")["on"],
        put_back=rows("""SELECT q.id, q.wanted, q.note, q.link, q.requested_by, q.requested_at, q.host_asset_id,
                                q.ticket_key, q.ticket_url,
                                a.serial AS host_serial, wh.location_path, w.external_key, w.id AS work_order_id
                         FROM replacement_requests q JOIN assets a ON a.id = q.host_asset_id
                         LEFT JOIN asset_whereabouts wh ON wh.id = a.id
                         LEFT JOIN work_orders w ON w.id = q.work_order_id
                         WHERE q.state = 'open' AND """ + back_test + " ORDER BY q.requested_at, q.id", *back_values),
        bases=row("""SELECT count(*) AS n, count(*) FILTER (WHERE status = 'provisional') AS provisional
                     FROM base_models WHERE retired_at IS NULL"""),
        decided=rows(REVIEWS + " WHERE r.state <> 'open' AND " + past_test +
                     " ORDER BY coalesce(r.decided_at, r.opened_at) DESC, r.id DESC LIMIT 10", *past_values))


@app.post("/reviews/<int:review_id>/decide")
@action
def review_decide(review_id):
    decisions = {}
    for name, key in request.form.items():
        if name.startswith("k_") and request.form.get("d_" + name[2:]):
            decisions[key] = request.form["d_" + name[2:]]
    note = form_text("note", "a note", required=False, limit=200) or None
    link = form_text("link", "a link", required=False, limit=300) or None
    new_base, switch_to = None, None
    if "base_model" in decisions.values():
        choice = request.form.get("base", "new")
        if choice.startswith("switch:"):
            switch_to = int(choice[7:])
        else:
            new_base = form_text("new_base", "a name for the new base model", required=False, limit=80) or None
    closed = row("""SELECT decide_review(%s::bigint, %s::jsonb, %s::text, %s::text, %s::text, %s::bigint) AS state""",
                 review_id, json.dumps(decisions), note, link, new_base, switch_to)["state"]
    said = rows("SELECT found, decision FROM review_decisions WHERE review_id = %s ORDER BY found", review_id)
    summary = "; ".join(f"{d['found']}: {EXITS[d['decision']].lower()}" for d in said)
    moved = row("""SELECT b.name, b.status FROM host_reviews r JOIN base_models b ON b.id = r.moved_to_base_id
                   WHERE r.id = %s""", review_id)
    result = "Decided."
    ticket = f"Review {review_id} decided by {session['user']}. {summary}."
    if moved:
        result += f" The host is now on base model {moved['name']}."
        ticket += f" The host is now on base model {moved['name']}."
        if moved["status"] == "provisional":
            result += " That base model is provisional until an engineer confirms it."
            ticket += " That base model is provisional until an engineer confirms it."
    if closed == "rejected":
        why = " ".join(x for x in (note, link) if x)
        result += " A replacement request is open: the host stays flagged until it is put back."
        ticket += f" Replacement requested: the host needs to be put back. {why}"
        result += raise_put_back_tickets()
    elif not moved:
        result += " The model is accepted for every host on this base model."
    return result + tell_ticket_about_review(review_id, ticket)


@app.post("/steps/<int:from_id>/<int:to_id>/confirm")
@action
def step_confirm(from_id, to_id):
    names = row("""SELECT (SELECT name FROM base_models WHERE id = %s) AS f, (SELECT name FROM base_models WHERE id = %s) AS t""",
                from_id, to_id)
    moved = row("SELECT count(*) AS n FROM assets WHERE base_model_id = %s AND status NOT IN ('out', 'disposed')", to_id)["n"]
    db().execute("SELECT confirm_step(%s::bigint, %s::bigint, %s::text)",
                 (from_id, to_id, form_text("note", "a note", required=False, limit=200) or None))
    after = row("SELECT count(*) AS n FROM assets WHERE base_model_id = %s AND status NOT IN ('out', 'disposed')", to_id)["n"]
    result = (f"Confirmed. A host on {names['f']} that makes this change now moves to {names['t']} by itself, "
              "with no review.")
    if after > moved:
        result += f" {after - moved} host(s) that had already made it moved across."
    return result


@app.post("/steps/<int:from_id>/<int:to_id>/reject")
@action
def step_reject(from_id, to_id):
    note = form_text("note", "why it is rejected", limit=200)
    hosts = rows("""SELECT a.tag AS host FROM reject_step(%s::bigint, %s::bigint, %s::text) x
                    JOIN assets a ON a.id = x""", from_id, to_id, note)
    names = ", ".join(h["host"] for h in hosts) or "no hosts"
    return (f"Rejected. Reverted: {names}. Each stays flagged until its hardware is put back."
            + raise_put_back_tickets())


# ---------------------------------------------------------------------------
# Dashboard: what is where, what the fleet is made of, and how it drifts.
# ---------------------------------------------------------------------------

# Categorical colours for base models, in a fixed order by base model id, so a base
# model keeps its colour from week to week. Past the eighth, the rest share a grey.
SERIES = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"]
OTHER = "#9c9c9c"


def drift_sankey(flows, parents, weeks=8):
    """Lay out drift_flows as a Sankey with one column per week.

    A node is a base model in one week, split into hosts that match it and hosts
    that differ. A band is hosts carrying over to the next week. Returns what the
    template needs to draw it as SVG, or None when there is nothing to draw.
    """
    shown = sorted({f["week_starting"] for f in flows})[-weeks:]
    if not shown:
        return None
    bases = sorted({(f["to_base_model_id"], f["to_base_model"]) for f in flows})
    colour = {b: (SERIES[i] if i < len(SERIES) else OTHER) for i, (b, _) in enumerate(bases)}
    def family(base):   # a base model sits beside the one it came from, so bands cross less
        seen, root = set(), base
        while parents.get(root) and root not in seen:
            seen.add(root)
            root = parents[root]
        return (root, base)

    width, top, node_w, gap, left, right = 760, 8, 14, 10, 22, 200
    step = (width - left - right - node_w) / max(len(shown) - 1, 1)
    columns = []
    for w in shown:    # the nodes of a week: what hosts flowed into
        totals = {}
        for f in flows:
            if f["week_starting"] == w:
                key = (f["to_base_model_id"], f["to_differs"])
                totals[key] = totals.get(key, 0) + f["hosts"]
        columns.append(dict(sorted(totals.items(), key=lambda kv: (family(kv[0][0]), kv[0][1]))))
    tallest = max(sum(c.values()) for c in columns)
    most_nodes = max(len(c) for c in columns)
    unit = min(26, (300 - gap * (most_nodes - 1)) / tallest)
    height = top + tallest * unit + gap * (most_nodes - 1)
    names = dict(bases)

    def label(base, differs):
        return names[base] + (", differs" if differs else "")

    nodes, place = [], {}
    for i, col in enumerate(columns):
        y = top
        for (base, differs), hosts in col.items():
            n = {"x": left + i * step, "y": y, "h": hosts * unit, "w": node_w, "fill": colour[base], "differs": differs,
                 "hosts": hosts, "label": label(base, differs), "week": shown[i], "out": y, "in": y,
                 "first": i == 0, "last": i == len(columns) - 1}
            nodes.append(n)
            place[(i, base, differs)] = n
            y += hosts * unit + gap
    bands = []
    for i in range(1, len(shown)):
        moving = sorted((f for f in flows if f["week_starting"] == shown[i] and f["from_base_model_id"] is not None),
                        key=lambda f: (family(f["from_base_model_id"]), f["from_differs"],
                                       family(f["to_base_model_id"]), f["to_differs"]))
        for f in moving:
            a = place.get((i - 1, f["from_base_model_id"], f["from_differs"]))
            b = place[(i, f["to_base_model_id"], f["to_differs"])]
            if a is None:
                continue
            h = f["hosts"] * unit
            x0, x1, y0, y1 = a["x"] + node_w, b["x"], a["out"], b["in"]
            a["out"] += h
            b["in"] += h
            mid = (x0 + x1) / 2
            same = (f["from_base_model_id"], f["from_differs"]) == (f["to_base_model_id"], f["to_differs"])
            bands.append({
                "d": f"M{x0:.1f},{y0:.1f} C{mid:.1f},{y0:.1f} {mid:.1f},{y1:.1f} {x1:.1f},{y1:.1f} "
                     f"L{x1:.1f},{y1 + h:.1f} C{mid:.1f},{y1 + h:.1f} {mid:.1f},{y0 + h:.1f} {x0:.1f},{y0 + h:.1f} Z",
                "fill": colour[f["from_base_model_id"]], "moved": not same, "hosts": f["hosts"],
                "from": label(f["from_base_model_id"], f["from_differs"]),
                "to": label(f["to_base_model_id"], f["to_differs"]), "week": shown[i]})
    return {"width": width, "height": height + 26, "axis_y": height + 18, "nodes": nodes, "bands": bands,
            "weeks": [{"x": left + i * step + node_w / 2, "label": w.strftime("%d %b")} for i, w in enumerate(shown)],
            "legend": [{"name": n, "fill": colour[b]} for b, n in bases],
            "moves": [b for b in bands if b["moved"]][::-1]}


@app.get("/dashboard")
def dashboard():
    # One snapshot a day is what the trends are read from. Taking it here means an
    # installation with no timer still gets one on any day someone looks.
    if not row("SELECT 1 AS x FROM snapshots WHERE taken_on = current_date LIMIT 1"):
        try:
            db().execute("SELECT take_snapshot()")
        except psycopg.errors.UniqueViolation:
            pass    # someone else took it at the same moment, on a database from before take_snapshot() took turns
    chosen = narrow("room", "days")
    days = chosen["days"] or 30      # with no period chosen, change is measured against 30 days ago
    trend = {m: {t["key"]: t for t in rows("SELECT * FROM snapshot_trend(%s::text, %s::int)", m, days)}
             for m in ("stock", "hosts", "parts", "drift")}
    stock = rows("""SELECT room_id, room, commodity_id, commodity, available, on_carts, installed
                    FROM stock_by_room WHERE %s::bigint IS NULL OR room_id = %s::bigint
                    ORDER BY room, commodity""", chosen["room"], chosen["room"])
    for s in stock:
        s["trend"] = trend["stock"].get(f"{s['room_id']}:{s['commodity_id']}")
    fleet = rows("SELECT * FROM fleet_by_base_model ORDER BY host_model, base_model NULLS LAST")
    for f in fleet:
        f["trend"] = trend["hosts"].get(str(f["base_model_id"]))
    parts = rows("SELECT * FROM parts_by_model ORDER BY part_class NULLS LAST, model_key")
    for p in parts:
        p["trend"] = trend["parts"].get(f"{p['commodity_id']}:{p['model_key']}")
    fresh = row("SELECT max(refreshed_at) > now() - interval '15 minutes' AS ok FROM drift_flows")
    if not fresh or not fresh["ok"]:
        db().execute("SELECT refresh_drift_flows()")
    sankey = drift_sankey(rows("SELECT * FROM drift_flows ORDER BY week_starting"),
                          {b["id"]: b["parent_base_id"] for b in rows("SELECT id, parent_base_id FROM base_models")})
    since = next((t["then_on"] for m in trend.values() for t in m.values()), None)
    return render_template(
        "dashboard.html", room=selections()["room"], since=since, sankey=sankey,
        now=row("SELECT * FROM drift_now"), drift_trend=trend["drift"],
        weeks=rows("SELECT * FROM weekly_drift(8)"), stock=stock, fleet=fleet, parts=parts)


# ---------------------------------------------------------------------------
# Accounts and settings. Every act here goes on the log.
# ---------------------------------------------------------------------------

SETTING_NAMES = {
    "allow_self_review": "The person whose change opened a review may also decide it",
    "confirm_own_base_models": "A base model proposed in a review is confirmed at once, with no engineer",
}


@app.route("/account", methods=["GET", "POST"])
def account():
    """Your own account: change your password."""
    me = session["user"]
    if request.method == "POST":
        current = row("SELECT password_hash FROM accounts WHERE name = %s", me)
        new = request.form.get("password", "")
        problem = None
        if not check_password_hash(current["password_hash"], request.form.get("current", "")):
            problem = "That is not your current password."
        elif new != request.form.get("again", ""):
            problem = "The two new passwords are not the same."
        else:
            problem = check_password_ok(new, me)
        if problem:
            flash(problem, "error")
        else:
            db().execute("SELECT set_account_password(%s::text, %s::text)", (me, generate_password_hash(new)))
            session["epoch"] = row("SELECT session_epoch FROM accounts WHERE name = %s", me)["session_epoch"]
            flash("Password changed. Other browsers signed in as you have been signed out.", "ok")
            return redirect(url_for("account"))
    return render_template("account.html", minimum=PASSWORD_MIN, rights=rights_of(me),
                           engineer_scopes=engineer_scopes_of(me))


def admin_only():
    if not g.get("is_admin"):
        abort(403, "Only an administrator can open this page.")


def rights_of(name):
    """What an account may do and where, as [(function label, what it covers, [places])]."""
    found = rows("""SELECT function, bool_or(everywhere) AS everywhere,
                           array_agg(DISTINCT room ORDER BY room) FILTER (WHERE room IS NOT NULL) AS rooms
                    FROM account_rights WHERE account = %s GROUP BY function""", name)
    by = {r["function"]: r for r in found}
    return [(FUNCTIONS[f][0], FUNCTIONS[f][1], "everywhere" if by[f]["everywhere"] else ", ".join(by[f]["rooms"] or []))
            for f in FUNCTIONS if f in by]


def engineer_scopes_of(name):
    """Where an account's engineer function is limited by part or by model: one
    line per group, as "parts on models". Empty when it is not limited, which is
    when the account holds none or one of its groups gives any part on any model."""
    found = rows("""SELECT engineer_scope(m.group_id) AS scope,
                           NOT EXISTS (SELECT 1 FROM group_parts x WHERE x.group_id = m.group_id)
                           AND NOT EXISTS (SELECT 1 FROM group_models x WHERE x.group_id = m.group_id) AS any
                    FROM group_members m
                    JOIN group_functions f ON f.group_id = m.group_id AND f.function = 'engineer'
                    WHERE m.account = %s""", name)
    if any(r["any"] for r in found):
        return []
    return sorted({r["scope"] for r in found})


@app.get("/groups")
def groups():
    admin_only()
    found = rows("""SELECT g.id, g.name, g.everywhere, g.joins_new,
                           coalesce((SELECT array_agg(function) FROM group_functions WHERE group_id = g.id), '{}') AS functions,
                           coalesce((SELECT array_agg(room_id) FROM group_rooms WHERE group_id = g.id), '{}') AS rooms,
                           coalesce((SELECT array_agg(account ORDER BY account) FROM group_members WHERE group_id = g.id), '{}') AS members,
                           coalesce((SELECT array_agg(part_class_id) FROM group_parts WHERE group_id = g.id), '{}') AS parts,
                           coalesce((SELECT array_agg(commodity_id) FROM group_models WHERE group_id = g.id), '{}') AS models,
                           engineer_scope(g.id) AS scope
                    FROM groups g ORDER BY lower(g.name)""")
    # What an engineer's group can be limited to. A retired one stays on offer while
    # a group names it, so that saving the group does not drop it without a word.
    parts = rows("""SELECT id, name, retired_at IS NOT NULL AS retired FROM part_classes
                    WHERE retired_at IS NULL OR id IN (SELECT part_class_id FROM group_parts) ORDER BY name""")
    models = rows("""SELECT c.id, c.name, c.retired_at IS NOT NULL AS retired FROM commodities c
                     WHERE EXISTS (SELECT 1 FROM base_models b WHERE b.commodity_id = c.id)
                        OR c.id IN (SELECT commodity_id FROM group_models) ORDER BY c.name""")
    rooms = rows("SELECT id, name FROM locations WHERE kind = 'room' AND retired_at IS NULL ORDER BY name")
    people = rows("SELECT name, active FROM accounts ORDER BY active DESC, name")
    # Who can do nothing at all, and which function nobody holds in which room: the
    # two ways a tightened installation quietly stops work.
    idle = [p["name"] for p in rows("""SELECT a.name FROM accounts a WHERE a.active AND NOT is_admin(a.name)
                                       AND NOT EXISTS (SELECT 1 FROM account_rights r WHERE r.account = a.name)
                                       ORDER BY a.name""")]
    gaps = rows("""SELECT l.name AS room, f AS function FROM locations l,
                          unnest(ARRAY['technician', 'logistics', 'lead', 'engineer']) f
                   WHERE l.kind = 'room' AND l.retired_at IS NULL
                     AND NOT EXISTS (SELECT 1 FROM accounts a WHERE a.active AND may(a.name, ARRAY[f], l.id))
                   ORDER BY l.name, f""")
    by_room = {}
    for gap in gaps:
        by_room.setdefault(gap["room"], []).append(FUNCTIONS[gap["function"]][0].lower())
    return render_template("groups.html", groups=found, rooms=rooms, people=people, functions=FUNCTIONS,
                           parts=parts, models=models,
                           admin_function=ADMIN_FUNCTION, admin_label=ADMIN_LABEL, idle=idle, gaps=by_room,
                           recent=movements("m.kind = 'group_changed'", limit=10))


@app.post("/groups/save")
def group_save():
    admin_only()
    group_id = request.form.get("id")
    group_id = int(group_id) if group_id and group_id.isdigit() else None
    functions = request.form.getlist("function")
    joins_new = request.form.get("joins_new") == "yes"
    # A group that takes new accounts and gives administration makes every new
    # account an administrator. That is allowed, but it is asked about first: the
    # first save comes back as a question, and nothing is saved until it is answered.
    if ADMIN_FUNCTION in functions and joins_new and request.form.get("confirmed") != "yes" \
            and not row("""SELECT 1 AS x FROM groups g JOIN group_functions f ON f.group_id = g.id AND f.function = 'admin'
                           WHERE g.id = %s AND g.joins_new""", group_id):
        return render_template("group_confirm.html", name=" ".join(request.form.get("name", "").split()),
                               fields=[(k, v) for k in request.form if k not in ("csrf", "confirmed")
                                       for v in request.form.getlist(k)])
    try:
        everywhere = request.form.get("where") == "everywhere"
        saved = row("""SELECT save_group(%s::bigint, %s::text, %s, %s, %s::text[], %s::bigint[], %s::text[],
                                         %s::bigint[], %s::bigint[]) AS id""",
                    group_id, form_text("name", "a name", limit=60), everywhere, joins_new, functions,
                    [int(r) for r in request.form.getlist("room") if r.isdigit()], request.form.getlist("member"),
                    [int(x) for x in request.form.getlist("part") if x.isdigit()],
                    [int(x) for x in request.form.getlist("model") if x.isdigit()])["id"]
        name = row("SELECT name FROM groups WHERE id = %s", saved)["name"]
        flash(f"Group {name} saved." if group_id else f"Group {name} made.", "ok")
    except (psycopg.Error, ValueError) as exc:
        flash(friendly(exc), "error")
    return redirect(url_for("groups"))


@app.post("/groups/<int:group_id>/delete")
@action
def group_delete(group_id):
    admin_only()
    name = row_or_404("SELECT name FROM groups WHERE id = %s", group_id)["name"]
    db().execute("SELECT delete_group(%s::bigint)", (group_id,))
    return f"Group {name} removed. Its members keep whatever their other groups give them.", url_for("groups")


@app.get("/accounts")
def accounts():
    admin_only()
    return render_template(
        "accounts.html", minimum=PASSWORD_MIN, setting_names=SETTING_NAMES,
        only_admin=row("""SELECT CASE WHEN count(*) = 1 THEN min(name) END AS name
                          FROM accounts WHERE is_admin(name)""")["name"],
        # admin_through: the groups that give this account administration. admin_plain:
        # whether one of them gives nothing else, which is what set_account can undo.
        people=rows("""SELECT a.name, is_admin(a.name) AS is_admin, a.active, a.created_at, a.created_by, a.last_login_at,
                              a.locked_until IS NOT NULL AND a.locked_until > now() AS locked,
                              (SELECT string_agg(g.name, ', ' ORDER BY lower(g.name)) FROM group_members m
                               JOIN groups g ON g.id = m.group_id
                               JOIN group_functions f ON f.group_id = g.id AND f.function = 'admin'
                               WHERE m.account = a.name) AS admin_through,
                              (SELECT string_agg(g.name, ', ' ORDER BY lower(g.name)) FROM group_members m
                               JOIN groups g ON g.id = m.group_id
                               JOIN group_functions f ON f.group_id = g.id AND f.function = 'admin'
                               WHERE m.account = a.name
                                 AND EXISTS (SELECT 1 FROM group_functions o
                                             WHERE o.group_id = g.id AND o.function <> 'admin')) AS admin_mixed,
                              (SELECT string_agg(g.name, ', ' ORDER BY lower(g.name)) FROM group_members m
                               JOIN groups g ON g.id = m.group_id WHERE m.account = a.name) AS groups
                       FROM accounts a ORDER BY a.active DESC, a.name"""),
        settings=rows("SELECT key, value, note, setting_on(key) AS on FROM settings ORDER BY key"),
        recent=movements("m.kind IN ('account_created', 'account_changed', 'setting_changed')", limit=15))


@app.post("/accounts")
@action
def account_add():
    admin_only()
    name = " ".join(request.form.get("name", "").split()).lower()[:40]
    password = request.form.get("password", "")
    if not name:
        raise ValueError("Enter a name for the account.")
    problem = check_password_ok(password, name)
    if problem:
        raise ValueError(problem)
    db().execute("SELECT create_account(%s::text, %s::text, %s::boolean)",
                 (name, generate_password_hash(password), request.form.get("admin") == "1"))
    return f"Added {name}. Give them the password yourself, and ask them to change it when they first sign in."


@app.post("/accounts/<name>/set")
@action
def account_set(name):
    admin_only()
    change = request.form.get("change")
    values = {"off": (False, None), "on": (True, None), "admin": (None, True), "not_admin": (None, False)}
    if change not in values:
        raise ValueError("Choose what to change.")
    active, admin = values[change]
    db().execute("SELECT set_account(%s::text, %s::boolean, %s::boolean)", (name, active, admin))
    return {"off": f"{name} is switched off and signed out. Their name stays on everything they did.",
            "on": f"{name} is switched on again.",
            "admin": f"{name} is now an administrator.",
            "not_admin": f"{name} is no longer an administrator."}[change]


@app.post("/accounts/<name>/password")
@action
def account_password(name):
    admin_only()
    password = request.form.get("password", "")
    problem = check_password_ok(password, name)
    if problem:
        raise ValueError(problem)
    db().execute("SELECT set_account_password(%s::text, %s::text)", (name, generate_password_hash(password)))
    return f"New password set for {name}. They have been signed out everywhere."


@app.post("/settings/<key>")
@action
def setting_set(key):
    admin_only()
    db().execute("SELECT set_setting(%s::text, %s::text)", (key, "true" if request.form.get("value") == "true" else "false"))
    return "Setting changed."
