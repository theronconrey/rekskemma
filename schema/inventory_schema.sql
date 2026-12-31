-- Data center commodity inventory: PostgreSQL schema
--
-- Rules enforced here, in the database:
--   * A bin holds one type of commodity (a single commodity_id column).
--   * A bin's commodity can only change while the bin is empty.
--   * Quantity can never go negative.
--   * A bin can only be retired ("deleted") when it is empty.
--   * A location can only be retired when it has no active bins or children.
--   * Nothing is hard-deleted and IDs are never reused.
--   * Position is local: a bin knows its location, a location knows its parent.
--   * Hierarchy: room > row > section > shelf > bin.
--     Levels may be skipped (a shelf directly in a room) but never inverted.
--   * Racks: a row is laid out as rack positions (a location kind, any number per
--     row; add_rack_positions() adds them). A rack enclosure is an asset that stands
--     at one rack position, one enclosure per position. Rack-mounted devices go
--     inside the enclosure at a rack unit; they must fit and must not overlap.
--     A room can hold rows of rack positions and inventory shelves side by side.
--   * Leaving is a transfer to a location too: a top-level 'external' location for
--     each vendor, resale channel, recycler or destruction point. An asset sent
--     there, and everything installed inside it, is on record at that location.
--   * Bins sit only on shelves, any number per shelf. The bin is the position:
--     its slot on the shelf is the optional bins.position text.
--   * Every change is written to an append-only movements log.
--   * Stock moves between bins (same room or different rooms) through
--     transfer_stock(from_bin, to_bin, qty): both sides change together or
--     not at all, and the two log rows share a transfer_id.
--   * Carts: a cart is a logical container with one kind and one rule set.
--     It holds any mix of commodity types and always has one person
--     responsible for it. Only that person can pick into it, put stock away
--     from it into bins, use parts from it on a job, stage it or close it.
--   * Responsibility for a cart moves in two tracked steps:
--       stage_cart() - the responsible person marks it ready to hand over,
--                      optionally for a named technician and with the room
--                      it is headed for. They are still responsible for it.
--       claim_cart() - the receiver takes it and becomes responsible.
--     Between the two the cart is 'staged': its contents are frozen, so what
--     is claimed is exactly what was staged. Whoever staged it can claim it
--     back. Building a cart for someone else is the same thing: fill it,
--     stage it for them, they claim it.
--     Functions: open_cart(), pick_to_cart(), put_away(), use_from_cart(),
--     stage_cart(), claim_cart(), close_cart(). Stock in a cart is still
--     counted (see the commodity_totals view), so nothing vanishes in transit.
--
--   * Serialized assets: a commodity is tracked either by quantity or by
--     serial number. A serialized commodity is the model; each physical item
--     is an asset with its own permanent asset tag, the maker's serial number,
--     a condition grade and an optional owner.
--   * An asset is in exactly one place: a bin, a cart, installed (inside
--     another asset, or directly at a location), out with a vendor, or
--     disposed of. Installation nests: drive in server in rack.
--   * Bins and carts count serialized items the same way as loose stock, so
--     every existing rule still holds for them: one type per bin, a bin
--     retires only when empty, a staged cart is frozen, totals add up.
--     Serialized stock can only move one item at a time, by asset tag.
--   * A faulty asset cannot be installed.
--   * Changing what a host holds is a remove, an add, or both. A swap for the
--     same model (vendor and vendor model), or for a model already accepted for
--     the host's base, is a repair: the fingerprint is maintained and nothing is
--     reviewed. Anything else that takes a host away from its fingerprint (a
--     different model, an add, a remove) opens a review by itself. AI or a person
--     may recommend; a different person decides, and not the person whose
--     change opened it (settings.allow_self_review relaxes that for a site
--     where one person does every job). Each difference gets its own decision:
--       1. compatible, same base model: the model is accepted for every host
--          on that base
--       2. compatible, different base model: the host moves to a base model
--          that describes it, an existing one that matches or a new one
--       3. rejected, with a note or ticket link: a replacement request opens
--          and stays open until the host is put back; a rejected model is
--          remembered and warned about
--     Putting the host back closes an undecided review as restored.
--   * A base model a lead proposes is provisional, and so is the step that led to
--     it (base_model_steps). An engineer confirms or rejects the step. Confirmed,
--     the change is approved: any host on the first base model that makes the
--     same change moves to the second by itself, with no review, when the change
--     is complete (at once, or when the work order it was made under closes).
--     Rejected, with a reason, it is a revert: the hosts go back, each gets a
--     replacement request, and the step cannot be proposed again.
--     settings.confirm_own_base_models skips the provisional stage where one
--     person does every job. Functions: confirm_step(), reject_step().
--     View: steps_waiting.
--     Views: host_changes, host_differences, host_fingerprint_status,
--     base_model_lineage. Functions: decide_review(), recommend_review(),
--     request_review(), matching_bases(), rejected_model_warning().
--   * Data-bearing assets (and anything with one installed inside) cannot
--     leave for a vendor until sanitized. They are disposed of either after
--     sanitization, or by destruction with a named second person as witness.
--     The wipe is recorded on the drive wherever it is: in a server in the rack,
--     in a server out of the rack, in a bin or in a cart. Only the drive's state
--     decides whether it, or a server holding it, may leave. The record lapses
--     when the drive next goes into service in a rack.
--   * The data eradication requirement is switched on or off per room (colo) with
--     locations.wipe_required, on by default. Where it is off, data-bearing assets
--     leaving from that room need no wipe and no destruction witness; the log notes
--     that they left unwiped. An asset on a cart counts as in the room it was last
--     placed in.
--   * What the hardware reports about itself goes in asset_observations; the
--     asset_discrepancies view lists where that disagrees with the records.
--     Records are never overwritten by a scan.
--   * A work reference (ticket or order number) is stored on every log entry
--     made while it is set:  SET LOCAL app.reference = 'TICKET-123';
--     Functions: receive_asset(), asset_to_bin(), asset_to_cart(),
--     install_asset(), send_asset_out(), return_asset(), sanitize_asset(),
--     set_asset_condition(), set_asset_owner(), dispose_asset().
--   * Fingerprints: what a host should contain, compared with what is installed.
--     Drift is a state to classify, not an error.
--       - The expectation is the host's base model, and nothing else: an exact
--         count of each part class, plus the models (vendor and vendor model)
--         accepted for that class on the base. There are no ranges and no
--         host-only exceptions. A host that legitimately differs moves to a
--         base model that says so, so every difference in the fleet has a name.
--       - Base models form a lineage: a base made from a review has the base
--         the host came from as its parent.
--     Views: host_expected, host_drift (within, below, above, unplanned,
--     new_model), host_differences. Function: set_host_base().
--   * Accounts: local accounts with a password, stored only as a salted hash the
--     app makes. The first account is made at setup and administers. Only an
--     administrator adds accounts, switches them off, resets passwords and
--     changes settings, and each of those goes on the log. An account is
--     switched off, never deleted, so its name stays on what it did. There is
--     always one administrator who can sign in. Functions: create_account(),
--     set_account(), set_account_password(), set_setting().
--   * schema_version says which changes a database has had. An older database is
--     brought up by the files in schema/migrations/, in order.
--   * Work orders: a record of work (break-fix, project install, receiving,
--     decommission, audit) that can stand alone or be paired with an issue in
--     an outside ticket system. It holds no copy of hardware facts.
--       - While  SET LOCAL app.work_order = '<id>'  is in effect, every log
--         entry is linked to it.
--       - A project lists what it needs (lines) and what it builds (targets).
--         Progress per line and per target is derived from scans: received,
--         reserved, kitted, staged, claimed, installed, verified.
--       - Reservation: stock received under a project is held for it. Other
--         work cannot take it without a borrow approved by a second person,
--         and the loan shows as a shortfall on the project.
--       - Closing as done needs evidence (nothing left in carts, lines
--         installed, targets verified); p_force closes anyway and logs why.
--     Views: work_order_progress, work_order_target_status.
--     Functions: open_work_order(), link_work_order(), set_work_order_state(),
--     assign_target_asset(), reserve_stock(), release_stock(),
--     borrow_reserved_stock(), reserve_asset(), release_asset(),
--     borrow_reserved_asset(), work_order_blockers(), close_work_order().
--
-- Label payloads are built by the app from the id, e.g.
--   'BIN:' || lpad(id::text, 6, '0')    'LOC:' || lpad(id::text, 6, '0')
--   'CART:' || lpad(id::text, 6, '0')   (print one whenever a cart needs a label)
--   'AST:' || lpad(id::text, 6, '0')    (the asset tag; printed at receiving)
--
-- To record who made a change, the app runs once per transaction:
--   SET LOCAL app.actor = 'username';

BEGIN;

CREATE TABLE locations (
    id         bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    -- room > row > section > shelf hold stock; a row also holds rack positions.
    -- 'external' is a top-level place that assets leave to: a vendor, resale, a recycler, destruction.
    kind       text NOT NULL CHECK (kind IN ('room', 'row', 'section', 'shelf', 'rack_position', 'external')),
    name       text NOT NULL,                      -- display name, free to rename
    parent_id  bigint REFERENCES locations (id),   -- NULL only for rooms
    retired_at timestamptz,
    -- For an external location: 'vendor' means assets are expected back (repair, RMA).
    -- The others are final: the asset is gone for good once it is transferred there.
    exit_kind  text CHECK (exit_kind IN ('vendor', 'destroyed', 'recycled', 'sold', 'returned')),
    -- Per room (colo, cage, warehouse): is data eradication required here?
    -- When true (the default), a data-bearing asset leaving from this room must have a
    -- recorded wipe, or be destroyed with a second person as witness. When false, neither
    -- is required for assets leaving from this room; wipes can still be recorded.
    wipe_required boolean NOT NULL DEFAULT true,
    CONSTRAINT locations_wipe_flag_is_per_room CHECK (wipe_required OR kind = 'room'),
    CHECK (parent_id IS NULL OR parent_id <> id),
    CONSTRAINT locations_only_rooms_are_top_level CHECK ((kind IN ('room', 'external')) = (parent_id IS NULL)),
    CONSTRAINT locations_external_has_exit_kind CHECK ((kind = 'external') = (exit_kind IS NOT NULL))
);
CREATE INDEX ON locations (parent_id);

CREATE TABLE commodities (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name         text NOT NULL,
    unit         text NOT NULL DEFAULT 'each',
    tracking     text NOT NULL DEFAULT 'quantity' CHECK (tracking IN ('quantity', 'serialized')),
    manufacturer text,
    part_number  text,                           -- the maker's part number, as printed on the part
    data_bearing boolean NOT NULL DEFAULT false, -- can hold data: drives, and anything else you decide
    -- Rack fit. A rack enclosure has enclosure_units (its capacity, e.g. 42). A rack-mounted
    -- device has height_units (e.g. 4 for a 4U server). Leave both NULL for everything else.
    enclosure_units integer CHECK (enclosure_units > 0),
    height_units    integer CHECK (height_units > 0),
    retired_at   timestamptz,
    CONSTRAINT commodities_data_bearing_is_serialized CHECK (NOT data_bearing OR tracking = 'serialized'),
    CONSTRAINT commodities_rack_fit_is_serialized
        CHECK ((enclosure_units IS NULL AND height_units IS NULL) OR tracking = 'serialized'),
    CONSTRAINT commodities_enclosure_or_device CHECK (num_nonnulls(enclosure_units, height_units) <= 1)
);

CREATE TABLE bins (
    id           bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    location_id  bigint NOT NULL REFERENCES locations (id),  -- must be a shelf
    position     text,                                -- optional slot on the shelf, e.g. '07'; free to change
    commodity_id bigint REFERENCES commodities (id),  -- NULL = unassigned bin
    quantity     integer NOT NULL DEFAULT 0
                 CONSTRAINT bins_quantity_not_negative CHECK (quantity >= 0),
    retired_at   timestamptz,
    CONSTRAINT bins_stock_needs_commodity CHECK (quantity = 0 OR commodity_id IS NOT NULL),
    CONSTRAINT bins_retire_only_when_empty CHECK (retired_at IS NULL OR quantity = 0)
);
CREATE INDEX ON bins (location_id);
CREATE INDEX ON bins (commodity_id);

CREATE TABLE carts (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    status         text NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'staged', 'closed')),
    opened_by      text NOT NULL,                      -- who created it
    responsible    text NOT NULL,                      -- who answers for it now
    staged_for     text,                             -- while staged: who may claim it; NULL = anyone
    staged_at      timestamptz,
    destination_id bigint REFERENCES locations (id),   -- while staged: room it is headed for (optional)
    opened_at      timestamptz NOT NULL DEFAULT now(),
    closed_at      timestamptz,
    CHECK ((status = 'staged') = (staged_at IS NOT NULL)),
    CHECK (status = 'staged' OR (staged_for IS NULL AND destination_id IS NULL))
);
CREATE INDEX ON carts (responsible) WHERE status <> 'closed';
CREATE INDEX ON carts (staged_for) WHERE status = 'staged';
CREATE INDEX ON carts (destination_id) WHERE status = 'staged';

CREATE TABLE cart_lines (
    cart_id      bigint NOT NULL REFERENCES carts (id),
    commodity_id bigint NOT NULL REFERENCES commodities (id),
    quantity     integer NOT NULL CHECK (quantity >= 0),
    PRIMARY KEY (cart_id, commodity_id)
);
CREATE INDEX ON cart_lines (commodity_id);

-- A part class names what a part must be functionally ("64 GB DDR5 RDIMM") and
-- lists the commodities that count toward it. Which models may fill it on a given
-- base model is a separate, approved list: accepted_models.
CREATE TABLE part_classes (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        text NOT NULL UNIQUE,
    description text,
    retired_at  timestamptz
);

CREATE TABLE part_class_members (
    part_class_id bigint NOT NULL REFERENCES part_classes (id),
    commodity_id  bigint NOT NULL REFERENCES commodities (id),
    PRIMARY KEY (part_class_id, commodity_id)
);
CREATE INDEX ON part_class_members (commodity_id);

-- A base model is the starting expectation for one kind of host: how many
-- parts of each class it should contain, as an exact count. Bases form a lineage:
-- a base made from a review has the base the host came from as its parent.
CREATE TABLE base_models (
    id             bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    commodity_id   bigint NOT NULL REFERENCES commodities (id),   -- the host model it describes
    name           text NOT NULL,
    parent_base_id bigint REFERENCES base_models (id),
    -- A base model a lead proposes in a review is provisional until an engineer
    -- confirms the step that led to it. One set up directly is confirmed.
    status         text NOT NULL DEFAULT 'confirmed' CHECK (status IN ('provisional', 'confirmed', 'rejected')),
    created_at     timestamptz NOT NULL DEFAULT now(),
    retired_at     timestamptz,
    UNIQUE (commodity_id, name)
);

CREATE TABLE base_model_requirements (
    base_model_id bigint NOT NULL REFERENCES base_models (id),
    part_class_id bigint NOT NULL REFERENCES part_classes (id),
    expected_count integer NOT NULL CHECK (expected_count > 0),   -- exact: no ranges
    note          text,
    PRIMARY KEY (base_model_id, part_class_id)
);

CREATE TABLE assets (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,   -- the asset tag
    commodity_id     bigint NOT NULL REFERENCES commodities (id),       -- its model
    serial           text,                                              -- maker's serial, if it has one
    -- Who made this particular item and what they call it. One commodity can be bought
    -- from several vendors; these default to the commodity's maker and part number.
    vendor           text,
    vendor_model     text,
    status           text NOT NULL CHECK (status IN ('in_stock', 'in_cart', 'installed', 'out', 'disposed')),
    condition        text NOT NULL DEFAULT 'new' CHECK (condition IN ('new', 'used', 'tested', 'faulty')),
    owner            text,                                              -- team or person who answers for it
    base_model_id    bigint REFERENCES base_models (id),                -- for a host: the base its contents are checked against
    -- Where it is. The status decides which of these is set.
    bin_id           bigint REFERENCES bins (id),
    cart_id          bigint REFERENCES carts (id),
    parent_asset_id  bigint REFERENCES assets (id),                     -- installed inside this asset
    location_id      bigint REFERENCES locations (id),                  -- a rack enclosure: the rack position it stands at
    slot             text,                                              -- position when installed, e.g. 'Bay 4', 'U12'
    start_unit       integer CHECK (start_unit > 0),                    -- in an enclosure: the lowest U it occupies
    last_room_id     bigint REFERENCES locations (id),                  -- the room it was last placed in; says where it is while on a cart
    external         text,                                              -- while out: who has it
    sanitized_at     timestamptz,
    sanitized_by     text,
    sanitize_method  text,
    disposal_method  text CHECK (disposal_method IN ('destroyed', 'recycled', 'sold', 'returned')),
    disposal_witness text,
    received_at      timestamptz NOT NULL DEFAULT now(),
    disposed_at      timestamptz,
    CONSTRAINT assets_status_matches_place CHECK (CASE status
        WHEN 'in_stock'  THEN bin_id IS NOT NULL  AND num_nonnulls(cart_id, parent_asset_id, location_id) = 0
        WHEN 'in_cart'   THEN cart_id IS NOT NULL AND num_nonnulls(bin_id, parent_asset_id, location_id) = 0
        WHEN 'installed' THEN num_nonnulls(parent_asset_id, location_id) = 1 AND num_nonnulls(bin_id, cart_id) = 0
        -- out and disposed: at the external location it was transferred to
        ELSE location_id IS NOT NULL AND num_nonnulls(bin_id, cart_id, parent_asset_id) = 0 END),
    CONSTRAINT assets_slot_only_when_installed CHECK (slot IS NULL OR status = 'installed'),
    CONSTRAINT assets_external_only_when_out CHECK ((status = 'out') = (external IS NOT NULL)),
    CONSTRAINT assets_disposal_recorded CHECK (status <> 'disposed' OR disposal_method IS NOT NULL),
    CONSTRAINT assets_not_inside_itself CHECK (parent_asset_id IS NULL OR parent_asset_id <> id)
);
CREATE UNIQUE INDEX assets_serial_per_model ON assets (commodity_id, serial) WHERE serial IS NOT NULL;
CREATE UNIQUE INDEX assets_one_per_slot ON assets (parent_asset_id, slot)
    WHERE parent_asset_id IS NOT NULL AND slot IS NOT NULL;
CREATE INDEX ON assets (serial);
CREATE INDEX ON assets (bin_id) WHERE bin_id IS NOT NULL;
CREATE INDEX ON assets (cart_id) WHERE cart_id IS NOT NULL;
CREATE INDEX ON assets (parent_asset_id) WHERE parent_asset_id IS NOT NULL;
-- One enclosure per rack position.
CREATE UNIQUE INDEX assets_one_per_rack_position ON assets (location_id)
    WHERE status = 'installed' AND location_id IS NOT NULL;
CREATE INDEX ON assets (location_id) WHERE location_id IS NOT NULL;

-- What hardware reports about itself (for example from a BMC over Redfish).
-- Insert one row per component found; rows inserted in the same transaction
-- for the same host count as one scan. Nothing here changes the records.
CREATE TABLE asset_observations (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    observed_at timestamptz NOT NULL DEFAULT now(),
    source      text NOT NULL,          -- e.g. 'redfish'
    host_serial text NOT NULL,          -- serial of the machine that reported
    serial      text NOT NULL,          -- serial of the component it reported
    part_number text,
    slot        text
);
CREATE INDEX ON asset_observations (host_serial, observed_at);
CREATE INDEX ON asset_observations (serial);

-- A work order is a record of work, not of hardware: break-fix, a project
-- install, receiving, a decommission, an audit. It can stand alone or be
-- paired with an issue in an outside ticket system (Jira, ServiceNow, ...).
-- While  SET LOCAL app.work_order = '<id>'  is in effect, every log entry is
-- linked to it, so the work done under it is one query on movements.
-- Label payload: 'WO:' || lpad(id::text, 6, '0')
CREATE TABLE work_orders (
    id              bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    kind            text NOT NULL CHECK (kind IN ('break_fix', 'project', 'receiving',
                                                  'decommission', 'audit', 'other')),
    title           text NOT NULL,
    state           text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'in_progress', 'done', 'cancelled')),
    asset_id        bigint REFERENCES assets (id),   -- the subject, e.g. the host being repaired (optional)
    external_system text,                            -- which ticket system holds the paired issue
    external_key    text,                            -- its key there, e.g. DCOPS-101
    external_url    text,
    opened_by       text NOT NULL,
    opened_at       timestamptz NOT NULL DEFAULT now(),
    closed_by       text,
    closed_at       timestamptz,
    CONSTRAINT work_order_link_complete CHECK ((external_system IS NULL) = (external_key IS NULL)),
    CONSTRAINT work_order_closure_recorded CHECK ((state IN ('done', 'cancelled')) = (closed_by IS NOT NULL)),
    UNIQUE (external_system, external_key)
);
CREATE INDEX ON work_orders (state);
CREATE INDEX ON work_orders (asset_id) WHERE asset_id IS NOT NULL;

-- What the work needs: so many of a commodity, or of a part class.
CREATE TABLE work_order_lines (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    work_order_id bigint NOT NULL REFERENCES work_orders (id),
    commodity_id  bigint REFERENCES commodities (id),
    part_class_id bigint REFERENCES part_classes (id),
    quantity      integer NOT NULL CHECK (quantity > 0),
    note          text,
    CONSTRAINT work_order_line_names_one_thing CHECK (num_nonnulls(commodity_id, part_class_id) = 1)
);
CREATE INDEX ON work_order_lines (work_order_id);

-- What the work builds: a host of a given base model at a location. The
-- asset is linked once it has been received.
CREATE TABLE work_order_targets (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    work_order_id bigint NOT NULL REFERENCES work_orders (id),
    base_model_id bigint REFERENCES base_models (id),
    location_id   bigint REFERENCES locations (id),
    asset_id      bigint REFERENCES assets (id),
    note          text,
    UNIQUE (work_order_id, asset_id)
);
CREATE INDEX ON work_order_targets (work_order_id);

-- Loose stock held for a work order, bin by bin. Other work cannot take it.
CREATE TABLE stock_reservations (
    work_order_id bigint NOT NULL REFERENCES work_orders (id),
    bin_id        bigint NOT NULL REFERENCES bins (id),
    quantity      integer NOT NULL CHECK (quantity >= 0),
    PRIMARY KEY (work_order_id, bin_id)
);
CREATE INDEX ON stock_reservations (bin_id);

-- A serialized item held for a work order; a cart built as a kit for one.
ALTER TABLE assets ADD COLUMN reserved_work_order_id bigint REFERENCES work_orders (id);
CREATE INDEX ON assets (reserved_work_order_id) WHERE reserved_work_order_id IS NOT NULL;
ALTER TABLE carts ADD COLUMN work_order_id bigint REFERENCES work_orders (id);
ALTER TABLE carts ADD COLUMN handed_over boolean NOT NULL DEFAULT false;  -- claimed by someone other than its builder
CREATE INDEX ON carts (work_order_id) WHERE work_order_id IS NOT NULL;

-- Choices an installation makes. A small site where one person does every job
-- needs looser rules than a large one; these are the switches.
CREATE TABLE settings (
    key   text PRIMARY KEY,
    value text NOT NULL,
    note  text NOT NULL
);
INSERT INTO settings (key, value, note) VALUES
    ('confirm_own_base_models', 'false',
     'When true, a base model proposed in a review is confirmed at once, with no engineer. For an installation where one person does every job.'),
    ('allow_self_review', 'false',
     'When true, the person whose change opened a review may also decide it. Leave false unless one person does every job.');

CREATE FUNCTION setting_on(p_key text) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT coalesce((SELECT lower(value) IN ('true', 'on', 'yes', '1') FROM settings WHERE key = p_key), false)
$$;

-- A host's fingerprint is its expected counts per part class plus, per class, the
-- models accepted for its base model. A model is a vendor and vendor model.
-- A model enters this list when the base is set up, or when a review that found
-- it in a host is accepted; from then on it swaps freely on every host of that base.
CREATE TABLE accepted_models (
    base_model_id bigint NOT NULL REFERENCES base_models (id),
    part_class_id bigint NOT NULL REFERENCES part_classes (id),
    model_key     text NOT NULL,                 -- model_key(vendor, vendor_model, commodity_id)
    commodity_id  bigint REFERENCES commodities (id),
    vendor        text,
    vendor_model  text,
    accepted_by   text NOT NULL,
    accepted_at   timestamptz NOT NULL DEFAULT now(),
    review_id     bigint,                        -- the review that accepted it; NULL when set up with the base
    PRIMARY KEY (base_model_id, part_class_id, model_key)
);

-- A model a lead has rejected for a class on a base model. It is remembered so the
-- next person fitting it is warned. The work is still allowed, and still reviewed.
CREATE TABLE rejected_models (
    base_model_id bigint NOT NULL REFERENCES base_models (id),
    part_class_id bigint NOT NULL REFERENCES part_classes (id),
    model_key     text NOT NULL,
    commodity_id  bigint REFERENCES commodities (id),
    vendor        text,
    vendor_model  text,
    rejected_by   text NOT NULL,
    rejected_at   timestamptz NOT NULL DEFAULT now(),
    review_id     bigint,
    note          text,
    link          text,
    PRIMARY KEY (base_model_id, part_class_id, model_key)
);

-- A review is opened by the system when a host's contents stop matching its
-- base model: a part added, a part removed, or a model not yet accepted.
-- Anyone (AI included) may recommend; a different person decides. Each
-- difference in the review gets its own decision (review_decisions):
--   accept_model - compatible part, no new base model: the model is accepted
--                  for every host on this base
--   base_model   - compatible, but it is a different platform: the host moves
--                  to a base model that describes it, an existing one that
--                  matches or a new one
--   reject       - not accepted, with a note or a link to a ticket. The host
--                  stays flagged and a replacement request is opened
-- The review then closes as:
--   accepted - nothing was rejected
--   rejected - at least one difference was rejected; the host has to be put back
--   restored - the host went back to its base model before anyone decided
--   followed - the host completed a change an engineer had already confirmed, and
--              moved to the new base model by itself
CREATE TABLE host_reviews (
    id                    bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    host_asset_id         bigint NOT NULL REFERENCES assets (id),
    base_model_id         bigint NOT NULL REFERENCES base_models (id),   -- the base it differed from
    state                 text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'accepted', 'rejected', 'restored', 'followed')),
    found                 text NOT NULL,          -- how the host differed, in words, as last seen
    opened_by             text NOT NULL,          -- whose change opened it
    opened_at             timestamptz NOT NULL DEFAULT now(),
    work_order_id         bigint REFERENCES work_orders (id),
    recommended           jsonb,                  -- difference key -> recommended decision
    recommended_base      text,                   -- a name for a new base model, when one is recommended
    recommended_by        text,
    recommended_origin    text CHECK (recommended_origin IN ('person', 'ai')),
    recommendation_reason text,
    recommended_at        timestamptz,
    decided_by            text,
    decided_at            timestamptz,
    decision_note         text,
    decision_link         text,
    closed_at             timestamptz,            -- when it left 'open', however it closed
    moved_to_base_id      bigint REFERENCES base_models (id),            -- where the decision moved the host, if it did
    CONSTRAINT host_reviews_decision_recorded
        CHECK ((state IN ('accepted', 'rejected')) = (decided_by IS NOT NULL))
);
CREATE UNIQUE INDEX host_reviews_one_open ON host_reviews (host_asset_id) WHERE state = 'open';
CREATE INDEX ON host_reviews (state, opened_at);
ALTER TABLE accepted_models ADD FOREIGN KEY (review_id) REFERENCES host_reviews (id);
ALTER TABLE rejected_models ADD FOREIGN KEY (review_id) REFERENCES host_reviews (id);

