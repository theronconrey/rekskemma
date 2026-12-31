"""Setup, sign-in with passwords, accounts and settings, through the app.
    ./pg.sh start && python3 test_accounts.py
"""
import os
import re
import sys

os.environ["INVENTORY_DSN"] = "host=/tmp/pgtest port=54329 dbname=postgres user=postgres"
os.environ["INVENTORY_SECRET_KEY"] = "test"
os.environ["INVENTORY_SETUP_CODE"] = "ABCD-EFGH"
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "app"))
import psycopg        # noqa: E402
import app as inv     # noqa: E402

fails = []
GOOD = "three quiet rivers"


def check(name, cond, detail=""):
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  <<< {str(detail)[-400:]}"))
    if not cond:
        fails.append(name)


def sql(q):
    with psycopg.connect(os.environ["INVENTORY_DSN"], autocommit=True) as conn:
        cur = conn.execute(q)
        return cur.fetchall() if cur.description else []


def one(q):
    return sql(q)[0][0]


def browser():
    return inv.app.test_client()


def post(c, path, page=None, **form):
    """Load a page to get its form token, as a browser would, then post."""
    html = c.get(page or path, follow_redirects=True).get_data(as_text=True)
    token = re.search(r'name="csrf" value="([0-9a-f]+)"', html)
    form["csrf"] = token.group(1) if token else ""
    r = c.post(path, data=form, follow_redirects=True)
    html = r.get_data(as_text=True)
    return r, html, re.findall(r'<p class="flash (\w+)" role="status">(.*?)</p>', html, re.S)


def sign_in(name, password, role="technician"):
    c = browser()
    r, h, f = post(c, "/login", name=name, password=password, role=role)
    return c, h, f


# --- setup: nobody has an account
c = browser()
r = c.get("/")
check("with no accounts, every page leads to setup", r.status_code == 302 and "/first-run" in r.location, r.location)
r = c.get("/login")
check("including sign-in", r.status_code == 302 and "/first-run" in r.location)
h = c.get("/first-run").get_data(as_text=True)
check("setup asks for the installer's code, a name, a password and how many people",
      "Setup code" in h and 'name="people"' in h and "Just me" in h and 'type="password"' in h, h)
form = dict(name="Ada", password=GOOD, again=GOOD, people="team", code="ABCD-EFGH")
r, h, f = post(c, "/first-run", **{**form, "code": "WRONG"})
check("the wrong setup code is refused", f and f[0][0] == "error" and "setup code" in f[0][1] and one("SELECT count(*) FROM accounts") == 0, f)
r, h, f = post(c, "/first-run", **{**form, "code": "ÀBCD-ÉFGH"})
check("a mistyped code with accented letters is refused, not a crash", r.status_code == 200 and f and "setup code" in f[0][1], r.status_code)
r = c.post("/first-run", data={**form, "csrf": "tökén"})
check("and so is a form token with odd characters", r.status_code == 400, r.status_code)
r, h, f = post(c, "/first-run", **{**form, "password": "short", "again": "short"})
check("a short password is refused", f and "at least 10 characters" in f[0][1], f)
r, h, f = post(c, "/first-run", **{**form, "again": "three quiet riverz"})
check("two different passwords are refused", f and "not the same" in f[0][1], f)
r, h, f = post(c, "/first-run", **{**form, "password": "adaadaadaada", "again": "adaadaadaada", "name": "adaadaadaada"})
check("a password equal to the name is refused", f and "same as the name" in f[0][1], f)
r, h, f = post(c, "/first-run", **{**form, "code": "abcd-efgh"})
check("setup makes the first account, an administrator, and signs them in",
      f and f[0][0] == "ok" and "Accounts and settings" in h
      and sql("SELECT name, is_admin(name), active, created_by FROM accounts") == [("ada", True, True, "ada")], f)
check("admin 7: setup's first account administers through a group called Administrators, made for it",
      sql("""SELECT g.name, g.everywhere, g.joins_new, g.created_by, array_agg(DISTINCT f.function), array_agg(DISTINCT m.account)
             FROM groups g JOIN group_functions f ON f.group_id = g.id JOIN group_members m ON m.group_id = g.id
             WHERE g.name <> 'Everyone' GROUP BY g.id""") == [("Administrators", False, False, "ada", ["admin"], ["ada"])])
check("admin 8: the page setup lands on shows the first account administers, and through which group",
      '<span class="tag">administrator</span> through Administrators' in h, re.findall(r"administrator</span>[^<]*", h))
