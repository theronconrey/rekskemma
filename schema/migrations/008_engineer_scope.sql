-- 008: the engineer's scope, by part and by model.
--
-- A group that gives `engineer` may be limited to part classes and to host
-- models. No rows are added, so every group that exists keeps any part on any
-- model, and nobody gains or loses anything until an administrator sets a list.

-- A group that gives `engineer` may be limited to parts (part classes) and to
-- models (the host models that base models describe). None listed means any,
-- for each separately, so a group with no rows here is not limited at all.
--
-- A step from one base model to another concerns the host model the two
-- describe, and the part classes whose expected count differs between them.
-- An account may confirm or reject it when ONE of its groups that gives
-- `engineer` has the model within its models and every one of those classes
-- within its parts. What two groups cover is not added together. Rooms do not
-- come into it: a step is in no room.
--
-- Part classes and models are retired, never deleted, so a row here cannot
-- vanish and quietly widen a group to any. A retired one still counts.
CREATE TABLE group_parts (
    group_id      bigint NOT NULL REFERENCES groups (id) ON DELETE CASCADE,
    part_class_id bigint NOT NULL REFERENCES part_classes (id),
    PRIMARY KEY (group_id, part_class_id)
);

CREATE TABLE group_models (
    group_id     bigint NOT NULL REFERENCES groups (id) ON DELETE CASCADE,
    commodity_id bigint NOT NULL REFERENCES commodities (id),
    PRIMARY KEY (group_id, commodity_id)
);

-- The part classes a step changes: those whose expected count differs between
-- the two base models, including a class only one of them has.
CREATE FUNCTION step_parts(p_from bigint, p_to bigint) RETURNS SETOF bigint
LANGUAGE sql STABLE AS $$
    SELECT coalesce(n.part_class_id, o.part_class_id)
    FROM (SELECT * FROM base_model_requirements WHERE base_model_id = p_to) n
    FULL JOIN (SELECT * FROM base_model_requirements WHERE base_model_id = p_from) o
         ON o.part_class_id = n.part_class_id
    WHERE n.expected_count IS DISTINCT FROM o.expected_count
$$;

-- What a group's engineer function covers, in words: "any part on any model",
-- or the parts and the models it is limited to, each by name.
CREATE FUNCTION engineer_scope(p_group bigint) RETURNS text
LANGUAGE sql STABLE AS $$
    SELECT coalesce((SELECT string_agg(pc.name, ', ' ORDER BY pc.name) FROM group_parts x
                     JOIN part_classes pc ON pc.id = x.part_class_id WHERE x.group_id = p_group), 'any part')
           || ' on '
           || coalesce((SELECT string_agg(c.name, ', ' ORDER BY c.name) FROM group_models x
                        JOIN commodities c ON c.id = x.commodity_id WHERE x.group_id = p_group), 'any model')
$$;

-- Why this account may not confirm or reject this step, or NULL when it may.
-- The pages and the two step functions both take their words from here.
--   Not allowed. Needs engineer.                      no group of theirs gives engineer
--   Not allowed. Needs engineer for <model>.          none of those groups takes in the model
--   Not allowed. Needs engineer for <part> on <model>.
--       no one of the groups that take in the model takes in every part the
--       step changes. The part named is the first, by name, that none of them
--       takes in; where each part is within some group but no group has them
--       all, it is the first that the group closest to covering the step lacks.
-- A step between base models of two host models needs both in the one group,
-- and both are named.
CREATE FUNCTION engineer_refusal(p_account text, p_from bigint, p_to bigint) RETURNS text
LANGUAGE plpgsql STABLE AS $$
DECLARE
    v_groups bigint[];      -- their groups that give engineer
    v_cover  bigint[];      -- those of them whose models take in this step's
    v_model  text;
    v_part   text;
