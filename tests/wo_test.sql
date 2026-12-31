SET app.actor = 'wendy';
CREATE FUNCTION aid(text) RETURNS bigint LANGUAGE sql AS 'SELECT id FROM assets WHERE serial = upper($1)';
CREATE FUNCTION comm(text) RETURNS bigint LANGUAGE sql AS 'SELECT id FROM commodities WHERE name = $1';
CREATE FUNCTION pc(text) RETURNS bigint LANGUAGE sql AS 'SELECT id FROM part_classes WHERE name = $1';
INSERT INTO locations (kind,name) VALUES ('room','Warehouse');
INSERT INTO locations (kind,name,parent_id) VALUES ('shelf','Shelf A',1);
INSERT INTO locations (kind,name) VALUES ('room','Data hall');
INSERT INTO locations (kind,name,parent_id) VALUES ('row','Row 7',3);
INSERT INTO bins (location_id) SELECT 2 FROM generate_series(1,8);
INSERT INTO commodities (name, tracking, data_bearing) VALUES ('Server X1','serialized',false), ('DIMM A','serialized',false),
  ('DIMM B','serialized',false), ('NVMe','serialized',true), ('C13 cable','quantity',false);
INSERT INTO part_classes (name) VALUES ('Memory 64GB'), ('NVMe drive');
INSERT INTO part_class_members VALUES (pc('Memory 64GB'), comm('DIMM A')), (pc('Memory 64GB'), comm('DIMM B')), (pc('NVMe drive'), comm('NVMe'));
INSERT INTO base_models (commodity_id, name) VALUES (comm('Server X1'), 'X1 gen1');
INSERT INTO base_model_requirements (base_model_id, part_class_id, expected_count) VALUES (1, pc('Memory 64GB'), 2), (1, pc('NVMe drive'), 1);
SELECT count(*) AS models_accepted_at_setup FROM (SELECT accept_model(r.base_model_id, r.part_class_id, m.commodity_id) FROM base_model_requirements r JOIN part_class_members m USING (part_class_id)) x;
UPDATE bins SET commodity_id = comm('C13 cable'), quantity = 2 WHERE id = 1;   -- 2 cables nobody has reserved

INSERT INTO commodities (name, tracking, enclosure_units) VALUES ('Rack 42U','serialized',42);
INSERT INTO bins (location_id) VALUES (2);                                      -- 9
INSERT INTO locations (kind,name,parent_id) VALUES ('rack_position','01',4);    -- 5
SELECT install_asset(receive_asset(comm('Rack 42U'),'rk1',9), p_location => 5);

\echo == T1 open a project paired with a Jira issue; say what it needs and what it builds
SELECT open_work_order('project', 'Row 7 build', NULL, 'Jira', 'DCOPS-101', 'https://jira.example/browse/DCOPS-101') AS wo;
INSERT INTO work_order_lines (work_order_id, commodity_id, part_class_id, quantity) VALUES
  (1, comm('Server X1'), NULL, 2), (1, NULL, pc('Memory 64GB'), 4), (1, NULL, pc('NVMe drive'), 2), (1, comm('C13 cable'), NULL, 10);
