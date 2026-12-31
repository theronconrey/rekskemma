-- 004: a wrong asset tag can be corrected, and the correction is logged.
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
                         'account_created', 'account_changed', 'setting_changed'));

CREATE OR REPLACE FUNCTION assets_tag() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    n integer := 0;
BEGIN
    NEW.tag := nullif(upper(btrim(NEW.tag)), '');
    IF TG_OP = 'UPDATE' THEN
        -- Only set_asset_tag() may correct a tag, so every correction is logged.
        IF NEW.tag IS DISTINCT FROM OLD.tag AND (NEW.tag IS NULL OR NOT asset_ops_active()) THEN
            RAISE EXCEPTION 'the tag of asset % cannot be changed this way', OLD.id;
        END IF;
        RETURN NEW;
    END IF;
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

-- Correct a tag that was entered wrong. The old and new tags go on the log.
CREATE FUNCTION set_asset_tag(p_asset bigint, p_tag text) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    a     assets%ROWTYPE := asset_for_change(p_asset);
    v_tag text := nullif(upper(btrim(p_tag)), '');
    other bigint;
BEGIN
    IF v_tag IS NULL THEN
        RAISE EXCEPTION 'give the tag as it should be';
    END IF;
    IF v_tag = a.tag THEN
        RAISE EXCEPTION 'the tag is already %', v_tag;
    END IF;
    SELECT id INTO other FROM assets WHERE tag = v_tag;
    IF FOUND THEN
        RAISE EXCEPTION 'tag % is already on another item', v_tag;
    END IF;
    PERFORM asset_ops(true);
    UPDATE assets SET tag = v_tag WHERE id = p_asset;
    PERFORM asset_ops(false);
    INSERT INTO movements (actor, kind, asset_id, commodity_id, note)
    VALUES (current_actor(), 'asset_tag', p_asset, a.commodity_id, a.tag || ' -> ' || v_tag);
END $$;

INSERT INTO schema_version (version, name) VALUES (4, 'tag_correction');