BEGIN
    SELECT array_agg(m.group_id ORDER BY m.group_id) INTO v_groups
    FROM group_members m
    JOIN group_functions f ON f.group_id = m.group_id AND f.function = 'engineer'
    WHERE m.account = lower(btrim(p_account));
    IF v_groups IS NULL THEN
        RETURN 'Not allowed. Needs engineer.';
    END IF;

    SELECT array_agg(g ORDER BY g) INTO v_cover FROM unnest(v_groups) g
    WHERE NOT EXISTS (SELECT 1 FROM group_models x WHERE x.group_id = g)
       OR NOT EXISTS (SELECT 1 FROM base_models b WHERE b.id IN (p_from, p_to)
                      AND NOT EXISTS (SELECT 1 FROM group_models x
                                      WHERE x.group_id = g AND x.commodity_id = b.commodity_id));
    SELECT string_agg(DISTINCT c.name, ' and ' ORDER BY c.name) INTO v_model
    FROM base_models b JOIN commodities c ON c.id = b.commodity_id WHERE b.id IN (p_from, p_to);
    IF v_cover IS NULL THEN
        RETURN 'Not allowed. Needs engineer for ' || v_model || '.';
    END IF;

    IF EXISTS (SELECT 1 FROM unnest(v_cover) g
               WHERE NOT EXISTS (SELECT 1 FROM group_parts x WHERE x.group_id = g)
                  OR NOT EXISTS (SELECT 1 FROM step_parts(p_from, p_to) c
                                 WHERE NOT EXISTS (SELECT 1 FROM group_parts x
                                                   WHERE x.group_id = g AND x.part_class_id = c))) THEN
        RETURN NULL;
    END IF;
    SELECT pc.name INTO v_part
    FROM step_parts(p_from, p_to) c JOIN part_classes pc ON pc.id = c
    WHERE NOT EXISTS (SELECT 1 FROM group_parts x WHERE x.group_id = ANY (v_cover) AND x.part_class_id = c)
    ORDER BY pc.name LIMIT 1;
    IF v_part IS NULL THEN
        SELECT pc.name INTO v_part
        FROM step_parts(p_from, p_to) c JOIN part_classes pc ON pc.id = c
        WHERE NOT EXISTS (
            SELECT 1 FROM group_parts x WHERE x.part_class_id = c AND x.group_id = (
                SELECT g FROM unnest(v_cover) g
                ORDER BY (SELECT count(*) FROM step_parts(p_from, p_to) d
                          WHERE NOT EXISTS (SELECT 1 FROM group_parts y
                                            WHERE y.group_id = g AND y.part_class_id = d)), g
                LIMIT 1))
        ORDER BY pc.name LIMIT 1;
    END IF;
    RETURN 'Not allowed. Needs engineer for ' || v_part || ' on ' || v_model || '.';
END $$;

-- May this account confirm or reject this step? The one question the app asks.
CREATE FUNCTION may_engineer(p_account text, p_from bigint, p_to bigint) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT engineer_refusal(p_account, p_from, p_to) IS NULL
$$;

-- The two step functions ask it, for an actor that is an account.
CREATE OR REPLACE FUNCTION confirm_step(p_from bigint, p_to bigint, p_note text DEFAULT NULL) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    st    base_model_steps%ROWTYPE;
    other bigint;