-- A step in the lineage: hosts changing from one base model to another. A lead
-- proposes a step by deciding a review; an engineer confirms or rejects it.
--   confirmed - the change is approved. Any host on the first base model that makes
--               the same change moves to the second by itself, with no review
--   rejected  - the hosts that took the step went back and have to be put right.
--               The step is remembered and cannot be proposed again
CREATE TABLE base_model_steps (
    from_base_model_id bigint NOT NULL REFERENCES base_models (id),
    to_base_model_id   bigint NOT NULL REFERENCES base_models (id),
    status             text NOT NULL DEFAULT 'provisional' CHECK (status IN ('provisional', 'confirmed', 'rejected')),
    proposed_by        text NOT NULL,
    proposed_at        timestamptz NOT NULL DEFAULT now(),
    review_id          bigint REFERENCES host_reviews (id),   -- the review that first took the step
    decided_by         text,
    decided_at         timestamptz,
    note               text,
    PRIMARY KEY (from_base_model_id, to_base_model_id),
    CONSTRAINT base_model_steps_decided CHECK ((status = 'provisional') = (decided_by IS NULL)),
    CONSTRAINT base_model_steps_go_somewhere CHECK (from_base_model_id <> to_base_model_id)
);

-- What was decided for each difference, as the difference stood at that moment.
CREATE TABLE review_decisions (
    review_id     bigint NOT NULL REFERENCES host_reviews (id),
    diff_key      text NOT NULL,
    kind          text NOT NULL CHECK (kind IN ('count', 'unplanned', 'new_model')),
    part_class_id bigint REFERENCES part_classes (id),
    commodity_id  bigint REFERENCES commodities (id),
    model_key     text,
    found         text NOT NULL,
    decision      text NOT NULL CHECK (decision IN ('accept_model', 'base_model', 'reject')),
    PRIMARY KEY (review_id, diff_key),
    CONSTRAINT review_decisions_model_only CHECK (decision <> 'accept_model' OR kind = 'new_model')
);

-- A rejection is not finished until the host is put back. This is the record
-- someone has to act on: it stays open until the host matches its base model.
CREATE TABLE replacement_requests (
    id            bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    review_id     bigint NOT NULL REFERENCES host_reviews (id),
    host_asset_id bigint NOT NULL REFERENCES assets (id),
    work_order_id bigint REFERENCES work_orders (id),     -- the work that made the change
    wanted        text NOT NULL,                          -- what was rejected, in words
    note          text,
    link          text,
    ticket_key    text,                                   -- the new ticket raised to put it back, if one was
    ticket_url    text,
    state         text NOT NULL DEFAULT 'open' CHECK (state IN ('open', 'closed')),
    requested_by  text NOT NULL,
    requested_at  timestamptz NOT NULL DEFAULT now(),
    closed_at     timestamptz,
    CONSTRAINT replacement_has_reason CHECK (note IS NOT NULL OR link IS NOT NULL),
    CONSTRAINT replacement_closed_at CHECK ((state = 'closed') = (closed_at IS NOT NULL))
);
CREATE INDEX ON replacement_requests (host_asset_id) WHERE state = 'open';
-- Set when a host first matches its fingerprint. Until then it is still being built,
-- and missing parts alone do not open a review.
ALTER TABLE assets ADD COLUMN fingerprint_matched_at timestamptz;

CREATE TABLE movements (
    id               bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    at               timestamptz NOT NULL DEFAULT now(),
    actor            text NOT NULL,
    kind             text NOT NULL CHECK (kind IN (
                         'bin_created', 'bin_moved', 'bin_retired', 'bin_restored',
                         'bin_assigned', 'stock',
                         'location_created', 'location_moved', 'location_renamed',
                         'location_retired', 'location_restored', 'location_setting',
                         'cart_opened', 'cart_staged', 'cart_claimed', 'cart_used', 'cart_closed',
                         'asset_received', 'asset_to_bin', 'asset_to_cart', 'asset_installed',
                         'asset_sent_out', 'asset_returned', 'asset_sanitized',
                         'asset_condition', 'asset_owner', 'asset_vendor', 'asset_tag', 'asset_disposed',
                         'host_base_set', 'base_model_created', 'model_accepted', 'model_rejected',
                         'step_proposed', 'step_confirmed', 'step_rejected', 'review_followed',
                         'replacement_requested', 'replacement_closed',
                         'review_opened', 'review_recommended', 'review_accepted',
                         'review_rejected', 'review_restored',
                         'work_order_opened', 'work_order_linked', 'work_order_state',
                         'work_order_closed', 'stock_reserved', 'stock_released', 'stock_borrowed',
                         'asset_reserved', 'asset_released', 'asset_borrowed',
                         'account_created', 'account_changed', 'setting_changed', 'group_changed')),
    to_base_model_id bigint REFERENCES base_models (id),   -- set on host_base_set: the base model the host moved to
    bin_id           bigint REFERENCES bins (id),
    cart_id          bigint REFERENCES carts (id),    -- set on picks, put-aways and cart_* events
    location_id      bigint REFERENCES locations (id),   -- subject of location_* events
    commodity_id     bigint REFERENCES commodities (id),
    quantity_delta   integer,
    transfer_id      bigint,          -- set on both rows of a bin-to-bin transfer
    from_location_id bigint REFERENCES locations (id),
    to_location_id   bigint REFERENCES locations (id),
    asset_id         bigint REFERENCES assets (id),   -- set on asset_* events
    -- A change to what a host contains is a removal, an addition, or both.
    from_host_asset_id bigint REFERENCES assets (id), -- the asset this one was removed from
    to_host_asset_id   bigint REFERENCES assets (id), -- the asset this one was installed into
    change_id        bigint DEFAULT nullif(current_setting('app.change_id', true), '')::bigint,
                                                      -- set on both rows of a bundled remove-and-add (swap_asset)
    work_order_id    bigint REFERENCES work_orders (id)
                     DEFAULT nullif(current_setting('app.work_order', true), '')::bigint,  -- the work it was done under
    reference        text DEFAULT nullif(current_setting('app.reference', true), ''),  -- ticket or order number
    note             text
);
CREATE INDEX ON movements (bin_id, at);
CREATE INDEX ON movements (location_id, at);
CREATE INDEX ON movements (cart_id, at) WHERE cart_id IS NOT NULL;
CREATE INDEX ON movements (asset_id, at) WHERE asset_id IS NOT NULL;
CREATE INDEX ON movements (reference) WHERE reference IS NOT NULL;
CREATE INDEX ON movements (work_order_id, at) WHERE work_order_id IS NOT NULL;
CREATE INDEX ON movements (transfer_id) WHERE transfer_id IS NOT NULL;
CREATE SEQUENCE transfer_seq;
CREATE SEQUENCE change_seq;
CREATE INDEX ON movements (from_host_asset_id, at) WHERE from_host_asset_id IS NOT NULL;
CREATE INDEX ON movements (to_host_asset_id, at) WHERE to_host_asset_id IS NOT NULL;
CREATE INDEX ON movements (change_id) WHERE change_id IS NOT NULL;

-- ---------------------------------------------------------------------------
-- Helpers
-- ---------------------------------------------------------------------------

CREATE FUNCTION current_actor() RETURNS text
LANGUAGE sql STABLE AS $$
    SELECT coalesce(nullif(current_setting('app.actor', true), ''), current_user::text)
$$;

CREATE FUNCTION location_kind_rank(k text) RETURNS int
LANGUAGE sql IMMUTABLE AS $$
    SELECT array_position(ARRAY['room', 'row', 'section', 'shelf', 'rack_position'], k)
$$;

-- What makes two parts the same model: vendor and vendor model. A part with
-- neither recorded is identified by its commodity.
CREATE FUNCTION model_key(p_vendor text, p_vendor_model text, p_commodity bigint) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT coalesce(nullif(lower(btrim(concat_ws(' ', nullif(btrim(p_vendor), ''), nullif(btrim(p_vendor_model), '')))), ''),
                    'commodity ' || p_commodity)
$$;

-- The work order in effect for this transaction, or NULL.
CREATE FUNCTION current_work_order() RETURNS bigint
LANGUAGE sql STABLE AS $$
    SELECT nullif(current_setting('app.work_order', true), '')::bigint
$$;

-- True only while one of the asset functions is making its changes.
CREATE FUNCTION asset_ops_active() RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT coalesce(current_setting('app.asset_op', true), '') = 'on'
$$;

CREATE FUNCTION forbid_change() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% on % is not allowed', TG_OP, TG_TABLE_NAME;
END $$;

-- No hard deletes anywhere; the log is append-only.
CREATE TRIGGER no_delete BEFORE DELETE ON bins
    FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER no_delete BEFORE DELETE ON locations
    FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER no_delete BEFORE DELETE ON commodities
    FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER no_delete BEFORE DELETE ON carts
    FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER no_delete BEFORE DELETE ON cart_lines
    FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER no_delete BEFORE DELETE ON assets
    FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER append_only BEFORE UPDATE OR DELETE ON asset_observations
    FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER append_only BEFORE UPDATE OR DELETE ON movements
    FOR EACH ROW EXECUTE FUNCTION forbid_change();

-- ---------------------------------------------------------------------------
-- Bin rules
-- ---------------------------------------------------------------------------

CREATE FUNCTION bins_check() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    changed boolean;
    cid     bigint;
    held    integer;
BEGIN
    -- Serialized stock is counted here but only the asset functions may change the count.
    IF TG_OP = 'INSERT' THEN
        changed := NEW.quantity > 0;
        cid := NEW.commodity_id;
    ELSE
        changed := NEW.quantity <> OLD.quantity;
        cid := coalesce(NEW.commodity_id, OLD.commodity_id);
    END IF;
    IF changed AND NOT asset_ops_active()
       AND EXISTS (SELECT 1 FROM commodities WHERE id = cid AND tracking = 'serialized') THEN
        RAISE EXCEPTION 'commodity % is tracked by serial number; move its items one at a time by asset tag', cid;
    END IF;

    -- Loose stock reserved for other work cannot be taken.
    IF TG_OP = 'UPDATE' AND NEW.quantity < OLD.quantity AND NOT asset_ops_active() THEN
        SELECT coalesce(sum(quantity), 0) INTO held FROM stock_reservations
        WHERE bin_id = NEW.id AND work_order_id IS DISTINCT FROM current_work_order();
        IF held > 0 AND NEW.quantity < held THEN
            RAISE EXCEPTION '% in bin % are reserved for other work; only % can be taken',
                held, NEW.id, OLD.quantity - held;
        END IF;
    END IF;

    IF TG_OP = 'UPDATE' THEN
        IF OLD.retired_at IS NOT NULL AND NEW.retired_at IS NOT NULL THEN
            RAISE EXCEPTION 'bin % is retired', OLD.id;
        END IF;
        IF NEW.commodity_id IS DISTINCT FROM OLD.commodity_id AND OLD.quantity > 0 THEN
            RAISE EXCEPTION 'bin % still holds stock; empty it before changing its commodity', OLD.id;
        END IF;
    END IF;

    IF TG_OP = 'INSERT' OR NEW.location_id <> OLD.location_id THEN
        IF EXISTS (SELECT 1 FROM locations
                   WHERE id = NEW.location_id AND retired_at IS NOT NULL) THEN
            RAISE EXCEPTION 'location % is retired', NEW.location_id;
        END IF;
        IF NOT EXISTS (SELECT 1 FROM locations
                       WHERE id = NEW.location_id AND kind = 'shelf') THEN
            RAISE EXCEPTION 'bins can only be placed on a shelf; location % is not one',
                NEW.location_id;
        END IF;
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER bins_check BEFORE INSERT OR UPDATE ON bins
    FOR EACH ROW EXECUTE FUNCTION bins_check();

CREATE FUNCTION bins_log() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        INSERT INTO movements (actor, kind, bin_id, to_location_id)
        VALUES (current_actor(), 'bin_created', NEW.id, NEW.location_id);
        IF NEW.quantity > 0 THEN
            INSERT INTO movements (actor, kind, bin_id, commodity_id, quantity_delta)
            VALUES (current_actor(), 'stock', NEW.id, NEW.commodity_id, NEW.quantity);
        END IF;
        RETURN NULL;
    END IF;

    IF NEW.location_id <> OLD.location_id THEN
        INSERT INTO movements (actor, kind, bin_id, from_location_id, to_location_id)
        VALUES (current_actor(), 'bin_moved', NEW.id, OLD.location_id, NEW.location_id);
    END IF;
    IF NEW.commodity_id IS DISTINCT FROM OLD.commodity_id THEN
        INSERT INTO movements (actor, kind, bin_id, commodity_id)
        VALUES (current_actor(), 'bin_assigned', NEW.id, NEW.commodity_id);
    END IF;
    -- Asset moves write their own log entry, so skip the stock entry for them.
    IF NEW.quantity <> OLD.quantity AND NOT asset_ops_active() THEN
        INSERT INTO movements (actor, kind, bin_id, commodity_id, quantity_delta,
                               transfer_id, cart_id)
        VALUES (current_actor(), 'stock', NEW.id,
                coalesce(NEW.commodity_id, OLD.commodity_id),
                NEW.quantity - OLD.quantity,
                nullif(current_setting('app.transfer_id', true), '')::bigint,
                nullif(current_setting('app.cart_id', true), '')::bigint);
        IF NEW.quantity < OLD.quantity THEN
            -- Taking stock under a work order uses up that work order's reservation first.
            UPDATE stock_reservations
            SET quantity = greatest(quantity - (OLD.quantity - NEW.quantity), 0)
            WHERE bin_id = NEW.id AND work_order_id = current_work_order();
        ELSIF coalesce(current_setting('app.cart_id', true), '') = ''
              AND coalesce(current_setting('app.transfer_id', true), '') = ''
              AND EXISTS (SELECT 1 FROM work_orders
                          WHERE id = current_work_order() AND kind = 'project'
                            AND state IN ('open', 'in_progress')) THEN
            -- Stock received under a project is held for it.
            INSERT INTO stock_reservations (work_order_id, bin_id, quantity)
            VALUES (current_work_order(), NEW.id, NEW.quantity - OLD.quantity)
            ON CONFLICT (work_order_id, bin_id)
            DO UPDATE SET quantity = stock_reservations.quantity + EXCLUDED.quantity;
        END IF;
    END IF;
    IF NEW.retired_at IS DISTINCT FROM OLD.retired_at THEN
        INSERT INTO movements (actor, kind, bin_id)
        VALUES (current_actor(),
                CASE WHEN NEW.retired_at IS NULL THEN 'bin_restored' ELSE 'bin_retired' END,
                NEW.id);
    END IF;
    RETURN NULL;
END $$;

CREATE TRIGGER bins_log AFTER INSERT OR UPDATE ON bins
    FOR EACH ROW EXECUTE FUNCTION bins_log();

-- Move stock from one bin to another, in the same room or a different one.
-- Returns the transfer_id that links the two log rows.
CREATE FUNCTION transfer_stock(from_bin bigint, to_bin bigint, qty integer)
RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
    tid bigint;
    own integer;
    c   bigint;
BEGIN
    IF qty IS NULL OR qty <= 0 THEN
        RAISE EXCEPTION 'transfer quantity must be positive';
    END IF;
    IF from_bin = to_bin THEN
        RAISE EXCEPTION 'source and destination are the same bin';
    END IF;

    -- Lock both bins in id order so two opposite transfers cannot deadlock.
    PERFORM 1 FROM bins WHERE id IN (from_bin, to_bin) ORDER BY id FOR UPDATE;

    SELECT commodity_id INTO c FROM bins WHERE id = from_bin;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'bin % does not exist', from_bin;
    END IF;

    tid := nextval('transfer_seq');
    PERFORM set_config('app.transfer_id', tid::text, true);
    SELECT coalesce(max(quantity), 0) INTO own FROM stock_reservations
    WHERE bin_id = from_bin AND work_order_id = current_work_order();

    UPDATE bins SET quantity = quantity - qty WHERE id = from_bin;
    -- Fails if the destination already holds a different commodity.
    UPDATE bins SET commodity_id = c, quantity = quantity + qty WHERE id = to_bin;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'bin % does not exist', to_bin;
    END IF;
    -- Stock moved under a work order stays reserved for it in its new bin.
    IF own > 0 THEN
        INSERT INTO stock_reservations (work_order_id, bin_id, quantity)
        VALUES (current_work_order(), to_bin, least(qty, own))
        ON CONFLICT (work_order_id, bin_id)
        DO UPDATE SET quantity = stock_reservations.quantity + EXCLUDED.quantity;
    END IF;

    PERFORM set_config('app.transfer_id', '', true);
    RETURN tid;
END $$;

-- ---------------------------------------------------------------------------
-- Location rules
-- ---------------------------------------------------------------------------

CREATE FUNCTION locations_check() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE'
       AND OLD.retired_at IS NOT NULL AND NEW.retired_at IS NOT NULL THEN
        RAISE EXCEPTION 'location % is retired', OLD.id;
    END IF;
    IF TG_OP = 'UPDATE' AND (NEW.kind <> OLD.kind OR NEW.exit_kind IS DISTINCT FROM OLD.exit_kind) THEN
        RAISE EXCEPTION 'the kind of location % cannot be changed', OLD.id;
    END IF;

    IF NEW.parent_id IS NOT NULL
       AND (TG_OP = 'INSERT' OR NEW.parent_id IS DISTINCT FROM OLD.parent_id) THEN
        IF EXISTS (SELECT 1 FROM locations
                   WHERE id = NEW.parent_id AND retired_at IS NOT NULL) THEN
            RAISE EXCEPTION 'parent location % is retired', NEW.parent_id;
        END IF;
        IF (SELECT kind FROM locations WHERE id = NEW.parent_id) = 'external' THEN
            RAISE EXCEPTION 'nothing sits under an external location';
        END IF;
        -- Rack positions are laid out along a row, and nothing sits under one.
        IF NEW.kind = 'rack_position'
           AND (SELECT kind FROM locations WHERE id = NEW.parent_id) <> 'row' THEN
            RAISE EXCEPTION 'a rack position must sit in a row';
        END IF;
        IF (SELECT location_kind_rank(kind) FROM locations WHERE id = NEW.parent_id)
           >= location_kind_rank(NEW.kind) THEN
            RAISE EXCEPTION 'a % cannot sit under location %', NEW.kind, NEW.parent_id;
        END IF;
        -- A location cannot sit under itself or any of its own descendants.
        IF TG_OP = 'UPDATE' AND EXISTS (
            WITH RECURSIVE up AS (
                SELECT id, parent_id FROM locations WHERE id = NEW.parent_id
                UNION ALL
                SELECT l.id, l.parent_id FROM locations l JOIN up ON l.id = up.parent_id
            )
            SELECT 1 FROM up WHERE id = NEW.id
        ) THEN
            RAISE EXCEPTION 'location % cannot be moved under its own descendant %',
                NEW.id, NEW.parent_id;
        END IF;
    END IF;

    IF TG_OP = 'UPDATE' AND OLD.retired_at IS NULL AND NEW.retired_at IS NOT NULL THEN
        IF EXISTS (SELECT 1 FROM bins
                   WHERE location_id = NEW.id AND retired_at IS NULL) THEN
            RAISE EXCEPTION 'location % still has active bins', NEW.id;
        END IF;
        IF EXISTS (SELECT 1 FROM locations
                   WHERE parent_id = NEW.id AND retired_at IS NULL) THEN
            RAISE EXCEPTION 'location % still has active child locations', NEW.id;
        END IF;
        IF EXISTS (SELECT 1 FROM assets WHERE location_id = NEW.id) THEN
            RAISE EXCEPTION 'location % still has assets installed at it', NEW.id;
        END IF;
        IF EXISTS (SELECT 1 FROM carts
                   WHERE destination_id = NEW.id AND status = 'staged') THEN
            RAISE EXCEPTION 'location % is the destination of a staged cart', NEW.id;
        END IF;
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER locations_check BEFORE INSERT OR UPDATE ON locations
    FOR EACH ROW EXECUTE FUNCTION locations_check();

CREATE FUNCTION locations_log() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        INSERT INTO movements (actor, kind, location_id, to_location_id, note)
        VALUES (current_actor(), 'location_created', NEW.id, NEW.parent_id, NEW.name);
        RETURN NULL;
    END IF;

    IF NEW.parent_id IS DISTINCT FROM OLD.parent_id THEN
        INSERT INTO movements (actor, kind, location_id, from_location_id, to_location_id)
        VALUES (current_actor(), 'location_moved', NEW.id, OLD.parent_id, NEW.parent_id);
    END IF;
    IF NEW.name <> OLD.name THEN
        INSERT INTO movements (actor, kind, location_id, note)
        VALUES (current_actor(), 'location_renamed', NEW.id, OLD.name || ' -> ' || NEW.name);
    END IF;
    IF NEW.retired_at IS DISTINCT FROM OLD.retired_at THEN
        INSERT INTO movements (actor, kind, location_id)
        VALUES (current_actor(),
                CASE WHEN NEW.retired_at IS NULL THEN 'location_restored' ELSE 'location_retired' END,
                NEW.id);
    END IF;
    IF NEW.wipe_required <> OLD.wipe_required THEN
        INSERT INTO movements (actor, kind, location_id, note)
        VALUES (current_actor(), 'location_setting', NEW.id,
                'data wipe requirement turned ' || CASE WHEN NEW.wipe_required THEN 'on' ELSE 'off' END);
    END IF;
    RETURN NULL;
END $$;

CREATE TRIGGER locations_log AFTER INSERT OR UPDATE ON locations
    FOR EACH ROW EXECUTE FUNCTION locations_log();

-- ---------------------------------------------------------------------------
-- Carts
-- ---------------------------------------------------------------------------

-- Start a new cart. The caller is responsible for it. Returns its id.
CREATE FUNCTION open_cart(p_work_order bigint DEFAULT NULL) RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
    c bigint;
BEGIN
    -- A cart opened under a work order is the kit for that work.
    INSERT INTO carts (opened_by, responsible, work_order_id)
    VALUES (current_actor(), current_actor(), coalesce(p_work_order, current_work_order()))
    RETURNING id INTO c;
    INSERT INTO movements (actor, kind, cart_id) VALUES (current_actor(), 'cart_opened', c);
    RETURN c;
END $$;

-- Lock an open cart for a change; raises if it is missing, staged or closed,
-- or if the caller is not the person responsible for it.
CREATE FUNCTION cart_must_be_open(p_cart bigint) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    st  text;
    who text;
BEGIN
    SELECT status, responsible INTO st, who FROM carts WHERE id = p_cart FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'cart % does not exist', p_cart;
    END IF;
    IF st = 'staged' THEN
        RAISE EXCEPTION 'cart % is staged and waiting to be claimed', p_cart;
    END IF;
    IF st <> 'open' THEN
        RAISE EXCEPTION 'cart % is closed', p_cart;
    END IF;
    IF who <> current_actor() THEN
        RAISE EXCEPTION 'cart % is the responsibility of %; only they can change it', p_cart, who;
    END IF;
END $$;

-- Stage a cart: the responsible person marks it ready to hand over,
-- optionally for a named technician (NULL = anyone may claim it) and with the
-- room it is headed for. They stay responsible, and the contents are frozen,
-- until it is claimed.
CREATE FUNCTION stage_cart(p_cart bigint, p_to text DEFAULT NULL,
                             p_destination bigint DEFAULT NULL) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    who text;
BEGIN
    PERFORM cart_must_be_open(p_cart);
    SELECT responsible INTO who FROM carts WHERE id = p_cart;
    IF nullif(p_to, '') = who THEN
        RAISE EXCEPTION 'cart % is already the responsibility of %', p_cart, who;
    END IF;
    IF p_destination IS NOT NULL AND NOT EXISTS (
        SELECT 1 FROM locations
        WHERE id = p_destination AND kind = 'room' AND retired_at IS NULL) THEN
        RAISE EXCEPTION 'destination % is not an active room', p_destination;
    END IF;

    UPDATE carts SET status = 'staged', staged_for = nullif(p_to, ''),
                     staged_at = now(), destination_id = p_destination
    WHERE id = p_cart;
    INSERT INTO movements (actor, kind, cart_id, to_location_id, note)
    VALUES (current_actor(), 'cart_staged', p_cart, p_destination,
            who || ' -> ' || coalesce(nullif(p_to, ''), 'anyone'));
END $$;

-- Claim a staged cart: the caller becomes responsible for it as it stands.
-- If it was staged for a named technician, only they (or whoever staged it,
-- taking it back) can claim it.
CREATE FUNCTION claim_cart(p_cart bigint) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    st   text;
    who  text;
    tgt  text;
BEGIN
    SELECT status, responsible, staged_for INTO st, who, tgt
    FROM carts WHERE id = p_cart FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'cart % does not exist', p_cart;
    END IF;
    IF st <> 'staged' THEN
        RAISE EXCEPTION 'cart % has not been staged', p_cart;
    END IF;
    IF tgt IS NOT NULL AND current_actor() NOT IN (tgt, who) THEN
        RAISE EXCEPTION 'cart % was staged for %', p_cart, tgt;
    END IF;

    UPDATE carts SET status = 'open', responsible = current_actor(),
                     staged_for = NULL, staged_at = NULL, destination_id = NULL,
                     handed_over = handed_over OR current_actor() <> who
    WHERE id = p_cart;
    INSERT INTO movements (actor, kind, cart_id, note)
    VALUES (current_actor(), 'cart_claimed', p_cart, who || ' -> ' || current_actor());
END $$;

-- Pick stock from a bin into a cart.
CREATE FUNCTION pick_to_cart(p_cart bigint, p_bin bigint, p_qty integer) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    c bigint;
BEGIN
    IF p_qty IS NULL OR p_qty <= 0 THEN
        RAISE EXCEPTION 'quantity must be positive';
    END IF;
    PERFORM cart_must_be_open(p_cart);

    SELECT commodity_id INTO c FROM bins WHERE id = p_bin FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'bin % does not exist', p_bin;
    END IF;
    IF c IS NULL THEN
        RAISE EXCEPTION 'bin % is empty', p_bin;
    END IF;

    PERFORM set_config('app.cart_id', p_cart::text, true);
    UPDATE bins SET quantity = quantity - p_qty WHERE id = p_bin;
    PERFORM set_config('app.cart_id', '', true);

    INSERT INTO cart_lines (cart_id, commodity_id, quantity) VALUES (p_cart, c, p_qty)
    ON CONFLICT (cart_id, commodity_id)
    DO UPDATE SET quantity = cart_lines.quantity + EXCLUDED.quantity;
END $$;

-- Take a quantity of one commodity out of a cart; raises if it holds less.
CREATE FUNCTION cart_take(p_cart bigint, p_commodity bigint, p_qty integer) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    have integer;
BEGIN
    IF p_qty IS NULL OR p_qty <= 0 THEN
        RAISE EXCEPTION 'quantity must be positive';
    END IF;
    PERFORM cart_must_be_open(p_cart);
    SELECT quantity INTO have FROM cart_lines
    WHERE cart_id = p_cart AND commodity_id = p_commodity;
    IF coalesce(have, 0) < p_qty THEN
        RAISE EXCEPTION 'cart % holds only % of commodity %',
            p_cart, coalesce(have, 0), p_commodity;
    END IF;
    UPDATE cart_lines SET quantity = quantity - p_qty
    WHERE cart_id = p_cart AND commodity_id = p_commodity;
