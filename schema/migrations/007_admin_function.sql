-- 007: administration is a function a group gives, not a flag on the account.
--
-- A group called Administrators (Administrators 2 if that name is taken, and so
-- on) is made, giving administration and nothing else, and every account that
-- had the flag is put in it. Then the flag goes. Nobody gains or loses anything.

-- A group may give administration.
ALTER TABLE group_functions DROP CONSTRAINT group_functions_function_check;
ALTER TABLE group_functions ADD CONSTRAINT group_functions_function_check
    CHECK (function IN ('technician', 'logistics', 'lead', 'engineer', 'admin'));

CREATE OR REPLACE FUNCTION function_label(p_function text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE p_function WHEN 'technician' THEN 'technician' WHEN 'logistics' THEN 'field logistics'
                           WHEN 'lead' THEN 'lead' WHEN 'engineer' THEN 'engineer'
                           WHEN 'admin' THEN 'administration' END
$$;

-- Is there anyone who administers and can sign in? set_account, save_group and
-- delete_group ask this after their change and refuse the change if not.
CREATE FUNCTION administrator_exists() RETURNS boolean
LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM accounts a
        JOIN group_members m ON m.account = a.name
        JOIN group_functions f ON f.group_id = m.group_id AND f.function = 'admin'
        WHERE a.active)
$$;

-- The group an account is put in to make it an administrator: the lowest-numbered
-- group that gives administration and nothing else, made if there is none.
CREATE FUNCTION admin_group(p_actor text) RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
    v_id   bigint;
    v_name text := 'Administrators';
    n      integer := 1;
BEGIN
    SELECT g.id INTO v_id FROM groups g
    WHERE EXISTS (SELECT 1 FROM group_functions f WHERE f.group_id = g.id AND f.function = 'admin')
      AND NOT EXISTS (SELECT 1 FROM group_functions f WHERE f.group_id = g.id AND f.function <> 'admin')
    ORDER BY g.id LIMIT 1;
    IF FOUND THEN
        RETURN v_id;
    END IF;
    WHILE EXISTS (SELECT 1 FROM groups WHERE lower(name) = lower(v_name)) LOOP
        n := n + 1;
        v_name := 'Administrators ' || n;
    END LOOP;
    INSERT INTO groups (name, created_by) VALUES (v_name, p_actor) RETURNING id INTO v_id;
    INSERT INTO group_functions (group_id, function) VALUES (v_id, 'admin');
    INSERT INTO movements (actor, kind, note)
    VALUES (p_actor, 'group_changed', v_name || ' made: administration; in no rooms; members none');
    RETURN v_id;
END $$;

-- Everyone who had the flag, switched on or off, goes in the group. A database
-- with no such account (one nobody has set up yet) gets no group: setup makes it.
DO $$
DECLARE
    v_id bigint;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM accounts a WHERE a.is_admin) THEN
        RETURN;
    END IF;
    v_id := admin_group('rekskemma');
    INSERT INTO group_members (group_id, account)
    SELECT v_id, a.name FROM accounts a WHERE a.is_admin
    ON CONFLICT DO NOTHING;
    INSERT INTO movements (actor, kind, note)
    SELECT 'rekskemma', 'group_changed',
           g.name || ' changed: administration; in no rooms; members '
           || (SELECT string_agg(account, ', ' ORDER BY account) FROM group_members WHERE group_id = g.id)
    FROM groups g WHERE g.id = v_id;
END $$;

-- An account administers when it is switched on and is in a group that gives
-- administration, whatever rooms the group covers.
CREATE OR REPLACE FUNCTION is_admin(p_name text) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT EXISTS (
        SELECT 1 FROM accounts a
        JOIN group_members m ON m.account = a.name
        JOIN group_functions f ON f.group_id = m.group_id AND f.function = 'admin'
        WHERE a.name = lower(btrim(p_name)) AND a.active)
$$;

ALTER TABLE accounts DROP COLUMN is_admin;

CREATE OR REPLACE FUNCTION create_account(p_name text, p_password_hash text, p_admin boolean DEFAULT false) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    v_name text := lower(btrim(p_name));
    first  boolean := NOT EXISTS (SELECT 1 FROM accounts);