BEGIN
    SELECT * INTO st FROM base_model_steps WHERE from_base_model_id = p_from AND to_base_model_id = p_to FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no host has taken a step from base model % to base model %', p_from, p_to;
    END IF;
    IF st.status <> 'provisional' THEN
        RAISE EXCEPTION 'this step has already been %', st.status;
    END IF;
    -- An account's engineer function may be limited by part and by model. Someone
    -- with no engineer function at all is refused by the log's check, as before.
    IF EXISTS (SELECT 1 FROM accounts WHERE name = current_actor() AND active)
       AND may(current_actor(), ARRAY['engineer']) AND NOT may_engineer(current_actor(), p_from, p_to) THEN
        RAISE EXCEPTION '%', engineer_refusal(current_actor(), p_from, p_to);
    END IF;
    IF st.proposed_by = current_actor() AND NOT setting_on('confirm_own_base_models') THEN
        RAISE EXCEPTION 'a step is confirmed by someone other than the person who proposed it';
    END IF;
    UPDATE base_model_steps SET status = 'confirmed', decided_by = current_actor(), decided_at = now(),
                                note = nullif(btrim(p_note), '')
    WHERE from_base_model_id = p_from AND to_base_model_id = p_to;
    UPDATE base_models SET status = 'confirmed' WHERE id = p_to AND status = 'provisional';
    INSERT INTO movements (actor, kind, to_base_model_id, note)
    VALUES (current_actor(), 'step_confirmed', p_to,
            'base ' || p_from || ' -> base ' || p_to || coalesce(': ' || nullif(btrim(p_note), ''), ''));
    FOR other IN SELECT h.id FROM assets h WHERE h.base_model_id = p_from AND h.status NOT IN ('out', 'disposed')
                 AND host_difference(h.id) IS NOT NULL LOOP
        PERFORM host_review_check(other);
    END LOOP;
END $$;

CREATE OR REPLACE FUNCTION reject_step(p_from bigint, p_to bigint, p_note text) RETURNS SETOF bigint
LANGUAGE plpgsql AS $$
DECLARE
    st     base_model_steps%ROWTYPE;
    v_note text := nullif(btrim(p_note), '');
    rv     host_reviews%ROWTYPE;
    wanted text;
    q      bigint;
BEGIN
    SELECT * INTO st FROM base_model_steps WHERE from_base_model_id = p_from AND to_base_model_id = p_to FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no host has taken a step from base model % to base model %', p_from, p_to;
    END IF;
    IF st.status <> 'provisional' THEN
        RAISE EXCEPTION 'this step has already been %', st.status;
    END IF;
    -- An account's engineer function may be limited by part and by model. Someone
    -- with no engineer function at all is refused by the log's check, as before.
    IF EXISTS (SELECT 1 FROM accounts WHERE name = current_actor() AND active)
       AND may(current_actor(), ARRAY['engineer']) AND NOT may_engineer(current_actor(), p_from, p_to) THEN
        RAISE EXCEPTION '%', engineer_refusal(current_actor(), p_from, p_to);
    END IF;
    IF st.proposed_by = current_actor() AND NOT setting_on('confirm_own_base_models') THEN
        RAISE EXCEPTION 'a step is rejected by someone other than the person who proposed it';
    END IF;
    IF v_note IS NULL THEN
        RAISE EXCEPTION 'say why the change is rejected';
    END IF;
    UPDATE base_model_steps SET status = 'rejected', decided_by = current_actor(), decided_at = now(), note = v_note
    WHERE from_base_model_id = p_from AND to_base_model_id = p_to;
    INSERT INTO movements (actor, kind, to_base_model_id, note)
    VALUES (current_actor(), 'step_rejected', p_to, 'base ' || p_from || ' -> base ' || p_to || ': ' || v_note);

    PERFORM set_config('app.review_hold', 'on', true);
    FOR rv IN SELECT r.* FROM host_reviews r JOIN assets h ON h.id = r.host_asset_id
              WHERE r.base_model_id = p_from AND r.moved_to_base_id = p_to AND h.base_model_id = p_to
                AND h.status NOT IN ('out', 'disposed')
                AND r.id = (SELECT max(x.id) FROM host_reviews x WHERE x.host_asset_id = r.host_asset_id
                            AND x.base_model_id = p_from AND x.moved_to_base_id = p_to)
              ORDER BY r.id LOOP
        PERFORM set_host_base(rv.host_asset_id, p_from);
        -- Back on the old base model the host differs again, by what the review had taken into the new one.
        UPDATE review_decisions SET decision = 'reject' WHERE review_id = rv.id AND decision = 'base_model';
        UPDATE host_reviews SET state = 'rejected',
               decision_note = concat_ws(' ', decision_note, 'Overturned by ' || current_actor() || ': ' || v_note)
        WHERE id = rv.id;
        wanted := coalesce(host_difference(rv.host_asset_id), rv.found);
        INSERT INTO replacement_requests (review_id, host_asset_id, work_order_id, wanted, note, requested_by)
        VALUES (rv.id, rv.host_asset_id, rv.work_order_id, wanted, v_note, current_actor())
        RETURNING id INTO q;
        INSERT INTO movements (actor, kind, asset_id, work_order_id, note)
        VALUES (current_actor(), 'replacement_requested', rv.host_asset_id, rv.work_order_id,
                'replacement request ' || q || ': ' || wanted || '. The step to base ' || p_to || ' was rejected');
        RETURN NEXT rv.host_asset_id;
    END LOOP;
    PERFORM set_config('app.review_hold', '', true);

    UPDATE base_models b SET status = 'rejected', retired_at = now()
    WHERE b.id = p_to AND b.status = 'provisional'
      AND NOT EXISTS (SELECT 1 FROM assets h WHERE h.base_model_id = b.id AND h.status NOT IN ('out', 'disposed'))
      AND NOT EXISTS (SELECT 1 FROM base_model_steps s WHERE s.to_base_model_id = b.id AND s.status <> 'rejected');
