"""PM batching, the compliance metric, and the overdue views.

Two rules drive everything here:
  1. A month's PM batch is issued on the first and due by the end of the month.
  2. An unstarted PM scores zero. Item in use, Item not found, Waiting for Parts and
     Waiting for Vendor Paperwork score the same as a completed inspection, which is
     why documenting why a device could not be seen matters more than bench time.
"""
from __future__ import annotations

import datetime as dt

try:
    from . import db
    from .domain import (PM_COUNTING_STATES, PM_TYPE, REPAIR_TYPES, add_months,
                         month_bounds, parse_date, state_label)
except ImportError:  # run as a script
    import db
    

def next_wo_number(conn, site_code: str, when: dt.date | None = None) -> str:
    when = when or dt.date.today()
    prefix = f"{site_code}{when:%y}"
    row = db.one(conn, "SELECT number FROM work_order WHERE number LIKE ?"
                       " ORDER BY number DESC LIMIT 1", (prefix + "%",))
    seq = 1
    if row:
        try:
            seq = int(row["number"][len(prefix):]) + 1
        except ValueError:
            seq = 1
    return f"{prefix}{seq:05d}"


def issue_pm_batch(conn, facility_id: int, year: int, month: int,
                   actor: str = "system", tech_id: int | None = None) -> dict:
    """Create the month's PM work orders. Idempotent: a second run issues nothing new."""
    issue_day, due_day = month_bounds(year, month)
    site = db.one(conn, "SELECT * FROM facility WHERE id = ?", (facility_id,))
    if not site:
        raise ValueError(f"facility {facility_id} not found")

    schedules = db.all_(conn, """
        SELECT s.*, a.control_number, a.description, a.model, a.manufacturer,
               a.under_contract, a.department_id, a.location, c.name AS class_name
          FROM pm_schedule s
          JOIN asset a ON a.id = s.asset_id
          LEFT JOIN asset_class c ON c.id = a.asset_class_id
         WHERE s.active = 1 AND a.facility_id = ?
           AND date(s.next_due) <= date(?)
      ORDER BY s.next_due""", (facility_id, due_day.isoformat()))

    created, skipped = [], []
    for s in schedules:
        # One open PM per asset at a time. A new PM is not generated while the
        # previous one is still open, and a batch already run this month is a no-op.
        existing = db.one(conn, """
            SELECT number FROM work_order
             WHERE asset_id = ? AND work_order_type = ?
               AND date(opened_at) BETWEEN date(?) AND date(?)""",
                          (s["asset_id"], PM_TYPE, issue_day.isoformat(),
                           due_day.isoformat()))
        if existing:
            skipped.append({"asset": s["control_number"], "reason": "already issued",
                            "number": existing["number"]})
            continue
        open_pm = db.one(conn, """
            SELECT number FROM work_order
             WHERE asset_id = ? AND work_order_type = ? AND state != 3
               AND date(opened_at) < date(?)""",
                         (s["asset_id"], PM_TYPE, issue_day.isoformat()))
        if open_pm:
            skipped.append({"asset": s["control_number"],
                            "reason": f"previous PM {open_pm['number']} still open",
                            "number": open_pm["number"]})
            continue

        number = next_wo_number(conn, site["site_code"], issue_day)
        desc = (f"PM - OEM {s['manufacturer'] or ''} {s['model'] or ''}").strip() \
            if s["under_contract"] else f"PM - {s['class_name'] or s['description'] or 'Device'}"
        cur = conn.execute("""
            INSERT INTO work_order (number, work_order_type, state, priority, urgency,
                asset_id, facility_id, department_id, location, assigned_to, opened_at,
                due_date, short_description, description, under_contract)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (number, PM_TYPE, 1, 4, "3 - Moderate", s["asset_id"], facility_id,
             s["department_id"], s["location"], tech_id, issue_day.isoformat(),
             due_day.isoformat(), desc,
             f"Level {s['level']} PM, every {s['interval_months']} months.",
             s["under_contract"]))
        db.log(conn, actor, "issue_batch", "work_order", cur.lastrowid, "number", None, number)
        created.append({"number": number, "asset": s["control_number"],
                        "class": s["class_name"], "due": due_day.isoformat()})

        # Next due counts from the issue date, not from the day it gets closed.
        conn.execute("UPDATE pm_schedule SET next_due = ? WHERE id = ?",
                     (add_months(issue_day, s["interval_months"]).isoformat(), s["id"]))

    conn.commit()
    return {"issued": len(created), "skipped": len(skipped),
            "created": created, "skipped_rows": skipped,
            "window": [issue_day.isoformat(), due_day.isoformat()]}


def _vendor_wo_before(conn, asset_id, issue_day: dt.date) -> bool:
    row = db.one(conn, f"""
        SELECT 1 FROM work_order
         WHERE asset_id = ? AND state IN (12, 16)
           AND work_order_type IN ({','.join('?' * len(REPAIR_TYPES))})
           AND date(opened_at) < date(?) LIMIT 1""",
                 (asset_id, *REPAIR_TYPES, issue_day.isoformat()))
    return row is not None


NOT_COUNTING_REASON = {
    1: "not started. An untouched PM scores zero",
    2: "worked on but never closed and never blocked",
    3: "closed, but the close date is outside the month",
}


def compliance(conn, facility_id: int, year: int, month: int,
               tech_id: int | None = None) -> dict:
    """Monthly PM compliance, exactly the GHTM formula, with the reason per work order."""
    issue_day, due_day = month_bounds(year, month)
    sql = """
        SELECT w.*, a.control_number, a.description, c.name AS class_name
          FROM work_order w
          LEFT JOIN asset a ON a.id = w.asset_id
          LEFT JOIN asset_class c ON c.id = a.asset_class_id
         WHERE w.work_order_type = ? AND w.facility_id = ?
           AND date(w.opened_at) BETWEEN date(?) AND date(?)"""
    args = [PM_TYPE, facility_id, issue_day.isoformat(), due_day.isoformat()]
    if tech_id:
        sql += " AND w.assigned_to = ?"
        args.append(tech_id)
    rows = db.all_(conn, sql + " ORDER BY a.control_number", tuple(args))

    counted, not_counted = [], []
    for r in rows:
        st = r["state"]
        closed = parse_date(r["closed_at"])
        if st == 3 and closed and issue_day <= closed <= due_day:
            counted.append((r, "closed inside the month"))
        elif st in PM_COUNTING_STATES:
            counted.append((r, f"{_label(st).lower()}: documented block, so it counts"))
        elif st == 12 and _vendor_wo_before(conn, r["asset_id"], issue_day):
            counted.append((r, "vendor service was already open when the PM issued"))
        elif st == 3:
            not_counted.append((r, f"closed {closed}, which falls outside the month"))
        else:
            not_counted.append((r, NOT_COUNTING_REASON.get(
                st, f"{_label(st).lower()}, which does not count")))

    total = len(rows)
    num = len(counted)
    return {
        "period": f"{year}-{month:02d}",
        "window": [issue_day.isoformat(), due_day.isoformat()],
        "issued": total,
        "counting": num,
        "percent": round(100.0 * num / total, 1) if total else None,
        "counted": [{"number": r["number"], "asset": r["control_number"],
                     "class": r["class_name"], "state": _label(r["state"]),
                     "reason": why} for r, why in counted],
        "not_counted": [{"number": r["number"], "asset": r["control_number"],
                         "class": r["class_name"], "state": _label(r["state"]),
                         "reason": why} for r, why in not_counted],
    }


def _label(value) -> str:
    return state_label(value)


def overdue(conn, facility_id: int, as_of: dt.date | None = None) -> dict:
    """The three numbers management actually asks about, repairs only."""
    as_of = as_of or dt.date.today()
    rows = db.all_(conn, """
        SELECT w.*, a.control_number, a.description
          FROM work_order w LEFT JOIN asset a ON a.id = w.asset_id
         WHERE w.state != 3 AND w.facility_id = ?
           AND w.work_order_type != ?""",
                   (facility_id, PM_TYPE))
    over_30, no_update_14, new_req_7 = [], [], []
    for r in rows:
        opened = parse_date(r["opened_at"])
        updated = parse_date(r["updated_at"])
        age = (as_of - opened).days if opened else 0
        idle = (as_of - updated).days if updated else age
        item = {"number": r["number"], "asset": r["control_number"],
                "type": r["work_order_type"], "state": _label(r["state"]),
                "age": age, "idle": idle,
                "short_description": r["short_description"]}
        if age > 30:
            over_30.append(item)
        if idle > 14:
            no_update_14.append(item)
        if r["state"] == 1 and age > 7:
            new_req_7.append(item)
    return {"as_of": as_of.isoformat(),
            "open_repairs": len(rows),
            "over_30_days": sorted(over_30, key=lambda x: -x["age"]),
            "no_update_14_days": sorted(no_update_14, key=lambda x: -x["idle"]),
            "new_request_over_7_days": sorted(new_req_7, key=lambda x: -x["age"])}
