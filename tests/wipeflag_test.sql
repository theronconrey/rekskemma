\pset pager off
SET app.actor = 'bob';
INSERT INTO locations (kind,name) VALUES ('room','Colo A'),('room','Colo B'),('room','Warehouse');               -- 1,2,3
INSERT INTO locations (kind,name,parent_id) VALUES ('row','Row 1',1),('row','Row 1',2),('shelf','Shelf',1),('shelf','Shelf',2),('shelf','Shelf',3);  -- 4..8
SELECT count(*) FROM add_rack_positions(4, 1);  -- 9
SELECT count(*) FROM add_rack_positions(5, 1);  -- 10
INSERT INTO locations (kind,name,exit_kind) VALUES ('external','Vendor','vendor'),('external','Destroyed','destroyed'),('external','Resale','sold');  -- 11,12,13
INSERT INTO bins (location_id) VALUES (6),(6),(6),(7),(7),(7),(8);     -- A:1-3  B:4-6  WH:7
INSERT INTO commodities (name, tracking, data_bearing, enclosure_units, height_units) VALUES
 ('Rack','serialized',false,42,NULL),('Server','serialized',false,NULL,2),('HDD','serialized',true,NULL,NULL);
SELECT install_asset(receive_asset(1,'RK-A',1), p_location => 9), install_asset(receive_asset(1,'RK-B',4), p_location => 10);   -- 1,2
SELECT install_asset(receive_asset(2,'SV-A',2), 1, p_unit => 1), install_asset(receive_asset(2,'SV-B',5), 2, p_unit => 1);      -- 3,4
SELECT install_asset(receive_asset(3,'HD-A1',3), 3, 'Bay 1'), install_asset(receive_asset(3,'HD-A2',3), 3, 'Bay 2');           -- 5,6
SELECT install_asset(receive_asset(3,'HD-B1',6), 4, 'Bay 1');                                                                   -- 7
SELECT receive_asset(3,'HD-A3',3) AS a3, receive_asset(3,'HD-A4',3) AS a4, receive_asset(3,'HD-B2',6) AS b2;                    -- 8,9,10
\echo == 1 default: required everywhere. Turn it off for Colo A; rooms only; logged
SET app.actor = 'olga';
UPDATE locations SET wipe_required = false WHERE id = 1;
UPDATE locations SET wipe_required = false WHERE id = 4;
SET app.actor = 'bob';
SELECT name, wipe_required FROM locations WHERE kind = 'room' ORDER BY id;
\echo == 2 Colo A: unwiped drive to the vendor from a bin; unwiped drive destroyed with no witness; server sold with unwiped drives inside, from a cart
SELECT send_asset_out(8, 11, 'RMA 1');
SELECT dispose_asset(9, 12);
SELECT open_cart() AS cart;
SELECT asset_to_cart(3, 1);
SELECT dispose_asset(3, 13);
\echo == 3 Colo B still requires it: vendor refused, resale refused, destruction needs a witness
SELECT send_asset_out(10, 11);
SELECT dispose_asset(10, 13);
SELECT dispose_asset(10, 12);
\echo == 4 a wipe can still be recorded in Colo A
SELECT sanitize_asset(receive_asset(3,'HD-A5',3), 'bench wipe');
\echo == 5 a Colo B drive carried on a cart is still a Colo B drive; placed in Colo A it follows Colo A
SELECT asset_to_cart(10, 1);
SELECT send_asset_out(10, 11);
SELECT asset_to_bin(10, 3);
SELECT send_asset_out(10, 11, 'RMA 2');
\echo == 6 turn it back on for Colo A: the next one is refused
SET app.actor = 'olga';
UPDATE locations SET wipe_required = true WHERE id = 1;
SET app.actor = 'bob';
SELECT send_asset_out(receive_asset(3,'HD-A6',3), 11);
SELECT w.serial, w.status, w.sanitized_at IS NOT NULL AS wiped, w.location_path FROM asset_whereabouts w WHERE commodity_id = 3 ORDER BY id;
SELECT actor, kind, note FROM movements WHERE kind IN ('location_setting','asset_sent_out','asset_disposed') ORDER BY id;