END $$;

-- Put stock from a cart into a bin.
CREATE FUNCTION put_away(p_cart bigint, p_commodity bigint, p_bin bigint, p_qty integer)
RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM cart_take(p_cart, p_commodity, p_qty);
    PERFORM 1 FROM bins WHERE id = p_bin FOR UPDATE;
    PERFORM set_config('app.cart_id', p_cart::text, true);
    -- Fails if the bin is retired or already holds a different commodity.
    UPDATE bins SET commodity_id = p_commodity, quantity = quantity + p_qty WHERE id = p_bin;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'bin % does not exist', p_bin;
    END IF;
    PERFORM set_config('app.cart_id', '', true);
END $$;

-- Use parts from a cart on a job. The stock leaves the inventory.
CREATE FUNCTION use_from_cart(p_cart bigint, p_commodity bigint, p_qty integer,
                              p_note text DEFAULT NULL) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM cart_take(p_cart, p_commodity, p_qty);
    INSERT INTO movements (actor, kind, cart_id, commodity_id, quantity_delta, note)
    VALUES (current_actor(), 'cart_used', p_cart, p_commodity, -p_qty, p_note);
END $$;

-- Close a cart. Only allowed when nothing is left in it.
CREATE FUNCTION close_cart(p_cart bigint) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM cart_must_be_open(p_cart);
    IF EXISTS (SELECT 1 FROM cart_lines WHERE cart_id = p_cart AND quantity > 0) THEN
        RAISE EXCEPTION 'cart % still has stock in it', p_cart;
    END IF;
    UPDATE carts SET status = 'closed', closed_at = now() WHERE id = p_cart;
    INSERT INTO movements (actor, kind, cart_id) VALUES (current_actor(), 'cart_closed', p_cart);
END $$;

-- Where every unit of each commodity is. For serialized commodities the bin
-- and cart counts are counts of assets, and installed / out apply as well.
-- The status of the outermost asset that contains this one (itself if it is not inside anything).
CREATE FUNCTION asset_outermost_status(p_asset bigint) RETURNS text
LANGUAGE sql STABLE AS $$
    WITH RECURSIVE up AS (
        SELECT id, parent_asset_id, status FROM assets WHERE id = p_asset
        UNION ALL
        SELECT p.id, p.parent_asset_id, p.status FROM assets p JOIN up ON p.id = up.parent_asset_id)
    SELECT status FROM up WHERE parent_asset_id IS NULL
$$;

CREATE VIEW commodity_totals AS
SELECT c.id AS commodity_id,
       c.name,
       coalesce((SELECT sum(b.quantity) FROM bins b WHERE b.commodity_id = c.id), 0) AS in_bins,
       coalesce((SELECT sum(cl.quantity) FROM cart_lines cl WHERE cl.commodity_id = c.id), 0) AS in_carts,
       (SELECT count(*) FROM assets a WHERE a.commodity_id = c.id AND a.status = 'installed'
          AND asset_outermost_status(a.id) NOT IN ('out', 'disposed')) AS installed,
       -- Counts parts that left inside a host as well as the host itself.
       (SELECT count(*) FROM assets a WHERE a.commodity_id = c.id
          AND asset_outermost_status(a.id) = 'out') AS out_with_vendors
FROM commodities c;

-- ---------------------------------------------------------------------------
-- Serialized assets
-- ---------------------------------------------------------------------------

-- How a commodity is tracked cannot change once any of it exists.
CREATE FUNCTION commodities_check() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NEW.tracking <> OLD.tracking AND (
           EXISTS (SELECT 1 FROM bins WHERE commodity_id = NEW.id AND quantity > 0)
        OR EXISTS (SELECT 1 FROM cart_lines WHERE commodity_id = NEW.id AND quantity > 0)
        OR EXISTS (SELECT 1 FROM assets WHERE commodity_id = NEW.id)) THEN
        RAISE EXCEPTION 'commodity % already has stock; how it is tracked cannot change', NEW.id;
    END IF;
    IF OLD.data_bearing AND NOT NEW.data_bearing
       AND EXISTS (SELECT 1 FROM assets WHERE commodity_id = NEW.id AND status <> 'disposed') THEN
        RAISE EXCEPTION 'commodity % has assets on record; it cannot stop being data-bearing', NEW.id;
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER commodities_check BEFORE UPDATE ON commodities
    FOR EACH ROW EXECUTE FUNCTION commodities_check();

-- Cart lines for serialized commodities are counts of assets; only the asset
-- functions may change them.
CREATE FUNCTION cart_lines_check() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT asset_ops_active()
       AND EXISTS (SELECT 1 FROM commodities WHERE id = NEW.commodity_id AND tracking = 'serialized') THEN
        RAISE EXCEPTION 'commodity % is tracked by serial number; move its items one at a time by asset tag',
            NEW.commodity_id;
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER cart_lines_check BEFORE INSERT OR UPDATE ON cart_lines
    FOR EACH ROW EXECUTE FUNCTION cart_lines_check();

-- Asset rows change only through the functions below, and never once disposed.
CREATE FUNCTION assets_check() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT asset_ops_active() THEN
        RAISE EXCEPTION 'assets are changed through the asset functions (receive_asset, install_asset and so on)';
    END IF;
    IF TG_OP = 'UPDATE' AND OLD.status = 'disposed' THEN
        RAISE EXCEPTION 'asset % has been disposed of', OLD.id;
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER assets_check BEFORE INSERT OR UPDATE ON assets
    FOR EACH ROW EXECUTE FUNCTION assets_check();

-- Observed serials are stored the same way as recorded ones.
CREATE FUNCTION asset_observations_tidy() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    NEW.host_serial := upper(btrim(NEW.host_serial));
    NEW.serial := upper(btrim(NEW.serial));
    RETURN NEW;
END $$;

CREATE TRIGGER asset_observations_tidy BEFORE INSERT ON asset_observations
    FOR EACH ROW EXECUTE FUNCTION asset_observations_tidy();

-- Internal helpers --------------------------------------------------------

CREATE FUNCTION asset_ops(p_on boolean) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM set_config('app.asset_op', CASE WHEN p_on THEN 'on' ELSE '' END, true);
END $$;

-- Lock an asset for a change. Raises if it is missing or disposed of, or if
-- it sits in a cart that the caller is not responsible for or that is staged.
CREATE FUNCTION asset_for_change(p_asset bigint) RETURNS assets
LANGUAGE plpgsql AS $$
DECLARE
    a assets%ROWTYPE;
BEGIN
    SELECT * INTO a FROM assets WHERE id = p_asset FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'asset % does not exist', p_asset;
    END IF;
    IF a.status = 'disposed' THEN
        RAISE EXCEPTION 'asset % has been disposed of', p_asset;
    END IF;
    IF a.cart_id IS NOT NULL THEN
        PERFORM cart_must_be_open(a.cart_id);
    END IF;
    RETURN a;
END $$;

-- An asset reserved for one work order cannot be used by other work.
CREATE FUNCTION asset_reservation_check(a assets) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    IF a.reserved_work_order_id IS NOT NULL
       AND a.reserved_work_order_id IS DISTINCT FROM current_work_order() THEN
        RAISE EXCEPTION 'asset % is reserved for work order %', a.id, a.reserved_work_order_id;
    END IF;
END $$;

-- Move an asset to a new place and keep the bin and cart counts in step.
-- Callers validate first and switch asset_ops on around the call.
-- The room a location belongs to (NULL for an external location).
CREATE FUNCTION location_room(p_location bigint) RETURNS bigint
LANGUAGE sql STABLE AS $$
    WITH RECURSIVE up AS (
        SELECT id, parent_id, kind FROM locations WHERE id = p_location
        UNION ALL
        SELECT l.id, l.parent_id, l.kind FROM locations l JOIN up ON l.id = up.parent_id)
    SELECT id FROM up WHERE parent_id IS NULL AND kind = 'room'
$$;

-- The room an asset is in. Follows what it is installed inside, out to the bin or rack
-- position. On a cart, which has no place of its own, it is the room it was last placed
-- in. NULL once it has left for an external location.
CREATE FUNCTION asset_room(p_asset bigint) RETURNS bigint
LANGUAGE sql STABLE AS $$
    WITH RECURSIVE up AS (
        SELECT * FROM assets WHERE id = p_asset
        UNION ALL
        SELECT p.* FROM assets p JOIN up ON p.id = up.parent_asset_id)
    SELECT CASE r.status
               WHEN 'in_stock'  THEN location_room((SELECT location_id FROM bins WHERE id = r.bin_id))
               WHEN 'installed' THEN location_room(r.location_id)
               WHEN 'in_cart'   THEN r.last_room_id
           END
    FROM up r WHERE r.parent_asset_id IS NULL
$$;

CREATE FUNCTION asset_place(a assets, p_status text, p_bin bigint, p_cart bigint,
                            p_parent bigint, p_location bigint, p_slot text, p_external text)
RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    IF a.bin_id IS NOT NULL THEN
        UPDATE bins SET quantity = quantity - 1 WHERE id = a.bin_id;
    END IF;
    IF a.cart_id IS NOT NULL THEN
        UPDATE cart_lines SET quantity = quantity - 1
        WHERE cart_id = a.cart_id AND commodity_id = a.commodity_id;
    END IF;
    IF p_bin IS NOT NULL THEN
        -- Fails if the bin is retired or already holds a different commodity.
        UPDATE bins SET commodity_id = a.commodity_id, quantity = quantity + 1 WHERE id = p_bin;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'bin % does not exist', p_bin;
        END IF;
    END IF;
    IF p_cart IS NOT NULL THEN
        INSERT INTO cart_lines (cart_id, commodity_id, quantity) VALUES (p_cart, a.commodity_id, 1)
        ON CONFLICT (cart_id, commodity_id) DO UPDATE SET quantity = cart_lines.quantity + 1;
    END IF;
    UPDATE assets SET status = p_status, bin_id = p_bin, cart_id = p_cart, parent_asset_id = p_parent,
                      location_id = p_location, slot = p_slot, external = p_external, start_unit = NULL
    WHERE id = a.id;
    -- Remember the room, so the asset still has one while it rides on a cart.
    UPDATE assets SET last_room_id = asset_room(a.id)
    WHERE id = a.id AND p_status IN ('in_stock', 'installed') AND asset_room(a.id) IS NOT NULL;
END $$;

-- A short description of where an asset is, for log notes.
CREATE FUNCTION asset_place_text(a assets) RETURNS text
LANGUAGE sql STABLE AS $$
    SELECT CASE a.status
        WHEN 'in_stock'  THEN 'bin ' || a.bin_id
        WHEN 'in_cart'   THEN 'cart ' || a.cart_id
        WHEN 'installed' THEN coalesce('asset ' || a.parent_asset_id, 'location ' || a.location_id)
                              || coalesce(' slot ' || a.slot, '')
        WHEN 'out'       THEN a.external
        ELSE a.status END
$$;

-- The first data-bearing asset in or inside this one that has not been
-- sanitized, or NULL when there is none.
CREATE FUNCTION asset_unsanitized_inside(p_asset bigint) RETURNS bigint
LANGUAGE sql STABLE AS $$
    WITH RECURSIVE tree AS (
        SELECT id FROM assets WHERE id = p_asset
        UNION ALL
        SELECT c.id FROM assets c JOIN tree ON c.parent_asset_id = tree.id)
    SELECT a.id FROM tree JOIN assets a ON a.id = tree.id JOIN commodities c ON c.id = a.commodity_id
    WHERE c.data_bearing AND a.sanitized_at IS NULL
    ORDER BY a.id LIMIT 1
$$;

-- Is data eradication required where this asset is? True unless its room says otherwise.
CREATE FUNCTION asset_wipe_required(p_asset bigint) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT coalesce((SELECT wipe_required FROM locations WHERE id = asset_room(p_asset)), true)
$$;

-- Public functions --------------------------------------------------------

-- Receive a new serialized item into a bin. Returns its asset tag number.
CREATE FUNCTION receive_asset(p_commodity bigint, p_serial text, p_bin bigint,
                              p_condition text DEFAULT 'new', p_owner text DEFAULT NULL,
                              p_vendor text DEFAULT NULL, p_vendor_model text DEFAULT NULL,
                              p_tag text DEFAULT NULL)
RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
    a     assets%ROWTYPE;
    sn    text := nullif(upper(btrim(p_serial)), '');
    v_tag text := nullif(upper(btrim(p_tag)), '');
    known bigint;
BEGIN
    -- An item that already carries a tag keeps it. Without one, it is given one.
    SELECT id INTO known FROM assets WHERE tag = v_tag;
    IF FOUND THEN
        RAISE EXCEPTION 'tag % is already on record as asset %', v_tag, known;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM commodities
                   WHERE id = p_commodity AND tracking = 'serialized' AND retired_at IS NULL) THEN
        RAISE EXCEPTION 'commodity % is not an active serialized commodity', p_commodity;
    END IF;
    SELECT id INTO known FROM assets WHERE commodity_id = p_commodity AND serial = sn;
    IF FOUND THEN
        RAISE EXCEPTION 'serial % is already on record as asset %', sn, known;
    END IF;
    PERFORM asset_ops(true);
    -- Fails if the bin is retired or already holds a different commodity.
    UPDATE bins SET commodity_id = p_commodity, quantity = quantity + 1 WHERE id = p_bin;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'bin % does not exist', p_bin;
    END IF;
    INSERT INTO assets (commodity_id, serial, status, condition, owner, bin_id, last_room_id,
                        vendor, vendor_model, tag)
    SELECT p_commodity, sn, 'in_stock', p_condition, nullif(btrim(p_owner), ''), p_bin,
           location_room((SELECT location_id FROM bins WHERE id = p_bin)),
           coalesce(nullif(btrim(p_vendor), ''), c.manufacturer),
           coalesce(nullif(btrim(p_vendor_model), ''), c.part_number), v_tag
    FROM commodities c WHERE c.id = p_commodity
    RETURNING * INTO a;
    -- An item received under a project is held for it.
    UPDATE assets SET reserved_work_order_id = current_work_order()
    WHERE id = a.id AND EXISTS (SELECT 1 FROM work_orders
                                WHERE id = current_work_order() AND kind = 'project'
                                  AND state IN ('open', 'in_progress'));
    PERFORM asset_ops(false);
    INSERT INTO movements (actor, kind, asset_id, commodity_id, bin_id, note)
    VALUES (current_actor(), 'asset_received', a.id, p_commodity, p_bin, a.serial);
    RETURN a.id;
END $$;

-- Put an asset into a bin: a stock move, a put-away from a cart, or pulling
-- an installed part. A part that was installed is graded 'used' unless told
-- otherwise.
CREATE FUNCTION asset_to_bin(p_asset bigint, p_bin bigint, p_condition text DEFAULT NULL)
RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    a assets%ROWTYPE := asset_for_change(p_asset);
    c text;
BEGIN
    IF a.status = 'out' THEN
        RAISE EXCEPTION 'asset % is out with %; use return_asset when it comes back', p_asset, a.external;
    END IF;
    c := coalesce(p_condition,
                  CASE WHEN a.status = 'installed' AND a.condition = 'new' THEN 'used' ELSE a.condition END);
    PERFORM asset_ops(true);
    PERFORM asset_place(a, 'in_stock', p_bin, NULL, NULL, NULL, NULL, NULL);
    UPDATE assets SET condition = c WHERE id = p_asset;
    PERFORM asset_ops(false);
    INSERT INTO movements (actor, kind, asset_id, commodity_id, bin_id, from_host_asset_id, note)
    VALUES (current_actor(), 'asset_to_bin', p_asset, a.commodity_id, p_bin,
            CASE WHEN a.status = 'installed' THEN a.parent_asset_id END, 'from ' || asset_place_text(a));
    PERFORM host_review_check(CASE WHEN a.status = 'installed' THEN a.parent_asset_id END);
END $$;

-- Put an asset into a cart: a pick from a bin, or pulling an installed part.
CREATE FUNCTION asset_to_cart(p_asset bigint, p_cart bigint) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    a assets%ROWTYPE := asset_for_change(p_asset);
BEGIN
    IF a.status = 'out' THEN
        RAISE EXCEPTION 'asset % is out with %; use return_asset when it comes back', p_asset, a.external;
    END IF;
    PERFORM cart_must_be_open(p_cart);
    PERFORM asset_reservation_check(a);
    PERFORM asset_ops(true);
    PERFORM asset_place(a, 'in_cart', NULL, p_cart, NULL, NULL, NULL, NULL);
    IF a.status = 'installed' AND a.condition = 'new' THEN
        UPDATE assets SET condition = 'used' WHERE id = p_asset;
    END IF;
    PERFORM asset_ops(false);
    INSERT INTO movements (actor, kind, asset_id, commodity_id, cart_id, from_host_asset_id, note)
    VALUES (current_actor(), 'asset_to_cart', p_asset, a.commodity_id, p_cart,
            CASE WHEN a.status = 'installed' THEN a.parent_asset_id END, 'from ' || asset_place_text(a));
    PERFORM host_review_check(CASE WHEN a.status = 'installed' THEN a.parent_asset_id END);
END $$;

-- Install an asset, from a bin, a cart or where it is installed now. Either:
--   * a rack enclosure at a rack position: give p_location. One enclosure per position.
--   * anything else inside another asset: give p_parent, and p_slot or p_unit.
-- Inside an enclosure, a device whose commodity has height_units needs p_unit, the
-- lowest U it occupies. It must fit the enclosure and not overlap another device.
CREATE FUNCTION install_asset(p_asset bigint, p_parent bigint DEFAULT NULL, p_slot text DEFAULT NULL,
                              p_location bigint DEFAULT NULL, p_unit integer DEFAULT NULL)
RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    a      assets%ROWTYPE := asset_for_change(p_asset);
    c      commodities%ROWTYPE;
    st     text;
    cap    integer;
    taken  bigint;
    v_slot text := nullif(btrim(p_slot), '');
BEGIN
    IF a.status = 'out' THEN
        RAISE EXCEPTION 'asset % is out with %; use return_asset when it comes back', p_asset, a.external;
    END IF;
    IF num_nonnulls(p_parent, p_location) <> 1 THEN
        RAISE EXCEPTION 'install an asset either inside another asset or at a rack position';
    END IF;
    IF a.condition = 'faulty' THEN
        RAISE EXCEPTION 'asset % is marked faulty and cannot be installed', p_asset;
    END IF;
    SELECT * INTO c FROM commodities WHERE id = a.commodity_id;
    IF p_parent IS NOT NULL THEN
        SELECT p.status, pc.enclosure_units INTO st, cap
        FROM assets p JOIN commodities pc ON pc.id = p.commodity_id WHERE p.id = p_parent;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'asset % does not exist', p_parent;
        END IF;
        IF st IN ('out', 'disposed') THEN
            RAISE EXCEPTION 'asset % is not on site', p_parent;
        END IF;
        IF c.enclosure_units IS NOT NULL THEN
            RAISE EXCEPTION 'asset % is a rack enclosure; it goes at a rack position, not inside another asset', p_asset;
        END IF;
        -- An asset cannot go inside itself or inside something it contains.
        IF EXISTS (
            WITH RECURSIVE up AS (
                SELECT id, parent_asset_id FROM assets WHERE id = p_parent
                UNION ALL
                SELECT p.id, p.parent_asset_id FROM assets p JOIN up ON p.id = up.parent_asset_id)
            SELECT 1 FROM up WHERE id = p_asset) THEN
            RAISE EXCEPTION 'asset % cannot be installed inside itself or its own parts', p_asset;
        END IF;
        IF cap IS NOT NULL AND c.height_units IS NOT NULL THEN
            IF p_unit IS NULL THEN
                RAISE EXCEPTION 'asset % is % U high; give the lowest rack unit it occupies', p_asset, c.height_units;
            END IF;
            IF p_unit < 1 OR p_unit + c.height_units - 1 > cap THEN
                RAISE EXCEPTION 'units % to % do not fit in a % U enclosure',
                    p_unit, p_unit + c.height_units - 1, cap;
            END IF;
            SELECT o.id INTO taken
            FROM assets o JOIN commodities oc ON oc.id = o.commodity_id
            WHERE o.parent_asset_id = p_parent AND o.id <> p_asset AND o.start_unit IS NOT NULL
              AND o.start_unit <= p_unit + c.height_units - 1
              AND o.start_unit + oc.height_units - 1 >= p_unit
            LIMIT 1;
            IF FOUND THEN
                RAISE EXCEPTION 'units % to % in asset % overlap asset %',
                    p_unit, p_unit + c.height_units - 1, p_parent, taken;
            END IF;
            v_slot := coalesce(v_slot, 'U' || p_unit);
        ELSIF p_unit IS NOT NULL THEN
            RAISE EXCEPTION 'a rack unit only applies to a rack-mounted device going into an enclosure';
        END IF;
        SELECT id INTO taken FROM assets
        WHERE parent_asset_id = p_parent AND slot = v_slot AND id <> p_asset;
        IF FOUND THEN
            RAISE EXCEPTION 'slot % in asset % is already taken by asset %', v_slot, p_parent, taken;
        END IF;
    ELSE
        IF NOT EXISTS (SELECT 1 FROM locations
                       WHERE id = p_location AND retired_at IS NULL AND kind = 'rack_position') THEN
            RAISE EXCEPTION 'location % is not an active rack position', p_location;
        END IF;
        IF c.enclosure_units IS NULL THEN
            RAISE EXCEPTION 'only a rack enclosure stands at a rack position; install asset % inside an enclosure', p_asset;
        END IF;
        IF p_unit IS NOT NULL THEN
            RAISE EXCEPTION 'a rack unit only applies to a rack-mounted device going into an enclosure';
        END IF;
        SELECT id INTO taken FROM assets WHERE location_id = p_location AND id <> p_asset;
        IF FOUND THEN
            RAISE EXCEPTION 'rack position % already holds asset %', p_location, taken;
        END IF;
    END IF;

    PERFORM asset_reservation_check(a);
    PERFORM asset_ops(true);
    PERFORM asset_place(a, 'installed', NULL, NULL, p_parent, p_location, v_slot, NULL);
    -- It has been used, so it is no longer held for anything.
    UPDATE assets SET reserved_work_order_id = NULL,
                      start_unit = CASE WHEN cap IS NOT NULL AND c.height_units IS NOT NULL THEN p_unit END
    WHERE id = p_asset;
    -- Going into service in a rack means it may hold data again, so an earlier wipe of it,
    -- or of anything inside it, no longer counts. Going into a host that is on a bench,
    -- in a bin or in a cart changes nothing: the state of the drive stays as recorded.
    IF p_location IS NULL AND EXISTS (
        WITH RECURSIVE up AS (
            SELECT id, parent_asset_id, status, location_id FROM assets WHERE id = p_parent
            UNION ALL
            SELECT p.id, p.parent_asset_id, p.status, p.location_id FROM assets p JOIN up ON p.id = up.parent_asset_id)
        SELECT 1 FROM up WHERE parent_asset_id IS NULL AND status = 'installed' AND location_id IS NOT NULL) THEN
        WITH RECURSIVE tree AS (
            SELECT id FROM assets WHERE id = p_asset
            UNION ALL
            SELECT ch.id FROM assets ch JOIN tree ON ch.parent_asset_id = tree.id)
        UPDATE assets SET sanitized_at = NULL, sanitized_by = NULL, sanitize_method = NULL
        WHERE id IN (SELECT id FROM tree) AND sanitized_at IS NOT NULL;
    END IF;
    PERFORM asset_ops(false);
    INSERT INTO movements (actor, kind, asset_id, commodity_id, to_location_id,
                           from_host_asset_id, to_host_asset_id, note)
    VALUES (current_actor(), 'asset_installed', p_asset, a.commodity_id, p_location,
            CASE WHEN a.status = 'installed' THEN a.parent_asset_id END, p_parent,
            coalesce('in asset ' || p_parent, 'at rack position ' || p_location)
            || coalesce(' slot ' || v_slot, '') || ', from ' || asset_place_text(a));
    PERFORM host_review_check(CASE WHEN a.status = 'installed' THEN a.parent_asset_id END);
    PERFORM host_review_check(p_parent);
END $$;

-- Changing what a host holds is a remove, an add, or both.
--   remove: asset_to_cart() or asset_to_bin().   add: install_asset().
-- swap_asset() does both in one step: p_old comes out of its host and p_new goes
-- into the same host, slot and rack unit, both or neither. What it is called
-- afterwards depends only on the host's fingerprint:
--   same model, or a model already accepted for the base -> a repair, no review
--   anything else -> a remove and an add, and a review opens
-- p_old goes to p_bin, else to p_cart, else to the cart p_new came from.
-- p_condition grades the part that came out, e.g. 'faulty'. Returns the change_id
-- that the two log rows share.
CREATE FUNCTION swap_asset(p_old bigint, p_new bigint, p_cart bigint DEFAULT NULL,
                           p_bin bigint DEFAULT NULL, p_condition text DEFAULT NULL)
RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
    o   assets%ROWTYPE;
    n   assets%ROWTYPE;
    cid bigint;
    to_cart bigint;
BEGIN
    SELECT * INTO o FROM assets WHERE id = p_old;
    SELECT * INTO n FROM assets WHERE id = p_new;
    IF o.id IS NULL OR n.id IS NULL THEN
        RAISE EXCEPTION 'asset % does not exist', CASE WHEN o.id IS NULL THEN p_old ELSE p_new END;
    END IF;
    IF p_old = p_new THEN
        RAISE EXCEPTION 'an asset cannot be swapped for itself';
    END IF;
    IF o.status <> 'installed' OR o.parent_asset_id IS NULL THEN
        RAISE EXCEPTION 'asset % is not installed in a host, so there is nothing to swap it out of', p_old;
    END IF;
    to_cart := coalesce(p_cart, n.cart_id);
    IF p_bin IS NULL AND to_cart IS NULL THEN
        RAISE EXCEPTION 'say which cart or bin asset % goes to', p_old;
    END IF;
    cid := nextval('change_seq');
    PERFORM set_config('app.change_id', cid::text, true);
    PERFORM set_config('app.review_hold', 'on', true);  -- judge the host once, after both halves
    IF p_bin IS NOT NULL THEN
        PERFORM asset_to_bin(p_old, p_bin, p_condition);
    ELSE
        PERFORM asset_to_cart(p_old, to_cart);
        IF p_condition IS NOT NULL THEN
            PERFORM set_asset_condition(p_old, p_condition);
        END IF;
    END IF;
    PERFORM install_asset(p_new, o.parent_asset_id, o.slot, NULL, o.start_unit);
    PERFORM set_config('app.change_id', '', true);
    PERFORM set_config('app.review_hold', '', true);
    PERFORM host_review_check(o.parent_asset_id);
    RETURN cid;
END $$;

-- Record that an asset has been sanitized. The wipe can happen where the asset is:
-- installed in a server (in the rack or out of it), in a bin or in a cart. The record
-- stays on the asset until it next goes into service in a rack.
CREATE FUNCTION sanitize_asset(p_asset bigint, p_method text) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    a    assets%ROWTYPE := asset_for_change(p_asset);
BEGIN
    IF a.status = 'out' THEN
        RAISE EXCEPTION 'asset % is out with %; it cannot be sanitized from here', p_asset, a.external;
    END IF;
    IF nullif(btrim(p_method), '') IS NULL THEN
        RAISE EXCEPTION 'say how the asset was sanitized';
    END IF;

    PERFORM asset_ops(true);
    UPDATE assets SET sanitized_at = now(), sanitized_by = current_actor(), sanitize_method = btrim(p_method)
    WHERE id = p_asset;
    PERFORM asset_ops(false);
    INSERT INTO movements (actor, kind, asset_id, commodity_id, note)
    VALUES (current_actor(), 'asset_sanitized', p_asset, a.commodity_id,
            btrim(p_method) || ', while ' || asset_place_text(a));