stored = one("SELECT password_hash FROM accounts WHERE name='ada'")
check("the password is stored as a salted hash, never as itself", GOOD not in stored and stored.count("$") >= 2, stored[:20])
check("for a team, the strict rules stay on",
      sql("SELECT key, value FROM settings ORDER BY 1") == [("allow_self_review", "false"), ("confirm_own_base_models", "false")])
check("setup is on the log", sql("SELECT actor, kind, note FROM movements ORDER BY id")
      == [("ada", "group_changed", "Administrators made: administration; in no rooms; members none"),
          ("ada", "account_created", "ada, the first account, at setup")], sql("SELECT actor, kind, note FROM movements ORDER BY id"))
r = browser().get("/first-run")
check("setup cannot be reached again", r.status_code == 302 and "/login" in r.location, r.location)
ada = c

# --- signing in
r = browser().get("/")
check("anonymous is sent to sign-in", r.status_code == 302 and "/login" in r.location)
x, h, f = sign_in("ada", "not the password")
check("a wrong password is refused, without saying which part was wrong", f and f[0][1] == "That name and password do not match.", f)
x, h, f = sign_in("nobody", GOOD)
check("an unknown name gets the same answer", f and f[0][1] == "That name and password do not match.", f)
x, h, f = sign_in("  ADA ", GOOD)
check("the right password signs in, whatever the case of the name", ">ada</a> · Technician" in h, f)
check("a successful sign-in is recorded", one("SELECT last_login_at IS NOT NULL AND failed_logins = 0 FROM accounts WHERE name='ada'"))

# --- the administrator adds people
r, h, f = post(ada, "/accounts", name="Bob", password=GOOD)
check("an administrator adds an account", f and f[0][0] == "ok" and sql("SELECT is_admin(name), created_by FROM accounts WHERE name='bob'") == [(False, "ada")], f)
r, h, f = post(ada, "/accounts", name="Ann", password=GOOD, admin="1")
check("admin 7: an account added as an administrator administers, in the same group",
      f and f[0][0] == "ok" and one("SELECT is_admin('ann')") is True
      and sql("SELECT g.name FROM group_members m JOIN groups g ON g.id = m.group_id WHERE m.account = 'ann' ORDER BY 1")
      == [("Administrators",), ("Everyone",)]
      and one("SELECT note FROM movements ORDER BY id DESC LIMIT 1") == "ann, an administrator", f)
r, h, f = post(ada, "/accounts/ann/set", page="/accounts", change="not_admin")
check("admin 8: the accounts page's control takes administration away again",
      f and f[0][0] == "ok" and one("SELECT is_admin('ann')") is False
      and one("SELECT count(*) FROM group_members m JOIN groups g ON g.id = m.group_id WHERE m.account = 'ann' AND g.name = 'Administrators'") == 0, f)
r, h, f = post(ada, "/accounts/ann/set", page="/accounts", change="off")
r, h, f = post(ada, "/accounts", name="bob", password=GOOD)
check("a name cannot be used twice", f and f[0][0] == "error" and "already an account" in f[0][1], f)
r, h, f = post(ada, "/accounts", name="carol", password="short")
check("a first password must be long enough too", f and f[0][0] == "error" and "at least 10" in f[0][1], f)
bob, h, f = sign_in("bob", GOOD)
check("the new account can sign in, and sees no Accounts link", ">bob</a>" in h and ">Accounts</a>" not in h, f)
r = bob.get("/accounts")
check("someone who is not an administrator cannot open Accounts", r.status_code == 403, r.status_code)
r, h, f = post(bob, "/accounts", page="/account", name="mallory", password=GOOD)
check("or add an account by posting to it", r.status_code == 403 and one("SELECT count(*) FROM accounts WHERE name = 'mallory'") == 0, r.status_code)
r, h, f = post(bob, "/settings/allow_self_review", page="/account", value="true")
check("or change a setting", r.status_code == 403 and one("SELECT value FROM settings WHERE key='allow_self_review'") == "false")

# --- changing a password signs out the other browsers
bob2, h, f = sign_in("bob", GOOD)
r, h, f = post(bob, "/account", current="wrong one here", password="a brand new phrase", again="a brand new phrase")
check("changing your password needs the current one", f and f[0][0] == "error" and "current password" in f[0][1], f)
r, h, f = post(bob, "/account", current=GOOD, password="a brand new phrase", again="a brand new phrase")
check("you can change your own password and stay signed in", f and f[0][0] == "ok" and bob.get("/account").status_code == 200, f)
r = bob2.get("/")
check("every other browser signed in as you is signed out", r.status_code == 302 and "/login" in r.location)
x, h, f = sign_in("bob", GOOD)
check("the old password no longer works", f and "do not match" in f[0][1], f)

