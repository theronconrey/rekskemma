\pset pager off
SET app.actor = 'wendy';
\echo == 0 LAYOUT: a warehouse; a colo room with two rows of 4 rack positions and its own inventory shelf; exit locations
INSERT INTO locations (kind,name) VALUES ('room','Warehouse'),('room','Colo cage 12');                         -- 1,2
INSERT INTO locations (kind,name,parent_id) VALUES ('shelf','Shelf A',1),('row','Row A',2),('row','Row B',2),
                                                   ('shelf','Spares shelf',2);                                -- 3,4,5,6
SELECT count(*) AS row_a FROM add_rack_positions(4, 4);                                                       -- 7..10
SELECT count(*) AS row_b FROM add_rack_positions(5, 4);                                                       -- 11..14
INSERT INTO locations (kind,name,exit_kind) VALUES ('external','GPU vendor RMA','vendor'),('external','Destroyed on site','destroyed'),
                                                   ('external','Resale broker','sold');                       -- 15,16,17
SELECT id, path FROM location_paths WHERE id IN (6,7,10,11,15,16,17) ORDER BY id;
INSERT INTO bins (location_id) SELECT 3 FROM generate_series(1,7);                                            -- 1..7
INSERT INTO bins (location_id) VALUES (6);                                                                    -- 8, in the colo
INSERT INTO commodities (name, tracking, data_bearing, enclosure_units, height_units) VALUES
 ('Rack 42U','serialized',false,42,NULL),('Server G1 4U','serialized',false,NULL,4),('Switch 32x100G','serialized',false,NULL,1),
 ('GPU H1','serialized',false,NULL,NULL),('HDD 18TB','serialized',true,NULL,NULL);                            -- 1..5