BEGIN
    IF NOT first THEN
        PERFORM must_be_admin();
    END IF;
    IF v_name = '' OR v_name IS NULL THEN
        RAISE EXCEPTION 'give the account a name';
    END IF;
    IF nullif(p_password_hash, '') IS NULL THEN
        RAISE EXCEPTION 'give the account a password';
    END IF;
    IF EXISTS (SELECT 1 FROM accounts WHERE name = v_name) THEN
        RAISE EXCEPTION 'there is already an account called %', v_name;
    END IF;
    INSERT INTO accounts (name, password_hash, created_by)
    VALUES (v_name, p_password_hash, CASE WHEN first THEN v_name ELSE current_actor() END);
    IF first OR p_admin THEN
        INSERT INTO group_members (group_id, account)
        VALUES (admin_group(CASE WHEN first THEN v_name ELSE current_actor() END), v_name)
        ON CONFLICT DO NOTHING;
    END IF;
    INSERT INTO movements (actor, kind, note)
    VALUES (CASE WHEN first THEN v_name ELSE current_actor() END, 'account_created',
            v_name || CASE WHEN first THEN ', the first account, at setup' WHEN p_admin THEN ', an administrator' ELSE '' END);
END $$;

CREATE OR REPLACE FUNCTION set_account(p_name text, p_active boolean DEFAULT NULL, p_admin boolean DEFAULT NULL) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    a     accounts%ROWTYPE;
    was   boolean;      -- in a group that gives administration, before this
    mixed text;
BEGIN
    PERFORM must_be_admin();
    PERFORM pg_advisory_xact_lock(hashtext('rekskemma.administrators'));
    SELECT * INTO a FROM accounts WHERE name = lower(btrim(p_name)) FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'there is no account called %', p_name;
    END IF;
    was := EXISTS (SELECT 1 FROM group_members m
                   JOIN group_functions f ON f.group_id = m.group_id AND f.function = 'admin'
                   WHERE m.account = a.name);
    IF p_admin IS FALSE AND was THEN
        SELECT g.name INTO mixed FROM group_members m
        JOIN groups g ON g.id = m.group_id
        WHERE m.account = a.name
          AND EXISTS (SELECT 1 FROM group_functions f WHERE f.group_id = g.id AND f.function = 'admin')
          AND EXISTS (SELECT 1 FROM group_functions f WHERE f.group_id = g.id AND f.function <> 'admin')
        ORDER BY g.id LIMIT 1;
        IF FOUND THEN
            RAISE EXCEPTION '% administers through the group %, which gives other functions too; change that group on the Groups page', a.name, mixed;
        END IF;
        DELETE FROM group_members m WHERE m.account = a.name
            AND EXISTS (SELECT 1 FROM group_functions f WHERE f.group_id = m.group_id AND f.function = 'admin');
    ELSIF p_admin AND NOT was THEN
        INSERT INTO group_members (group_id, account) VALUES (admin_group(current_actor()), a.name)
        ON CONFLICT DO NOTHING;
    END IF;
    UPDATE accounts SET active = coalesce(p_active, active),
           session_epoch = session_epoch + CASE WHEN p_active IS FALSE THEN 1 ELSE 0 END,
           failed_logins = 0, locked_until = NULL
    WHERE name = a.name;
    IF NOT administrator_exists() THEN
        RAISE EXCEPTION '% is the only administrator; make someone else one first', a.name;
    END IF;
    INSERT INTO movements (actor, kind, note)
    VALUES (current_actor(), 'account_changed', a.name || ': '
            || concat_ws(', ',
                 CASE WHEN p_active IS NOT NULL AND p_active <> a.active THEN CASE WHEN p_active THEN 'switched on' ELSE 'switched off' END END,
                 CASE WHEN p_admin IS NOT NULL AND p_admin <> was THEN CASE WHEN p_admin THEN 'made an administrator' ELSE 'no longer an administrator' END END,
                 CASE WHEN coalesce(p_active, a.active) = a.active AND coalesce(p_admin, was) = was THEN 'no change' END));
END $$;

-- Administration has no place, so it is not among the rights listed by room.
CREATE OR REPLACE VIEW account_rights AS
SELECT m.account, f.function, g.id AS group_id, g.name AS group_name, g.everywhere,
       r.room_id, l.name AS room
FROM group_members m
JOIN groups g ON g.id = m.group_id
JOIN group_functions f ON f.group_id = g.id
LEFT JOIN group_rooms r ON r.group_id = g.id AND NOT g.everywhere
LEFT JOIN locations l ON l.id = r.room_id
WHERE f.function <> 'admin' AND (g.everywhere OR r.room_id IS NOT NULL);

CREATE OR REPLACE FUNCTION save_group(p_id bigint, p_name text, p_everywhere boolean, p_joins_new boolean,
                           p_functions text[], p_rooms bigint[], p_members text[]) RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
    v_id   bigint := p_id;
    v_name text := btrim(coalesce(p_name, ''));
    bad    text;