END $$;

-- Transfer an asset to a vendor's location (kind external, exit kind vendor), expecting
-- it back. Whatever is installed inside it goes with it. p_reference is the RMA or
-- ticket number, if there is one.
CREATE FUNCTION send_asset_out(p_asset bigint, p_location bigint, p_reference text DEFAULT NULL)
RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    a    assets%ROWTYPE := asset_for_change(p_asset);
    dest locations%ROWTYPE;
    bad  bigint;
    ext  text;
BEGIN
    IF a.status = 'out' THEN
        RAISE EXCEPTION 'asset % is already out with %', p_asset, a.external;
    END IF;
    SELECT * INTO dest FROM locations WHERE id = p_location AND retired_at IS NULL;
    IF NOT FOUND OR dest.exit_kind IS DISTINCT FROM 'vendor' THEN
        RAISE EXCEPTION 'location % is not an active vendor location', p_location;
    END IF;
    bad := asset_unsanitized_inside(p_asset);
    IF bad IS NOT NULL AND asset_wipe_required(p_asset) THEN
        RAISE EXCEPTION 'asset % holds data and has not been sanitized; it cannot leave the site', bad;
    END IF;
    ext := dest.name || coalesce(' ' || nullif(btrim(p_reference), ''), '');
    PERFORM asset_reservation_check(a);
    PERFORM asset_ops(true);
    PERFORM asset_place(a, 'out', NULL, NULL, NULL, p_location, NULL, ext);
    PERFORM asset_ops(false);
    INSERT INTO movements (actor, kind, asset_id, commodity_id, to_location_id, from_host_asset_id, note)
    VALUES (current_actor(), 'asset_sent_out', p_asset, a.commodity_id, p_location,
            CASE WHEN a.status = 'installed' THEN a.parent_asset_id END,
            'to ' || ext || ', from ' || asset_place_text(a)
            || CASE WHEN bad IS NOT NULL THEN ', unwiped (not required here)' ELSE '' END);
    PERFORM host_review_check(CASE WHEN a.status = 'installed' THEN a.parent_asset_id END);
END $$;

-- An asset comes back from a vendor into a bin.
CREATE FUNCTION return_asset(p_asset bigint, p_bin bigint, p_condition text DEFAULT 'tested')
RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    a assets%ROWTYPE := asset_for_change(p_asset);
BEGIN
    IF a.status <> 'out' THEN
        RAISE EXCEPTION 'asset % is not out with a vendor', p_asset;
    END IF;
    PERFORM asset_ops(true);
    PERFORM asset_place(a, 'in_stock', p_bin, NULL, NULL, NULL, NULL, NULL);
    UPDATE assets SET condition = p_condition WHERE id = p_asset;
    PERFORM asset_ops(false);
    INSERT INTO movements (actor, kind, asset_id, commodity_id, bin_id, note)
    VALUES (current_actor(), 'asset_returned', p_asset, a.commodity_id, p_bin, 'from ' || a.external);
END $$;

-- Change an asset's condition grade: new, used, tested or faulty.
CREATE FUNCTION set_asset_condition(p_asset bigint, p_condition text, p_note text DEFAULT NULL)
RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    a assets%ROWTYPE := asset_for_change(p_asset);
BEGIN
    PERFORM asset_ops(true);
    UPDATE assets SET condition = p_condition WHERE id = p_asset;
    PERFORM asset_ops(false);
    INSERT INTO movements (actor, kind, asset_id, commodity_id, note)
    VALUES (current_actor(), 'asset_condition', p_asset, a.commodity_id,
            a.condition || ' -> ' || p_condition || coalesce(': ' || nullif(btrim(p_note), ''), ''));
END $$;

-- Correct the vendor or vendor model recorded for an asset.
CREATE FUNCTION set_asset_vendor(p_asset bigint, p_vendor text, p_vendor_model text) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    a assets%ROWTYPE := asset_for_change(p_asset);
BEGIN
    PERFORM asset_ops(true);
    UPDATE assets SET vendor = nullif(btrim(p_vendor), ''), vendor_model = nullif(btrim(p_vendor_model), '')
    WHERE id = p_asset;
    PERFORM asset_ops(false);
    INSERT INTO movements (actor, kind, asset_id, commodity_id, note)
    VALUES (current_actor(), 'asset_vendor', p_asset, a.commodity_id,
            coalesce(a.vendor, '-') || ' ' || coalesce(a.vendor_model, '-') || ' -> '
            || coalesce(nullif(btrim(p_vendor), ''), '-') || ' ' || coalesce(nullif(btrim(p_vendor_model), ''), '-'));
    PERFORM host_review_check(CASE WHEN a.status = 'installed' THEN a.parent_asset_id END);
END $$;

-- Change who answers for an asset (a team or a person; NULL clears it).
CREATE FUNCTION set_asset_owner(p_asset bigint, p_owner text) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    a assets%ROWTYPE := asset_for_change(p_asset);
BEGIN
    PERFORM asset_ops(true);
    UPDATE assets SET owner = nullif(btrim(p_owner), '') WHERE id = p_asset;
    PERFORM asset_ops(false);
    INSERT INTO movements (actor, kind, asset_id, commodity_id, note)
    VALUES (current_actor(), 'asset_owner', p_asset, a.commodity_id,
            coalesce(a.owner, 'nobody') || ' -> ' || coalesce(nullif(btrim(p_owner), ''), 'nobody'));
END $$;

-- Transfer an asset to a final external location: destroyed, recycled, sold or
-- returned for good. Whatever is installed inside it goes with it. The asset stays on
-- record at that location. Data-bearing assets (it or anything inside it) must be
-- sanitized, unless the location is for destruction, which needs a second person as witness.
CREATE FUNCTION dispose_asset(p_asset bigint, p_location bigint, p_witness text DEFAULT NULL)
RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    a       assets%ROWTYPE := asset_for_change(p_asset);
    dest    locations%ROWTYPE;
    witness text := nullif(lower(btrim(p_witness)), '');
    bad     bigint := asset_unsanitized_inside(p_asset);
BEGIN
    IF a.status = 'installed' THEN
        RAISE EXCEPTION 'asset % is installed; remove it to a bin or cart first', p_asset;
    END IF;
    SELECT * INTO dest FROM locations WHERE id = p_location AND retired_at IS NULL;
    IF NOT FOUND OR dest.kind <> 'external' OR dest.exit_kind = 'vendor' THEN
        RAISE EXCEPTION 'location % is not an active final location (destroyed, recycled, sold or returned)', p_location;
    END IF;
    IF bad IS NOT NULL AND asset_wipe_required(p_asset) THEN
        IF dest.exit_kind = 'destroyed' THEN
            IF witness IS NULL OR witness = lower(current_actor()) THEN
                RAISE EXCEPTION 'destroying a data-bearing asset needs a second person as witness';
            END IF;
        ELSE
            RAISE EXCEPTION 'asset % holds data and has not been sanitized; sanitize it or destroy it', bad;
        END IF;
    END IF;
    PERFORM asset_reservation_check(a);
    PERFORM asset_ops(true);
    -- Record how first: an asset may not be marked disposed without a method.
    UPDATE assets SET disposal_method = dest.exit_kind, disposal_witness = witness, disposed_at = now(),
                      reserved_work_order_id = NULL
    WHERE id = p_asset;
    PERFORM asset_place(a, 'disposed', NULL, NULL, NULL, p_location, NULL, NULL);
    PERFORM asset_ops(false);
    INSERT INTO movements (actor, kind, asset_id, commodity_id, to_location_id, note)
    VALUES (current_actor(), 'asset_disposed', p_asset, a.commodity_id, p_location,
            dest.exit_kind || ' at ' || dest.name || coalesce(', witnessed by ' || witness, '')
            || ', from ' || asset_place_text(a)
            || CASE WHEN bad IS NOT NULL AND dest.exit_kind <> 'destroyed' THEN ', unwiped (not required here)' ELSE '' END);
END $$;


-- ---------------------------------------------------------------------------
-- Full path, computed on read and never stored
-- ---------------------------------------------------------------------------

CREATE VIEW location_paths AS
WITH RECURSIVE tree AS (
    SELECT id, name::text AS path, retired_at
    FROM locations WHERE parent_id IS NULL
    UNION ALL
    SELECT l.id, tree.path || ' / ' || l.name, l.retired_at
    FROM locations l JOIN tree ON l.parent_id = tree.id
)
SELECT id, path, retired_at FROM tree;

-- ---------------------------------------------------------------------------
-- Asset views
-- ---------------------------------------------------------------------------

-- Where each asset physically is. An installed part is wherever the outermost
-- asset that contains it is (drive -> server -> rack -> location).
CREATE VIEW asset_whereabouts AS
WITH RECURSIVE chain AS (
    SELECT id AS asset_id, id AS at_id, parent_asset_id, 0 AS depth FROM assets
    UNION ALL
    SELECT c.asset_id, p.id, p.parent_asset_id, c.depth + 1
    FROM chain c JOIN assets p ON p.id = c.parent_asset_id
), outermost AS (
    SELECT DISTINCT ON (asset_id) asset_id, at_id AS root_id FROM chain ORDER BY asset_id, depth DESC
)
SELECT a.id,
       'AST:' || lpad(a.id::text, 6, '0') AS tag,
       a.commodity_id, c.name AS commodity, c.data_bearing,
       a.serial, a.status, a.condition, a.owner,
       a.parent_asset_id, a.slot,
       o.root_id AS outermost_asset_id,
       r.status AS outermost_status,
       r.bin_id, r.cart_id, r.external,
       coalesce(r.location_id, b.location_id) AS location_id,
       lp.path AS location_path,
       a.sanitized_at, a.disposal_method,
       a.start_unit, c.height_units,
       a.vendor, a.vendor_model,
       pa.serial AS parent_serial,
       -- The rack enclosure it is in, at any depth, when it is racked.
       CASE WHEN rc.enclosure_units IS NOT NULL AND a.id <> r.id THEN r.id END AS rack_asset_id,
       CASE WHEN rc.enclosure_units IS NOT NULL AND a.id <> r.id THEN r.serial END AS rack_serial
FROM assets a
LEFT JOIN assets pa ON pa.id = a.parent_asset_id
JOIN commodities c ON c.id = a.commodity_id
JOIN outermost o ON o.asset_id = a.id
JOIN assets r ON r.id = o.root_id
JOIN commodities rc ON rc.id = r.commodity_id
LEFT JOIN bins b ON b.id = r.bin_id
LEFT JOIN location_paths lp ON lp.id = coalesce(r.location_id, b.location_id);

-- Every change to what a host contains:
--   repair - one part out and one in, in one step, where the model that went in is
--            the same vendor and vendor model, or both models were already accepted
--            for the same class on the host's base. The fingerprint is maintained.
--   remove - a part taken out
--   add    - a part put in
-- A swap to a model that is not accepted shows as a remove and an add that share
-- a change_id.
CREATE VIEW host_changes AS
WITH ev AS (
    SELECT m.id, m.at, m.actor, m.work_order_id, m.reference, m.change_id, m.asset_id, m.commodity_id,
           m.from_host_asset_id, m.to_host_asset_id,
           model_key(a.vendor, a.vendor_model, a.commodity_id) AS model_key
    FROM movements m JOIN assets a ON a.id = m.asset_id
    WHERE m.from_host_asset_id IS NOT NULL OR m.to_host_asset_id IS NOT NULL
), swaps AS (
    SELECT r.change_id, a.to_host_asset_id AS host_asset_id, a.at, a.actor, a.work_order_id, a.reference,
           r.asset_id AS removed_asset_id, r.model_key AS removed_model,
           a.asset_id AS added_asset_id, a.model_key AS added_model,
           (r.model_key = a.model_key
            OR EXISTS (SELECT 1 FROM assets h
                       JOIN accepted_models x ON x.base_model_id = h.base_model_id AND x.model_key = r.model_key
                       JOIN accepted_models y ON y.base_model_id = h.base_model_id AND y.model_key = a.model_key
                                             AND y.part_class_id = x.part_class_id
                       -- judged as things stood at the time of the swap
                       WHERE h.id = a.to_host_asset_id AND x.accepted_at <= a.at AND y.accepted_at <= a.at)) AS like_for_like
    FROM ev r JOIN ev a ON a.change_id = r.change_id
    WHERE r.change_id IS NOT NULL AND r.from_host_asset_id IS NOT NULL AND r.to_host_asset_id IS NULL
      AND a.to_host_asset_id = r.from_host_asset_id
)
SELECT s.host_asset_id, s.at, s.actor, s.work_order_id, s.reference, s.change_id, 'repair' AS kind,
       s.removed_asset_id, s.removed_model, s.added_asset_id, s.added_model
FROM swaps s WHERE s.like_for_like
UNION ALL
SELECT e.from_host_asset_id, e.at, e.actor, e.work_order_id, e.reference, e.change_id, 'remove',
       e.asset_id, e.model_key, NULL, NULL
FROM ev e
WHERE e.from_host_asset_id IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM swaps s WHERE s.change_id = e.change_id AND s.like_for_like)
UNION ALL
SELECT e.to_host_asset_id, e.at, e.actor, e.work_order_id, e.reference, e.change_id, 'add',
       NULL, NULL, e.asset_id, e.model_key
FROM ev e
WHERE e.to_host_asset_id IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM swaps s WHERE s.change_id = e.change_id AND s.like_for_like);

-- Every rack position in every space, with the enclosure standing at it (if any)
-- and how much of that enclosure is used.
CREATE VIEW rack_positions AS
SELECT l.id AS location_id, lp.path, l.name AS position, l.parent_id AS row_id,
       e.id AS enclosure_asset_id, e.serial AS enclosure_serial, ec.enclosure_units,
       coalesce((SELECT sum(dc.height_units) FROM assets d JOIN commodities dc ON dc.id = d.commodity_id
                 WHERE d.parent_asset_id = e.id AND d.start_unit IS NOT NULL), 0) AS units_used
FROM locations l
JOIN location_paths lp ON lp.id = l.id
LEFT JOIN assets e ON e.location_id = l.id
LEFT JOIN commodities ec ON ec.id = e.commodity_id
WHERE l.kind = 'rack_position' AND l.retired_at IS NULL;

-- What is mounted in each enclosure, top unit first.
CREATE VIEW rack_elevation AS
SELECT e.id AS enclosure_asset_id, e.location_id, d.id AS asset_id, dc.name AS commodity, d.serial,
       d.start_unit, d.start_unit + dc.height_units - 1 AS end_unit, d.slot
FROM assets e
JOIN commodities ec ON ec.id = e.commodity_id AND ec.enclosure_units IS NOT NULL
JOIN assets d ON d.parent_asset_id = e.id
JOIN commodities dc ON dc.id = d.commodity_id
ORDER BY e.id, d.start_unit DESC NULLS LAST, d.slot;

-- Lay out rack positions along a row: adds p_count positions, numbered on from
-- the ones already there ('01', '02', ...). Names can be changed afterwards.
CREATE FUNCTION add_rack_positions(p_row bigint, p_count integer) RETURNS SETOF bigint
LANGUAGE plpgsql AS $$
DECLARE
    have integer;
BEGIN
    IF p_count IS NULL OR p_count < 1 THEN
        RAISE EXCEPTION 'give a number of rack positions to add';
    END IF;
    SELECT count(*) INTO have FROM locations WHERE parent_id = p_row AND kind = 'rack_position';
    RETURN QUERY
    INSERT INTO locations (kind, name, parent_id)
    SELECT 'rack_position', lpad((have + g)::text, 2, '0'), p_row FROM generate_series(1, p_count) g
    RETURNING id;
END $$;

-- Where the latest scan of each machine disagrees with the records.
CREATE VIEW asset_discrepancies AS
WITH latest_scan AS (
    SELECT host_serial, max(observed_at) AS observed_at FROM asset_observations GROUP BY host_serial
), seen AS (
    SELECT o.* FROM asset_observations o JOIN latest_scan s USING (host_serial, observed_at)
)
SELECT 'unknown_serial' AS problem, s.host_serial, s.serial, s.slot, NULL::bigint AS asset_id,
       'reported by the hardware but not in the inventory' AS detail
FROM seen s
WHERE NOT EXISTS (SELECT 1 FROM assets a WHERE a.serial = s.serial)
UNION ALL
SELECT 'wrong_place', s.host_serial, s.serial, s.slot, a.id,
       'reported inside ' || s.host_serial || ' but recorded as ' || a.status
       || coalesce(' in asset ' || a.parent_asset_id, '')
FROM seen s
JOIN assets a ON a.serial = s.serial
LEFT JOIN assets p ON p.id = a.parent_asset_id
WHERE a.status <> 'installed' OR p.serial IS DISTINCT FROM s.host_serial
UNION ALL
SELECT 'not_seen', p.serial, a.serial, a.slot, a.id,
       'recorded as installed but missing from the latest scan'
FROM assets a
JOIN assets p ON p.id = a.parent_asset_id
JOIN latest_scan ls ON ls.host_serial = p.serial
WHERE a.status = 'installed' AND a.serial IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM seen s WHERE s.host_serial = p.serial AND s.serial = a.serial);

-- ---------------------------------------------------------------------------
-- Fingerprints: what each host is expected to contain, and drift from it
-- ---------------------------------------------------------------------------

-- A base that hosts already use is frozen. To change it, make a new base
-- so the old expectation stays on record.
CREATE FUNCTION base_requirements_check() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    b bigint := CASE WHEN TG_OP = 'DELETE' THEN OLD.base_model_id ELSE NEW.base_model_id END;
BEGIN
    IF EXISTS (SELECT 1 FROM assets WHERE base_model_id = b) THEN
        RAISE EXCEPTION 'base model % is in use by hosts; create a new base from it instead of editing it', b;
    END IF;
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END $$;

CREATE TRIGGER base_requirements_check BEFORE INSERT OR UPDATE OR DELETE ON base_model_requirements
    FOR EACH ROW EXECUTE FUNCTION base_requirements_check();

CREATE TRIGGER no_delete BEFORE DELETE ON base_models
    FOR EACH ROW EXECUTE FUNCTION forbid_change();
CREATE TRIGGER no_delete BEFORE DELETE ON part_classes
    FOR EACH ROW EXECUTE FUNCTION forbid_change();

-- What each host is expected to contain right now: what its base model says.
CREATE VIEW host_expected AS
SELECT a.id AS asset_id, r.part_class_id, r.expected_count
FROM assets a JOIN base_model_requirements r ON r.base_model_id = a.base_model_id;

-- Installed parts whose class is expected but whose model has not been accepted
-- for the host's base model.
CREATE VIEW host_new_models AS
SELECT h.id AS asset_id, h.base_model_id,
       (SELECT min(e.part_class_id) FROM host_expected e
        JOIN part_class_members m ON m.part_class_id = e.part_class_id
        WHERE e.asset_id = h.id AND m.commodity_id = p.commodity_id) AS part_class_id,
       p.commodity_id, p.vendor, p.vendor_model,
       model_key(p.vendor, p.vendor_model, p.commodity_id) AS model_key,
       count(*)::integer AS installed
FROM assets p
JOIN assets h ON h.id = p.parent_asset_id AND h.base_model_id IS NOT NULL
WHERE p.status = 'installed'
  AND EXISTS (SELECT 1 FROM host_expected e
              JOIN part_class_members m ON m.part_class_id = e.part_class_id
              WHERE e.asset_id = h.id AND m.commodity_id = p.commodity_id)
  AND NOT EXISTS (SELECT 1 FROM host_expected e
                  JOIN part_class_members m ON m.part_class_id = e.part_class_id
                  JOIN accepted_models am ON am.base_model_id = h.base_model_id
                                         AND am.part_class_id = e.part_class_id
                                         AND am.model_key = model_key(p.vendor, p.vendor_model, p.commodity_id)
                  WHERE e.asset_id = h.id AND m.commodity_id = p.commodity_id)
GROUP BY h.id, h.base_model_id, p.commodity_id, p.vendor, p.vendor_model;

-- Expected against what the records say is installed directly in each host.
-- A difference is a state to classify, not an error:
--   within    - the class holds exactly the expected count
--   below     - fewer than expected
--   above     - more than expected
--   unplanned - installed parts that no expected class covers
--   new_model - a part in an expected class whose model is not yet accepted
CREATE VIEW host_drift AS
WITH installed AS (
    SELECT parent_asset_id AS asset_id, commodity_id, count(*)::integer AS n
    FROM assets WHERE status = 'installed' AND parent_asset_id IS NOT NULL
    GROUP BY parent_asset_id, commodity_id
), per_class AS (
    SELECT e.asset_id, e.part_class_id, e.expected_count,
           coalesce((SELECT sum(i.n) FROM installed i
                     JOIN part_class_members m ON m.commodity_id = i.commodity_id
                     WHERE i.asset_id = e.asset_id AND m.part_class_id = e.part_class_id), 0)::integer AS installed
    FROM host_expected e
)
SELECT p.asset_id, p.part_class_id, pc.name AS part_class, NULL::bigint AS commodity_id,
       p.expected_count, p.installed,
       CASE WHEN p.installed < p.expected_count THEN 'below'
            WHEN p.installed > p.expected_count THEN 'above'
            ELSE 'within' END AS state
FROM per_class p JOIN part_classes pc ON pc.id = p.part_class_id
UNION ALL
SELECT i.asset_id, NULL, NULL, i.commodity_id, 0, i.n, 'unplanned'
FROM installed i
JOIN assets h ON h.id = i.asset_id AND h.base_model_id IS NOT NULL
WHERE NOT EXISTS (SELECT 1 FROM host_expected e
                  JOIN part_class_members m ON m.part_class_id = e.part_class_id
                  WHERE e.asset_id = i.asset_id AND m.commodity_id = i.commodity_id)
UNION ALL
SELECT n.asset_id, n.part_class_id, pc.name, n.commodity_id, 0, sum(n.installed)::integer, 'new_model'
FROM host_new_models n JOIN part_classes pc ON pc.id = n.part_class_id
GROUP BY n.asset_id, n.part_class_id, pc.name, n.commodity_id;

-- Give a host its base model, or move it to another one.
CREATE FUNCTION set_host_base(p_host bigint, p_base bigint) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    a assets%ROWTYPE := asset_for_change(p_host);
BEGIN
    IF NOT EXISTS (SELECT 1 FROM base_models
                   WHERE id = p_base AND commodity_id = a.commodity_id AND retired_at IS NULL) THEN
        RAISE EXCEPTION 'base model % is not an active base for this kind of host', p_base;
    END IF;
    PERFORM asset_ops(true);
    UPDATE assets SET base_model_id = p_base WHERE id = p_host;
    PERFORM asset_ops(false);
    INSERT INTO movements (actor, kind, asset_id, commodity_id, to_base_model_id, note)
    VALUES (current_actor(), 'host_base_set', p_host, a.commodity_id, p_base,
            coalesce('base ' || a.base_model_id, 'no base') || ' -> base ' || p_base);
    PERFORM host_review_check(p_host);
END $$;

-- ---------------------------------------------------------------------------
-- Reviews: every change away from a host's fingerprint is reviewed
-- ---------------------------------------------------------------------------

-- Accept a model for a class on a base model, when the base is being set up.
-- Later additions come through accepted reviews.
CREATE FUNCTION accept_model(p_base bigint, p_class bigint, p_commodity bigint,
                             p_vendor text DEFAULT NULL, p_vendor_model text DEFAULT NULL)
RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    v  text;
    vm text;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM part_class_members WHERE part_class_id = p_class AND commodity_id = p_commodity) THEN
        RAISE EXCEPTION 'commodity % is not in part class %', p_commodity, p_class;
    END IF;
    SELECT coalesce(nullif(btrim(p_vendor), ''), manufacturer), coalesce(nullif(btrim(p_vendor_model), ''), part_number)
    INTO v, vm FROM commodities WHERE id = p_commodity;
    INSERT INTO accepted_models (base_model_id, part_class_id, model_key, commodity_id, vendor, vendor_model, accepted_by)
    VALUES (p_base, p_class, model_key(v, vm, p_commodity), p_commodity, v, vm, current_actor())
    ON CONFLICT DO NOTHING;
    IF FOUND THEN
        INSERT INTO movements (actor, kind, commodity_id, note)
        VALUES (current_actor(), 'model_accepted', p_commodity,
                model_key(v, vm, p_commodity) || ' for class ' || p_class || ' on base ' || p_base || ', at setup');
    END IF;
END $$;

-- Each way a host differs from its base model: one row per difference. The key
-- names the difference exactly, so a decision made on one screen cannot land on
-- a host that has changed since.
CREATE VIEW host_differences AS
SELECT d.asset_id, 'count:' || d.part_class_id || ':' || d.installed || '/' || d.expected_count AS diff_key,
       'count'::text AS kind, d.part_class_id, NULL::bigint AS commodity_id, NULL::text AS model_key,
       NULL::text AS vendor, NULL::text AS vendor_model, d.expected_count, d.installed,
       d.part_class || ': ' || d.installed || ' installed, ' || d.expected_count || ' expected' AS line
FROM host_drift d WHERE d.state IN ('below', 'above')
UNION ALL
SELECT d.asset_id, 'unplanned:' || d.commodity_id || ':' || d.installed, 'unplanned',
       (SELECT min(m.part_class_id) FROM part_class_members m WHERE m.commodity_id = d.commodity_id),
       d.commodity_id, NULL, NULL, NULL, 0, d.installed,
       c.name || ': ' || d.installed || ' installed, none expected'
FROM host_drift d JOIN commodities c ON c.id = d.commodity_id WHERE d.state = 'unplanned'
UNION ALL
SELECT n.asset_id, 'model:' || n.part_class_id || ':' || n.model_key, 'new_model', n.part_class_id,
       n.commodity_id, n.model_key, n.vendor, n.vendor_model, 0, n.installed,
       pc.name || ': new model ' || n.model_key
FROM host_new_models n JOIN part_classes pc ON pc.id = n.part_class_id;

-- How a host differs from its base model, in words. NULL when it matches.
CREATE FUNCTION host_difference(p_host bigint) RETURNS text
LANGUAGE sql STABLE AS $$
    SELECT string_agg(line, '; ' ORDER BY line) FROM host_differences WHERE asset_id = p_host
$$;

-- The counts a host would be expected to hold if the differences marked
-- 'base_model' in p_decisions became part of its base model.
CREATE FUNCTION review_target(p_host bigint, p_decisions jsonb)
RETURNS TABLE (class_id bigint, n integer)
LANGUAGE sql STABLE AS $$
    SELECT x.part_class_id, sum(x.cnt)::integer FROM (
        SELECT e.part_class_id,
               coalesce((SELECT d.installed FROM host_differences d
                         WHERE d.asset_id = p_host AND d.kind = 'count' AND d.part_class_id = e.part_class_id
                           AND p_decisions ->> d.diff_key = 'base_model'), e.expected_count) AS cnt
        FROM host_expected e WHERE e.asset_id = p_host
        UNION ALL
        SELECT d.part_class_id, d.installed FROM host_differences d
        WHERE d.asset_id = p_host AND d.kind = 'unplanned' AND p_decisions ->> d.diff_key = 'base_model') x
    GROUP BY x.part_class_id HAVING sum(x.cnt) > 0
