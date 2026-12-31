\pset pager off
SET app.actor = 'wendy';
INSERT INTO locations (kind,name) VALUES ('room','Colo cage 12');
INSERT INTO locations (kind,name,parent_id) VALUES ('row','Row A',1),('shelf','Spares',1);
SELECT count(*) FROM add_rack_positions(2, 1);   -- 4
INSERT INTO bins (location_id) SELECT 3 FROM generate_series(1,8);
INSERT INTO commodities (name, tracking, data_bearing, enclosure_units, height_units, manufacturer, part_number) VALUES
 ('Rack','serialized',false,42,NULL,'APC','AR3300'),('Server 4U','serialized',false,NULL,4,'Supermicro','SYS-421'),
 ('HDD 18TB','serialized',true,NULL,NULL,NULL,NULL),('GPU','serialized',false,NULL,NULL,'Nvidia','H1'),('NIC 100G','serialized',false,NULL,NULL,'Mellanox','CX6');
INSERT INTO part_classes (name) VALUES ('Drive 18TB'),('GPU'),('NIC');
INSERT INTO part_class_members VALUES (1,3),(2,4),(3,5);
INSERT INTO base_models (commodity_id, name) VALUES (2, 'gen1');
INSERT INTO base_model_requirements (base_model_id, part_class_id, expected_count) VALUES (1,1,2),(1,2,1);
\echo == 0 the base is set up with WD drives and the H1 GPU as its accepted models
SELECT accept_model(1, 1, 3, 'WD', 'WUH721818'), accept_model(1, 2, 4);
SELECT install_asset(receive_asset(1,'RK',1), p_location => 4);                                   -- 1
SELECT set_host_base(receive_asset(2,'SV-01',2), 1), set_host_base(receive_asset(2,'SV-02',2), 1); -- 2,3
SELECT receive_asset(3,'WD-'||g,3,'new',NULL,'WD','WUH721818') FROM generate_series(1,5) g;        -- 4..8
SELECT receive_asset(3,'SG-'||g,3,'new',NULL,'Seagate','ST18000NM') FROM generate_series(1,3) g;   -- 9..11
SELECT receive_asset(4,'GPU-'||g,4) FROM generate_series(1,3) g;                                  -- 12..14
SELECT receive_asset(5,'NIC-1',5) AS nic;                                                         -- 15
SELECT set_host_base(receive_asset(2,'SV-03',2), 1);                                              -- 16
SELECT receive_asset(3,'WD-6',3,'new',NULL,'WD','WUH721818'), receive_asset(3,'WD-7',3,'new',NULL,'WD','WUH721818'); -- 17,18
SELECT receive_asset(5,'NIC-2',5), receive_asset(4,'GPU-4',4);                                    -- 19,20
SELECT receive_asset(3,'TS-1',3,'new',NULL,'Toshiba','MG09'), receive_asset(3,'HT-1',3,'new',NULL,'Hitachi','HUH72');  -- 21,22
-- d(host, pattern, decision, ...): a decision for each difference whose wording matches the pattern
CREATE FUNCTION d(p_host bigint, VARIADIC p text[]) RETURNS jsonb LANGUAGE sql AS $$
  SELECT coalesce(jsonb_object_agg(x.diff_key, p[i + 1]), '{}') FROM generate_series(1, array_length(p, 1), 2) i
  JOIN host_differences x ON x.asset_id = p_host AND x.line LIKE p[i] $$;