BEGIN
    PERFORM must_be_admin();
    PERFORM pg_advisory_xact_lock(hashtext('rekskemma.administrators'));
    IF v_name = '' THEN
        RAISE EXCEPTION 'give the group a name';
    END IF;
    IF EXISTS (SELECT 1 FROM groups WHERE lower(name) = lower(v_name) AND id IS DISTINCT FROM p_id) THEN
        RAISE EXCEPTION 'there is already a group called %', v_name;
    END IF;
    SELECT f INTO bad FROM unnest(coalesce(p_functions, '{}')) f
    WHERE f NOT IN ('technician', 'logistics', 'lead', 'engineer', 'admin') LIMIT 1;
    IF FOUND THEN
        RAISE EXCEPTION '% is not a function', bad;
    END IF;
    IF EXISTS (SELECT 1 FROM unnest(coalesce(p_rooms, '{}')) x
               WHERE NOT EXISTS (SELECT 1 FROM locations WHERE id = x AND kind = 'room')) THEN
        RAISE EXCEPTION 'a group covers rooms; one of those is not a room';
    END IF;
    SELECT m INTO bad FROM unnest(coalesce(p_members, '{}')) m
    WHERE NOT EXISTS (SELECT 1 FROM accounts WHERE name = lower(btrim(m))) LIMIT 1;
    IF FOUND THEN
        RAISE EXCEPTION 'there is no account called %', bad;
    END IF;

    IF v_id IS NULL THEN
        INSERT INTO groups (name, everywhere, joins_new)
        VALUES (v_name, coalesce(p_everywhere, false), coalesce(p_joins_new, false)) RETURNING id INTO v_id;
    ELSE
        UPDATE groups SET name = v_name, everywhere = coalesce(p_everywhere, false),
                          joins_new = coalesce(p_joins_new, false) WHERE id = v_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'group % does not exist', v_id;
        END IF;
        DELETE FROM group_functions WHERE group_id = v_id;
        DELETE FROM group_rooms WHERE group_id = v_id;
        DELETE FROM group_members WHERE group_id = v_id;
    END IF;
    INSERT INTO group_functions (group_id, function)
    SELECT DISTINCT v_id, f FROM unnest(coalesce(p_functions, '{}')) f;
    INSERT INTO group_rooms (group_id, room_id)
    SELECT DISTINCT v_id, x FROM unnest(coalesce(p_rooms, '{}')) x WHERE NOT coalesce(p_everywhere, false);
    INSERT INTO group_members (group_id, account)
    SELECT DISTINCT v_id, lower(btrim(m)) FROM unnest(coalesce(p_members, '{}')) m;
    IF NOT administrator_exists() THEN
        RAISE EXCEPTION 'that would leave nobody administering: % is the only group that gives administration to an account that can sign in. Give administration to someone through another group first', v_name;
    END IF;

    INSERT INTO movements (actor, kind, note)
    VALUES (current_actor(), 'group_changed',
            v_name || CASE WHEN p_id IS NULL THEN ' made' ELSE ' changed' END || ': '
            || coalesce((SELECT string_agg(function_label(function), ', ' ORDER BY function)
                         FROM group_functions WHERE group_id = v_id), 'no functions')
            || CASE WHEN coalesce(p_everywhere, false) THEN '; everywhere'
                    ELSE '; in ' || coalesce((SELECT string_agg(l.name, ', ' ORDER BY l.name) FROM group_rooms r
                                              JOIN locations l ON l.id = r.room_id WHERE r.group_id = v_id), 'no rooms') END
            || '; members ' || coalesce((SELECT string_agg(account, ', ' ORDER BY account)
                                         FROM group_members WHERE group_id = v_id), 'none')
            || CASE WHEN coalesce(p_joins_new, false) THEN '; new accounts join' ELSE '' END);
    RETURN v_id;
END $$;

CREATE OR REPLACE FUNCTION delete_group(p_id bigint) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    v_name text;
BEGIN
    PERFORM must_be_admin();
    PERFORM pg_advisory_xact_lock(hashtext('rekskemma.administrators'));
    DELETE FROM groups WHERE id = p_id RETURNING name INTO v_name;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'group % does not exist', p_id;
    END IF;
    IF NOT administrator_exists() THEN
        RAISE EXCEPTION 'that would leave nobody administering: % is the only group that gives administration to an account that can sign in. Give administration to someone through another group first', v_name;
    END IF;
    INSERT INTO movements (actor, kind, note) VALUES (current_actor(), 'group_changed', v_name || ' removed');
END $$;

INSERT INTO schema_version (version, name) VALUES (7, 'admin_function');