$$;

-- Base models that already describe this host as decided: the same counts, and
-- every installed model accepted. With no decisions given, every difference is
-- taken as accepted into the base, which is what a review shows before anyone decides.
CREATE FUNCTION matching_bases(p_host bigint, p_decisions jsonb DEFAULT NULL) RETURNS SETOF bigint
LANGUAGE sql STABLE AS $$
    WITH dec AS (
        SELECT coalesce(p_decisions,
                        (SELECT jsonb_object_agg(diff_key, 'base_model') FROM host_differences WHERE asset_id = p_host),
                        '{}'::jsonb) AS d
    ), t AS (
        SELECT rt.class_id, rt.n FROM dec, review_target(p_host, dec.d) rt
    )
    SELECT b.id FROM base_models b JOIN assets h ON h.id = p_host
    WHERE b.commodity_id = h.commodity_id AND b.retired_at IS NULL AND b.id <> h.base_model_id
      AND NOT EXISTS (SELECT 1 FROM t FULL JOIN (SELECT part_class_id, expected_count FROM base_model_requirements
                                                 WHERE base_model_id = b.id) r ON r.part_class_id = t.class_id
                      WHERE t.n IS DISTINCT FROM r.expected_count)
      AND NOT EXISTS (
          SELECT 1 FROM assets p
          WHERE p.parent_asset_id = p_host AND p.status = 'installed'
            AND EXISTS (SELECT 1 FROM base_model_requirements r
                        JOIN part_class_members m ON m.part_class_id = r.part_class_id
                        WHERE r.base_model_id = b.id AND m.commodity_id = p.commodity_id)
            AND NOT EXISTS (SELECT 1 FROM base_model_requirements r
                            JOIN part_class_members m ON m.part_class_id = r.part_class_id
                            JOIN accepted_models am ON am.base_model_id = b.id AND am.part_class_id = r.part_class_id
                                 AND am.model_key = model_key(p.vendor, p.vendor_model, p.commodity_id)
                            WHERE r.base_model_id = b.id AND m.commodity_id = p.commodity_id)
            -- a model being rejected, or accepted in this same decision, does not count against the base
            AND NOT EXISTS (SELECT 1 FROM dec, host_differences x
                            WHERE x.asset_id = p_host AND x.kind = 'new_model' AND x.commodity_id = p.commodity_id
                              AND x.model_key = model_key(p.vendor, p.vendor_model, p.commodity_id)
                              AND dec.d ->> x.diff_key IN ('reject', 'accept_model')))
    ORDER BY b.id
$$;

-- Why a part should not go into this host, if a lead has rejected its model for
-- the host's base model. NULL when there is nothing to warn about.
CREATE FUNCTION rejected_model_warning(p_host bigint, p_part bigint) RETURNS text
LANGUAGE sql STABLE AS $$
    SELECT rm.model_key || ' was rejected for base model ' || b.name || ' by ' || rm.rejected_by
           || ' on ' || to_char(rm.rejected_at, 'YYYY-MM-DD')
           || coalesce(': ' || rm.note, '') || coalesce(' (' || rm.link || ')', '')
    FROM assets h JOIN assets p ON p.id = p_part
    JOIN base_models b ON b.id = h.base_model_id
    JOIN rejected_models rm ON rm.base_model_id = h.base_model_id
         AND rm.model_key = model_key(p.vendor, p.vendor_model, p.commodity_id)
    WHERE h.id = p_host
    ORDER BY rm.rejected_at DESC LIMIT 1
$$;

-- Called after anything that can change what a host holds or expects. Opens a
-- review when the host has left its base model, and closes one as restored when
-- it has come back. A host still being built is not reviewed for missing parts.
-- Differences a lead has already rejected do not open a second review: the
-- replacement request stands until the host is put back.
CREATE FUNCTION host_review_check(p_host bigint) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    h    assets%ROWTYPE;
    diff text;
    r    bigint;
    q    replacement_requests%ROWTYPE;
    step_to bigint;
BEGIN
    IF p_host IS NULL OR coalesce(current_setting('app.review_hold', true), '') = 'on' THEN
        RETURN;
    END IF;
    SELECT * INTO h FROM assets WHERE id = p_host;
    IF NOT FOUND OR h.base_model_id IS NULL OR h.status IN ('out', 'disposed') THEN
        RETURN;
    END IF;
    diff := host_difference(p_host);
    SELECT id INTO r FROM host_reviews WHERE host_asset_id = p_host AND state = 'open';
    IF diff IS NULL THEN
        IF h.fingerprint_matched_at IS NULL THEN
            PERFORM asset_ops(true);
            UPDATE assets SET fingerprint_matched_at = now() WHERE id = p_host;
            PERFORM asset_ops(false);
        END IF;
        IF r IS NOT NULL THEN
            UPDATE host_reviews SET state = 'restored', closed_at = now() WHERE id = r;
            INSERT INTO movements (actor, kind, asset_id, note)
            VALUES (current_actor(), 'review_restored', p_host, 'review ' || r || ': host matches its base model again');
        END IF;
        FOR q IN UPDATE replacement_requests SET state = 'closed', closed_at = now()
                 WHERE host_asset_id = p_host AND state = 'open' RETURNING * LOOP
            INSERT INTO movements (actor, kind, asset_id, work_order_id, note)
            VALUES (current_actor(), 'replacement_closed', p_host, q.work_order_id,
                    'replacement request ' || q.id || ': host matches its base model again');
        END LOOP;
        RETURN;
    END IF;
    -- Still being built: parts missing, and nothing else, is not a change.
    IF h.fingerprint_matched_at IS NULL
       AND NOT EXISTS (SELECT 1 FROM host_drift WHERE asset_id = p_host AND state NOT IN ('within', 'below')) THEN
        RETURN;
    END IF;
    -- The change is complete and an engineer has already confirmed this step: the
    -- host moves to the new base model by itself. A change made under a work order
    -- is complete when that work order closes, so a part taken out today and
    -- replaced tomorrow on the same job does not move the host in between.
    IF NOT EXISTS (SELECT 1 FROM work_orders w WHERE w.id = current_work_order() AND w.state IN ('open', 'in_progress')) THEN
        SELECT s.to_base_model_id INTO step_to
        FROM base_model_steps s
        WHERE s.from_base_model_id = h.base_model_id AND s.status = 'confirmed'
          AND s.to_base_model_id IN (SELECT matching_bases(p_host))
        ORDER BY s.decided_at LIMIT 1;
        IF step_to IS NOT NULL THEN
            IF r IS NOT NULL THEN
                UPDATE host_reviews SET state = 'followed', closed_at = now(), moved_to_base_id = step_to WHERE id = r;
            END IF;
            INSERT INTO movements (actor, kind, asset_id, to_base_model_id, note)
            VALUES (current_actor(), 'review_followed', p_host, step_to,
                    coalesce('review ' || r || ': ', '') || diff || '. A confirmed step: base ' || h.base_model_id
                    || ' -> base ' || step_to);
            PERFORM set_host_base(p_host, step_to);
            RETURN;
        END IF;
    END IF;
    IF r IS NOT NULL THEN
        UPDATE host_reviews hr SET found = diff WHERE hr.id = r AND hr.found <> diff;
        RETURN;
    END IF;
    -- Nothing new since a lead rejected it: the replacement request already covers it.
    IF NOT EXISTS (SELECT 1 FROM host_differences d WHERE d.asset_id = p_host
                   AND NOT EXISTS (SELECT 1 FROM replacement_requests rq
                                   JOIN review_decisions rd ON rd.review_id = rq.review_id AND rd.decision = 'reject'
                                   WHERE rq.host_asset_id = p_host AND rq.state = 'open'
                                     AND rd.diff_key = d.diff_key)) THEN
        RETURN;
    END IF;
    INSERT INTO host_reviews (host_asset_id, base_model_id, found, opened_by, work_order_id)
    VALUES (p_host, h.base_model_id, diff, current_actor(), current_work_order())
    RETURNING id INTO r;
    INSERT INTO movements (actor, kind, asset_id, note)
    VALUES (current_actor(), 'review_opened', p_host, 'review ' || r || ': ' || diff);
END $$;

-- Ask for a review by hand. A host still being built opens none for missing
-- parts, so this is how "it will run like this" reaches a lead. Returns the review.
CREATE FUNCTION request_review(p_host bigint) RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
    h    assets%ROWTYPE;
    diff text := host_difference(p_host);
    r    bigint;
BEGIN
    SELECT * INTO h FROM assets WHERE id = p_host;
    IF NOT FOUND OR h.base_model_id IS NULL OR h.status IN ('out', 'disposed') THEN
        RAISE EXCEPTION 'asset % has no base model to be reviewed against', p_host;
    END IF;
    SELECT id INTO r FROM host_reviews WHERE host_asset_id = p_host AND state = 'open';
    IF r IS NOT NULL THEN
        RETURN r;
    END IF;
    IF diff IS NULL THEN
        RAISE EXCEPTION 'asset % matches its base model; there is nothing to review', p_host;
    END IF;
    INSERT INTO host_reviews (host_asset_id, base_model_id, found, opened_by, work_order_id)
    VALUES (p_host, h.base_model_id, diff, current_actor(), current_work_order())
    RETURNING id INTO r;
    INSERT INTO movements (actor, kind, asset_id, note)
    VALUES (current_actor(), 'review_opened', p_host, 'review ' || r || ', asked for: ' || diff);
    RETURN r;
END $$;

CREATE FUNCTION open_review(p_review bigint) RETURNS host_reviews
LANGUAGE plpgsql AS $$
DECLARE
    r host_reviews%ROWTYPE;
BEGIN
    SELECT * INTO r FROM host_reviews WHERE id = p_review FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'review % does not exist', p_review;
    END IF;
    IF r.state <> 'open' THEN
        RAISE EXCEPTION 'review % is already %', p_review, r.state;
    END IF;
    RETURN r;
END $$;

-- Check a set of decisions against the host as it stands now: one decision per
-- difference, each one of the three exits, and 'accept_model' only for a model.
CREATE FUNCTION check_decisions(p_host bigint, p_decisions jsonb, p_complete boolean) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    k text;
    d host_differences%ROWTYPE;
BEGIN
    IF p_decisions IS NULL OR jsonb_typeof(p_decisions) <> 'object' THEN
        RAISE EXCEPTION 'give one decision per difference';
    END IF;
    FOR k IN SELECT jsonb_object_keys(p_decisions) LOOP
        SELECT * INTO d FROM host_differences WHERE asset_id = p_host AND diff_key = k;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'the host has changed since this review was shown; look at it again';
        END IF;
        IF p_decisions ->> k NOT IN ('accept_model', 'base_model', 'reject') THEN
            RAISE EXCEPTION '"%" is not a decision; use accept_model, base_model or reject', p_decisions ->> k;
        END IF;
        IF p_decisions ->> k = 'accept_model' AND d.kind <> 'new_model' THEN
            RAISE EXCEPTION '"%" changes how many parts the host holds, so it needs a base model or a rejection', d.line;
        END IF;
    END LOOP;
    IF p_complete THEN
        SELECT * INTO d FROM host_differences x WHERE x.asset_id = p_host AND NOT p_decisions ? x.diff_key LIMIT 1;
        IF FOUND THEN
            RAISE EXCEPTION 'every difference needs a decision; "%" has none', d.line;
        END IF;
    END IF;
END $$;

-- Record a recommendation on an open review: a decision per difference, and a
-- name for a new base model if one is recommended. p_origin is 'ai' or 'person'.
-- Whoever recommends cannot also decide.
CREATE FUNCTION recommend_review(p_review bigint, p_decisions jsonb, p_reason text,
                                 p_origin text DEFAULT 'ai', p_base text DEFAULT NULL) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    r host_reviews%ROWTYPE := open_review(p_review);
BEGIN
    IF nullif(btrim(p_reason), '') IS NULL THEN
        RAISE EXCEPTION 'give the reason for the recommendation';
    END IF;
    PERFORM check_decisions(r.host_asset_id, p_decisions, false);
    UPDATE host_reviews SET recommended = p_decisions, recommended_base = nullif(btrim(p_base), ''),
                            recommended_by = current_actor(), recommended_origin = p_origin,
                            recommendation_reason = btrim(p_reason), recommended_at = now()
    WHERE id = p_review;
    INSERT INTO movements (actor, kind, asset_id, note)
    VALUES (current_actor(), 'review_recommended', r.host_asset_id,
            'review ' || p_review || ' (' || p_origin || '): ' || btrim(p_reason));
END $$;

-- Decide a review: one decision per difference (see host_reviews for the exits).
--   p_decisions  {"<diff_key>": "accept_model" | "base_model" | "reject", ...}
--   p_note, p_link   why; a rejection needs at least one of them
--   p_switch_to  an existing base model that matches the host as decided, or
--   p_new_base   the name for a new one; needed when any decision is 'base_model'
-- A new base is refused when an existing one already matches, so the same
-- platform is not described twice. Returns how the review closed.
CREATE FUNCTION decide_review(p_review bigint, p_decisions jsonb, p_note text DEFAULT NULL, p_link text DEFAULT NULL,
                              p_new_base text DEFAULT NULL, p_switch_to bigint DEFAULT NULL) RETURNS text
LANGUAGE plpgsql AS $$
DECLARE
    r        host_reviews%ROWTYPE := open_review(p_review);
    v_note   text := nullif(btrim(p_note), '');
    v_link   text := nullif(btrim(p_link), '');
    newname  text := nullif(btrim(p_new_base), '');
    n_base   integer;
    n_reject integer;
    matches  bigint[];
    dest     bigint;
    host     assets%ROWTYPE;
    left_over text;
    wanted   text;
    closed   text;
    q        bigint;
    other    bigint;
    own      boolean := setting_on('confirm_own_base_models');
    step     base_model_steps%ROWTYPE;
BEGIN
    IF r.recommended_by = current_actor() THEN
        RAISE EXCEPTION 'a review is decided by someone other than the account that recommended';
    END IF;
    IF r.opened_by = current_actor() AND NOT setting_on('allow_self_review') THEN
        RAISE EXCEPTION 'a review is decided by someone other than the person whose change opened it';
    END IF;
    SELECT * INTO host FROM assets WHERE id = r.host_asset_id;
    PERFORM check_decisions(r.host_asset_id, p_decisions, true);
    SELECT count(*) FILTER (WHERE value = 'base_model'), count(*) FILTER (WHERE value = 'reject')
    INTO n_base, n_reject FROM jsonb_each_text(p_decisions);
    IF n_reject > 0 AND v_note IS NULL AND v_link IS NULL THEN
        RAISE EXCEPTION 'a rejection needs a note or a link to a ticket';
    END IF;
    IF n_base > 0 AND num_nonnulls(newname, p_switch_to) <> 1 THEN
        RAISE EXCEPTION 'name a new base model, or pick the existing one to switch to';
    END IF;
    IF n_base = 0 AND num_nonnulls(newname, p_switch_to) > 0 THEN
        RAISE EXCEPTION 'no difference was given a base model, so there is nothing to move the host to';
    END IF;
    IF EXISTS (SELECT 1 FROM host_differences d WHERE d.asset_id = r.host_asset_id AND d.kind = 'unplanned'
               AND d.part_class_id IS NULL AND p_decisions ->> d.diff_key = 'base_model') THEN
        RAISE EXCEPTION 'a part in this host belongs to no part class; add it to one before it can be in a base model';
    END IF;

    PERFORM set_config('app.review_hold', 'on', true);
    INSERT INTO review_decisions (review_id, diff_key, kind, part_class_id, commodity_id, model_key, found, decision)
    SELECT p_review, d.diff_key, d.kind, d.part_class_id, d.commodity_id, d.model_key, d.line, p_decisions ->> d.diff_key
    FROM host_differences d WHERE d.asset_id = r.host_asset_id;
    SELECT string_agg(rd.found, '; ' ORDER BY rd.found) INTO wanted
    FROM review_decisions rd WHERE rd.review_id = p_review AND rd.decision = 'reject';

    -- Where the host goes, worked out before anything changes.
    IF n_base > 0 THEN
        matches := ARRAY(SELECT matching_bases(r.host_asset_id, p_decisions));
        IF p_switch_to IS NOT NULL THEN
            IF NOT p_switch_to = ANY (matches) THEN
                RAISE EXCEPTION 'base model % does not describe this host as decided', p_switch_to;
            END IF;
            dest := p_switch_to;
        ELSE
            IF cardinality(matches) > 0 THEN
                RAISE EXCEPTION 'base model "%" already describes this host; switch to it instead of making another',
                    (SELECT name FROM base_models WHERE id = matches[1]);
            END IF;
            SELECT s.* INTO step FROM base_model_steps s
            WHERE s.from_base_model_id = r.base_model_id AND s.status = 'rejected'
              AND EXISTS (SELECT 1 FROM review_target(r.host_asset_id, p_decisions) t
                          FULL JOIN host_expected e ON e.asset_id = r.host_asset_id AND e.part_class_id = t.class_id
                          WHERE t.n IS DISTINCT FROM e.expected_count)
              AND NOT EXISTS (SELECT 1 FROM review_target(r.host_asset_id, p_decisions) t
                              FULL JOIN (SELECT part_class_id, expected_count FROM base_model_requirements
                                         WHERE base_model_id = s.to_base_model_id) q ON q.part_class_id = t.class_id
                              WHERE t.n IS DISTINCT FROM q.expected_count)
            LIMIT 1;
            IF FOUND THEN
                RAISE EXCEPTION 'an engineer has already rejected this change from "%"%',
                    (SELECT name FROM base_models WHERE id = r.base_model_id), coalesce(': ' || step.note, '');
            END IF;
            INSERT INTO base_models (commodity_id, name, parent_base_id, status)
            VALUES (host.commodity_id, newname, r.base_model_id, CASE WHEN own THEN 'confirmed' ELSE 'provisional' END)
            RETURNING id INTO dest;
            INSERT INTO base_model_requirements (base_model_id, part_class_id, expected_count, note)
            SELECT dest, t.class_id, t.n,
                   (SELECT o.note FROM base_model_requirements o
                    WHERE o.base_model_id = r.base_model_id AND o.part_class_id = t.class_id)
            FROM review_target(r.host_asset_id, p_decisions) t;
            -- What the old base accepted and rejected carries over.
            INSERT INTO accepted_models (base_model_id, part_class_id, model_key, commodity_id, vendor, vendor_model,
                                         accepted_by, accepted_at, review_id)
            SELECT dest, am.part_class_id, am.model_key, am.commodity_id, am.vendor, am.vendor_model,
                   am.accepted_by, am.accepted_at, am.review_id
            FROM accepted_models am
            WHERE am.base_model_id = r.base_model_id
              AND EXISTS (SELECT 1 FROM base_model_requirements q WHERE q.base_model_id = dest AND q.part_class_id = am.part_class_id);
            INSERT INTO rejected_models (base_model_id, part_class_id, model_key, commodity_id, vendor, vendor_model,
                                         rejected_by, rejected_at, review_id, note, link)
            SELECT dest, rm.part_class_id, rm.model_key, rm.commodity_id, rm.vendor, rm.vendor_model, rm.rejected_by,
                   rm.rejected_at, rm.review_id, rm.note, rm.link
            FROM rejected_models rm WHERE rm.base_model_id = r.base_model_id;
            -- Models taken into the new base, and the parts in any class the old base did not have.
            INSERT INTO accepted_models (base_model_id, part_class_id, model_key, commodity_id, vendor, vendor_model,
                                         accepted_by, review_id)
            SELECT dest, d.part_class_id, d.model_key, d.commodity_id, d.vendor, d.vendor_model, current_actor(), p_review
            FROM host_differences d
            WHERE d.asset_id = r.host_asset_id AND d.kind = 'new_model' AND p_decisions ->> d.diff_key = 'base_model'
            ON CONFLICT DO NOTHING;
            INSERT INTO accepted_models (base_model_id, part_class_id, model_key, commodity_id, vendor, vendor_model,
                                         accepted_by, review_id)
            SELECT DISTINCT dest, d.part_class_id, model_key(p.vendor, p.vendor_model, p.commodity_id),
                   p.commodity_id, p.vendor, p.vendor_model, current_actor(), p_review
            FROM host_differences d
            JOIN assets p ON p.parent_asset_id = r.host_asset_id AND p.status = 'installed' AND p.commodity_id = d.commodity_id
            WHERE d.asset_id = r.host_asset_id AND d.kind = 'unplanned' AND p_decisions ->> d.diff_key = 'base_model'
            ON CONFLICT DO NOTHING;
            INSERT INTO movements (actor, kind, asset_id, note)
            VALUES (current_actor(), 'base_model_created', r.host_asset_id,
                    'base ' || dest || ' (' || newname || ') from base ' || r.base_model_id || ', by review ' || p_review);
        END IF;
    END IF;

    -- The step this host is taking. New, it waits for an engineer; rejected before, it is refused.
    IF dest IS NOT NULL THEN
        SELECT * INTO step FROM base_model_steps WHERE from_base_model_id = r.base_model_id AND to_base_model_id = dest;
        IF FOUND AND step.status = 'rejected' THEN
            RAISE EXCEPTION 'an engineer rejected the change from "%" to "%"%',
                (SELECT name FROM base_models WHERE id = r.base_model_id), (SELECT name FROM base_models WHERE id = dest),
                coalesce(': ' || step.note, '');
        ELSIF NOT FOUND THEN
            INSERT INTO base_model_steps (from_base_model_id, to_base_model_id, status, proposed_by, review_id, decided_by, decided_at)
            VALUES (r.base_model_id, dest, CASE WHEN own THEN 'confirmed' ELSE 'provisional' END, current_actor(), p_review,
                    CASE WHEN own THEN current_actor() END, CASE WHEN own THEN now() END);
            INSERT INTO movements (actor, kind, asset_id, to_base_model_id, note)
            VALUES (current_actor(), CASE WHEN own THEN 'step_confirmed' ELSE 'step_proposed' END, r.host_asset_id, dest,
                    'base ' || r.base_model_id || ' -> base ' || dest || ', by review ' || p_review);
        END IF;
    END IF;

    -- Exit 1: the model is good for this base, and for the base the host moves to.
    INSERT INTO accepted_models (base_model_id, part_class_id, model_key, commodity_id, vendor, vendor_model,
                                 accepted_by, review_id)
    SELECT b, d.part_class_id, d.model_key, d.commodity_id, d.vendor, d.vendor_model, current_actor(), p_review
    FROM review_decisions rd
    JOIN host_differences d ON d.asset_id = r.host_asset_id AND d.diff_key = rd.diff_key
    CROSS JOIN unnest(ARRAY[r.base_model_id, dest]) b
    WHERE rd.review_id = p_review AND rd.decision = 'accept_model' AND b IS NOT NULL
    ON CONFLICT DO NOTHING;
    DELETE FROM rejected_models rm USING review_decisions rd
    WHERE rd.review_id = p_review AND rd.decision = 'accept_model'
      AND rm.base_model_id IN (r.base_model_id, dest) AND rm.part_class_id = rd.part_class_id AND rm.model_key = rd.model_key;
    INSERT INTO movements (actor, kind, asset_id, commodity_id, note)
    SELECT current_actor(), 'model_accepted', r.host_asset_id, rd.commodity_id,
           rd.model_key || ' on base ' || r.base_model_id || ', by review ' || p_review
    FROM review_decisions rd WHERE rd.review_id = p_review AND rd.decision = 'accept_model';

    -- Exit 3: remember a rejected model, so the next person fitting it is warned.
    INSERT INTO rejected_models (base_model_id, part_class_id, model_key, commodity_id, vendor, vendor_model,
                                 rejected_by, review_id, note, link)
    SELECT b, d.part_class_id, d.model_key, d.commodity_id, d.vendor, d.vendor_model, current_actor(), p_review, v_note, v_link
    FROM review_decisions rd
    JOIN host_differences d ON d.asset_id = r.host_asset_id AND d.diff_key = rd.diff_key
    CROSS JOIN unnest(ARRAY[r.base_model_id, dest]) b
    WHERE rd.review_id = p_review AND rd.decision = 'reject' AND rd.kind = 'new_model' AND b IS NOT NULL
    ON CONFLICT (base_model_id, part_class_id, model_key)
    DO UPDATE SET rejected_by = EXCLUDED.rejected_by, rejected_at = now(), review_id = EXCLUDED.review_id,
                  note = EXCLUDED.note, link = EXCLUDED.link;
    INSERT INTO movements (actor, kind, asset_id, commodity_id, note)
    SELECT current_actor(), 'model_rejected', r.host_asset_id, rd.commodity_id,
           rd.model_key || ' on base ' || r.base_model_id || ', by review ' || p_review
    FROM review_decisions rd WHERE rd.review_id = p_review AND rd.decision = 'reject' AND rd.kind = 'new_model';

    -- Exit 2: the host moves to the base model that describes it.
    IF dest IS NOT NULL THEN
        PERFORM set_host_base(r.host_asset_id, dest);
    END IF;

    -- Whatever still differs must be exactly what was rejected.
    SELECT string_agg(d.line, '; ' ORDER BY d.line) INTO left_over
    FROM host_differences d WHERE d.asset_id = r.host_asset_id
      AND NOT EXISTS (SELECT 1 FROM review_decisions rd
                      WHERE rd.review_id = p_review AND rd.decision = 'reject' AND rd.diff_key = d.diff_key);
    IF left_over IS NOT NULL THEN
        RAISE EXCEPTION 'these decisions do not fit together; the host would still differ by: %', left_over;
    END IF;

    closed := CASE WHEN n_reject > 0 THEN 'rejected' ELSE 'accepted' END;
    UPDATE host_reviews SET state = closed, decided_by = current_actor(), decided_at = now(), closed_at = now(),
                            decision_note = v_note, decision_link = v_link, moved_to_base_id = dest
    WHERE id = p_review;
    INSERT INTO movements (actor, kind, asset_id, note)
    VALUES (current_actor(), 'review_' || closed, r.host_asset_id,
            'review ' || p_review || ': '
            || (SELECT string_agg(rd.found || ' -> ' || rd.decision, '; ' ORDER BY rd.found) FROM review_decisions rd WHERE rd.review_id = p_review)
            || coalesce('. ' || v_note, '') || coalesce(' (' || v_link || ')', ''));
    IF n_reject > 0 THEN
        INSERT INTO replacement_requests (review_id, host_asset_id, work_order_id, wanted, note, link, requested_by)
        VALUES (p_review, r.host_asset_id, r.work_order_id, wanted, v_note, v_link, current_actor())
        RETURNING id INTO q;
        INSERT INTO movements (actor, kind, asset_id, work_order_id, note)
        VALUES (current_actor(), 'replacement_requested', r.host_asset_id, r.work_order_id,
                'replacement request ' || q || ': put back ' || wanted);
    END IF;
    PERFORM set_config('app.review_hold', '', true);
    PERFORM host_review_check(r.host_asset_id);
    -- A model accepted here may settle open reviews on other hosts of the same base.
    FOR other IN SELECT host_asset_id FROM host_reviews
                 WHERE state = 'open' AND base_model_id IN (r.base_model_id, dest) LOOP
        PERFORM host_review_check(other);
    END LOOP;
    RETURN closed;
END $$;

-- An engineer confirms a step: the change from one base model to another is
-- approved. The new base model stops being provisional, and any host on the first
-- base model that has already made the same change moves across now.
CREATE FUNCTION confirm_step(p_from bigint, p_to bigint, p_note text DEFAULT NULL) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    st    base_model_steps%ROWTYPE;
    other bigint;
