#!/usr/bin/env python3
"""Get back into rekskemma from the server, when nobody can sign in to fix it.

    recover NAME            give NAME a new temporary password, switch the account
                            on and clear any lock
    recover NAME --admin    the same, and make NAME an administrator
    recover --list          the accounts, and which of them administer

Only someone who can already read the settings file on the server can run this,
which is why it asks for no password. What it does is recorded in the log.
"""
import argparse
import os
import secrets
import sys

import psycopg
from werkzeug.security import generate_password_hash

ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"   # no letters or digits that look alike


def main(argv=None):
    parser = argparse.ArgumentParser(description="Get back into rekskemma from the server.")
    parser.add_argument("name", nargs="?")
    parser.add_argument("--admin", action="store_true", help="also make the account an administrator")
    parser.add_argument("--list", action="store_true", help="list the accounts")
    args = parser.parse_args(argv)
    dsn = os.environ.get("INVENTORY_DSN")
    if not dsn:
        print("INVENTORY_DSN is not set, so there is no database to look in.")
        return 2
    with psycopg.connect(dsn) as conn:
        # Administration comes from a group that gives it. An account that is in one
        # is listed as an administrator; switched off, it says so beside it.
        accounts = conn.execute("""SELECT a.name, EXISTS (SELECT 1 FROM group_members m
                                              JOIN group_functions f ON f.group_id = m.group_id AND f.function = 'admin'
                                              WHERE m.account = a.name), a.active
                                   FROM accounts a ORDER BY a.name""").fetchall()
        if args.list or not args.name:
            if not accounts:
                print("There are no accounts yet. The setup page makes the first one.")
            for name, admin, active in accounts:
                print(f"  {name}" + (", administrator" if admin else "") + ("" if active else ", switched off"))
            if not args.list:
                print("\nSay which account: recover NAME")
            return 0 if args.list else 2
        name = args.name.strip().lower()
        found = next((a for a in accounts if a[0] == name), None)
        if found is None:
            print(f"There is no account called {name}. The accounts are: " + ", ".join(a[0] for a in accounts) + ".")
            return 1
        password = "-".join("".join(secrets.choice(ALPHABET) for _ in range(5)) for _ in range(3))
        conn.execute("""UPDATE accounts SET password_hash = %s, session_epoch = session_epoch + 1,
                               failed_logins = 0, locked_until = NULL, active = true
                        WHERE name = %s""", (generate_password_hash(password), name))
        if args.admin and not found[1]:
            # The same group the accounts page uses: the one that gives administration
            # and nothing else, made (and logged) if there is none.
            conn.execute("""INSERT INTO group_members (group_id, account) VALUES (admin_group('server console'), %s)
                            ON CONFLICT DO NOTHING""", (name,))
        did = ["password reset"]
        if not found[2]:
            did.append("switched on")
        if args.admin and not found[1]:
            did.append("made an administrator")
        conn.execute("INSERT INTO movements (actor, kind, note) VALUES ('server console', 'account_changed', %s)",
                     (f"{name}: " + ", ".join(did) + ", from the server",))
    print(f"{name}: " + ", ".join(did) + ".")
    print(f"\nTemporary password:  {password}\n")
    print("Sign in with it and change it on the Account page. Every browser that was")
    print("signed in to this account has been signed out.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