END $$;

-- save_group takes the two lists and logs them. The old one, without them, goes.
DROP FUNCTION save_group(bigint, text, boolean, boolean, text[], bigint[], text[]);

CREATE FUNCTION save_group(p_id bigint, p_name text, p_everywhere boolean, p_joins_new boolean,
                           p_functions text[], p_rooms bigint[], p_members text[],
                           p_parts bigint[] DEFAULT NULL, p_models bigint[] DEFAULT NULL) RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
    v_id   bigint := p_id;
    v_name text := btrim(coalesce(p_name, ''));
    bad    text;
    scoped boolean := 'engineer' = ANY (coalesce(p_functions, '{}'));   -- the two lists are kept only then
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
    IF EXISTS (SELECT 1 FROM unnest(coalesce(p_parts, '{}')) x
               WHERE NOT EXISTS (SELECT 1 FROM part_classes WHERE id = x)) THEN
        RAISE EXCEPTION 'an engineer''s parts are part classes; one of those is not a part class';
    END IF;
    IF EXISTS (SELECT 1 FROM unnest(coalesce(p_models, '{}')) x
               WHERE NOT EXISTS (SELECT 1 FROM commodities WHERE id = x)) THEN
        RAISE EXCEPTION 'an engineer''s models are host models; one of those is not a model';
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
        DELETE FROM group_parts WHERE group_id = v_id;
        DELETE FROM group_models WHERE group_id = v_id;
    END IF;
    INSERT INTO group_functions (group_id, function)
    SELECT DISTINCT v_id, f FROM unnest(coalesce(p_functions, '{}')) f;
    INSERT INTO group_rooms (group_id, room_id)
    SELECT DISTINCT v_id, x FROM unnest(coalesce(p_rooms, '{}')) x WHERE NOT coalesce(p_everywhere, false);
    INSERT INTO group_members (group_id, account)
    SELECT DISTINCT v_id, lower(btrim(m)) FROM unnest(coalesce(p_members, '{}')) m;
    INSERT INTO group_parts (group_id, part_class_id)
    SELECT DISTINCT v_id, x FROM unnest(coalesce(p_parts, '{}')) x WHERE scoped;
    INSERT INTO group_models (group_id, commodity_id)
    SELECT DISTINCT v_id, x FROM unnest(coalesce(p_models, '{}')) x WHERE scoped;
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
            || CASE WHEN scoped THEN '; engineer for ' || engineer_scope(v_id) ELSE '' END
            || '; members ' || coalesce((SELECT string_agg(account, ', ' ORDER BY account)
                                         FROM group_members WHERE group_id = v_id), 'none')
            || CASE WHEN coalesce(p_joins_new, false) THEN '; new accounts join' ELSE '' END);
    RETURN v_id;
END $$;

INSERT INTO schema_version (version, name) VALUES (8, 'engineer_scope');