CREATE FUNCTION rid(p_host bigint) RETURNS bigint LANGUAGE sql AS $$ SELECT id FROM host_reviews WHERE host_asset_id = p_host AND state = 'open' $$;
CREATE VIEW st AS SELECT serial, commissioned, out_of_fingerprint AS out_of_fp, base, open_review_id AS review, replacement_request_id AS replace_req, difference FROM host_fingerprint_status ORDER BY host_asset_id;
CREATE VIEW rv AS SELECT r.id, h.serial AS host, r.state, r.found, r.opened_by, r.recommended_by AS rec_by, r.decided_by FROM host_reviews r JOIN assets h ON h.id = r.host_asset_id ORDER BY r.id;
SET app.actor = 'bob';
\echo == 1 BUILD both servers: missing parts while building open no review; a full match commissions the host
SELECT install_asset(2, 1, p_unit => 10), install_asset(3, 1, p_unit => 14), install_asset(16, 1, p_unit => 18);
SELECT install_asset(4, 2, 'Bay 1');
SELECT * FROM st;
SELECT install_asset(5, 2, 'Bay 2'), install_asset(12, 2, 'PCIe 1');
SELECT install_asset(6, 3, 'Bay 1'), install_asset(7, 3, 'Bay 2'), install_asset(13, 3, 'PCIe 1');
SELECT install_asset(17, 16, 'Bay 1'), install_asset(18, 16, 'Bay 2'), install_asset(20, 16, 'PCIe 1');
SELECT * FROM st;
SELECT count(*) AS reviews_so_far FROM host_reviews;
SELECT open_cart() AS cart;
SELECT asset_to_cart(8,1), asset_to_cart(9,1), asset_to_cart(10,1), asset_to_cart(11,1), asset_to_cart(14,1), asset_to_cart(15,1), asset_to_cart(19,1), asset_to_cart(21,1), asset_to_cart(22,1);
\echo == 2 REPAIR: WD drive swapped for the same model. Fingerprint maintained, no review
SELECT swap_asset(4, 8, p_condition => 'faulty') AS change;
SELECT * FROM rv;
\echo == 3 FIRST WD to Seagate swap on SV-01: a remove and an add, and a review opens by itself
SELECT swap_asset(5, 9) AS change;
SELECT * FROM rv;
\echo == 4 EXIT 1, compatible part, no new base model. AI recommends; the AI account cannot decide; a person does
SET app.actor = 'ai-reviewer';
SELECT recommend_review(1, d(2, '%new model%', 'accept_model'), 'Same capacity and interface; SMART clean after install');
SELECT decide_review(1, d(2, '%new model%', 'accept_model'));
SET app.actor = 'olga';
SELECT decide_review(1, '{}');
SELECT decide_review(1, '{"model:1:nonsense": "accept_model"}');
SELECT decide_review(1, d(2, '%new model%', 'accept_model'), 'validated on SV-01') AS closed;
SELECT * FROM rv;
SELECT b.name AS base, pc.name AS class, am.model_key, am.accepted_by, am.review_id FROM accepted_models am JOIN part_classes pc ON pc.id = am.part_class_id JOIN base_models b ON b.id = am.base_model_id ORDER BY 1, 2, 3;
SET app.actor = 'bob';
\echo == 5 SECOND WD to Seagate swap, on another host of the same base: now a repair, no review
SELECT swap_asset(6, 10) AS change;
SELECT count(*) AS reviews FROM host_reviews;
\echo == 6 EXIT 3, rejected. A NIC is added to SV-02. It is a count change, so exit 1 is refused; a rejection needs a note or a link
SELECT install_asset(15, 3, 'PCIe 2');
SELECT * FROM rv WHERE id = 2;
SET app.actor = 'olga';
SELECT decide_review(2, d(3, '%NIC%', 'accept_model'));
SELECT decide_review(2, d(3, '%NIC%', 'reject'));
SELECT decide_review(2, d(3, '%NIC%', 'reject'), p_link => 'https://tickets.example/DCOPS-200') AS closed;
SET app.actor = 'bob';
SELECT * FROM st;
SELECT id, review_id, wanted, note, link, state FROM replacement_requests;
\echo == 6a touching the host again does not open a second review for what was already rejected
SELECT host_review_check(3);
SELECT count(*) AS reviews FROM host_reviews;
\echo == 6b taking the NIC back out closes the replacement request
SELECT asset_to_cart(15, 1);
SELECT * FROM st WHERE serial = 'SV-02';
SELECT id, state, closed_at IS NOT NULL AS closed FROM replacement_requests;
\echo == 6c EXIT 2, compatible, new base model. The NIC goes back in. A base needs a name; then SV-02 moves to "gen1 with NIC"
SELECT install_asset(15, 3, 'PCIe 2');
SET app.actor = 'olga';
SELECT decide_review(rid(3), d(3, '%NIC%', 'base_model'));
SELECT decide_review(rid(3), d(3, '%NIC%', 'base_model'), 'approved for storage nodes', p_new_base => 'gen1 with NIC') AS closed;
SET app.actor = 'bob';
SELECT * FROM st;
SELECT id, name, parent, hosts, counts_changed, models_added FROM base_model_lineage ORDER BY id;
\echo == 6d SWITCH TO. SV-03 gets a NIC too. The system finds the base that already describes it; making another is refused
SELECT install_asset(19, 16, 'PCIe 2');
SELECT b.name AS matching_base FROM matching_bases(16) m JOIN base_models b ON b.id = m;
SET app.actor = 'olga';
SELECT decide_review(rid(16), d(16, '%NIC%', 'base_model'), p_new_base => 'gen1 NIC again');
SELECT decide_review(rid(16), d(16, '%NIC%', 'base_model'), p_switch_to => 1);
SELECT decide_review(rid(16), d(16, '%NIC%', 'base_model'), p_switch_to => 2) AS closed;
SET app.actor = 'bob';
SELECT * FROM st;
\echo == 7 JUST A REMOVE: a GPU comes out of SV-01. Review opens. Putting the same model back closes it as restored
SELECT asset_to_cart(12, 1);
SELECT id, host, state, found FROM rv WHERE host = 'SV-01' ORDER BY id DESC LIMIT 1;
SELECT install_asset(14, 2, 'PCIe 1');
SELECT id, host, state, found FROM rv WHERE host = 'SV-01' ORDER BY id DESC LIMIT 1;
\echo == 8 JUST A REMOVE, accepted: SV-01 runs without its GPU, so it moves to a base model that says so
SELECT asset_to_cart(14, 1);
SET app.actor = 'olga';
SELECT decide_review(rid(2), d(2, '%GPU%', 'base_model'), 'GPU moved to another project', p_new_base => 'gen1 no GPU') AS closed;
SET app.actor = 'bob';
SELECT * FROM st;
\echo == 9 TWO DIFFERENCES, TWO DECISIONS. SV-03: a Toshiba drive goes in and the GPU comes out. The drive is accepted, the missing GPU is not
SELECT swap_asset(17, 21) AS change;
SELECT asset_to_cart(20, 1);
SELECT line FROM host_differences WHERE asset_id = 16 ORDER BY 1;
SET app.actor = 'olga';
SELECT decide_review(rid(16), d(16, '%new model%', 'accept_model'), 'only half decided');
SELECT decide_review(rid(16), d(16, '%new model%', 'accept_model', '%GPU%', 'reject'), 'this platform needs its GPU') AS closed;
SET app.actor = 'bob';
SELECT review_id, found, decision FROM review_decisions WHERE review_id = (SELECT max(id) FROM host_reviews) ORDER BY 2;
SELECT * FROM st WHERE serial = 'SV-03';
SELECT id, wanted, note, state FROM replacement_requests ORDER BY id;
SELECT install_asset(20, 16, 'PCIe 1');
SELECT * FROM st WHERE serial = 'SV-03';
\echo == 9b A REJECTED MODEL IS REMEMBERED. Hitachi drive into SV-02, rejected. The next fitter is warned; the work is still allowed and reviewed
SELECT swap_asset(7, 22) AS change;
SET app.actor = 'olga';
SELECT decide_review(rid(3), d(3, '%new model%', 'reject'), 'firmware fault on this drive family') AS closed;
SET app.actor = 'bob';
SELECT swap_asset(22, 7) AS change;
SELECT serial, replace_req, difference FROM st WHERE serial = 'SV-02';
SELECT rejected_model_warning(16, 22) IS NOT NULL AS warned_on_same_base, rejected_model_warning(2, 22) IS NOT NULL AS warned_on_other_base, rejected_model_warning(16, 7) IS NOT NULL AS warned_for_wd;
SELECT swap_asset(18, 22) AS change;
SELECT id, host, state, found FROM rv WHERE host = 'SV-03' ORDER BY id DESC LIMIT 1;
\echo == 9c a lead can change their mind: accepting the model later clears the rejection
SET app.actor = 'olga';
SELECT decide_review(rid(16), d(16, '%new model%', 'accept_model'), 'fixed in firmware 2.1') AS closed;
SET app.actor = 'bob';
SELECT count(*) AS rejected_models_left FROM rejected_models;
\echo == 10 every base model, where it came from and how many hosts are on it
SELECT id, name, parent, hosts, counts_changed, models_added FROM base_model_lineage ORDER BY id;
\echo == 10b what changed in each host
SELECT h.serial AS host, c.kind, ro.serial AS removed, c.removed_model, ao.serial AS added, c.added_model
FROM host_changes c JOIN assets h ON h.id = c.host_asset_id LEFT JOIN assets ro ON ro.id = c.removed_asset_id LEFT JOIN assets ao ON ao.id = c.added_asset_id
WHERE c.change_id IS NOT NULL OR c.at > (SELECT min(opened_at) FROM host_reviews) ORDER BY c.at, c.change_id, c.kind DESC;
\echo == 10c the review trail
SELECT actor, kind, note FROM movements WHERE kind LIKE 'review%' OR kind LIKE 'model_%' OR kind LIKE 'replacement%' OR kind = 'base_model_created' ORDER BY id;
\echo == 11 the person whose change opened a review cannot decide it, unless the installation allows it
SELECT asset_to_cart(13, 1);
SELECT decide_review(rid(3), d(3, '%GPU%', 'reject'), 'my own change');
UPDATE settings SET value = 'true' WHERE key = 'allow_self_review';
SELECT decide_review(rid(3), d(3, '%GPU%', 'reject'), 'one-person site') AS closed;
SELECT id, host, state, opened_by, decided_by FROM rv WHERE id = (SELECT max(id) FROM host_reviews);
\echo == 12 AN ENGINEER CONFIRMS A STEP. Base models a lead proposed are provisional; whoever proposed a step cannot confirm it
SELECT from_base_model, to_base_model, proposed_by, hosts, parts_changed, models_added FROM steps_waiting ORDER BY 2;
SET app.actor = 'olga';
SELECT confirm_step(1, 2);
SET app.actor = 'erin';
SELECT confirm_step(1, 2, 'second uplink is a supported build');
SELECT name, status FROM base_models ORDER BY id;
\echo == 13 THE SAME CHANGE ON ANOTHER HOST NOW NEEDS NO REVIEW. SV-04 is built on gen1, then gets a NIC: it moves to "gen1 with NIC" by itself
SET app.actor = 'wendy';
SELECT set_host_base(receive_asset(2,'SV-04',2), 1);                                              -- 23
SELECT receive_asset(3,'WD-8',3,'new',NULL,'WD','WUH721818'), receive_asset(3,'WD-9',3,'new',NULL,'WD','WUH721818'), receive_asset(4,'GPU-5',4), receive_asset(5,'NIC-3',5); -- 24..27
SET app.actor = 'bob';
SELECT install_asset(23, 1, p_unit => 22), install_asset(24, 23, 'Bay 1'), install_asset(25, 23, 'Bay 2'), install_asset(26, 23, 'PCIe 1');
SELECT count(*) AS reviews_before FROM host_reviews;
SELECT install_asset(27, 23, 'PCIe 2');
SELECT count(*) AS reviews_after FROM host_reviews;
SELECT * FROM st WHERE serial = 'SV-04';
SELECT actor, kind, note FROM movements WHERE asset_id = 23 AND kind IN ('review_followed', 'host_base_set') ORDER BY id;
\echo == 13b the way back is its own step: taking the NIC out again is reviewed, switched back by a lead, then confirmed
SELECT asset_to_cart(27, 1);
SET app.actor = 'olga';
SELECT decide_review(rid(23), d(23, '%NIC%', 'base_model'), p_switch_to => 1) AS closed;
SET app.actor = 'erin';
SELECT confirm_step(2, 1);
SET app.actor = 'bob';
\echo == 13c UNDER A JOB the change is complete when the job closes: a review opens meanwhile, then closes as followed
SELECT set_config('app.work_order', open_work_order('break_fix', 'Add an uplink to SV-04', 23)::text, false) AS work_order;
SELECT install_asset(27, 23, 'PCIe 2');
SELECT id, host, state, found FROM rv WHERE host = 'SV-04' ORDER BY id DESC LIMIT 1;
SELECT close_work_order(current_work_order(), 'done', true);
SELECT set_config('app.work_order', '', false);
SELECT id, host, state, found FROM rv WHERE host = 'SV-04' ORDER BY id DESC LIMIT 1;
SELECT * FROM st WHERE serial = 'SV-04';
\echo == 14 AN ENGINEER REJECTS A STEP: a revert. SV-01 goes back to gen1 and has to get its GPU back; the base model is retired
SET app.actor = 'erin';
SELECT reject_step(1, 3, NULL);
SELECT h.serial AS reverted FROM reject_step(1, 3, 'this chassis is not supported without a GPU') x JOIN assets h ON h.id = x;
SELECT * FROM st WHERE serial = 'SV-01';
SELECT id, host, state FROM rv WHERE host = 'SV-01' ORDER BY id DESC LIMIT 1;
SELECT q.id, h.serial AS host, q.wanted, q.note, q.state FROM replacement_requests q JOIN assets h ON h.id = q.host_asset_id WHERE q.state = 'open' ORDER BY q.id;
SELECT name, status, retired_at IS NOT NULL AS retired FROM base_models ORDER BY id;
\echo == 14b a rejected step is remembered: a lead cannot propose the same change again
SET app.actor = 'bob';
SELECT request_review(2) > 0 AS review_asked_for;
SET app.actor = 'olga';
SELECT decide_review(rid(2), d(2, '%GPU%', 'base_model'), p_new_base => 'gen1 GPU-less');
\echo == 15 ONE PERSON DOES EVERY JOB: with the setting on, a base model is confirmed at once
UPDATE settings SET value = 'true' WHERE key = 'confirm_own_base_models';
SET app.actor = 'bob';
SELECT asset_to_cart(25, 1);
SELECT decide_review(rid(23), d(23, '%Drive%', 'base_model'), p_new_base => 'gen1 with NIC, one drive') AS closed;
SELECT name, status FROM base_models WHERE name LIKE '%one drive';
SELECT fb.name AS from_base, tb.name AS to_base, s.status, s.proposed_by, s.decided_by FROM base_model_steps s JOIN base_models fb ON fb.id = s.from_base_model_id JOIN base_models tb ON tb.id = s.to_base_model_id ORDER BY s.proposed_at;
