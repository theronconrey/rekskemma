SET app.actor = 'alice';
INSERT INTO locations (kind,name) VALUES ('room','Warehouse'),('room','Data hall 1');           -- 1,2
INSERT INTO locations (kind,name,parent_id) VALUES ('shelf','Shelf A',1),('row','Row 7',2);    -- 3,4
INSERT INTO locations (kind,name,parent_id) VALUES ('rack_position','01',4);                    -- 5
INSERT INTO locations (kind,name,exit_kind) VALUES ('external','Dsk RMA','vendor'),('external','Acme repair','vendor'),
  ('external','Sold','sold'),('external','Destroyed','destroyed'),('external','Recycled','recycled');  -- 6..10
INSERT INTO bins (location_id) VALUES (3),(3),(3),(3),(3);                                      -- bins 1..5
INSERT INTO commodities (name, tracking, manufacturer, part_number, data_bearing) VALUES
  ('Rack 42U','serialized','Acme','R42',false),            -- 1
  ('Server X1','serialized','Acme','X1-2U',false),         -- 2
  ('NVMe 3.84TB','serialized','Dsk','NV384',true),         -- 3
  ('DIMM 64GB','serialized','Mem','D64',false);            -- 4
UPDATE commodities SET enclosure_units = 42 WHERE id = 1;
INSERT INTO commodities (name) VALUES ('C13 cable');                                            -- 5 quantity
\echo == E0 data-bearing must be serialized
INSERT INTO commodities (name, data_bearing) VALUES ('Bad', true);
\echo == T1 receive rack=1 server=2 drives=3,4 DIMMs=5,6 with an order reference
SET app.reference = 'PO-1001';
SELECT receive_asset(1,'rk-001',1) AS rack, receive_asset(2,' sv-001 ',2,'new','compute team') AS server,
       receive_asset(3,'nv-001',3) AS d1, receive_asset(3,'nv-002',3) AS d2,
       receive_asset(4,'dm-001',4) AS m1, receive_asset(4,'dm-002',4) AS m2;
