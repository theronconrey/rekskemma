# Running the tests

Needs PostgreSQL 16 server binaries, `psql`, and Python with the packages in
`app/requirements.txt`. The scripts start a throwaway database under
`/tmp/pgtest` as the `postgres` user, so run them as root on a scratch machine,
never on one that holds real records.

```bash
cd tests
for t in test_*.py; do ./pg.sh start && python3 $t; done    # test_screens.py takes --finish
./pg.sh start && ./test_install.sh       # the installer, updates, backup and restore
./run.sh review_test.sql                 # one database scenario, on a fresh database
./pg.sh stop
```

Each suite prints one `PASS` or `FAIL` line per check and ends `ALL PASSED`.
Only one throwaway database runs at a time, so run suites one after another.

## What is here

| | |
| --- | --- |
| `test_*.py` | The app, page by page and rule by rule, through a test client |
| `test_install.sh` | The installer with its system steps skipped, and a restore run as root |
| `*_test.sql` | Database scenarios, printed for reading. A line starting `ERROR` is a rule refusing a wrong move, which is what the scenario checks |
| `old-schemas/` | The schema at two earlier versions, to check that an updated database matches a new one |
| `seed_demo.py` | Demo data: a warehouse and three colo rooms with seven weeks of work. It dates what it writes in the past, so never load it into a database with real records |
| `fake_tickets.py` | A stand-in ticket service. Not part of rekskemma; never deploy it |
| `ticket_contract.py` | The checks a real ticket connector must pass, the same ones the stand-in passes |

| Scenario | Covers |
| --- | --- |
| `assets_test.sql` | Receiving, nesting, custody, vendors, disposal |
| `colo_test.sql` | Racks, servers, a switch, GPUs and drives through a colo |
| `san_test.sql` | Wipes in the rack, in a server and on the bench |
| `wipeflag_test.sql` | The per-room eradication switch |
| `swap_test.sql` | Remove, add and swap |
| `review_test.sql` | Repairs, reviews and their three exits, base models and their lineage |
| `wo_test.sql` | Project installs, reservation and closing on evidence |

## Seeing it with demo data

On a scratch machine:

```bash
pip install -r app/requirements.txt
cd tests && ./pg.sh start && python3 seed_demo.py
cd ../app && INVENTORY_DSN="host=/tmp/pgtest port=54329 dbname=postgres user=postgres" \
    INVENTORY_SECRET_KEY=dev flask --app app run
```

`INVENTORY_SECRET_KEY=dev` is for a scratch machine only; the installer makes a
real one. The first page is setup: make an account, then open the dashboard.

To try the job flow, run `python3 tests/fake_tickets.py --port 8770` and start
the app with `INVENTORY_TICKETS_URL=http://127.0.0.1:8770`. The stand-in has
sample tickets `DCOPS-101` to `DCOPS-104`.
