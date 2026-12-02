"""Synthetic demo data. No customer or patient data belongs in this file.

    python -m app.seed --reset

Builds two facilities, a device register, PM schedules spread across the year, three
months of PM batches with realistic closure rates, and a repair backlog with a few
genuinely overdue work orders so the dashboards have something to say.
"""
from __future__ import annotations

import argparse
import datetime as dt
import random
from pathlib import Path

try:
    from . import db
    from . import domain as dom
    from . import pm as pm_mod
except ImportError:
    import db
    import domain as dom
    import pm as pm_mod

random.seed(20261202)

CLASSES = [
    # name, procedure, title, interval months, models
    ("Defibrillator", "1004", "Defibrillator PM", 12,
     [("Stryker", "LIFEPAK 15"), ("ZOLL", "R Series"), ("Philips", "HeartStart XL+")]),
    ("Infusion Pump", "1007", "Infusion Pump PM", 12,
     [("Baxter", "Sigma Spectrum"), ("BD", "Alaris 8015"), ("B. Braun", "Infusomat Space")]),
    ("Ventilator", "1021", "Ventilator PM", 6,
     [("Hamilton", "C3"), ("Dräger", "Evita V500"), ("GE", "Carescape R860")]),
    ("Patient Monitor", "1010", "Patient Monitor PM", 12,
     [("Philips", "IntelliVue MX450"), ("GE", "B450"), ("Mindray", "BeneVision N15")]),
    ("Ultrasound", "1033", "Ultrasound PM", 12,
     [("GE", "Voluson S10"), ("Philips", "Affiniti 70"), ("Siemens", "Acuson Sequoia")]),
    ("Electrosurgical Unit", "1042", "ESU PM and electrical safety", 12,
     [("Valleylab", "ForceTriad"), ("Erbe", "VIO 300D"), ("Megadyne", "MEG 4")]),
    ("Anesthesia Machine", "1025", "Anesthesia Machine PM", 6,
     [("Dräger", "Fabius GS"), ("GE", "Aisys CS2"), ("Mindray", "A7")]),
    ("Lab Analyzer", "1050", "Lab Analyzer PM", 6,
     [("Abbott", "i-STAT 1"), ("Roche", "cobas b 221"), ("Siemens", "RAPIDPoint 500")]),
    ("Telemetry Transmitter", "1061", "Telemetry PM and battery service", 12,
     [("Philips", "M4841A"), ("GE", "ApexPro")]),
]

DEPTS = ["ICU", "Emergency Department", "Operating Room", "Respiratory Therapy",
         "Central Sterile", "Nursing 4 West", "Cardiac Cath Lab", "Labor and Delivery",
         "Laboratory", "Biomed Shop"]

TECHS = [("Dana Whitfield", "dwhitfield"), ("Marcus Bell", "mbell"),
         ("Priya Raghunathan", "praghunathan"), ("Tom Okafor", "tokafor")]

REPAIR_DESCRIPTIONS = [
    ("Infusion pump alarms occlusion with no line kink", "Repair Request"),
    ("Monitor loses network, falls off central station", "Repair Request"),
    ("Ventilator fails pre-use self test, error 3100", "Repair Request"),
    ("Defibrillator battery will not hold charge", "Repair Request"),
    ("Ultrasound probe housing cracked", "Repair Request"),
    ("ESU footswitch intermittent", "Repair Request"),
    ("Anesthesia machine bellows leak at 30 cmH2O", "Repair Request"),
    ("Wheel on transport cart broken", "Repair Not Inventoried"),
    ("Unit dropped, cracked bezel, no error codes", "Incident Report"),
    ("Fluid spill on keyboard, keys sticking", "Incident Report"),
    ("Telemetry pack signal dropout in 4 West hallway", "Repair Request"),
    ("Analyzer QC out of range after reagent change", "Repair Request"),
]