BEGIN
    SELECT * INTO st FROM base_model_steps WHERE from_base_model_id = p_from AND to_base_model_id = p_to FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no host has taken a step from base model % to base model %', p_from, p_to;
    END IF;
    IF st.status <> 'provisional' THEN
        RAISE EXCEPTION 'this step has already been %', st.status;
    END IF;
    -- An account's engineer function may be limited by part and by model. Someone
    -- with no engineer function at all is refused by the log's check, as before.
    IF EXISTS (SELECT 1 FROM accounts WHERE name = current_actor() AND active)
       AND may(current_actor(), ARRAY['engineer']) AND NOT may_engineer(current_actor(), p_from, p_to) THEN
        RAISE EXCEPTION '%', engineer_refusal(current_actor(), p_from, p_to);
    END IF;
    IF st.proposed_by = current_actor() AND NOT setting_on('confirm_own_base_models') THEN
        RAISE EXCEPTION 'a step is confirmed by someone other than the person who proposed it';
    END IF;
    UPDATE base_model_steps SET status = 'confirmed', decided_by = current_actor(), decided_at = now(),
                                note = nullif(btrim(p_note), '')
    WHERE from_base_model_id = p_from AND to_base_model_id = p_to;
    UPDATE base_models SET status = 'confirmed' WHERE id = p_to AND status = 'provisional';
    INSERT INTO movements (actor, kind, to_base_model_id, note)
    VALUES (current_actor(), 'step_confirmed', p_to,
            'base ' || p_from || ' -> base ' || p_to || coalesce(': ' || nullif(btrim(p_note), ''), ''));
    FOR other IN SELECT h.id FROM assets h WHERE h.base_model_id = p_from AND h.status NOT IN ('out', 'disposed')
                 AND host_difference(h.id) IS NOT NULL LOOP
        PERFORM host_review_check(other);
    END LOOP;
END $$;

-- An engineer rejects a step, with a reason. It is a revert: every host that took
-- the step goes back to the base model it came from and gets a replacement request,
-- because its hardware still has to be put right. The reviews that took the step
-- are marked rejected. A base model left with no hosts and no other way in is retired.
-- Returns the hosts that were reverted.
CREATE FUNCTION reject_step(p_from bigint, p_to bigint, p_note text) RETURNS SETOF bigint
LANGUAGE plpgsql AS $$
DECLARE
    st     base_model_steps%ROWTYPE;
    v_note text := nullif(btrim(p_note), '');
    rv     host_reviews%ROWTYPE;
    wanted text;
    q      bigint;
BEGIN
    SELECT * INTO st FROM base_model_steps WHERE from_base_model_id = p_from AND to_base_model_id = p_to FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'no host has taken a step from base model % to base model %', p_from, p_to;
    END IF;
    IF st.status <> 'provisional' THEN
        RAISE EXCEPTION 'this step has already been %', st.status;
    END IF;
    -- An account's engineer function may be limited by part and by model. Someone
    -- with no engineer function at all is refused by the log's check, as before.
    IF EXISTS (SELECT 1 FROM accounts WHERE name = current_actor() AND active)
       AND may(current_actor(), ARRAY['engineer']) AND NOT may_engineer(current_actor(), p_from, p_to) THEN
        RAISE EXCEPTION '%', engineer_refusal(current_actor(), p_from, p_to);
    END IF;
    IF st.proposed_by = current_actor() AND NOT setting_on('confirm_own_base_models') THEN
        RAISE EXCEPTION 'a step is rejected by someone other than the person who proposed it';
    END IF;
    IF v_note IS NULL THEN
        RAISE EXCEPTION 'say why the change is rejected';
    END IF;
    UPDATE base_model_steps SET status = 'rejected', decided_by = current_actor(), decided_at = now(), note = v_note
    WHERE from_base_model_id = p_from AND to_base_model_id = p_to;
    INSERT INTO movements (actor, kind, to_base_model_id, note)
    VALUES (current_actor(), 'step_rejected', p_to, 'base ' || p_from || ' -> base ' || p_to || ': ' || v_note);

    PERFORM set_config('app.review_hold', 'on', true);
    FOR rv IN SELECT r.* FROM host_reviews r JOIN assets h ON h.id = r.host_asset_id
              WHERE r.base_model_id = p_from AND r.moved_to_base_id = p_to AND h.base_model_id = p_to
                AND h.status NOT IN ('out', 'disposed')
                AND r.id = (SELECT max(x.id) FROM host_reviews x WHERE x.host_asset_id = r.host_asset_id
                            AND x.base_model_id = p_from AND x.moved_to_base_id = p_to)
              ORDER BY r.id LOOP
        PERFORM set_host_base(rv.host_asset_id, p_from);
        -- Back on the old base model the host differs again, by what the review had taken into the new one.
        UPDATE review_decisions SET decision = 'reject' WHERE review_id = rv.id AND decision = 'base_model';
        UPDATE host_reviews SET state = 'rejected',
               decision_note = concat_ws(' ', decision_note, 'Overturned by ' || current_actor() || ': ' || v_note)
        WHERE id = rv.id;
        wanted := coalesce(host_difference(rv.host_asset_id), rv.found);
        INSERT INTO replacement_requests (review_id, host_asset_id, work_order_id, wanted, note, requested_by)
        VALUES (rv.id, rv.host_asset_id, rv.work_order_id, wanted, v_note, current_actor())
        RETURNING id INTO q;
        INSERT INTO movements (actor, kind, asset_id, work_order_id, note)
        VALUES (current_actor(), 'replacement_requested', rv.host_asset_id, rv.work_order_id,
                'replacement request ' || q || ': ' || wanted || '. The step to base ' || p_to || ' was rejected');
        RETURN NEXT rv.host_asset_id;
    END LOOP;
    PERFORM set_config('app.review_hold', '', true);

    UPDATE base_models b SET status = 'rejected', retired_at = now()
    WHERE b.id = p_to AND b.status = 'provisional'
      AND NOT EXISTS (SELECT 1 FROM assets h WHERE h.base_model_id = b.id AND h.status NOT IN ('out', 'disposed'))
      AND NOT EXISTS (SELECT 1 FROM base_model_steps s WHERE s.to_base_model_id = b.id AND s.status <> 'rejected');
END $$;

-- Steps waiting for an engineer, with what each changes and how many hosts are on it.
CREATE VIEW steps_waiting AS
SELECT s.from_base_model_id, fb.name AS from_base_model, s.to_base_model_id, tb.name AS to_base_model,
       c.name AS host_model, s.proposed_by, s.proposed_at, s.review_id,
       (SELECT count(*) FROM assets h WHERE h.base_model_id = s.to_base_model_id
          AND h.status NOT IN ('out', 'disposed'))::integer AS hosts,
       (SELECT string_agg(pc.name || ' ' || coalesce(o.expected_count, 0) || ' -> ' || coalesce(n.expected_count, 0), ', ' ORDER BY pc.name)
        FROM (SELECT * FROM base_model_requirements WHERE base_model_id = s.to_base_model_id) n
        FULL JOIN (SELECT * FROM base_model_requirements WHERE base_model_id = s.from_base_model_id) o
             ON o.part_class_id = n.part_class_id
        JOIN part_classes pc ON pc.id = coalesce(n.part_class_id, o.part_class_id)
        WHERE n.expected_count IS DISTINCT FROM o.expected_count) AS parts_changed,
       (SELECT string_agg(pc.name || ': ' || am.model_key, ', ' ORDER BY am.model_key) FROM accepted_models am
        JOIN part_classes pc ON pc.id = am.part_class_id
        WHERE am.base_model_id = s.to_base_model_id
          AND NOT EXISTS (SELECT 1 FROM accepted_models o WHERE o.base_model_id = s.from_base_model_id
                          AND o.part_class_id = am.part_class_id AND o.model_key = am.model_key)) AS models_added
FROM base_model_steps s
JOIN base_models fb ON fb.id = s.from_base_model_id
JOIN base_models tb ON tb.id = s.to_base_model_id
JOIN commodities c ON c.id = tb.commodity_id
WHERE s.status = 'provisional';

-- Where each host with a base model stands.
--   out_of_fingerprint - it differs right now (a review is open, or one was rejected)
CREATE VIEW host_fingerprint_status AS
SELECT h.id AS host_asset_id, h.serial, h.base_model_id, b.name AS base,
       h.fingerprint_matched_at IS NOT NULL AS commissioned,
       host_difference(h.id) IS NOT NULL AS out_of_fingerprint,
       host_difference(h.id) AS difference,
       (SELECT id FROM host_reviews r WHERE r.host_asset_id = h.id AND r.state = 'open') AS open_review_id,
       (SELECT max(id) FROM replacement_requests q WHERE q.host_asset_id = h.id AND q.state = 'open') AS replacement_request_id
FROM assets h JOIN base_models b ON b.id = h.base_model_id
WHERE h.status NOT IN ('out', 'disposed');

-- Every base model, with how many hosts are on it and how it differs from its
-- parent. Many bases with one host each is not a fault to hide: it is what the
-- fleet actually looks like.
CREATE VIEW base_model_lineage AS
SELECT b.id, b.commodity_id, b.name, b.status, b.parent_base_id, p.name AS parent, b.created_at, b.retired_at,
       (SELECT count(*) FROM assets a WHERE a.base_model_id = b.id AND a.status NOT IN ('out', 'disposed'))::integer AS hosts,
       (SELECT string_agg(pc.name || ' ' || coalesce(o.expected_count, 0) || ' -> ' || coalesce(n.expected_count, 0), ', ' ORDER BY pc.name)
        FROM (SELECT * FROM base_model_requirements WHERE base_model_id = b.id) n
        FULL JOIN (SELECT * FROM base_model_requirements WHERE base_model_id = b.parent_base_id) o
             ON o.part_class_id = n.part_class_id
        JOIN part_classes pc ON pc.id = coalesce(n.part_class_id, o.part_class_id)
        WHERE b.parent_base_id IS NOT NULL AND n.expected_count IS DISTINCT FROM o.expected_count) AS counts_changed,
       (SELECT string_agg(am.model_key, ', ' ORDER BY am.model_key) FROM accepted_models am
        WHERE am.base_model_id = b.id AND b.parent_base_id IS NOT NULL
          AND NOT EXISTS (SELECT 1 FROM accepted_models o WHERE o.base_model_id = b.parent_base_id
                          AND o.part_class_id = am.part_class_id AND o.model_key = am.model_key)) AS models_added
FROM base_models b LEFT JOIN base_models p ON p.id = b.parent_base_id;

-- ---------------------------------------------------------------------------
-- Work orders: break-fix, project installs, reservation and progress
-- ---------------------------------------------------------------------------

CREATE FUNCTION work_order_must_be_active(p_wo bigint) RETURNS work_orders
LANGUAGE plpgsql AS $$
DECLARE
    w work_orders%ROWTYPE;
BEGIN
    SELECT * INTO w FROM work_orders WHERE id = p_wo FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'work order % does not exist', p_wo;
    END IF;
    IF w.state IN ('done', 'cancelled') THEN
        RAISE EXCEPTION 'work order % is %', p_wo, w.state;
    END IF;
    RETURN w;
END $$;

-- Lines and targets cannot change once the work is closed.
CREATE FUNCTION work_order_parts_check() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    PERFORM work_order_must_be_active(CASE WHEN TG_OP = 'DELETE' THEN OLD.work_order_id ELSE NEW.work_order_id END);
    RETURN CASE WHEN TG_OP = 'DELETE' THEN OLD ELSE NEW END;
END $$;

CREATE TRIGGER work_order_parts_check BEFORE INSERT OR UPDATE OR DELETE ON work_order_lines
    FOR EACH ROW EXECUTE FUNCTION work_order_parts_check();
CREATE TRIGGER work_order_parts_check BEFORE INSERT OR UPDATE OR DELETE ON work_order_targets
    FOR EACH ROW EXECUTE FUNCTION work_order_parts_check();
CREATE TRIGGER no_delete BEFORE DELETE ON work_orders
    FOR EACH ROW EXECUTE FUNCTION forbid_change();

-- Open a work order, optionally paired with an issue in an outside system.
-- Returns its id.
CREATE FUNCTION open_work_order(p_kind text, p_title text, p_asset bigint DEFAULT NULL,
                                p_system text DEFAULT NULL, p_key text DEFAULT NULL,
                                p_url text DEFAULT NULL)
RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
    w bigint;
BEGIN
    IF nullif(btrim(p_title), '') IS NULL THEN
        RAISE EXCEPTION 'give the work order a title';
    END IF;
    SELECT id INTO w FROM work_orders
    WHERE external_system = nullif(lower(btrim(p_system)), '') AND external_key = nullif(btrim(p_key), '');
    IF FOUND THEN
        RAISE EXCEPTION '% % is already paired with work order %', lower(btrim(p_system)), btrim(p_key), w;
    END IF;
    INSERT INTO work_orders (kind, title, asset_id, external_system, external_key, external_url, opened_by)
    VALUES (p_kind, btrim(p_title), p_asset, nullif(lower(btrim(p_system)), ''),
            nullif(btrim(p_key), ''), nullif(btrim(p_url), ''), current_actor())
    RETURNING id INTO w;
    INSERT INTO movements (actor, kind, work_order_id, asset_id, note)
    VALUES (current_actor(), 'work_order_opened', w, p_asset,
            p_kind || ': ' || btrim(p_title) || coalesce(' (' || lower(btrim(p_system)) || ' ' || btrim(p_key) || ')', ''));
    RETURN w;
END $$;

-- Pair a work order with an issue in an outside ticket system, or change the pairing.
CREATE FUNCTION link_work_order(p_wo bigint, p_system text, p_key text, p_url text DEFAULT NULL)
RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    other bigint;
BEGIN
    PERFORM work_order_must_be_active(p_wo);
    SELECT id INTO other FROM work_orders
    WHERE external_system = nullif(lower(btrim(p_system)), '') AND external_key = nullif(btrim(p_key), '')
      AND id <> p_wo;
    IF FOUND THEN
        RAISE EXCEPTION '% % is already paired with work order %', lower(btrim(p_system)), btrim(p_key), other;
    END IF;
    UPDATE work_orders SET external_system = nullif(lower(btrim(p_system)), ''),
                           external_key = nullif(btrim(p_key), ''), external_url = nullif(btrim(p_url), '')
    WHERE id = p_wo;
    INSERT INTO movements (actor, kind, work_order_id, note)
    VALUES (current_actor(), 'work_order_linked', p_wo, lower(btrim(p_system)) || ' ' || btrim(p_key));
END $$;

-- Record the working state as the ticket system reports it: open or in_progress.
CREATE FUNCTION set_work_order_state(p_wo bigint, p_state text) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    w work_orders%ROWTYPE := work_order_must_be_active(p_wo);
BEGIN
    IF p_state NOT IN ('open', 'in_progress') THEN
        RAISE EXCEPTION 'use close_work_order to finish or cancel work';
    END IF;
    UPDATE work_orders SET state = p_state WHERE id = p_wo;
    INSERT INTO movements (actor, kind, work_order_id, note)
    VALUES (current_actor(), 'work_order_state', p_wo, w.state || ' -> ' || p_state);
END $$;

-- Link a target to the host that was received for it. If the target names a
-- base model and the host has none, the host is given that base.
CREATE FUNCTION assign_target_asset(p_target bigint, p_asset bigint) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    t work_order_targets%ROWTYPE;
BEGIN
    SELECT * INTO t FROM work_order_targets WHERE id = p_target FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'target % does not exist', p_target;
    END IF;
    UPDATE work_order_targets SET asset_id = p_asset WHERE id = p_target;
    IF t.base_model_id IS NOT NULL
       AND (SELECT base_model_id FROM assets WHERE id = p_asset) IS NULL THEN
        PERFORM set_host_base(p_asset, t.base_model_id);
    END IF;
END $$;

-- Reservation of loose stock -------------------------------------------------

-- Hold p_qty of the loose stock in a bin for a work order.
CREATE FUNCTION reserve_stock(p_wo bigint, p_bin bigint, p_qty integer) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    b    bins%ROWTYPE;
    held integer;
BEGIN
    PERFORM work_order_must_be_active(p_wo);
    IF p_qty IS NULL OR p_qty <= 0 THEN
        RAISE EXCEPTION 'quantity must be positive';
    END IF;
    SELECT * INTO b FROM bins WHERE id = p_bin FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'bin % does not exist', p_bin;
    END IF;
    IF EXISTS (SELECT 1 FROM commodities WHERE id = b.commodity_id AND tracking = 'serialized') THEN
        RAISE EXCEPTION 'bin % holds serialized items; reserve them one at a time with reserve_asset', p_bin;
    END IF;
    SELECT coalesce(sum(quantity), 0) INTO held FROM stock_reservations WHERE bin_id = p_bin;
    IF p_qty > b.quantity - held THEN
        RAISE EXCEPTION 'bin % has only % not already reserved', p_bin, b.quantity - held;
    END IF;
    INSERT INTO stock_reservations (work_order_id, bin_id, quantity) VALUES (p_wo, p_bin, p_qty)
    ON CONFLICT (work_order_id, bin_id) DO UPDATE SET quantity = stock_reservations.quantity + p_qty;
    INSERT INTO movements (actor, kind, work_order_id, bin_id, commodity_id, quantity_delta)
    VALUES (current_actor(), 'stock_reserved', p_wo, p_bin, b.commodity_id, p_qty);
END $$;

-- Give back p_qty of a reservation (all of it when p_qty is omitted).
CREATE FUNCTION release_stock(p_wo bigint, p_bin bigint, p_qty integer DEFAULT NULL) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    held integer;
    n    integer;
BEGIN
    SELECT quantity INTO held FROM stock_reservations
    WHERE work_order_id = p_wo AND bin_id = p_bin FOR UPDATE;
    n := least(coalesce(p_qty, held), held);
    IF coalesce(n, 0) <= 0 THEN
        RAISE EXCEPTION 'work order % has nothing reserved in bin %', p_wo, p_bin;
    END IF;
    UPDATE stock_reservations SET quantity = quantity - n WHERE work_order_id = p_wo AND bin_id = p_bin;
    INSERT INTO movements (actor, kind, work_order_id, bin_id, commodity_id, quantity_delta)
    VALUES (current_actor(), 'stock_released', p_wo, p_bin,
            (SELECT commodity_id FROM bins WHERE id = p_bin), -n);
END $$;

-- Borrow reserved stock for the work order now in effect (app.work_order).
-- Needs a named approver other than the borrower. The loan shows as a
-- shortfall on the lending work order.
CREATE FUNCTION borrow_reserved_stock(p_from_wo bigint, p_bin bigint, p_qty integer, p_approved_by text)
RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    me       bigint := current_work_order();
    approver text := nullif(lower(btrim(p_approved_by)), '');
    held     integer;
    c        bigint;
BEGIN
    IF me IS NULL OR me = p_from_wo THEN
        RAISE EXCEPTION 'set app.work_order to the work order that is borrowing';
    END IF;
    PERFORM work_order_must_be_active(me);
    IF approver IS NULL OR approver = lower(current_actor()) THEN
        RAISE EXCEPTION 'borrowing reserved stock needs approval from someone else';
    END IF;
    IF p_qty IS NULL OR p_qty <= 0 THEN
        RAISE EXCEPTION 'quantity must be positive';
    END IF;
    SELECT quantity INTO held FROM stock_reservations
    WHERE work_order_id = p_from_wo AND bin_id = p_bin FOR UPDATE;
    IF coalesce(held, 0) < p_qty THEN
        RAISE EXCEPTION 'work order % has only % reserved in bin %', p_from_wo, coalesce(held, 0), p_bin;
    END IF;
    SELECT commodity_id INTO c FROM bins WHERE id = p_bin;
    UPDATE stock_reservations SET quantity = quantity - p_qty WHERE work_order_id = p_from_wo AND bin_id = p_bin;
    INSERT INTO stock_reservations (work_order_id, bin_id, quantity) VALUES (me, p_bin, p_qty)
    ON CONFLICT (work_order_id, bin_id) DO UPDATE SET quantity = stock_reservations.quantity + p_qty;
    INSERT INTO movements (actor, kind, work_order_id, bin_id, commodity_id, quantity_delta, note) VALUES
        (current_actor(), 'stock_borrowed', me, p_bin, c, p_qty,
         'from work order ' || p_from_wo || ', approved by ' || approver),
        (current_actor(), 'stock_borrowed', p_from_wo, p_bin, c, -p_qty,
         'to work order ' || me || ', approved by ' || approver);
END $$;

-- Reservation of serialized items --------------------------------------------

CREATE FUNCTION reserve_asset(p_wo bigint, p_asset bigint) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    a assets%ROWTYPE := asset_for_change(p_asset);
BEGIN
    PERFORM work_order_must_be_active(p_wo);
    IF a.status NOT IN ('in_stock', 'in_cart') THEN
        RAISE EXCEPTION 'asset % is %; only items in a bin or cart can be reserved', p_asset, a.status;
    END IF;
    IF a.reserved_work_order_id IS NOT NULL AND a.reserved_work_order_id <> p_wo THEN
        RAISE EXCEPTION 'asset % is already reserved for work order %', p_asset, a.reserved_work_order_id;
    END IF;
    PERFORM asset_ops(true);
    UPDATE assets SET reserved_work_order_id = p_wo WHERE id = p_asset;
    PERFORM asset_ops(false);
    INSERT INTO movements (actor, kind, work_order_id, asset_id, commodity_id)
    VALUES (current_actor(), 'asset_reserved', p_wo, p_asset, a.commodity_id);
END $$;

CREATE FUNCTION release_asset(p_asset bigint) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    a assets%ROWTYPE := asset_for_change(p_asset);
BEGIN
    IF a.reserved_work_order_id IS NULL THEN
        RAISE EXCEPTION 'asset % is not reserved', p_asset;
    END IF;
    PERFORM asset_ops(true);
    UPDATE assets SET reserved_work_order_id = NULL WHERE id = p_asset;
    PERFORM asset_ops(false);
    INSERT INTO movements (actor, kind, work_order_id, asset_id, commodity_id)
    VALUES (current_actor(), 'asset_released', a.reserved_work_order_id, p_asset, a.commodity_id);
END $$;

-- Borrow a reserved asset for the work order now in effect. Needs a named
-- approver other than the borrower.
CREATE FUNCTION borrow_reserved_asset(p_asset bigint, p_approved_by text) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    a        assets%ROWTYPE := asset_for_change(p_asset);
    me       bigint := current_work_order();
    approver text := nullif(lower(btrim(p_approved_by)), '');
BEGIN
    IF me IS NULL THEN
        RAISE EXCEPTION 'set app.work_order to the work order that is borrowing';
    END IF;
    PERFORM work_order_must_be_active(me);
    IF a.reserved_work_order_id IS NULL OR a.reserved_work_order_id = me THEN
        RAISE EXCEPTION 'asset % is not reserved for other work', p_asset;
    END IF;
    IF approver IS NULL OR approver = lower(current_actor()) THEN
        RAISE EXCEPTION 'borrowing a reserved asset needs approval from someone else';
    END IF;
    PERFORM asset_ops(true);
    UPDATE assets SET reserved_work_order_id = me WHERE id = p_asset;
    PERFORM asset_ops(false);
    INSERT INTO movements (actor, kind, work_order_id, asset_id, commodity_id, note) VALUES
        (current_actor(), 'asset_borrowed', me, p_asset, a.commodity_id,
         'from work order ' || a.reserved_work_order_id || ', approved by ' || approver),
        (current_actor(), 'asset_borrowed', a.reserved_work_order_id, p_asset, a.commodity_id,
         'to work order ' || me || ', approved by ' || approver);
END $$;

-- Progress ------------------------------------------------------------------

-- Where each line of a work order stands, derived from scans and never typed.
--   received          came in at the door under this work order
--   reserved_in_stock in bins, held for it
--   kitted            in a cart built for it, not yet handed over
--   staged            in a cart offered for hand-over
--   claimed           in a cart taken over by someone other than its builder
--   installed         serialized items installed, or loose stock used, under it
--   shortfall         needed minus everything reserved, in carts or installed
-- A line and a class that cover the same commodity would both count it.
CREATE VIEW work_order_progress AS
SELECT l.id AS line_id, l.work_order_id,
       coalesce(c.name, pc.name) AS item,
       l.quantity AS needed,
       rec.n AS received, res.n AS reserved_in_stock,
       k.kitted, k.staged, k.claimed, ins.n AS installed,
       greatest(l.quantity - (res.n + k.kitted + k.staged + k.claimed + ins.n), 0) AS shortfall
FROM work_order_lines l
LEFT JOIN commodities c ON c.id = l.commodity_id
LEFT JOIN part_classes pc ON pc.id = l.part_class_id
CROSS JOIN LATERAL (
    SELECT array(SELECT l.commodity_id WHERE l.commodity_id IS NOT NULL
                 UNION
                 SELECT m.commodity_id FROM part_class_members m WHERE m.part_class_id = l.part_class_id) AS ids
) cs
CROSS JOIN LATERAL (
    SELECT coalesce(sum(CASE WHEN m.kind = 'asset_received' THEN 1 ELSE m.quantity_delta END), 0)::integer AS n
    FROM movements m
    WHERE m.work_order_id = l.work_order_id AND m.commodity_id = ANY (cs.ids)
      AND (m.kind = 'asset_received'
           OR (m.kind = 'stock' AND m.quantity_delta > 0 AND m.cart_id IS NULL AND m.transfer_id IS NULL))
) rec
CROSS JOIN LATERAL (
    SELECT (coalesce((SELECT sum(r.quantity) FROM stock_reservations r JOIN bins b ON b.id = r.bin_id
                      WHERE r.work_order_id = l.work_order_id AND b.commodity_id = ANY (cs.ids)), 0)
            + (SELECT count(*) FROM assets a
               WHERE a.reserved_work_order_id = l.work_order_id AND a.status = 'in_stock'
                 AND a.commodity_id = ANY (cs.ids)))::integer AS n
) res
CROSS JOIN LATERAL (
    SELECT coalesce(sum(cl.quantity) FILTER (WHERE ct.status = 'open' AND NOT ct.handed_over), 0)::integer AS kitted,
           coalesce(sum(cl.quantity) FILTER (WHERE ct.status = 'staged'), 0)::integer AS staged,
           coalesce(sum(cl.quantity) FILTER (WHERE ct.status = 'open' AND ct.handed_over), 0)::integer AS claimed
    FROM cart_lines cl
    JOIN carts ct ON ct.id = cl.cart_id AND ct.work_order_id = l.work_order_id AND ct.status <> 'closed'
    WHERE cl.commodity_id = ANY (cs.ids)
) k
CROSS JOIN LATERAL (
    SELECT (coalesce((SELECT sum(-m.quantity_delta) FROM movements m
                      WHERE m.work_order_id = l.work_order_id AND m.kind = 'cart_used'
                        AND m.commodity_id = ANY (cs.ids)), 0)
            + (SELECT count(DISTINCT m.asset_id) FROM movements m
               JOIN assets a ON a.id = m.asset_id AND a.status = 'installed'
               WHERE m.work_order_id = l.work_order_id AND m.kind = 'asset_installed'
                 AND m.commodity_id = ANY (cs.ids)))::integer AS n
) ins;