INSERT INTO work_order_targets (work_order_id, base_model_id, location_id) VALUES (1, 1, 4), (1, 1, 4);
SELECT item, needed, received, reserved_in_stock, kitted, staged, claimed, installed, shortfall FROM work_order_progress WHERE work_order_id = 1 ORDER BY line_id;
\echo == T2 receive under the project: everything received is held for it
SET app.work_order = '1';
UPDATE bins SET quantity = quantity + 10 WHERE id = 1;
SELECT receive_asset(comm('Server X1'),'s1',2), receive_asset(comm('Server X1'),'s2',2);
SELECT receive_asset(comm('DIMM A'),'a'||g,3) FROM generate_series(1,3) g;
SELECT receive_asset(comm('DIMM B'),'b1',4), receive_asset(comm('NVMe'),'n1',5), receive_asset(comm('NVMe'),'n2',5);
RESET app.work_order;
SELECT item, needed, received, reserved_in_stock, kitted, staged, claimed, installed, shortfall FROM work_order_progress WHERE work_order_id = 1 ORDER BY line_id;
SELECT target_id, stage FROM work_order_target_status WHERE work_order_id = 1 ORDER BY 1;
\echo == E1 break-fix cannot take what the project holds: loose stock, an asset, or with no work order at all
SELECT open_work_order('break_fix', 'Replace memory in an old host') AS wo;
UPDATE bins SET quantity = quantity - 3 WHERE id = 1;
SET app.actor = 'tina'; SET app.work_order = '2';
SELECT open_cart() AS cart;
SELECT pick_to_cart(1, 1, 2);
SELECT pick_to_cart(1, 1, 1);
SELECT asset_to_cart(aid('a3'), 1);
\echo == T3 borrow with approval from someone else; the loan shows as a shortfall on the project
SELECT borrow_reserved_stock(1, 1, 1, 'tina');
SELECT borrow_reserved_stock(1, 1, 1, 'wendy');
SELECT pick_to_cart(1, 1, 1);
SELECT borrow_reserved_asset(aid('a3'), 'Tina');
SELECT borrow_reserved_asset(aid('a3'), 'wendy');
SELECT asset_to_cart(aid('a3'), 1);
RESET app.work_order;
SELECT item, needed, reserved_in_stock, shortfall FROM work_order_progress WHERE work_order_id = 1 ORDER BY line_id;
\echo == T4 moving reserved stock to another bin keeps it reserved
SET app.actor = 'wendy'; SET app.work_order = '1';
SELECT transfer_stock(1, 6, 4) > 0 AS moved;
SELECT 'bin ' || bin_id || ' holds ' || quantity || ' for the project' FROM stock_reservations WHERE work_order_id = 1 AND quantity > 0 ORDER BY bin_id;
\echo == T5 wendy builds the kit: a cart opened under the project
SELECT open_cart() AS cart;
SELECT pick_to_cart(2, 1, 5), pick_to_cart(2, 6, 4);
SELECT asset_to_cart(aid(x), 2) FROM unnest(ARRAY['s1','s2','a1','a2','b1','n1','n2']) x;
SELECT item, reserved_in_stock, kitted, staged, claimed, installed, shortfall FROM work_order_progress WHERE work_order_id = 1 ORDER BY line_id;
\echo == T6 stage it for bob, then bob claims it in the hall
SELECT stage_cart(2, 'bob', 3);
SELECT item, kitted, staged, claimed FROM work_order_progress WHERE work_order_id = 1 ORDER BY line_id;
SET app.actor = 'bob';
SELECT claim_cart(2);
SELECT item, kitted, staged, claimed FROM work_order_progress WHERE work_order_id = 1 ORDER BY line_id;
\echo == T7 bob installs: targets go received, then installed or verified
SELECT assign_target_asset(1, aid('s1')), assign_target_asset(2, aid('s2'));
SELECT target_id, stage FROM work_order_target_status WHERE work_order_id = 1 ORDER BY 1;
SELECT install_asset(aid('s1'), aid('rk1'), 'U10'), install_asset(aid('s2'), aid('rk1'), 'U12');
SELECT install_asset(aid('a1'), aid('s1'), 'DIMM 1'), install_asset(aid('a2'), aid('s1'), 'DIMM 2'), install_asset(aid('n1'), aid('s1'), 'Bay 1');
SELECT install_asset(aid('b1'), aid('s2'), 'DIMM 1'), install_asset(aid('n2'), aid('s2'), 'Bay 1');
SELECT use_from_cart(2, comm('C13 cable'), 9, 'power for row 7');
SELECT item, needed, kitted, claimed, installed, shortfall FROM work_order_progress WHERE work_order_id = 1 ORDER BY line_id;
SELECT target_id, stage FROM work_order_target_status WHERE work_order_id = 1 ORDER BY 1;
\echo == E2 the project cannot close as done yet, and says why
SELECT work_order_blockers(1);
SELECT close_work_order(1);
\echo == T8 break-fix finishes: its cart must be empty first
SET app.actor = 'tina'; SET app.work_order = '2';
SELECT close_work_order(2);
SELECT use_from_cart(1, comm('C13 cable'), 3, 'old host'), asset_to_bin(aid('a3'), 3);
SELECT close_cart(1);
SELECT close_work_order(2);
SELECT id, state, closed_by FROM work_orders WHERE id = 2;
\echo == T9 the project gets its missing parts and closes on evidence
SET app.actor = 'bob'; SET app.work_order = '1';
SELECT reserve_asset(1, aid('a3'));
SELECT asset_to_cart(aid('a3'), 2), install_asset(aid('a3'), aid('s2'), 'DIMM 2');
UPDATE bins SET quantity = quantity + 1 WHERE id = 1;
SELECT pick_to_cart(2, 1, 1), use_from_cart(2, comm('C13 cable'), 1, 'power for row 7');
SELECT item, needed, received, installed, shortfall FROM work_order_progress WHERE work_order_id = 1 ORDER BY line_id;
SELECT target_id, stage FROM work_order_target_status WHERE work_order_id = 1 ORDER BY 1;
SELECT close_cart(2);
SELECT close_work_order(1);
SELECT id, kind, state, external_system, external_key FROM work_orders WHERE id = 1;
RESET app.work_order;
\echo == T10 everything done under the project is one query
SELECT kind, count(*) FROM movements WHERE work_order_id = 1 GROUP BY kind ORDER BY kind;
\echo == E3 closed work cannot be changed
INSERT INTO work_order_lines (work_order_id, commodity_id, quantity) VALUES (1, comm('C13 cable'), 1);
SELECT reserve_stock(1, 1, 1);
SELECT close_work_order(1);
\echo == T11 warn instead of block: force-close logs the open points and releases what was held
SET app.actor = 'wendy';
SELECT open_work_order('project', 'Small job') AS wo;
INSERT INTO work_order_lines (work_order_id, commodity_id, quantity) VALUES (3, comm('C13 cable'), 5);
UPDATE bins SET quantity = quantity + 5 WHERE id = 1;
SELECT reserve_stock(3, 1, 2);
SELECT reserve_stock(3, 1, 99);
SELECT close_work_order(3);
SELECT close_work_order(3, 'done', true);
SELECT note FROM movements WHERE work_order_id = 3 AND kind = 'work_order_closed';
SELECT 'still reserved for work order 3: ' || coalesce(sum(quantity), 0) FROM stock_reservations WHERE work_order_id = 3;
UPDATE bins SET quantity = quantity - 5 WHERE id = 1;
SELECT 'bin 1 now holds ' || quantity FROM bins WHERE id = 1;
\echo == T12 cancel; a duplicate ticket key is refused; state follows the ticket system
SELECT open_work_order('break_fix', 'Check host s2', aid('s2'), 'jira', 'DCOPS-205') AS wo;
SELECT open_work_order('audit', 'dup', NULL, 'jira', 'DCOPS-205');
SELECT link_work_order(4, 'ServiceNow', 'INC0012345');
SELECT 'work order 4 is now paired with ' || external_system || ' ' || external_key FROM work_orders WHERE id = 4;
SELECT set_work_order_state(4, 'in_progress');
SELECT set_work_order_state(4, 'done');
SELECT close_work_order(4, 'cancelled');
SELECT id, state FROM work_orders ORDER BY id;