PARTS_FOR = {
    "Defibrillator": ["11141-000028", "21330-001176"],
    "Infusion Pump": ["106740", "49000267"],
    "Ventilator": ["8410000", "6512234"],
    "Patient Monitor": ["M3001A", "2090-0010"],
    "Ultrasound": ["H48681LK", "2337841"],
    "Electrosurgical Unit": ["E0507-380", "1018720"],
    "Anesthesia Machine": ["8605000", "M1208161"],
    "Lab Analyzer": ["06F08-01", "10313130"],
    "Telemetry Transmitter": ["M4841-60001", "2024-0012"],
}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--reset", action="store_true", help="delete the database first")
    ap.add_argument("--db", default=None)
    args = ap.parse_args()

    path = Path(args.db or db.DB_PATH)
    if args.reset and path.exists():
        for suffix in ("", "-wal", "-shm"):
            p = Path(str(path) + suffix)
            if p.exists():
                p.unlink()
        print(f"deleted {path}")

    c = db.connect(str(path))
    db.init(c)

    if db.one(c, "SELECT COUNT(*) n FROM facility")["n"]:
        print("database already has data; use --reset to rebuild")
        return

    today = dt.date.today()
    cur_issue, cur_due = dom.month_bounds(today.year, today.month)

    # ---- facilities and people
    c.execute("INSERT INTO facility (site_code, name, kind, address) VALUES (?,?,?,?)",
              ("GWV", "Geisinger Wyoming Valley", "hospital",
               "1000 East Mountain Blvd, Wilkes-Barre PA"))
    c.execute("INSERT INTO facility (site_code, name, kind, address) VALUES (?,?,?,?)",
              ("KIS", "Kistler Clinic", "clinic", "175 S Wilkes-Barre Blvd"))
    facs = {r["site_code"]: r["id"] for r in db.all_(c, "SELECT id, site_code FROM facility")}

    for fcode, fid in facs.items():
        for name in DEPTS[: 10 if fcode == "GWV" else 5]:
            c.execute("INSERT INTO department (name, facility_id) VALUES (?,?)", (name, fid))
    depts = {(r["facility_id"], r["name"]): r["id"] for r in db.all_(c, "SELECT * FROM department")}

    for name, user in TECHS:
        c.execute("INSERT INTO tech (name, username, department_id) VALUES (?,?,?)",
                  (name, user, depts[(facs["GWV"], "Biomed Shop")]))
    techs = db.all_(c, "SELECT * FROM tech ORDER BY id")

    classes = {}
    for name, proc, title, interval, models in CLASSES:
        cur = c.execute("""INSERT INTO asset_class (name, pm_procedure, pm_procedure_title,
                                                   pm_interval_months)
                           VALUES (?,?,?,?)""", (name, proc, title, interval))
        classes[name] = (cur.lastrowid, interval, models)
        for i, pn in enumerate(PARTS_FOR.get(name, [])):
            c.execute("""INSERT OR IGNORE INTO part (part_number, description, manufacturer,
                                                     asset_class_id, unit_cost, on_hand)
                         VALUES (?,?,?,?,?,?)""",
                      (pn, f"{name} spare {i + 1}", models[0][0], cur.lastrowid,
                       round(random.uniform(40, 1400), 2), random.randint(0, 12)))

    for kind, rows in (("result", dom.RESULT_CODES), ("fault", dom.FAULT_CODES)):
        for code, label, types in rows:
            c.execute("INSERT OR IGNORE INTO code (kind, code, label, work_order_types)"
                      " VALUES (?,?,?,?)", (kind, code, label, types))

    # ---- assets and schedules
    class_names = list(classes)
    seq = 50029000
    per_fac = {"GWV": 320, "KIS": 40}
    assets = []
    for fcode, fid in facs.items():
        for _ in range(per_fac[fcode]):
            cname = random.choice(class_names)
            cid, interval, models = classes[cname]
            mfr, model = random.choice(models)
            dept = random.choice([d for (f, d) in depts if f == fid])
            seq += 7
            control = f"{seq:09d}"
            under = 1 if random.random() < 0.18 else 0
            cur = c.execute("""INSERT INTO asset (control_number, number, description,
                    asset_class_id, manufacturer, model, serial_number, facility_id,
                    department_id, location, install_status, acquisition_cost, po_number,
                    purchase_date, under_contract)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (control, f"CDVC{seq:07d}", f"{cname} - {model}", cid, mfr, model,
                 f"{mfr[:2].upper()}{random.randint(100000, 999999)}", fid,
                 depts[(fid, dept)], f"{dept} - {random.choice(['1st', '2nd', '3rd'])} floor",
                 random.choices(["Installed", "In Use", "In Storage"],
                                [70, 27, 3])[0],
                 round(random.uniform(4000, 95000), 2),
                 f"PO{random.randint(100000, 999999)}",
                 (today - dt.timedelta(days=random.randint(400, 2600))).isoformat(),
                 under))
            assets.append((cur.lastrowid, fid, interval, control))
            assets[-1] = assets[-1] + (under,)

    # next_due spread so roughly an even slice lands in each month of the year
    for aid, fid, interval, control, under in assets:
        # Spread across the cadence, including the two months already behind us,
        # so each of the three seeded batches has real volume.
        offset = random.randint(-2, max(2, interval - 3))
        base = dom.add_months(dt.date(today.year, today.month, 1), offset)
        next_due = base.replace(day=random.randint(1, 28))
        c.execute("""INSERT INTO pm_schedule (asset_id, level, interval_months, anchor_date,
                                             next_due, active)
                     VALUES (?,1,?,?,?,1)""",
                  (aid, interval, (today - dt.timedelta(days=365)).isoformat(),
                   next_due.isoformat()))

    c.commit()

    # ---- three months of PM batches
    for back in (2, 1, 0):
        target = dom.add_months(cur_issue, -back)
        for fid in facs.values():
            pm_mod.issue_pm_batch(c, fid, target.year, target.month, actor="seed")

        pms = db.all_(c, """SELECT w.* FROM work_order w
                             WHERE w.work_order_type = ? AND date(w.opened_at) BETWEEN ? AND ?""",
                      (dom.PM_TYPE, target.isoformat(),
                       dom.month_bounds(target.year, target.month)[1].isoformat()))
        close_rate = (0.93, 0.90, 0.62)[2 - back]
        for w in pms:
            if random.random() < close_rate:
                day = random.randint(1, 28)
                closed = target.replace(day=min(day, 28))
                closed = min(closed, today)
                c.execute("""UPDATE work_order SET state = 3, closed_at = ?, service_date = ?,
                             closed_by = ?, result_code = '1', resolution_detail = ?
                             WHERE id = ?""",
                          (f"{closed.isoformat()} 15:30:00", closed.isoformat(),
                           random.choice(techs)["id"],
                           f"Technician: {random.choice(techs)['name']}\n"
                           f"Work Date: {closed.isoformat()}\nDuration: "
                           f"{random.choice([20, 30, 30, 45, 45, 60, 75])} Minutes\n"
                           "Summary: PM completed per procedure. No defects found.",
                           w["id"]))
                c.execute("""INSERT INTO wo_item (wo_id, kind, tech_id, work_date, minutes, summary)
                             VALUES (?, 'labor', ?, ?, ?, 'PM procedure')""",
                          (w["id"], random.choice(techs)["id"], closed.isoformat(),
                           random.choice([20, 30, 30, 45, 45, 60, 75])))
            else:
                state = random.choices([13, 14, 10, 12, 1, 2], [34, 12, 20, 10, 16, 8])[0]
                c.execute("UPDATE work_order SET state = ?, assigned_to = ?,"
                          " resolution_detail = ? WHERE id = ?",
                          (state, random.choice(techs)["id"],
                           "Technician: biomed\nWork Date: \nDuration: 0 Minutes\n"
                           "Summary: Device not accessible on the unit, PM not performed.",
                           w["id"]))
    c.commit()

    # ---- repair backlog
    for i in range(34):
        days_ago = random.randint(0, 78)
        opened = today - dt.timedelta(days=days_ago)
        desc, wtype = random.choice(REPAIR_DESCRIPTIONS)
        aid, fid, interval, control, under = random.choice(assets)
        number = pm_mod.next_wo_number(
            c, "GWV" if fid == facs["GWV"] else "KIS", opened)
        state = random.choices([1, 2, 3, 10, 12, 16], [18, 24, 34, 8, 10, 6])[0]
        if days_ago < 3:
            state = random.choice([1, 1, 2])
        closed_at = None
        if state == 3:
            closed_at = (opened + dt.timedelta(days=random.randint(0, 6))).isoformat() + " 14:00:00"
        tech = random.choice(techs)
        cur = c.execute("""INSERT INTO work_order (number, work_order_type, state, priority,
                urgency, asset_id, facility_id, department_id, location, assigned_to,
                opened_at, due_date, closed_at, service_date, short_description,
                description, resolution_detail, result_code, fault_code, closed_by,
                updated_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (number, wtype, state, random.choice([2, 3, 3, 4]), dom.URGENCY_DEFAULT,
             aid, fid, None, "unit", tech["id"],
             f"{opened.isoformat()} 08:{random.randint(10, 59):02d}:00",
             (opened + dt.timedelta(days=30)).isoformat(), closed_at,
             closed_at[:10] if closed_at else None, desc,
             "Called by unit staff. Device tagged out of service where applicable.",
             None,
             "1" if state == 3 else None,
             random.choice(["2", "3", "4"]) if state == 3 else None,
             tech["id"] if state == 3 else None,
             (min(opened + dt.timedelta(days=random.randint(0, 8)), today).isoformat()
              + " 16:00:00") if (state == 3 or days_ago < 20) else opened.isoformat() + " 09:00:00"))
        wid = cur.lastrowid
        if state == 3:
            c.execute("""INSERT INTO wo_item (wo_id, kind, tech_id, work_date, minutes, summary)
                         VALUES (?, 'labor', ?, ?, ?, 'Repair and verify')""",
                      (wid, tech["id"], closed_at[:10], random.choice([30, 45, 60, 90, 120])))
            if random.random() < 0.4:
                pn = random.choice(PARTS_FOR[random.choice(class_names)])
                c.execute("""INSERT INTO wo_item (wo_id, kind, part_number, description,
                                                  quantity, unit_cost)
                             VALUES (?, 'part', ?, 'Replacement part', ?, ?)""",
                          (wid, pn, random.choice([1, 1, 2]), round(random.uniform(30, 900), 2)))
    c.commit()

    # ---- purchase requests
    for i in range(3):
        cur = c.execute("INSERT INTO purchase_request (number, requester_id, facility_id, status)"
                        " VALUES (?,?,?,?)",
                        (f"PR{2600 + i:05d}", techs[i % len(techs)]["id"], facs["GWV"],
                         ["Requested", "Ordered", "Received"][i]))
        c.execute("""INSERT INTO pr_item (pr_id, part_number, quantity, unit_cost, po_number,
                                          ordered_quantity, received)
                     VALUES (?,?,?,?,?,?,?)""",
                  (cur.lastrowid, random.choice(PARTS_FOR["Ventilator"]), 2.0,
                   round(random.uniform(100, 800), 2), f"PO4500{100 + i}", 2.0,
                   2.0 if i == 2 else 0.0))

    c.execute("INSERT INTO event_log (actor, action, table_name, new_value) VALUES"
              " ('seed', 'create', 'database', ?)", (path.name,))
    c.commit()

    n = {t: db.one(c, f"SELECT COUNT(*) n FROM {t}")["n"]
         for t in ("asset", "work_order", "wo_item", "pm_schedule")}
    comp = pm_mod.compliance(c, facs["GWV"], today.year, today.month)
    print(f"seeded {path}")
    print(f"  assets {n['asset']}, work orders {n['work_order']}, cost lines {n['wo_item']},"
          f" pm schedules {n['pm_schedule']}")
    print(f"  {today:%Y-%m} PM issued {comp['issued']}, counting {comp['counting']},"
          f" compliance {comp['percent']}%")
    c.close()


if __name__ == "__main__":
    main()
