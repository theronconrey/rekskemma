# Loading an existing fleet

As of 28 December 2026. The loader is built and tested on made-up data. It has
not yet loaded a real fleet.

rekskemma has no importer for any particular CMDB, DCIM tool or spreadsheet.
It reads one intake format, described here. An AI assistant, or a person,
turns whatever a company has into that format. A person then reads the
loader's report and approves the load.

**If you are an AI assistant doing this translation:** this file is your whole
brief. You do not need the database schema and you get no access to the
database. Produce the four files below and a `notes.md`, and nothing else.

## The six rules

1. **Never invent a value.** No made-up serials, models, counts or places. Leave
   the field empty and say so in `notes.md`.
2. **Record what is there today,** not what was ordered or what should be there.
   The fleet is accepted as found.
3. **One row, one physical thing.** A serial that appears twice in the source is
   a problem to report, not two rows to write.
4. **Keep the tag an item already carries.** It stays the item's identifier in
   rekskemma: what people type or scan to find it. Never make one up.
5. **Keep the source's own key** for every row in `ref`, so each row can be
   traced back.
6. **When the source is unclear, do not guess.** Put the row in `notes.md` under
   "Could not place" with the reason.

## What rekskemma means by each word

| Word | Meaning |
| --- | --- |
| Room | A space with its own door and rules: a colo cage or suite, a warehouse, a stock room. The top of every place |
| Row, section, shelf | Places inside a room, in that order. Any of them may be left out |
| Rack position | A marked spot on the floor in a row, where one rack stands. It is a place, not hardware |
| Rack | The enclosure itself. It is an asset, standing at a rack position |
| Host | Hardware that holds parts and is checked against an expectation: a server, a switch, a storage shelf |
| Part | A serialized item that goes inside a host: a drive, a memory module, a CPU, a GPU, a network card, a power supply |
| Loose stock | Items counted, not serialized: cables, rails, screws, blanks |
| Model | One kind of item, from one maker, with one part number |
| Part class | What a part must be functionally, such as "64 GB DDR5 RDIMM". Several models can share a class |
| Base model | What one kind of host is expected to contain. **Do not write these.** The loader works them out from what each host holds |

## The files

Four CSV files, UTF-8, comma separated, with a header row. Use exactly these
column names. Leave a field empty when it does not apply; do not write `n/a`,
`null` or `-`. Yes or no fields take `yes` or `no`.

A place is written as a path from its room, with ` / ` between the parts:
`Colo A cage 1 / Row 3 / 07`.

### 1. `locations.csv`: every place

| Column | Required | Meaning |
| --- | --- | --- |
| `kind` | yes | `room`, `row`, `section`, `shelf` or `rack_position` |
| `path` | yes | The full path. Everything before the last ` / ` must be another row in this file |
| `wipe_required` | rooms only | `yes` if data must be eradicated before a drive leaves this room, `no` if not. Empty means `yes` |

- A rack position must sit directly in a row.
- Loose stock and parts in stock sit on a shelf. If the source only says
  "stock room", make one shelf in it and say so in `notes.md`.

### 2. `models.csv`: the catalogue

One row per kind of item found anywhere in the other files.

| Column | Required | Meaning |
| --- | --- | --- |
| `model` | yes | A name for this kind of item, unique in this file. Maker and part number make a good one |
| `kind` | yes | `rack`, `host`, `part` or `loose` |
| `manufacturer` | if known | The maker |
| `part_number` | if known | The maker's part number, as printed on the item |
| `part_class` | parts only | What the part is functionally. Leave empty if you are not sure two models are equivalent |
| `data_bearing` | parts | `yes` if it can hold data. Every drive is `yes` |
| `rack_units` | racks | The rack's capacity, such as `42` |
| `height_units` | hosts | How many units the host takes up, such as `2` |

- Two models are the same only when maker and part number both match. A
  different capacity, speed or revision is a different model.
- Giving two models the same `part_class` says one can stand in for the other.
  That is a claim an engineer will have to stand behind. When in doubt leave it
  empty: the loader then gives the model a class of its own.

### 3. `assets.csv`: every serialized thing

One row per rack, host and part.

| Column | Required | Meaning |
| --- | --- | --- |
| `ref` | yes | The source's own key for this row, unique in this file: a database key, the tag, or the serial if there is nothing else. Used only to link rows in these files |
| `tag` | if it has one | The asset tag on the item's label. It becomes the item's identifier and must be unique. Leave empty for an item with no tag, which is common for parts; rekskemma then gives it one |
| `model` | yes | A `model` from `models.csv` |
| `serial` | if known | The maker's serial. Never invented |
| `vendor` | no | Only when the item was bought under a different name from its maker |
| `vendor_model` | no | The vendor's own name for it, with `vendor` |
| `condition` | no | `new`, `used`, `tested` or `faulty`. Empty means `used` |
| `owner` | no | The team that answers for it |
| `at` | racks | The path of the rack position it stands at |
| `inside` | hosts, parts | The `ref` of the rack or host it is installed in |
| `slot` | no | Where inside: `Bay 4`, `DIMM A1`, `PSU 2`. Two items cannot share a slot in one host |
| `start_unit` | hosts in a rack | The lowest unit the host occupies, counted from 1 |
| `shelf` | items in stock | The path of the shelf it is stored on |
| `bin` | no | A label for the bin on that shelf, such as `07` |