-- Where each thing a work order builds stands:
--   planned   no host linked yet
--   received  the host exists but is not installed
--   installed installed, but its contents are not yet within its expectation
--   verified  installed and within its expected fingerprint
CREATE VIEW work_order_target_status AS
SELECT t.id AS target_id, t.work_order_id, t.asset_id, t.base_model_id, t.location_id,
       CASE WHEN t.asset_id IS NULL THEN 'planned'
            WHEN a.status <> 'installed' THEN 'received'
            WHEN a.base_model_id IS NULL
                 OR EXISTS (SELECT 1 FROM host_drift d WHERE d.asset_id = t.asset_id AND d.state <> 'within')
                 THEN 'installed'
            ELSE 'verified' END AS stage
FROM work_order_targets t LEFT JOIN assets a ON a.id = t.asset_id;

-- What still stands between a work order and "done".
CREATE FUNCTION work_order_blockers(p_wo bigint) RETURNS text[]
LANGUAGE plpgsql STABLE AS $$
DECLARE
    w   work_orders%ROWTYPE;
    why text[] := '{}';
    n   integer;
BEGIN
    SELECT * INTO w FROM work_orders WHERE id = p_wo;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'work order % does not exist', p_wo;
    END IF;
    SELECT count(*) INTO n FROM carts c
    WHERE c.work_order_id = p_wo AND c.status <> 'closed'
      AND EXISTS (SELECT 1 FROM cart_lines cl WHERE cl.cart_id = c.id AND cl.quantity > 0);
    IF n > 0 THEN
        why := why || format('%s cart(s) for this work still hold items', n);
    END IF;
    SELECT count(*) INTO n FROM work_order_progress WHERE work_order_id = p_wo AND installed < needed;
    IF n > 0 THEN
        why := why || format('%s line(s) are not fully installed', n);
    END IF;
    SELECT count(*) INTO n FROM work_order_target_status WHERE work_order_id = p_wo AND stage <> 'verified';
    IF n > 0 THEN
        why := why || format('%s target(s) are not verified', n);
    END IF;
    IF w.asset_id IS NOT NULL
       AND EXISTS (SELECT 1 FROM host_drift WHERE asset_id = w.asset_id AND state <> 'within') THEN
        why := why || format('asset %s is outside its expected contents', w.asset_id);
    END IF;
    RETURN why;
END $$;

-- Finish ('done') or cancel a work order. Done needs the evidence above;
-- cancelling needs only that no cart for the work still holds items. With
-- p_force the work closes anyway and the open points are written to the log,
-- which is the "warn, do not block" setting. Anything still reserved is released.
CREATE FUNCTION close_work_order(p_wo bigint, p_outcome text DEFAULT 'done', p_force boolean DEFAULT false)
RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    w   work_orders%ROWTYPE := work_order_must_be_active(p_wo);
    why text[];
    touched bigint;
BEGIN
    IF p_outcome NOT IN ('done', 'cancelled') THEN
        RAISE EXCEPTION 'a work order closes as done or cancelled';
    END IF;
    why := work_order_blockers(p_wo);
    IF p_outcome = 'cancelled' THEN
        why := ARRAY(SELECT x FROM unnest(why) x WHERE x LIKE '%cart(s)%');
    END IF;
    IF cardinality(why) > 0 AND NOT p_force THEN
        RAISE EXCEPTION 'work order % cannot be closed yet: %', p_wo, array_to_string(why, '; ');
    END IF;

    UPDATE stock_reservations SET quantity = 0 WHERE work_order_id = p_wo AND quantity > 0;
    PERFORM asset_ops(true);
    UPDATE assets SET reserved_work_order_id = NULL
    WHERE reserved_work_order_id = p_wo AND status <> 'disposed';
    PERFORM asset_ops(false);
    UPDATE work_orders SET state = p_outcome, closed_by = current_actor(), closed_at = now() WHERE id = p_wo;
    INSERT INTO movements (actor, kind, work_order_id, asset_id, note)
    VALUES (current_actor(), 'work_order_closed', p_wo, w.asset_id,
            p_outcome || CASE WHEN cardinality(why) > 0
                              THEN ', closed with open points: ' || array_to_string(why, '; ') ELSE '' END);
    -- The work is over, so a change made under it is complete: a host that took a
    -- confirmed step now moves to its new base model.
    FOR touched IN SELECT host_asset_id FROM host_reviews WHERE state = 'open' AND work_order_id = p_wo LOOP
        PERFORM host_review_check(touched);
    END LOOP;
END $$;

COMMIT;

-- ---------------------------------------------------------------------------
-- Dashboards: what is where, what the fleet is made of, and how it drifts
-- ---------------------------------------------------------------------------

-- What is available in each room, per commodity.
--   available - loose stock in bins, plus serialized items in bins
--   on_carts  - serialized items on a cart last placed in this room
--   installed - serialized items in service in this room, at any depth
CREATE VIEW stock_by_room AS
WITH placed AS (
    SELECT asset_room(a.id) AS room_id, a.commodity_id, a.status
    FROM assets a WHERE a.status IN ('in_stock', 'in_cart', 'installed')
      AND asset_outermost_status(a.id) NOT IN ('out', 'disposed')
), loose AS (
    SELECT location_room(b.location_id) AS room_id, b.commodity_id, sum(b.quantity)::integer AS n
    FROM bins b JOIN commodities c ON c.id = b.commodity_id AND c.tracking <> 'serialized'
    WHERE b.quantity > 0 GROUP BY 1, 2
), per AS (
    SELECT room_id, commodity_id,
           count(*) FILTER (WHERE status = 'in_stock')::integer AS available,
           count(*) FILTER (WHERE status = 'in_cart')::integer AS on_carts,
           count(*) FILTER (WHERE status = 'installed')::integer AS installed
    FROM placed WHERE room_id IS NOT NULL GROUP BY 1, 2
    UNION ALL
    SELECT room_id, commodity_id, n, 0, 0 FROM loose
)
SELECT p.room_id, l.name AS room, p.commodity_id, c.name AS commodity, c.tracking,
       sum(p.available)::integer AS available, sum(p.on_carts)::integer AS on_carts,
       sum(p.installed)::integer AS installed
FROM per p JOIN locations l ON l.id = p.room_id JOIN commodities c ON c.id = p.commodity_id
GROUP BY p.room_id, l.name, p.commodity_id, c.name, c.tracking;

-- The fleet by server model and base model: how many hosts, and how many differ.
CREATE VIEW fleet_by_base_model AS
SELECT c.id AS commodity_id, c.name AS host_model, b.id AS base_model_id, b.name AS base_model,
       b.status AS base_status, pb.name AS came_from,
       count(*)::integer AS hosts,
       count(*) FILTER (WHERE h.base_model_id IS NOT NULL AND host_difference(h.id) IS NOT NULL)::integer AS differing,
       count(*) FILTER (WHERE EXISTS (SELECT 1 FROM host_reviews r
                                      WHERE r.host_asset_id = h.id AND r.state = 'open'))::integer AS open_reviews,
       count(*) FILTER (WHERE EXISTS (SELECT 1 FROM replacement_requests q
                                      WHERE q.host_asset_id = h.id AND q.state = 'open'))::integer AS waiting_put_back
FROM assets h
JOIN commodities c ON c.id = h.commodity_id
LEFT JOIN base_models b ON b.id = h.base_model_id
LEFT JOIN base_models pb ON pb.id = b.parent_base_id
WHERE h.status NOT IN ('out', 'disposed')
  AND (h.base_model_id IS NOT NULL OR c.height_units IS NOT NULL)
GROUP BY c.id, c.name, b.id, b.name, b.status, pb.name;

-- Parts by model (vendor and vendor model): where they are and what state they are in.
CREATE VIEW parts_by_model AS
SELECT (SELECT pc.name FROM part_class_members m JOIN part_classes pc ON pc.id = m.part_class_id
        WHERE m.commodity_id = a.commodity_id ORDER BY pc.id LIMIT 1) AS part_class,
       a.commodity_id, c.name AS commodity,
       model_key(a.vendor, a.vendor_model, a.commodity_id) AS model_key,
       count(*) FILTER (WHERE a.status = 'installed' AND a.parent_asset_id IS NOT NULL
                          AND asset_outermost_status(a.id) NOT IN ('out', 'disposed'))::integer AS installed,
       count(*) FILTER (WHERE a.status = 'in_stock')::integer AS spare,
       count(*) FILTER (WHERE a.status = 'in_cart')::integer AS on_carts,
       count(*) FILTER (WHERE asset_outermost_status(a.id) = 'out')::integer AS out_with_others,
       count(*) FILTER (WHERE a.condition = 'faulty' AND a.status <> 'disposed')::integer AS faulty
FROM assets a JOIN commodities c ON c.id = a.commodity_id
WHERE a.status <> 'disposed' AND c.enclosure_units IS NULL AND c.height_units IS NULL
GROUP BY a.commodity_id, c.name, model_key(a.vendor, a.vendor_model, a.commodity_id);

-- Where drift stands right now.
CREATE VIEW drift_now AS
SELECT (SELECT count(*) FROM host_fingerprint_status WHERE out_of_fingerprint)::integer AS hosts_differing,
       (SELECT count(*) FROM host_fingerprint_status)::integer AS hosts_with_base_model,
       (SELECT count(*) FROM host_reviews WHERE state = 'open')::integer AS open_reviews,
       (SELECT count(*) FROM replacement_requests WHERE state = 'open')::integer AS waiting_put_back,
       (SELECT count(*) FROM base_models WHERE retired_at IS NULL)::integer AS base_models,
       (SELECT min(opened_at) FROM host_reviews WHERE state = 'open') AS oldest_open_review;

-- What changed, week by week, newest first: work done on hosts, and what the
-- reviews made of it. Built from the log, so it reaches back to the first entry.
CREATE FUNCTION weekly_drift(p_weeks integer DEFAULT 12)
RETURNS TABLE (week_starting date, repairs integer, adds integer, removes integer,
               reviews_opened integer, accepted integer, rejected integer, restored integer, followed integer,
               open_at_week_end integer, base_models_created integer, base_models_total integer)
LANGUAGE sql STABLE AS $$
    SELECT w.d::date,
           (SELECT count(*) FROM host_changes h WHERE h.kind = 'repair' AND h.at >= w.d AND h.at < w.e)::integer,
           (SELECT count(*) FROM host_changes h WHERE h.kind = 'add' AND h.at >= w.d AND h.at < w.e)::integer,
           (SELECT count(*) FROM host_changes h WHERE h.kind = 'remove' AND h.at >= w.d AND h.at < w.e)::integer,
           (SELECT count(*) FROM host_reviews r WHERE r.opened_at >= w.d AND r.opened_at < w.e)::integer,
           (SELECT count(*) FROM host_reviews r WHERE r.state = 'accepted' AND r.closed_at >= w.d AND r.closed_at < w.e)::integer,
           (SELECT count(*) FROM host_reviews r WHERE r.state = 'rejected' AND r.closed_at >= w.d AND r.closed_at < w.e)::integer,
           (SELECT count(*) FROM host_reviews r WHERE r.state = 'restored' AND r.closed_at >= w.d AND r.closed_at < w.e)::integer,
           (SELECT count(*) FROM host_reviews r WHERE r.state = 'followed' AND r.closed_at >= w.d AND r.closed_at < w.e)::integer,
           (SELECT count(*) FROM host_reviews r WHERE r.opened_at < w.e AND (r.closed_at IS NULL OR r.closed_at >= w.e))::integer,
           (SELECT count(*) FROM base_models b WHERE b.created_at >= w.d AND b.created_at < w.e)::integer,
           (SELECT count(*) FROM base_models b WHERE b.created_at < w.e)::integer
    FROM (SELECT g AS d, g + interval '7 days' AS e
          FROM generate_series(date_trunc('week', now()) - make_interval(weeks => greatest(p_weeks, 1) - 1),
                               date_trunc('week', now()), interval '7 days') g) w
    ORDER BY w.d DESC
$$;

-- Drift traced over time: where every host stood at the end of each week, and how
-- hosts flowed from one standing to the next. A standing is a base model, and
-- whether the host matched it or differed (a review open, or a rejected change
-- not yet put back). This is what the Sankey diagram on the dashboard draws.
--   from_base_model_id NULL  the host first got a base model in that week
-- It is a materialized view because it replays the whole log: refresh it with
-- refresh_drift_flows(). Base model moves are read from the 'host_base_set' log
-- entries that set_host_base() writes.
CREATE MATERIALIZED VIEW drift_flows AS
WITH base_set AS (
    SELECT m.id, m.asset_id AS host, m.at, m.to_base_model_id AS base
    FROM movements m WHERE m.kind = 'host_base_set' AND m.to_base_model_id IS NOT NULL
), weeks AS (
    SELECT g::date AS week_starting, least(g + interval '7 days', now()) AS t,
           row_number() OVER (ORDER BY g) AS n
    FROM generate_series(date_trunc('week', (SELECT min(at) FROM base_set)),
                         date_trunc('week', now()), interval '7 days') g
), standing AS (
    SELECT w.n, w.week_starting, h.host,
           (SELECT b.base FROM base_set b WHERE b.host = h.host AND b.at <= w.t
            ORDER BY b.at DESC, b.id DESC LIMIT 1) AS base,
           (EXISTS (SELECT 1 FROM host_reviews r WHERE r.host_asset_id = h.host AND r.opened_at <= w.t
                    AND (r.closed_at IS NULL OR r.closed_at > w.t))
            OR EXISTS (SELECT 1 FROM replacement_requests q WHERE q.host_asset_id = h.host AND q.requested_at <= w.t
                       AND (q.closed_at IS NULL OR q.closed_at > w.t))) AS differs
    FROM weeks w CROSS JOIN (SELECT DISTINCT host FROM base_set) h
)
SELECT cur.week_starting,
       prev.base AS from_base_model_id, pb.name AS from_base_model, coalesce(prev.differs, false) AS from_differs,
       cur.base AS to_base_model_id, cb.name AS to_base_model, cur.differs AS to_differs,
       count(*)::integer AS hosts, now() AS refreshed_at
FROM standing cur
LEFT JOIN standing prev ON prev.host = cur.host AND prev.n = cur.n - 1 AND prev.base IS NOT NULL
JOIN base_models cb ON cb.id = cur.base
LEFT JOIN base_models pb ON pb.id = prev.base
GROUP BY cur.week_starting, prev.base, pb.name, coalesce(prev.differs, false), cur.base, cb.name, cur.differs;
CREATE INDEX ON drift_flows (week_starting);

CREATE FUNCTION refresh_drift_flows() RETURNS void
LANGUAGE sql AS $$ REFRESH MATERIALIZED VIEW drift_flows $$;

-- Counts cannot be rebuilt from the log for every question (how much stock a room
-- held last month, how many hosts were on a base model), so one row per day and
-- measure is kept. take_snapshot() is safe to run any number of times a day, and
-- by several callers at once: they take turns.
--   stock  key '<room id>:<commodity id>'  available in that room
--   hosts  key '<base model id>'           hosts on that base model
--   parts  key '<commodity id>:<model>'    installed parts of that model
--   drift  key 'hosts_differing' | 'open_reviews' | 'waiting_put_back' | 'base_models'
CREATE TABLE snapshots (
    taken_on date NOT NULL,
    metric   text NOT NULL CHECK (metric IN ('stock', 'hosts', 'parts', 'drift')),
    key      text NOT NULL,
    label    text NOT NULL,
    value    integer NOT NULL,
    PRIMARY KEY (taken_on, metric, key)
);

CREATE FUNCTION take_snapshot(p_day date DEFAULT current_date) RETURNS integer
LANGUAGE plpgsql AS $$
DECLARE
    n integer;
BEGIN
    -- Two people opening the dashboard at the same moment both find no snapshot for
    -- today. Without this, the second insert collides with the first one's rows.
    PERFORM pg_advisory_xact_lock(hashtext('rekskemma.take_snapshot'));
    DELETE FROM snapshots WHERE taken_on = p_day;
    INSERT INTO snapshots (taken_on, metric, key, label, value)
    SELECT p_day, 'stock', room_id || ':' || commodity_id, room || ' / ' || commodity, available FROM stock_by_room
    UNION ALL
    SELECT p_day, 'hosts', base_model_id::text, host_model || ' / ' || base_model, hosts
    FROM fleet_by_base_model WHERE base_model_id IS NOT NULL
    UNION ALL
    SELECT p_day, 'parts', commodity_id || ':' || model_key, coalesce(part_class, commodity) || ' / ' || model_key, installed
    FROM parts_by_model
    UNION ALL
    SELECT p_day, 'drift', k, k, v FROM drift_now d,
           LATERAL (VALUES ('hosts_differing', d.hosts_differing), ('open_reviews', d.open_reviews),
                           ('waiting_put_back', d.waiting_put_back), ('base_models', d.base_models)) x(k, v);
    GET DIAGNOSTICS n = ROW_COUNT;
    PERFORM refresh_drift_flows();
    RETURN n;
END $$;

-- The change in each measure between the latest snapshot and the one nearest to
-- p_days before it. Rows appear only once two snapshots exist.
CREATE FUNCTION snapshot_trend(p_metric text, p_days integer DEFAULT 30)
RETURNS TABLE (key text, label text, then_on date, then_value integer, now_on date, now_value integer, change integer)
LANGUAGE sql STABLE AS $$
    WITH latest AS (SELECT max(taken_on) AS d FROM snapshots WHERE metric = p_metric),
         earlier AS (SELECT coalesce(max(s.taken_on) FILTER (WHERE s.taken_on <= l.d - p_days), min(s.taken_on)) AS d
                     FROM snapshots s, latest l WHERE s.metric = p_metric AND s.taken_on < l.d GROUP BY l.d)
    SELECT coalesce(n.key, t.key), coalesce(n.label, t.label), e.d, coalesce(t.value, 0), l.d, coalesce(n.value, 0),
           coalesce(n.value, 0) - coalesce(t.value, 0)
    FROM latest l CROSS JOIN earlier e
    LEFT JOIN snapshots n ON n.metric = p_metric AND n.taken_on = l.d
    FULL JOIN snapshots t ON t.metric = p_metric AND t.taken_on = e.d AND t.key = n.key
    WHERE e.d IS NOT NULL AND (n.metric = p_metric OR t.metric = p_metric)
$$;

-- ---------------------------------------------------------------------------
-- Accounts: who may sign in, and who administers
-- ---------------------------------------------------------------------------

-- A local account. The name is what the log records against every change, so it
-- is never reused for someone else: an account is switched off, not deleted.
-- The password is stored only as a salted hash made by the app. Who administers
-- is not kept here: it is a function a group gives (see Administration, below).
--   session_epoch  raised whenever the password changes or the account is
--                  switched off, which signs out every browser still signed in
CREATE TABLE accounts (
    name          text PRIMARY KEY CHECK (name = lower(btrim(name)) AND name <> ''),
    password_hash text NOT NULL,
    active        boolean NOT NULL DEFAULT true,
    session_epoch integer NOT NULL DEFAULT 0,
    created_at    timestamptz NOT NULL DEFAULT now(),
    created_by    text NOT NULL,
    last_login_at timestamptz,
    failed_logins integer NOT NULL DEFAULT 0,
    locked_until  timestamptz
);
CREATE TRIGGER no_delete BEFORE DELETE ON accounts
    FOR EACH ROW EXECUTE FUNCTION forbid_change();

-- is_admin(name), which this asks, is defined under Administration, below.
CREATE FUNCTION must_be_admin() RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    IF NOT is_admin(current_actor()) THEN
        RAISE EXCEPTION 'only an administrator can do that';
    END IF;
END $$;

-- Add an account. The very first one is made at setup, by whoever installs, and
-- is an administrator. After that only an administrator can add one. An
-- administrator is made by putting the account in the group admin_group() names.
CREATE FUNCTION create_account(p_name text, p_password_hash text, p_admin boolean DEFAULT false) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    v_name text := lower(btrim(p_name));
    first  boolean := NOT EXISTS (SELECT 1 FROM accounts);
BEGIN
    IF NOT first THEN
        PERFORM must_be_admin();
    END IF;
    IF v_name = '' OR v_name IS NULL THEN
        RAISE EXCEPTION 'give the account a name';
    END IF;
    IF nullif(p_password_hash, '') IS NULL THEN
        RAISE EXCEPTION 'give the account a password';
    END IF;
    IF EXISTS (SELECT 1 FROM accounts WHERE name = v_name) THEN
        RAISE EXCEPTION 'there is already an account called %', v_name;
    END IF;
    INSERT INTO accounts (name, password_hash, created_by)
    VALUES (v_name, p_password_hash, CASE WHEN first THEN v_name ELSE current_actor() END);
    IF first OR p_admin THEN
        INSERT INTO group_members (group_id, account)
        VALUES (admin_group(CASE WHEN first THEN v_name ELSE current_actor() END), v_name)
        ON CONFLICT DO NOTHING;
    END IF;
    INSERT INTO movements (actor, kind, note)
    VALUES (CASE WHEN first THEN v_name ELSE current_actor() END, 'account_created',
            v_name || CASE WHEN first THEN ', the first account, at setup' WHEN p_admin THEN ', an administrator' ELSE '' END);
END $$;

-- Switch an account on or off, or give or take away administration. There is
-- always at least one administrator who can sign in.
--
-- Giving administration puts the account in the group admin_group() names.
-- Taking it away takes the account out of every group that gives administration
-- and nothing else. A group that gives other functions too is left alone: that
-- is refused, with the group's name, because the fix is on the groups page.
CREATE FUNCTION set_account(p_name text, p_active boolean DEFAULT NULL, p_admin boolean DEFAULT NULL) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    a     accounts%ROWTYPE;
    was   boolean;      -- in a group that gives administration, before this
    mixed text;
BEGIN
    PERFORM must_be_admin();
    PERFORM pg_advisory_xact_lock(hashtext('rekskemma.administrators'));
    SELECT * INTO a FROM accounts WHERE name = lower(btrim(p_name)) FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'there is no account called %', p_name;
    END IF;
    was := EXISTS (SELECT 1 FROM group_members m
                   JOIN group_functions f ON f.group_id = m.group_id AND f.function = 'admin'
                   WHERE m.account = a.name);
    IF p_admin IS FALSE AND was THEN
        SELECT g.name INTO mixed FROM group_members m
        JOIN groups g ON g.id = m.group_id
        WHERE m.account = a.name
          AND EXISTS (SELECT 1 FROM group_functions f WHERE f.group_id = g.id AND f.function = 'admin')
          AND EXISTS (SELECT 1 FROM group_functions f WHERE f.group_id = g.id AND f.function <> 'admin')
        ORDER BY g.id LIMIT 1;
        IF FOUND THEN
            RAISE EXCEPTION '% administers through the group %, which gives other functions too; change that group on the Groups page', a.name, mixed;
        END IF;
        DELETE FROM group_members m WHERE m.account = a.name
            AND EXISTS (SELECT 1 FROM group_functions f WHERE f.group_id = m.group_id AND f.function = 'admin');
    ELSIF p_admin AND NOT was THEN
        INSERT INTO group_members (group_id, account) VALUES (admin_group(current_actor()), a.name)
        ON CONFLICT DO NOTHING;
    END IF;
    UPDATE accounts SET active = coalesce(p_active, active),
           session_epoch = session_epoch + CASE WHEN p_active IS FALSE THEN 1 ELSE 0 END,
           failed_logins = 0, locked_until = NULL
    WHERE name = a.name;
    IF NOT administrator_exists() THEN
        RAISE EXCEPTION '% is the only administrator; make someone else one first', a.name;
    END IF;
    INSERT INTO movements (actor, kind, note)
    VALUES (current_actor(), 'account_changed', a.name || ': '
            || concat_ws(', ',
                 CASE WHEN p_active IS NOT NULL AND p_active <> a.active THEN CASE WHEN p_active THEN 'switched on' ELSE 'switched off' END END,
                 CASE WHEN p_admin IS NOT NULL AND p_admin <> was THEN CASE WHEN p_admin THEN 'made an administrator' ELSE 'no longer an administrator' END END,
                 CASE WHEN coalesce(p_active, a.active) = a.active AND coalesce(p_admin, was) = was THEN 'no change' END));
END $$;

-- Change a password: your own, or anyone's if you administer. Every browser
-- signed in to that account is signed out.
CREATE FUNCTION set_account_password(p_name text, p_password_hash text) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    v_name text := lower(btrim(p_name));
BEGIN
    IF v_name <> lower(btrim(current_actor())) THEN
        PERFORM must_be_admin();
    END IF;
    IF nullif(p_password_hash, '') IS NULL THEN
        RAISE EXCEPTION 'give the new password';
    END IF;
    UPDATE accounts SET password_hash = p_password_hash, session_epoch = session_epoch + 1,
           failed_logins = 0, locked_until = NULL
    WHERE name = v_name;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'there is no account called %', p_name;
    END IF;
    INSERT INTO movements (actor, kind, note)
    VALUES (current_actor(), 'account_changed',
            v_name || ': password changed' || CASE WHEN v_name <> lower(btrim(current_actor())) THEN ' by an administrator' ELSE '' END);
END $$;

-- Record a sign-in attempt. Five wrong passwords in a row lock the account for
-- five minutes, which makes guessing slow without locking anyone out for long.
CREATE FUNCTION record_sign_in(p_name text, p_ok boolean) RETURNS void
LANGUAGE sql AS $$
    UPDATE accounts SET
        last_login_at = CASE WHEN p_ok THEN now() ELSE last_login_at END,
        failed_logins = CASE WHEN p_ok THEN 0 ELSE failed_logins + 1 END,
        locked_until  = CASE WHEN p_ok THEN NULL
                             WHEN failed_logins + 1 >= 5 THEN now() + interval '5 minutes'
                             ELSE locked_until END
    WHERE name = lower(btrim(p_name))
$$;

-- Change a setting. Administrators only, and it goes on the log.
CREATE FUNCTION set_setting(p_key text, p_value text) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    was text;
BEGIN
    PERFORM must_be_admin();
    SELECT value INTO was FROM settings WHERE key = p_key FOR UPDATE;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'there is no setting called %', p_key;
    END IF;
    IF was = p_value THEN
        RETURN;     -- nothing changed, so nothing for the log
    END IF;
    UPDATE settings SET value = p_value WHERE key = p_key;
    INSERT INTO movements (actor, kind, note)
    VALUES (current_actor(), 'setting_changed', p_key || ': ' || was || ' -> ' || p_value);
END $$;

-- ---------------------------------------------------------------------------
-- Asset tags: the identifier people use
-- ---------------------------------------------------------------------------

-- The tag is what is printed on an item's label and what people type or scan to
-- find it. An item that already carries a tag, such as one loaded from an
-- existing fleet, keeps it. An item without one is given its number, padded to
-- six digits. Tags are stored in capitals and are unique. A wrong tag is
-- corrected with set_asset_tag(), which logs the old and the new one.
-- assets.id stays the internal key that every other table points at.
ALTER TABLE assets ADD COLUMN tag text;
ALTER TABLE assets DISABLE TRIGGER USER;
UPDATE assets SET tag = lpad(id::text, 6, '0') WHERE tag IS NULL;
ALTER TABLE assets ENABLE TRIGGER USER;
ALTER TABLE assets ALTER COLUMN tag SET NOT NULL;
CREATE UNIQUE INDEX assets_tag ON assets (tag);

