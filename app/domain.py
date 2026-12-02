"""Domain constants and date helpers.

The state list, work order types and the result/fault code shape are copied from
the Nuvolo instance at ISS Solutions so records read the same way. Edit CODE tables
for a different policy; do not edit the state numbers, they are referenced by the
compliance math.
"""
from __future__ import annotations

import calendar
import datetime as dt

# Numeric state values. Label first, code second: the instance stores the number.
STATES = {
    1: "New Request",
    2: "Work in Progress",
    3: "Closed Complete",
    10: "Waiting for Parts",
    12: "Waiting for Vendor Service",
    13: "Item in use",
    14: "Item not found",
    15: "Waiting for Approval",
    16: "Waiting for Vendor Paperwork",
}
STATE_BY_LABEL = {v: k for k, v in STATES.items()}

OPEN_STATES = tuple(k for k in STATES if k != 3)

# States that score a PM as complete under the GHTM PM policy even though no
# inspection happened. Documentation of why is the whole metric.
PM_COUNTING_STATES = (10, 13, 14, 16)

WO_TYPES = (
    "Preventive Maintenance",
    "Repair Request",
    "Incident Report",
    "Repair Not Inventoried",
    "Disposal / PHI",
    "Safety Inspection",
)

PM_TYPE = "Preventive Maintenance"
REPAIR_TYPES = ("Repair Request", "Repair Not Inventoried")

# Work order types that require a fault code on close.
FAULT_CODE_REQUIRED = ("Repair Request", "Incident Report", "Repair Not Inventoried",
                       "Disposal / PHI")

RESULT_CODES = (
    ("1", "Completed / PM Passed", ""),
    ("2", "Completed by OEM", ""),
    ("3", "Removed from Service", ""),
    ("4", "Completed, Follow-up Required", "Repair Request"),
    ("18", "Device Not Found", "Incident Report"),
    ("34", "No Action Required (duplicate request)", "Repair Request,Incident Report"),
)

# Starter fault set. The one code with a documented meaning comes from the ISS
# work order policy; the rest are placeholders to be replaced with your own list.
FAULT_CODES = (
    ("1", "No Fault Found", ""),
    ("2", "Worn or broken component", ""),
    ("3", "Electrical fault", ""),
    ("4", "Mechanical fault", ""),
    ("5", "Software or configuration", ""),
    ("22", "Blood / fluid spill", ""),
    ("99", "Other (describe in notes)", ""),
)

PRIORITY = {1: "1 - Critical", 2: "2 - High", 3: "3 - Moderate", 4: "4 - Low"}
URGENCY_KEEP = ("3 - Moderate", "2 - High", "1 - Critical")
URGENCY_DEFAULT = "2 - High"


def state_label(value) -> str:
    try:
        return STATES.get(int(value), "Unknown")
    except (TypeError, ValueError):
        return str(value or "")


def add_months(d: dt.date, months: int) -> dt.date:
    y = d.year + (d.month - 1 + months) // 12
    m = (d.month - 1 + months) % 12 + 1
    day = min(d.day, calendar.monthrange(y, m)[1])
    return dt.date(y, m, day)


def month_bounds(year: int, month: int) -> tuple[dt.date, dt.date]:
    return dt.date(year, month, 1), dt.date(year, month, calendar.monthrange(year, month)[1])


def parse_date(value) -> dt.date | None:
    """Accepts YYYY-MM-DD, MM-DD-YYYY and ISO timestamps. The instance emits MM-DD-YYYY."""
    if not value:
        return None
    s = str(value).strip()[:19]
    for fmt in ("%Y-%m-%d", "%m-%d-%Y", "%Y-%m-%d %H:%M:%S", "%m-%d-%Y %H:%M:%S"):
        try:
            return dt.datetime.strptime(s, fmt).date()
        except ValueError:
            continue
    return None


def working_days(start: dt.date, end: dt.date, workdays=(0, 1, 2, 3)) -> int:
    """Mon-Thu compressed week by default. Deadlines are counted, not felt."""
    if end < start:
        return 0
    n = 0
    d = start
    while d <= end:
        if d.weekday() in workdays:
            n += 1
        d += dt.timedelta(days=1)
    return n