Each row has exactly one of `at`, `inside` or `shelf`.

### 4. `stock.csv`: loose stock

| Column | Required | Meaning |
| --- | --- | --- |
| `model` | yes | A `loose` model from `models.csv` |
| `shelf` | yes | The path of the shelf |
| `bin` | no | A label for the bin |
| `quantity` | yes | A whole number, counted today |

A bin holds one model. Two models on the same shelf need two bin labels.

### 5. `notes.md`: what you did

Written for the person who approves the load. Use these headings:

- **Sources.** Each file or system you read, and its date.
- **Mapping.** Which source field became which column.
- **Assumptions.** Every place you chose between two readings.
- **Part classes.** Each class you assigned to more than one model, and why.
- **Could not place.** Every source row left out, with the reason.
- **Counts.** Rows read from each source, and rows written to each file.

## What usually maps to what

| In the source | Here |
| --- | --- |
| Site, data hall, cage, suite, room | `room` |
| Aisle, row, pod | `row` |
| Cabinet, rack, as a location | A `rack_position`, plus a `rack` asset standing at it |
| U position, RU, elevation | `start_unit` |
| Device, CI, server, node, chassis, switch | A `host` |
| Component, FRU, child CI, module | A `part`, with `inside` set to its host |
| Asset tag, barcode label | `tag` |
| CI id, device id, database key | `ref` |
| SKU, MPN, manufacturer part number | `part_number` |
| Hostname, IP address, operating system, status | Not loaded. rekskemma records hardware, not what runs on it |

## Traps

- **A rack is two things.** The spot on the floor is a place; the enclosure is an
  asset. Most sources have only one record. Write both.
- **A tag is not a serial.** The tag is the label the company put on. The serial
  is the maker's. Do not copy one into the other.
- **A tag that appears twice.** Report both rows under "Could not place".
- **A serial that appears twice.** Report it under "Could not place". Do not pick
  one.
- **A part with no host.** If the source does not say what it is in, it is not
  installed. Put it on a shelf only if the source says where it is; otherwise
  report it.
- **A host listed without its parts.** Load the host. Its base model will be
  empty, and `notes.md` must say how many hosts are like this.
- **Parts inside parts.** A drive in a carrier in a server: put the drive
  `inside` the server. rekskemma compares a host on the parts directly in it.
- **Things that have left.** Items sold, scrapped or away at a vendor are not
  loaded. List them in `notes.md`.
- **Things in transit.** There are no carts in a first load. An item between
  places goes where it will be put down.
- **Counts that are estimates.** A `quantity` is a count. If the source says
  "about 200", report it and leave the row out.
- **Units counted from the top.** `start_unit` counts from the bottom, from 1.

## A small example

The files in [`example/`](example/) describe one cage and one stock room: a
rack, two servers of the same model with their parts, a spare drive and some
cables. The two servers differ by one memory module, so the loader would
propose two base models for an engineer to look at.

## Checking and loading

The loader is `app/fleet_load.py`. The installer puts a short command for it at
`/opt/rekskemma/fleet-load`. Put the four files in a folder the service account
can read, such as one under `/tmp`.

```
sudo /opt/rekskemma/fleet-load check /tmp/fleet
sudo /opt/rekskemma/fleet-load load /tmp/fleet --as NAME
```

1. **Check.** It reads the files as a whole and lists every row it refuses, with
   the file, the line and the reason. Nothing is written. Run it as often as
   needed while the files are being corrected.
2. **Report.** It says what it would create: places, models, racks, hosts,
   parts and stock, each distinct set of contents it found per host model, and
   each part class shared by more than one model.
3. **Approve.** A person reads the report and `notes.md`, and decides.
4. **Load.** `load` runs the check again and stops if anything is refused. Then
   it writes everything through the same rules as every other change, in one
   step that either finishes or leaves nothing behind. `NAME` is the account the
   load is recorded against. The database must be empty.
5. **Sort.** Each distinct set of contents is now a base model named
   `As found 01`, `As found 02` and so on, and every host matches its own. An
   engineer sorts them, with AI proposing which belong together.

What a load leaves behind:

- **Tags.** An item keeps the tag it carries. An item with none is given one.
- **History.** Each item is recorded as received and then put in its place, on
  the day of the load. No earlier history is loaded.
- **An intake place.** Installed items pass through one bin in a room named
  `Fleet load intake`. It is retired at the end and stays in the history.
- **A faulty part found in a host** is loaded where it is and marked faulty.

A first load only. It does not update a database that already has records.
