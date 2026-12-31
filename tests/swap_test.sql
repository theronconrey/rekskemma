\pset pager off
SET app.actor = 'bob';
INSERT INTO locations (kind,name) VALUES ('room','Colo cage 12');
INSERT INTO locations (kind,name,parent_id) VALUES ('row','Row A',1),('shelf','Spares',1);
SELECT count(*) FROM add_rack_positions(2, 1);   -- 4
INSERT INTO bins (location_id) SELECT 3 FROM generate_series(1,8);
INSERT INTO commodities (name, tracking, data_bearing, enclosure_units, height_units) VALUES
 ('Rack','serialized',false,42,NULL),('Server 4U','serialized',false,NULL,4),
 ('GPU H1','serialized',false,NULL,NULL),('GPU H2','serialized',false,NULL,NULL),
 ('DIMM A','serialized',false,NULL,NULL),('DIMM B','serialized',false,NULL,NULL),('NIC 100G','serialized',false,NULL,NULL);
INSERT INTO part_classes (name) VALUES ('Memory 64GB');
INSERT INTO part_class_members VALUES (1, 5), (1, 6);
SELECT install_asset(receive_asset(1,'RK',1), p_location => 4);                       -- 1
SELECT install_asset(receive_asset(2,'SV-01',2), 1, p_unit => 10);                    -- 2
SELECT install_asset(receive_asset(3,'GPU-OLD',3), 2, 'PCIe 1');                      -- 3
SELECT install_asset(receive_asset(5,'DA-1',5), 2, 'DIMM 1'), install_asset(receive_asset(5,'DA-2',5), 2, 'DIMM 2');  -- 4,5
SELECT receive_asset(3,'GPU-NEW',3) AS g_same, receive_asset(4,'GPU-H2',4) AS g_other, receive_asset(6,'DB-1',6) AS dimm_b, receive_asset(7,'NIC-1',7) AS nic;  -- 6,7,8,9
SELECT open_work_order('break_fix','SV-01 GPU Xid errors', 2) AS wo;
SET app.work_order = '1';
SELECT open_cart() AS cart;
SELECT asset_to_cart(6,1), asset_to_cart(7,1), asset_to_cart(8,1), asset_to_cart(9,1);
\echo == 1 bundled, same model: GPU-OLD out as faulty, GPU-NEW into the same slot
SELECT swap_asset(3, 6, p_condition => 'faulty') AS change_id;
\echo == 2 bundled, different model but same part class: DIMM A out, DIMM B in
SELECT swap_asset(4, 8) AS change_id;
\echo == 3 bundled, different model, no shared class: GPU H1 out, GPU H2 in
SELECT swap_asset(6, 7) AS change_id;
\echo == 4 separate steps: add a NIC to the host; later remove a DIMM for good
SELECT install_asset(9, 2, 'PCIe 2');
SELECT asset_to_bin(5, 8);
\echo == 5 a rack-mounted device swaps into the same rack unit
SELECT receive_asset(2,'SV-02',2) AS sv2;   -- 10
SELECT swap_asset(2, 10, p_bin => 2) AS change_id;
SELECT serial, slot, start_unit FROM assets WHERE parent_asset_id = 1;
\echo == 6 refusals: old part not installed / nowhere to put it / new part faulty rolls the whole swap back
SELECT swap_asset(3, 6);
SELECT swap_asset(10, 2);
SELECT asset_to_cart(2, 1);
SELECT set_asset_condition(2, 'faulty');
SELECT swap_asset(10, 2);
SELECT serial, status, parent_asset_id FROM assets WHERE id IN (2, 10) ORDER BY id;
\echo == 7 what changed in SV-01, and in the rack
SELECT h.kind, ro.serial AS removed, h.removed_model, ao.serial AS added, h.added_model, h.work_order_id AS wo, h.change_id
FROM host_changes h LEFT JOIN assets ro ON ro.id = h.removed_asset_id
LEFT JOIN assets ao ON ao.id = h.added_asset_id
WHERE h.host_asset_id = 2 AND h.work_order_id IS NOT NULL ORDER BY h.at, h.change_id NULLS LAST;
SELECT h.kind, ro.serial AS removed, ao.serial AS added FROM host_changes h LEFT JOIN assets ro ON ro.id = h.removed_asset_id LEFT JOIN assets ao ON ao.id = h.added_asset_id
WHERE h.host_asset_id = 1 AND h.work_order_id IS NOT NULL;
SELECT serial, condition, status FROM assets WHERE id = 3;
