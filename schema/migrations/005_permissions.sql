-- 005: permissions. Groups give functions in rooms; the check sits on the log.
ALTER TABLE movements DROP CONSTRAINT movements_kind_check;
ALTER TABLE movements ADD CONSTRAINT movements_kind_check CHECK (kind IN (
                         'bin_created', 'bin_moved', 'bin_retired', 'bin_restored',
                         'bin_assigned', 'stock',
                         'location_created', 'location_moved', 'location_renamed',
                         'location_retired', 'location_restored', 'location_setting',
                         'cart_opened', 'cart_staged', 'cart_claimed', 'cart_used', 'cart_closed',
                         'asset_received', 'asset_to_bin', 'asset_to_cart', 'asset_installed',
                         'asset_sent_out', 'asset_returned', 'asset_sanitized',
                         'asset_condition', 'asset_owner', 'asset_vendor', 'asset_tag', 'asset_disposed',
                         'host_base_set', 'base_model_created', 'model_accepted', 'model_rejected',
                         'step_proposed', 'step_confirmed', 'step_rejected', 'review_followed',
                         'replacement_requested', 'replacement_closed',
                         'review_opened', 'review_recommended', 'review_accepted',
                         'review_rejected', 'review_restored',
                         'work_order_opened', 'work_order_linked', 'work_order_state',
                         'work_order_closed', 'stock_reserved', 'stock_released', 'stock_borrowed',
                         'asset_reserved', 'asset_released', 'asset_borrowed',
                         'account_created', 'account_changed', 'setting_changed', 'group_changed'));

-- ---------------------------------------------------------------------------
-- Permissions: groups give functions in places
-- ---------------------------------------------------------------------------

-- Anyone who can sign in can read everything. To change something, one of a
-- person's groups must give the function the change needs, in the room it
-- happens in. A group covers named rooms, or everywhere.
--
-- The functions:
--   technician  work on hosts: repairs, adds, removes, fitting a host
--   logistics   stock: receiving, bins, places, carts, moves and what leaves
--   lead        decide reviews
--   engineer    confirm or reject changes between base models
-- Administration stays on the account itself (accounts.is_admin).
--
-- The check sits on the log. Every change writes a log entry in the same
-- transaction, so refusing the entry refuses the change, whichever function,
-- screen or script made it. Entries by anything that is not an account (the
-- server console, scheduled jobs) are not checked.