# --- five wrong passwords lock the account for a while
for _ in range(5):
    x, h, f = sign_in("bob", "guess guess guess")
x, h, f = sign_in("bob", "a brand new phrase")
check("five wrong passwords lock the account, even for the right one", f and "Too many wrong passwords" in f[0][1], f)
sql("UPDATE accounts SET locked_until = now() - interval '1 second' WHERE name='bob'")
bob, h, f = sign_in("bob", "a brand new phrase")
check("after the wait it opens again", ">bob</a>" in h, f)

# --- switching off, and the last administrator
r, h, f = post(ada, "/accounts/bob/set", page="/accounts", change="off")
check("an administrator switches an account off", f and f[0][0] == "ok" and one("SELECT active FROM accounts WHERE name='bob'") is False, f)
r = bob.get("/")
check("which signs that person out at once", r.status_code == 302 and "/login" in r.location)
x, h, f = sign_in("bob", "a brand new phrase")
check("and they cannot sign in again", f and "do not match" in f[0][1], f)
check("the account is kept, so the name stays on what they did", one("SELECT count(*) FROM accounts WHERE name='bob'") == 1)
r, h, f = post(ada, "/accounts/ada/set", page="/accounts", change="off")
check("the only administrator cannot be switched off", f and f[0][0] == "error" and "only administrator" in f[0][1], f)
r, h, f = post(ada, "/accounts/ada/set", page="/accounts", change="not_admin")
check("or stop being one", f and f[0][0] == "error" and "only administrator" in f[0][1], f)
r, h, f = post(ada, "/accounts/bob/set", page="/accounts", change="on")
r, h, f = post(ada, "/accounts/bob/set", page="/accounts", change="admin")
r, h, f = post(ada, "/accounts/bob/password", page="/accounts", password="handed over in person")
bob, h, f = sign_in("bob", "handed over in person")
check("an administrator can switch on, promote and reset a password", "<span>Accounts</span>" in h, f)
r, h, f = post(bob, "/accounts/ada/set", page="/accounts", change="not_admin")
check("with two administrators, one can step down", f and f[0][0] == "ok" and ada.get("/accounts").status_code == 403, f)
check("admin 3: stepping down takes effect in the browser that was signed in, which stays signed in",
      ada.get("/").status_code == 200 and "<span>Accounts</span>" not in ada.get("/").get_data(as_text=True)
      and "Administer:" not in ada.get("/account").get_data(as_text=True)
      and "Administer: the whole installation" in bob.get("/account").get_data(as_text=True))

# --- settings
r, h, f = post(bob, "/settings/allow_self_review", page="/accounts", value="true")
check("an administrator changes a rule", f and f[0][0] == "ok" and one("SELECT setting_on('allow_self_review')") is True, f)
log = sql("SELECT actor, kind, note FROM movements WHERE kind IN ('account_changed', 'setting_changed') ORDER BY id DESC LIMIT 2")
check("and every administrative act is on the log, with who did it",
      log[0] == ("bob", "setting_changed", "allow_self_review: false -> true")
      and log[1] == ("bob", "account_changed", "ada: no longer an administrator"), log)
h = bob.get("/accounts").get_data(as_text=True)
check("the page shows people, rules and its own recent changes",
      ">People<" in h and ">Rules<" in h and "administrator" in h and "Recent changes here" in h
      and "Changed the setting allow_self_review" in h, h[-600:])

# --- the database rules hold without the app
sql("SET app.actor = 'ada'")
try:
    sql("SET app.actor = 'ada'; SELECT create_account('eve', 'x')")
    refused = False
except psycopg.Error as exc:
    refused = "only an administrator" in str(exc)
check("the database itself refuses an account made by someone who is not an administrator", refused)
try:
    sql("DELETE FROM accounts WHERE name = 'bob'")
    refused = False
except psycopg.Error:
    refused = True
check("and refuses to delete an account", refused)

# --- getting back in from the server
import contextlib  # noqa: E402
import io          # noqa: E402
import recover     # noqa: E402


