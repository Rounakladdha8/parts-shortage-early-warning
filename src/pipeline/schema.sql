-- Clean database for the SIMULATED battery pack line (built by src/pipeline/clean.py).
-- Dates are ISO text 'YYYY-MM-DD'; timestamps 'YYYY-MM-DD HH:MM:SS'.
-- source_row = line number in the raw CSV (header is line 1), so every clean row can be traced back.

CREATE TABLE parts (
    part_id         TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    supplier_id     TEXT NOT NULL,
    unit_cost       REAL,               -- NULL when missing in the raw file
    qty_per_unit    INTEGER NOT NULL,
    lead_time_days  INTEGER NOT NULL,
    safety_stock    INTEGER NOT NULL,
    order_multiple  INTEGER NOT NULL,
    single_source   INTEGER NOT NULL,   -- 1 = no second supplier
    source_row      INTEGER NOT NULL
);

CREATE TABLE suppliers (
    supplier_id     TEXT PRIMARY KEY,
    name            TEXT NOT NULL,
    region          TEXT,               -- NULL when missing in the raw file
    on_time_rate    REAL,               -- scorecard value, 0-1
    source_row      INTEGER NOT NULL
);

CREATE TABLE shipments (
    po_id               TEXT PRIMARY KEY,
    part_id             TEXT NOT NULL REFERENCES parts(part_id),
    order_date          TEXT NOT NULL,
    promised_date       TEXT NOT NULL,  -- ORIGINAL promise; emails may revise it (Phase 4)
    actual_date         TEXT,           -- NULL = not arrived by the extract, or arrival date unusable
    qty_ordered         INTEGER NOT NULL,
    qty_received        INTEGER,
    qty_rejected        INTEGER,
    carrier             TEXT,
    status_at_extract   TEXT,           -- Received / Partial / Open AS OF 2026-07-03. Never use in the replay.
    arrival_flag        TEXT,           -- NULL, or why actual_date is unusable
    source_row          INTEGER NOT NULL
);

CREATE TABLE inventory_snapshots (      -- the SYSTEM's quantity, once a day per part and location
    snapshot_date   TEXT NOT NULL,
    snapshot_ts     TEXT NOT NULL,
    part_id         TEXT NOT NULL REFERENCES parts(part_id),
    location        TEXT NOT NULL,      -- WH-MAIN or LINESIDE-1
    system_qty      INTEGER NOT NULL,   -- may be negative (system believes it used more than it had)
    source_row      INTEGER NOT NULL,
    PRIMARY KEY (snapshot_date, part_id, location)
);

CREATE TABLE cycle_counts (             -- a person physically counted a location
    count_ts        TEXT NOT NULL,
    count_date      TEXT NOT NULL,
    part_id         TEXT NOT NULL REFERENCES parts(part_id),
    location        TEXT NOT NULL,
    system_qty      INTEGER NOT NULL,
    counted_qty     INTEGER NOT NULL,
    counter_id      TEXT,
    source_row      INTEGER NOT NULL
);

CREATE TABLE production (
    prod_date       TEXT NOT NULL,
    shift           TEXT NOT NULL,      -- A or B
    planned_units   INTEGER NOT NULL,
    built_units     INTEGER,            -- NULL when missing or impossible
    downtime_min    INTEGER NOT NULL,
    scrap_qty       INTEGER,            -- packs scrapped; NULL when missing
    stop_category   TEXT,               -- material_shortage / equipment / NULL
    stop_part_id    TEXT,               -- the part named in a material shortage
    stop_detail     TEXT,               -- equipment reason, or the raw part text
    stop_reason_raw TEXT,
    source_row      INTEGER NOT NULL,
    PRIMARY KEY (prod_date, shift)
);

CREATE TABLE plan_changes (
    change_date     TEXT NOT NULL,      -- when the planner entered it (known from this day on)
    affected_date   TEXT NOT NULL,
    old_units       INTEGER NOT NULL,
    new_units       INTEGER NOT NULL,
    reason          TEXT,
    source_row      INTEGER NOT NULL
);

CREATE TABLE emails (                   -- split into messages only; meaning is extracted in Phase 4
    message_id      TEXT PRIMARY KEY,
    sent_at         TEXT NOT NULL,      -- sender's local time, time zone dropped
    sent_date       TEXT NOT NULL,
    from_address    TEXT NOT NULL,
    supplier_id     TEXT,               -- from the signature's supplier name
    subject         TEXT,
    body            TEXT
);

CREATE TABLE shift_notes (
    note_id         TEXT PRIMARY KEY,
    note_date       TEXT NOT NULL,
    shift           TEXT NOT NULL,
    supervisor      TEXT,
    text            TEXT NOT NULL
);

CREATE TABLE cleaning_log (             -- every value the cleaner changed
    log_id          INTEGER PRIMARY KEY,
    table_name      TEXT NOT NULL,
    source_row      TEXT NOT NULL,
    column_name     TEXT NOT NULL,
    rule            TEXT NOT NULL,
    old_value       TEXT,
    new_value       TEXT
);

CREATE TABLE rejected_rows (            -- every raw row that did not make it into a clean table
    reject_id       INTEGER PRIMARY KEY,
    table_name      TEXT NOT NULL,
    source_row      TEXT NOT NULL,
    reason          TEXT NOT NULL,
    raw_values      TEXT NOT NULL       -- the original row as JSON
);
