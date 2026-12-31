-- 001: snapshots taken at the same moment take turns.
-- Also starts the record of which changes a database has had.
CREATE TABLE IF NOT EXISTS schema_version (
    version    integer PRIMARY KEY,
    name       text NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT now()
);

CREATE OR REPLACE FUNCTION take_snapshot(p_day date DEFAULT current_date) RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE
    n integer;
BEGIN
    -- Two people opening the dashboard at the same moment both find no snapshot for
    -- today. Without this, the second insert collides with the first one's rows.
    PERFORM pg_advisory_xact_lock(hashtext('rekskemma.take_snapshot'));
    DELETE FROM snapshots WHERE taken_on = p_day;
    INSERT INTO snapshots (taken_on, metric, key, label, value)
    SELECT p_day, 'stock', room_id || ':' || commodity_id, room || ' / ' || commodity, available FROM stock_by_room
    UNION ALL
    SELECT p_day, 'hosts', base_model_id::text, host_model || ' / ' || base_model, hosts
    FROM fleet_by_base_model WHERE base_model_id IS NOT NULL
    UNION ALL
    SELECT p_day, 'parts', commodity_id || ':' || model_key, coalesce(part_class, commodity) || ' / ' || model_key, installed
    FROM parts_by_model
    UNION ALL
    SELECT p_day, 'drift', k, k, v FROM drift_now d,
           LATERAL (VALUES ('hosts_differing', d.hosts_differing), ('open_reviews', d.open_reviews),
                           ('waiting_put_back', d.waiting_put_back), ('base_models', d.base_models)) x(k, v);
    GET DIAGNOSTICS n = ROW_COUNT;
    PERFORM refresh_drift_flows();
    RETURN n;
END $$;

INSERT INTO schema_version (version, name) VALUES (1, 'snapshots take turns');
