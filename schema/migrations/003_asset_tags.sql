-- 003: asset tags. An item keeps the tag it already carries, and the tag is what
-- people use to find it.
ALTER TABLE assets ADD COLUMN tag text;
ALTER TABLE assets DISABLE TRIGGER USER;
UPDATE assets SET tag = lpad(id::text, 6, '0') WHERE tag IS NULL;
ALTER TABLE assets ENABLE TRIGGER USER;
ALTER TABLE assets ALTER COLUMN tag SET NOT NULL;
CREATE UNIQUE INDEX assets_tag ON assets (tag);

CREATE FUNCTION assets_tag() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    n integer := 0;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        IF NEW.tag IS DISTINCT FROM OLD.tag THEN
            RAISE EXCEPTION 'the tag of asset % cannot be changed', OLD.id;
        END IF;
        RETURN NEW;
    END IF;
    NEW.tag := nullif(upper(btrim(NEW.tag)), '');
    IF NEW.tag IS NULL THEN
        NEW.tag := lpad(NEW.id::text, 6, '0');
        -- A loaded item may already carry this number as its tag.
        WHILE EXISTS (SELECT 1 FROM assets WHERE tag = NEW.tag) LOOP
            n := n + 1;
            NEW.tag := lpad(NEW.id::text, 6, '0') || '-' || n;
        END LOOP;
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER assets_tag BEFORE INSERT OR UPDATE ON assets
    FOR EACH ROW EXECUTE FUNCTION assets_tag();

DROP FUNCTION receive_asset(bigint, text, bigint, text, text, text, text);

CREATE FUNCTION receive_asset(p_commodity bigint, p_serial text, p_bin bigint,
                              p_condition text DEFAULT 'new', p_owner text DEFAULT NULL,
                              p_vendor text DEFAULT NULL, p_vendor_model text DEFAULT NULL,
                              p_tag text DEFAULT NULL)
RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
    a     assets%ROWTYPE;
    sn    text := nullif(upper(btrim(p_serial)), '');
    v_tag text := nullif(upper(btrim(p_tag)), '');
    known bigint;
BEGIN
    -- An item that already carries a tag keeps it. Without one, it is given one.
    SELECT id INTO known FROM assets WHERE tag = v_tag;
    IF FOUND THEN
        RAISE EXCEPTION 'tag % is already on record as asset %', v_tag, known;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM commodities
                   WHERE id = p_commodity AND tracking = 'serialized' AND retired_at IS NULL) THEN
        RAISE EXCEPTION 'commodity % is not an active serialized commodity', p_commodity;
    END IF;
    SELECT id INTO known FROM assets WHERE commodity_id = p_commodity AND serial = sn;
    IF FOUND THEN
        RAISE EXCEPTION 'serial % is already on record as asset %', sn, known;
    END IF;
    PERFORM asset_ops(true);
    -- Fails if the bin is retired or already holds a different commodity.
    UPDATE bins SET commodity_id = p_commodity, quantity = quantity + 1 WHERE id = p_bin;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'bin % does not exist', p_bin;
    END IF;
    INSERT INTO assets (commodity_id, serial, status, condition, owner, bin_id, last_room_id,
                        vendor, vendor_model, tag)
    SELECT p_commodity, sn, 'in_stock', p_condition, nullif(btrim(p_owner), ''), p_bin,
           location_room((SELECT location_id FROM bins WHERE id = p_bin)),
           coalesce(nullif(btrim(p_vendor), ''), c.manufacturer),
           coalesce(nullif(btrim(p_vendor_model), ''), c.part_number), v_tag
    FROM commodities c WHERE c.id = p_commodity
    RETURNING * INTO a;
    -- An item received under a project is held for it.
    UPDATE assets SET reserved_work_order_id = current_work_order()
    WHERE id = a.id AND EXISTS (SELECT 1 FROM work_orders
                                WHERE id = current_work_order() AND kind = 'project'
                                  AND state IN ('open', 'in_progress'));
    PERFORM asset_ops(false);
    INSERT INTO movements (actor, kind, asset_id, commodity_id, bin_id, note)
    VALUES (current_actor(), 'asset_received', a.id, p_commodity, p_bin, a.serial);
    RETURN a.id;
END $$;

INSERT INTO schema_version (version, name) VALUES (3, 'asset_tags');
