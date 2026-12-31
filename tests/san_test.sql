\pset pager off
SET app.actor = 'bob';
INSERT INTO locations (kind,name) VALUES ('room','Colo cage 12');                                                  -- 1
INSERT INTO locations (kind,name,parent_id) VALUES ('row','Row A',1),('shelf','Spares shelf',1);                  -- 2,3
SELECT count(*) FROM add_rack_positions(2, 2);                                                                    -- 4,5
INSERT INTO locations (kind,name,exit_kind) VALUES ('external','Drive vendor RMA','vendor'),('external','Resale broker','sold');  -- 6,7
INSERT INTO bins (location_id) SELECT 3 FROM generate_series(1,3);
INSERT INTO commodities (name, tracking, data_bearing, enclosure_units, height_units) VALUES
 ('Rack 42U','serialized',false,42,NULL),('Server 2U','serialized',false,NULL,2),('HDD 18TB','serialized',true,NULL,NULL);
SELECT receive_asset(1,'RK-1',1) AS rack, receive_asset(2,'SV-A',2) AS sva, receive_asset(2,'SV-B',2) AS svb;    -- 1,2,3
SELECT count(*) FROM (SELECT receive_asset(3,'HD-'||g,3) FROM generate_series(1,6) g) x;                          -- 4..9
SELECT install_asset(1, p_location => 4), install_asset(2, 1, p_unit => 10), install_asset(3, 1, p_unit => 12);
SELECT install_asset(4, 2, 'Bay 1'), install_asset(5, 2, 'Bay 2'), install_asset(6, 3, 'Bay 1'), install_asset(7, 3, 'Bay 2');
CREATE VIEW drives AS SELECT a.serial, a.status, coalesce('in ' || p.serial, 'loose') AS host, a.sanitized_at IS NOT NULL AS wiped, w.location_path
  FROM assets a LEFT JOIN assets p ON p.id = a.parent_asset_id JOIN asset_whereabouts w ON w.id = a.id WHERE a.commodity_id = 3 ORDER BY a.id;
\echo == 1 SV-A in the rack: wipe one drive in place; the other still blocks the server
SELECT sanitize_asset(4, 'in-server secure erase');
SELECT open_cart() AS cart;
SELECT asset_to_cart(2, 1);
SELECT dispose_asset(2, 7);
\echo == 2 wipe the second drive in the server, now out of the rack: the server can go, drives inside
SELECT sanitize_asset(5, 'in-server secure erase');
SELECT dispose_asset(2, 7);
SELECT * FROM drives;
\echo == 3 SV-B wiped fully while still racked, then pulled and sent to the vendor with drives inside
SELECT sanitize_asset(6, 'in-rack crypto erase'), sanitize_asset(7, 'in-rack crypto erase');
SELECT asset_to_cart(3, 1);
SELECT send_asset_out(3, 6, 'RMA 9');
SELECT * FROM drives;
\echo == 4 a loose unsanitized drive in a cart is blocked the same way; wiped on the bench it can go
SELECT asset_to_cart(8, 1);
SELECT send_asset_out(8, 6, 'RMA 10');
SELECT sanitize_asset(8, 'bench degauss check');
SELECT send_asset_out(8, 6, 'RMA 10');
\echo == 5 SV-B comes back: its drives are still on record as wiped; re-racking it puts them in service, so the wipe lapses
SELECT return_asset(3, 2);
SELECT * FROM drives WHERE serial IN ('HD-3','HD-4');
SELECT install_asset(3, 1, p_unit => 12);
SELECT * FROM drives WHERE serial IN ('HD-3','HD-4');
\echo == 6 a wiped spare put into a racked server lapses too; put into a server on a cart it keeps its state
SELECT sanitize_asset(9, 'bench wipe');
SELECT asset_to_cart(9, 1);
SELECT install_asset(9, 3, 'Bay 3');
SELECT * FROM drives WHERE serial = 'HD-6';
SELECT asset_to_cart(9, 1), sanitize_asset(9, 'bench wipe');
SELECT asset_to_cart(3, 1);
SELECT install_asset(9, 3, 'Bay 3');
SELECT * FROM drives WHERE serial = 'HD-6';
\echo == 7 cannot record a wipe on a drive that is away at a vendor
SELECT sanitize_asset(8, 'x');
\echo == 8 history of HD-3
SELECT actor, kind, note FROM movements WHERE asset_id = 6 ORDER BY id;
