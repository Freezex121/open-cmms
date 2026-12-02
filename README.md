# Open CMMS

A small, self-hosted CMMS for biomedical and facilities equipment: device register,
preventive maintenance batches, work orders with real close-out rules, and the PM
compliance number management asks about.

The workflow, the state list and the close-out rules are modeled on a Nuvolo
deployment at a healthcare technology management (HTM) service organization. The data
model is deliberately dull so an export from that instance maps column to column.

No cloud dependency, no accounts, no telemetry. One Python process, one SQLite file.

## Run it

```bash
pip install -r requirements.txt
python -m app.seed --reset          # demo data, 360 devices, 3 months of history
python -m app.main                  # http://127.0.0.1:8950
```

On Windows without a terminal habit, `launch.cmd` installs dependencies and starts the
server in one double-click.

## What it does

**Device register.** Every device has a control number (the tag on the asset), a class,
manufacturer, model, serial, department, location and install status. The class carries
the PM procedure and the interval, so one procedure sheet covers every model in the class.

**PM batches.** A month's batch is issued on the first and due by the end of the month.
Re-running the batch is safe: assets that already have this month's PM are skipped, and
an asset whose previous PM is still open does not get a new one. The next due date counts
from the issue date, not from the day the work is closed.

**Close-out rules.** Closing requires a result code. Repair and incident types also
require a fault code. PMs carry no fault code at all. A request that is resolved closes
with the "No Action Required" result code rather than being deleted, so the request stays
in the record.

**PM compliance.** The number is not "PMs closed / PMs issued". A PM counts when it was
issued this month and is either closed this month or parked in a state that documents why
the device could not be inspected: waiting for parts, waiting for vendor paperwork, item
in use, item not found. An unstarted PM scores zero. The dashboard shows which PMs do not
count and why, because the reason is the whole metric.

**Overdue views.** Repairs open past 30 days, open work orders with no update in 14 days,
and new requests untouched for more than 7 days. Counted from timestamps, not from mood.

**Reporting.** PM compliance for a month with the per-work-order justification, compliance
by technician, touch time by device class from logged labour lines, parts spend, and a JSON
endpoint for pushing the numbers somewhere else.

## Layout

```
app/schema.sql   tables, indexes; field names follow the source instance
app/domain.py    state values, work order types, result and fault codes, date math
app/pm.py        batch issue, compliance math, overdue queries
app/main.py      FastAPI routes, server-rendered pages
app/seed.py      synthetic demo data
templates/       Jinja2, one file per screen, shared dark stylesheet in base.html
scripts/smoke.py end-to-end HTTP test of every write path
```

## Importing from an existing CMMS

There is no importer, on purpose: exports differ. The mapping is the work. Pull these
fields and write rows directly:

- asset: control_number, description, manufacturer, model, serial_number, department,
  location, install_status, acquisition_cost, po_number, purchase_date, under_contract
- pm_schedule: asset, interval_months, next_due
- work_order: number, type, state (numeric), urgency, opened_at, due_date, closed_at,
  service_date, short_description, resolution_detail, fault_code, result_code

Watch for these, all handled in the schema:

- Dates arrive as `MM-DD-YYYY` in some exports and `YYYY-MM-DD` in others.
  `domain.parse_date` takes both.
- PM frequency arrives as months in most places and as half-months elsewhere. Store
  months; 0.5 means 6.
- The complete date is not writable through every API. It is a column here, so no drift.
- Technician notes are one text field with entries separated by blank lines, each entry
  carrying technician, work date, duration and summary. That format is preserved verbatim
  so pasted notes from the old system still parse.

## Differences from the commercial product

- Single tenant. One database file per organization.
- No approvals, no purchasing integration, no mobile app, no barcode scanning.
- No per-field permissions. Access control is whatever you put in front of the port.
- No vendor portal. Vendor work is tracked with workflow states instead.
- Reports are a page, not a report builder.

## Before you point this at real equipment

- Change the fault code list. The starter set contains one documented code and six
  placeholders.
- Set your own PM procedures and intervals per class.
- Back up `data/cmms.db`. Copying the file is the backup, WAL included, but stop the
  process first or use `sqlite3 data/cmms.db ".backup out.db"`.
- Put it behind a reverse proxy with TLS and authentication if more than one person
  will reach it. There is no login screen.

## License

MIT.