INSERT INTO commodities (name) VALUES ('QSFP DAC 2m');                                                        -- 6
\echo == 0e layout rules: rack position outside a row / something under a rack position / bin on a rack position / under external
INSERT INTO locations (kind,name,parent_id) VALUES ('rack_position','X',2);
INSERT INTO locations (kind,name,parent_id) VALUES ('shelf','X',7);
INSERT INTO bins (location_id) VALUES (7);
INSERT INTO locations (kind,name,parent_id) VALUES ('shelf','X',15);
INSERT INTO locations (kind,name) VALUES ('external','No exit kind');
\echo == 1 RECEIVE under PO-2001
SET app.reference = 'PO-2001';
SELECT receive_asset(1,'RK-1',1), receive_asset(1,'RK-2',1);                        -- 1,2
SELECT receive_asset(2,'SV-01',2), receive_asset(2,'SV-02',2);                      -- 3,4
SELECT receive_asset(3,'SW-01',3);                                                  -- 5
SELECT count(*) FROM (SELECT receive_asset(4,'GPU-0'||g,4) FROM generate_series(1,5) g) x;   -- 6..10
SELECT count(*) FROM (SELECT receive_asset(5,'HD-0'||g,5) FROM generate_series(1,4) g) x;    -- 11..14
UPDATE bins SET commodity_id = 6, quantity = 8 WHERE id = 6;
RESET app.reference;
\echo == 2 KIT and hand over to bob at the colo
SELECT open_cart() AS cart;
SELECT count(*) FROM (SELECT asset_to_cart(a,1) FROM generate_series(1,14) a) x;
SELECT pick_to_cart(1,6,8);
SELECT stage_cart(1,'bob',2);
SET app.actor = 'bob';
SELECT claim_cart(1);
\echo == 3 INSTALL: enclosures at rack positions, devices by rack unit, parts by slot; spare GPU to the colo shelf
SELECT install_asset(1, p_location => 7), install_asset(2, p_location => 8);
SELECT install_asset(5, 1, p_unit => 42), install_asset(3, 1, p_unit => 10), install_asset(4, 1, p_unit => 14);
SELECT install_asset(6, 3, 'PCIe 1'), install_asset(7, 3, 'PCIe 2'), install_asset(8, 4, 'PCIe 1'), install_asset(9, 4, 'PCIe 2');
SELECT install_asset(11, 3, 'Bay 1'), install_asset(12, 3, 'Bay 2'), install_asset(13, 4, 'Bay 1'), install_asset(14, 4, 'Bay 2');
SELECT asset_to_bin(10, 8);
SELECT use_from_cart(1, 6, 8, 'uplinks rack at Row A / 01');
SELECT close_cart(1);
SELECT id, commodity, serial, status, parent_asset_id AS parent, slot, start_unit AS u, location_path FROM asset_whereabouts ORDER BY id;
SELECT path, enclosure_serial, enclosure_units, units_used FROM rack_positions ORDER BY location_id;
SELECT * FROM rack_elevation WHERE enclosure_asset_id = 1;
\echo == 4 LOCATION PROBES (each should be refused)
\echo -- 4a second enclosure at an occupied rack position
SELECT asset_to_cart(2, open_cart());
SELECT install_asset(2, p_location => 7);
\echo -- 4b enclosure at a row, not a rack position
SELECT install_asset(2, p_location => 4);
\echo -- 4c server straight onto a rack position, no enclosure
SELECT asset_to_cart(4, 2);
SELECT install_asset(4, p_location => 9);
\echo -- 4d 4U server overlapping U10-13 / past the top / no unit given / enclosure inside enclosure
SELECT install_asset(4, 1, p_unit => 12);
SELECT install_asset(4, 1, p_unit => 40);
SELECT install_asset(4, 1, 'U20');
SELECT install_asset(2, 1, 'x');
\echo -- put both back
SELECT install_asset(4, 1, p_unit => 14), install_asset(2, p_location => 8);
\echo == 5 MOVE the whole rack to Row B position 01: contents follow
SELECT install_asset(1, p_location => 11);
SELECT serial, slot, location_path FROM asset_whereabouts WHERE outermost_asset_id = 1 ORDER BY id;
\echo == 6 DRIVE FAILS: cannot go to a vendor or resale unsanitized; destroyed with a witness; it stays on record at Destroyed
SELECT asset_to_cart(11, 2);
SELECT set_asset_condition(11, 'faulty', 'SMART pre-fail');
SELECT send_asset_out(11, 15, 'RMA 77');
SELECT dispose_asset(11, 17);
SELECT dispose_asset(11, 16);
SELECT dispose_asset(11, 16, 'tina');
\echo == 7 GPU FAILS: to the vendor location, back tested, reinstalled; spare from the colo shelf covers the gap
SELECT asset_to_cart(6, 2);
SELECT set_asset_condition(6, 'faulty', 'Xid 79');
SELECT send_asset_out(6, 15, 'RMA 5512');
SELECT asset_to_cart(10, 2);
SELECT install_asset(10, 3, 'PCIe 1');
SELECT serial, status, location_path, external FROM asset_whereabouts WHERE id = 6;
SET app.actor = 'wendy';
SELECT return_asset(6, 4, 'tested');
SET app.actor = 'bob';
\echo == 8 SWITCH moves to the other rack, same unit
SELECT install_asset(5, 2, p_unit => 42);
\echo == 9 SERVER SV-02 sold with GPUs and drives inside: refused until drives are sanitized; then all of it is at Resale broker
SELECT asset_to_cart(4, 2);
SELECT dispose_asset(4, 17);
SELECT asset_to_cart(13, 2), asset_to_cart(14, 2);
SELECT sanitize_asset(13, 'NIST 800-88 purge'), sanitize_asset(14, 'NIST 800-88 purge');
SELECT install_asset(13, 4, 'Bay 1'), install_asset(14, 4, 'Bay 2');
SELECT dispose_asset(4, 17);
SELECT asset_to_cart(13, 2), asset_to_cart(14, 2);
SELECT sanitize_asset(13, 'NIST 800-88 purge'), sanitize_asset(14, 'NIST 800-88 purge');
SELECT dispose_asset(13, 17), dispose_asset(14, 17);
SELECT dispose_asset(4, 17);
\echo == 10 WHERE EVERYTHING IS
SELECT id, commodity, serial, status, parent_asset_id AS parent, slot, location_path FROM asset_whereabouts ORDER BY id;
SELECT coalesce(location_path, 'in a cart') AS place, count(*) FROM asset_whereabouts GROUP BY 1 ORDER BY 1;
SELECT name, in_bins, in_carts, installed, out_with_vendors FROM commodity_totals ORDER BY commodity_id;
\echo == 11 history of the failed drive and the sold server
SELECT actor, kind, reference, note FROM movements WHERE asset_id IN (11, 4) ORDER BY id;
\echo == 12 a location that holds assets cannot be retired
UPDATE locations SET retired_at = now() WHERE id = 11;
UPDATE locations SET retired_at = now() WHERE id = 17;