CREATE TABLE groups (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        text NOT NULL CHECK (btrim(name) <> ''),
    everywhere  boolean NOT NULL DEFAULT false,     -- covers every room, including ones made later
    joins_new   boolean NOT NULL DEFAULT false,     -- a new account is put in this group
    created_by  text NOT NULL DEFAULT current_actor(),
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX groups_name ON groups (lower(name));

CREATE TABLE group_functions (
    group_id  bigint NOT NULL REFERENCES groups (id) ON DELETE CASCADE,
    function  text NOT NULL CHECK (function IN ('technician', 'logistics', 'lead', 'engineer')),
    PRIMARY KEY (group_id, function)
);

CREATE TABLE group_rooms (
    group_id  bigint NOT NULL REFERENCES groups (id) ON DELETE CASCADE,
    room_id   bigint NOT NULL REFERENCES locations (id) ON DELETE CASCADE,
    PRIMARY KEY (group_id, room_id)
);

CREATE TABLE group_members (
    group_id  bigint NOT NULL REFERENCES groups (id) ON DELETE CASCADE,
    account   text NOT NULL REFERENCES accounts (name),
    PRIMARY KEY (group_id, account)
);
CREATE INDEX ON group_members (account);

-- Until an administrator narrows it, everyone can do everything everywhere
-- except administer. That is how an installation starts, and how one that was
-- in use before permissions existed carries on.
INSERT INTO groups (name, everywhere, joins_new, created_by) VALUES ('Everyone', true, true, 'rekskemma');
INSERT INTO group_functions (group_id, function)
SELECT g.id, f FROM groups g, unnest(ARRAY['technician', 'logistics', 'lead', 'engineer']) f WHERE g.name = 'Everyone';
INSERT INTO group_members (group_id, account)
SELECT g.id, a.name FROM groups g, accounts a WHERE g.name = 'Everyone';

CREATE FUNCTION accounts_join_groups() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO group_members (group_id, account) SELECT id, NEW.name FROM groups WHERE joins_new;
    RETURN NEW;
END $$;

CREATE TRIGGER accounts_join_groups AFTER INSERT ON accounts
    FOR EACH ROW EXECUTE FUNCTION accounts_join_groups();

-- Does this account hold one of these functions, in this room? With no room, the
-- change is not in a place, and holding the function anywhere is enough.
CREATE FUNCTION may(p_account text, p_functions text[], p_room bigint DEFAULT NULL) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT EXISTS (
        SELECT 1 FROM group_members m
        JOIN groups g ON g.id = m.group_id
        JOIN group_functions f ON f.group_id = g.id AND f.function = ANY (p_functions)
        WHERE m.account = lower(btrim(p_account))
          AND (p_room IS NULL OR g.everywhere
               OR EXISTS (SELECT 1 FROM group_rooms r WHERE r.group_id = g.id AND r.room_id = p_room)))
$$;

-- What each account may do and where, one row per function and place.
CREATE VIEW account_rights AS
SELECT m.account, f.function, g.id AS group_id, g.name AS group_name, g.everywhere,
       r.room_id, l.name AS room
FROM group_members m
JOIN groups g ON g.id = m.group_id
JOIN group_functions f ON f.group_id = g.id
LEFT JOIN group_rooms r ON r.group_id = g.id AND NOT g.everywhere
LEFT JOIN locations l ON l.id = r.room_id
WHERE g.everywhere OR r.room_id IS NOT NULL;

-- The functions that may write a kind of log entry. NULL means the entry is not
-- checked: it is a consequence of someone's change, not a change someone chose
-- to make, or it has a check of its own.
CREATE FUNCTION functions_for(p_kind text, p_on_cart boolean, p_in_host boolean) RETURNS text[]
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
        WHEN p_kind IN ('review_opened', 'review_restored', 'review_followed', 'replacement_requested',
                        'replacement_closed', 'step_proposed',
                        'account_created', 'account_changed', 'setting_changed', 'group_changed',
                        'location_setting')
            THEN NULL
        WHEN p_kind IN ('review_accepted', 'review_rejected') THEN ARRAY['lead']
        WHEN p_kind IN ('step_confirmed', 'step_rejected') THEN ARRAY['engineer']
        WHEN p_kind IN ('model_accepted', 'model_rejected', 'base_model_created') THEN ARRAY['lead', 'engineer']
        -- putting a part into a host or a rack, or taking one out
        WHEN p_in_host OR p_kind = 'asset_installed' THEN ARRAY['technician']
        WHEN p_kind IN ('bin_created', 'bin_moved', 'bin_retired', 'bin_restored', 'bin_assigned',
                        'location_created', 'location_moved', 'location_renamed', 'location_retired',
                        'location_restored', 'asset_received', 'asset_sent_out', 'asset_returned',
                        'asset_disposed')
            THEN ARRAY['logistics']
        WHEN p_kind = 'stock' AND NOT p_on_cart THEN ARRAY['logistics']
        WHEN p_kind IN ('stock', 'cart_opened', 'cart_staged', 'cart_claimed', 'cart_used', 'cart_closed',
                        'asset_to_bin', 'asset_to_cart', 'asset_sanitized', 'asset_condition')
            THEN ARRAY['logistics', 'technician']
        -- work orders, reservations, an asset's own details, a host's base model: any function
        ELSE ARRAY['technician', 'logistics', 'lead', 'engineer']
    END
$$;

CREATE FUNCTION function_label(p_function text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE p_function WHEN 'technician' THEN 'technician' WHEN 'logistics' THEN 'field logistics'
                           WHEN 'lead' THEN 'lead' WHEN 'engineer' THEN 'engineer' END
$$;

CREATE FUNCTION movements_permit() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    needs text[];
    rooms bigint[];
    r     bigint;
    what  text;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM accounts WHERE name = NEW.actor AND active) THEN
        RETURN NEW;
    END IF;
    IF NEW.kind = 'location_setting' AND NOT is_admin(NEW.actor) THEN
        RAISE EXCEPTION 'only an administrator can change a room''s rule for data eradication';
    END IF;
    needs := functions_for(NEW.kind, NEW.cart_id IS NOT NULL,
                           NEW.from_host_asset_id IS NOT NULL OR NEW.to_host_asset_id IS NOT NULL);
    IF needs IS NULL THEN
        RETURN NEW;
    END IF;
    what := (SELECT string_agg(function_label(f), ' or ') FROM unnest(needs) f);
    -- Every room the entry names: where the thing is, and where it came from and went to.
    SELECT array_agg(DISTINCT x.room) INTO rooms
    FROM (SELECT location_room(NEW.location_id)
          UNION ALL SELECT location_room(NEW.from_location_id)
          UNION ALL SELECT location_room(NEW.to_location_id)
          UNION ALL SELECT location_room((SELECT location_id FROM bins WHERE id = NEW.bin_id))
          UNION ALL SELECT last_room_id FROM assets
                    WHERE id IN (NEW.asset_id, NEW.from_host_asset_id, NEW.to_host_asset_id)) x (room)
    WHERE x.room IS NOT NULL;
    IF rooms IS NULL THEN
        IF NOT may(NEW.actor, needs) THEN
            RAISE EXCEPTION '% cannot do this: it needs the % function, which none of their groups gives. An administrator sets this under Groups.',
                NEW.actor, what;
        END IF;
        RETURN NEW;
    END IF;
    FOREACH r IN ARRAY rooms LOOP
        IF NOT may(NEW.actor, needs, r) THEN
            RAISE EXCEPTION '% cannot do this in %: it needs the % function there, which none of their groups gives. An administrator sets this under Groups.',
                NEW.actor, (SELECT name FROM locations WHERE id = r), what;
        END IF;
    END LOOP;
    RETURN NEW;
END $$;

CREATE TRIGGER permit BEFORE INSERT ON movements
    FOR EACH ROW EXECUTE FUNCTION movements_permit();

-- Taking a serialized item out of a bin. The log entry for it names where the item
-- went, not the bin it left, so this is checked here: it needs a technician or
-- field logistics in the room the bin is in.
CREATE FUNCTION assets_permit() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    actor text := current_actor();
    r     bigint;
BEGIN
    IF OLD.bin_id IS NULL OR NEW.bin_id IS NOT DISTINCT FROM OLD.bin_id
       OR NOT EXISTS (SELECT 1 FROM accounts WHERE name = actor AND active) THEN
        RETURN NEW;
    END IF;
    r := location_room((SELECT location_id FROM bins WHERE id = OLD.bin_id));
    IF r IS NOT NULL AND NOT may(actor, ARRAY['technician', 'logistics'], r) THEN
        RAISE EXCEPTION '% cannot do this in %: it needs the technician or field logistics function there, which none of their groups gives. An administrator sets this under Groups.',
            actor, (SELECT name FROM locations WHERE id = r);
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER permit BEFORE UPDATE OF bin_id ON assets
    FOR EACH ROW EXECUTE FUNCTION assets_permit();

-- Make a group or change one, all of it at once. An administrator's act, logged.
CREATE FUNCTION save_group(p_id bigint, p_name text, p_everywhere boolean, p_joins_new boolean,
                           p_functions text[], p_rooms bigint[], p_members text[]) RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
    v_id   bigint := p_id;
    v_name text := btrim(coalesce(p_name, ''));
    bad    text;
BEGIN
    PERFORM must_be_admin();
    IF v_name = '' THEN
        RAISE EXCEPTION 'give the group a name';
    END IF;
    IF EXISTS (SELECT 1 FROM groups WHERE lower(name) = lower(v_name) AND id IS DISTINCT FROM p_id) THEN
        RAISE EXCEPTION 'there is already a group called %', v_name;
    END IF;
    SELECT f INTO bad FROM unnest(coalesce(p_functions, '{}')) f
    WHERE f NOT IN ('technician', 'logistics', 'lead', 'engineer') LIMIT 1;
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

CREATE FUNCTION delete_group(p_id bigint) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    v_name text;
BEGIN
    PERFORM must_be_admin();
    DELETE FROM groups WHERE id = p_id RETURNING name INTO v_name;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'group % does not exist', p_id;
    END IF;
    INSERT INTO movements (actor, kind, note) VALUES (current_actor(), 'group_changed', v_name || ' removed');
END $$;

INSERT INTO schema_version (version, name) VALUES (5, 'permissions');