def recovering(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = recover.main(list(args))
    return code, out.getvalue()


code, out = recovering("--list")
check("admin 7: the recover command lists who administers", code == 0 and out.splitlines() == ["  ada", "  ann, switched off", "  bob, administrator"], out)
code, out = recovering("ada", "--admin")
check("admin 7: recover NAME --admin produces an administrator",
      code == 0 and "ada: password reset, made an administrator." in out and one("SELECT is_admin('ada')") is True
      and one("SELECT count(*) FROM group_members m JOIN groups g ON g.id = m.group_id WHERE m.account = 'ada' AND g.name = 'Administrators'") == 1
      and sql("SELECT actor, kind, note FROM movements ORDER BY id DESC LIMIT 1")
      == [("server console", "account_changed", "ada: password reset, made an administrator, from the server")], out)
code, out = recovering("--list")
check("admin 7: and the list then says so", "  ada, administrator" in out.splitlines(), out)
code, out = recovering("ada", "--admin")
check("admin 7: asked again, it does not say it made one twice", code == 0 and "made an administrator" not in out, out)
sql("SET session_replication_role = replica; DELETE FROM group_members; DELETE FROM group_functions WHERE function = 'admin'; DELETE FROM groups WHERE name = 'Administrators'")
code, out = recovering("bob", "--admin")
check("admin 7: with nobody administering and no group that gives it, recover makes the group, and logs that too",
      code == 0 and one("SELECT is_admin('bob')") is True and sql("SELECT name FROM accounts WHERE is_admin(name)") == [("bob",)]
      and sql("SELECT actor, kind, note FROM movements ORDER BY id DESC LIMIT 2")
      == [("server console", "account_changed", "bob: password reset, made an administrator, from the server"),
          ("server console", "group_changed", "Administrators made: administration; in no rooms; members none")],
      sql("SELECT actor, kind, note FROM movements ORDER BY id DESC LIMIT 2"))

# --- "just me" at setup
sql("SET session_replication_role = replica; DELETE FROM accounts; UPDATE settings SET value = 'false'")
inv._ready["accounts"] = False
solo = browser()
r, h, f = post(solo, "/first-run", name="sam", password=GOOD, again=GOOD, people="one", code="ABCD-EFGH")
check("one person at setup turns on deciding your own changes and confirming your own base models",
      f and f[0][0] == "ok" and sql("SELECT key, value FROM settings ORDER BY 1")
      == [("allow_self_review", "true"), ("confirm_own_base_models", "true")]
      and one("SELECT count(*) FROM movements WHERE kind = 'setting_changed' AND actor = 'sam'") == 2, f)

page = solo.get("/accounts").get_data(as_text=True)
check("the only administrator is not offered changes that would be refused",
      "The only administrator" in page and 'value="off"' not in page and 'value="not_admin"' not in page
      and 'placeholder="New password"' in page, page[:200])
sql("SELECT set_config('app.actor', 'sam', false); SELECT create_account('tess', 'x', true)")
check("admin 7: create_account(p_admin => true) produces an administrator", one("SELECT is_admin('tess')") is True)
page = solo.get("/accounts").get_data(as_text=True)
check("with a second administrator the changes are offered again",
      "The only administrator" not in page and page.count('value="off"') == 2 and page.count('value="not_admin"') == 2)

# --- the cookie's name
check("over plain HTTP the cookie is not called session", inv.app.config["SESSION_COOKIE_NAME"] == "rekskemma-session")
old = browser()
old.set_cookie("session", "left-over")
r = old.get("/login")
check("over plain HTTP a left-over cookie is left alone", not any(h.startswith("session=") for h in r.headers.getlist("Set-Cookie")))
inv.OVER_HTTPS = True
r = old.get("/login")
cleared = [h for h in r.headers.getlist("Set-Cookie") if h.startswith("session=;")]
check("over HTTPS a cookie left by an earlier version is cleared",
      len(cleared) == 1 and "Max-Age=0" in cleared[0] and "Secure" in cleared[0], r.headers.getlist("Set-Cookie"))
inv.OVER_HTTPS = False

# --- a database older than the code
inv._ready["schema"] = False
inv.SCHEMA_NEEDED = 99
r = browser().get("/login")
check("a database older than the code gets a plain message, not a crash",
      r.status_code == 503 and "Run the installer again" in r.get_data(as_text=True), r.status_code)
inv.SCHEMA_NEEDED = 8

print(f"\n{len(fails)} failed: {fails}" if fails else "\nALL PASSED")
sys.exit(1 if fails else 0)
