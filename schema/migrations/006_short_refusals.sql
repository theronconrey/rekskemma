-- 006: a refusal says what is needed and where, and no more.
CREATE OR REPLACE FUNCTION movements_permit() RETURNS trigger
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
            RAISE EXCEPTION 'Not allowed. Needs %.', what;
        END IF;
        RETURN NEW;
    END IF;
    FOREACH r IN ARRAY rooms LOOP
        IF NOT may(NEW.actor, needs, r) THEN
            RAISE EXCEPTION 'Not allowed. Needs % in %.', what, (SELECT name FROM locations WHERE id = r);
        END IF;
    END LOOP;
    RETURN NEW;
END $$;

CREATE OR REPLACE FUNCTION assets_permit() RETURNS trigger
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
        RAISE EXCEPTION 'Not allowed. Needs technician or field logistics in %.', (SELECT name FROM locations WHERE id = r);
    END IF;
    RETURN NEW;
END $$;

INSERT INTO schema_version (version, name) VALUES (6, 'short_refusals');
