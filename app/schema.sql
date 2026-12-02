-- Open CMMS schema.
-- Field names follow the Nuvolo/ServiceNow instance this was modeled on, so an
-- import from that instance is a column map rather than a redesign.

PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS facility (
    id           INTEGER PRIMARY KEY,
    site_code    TEXT NOT NULL UNIQUE,      -- GWV
    name         TEXT NOT NULL,             -- Geisinger Wyoming Valley
    kind         TEXT,                      -- hospital, clinic, plant
    address      TEXT
);

CREATE TABLE IF NOT EXISTS department (
    id           INTEGER PRIMARY KEY,
    name         TEXT NOT NULL,
    facility_id  INTEGER REFERENCES facility(id)
);

CREATE TABLE IF NOT EXISTS tech (
    id            INTEGER PRIMARY KEY,
    name          TEXT NOT NULL,
    username      TEXT UNIQUE,
    department_id INTEGER REFERENCES department(id),
    active        INTEGER NOT NULL DEFAULT 1
);

-- Device class drives which PM procedure sheet applies. One sheet covers every
-- model in the class, which is why class is a first-class record here.
CREATE TABLE IF NOT EXISTS asset_class (
    id                  INTEGER PRIMARY KEY,
    name                TEXT NOT NULL UNIQUE,   -- Ventilator
    pm_procedure        TEXT,                   -- 1021
    pm_procedure_title  TEXT,
    pm_interval_months  INTEGER NOT NULL DEFAULT 12
);

CREATE TABLE IF NOT EXISTS asset (
    id                 INTEGER PRIMARY KEY,
    control_number     TEXT NOT NULL UNIQUE,  -- the tag on the device ("name" in Nuvolo)
    number             TEXT,                  -- internal id ("CDVC...")
    description        TEXT,
    asset_class_id     INTEGER REFERENCES asset_class(id),
    manufacturer       TEXT,
    model              TEXT,
    serial_number      TEXT,
    facility_id        INTEGER REFERENCES facility(id),
    department_id      INTEGER REFERENCES department(id),
    location           TEXT,
    install_status     TEXT NOT NULL DEFAULT 'Installed',
    acquisition_cost   REAL,
    po_number          TEXT,
    purchase_date      TEXT,
    under_contract     INTEGER NOT NULL DEFAULT 0,
    created_at         TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_asset_facility ON asset(facility_id);

-- PM frequency lives on the schedule record, not on the asset or the work order.
-- interval_months of 0.5 style values in the source system become 6 here.
CREATE TABLE IF NOT EXISTS pm_schedule (
    id               INTEGER PRIMARY KEY,
    asset_id         INTEGER NOT NULL REFERENCES asset(id) ON DELETE CASCADE,
    level            INTEGER NOT NULL DEFAULT 1,
    interval_months  INTEGER NOT NULL,
    anchor_date      TEXT NOT NULL,            -- month the cadence was set
    next_due         TEXT NOT NULL,            -- YYYY-MM-DD
    active           INTEGER NOT NULL DEFAULT 1
);
CREATE INDEX IF NOT EXISTS idx_pmsched_due ON pm_schedule(active, next_due);

CREATE TABLE IF NOT EXISTS work_order (
    id                INTEGER PRIMARY KEY,
    number            TEXT NOT NULL UNIQUE,
    work_order_type   TEXT NOT NULL,           -- Preventive Maintenance, Repair Request, ...
    state             INTEGER NOT NULL DEFAULT 1,   -- numeric, as the instance stores it
    priority          INTEGER NOT NULL DEFAULT 4,
    urgency           TEXT,                    -- Criticality on the form
    asset_id          INTEGER REFERENCES asset(id),
    facility_id       INTEGER REFERENCES facility(id),
    department_id     INTEGER REFERENCES department(id),
    location          TEXT,
    assigned_to       INTEGER REFERENCES tech(id),
    opened_at         TEXT NOT NULL DEFAULT (datetime('now')),
    due_date          TEXT,
    closed_at         TEXT,
    service_date      TEXT,                    -- Complete Date; API cannot always write it
    short_description TEXT NOT NULL,
    description       TEXT,
    resolution_detail TEXT,                    -- technician notes, newest block last
    fault_code        TEXT,
    result_code       TEXT,
    closed_by         INTEGER REFERENCES tech(id),
    under_contract    INTEGER NOT NULL DEFAULT 0,
    parent_wo         TEXT,
    created_at        TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at        TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_wo_state ON work_order(state);
CREATE INDEX IF NOT EXISTS idx_wo_asset ON work_order(asset_id);
CREATE INDEX IF NOT EXISTS idx_wo_opened ON work_order(opened_at);

-- Itemized cost lines (WOIC): labour and parts on one work order.
CREATE TABLE IF NOT EXISTS wo_item (
    id           INTEGER PRIMARY KEY,
    wo_id        INTEGER NOT NULL REFERENCES work_order(id) ON DELETE CASCADE,
    kind         TEXT NOT NULL,                 -- labor | part
    tech_id      INTEGER REFERENCES tech(id),
    work_date    TEXT,
    minutes      INTEGER,
    summary      TEXT,
    part_number  TEXT,
    description  TEXT,
    quantity     REAL,
    unit_cost    REAL,
    po_number    TEXT,
    status       TEXT NOT NULL DEFAULT 'submitted',
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_woitem_wo ON wo_item(wo_id);

CREATE TABLE IF NOT EXISTS part (
    id             INTEGER PRIMARY KEY,
    part_number    TEXT NOT NULL UNIQUE,   -- manufacturer part number only
    description    TEXT,
    manufacturer   TEXT,
    asset_class_id INTEGER REFERENCES asset_class(id),
    model          TEXT,
    unit_cost      REAL,
    on_hand        REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS purchase_request (
    id           INTEGER PRIMARY KEY,
    number       TEXT NOT NULL UNIQUE,
    requester_id INTEGER REFERENCES tech(id),
    facility_id  INTEGER REFERENCES facility(id),
    status       TEXT NOT NULL DEFAULT 'Requested',
    created_at   TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS pr_item (
    id               INTEGER PRIMARY KEY,
    pr_id            INTEGER NOT NULL REFERENCES purchase_request(id) ON DELETE CASCADE,
    part_id          INTEGER REFERENCES part(id),
    part_number      TEXT,
    quantity         REAL NOT NULL,
    unit_cost        REAL,
    po_number        TEXT,
    ordered_quantity REAL,
    received         REAL NOT NULL DEFAULT 0
);

-- Result and fault codes. Work order types a code is legal on, comma separated.
CREATE TABLE IF NOT EXISTS code (
    id               INTEGER PRIMARY KEY,
    kind             TEXT NOT NULL,      -- result | fault
    code             TEXT NOT NULL,
    label            TEXT NOT NULL,
    work_order_types TEXT,
    UNIQUE(kind, code)
);

-- Append-only. Every write records prior value so an auditor can replay a record.
CREATE TABLE IF NOT EXISTS event_log (
    id         INTEGER PRIMARY KEY,
    at         TEXT NOT NULL DEFAULT (datetime('now')),
    actor      TEXT,
    action     TEXT NOT NULL,       -- create | update | close | note | issue_batch
    table_name TEXT,
    row_id     INTEGER,
    field      TEXT,
    old_value  TEXT,
    new_value  TEXT
);
CREATE INDEX IF NOT EXISTS idx_event_row ON event_log(table_name, row_id);
