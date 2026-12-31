"""A small fleet for the app tests: a rack, two servers on one base model
(2 drives and 1 GPU each, WD drives accepted), and spares in bins."""
import psycopg

SEED = """
SET app.actor = 'wendy';
INSERT INTO locations (kind,name) VALUES ('room','Colo cage 12');
INSERT INTO locations (kind,name,parent_id) VALUES ('row','Row A',1),('shelf','Spares',1);
SELECT count(*) FROM add_rack_positions(2, 1);
INSERT INTO bins (location_id) SELECT 3 FROM generate_series(1,6);
INSERT INTO commodities (name, tracking, data_bearing, enclosure_units, height_units, manufacturer, part_number) VALUES
 ('Rack','serialized',false,42,NULL,'APC','AR3300'),('Server 4U','serialized',false,NULL,4,'Supermicro','SYS-421'),
 ('HDD 18TB','serialized',true,NULL,NULL,NULL,NULL),('GPU','serialized',false,NULL,NULL,'Nvidia','H1'),
 ('NIC 100G','serialized',false,NULL,NULL,'Mellanox','CX6');
INSERT INTO part_classes (name) VALUES ('Drive 18TB'),('GPU'),('NIC');
INSERT INTO part_class_members VALUES (1,3),(2,4),(3,5);
INSERT INTO base_models (commodity_id, name) VALUES (2, 'gen1');
INSERT INTO base_model_requirements (base_model_id, part_class_id, expected_count) VALUES (1,1,2),(1,2,1);
SELECT accept_model(1, 1, 3, 'WD', 'WUH721818'), accept_model(1, 2, 4);
SELECT install_asset(receive_asset(1,'RK-1',1), p_location => 4);
SELECT set_host_base(receive_asset(2,'SV-01',2), 1), set_host_base(receive_asset(2,'SV-02',2), 1);
SELECT install_asset(2, 1, p_unit => 10), install_asset(3, 1, p_unit => 14);
SELECT install_asset(receive_asset(3,'WD-1',3,'new',NULL,'WD','WUH721818'), 2, 'Bay 1'),
       install_asset(receive_asset(3,'WD-2',3,'new',NULL,'WD','WUH721818'), 2, 'Bay 2'),
       install_asset(receive_asset(4,'GPU-1',4), 2, 'PCIe 1');
SELECT install_asset(receive_asset(3,'WD-3',3,'new',NULL,'WD','WUH721818'), 3, 'Bay 1'),
       install_asset(receive_asset(3,'WD-4',3,'new',NULL,'WD','WUH721818'), 3, 'Bay 2'),
       install_asset(receive_asset(4,'GPU-2',4), 3, 'PCIe 1');
SELECT receive_asset(3,'WD-5',3,'new',NULL,'WD','WUH721818'), receive_asset(3,'SG-1',3,'new',NULL,'Seagate','ST18000NM'),
       receive_asset(4,'GPU-3',4), receive_asset(5,'NIC-1',5);
"""


def load(dsn):
    with psycopg.connect(dsn, autocommit=True) as conn:
        for statement in [s for s in SEED.split(";\n") if s.strip()]:
            conn.execute(statement)