RESET app.reference;
SELECT id, commodity_id, quantity FROM bins ORDER BY id;
SELECT id, serial, status, condition, owner, bin_id FROM assets ORDER BY id;
\echo == E1 duplicate serial / quantity commodity / second model into a bin / unknown bin
SELECT receive_asset(3,'NV-001',3);
SELECT receive_asset(5,'x',5);
SELECT receive_asset(4,'dm-003',3);
SELECT receive_asset(4,'dm-003',99);
SELECT count(*) AS assets_still_six FROM assets;
\echo == E2 serialized stock cannot move by quantity: bin edit, pick, transfer
UPDATE bins SET quantity = quantity + 1 WHERE id = 3;
SELECT open_cart() AS cart;
SELECT pick_to_cart(1,3,1);
SELECT transfer_stock(3,5,1);
\echo == T2 build: rack at Row 7, server in rack U12, drives and a DIMM via cart into the server
SELECT install_asset(1, p_location => 5);
SELECT install_asset(2, 1, 'U12');
SELECT asset_to_cart(3,1), asset_to_cart(4,1), asset_to_cart(5,1);
SELECT * FROM cart_lines ORDER BY 2;
SELECT install_asset(3, 2, 'Bay 1'), install_asset(4, 2, 'Bay 2'), install_asset(5, 2, 'DIMM A1');
SELECT id, tag, commodity, status, parent_asset_id, slot, outermost_asset_id, location_path FROM asset_whereabouts ORDER BY id;
SELECT id, quantity FROM bins ORDER BY id;
\echo == E3 slot taken / inside itself / inside own part / both parent and location / neither
SELECT install_asset(6, 2, 'DIMM A1');
SELECT install_asset(2, 2, 'x');
SELECT install_asset(1, 3, 'x');
SELECT install_asset(6, 2, 'x', 4);
SELECT install_asset(6);
\echo == E4 use_from_cart refused for serialized; staged cart freezes assets; another tech cannot touch
SELECT asset_to_cart(6,1);
SELECT use_from_cart(1,4,1);
SELECT stage_cart(1,'bob');
SELECT install_asset(6, 2, 'DIMM A2');
SET app.actor = 'bob';
SELECT claim_cart(1);
SET app.actor = 'alice';
SELECT asset_to_bin(6,4);
SET app.actor = 'bob';
\echo == T3 bob installs the DIMM; the cart is empty and closes
SELECT install_asset(6, 2, 'DIMM A2');
SELECT close_cart(1);
\echo == T4 drive 3 fails: mark faulty, pull to cart, cannot be reinstalled
SET app.reference = 'TICKET-77';
SELECT set_asset_condition(3,'faulty','SMART errors');
SELECT open_cart() AS cart;
SELECT asset_to_cart(3,2);
SELECT install_asset(3, 2, 'Bay 1');
\echo == E5 unsanitized drive: no vendor, no sale, no destruction without a second person
SELECT send_asset_out(3,6);
SELECT dispose_asset(3,8);
SELECT dispose_asset(3,9);
SELECT dispose_asset(3,9,'Bob');
\echo == E6 server cannot leave with an unsanitized drive inside; the drive can be wiped where it is
SELECT send_asset_out(2,7);
SELECT sanitize_asset(4,'NIST 800-88 purge');
\echo == T5 destroy the failed drive with a witness; disposed is final
SELECT dispose_asset(3,9,'Carol');
SELECT id, status, disposal_method, disposal_witness, cart_id FROM assets WHERE id=3;
SELECT asset_to_bin(3,3);
SELECT close_cart(2);
RESET app.reference;
\echo == T6 harvest drive 4 to a bin (graded used), sanitize, send out, return as tested
SELECT asset_to_bin(4,3);
SELECT sanitize_asset(4,'NIST 800-88 purge');
SELECT send_asset_out(4,6);
SELECT id, status, condition, external, sanitized_by FROM assets WHERE id=4;
SELECT asset_to_bin(4,3);
SELECT return_asset(4,3);
SELECT id, status, condition, bin_id FROM assets WHERE id=4;
\echo == T7 reinstalling clears the sanitization, so it cannot leave again without a new one
SELECT install_asset(4, 2, 'Bay 1');
SELECT asset_to_bin(4,3);
SELECT send_asset_out(4,6);
\echo == T8 server with only DIMMs inside can go for repair; its parts travel with it
SELECT send_asset_out(2,7);
SELECT id, status, outermost_status, external FROM asset_whereabouts WHERE id IN (2,5,6) ORDER BY id;
SELECT name, in_bins, in_carts, installed, out_with_vendors FROM commodity_totals ORDER BY commodity_id;
SELECT return_asset(2,2);
\echo == E7 dispose with parts inside / retire location with asset / retire bin with asset / change tracking / unset data-bearing
SELECT dispose_asset(2,7);  -- a vendor location is not a final one
UPDATE locations SET retired_at = now() WHERE id = 5;
UPDATE bins SET retired_at = now() WHERE id = 2;
UPDATE commodities SET tracking = 'quantity' WHERE id = 4;
UPDATE commodities SET data_bearing = false WHERE id = 3;
\echo == T9 moving a bin moves the assets in it
INSERT INTO locations (kind,name,parent_id) VALUES ('shelf','Shelf B',1);
UPDATE bins SET location_id = 11 WHERE id = 3;
SELECT id, location_path FROM asset_whereabouts WHERE id = 4;
\echo == T10 observed vs recorded: expect unknown ZZ-999, wrong place NV-002, not seen DM-002
SELECT install_asset(2, 1, 'U12');
BEGIN;
INSERT INTO asset_observations (source, host_serial, serial, part_number, slot) VALUES
  ('redfish','sv-001','dm-001','D64','DIMM A1'),
  ('redfish','sv-001','nv-002','NV384','Bay 1'),
  ('redfish','sv-001','zz-999','D64','DIMM B1');
COMMIT;
SELECT problem, host_serial, serial, asset_id, detail FROM asset_discrepancies ORDER BY problem;
UPDATE asset_observations SET serial = 'x';
\echo == T11 history of the failed drive
SELECT actor, kind, reference, note FROM movements WHERE asset_id = 3 ORDER BY id;
\echo == E8 direct edits to asset rows are refused
INSERT INTO assets (commodity_id, status, bin_id) VALUES (2, 'in_stock', 1);
UPDATE assets SET condition = 'new' WHERE id = 1;
DELETE FROM assets WHERE id = 1;
\echo == T12 loose stock still works alongside; totals
UPDATE bins SET commodity_id = 5, quantity = 40 WHERE id = 5;
SELECT open_cart() AS cart;
SELECT pick_to_cart(3,5,10);
SELECT name, in_bins, in_carts, installed, out_with_vendors FROM commodity_totals ORDER BY commodity_id;