CREATE FUNCTION assets_tag() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    n integer := 0;
BEGIN
    NEW.tag := nullif(upper(btrim(NEW.tag)), '');
    IF TG_OP = 'UPDATE' THEN
        -- Only set_asset_tag() may correct a tag, so every correction is logged.
        IF NEW.tag IS DISTINCT FROM OLD.tag AND (NEW.tag IS NULL OR NOT asset_ops_active()) THEN
            RAISE EXCEPTION 'the tag of asset % cannot be changed this way', OLD.id;
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.tag IS NULL THEN
        NEW.tag := lpad(NEW.id::text, 6, '0');
        -- A loaded item may already carry this number as its tag.
        WHILE EXISTS (SELECT 1 FROM assets WHERE tag = NEW.tag) LOOP
            n := n + 1;
            NEW.tag := lpad(NEW.id::text, 6, '0') || '-' || n;
        END LOOP;
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER assets_tag BEFORE INSERT OR UPDATE ON assets
    FOR EACH ROW EXECUTE FUNCTION assets_tag();

-- Correct a tag that was entered wrong. The old and new tags go on the log.
CREATE FUNCTION set_asset_tag(p_asset bigint, p_tag text) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    a     assets%ROWTYPE := asset_for_change(p_asset);
    v_tag text := nullif(upper(btrim(p_tag)), '');
    other bigint;
BEGIN
    IF v_tag IS NULL THEN
        RAISE EXCEPTION 'give the tag as it should be';
    END IF;
    IF v_tag = a.tag THEN
        RAISE EXCEPTION 'the tag is already %', v_tag;
    END IF;
    SELECT id INTO other FROM assets WHERE tag = v_tag;
    IF FOUND THEN
        RAISE EXCEPTION 'tag % is already on another item', v_tag;
    END IF;
    PERFORM asset_ops(true);
    UPDATE assets SET tag = v_tag WHERE id = p_asset;
    PERFORM asset_ops(false);
    INSERT INTO movements (actor, kind, asset_id, commodity_id, note)
    VALUES (current_actor(), 'asset_tag', p_asset, a.commodity_id, a.tag || ' -> ' || v_tag);
END $$;

-- ---------------------------------------------------------------------------
-- Permissions: groups give functions in places
-- ---------------------------------------------------------------------------

-- Anyone who can sign in can read everything. To change something, one of a
-- person's groups must give the function the change needs, in the room it
-- happens in. A group covers named rooms, or everywhere.
--
-- The functions:
--   technician  work on hosts: repairs, adds, removes, fitting a host
--   logistics   stock: receiving, bins, places, carts, moves and what leaves
--   lead        decide reviews
--   engineer    confirm or reject changes between base models. A group may
--               limit it by part and by model (see The engineer's scope, below)
--   admin       administer: accounts, groups, settings and each room's rule for
--               data eradication. Not tied to rooms: a group that gives it gives
--               it for the whole installation (see Administration, below)
--
-- The check sits on the log. Every change writes a log entry in the same
-- transaction, so refusing the entry refuses the change, whichever function,
-- screen or script made it. Entries by anything that is not an account (the
-- server console, scheduled jobs) are not checked.

CREATE TABLE groups (
    id          bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    name        text NOT NULL CHECK (btrim(name) <> ''),
    everywhere  boolean NOT NULL DEFAULT false,     -- covers every room, including ones made later
    joins_new   boolean NOT NULL DEFAULT false,     -- a new account is put in this group
    created_by  text NOT NULL DEFAULT current_actor(),
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE UNIQUE INDEX groups_name ON groups (lower(name));

CREATE TABLE group_functions (
    group_id  bigint NOT NULL REFERENCES groups (id) ON DELETE CASCADE,
    function  text NOT NULL CHECK (function IN ('technician', 'logistics', 'lead', 'engineer', 'admin')),
    PRIMARY KEY (group_id, function)
);

CREATE TABLE group_rooms (
    group_id  bigint NOT NULL REFERENCES groups (id) ON DELETE CASCADE,
    room_id   bigint NOT NULL REFERENCES locations (id) ON DELETE CASCADE,
    PRIMARY KEY (group_id, room_id)
);

CREATE TABLE group_members (
    group_id  bigint NOT NULL REFERENCES groups (id) ON DELETE CASCADE,
    account   text NOT NULL REFERENCES accounts (name),
    PRIMARY KEY (group_id, account)
);
CREATE INDEX ON group_members (account);

-- Until an administrator narrows it, everyone can do everything everywhere
-- except administer. That is how an installation starts, and how one that was
-- in use before permissions existed carries on.
INSERT INTO groups (name, everywhere, joins_new, created_by) VALUES ('Everyone', true, true, 'rekskemma');
INSERT INTO group_functions (group_id, function)
SELECT g.id, f FROM groups g, unnest(ARRAY['technician', 'logistics', 'lead', 'engineer']) f WHERE g.name = 'Everyone';
INSERT INTO group_members (group_id, account)
SELECT g.id, a.name FROM groups g, accounts a WHERE g.name = 'Everyone';

CREATE FUNCTION accounts_join_groups() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    INSERT INTO group_members (group_id, account) SELECT id, NEW.name FROM groups WHERE joins_new;
    RETURN NEW;
END $$;

CREATE TRIGGER accounts_join_groups AFTER INSERT ON accounts
    FOR EACH ROW EXECUTE FUNCTION accounts_join_groups();

-- Does this account hold one of these functions, in this room? With no room, the
-- change is not in a place, and holding the function anywhere is enough.
CREATE FUNCTION may(p_account text, p_functions text[], p_room bigint DEFAULT NULL) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT EXISTS (
        SELECT 1 FROM group_members m
        JOIN groups g ON g.id = m.group_id
        JOIN group_functions f ON f.group_id = g.id AND f.function = ANY (p_functions)
        WHERE m.account = lower(btrim(p_account))
          AND (p_room IS NULL OR g.everywhere
               OR EXISTS (SELECT 1 FROM group_rooms r WHERE r.group_id = g.id AND r.room_id = p_room)))
$$;

-- What each account may do and where, one row per function and place.
-- Administration is not here: it has no place. is_admin() answers for it.
CREATE VIEW account_rights AS
SELECT m.account, f.function, g.id AS group_id, g.name AS group_name, g.everywhere,
       r.room_id, l.name AS room
FROM group_members m
JOIN groups g ON g.id = m.group_id
JOIN group_functions f ON f.group_id = g.id
LEFT JOIN group_rooms r ON r.group_id = g.id AND NOT g.everywhere
LEFT JOIN locations l ON l.id = r.room_id
WHERE f.function <> 'admin' AND (g.everywhere OR r.room_id IS NOT NULL);

-- The functions that may write a kind of log entry. NULL means the entry is not
-- checked: it is a consequence of someone's change, not a change someone chose
-- to make, or it has a check of its own.
CREATE FUNCTION functions_for(p_kind text, p_on_cart boolean, p_in_host boolean) RETURNS text[]
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE
        WHEN p_kind IN ('review_opened', 'review_restored', 'review_followed', 'replacement_requested',
                        'replacement_closed', 'step_proposed',
                        'account_created', 'account_changed', 'setting_changed', 'group_changed',
                        'location_setting')
            THEN NULL
        WHEN p_kind IN ('review_accepted', 'review_rejected') THEN ARRAY['lead']
        WHEN p_kind IN ('step_confirmed', 'step_rejected') THEN ARRAY['engineer']
        WHEN p_kind IN ('model_accepted', 'model_rejected', 'base_model_created') THEN ARRAY['lead', 'engineer']
        -- putting a part into a host or a rack, or taking one out
        WHEN p_in_host OR p_kind = 'asset_installed' THEN ARRAY['technician']
        WHEN p_kind IN ('bin_created', 'bin_moved', 'bin_retired', 'bin_restored', 'bin_assigned',
                        'location_created', 'location_moved', 'location_renamed', 'location_retired',
                        'location_restored', 'asset_received', 'asset_sent_out', 'asset_returned',
                        'asset_disposed')
            THEN ARRAY['logistics']
        WHEN p_kind = 'stock' AND NOT p_on_cart THEN ARRAY['logistics']
        WHEN p_kind IN ('stock', 'cart_opened', 'cart_staged', 'cart_claimed', 'cart_used', 'cart_closed',
                        'asset_to_bin', 'asset_to_cart', 'asset_sanitized', 'asset_condition')
            THEN ARRAY['logistics', 'technician']
        -- work orders, reservations, an asset's own details, a host's base model: any function
        ELSE ARRAY['technician', 'logistics', 'lead', 'engineer']
    END
$$;

CREATE FUNCTION function_label(p_function text) RETURNS text
LANGUAGE sql IMMUTABLE AS $$
    SELECT CASE p_function WHEN 'technician' THEN 'technician' WHEN 'logistics' THEN 'field logistics'
                           WHEN 'lead' THEN 'lead' WHEN 'engineer' THEN 'engineer'
                           WHEN 'admin' THEN 'administration' END
$$;

CREATE FUNCTION movements_permit() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    needs text[];
    rooms bigint[];
    r     bigint;
    what  text;
BEGIN
    IF NOT EXISTS (SELECT 1 FROM accounts WHERE name = NEW.actor AND active) THEN
        RETURN NEW;
    END IF;
    IF NEW.kind = 'location_setting' AND NOT is_admin(NEW.actor) THEN
        RAISE EXCEPTION 'only an administrator can change a room''s rule for data eradication';
    END IF;
    needs := functions_for(NEW.kind, NEW.cart_id IS NOT NULL,
                           NEW.from_host_asset_id IS NOT NULL OR NEW.to_host_asset_id IS NOT NULL);
    IF needs IS NULL THEN
        RETURN NEW;
    END IF;
    what := (SELECT string_agg(function_label(f), ' or ') FROM unnest(needs) f);
    -- Every room the entry names: where the thing is, and where it came from and went to.
    SELECT array_agg(DISTINCT x.room) INTO rooms
    FROM (SELECT location_room(NEW.location_id)
          UNION ALL SELECT location_room(NEW.from_location_id)
          UNION ALL SELECT location_room(NEW.to_location_id)
          UNION ALL SELECT location_room((SELECT location_id FROM bins WHERE id = NEW.bin_id))
          UNION ALL SELECT last_room_id FROM assets
                    WHERE id IN (NEW.asset_id, NEW.from_host_asset_id, NEW.to_host_asset_id)) x (room)
    WHERE x.room IS NOT NULL;
    IF rooms IS NULL THEN
        IF NOT may(NEW.actor, needs) THEN
            RAISE EXCEPTION 'Not allowed. Needs %.', what;
        END IF;
        RETURN NEW;
    END IF;
    FOREACH r IN ARRAY rooms LOOP
        IF NOT may(NEW.actor, needs, r) THEN
            RAISE EXCEPTION 'Not allowed. Needs % in %.', what, (SELECT name FROM locations WHERE id = r);
        END IF;
    END LOOP;
    RETURN NEW;
END $$;

CREATE TRIGGER permit BEFORE INSERT ON movements
    FOR EACH ROW EXECUTE FUNCTION movements_permit();

-- Taking a serialized item out of a bin. The log entry for it names where the item
-- went, not the bin it left, so this is checked here: it needs a technician or
-- field logistics in the room the bin is in.
CREATE FUNCTION assets_permit() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    actor text := current_actor();
    r     bigint;
BEGIN
    IF OLD.bin_id IS NULL OR NEW.bin_id IS NOT DISTINCT FROM OLD.bin_id
       OR NOT EXISTS (SELECT 1 FROM accounts WHERE name = actor AND active) THEN
        RETURN NEW;
    END IF;
    r := location_room((SELECT location_id FROM bins WHERE id = OLD.bin_id));
    IF r IS NOT NULL AND NOT may(actor, ARRAY['technician', 'logistics'], r) THEN
        RAISE EXCEPTION 'Not allowed. Needs technician or field logistics in %.', (SELECT name FROM locations WHERE id = r);
    END IF;
    RETURN NEW;
END $$;

CREATE TRIGGER permit BEFORE UPDATE OF bin_id ON assets
    FOR EACH ROW EXECUTE FUNCTION assets_permit();

-- Make a group or change one, all of it at once. An administrator's act, logged.
-- A change that would leave nobody administering is refused. p_parts and p_models
-- limit the engineer function (see The engineer's scope, below): they are kept
-- only for a group that gives it, and none listed means any.
CREATE FUNCTION save_group(p_id bigint, p_name text, p_everywhere boolean, p_joins_new boolean,
                           p_functions text[], p_rooms bigint[], p_members text[],
                           p_parts bigint[] DEFAULT NULL, p_models bigint[] DEFAULT NULL) RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
    v_id   bigint := p_id;
    v_name text := btrim(coalesce(p_name, ''));
    bad    text;
    scoped boolean := 'engineer' = ANY (coalesce(p_functions, '{}'));   -- the two lists are kept only then
BEGIN
    PERFORM must_be_admin();
    PERFORM pg_advisory_xact_lock(hashtext('rekskemma.administrators'));
    IF v_name = '' THEN
        RAISE EXCEPTION 'give the group a name';
    END IF;
    IF EXISTS (SELECT 1 FROM groups WHERE lower(name) = lower(v_name) AND id IS DISTINCT FROM p_id) THEN
        RAISE EXCEPTION 'there is already a group called %', v_name;
    END IF;
    SELECT f INTO bad FROM unnest(coalesce(p_functions, '{}')) f
    WHERE f NOT IN ('technician', 'logistics', 'lead', 'engineer', 'admin') LIMIT 1;
    IF FOUND THEN
        RAISE EXCEPTION '% is not a function', bad;
    END IF;
    IF EXISTS (SELECT 1 FROM unnest(coalesce(p_rooms, '{}')) x
               WHERE NOT EXISTS (SELECT 1 FROM locations WHERE id = x AND kind = 'room')) THEN
        RAISE EXCEPTION 'a group covers rooms; one of those is not a room';
    END IF;
    IF EXISTS (SELECT 1 FROM unnest(coalesce(p_parts, '{}')) x
               WHERE NOT EXISTS (SELECT 1 FROM part_classes WHERE id = x)) THEN
        RAISE EXCEPTION 'an engineer''s parts are part classes; one of those is not a part class';
    END IF;
    IF EXISTS (SELECT 1 FROM unnest(coalesce(p_models, '{}')) x
               WHERE NOT EXISTS (SELECT 1 FROM commodities WHERE id = x)) THEN
        RAISE EXCEPTION 'an engineer''s models are host models; one of those is not a model';
    END IF;
    SELECT m INTO bad FROM unnest(coalesce(p_members, '{}')) m
    WHERE NOT EXISTS (SELECT 1 FROM accounts WHERE name = lower(btrim(m))) LIMIT 1;
    IF FOUND THEN
        RAISE EXCEPTION 'there is no account called %', bad;
    END IF;

    IF v_id IS NULL THEN
        INSERT INTO groups (name, everywhere, joins_new)
        VALUES (v_name, coalesce(p_everywhere, false), coalesce(p_joins_new, false)) RETURNING id INTO v_id;
    ELSE
        UPDATE groups SET name = v_name, everywhere = coalesce(p_everywhere, false),
                          joins_new = coalesce(p_joins_new, false) WHERE id = v_id;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'group % does not exist', v_id;
        END IF;
        DELETE FROM group_functions WHERE group_id = v_id;
        DELETE FROM group_rooms WHERE group_id = v_id;
        DELETE FROM group_members WHERE group_id = v_id;
        DELETE FROM group_parts WHERE group_id = v_id;
        DELETE FROM group_models WHERE group_id = v_id;
    END IF;
    INSERT INTO group_functions (group_id, function)
    SELECT DISTINCT v_id, f FROM unnest(coalesce(p_functions, '{}')) f;
    INSERT INTO group_rooms (group_id, room_id)
    SELECT DISTINCT v_id, x FROM unnest(coalesce(p_rooms, '{}')) x WHERE NOT coalesce(p_everywhere, false);
    INSERT INTO group_members (group_id, account)
    SELECT DISTINCT v_id, lower(btrim(m)) FROM unnest(coalesce(p_members, '{}')) m;
    INSERT INTO group_parts (group_id, part_class_id)
    SELECT DISTINCT v_id, x FROM unnest(coalesce(p_parts, '{}')) x WHERE scoped;
    INSERT INTO group_models (group_id, commodity_id)
    SELECT DISTINCT v_id, x FROM unnest(coalesce(p_models, '{}')) x WHERE scoped;
    IF NOT administrator_exists() THEN
        RAISE EXCEPTION 'that would leave nobody administering: % is the only group that gives administration to an account that can sign in. Give administration to someone through another group first', v_name;
    END IF;

    INSERT INTO movements (actor, kind, note)
    VALUES (current_actor(), 'group_changed',
            v_name || CASE WHEN p_id IS NULL THEN ' made' ELSE ' changed' END || ': '
            || coalesce((SELECT string_agg(function_label(function), ', ' ORDER BY function)
                         FROM group_functions WHERE group_id = v_id), 'no functions')
            || CASE WHEN coalesce(p_everywhere, false) THEN '; everywhere'
                    ELSE '; in ' || coalesce((SELECT string_agg(l.name, ', ' ORDER BY l.name) FROM group_rooms r
                                              JOIN locations l ON l.id = r.room_id WHERE r.group_id = v_id), 'no rooms') END
            || CASE WHEN scoped THEN '; engineer for ' || engineer_scope(v_id) ELSE '' END
            || '; members ' || coalesce((SELECT string_agg(account, ', ' ORDER BY account)
                                         FROM group_members WHERE group_id = v_id), 'none')
            || CASE WHEN coalesce(p_joins_new, false) THEN '; new accounts join' ELSE '' END);
    RETURN v_id;
END $$;

CREATE FUNCTION delete_group(p_id bigint) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    v_name text;
BEGIN
    PERFORM must_be_admin();
    PERFORM pg_advisory_xact_lock(hashtext('rekskemma.administrators'));
    DELETE FROM groups WHERE id = p_id RETURNING name INTO v_name;
    IF NOT FOUND THEN
        RAISE EXCEPTION 'group % does not exist', p_id;
    END IF;
    IF NOT administrator_exists() THEN
        RAISE EXCEPTION 'that would leave nobody administering: % is the only group that gives administration to an account that can sign in. Give administration to someone through another group first', v_name;
    END IF;
    INSERT INTO movements (actor, kind, note) VALUES (current_actor(), 'group_changed', v_name || ' removed');
END $$;

-- ---------------------------------------------------------------------------
-- Administration: a function a group gives
-- ---------------------------------------------------------------------------

-- An account administers when it is switched on and is in a group that gives
-- `admin`. The group's rooms do not come into it: administration covers the
-- whole installation. Everything that asks who administers asks here: accounts,
-- groups, settings, and each room's rule for data eradication.
CREATE FUNCTION is_admin(p_name text) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT EXISTS (
        SELECT 1 FROM accounts a
        JOIN group_members m ON m.account = a.name
        JOIN group_functions f ON f.group_id = m.group_id AND f.function = 'admin'
        WHERE a.name = lower(btrim(p_name)) AND a.active)
$$;

-- Is there anyone who administers and can sign in? set_account, save_group and
-- delete_group ask this after their change and refuse the change if not.
CREATE FUNCTION administrator_exists() RETURNS boolean
LANGUAGE sql AS $$
    SELECT EXISTS (
        SELECT 1 FROM accounts a
        JOIN group_members m ON m.account = a.name
        JOIN group_functions f ON f.group_id = m.group_id AND f.function = 'admin'
        WHERE a.active)
$$;

-- The group an account is put in to make it an administrator: the lowest-numbered
-- group that gives administration and nothing else. If there is none, one called
-- Administrators is made (Administrators 2 if that name is taken, and so on),
-- and that goes on the log under p_actor.
CREATE FUNCTION admin_group(p_actor text) RETURNS bigint
LANGUAGE plpgsql AS $$
DECLARE
    v_id   bigint;
    v_name text := 'Administrators';
    n      integer := 1;
BEGIN
    SELECT g.id INTO v_id FROM groups g
    WHERE EXISTS (SELECT 1 FROM group_functions f WHERE f.group_id = g.id AND f.function = 'admin')
      AND NOT EXISTS (SELECT 1 FROM group_functions f WHERE f.group_id = g.id AND f.function <> 'admin')
    ORDER BY g.id LIMIT 1;
    IF FOUND THEN
        RETURN v_id;
    END IF;
    WHILE EXISTS (SELECT 1 FROM groups WHERE lower(name) = lower(v_name)) LOOP
        n := n + 1;
        v_name := 'Administrators ' || n;
    END LOOP;
    INSERT INTO groups (name, created_by) VALUES (v_name, p_actor) RETURNING id INTO v_id;
    INSERT INTO group_functions (group_id, function) VALUES (v_id, 'admin');
    INSERT INTO movements (actor, kind, note)
    VALUES (p_actor, 'group_changed', v_name || ' made: administration; in no rooms; members none');
    RETURN v_id;
END $$;

-- ---------------------------------------------------------------------------
-- The engineer's scope: by part and by model
-- ---------------------------------------------------------------------------

-- A group that gives `engineer` may be limited to parts (part classes) and to
-- models (the host models that base models describe). None listed means any,
-- for each separately, so a group with no rows here is not limited at all.
--
-- A step from one base model to another concerns the host model the two
-- describe, and the part classes whose expected count differs between them.
-- An account may confirm or reject it when ONE of its groups that gives
-- `engineer` has the model within its models and every one of those classes
-- within its parts. What two groups cover is not added together. Rooms do not
-- come into it: a step is in no room.
--
-- Part classes and models are retired, never deleted, so a row here cannot
-- vanish and quietly widen a group to any. A retired one still counts.
CREATE TABLE group_parts (
    group_id      bigint NOT NULL REFERENCES groups (id) ON DELETE CASCADE,
    part_class_id bigint NOT NULL REFERENCES part_classes (id),
    PRIMARY KEY (group_id, part_class_id)
);

CREATE TABLE group_models (
    group_id     bigint NOT NULL REFERENCES groups (id) ON DELETE CASCADE,
    commodity_id bigint NOT NULL REFERENCES commodities (id),
    PRIMARY KEY (group_id, commodity_id)
);

-- The part classes a step changes: those whose expected count differs between
-- the two base models, including a class only one of them has.
CREATE FUNCTION step_parts(p_from bigint, p_to bigint) RETURNS SETOF bigint
LANGUAGE sql STABLE AS $$
    SELECT coalesce(n.part_class_id, o.part_class_id)
    FROM (SELECT * FROM base_model_requirements WHERE base_model_id = p_to) n
    FULL JOIN (SELECT * FROM base_model_requirements WHERE base_model_id = p_from) o
         ON o.part_class_id = n.part_class_id
    WHERE n.expected_count IS DISTINCT FROM o.expected_count
$$;

-- What a group's engineer function covers, in words: "any part on any model",
-- or the parts and the models it is limited to, each by name.
CREATE FUNCTION engineer_scope(p_group bigint) RETURNS text
LANGUAGE sql STABLE AS $$
    SELECT coalesce((SELECT string_agg(pc.name, ', ' ORDER BY pc.name) FROM group_parts x
                     JOIN part_classes pc ON pc.id = x.part_class_id WHERE x.group_id = p_group), 'any part')
           || ' on '
           || coalesce((SELECT string_agg(c.name, ', ' ORDER BY c.name) FROM group_models x
                        JOIN commodities c ON c.id = x.commodity_id WHERE x.group_id = p_group), 'any model')
$$;

-- Why this account may not confirm or reject this step, or NULL when it may.
-- The pages and the two step functions both take their words from here.
--   Not allowed. Needs engineer.                      no group of theirs gives engineer
--   Not allowed. Needs engineer for <model>.          none of those groups takes in the model
--   Not allowed. Needs engineer for <part> on <model>.
--       no one of the groups that take in the model takes in every part the
--       step changes. The part named is the first, by name, that none of them
--       takes in; where each part is within some group but no group has them
--       all, it is the first that the group closest to covering the step lacks.
-- A step between base models of two host models needs both in the one group,
-- and both are named.
CREATE FUNCTION engineer_refusal(p_account text, p_from bigint, p_to bigint) RETURNS text
LANGUAGE plpgsql STABLE AS $$
DECLARE
    v_groups bigint[];      -- their groups that give engineer
    v_cover  bigint[];      -- those of them whose models take in this step's
    v_model  text;
    v_part   text;
BEGIN
    SELECT array_agg(m.group_id ORDER BY m.group_id) INTO v_groups
    FROM group_members m
    JOIN group_functions f ON f.group_id = m.group_id AND f.function = 'engineer'
    WHERE m.account = lower(btrim(p_account));
    IF v_groups IS NULL THEN
        RETURN 'Not allowed. Needs engineer.';
    END IF;

    SELECT array_agg(g ORDER BY g) INTO v_cover FROM unnest(v_groups) g
    WHERE NOT EXISTS (SELECT 1 FROM group_models x WHERE x.group_id = g)
       OR NOT EXISTS (SELECT 1 FROM base_models b WHERE b.id IN (p_from, p_to)
                      AND NOT EXISTS (SELECT 1 FROM group_models x
                                      WHERE x.group_id = g AND x.commodity_id = b.commodity_id));
    SELECT string_agg(DISTINCT c.name, ' and ' ORDER BY c.name) INTO v_model
    FROM base_models b JOIN commodities c ON c.id = b.commodity_id WHERE b.id IN (p_from, p_to);
    IF v_cover IS NULL THEN
        RETURN 'Not allowed. Needs engineer for ' || v_model || '.';
    END IF;

    IF EXISTS (SELECT 1 FROM unnest(v_cover) g
               WHERE NOT EXISTS (SELECT 1 FROM group_parts x WHERE x.group_id = g)
                  OR NOT EXISTS (SELECT 1 FROM step_parts(p_from, p_to) c
                                 WHERE NOT EXISTS (SELECT 1 FROM group_parts x
                                                   WHERE x.group_id = g AND x.part_class_id = c))) THEN
        RETURN NULL;
    END IF;
    SELECT pc.name INTO v_part
    FROM step_parts(p_from, p_to) c JOIN part_classes pc ON pc.id = c
    WHERE NOT EXISTS (SELECT 1 FROM group_parts x WHERE x.group_id = ANY (v_cover) AND x.part_class_id = c)
    ORDER BY pc.name LIMIT 1;
    IF v_part IS NULL THEN
        SELECT pc.name INTO v_part
        FROM step_parts(p_from, p_to) c JOIN part_classes pc ON pc.id = c
        WHERE NOT EXISTS (
            SELECT 1 FROM group_parts x WHERE x.part_class_id = c AND x.group_id = (
                SELECT g FROM unnest(v_cover) g
                ORDER BY (SELECT count(*) FROM step_parts(p_from, p_to) d
                          WHERE NOT EXISTS (SELECT 1 FROM group_parts y
                                            WHERE y.group_id = g AND y.part_class_id = d)), g
                LIMIT 1))
        ORDER BY pc.name LIMIT 1;
    END IF;
    RETURN 'Not allowed. Needs engineer for ' || v_part || ' on ' || v_model || '.';
END $$;

-- May this account confirm or reject this step? The one question the app asks.
CREATE FUNCTION may_engineer(p_account text, p_from bigint, p_to bigint) RETURNS boolean
LANGUAGE sql STABLE AS $$
    SELECT engineer_refusal(p_account, p_from, p_to) IS NULL
$$;

-- Which changes to this schema a database has had. A new database starts at the
-- latest; an older one is brought up by the files in schema/migrations/, in order.
CREATE TABLE schema_version (
    version    integer PRIMARY KEY,
    name       text NOT NULL,
    applied_at timestamptz NOT NULL DEFAULT now()
);
INSERT INTO schema_version (version, name) VALUES (8, 'engineer_scope');
