"""Accounts for the app tests. A test signs in by writing its session directly, so
the account only has to exist; ensure() makes it, with a password nobody uses."""
import os

import psycopg

PASSWORD = "correct horse battery"


def ensure(*names, admin=False):
    with psycopg.connect(os.environ["INVENTORY_DSN"], autocommit=True) as conn:
        for name in names:
            conn.execute("""INSERT INTO accounts (name, password_hash, created_by)
                            VALUES (lower(%s), %s, 'test') ON CONFLICT (name) DO NOTHING""", (name, HASH))
            if admin:
                # Administration is a function a group gives. The group is made here, as
                # directly as the account is, so that it leaves no entry in the log.
                conn.execute("""WITH made AS (INSERT INTO groups (name, created_by)
                                              SELECT 'Administrators', 'test'
                                              WHERE NOT EXISTS (SELECT 1 FROM groups WHERE name = 'Administrators')
                                              RETURNING id)
                                INSERT INTO group_functions (group_id, function) SELECT id, 'admin' FROM made""")
                conn.execute("""INSERT INTO group_members (group_id, account)
                                SELECT id, lower(%s) FROM groups WHERE name = 'Administrators'
                                ON CONFLICT DO NOTHING""", (name,))


def _hash():
    from werkzeug.security import generate_password_hash
    return generate_password_hash(PASSWORD)


HASH = _hash()
