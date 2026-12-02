"""Open CMMS web app: assets, PM batches, work orders, compliance reporting.

Run:  python -m uvicorn app.main:app --host 127.0.0.1 --port 8950
"""
from __future__ import annotations

import datetime as dt
import re
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

try:
    from . import db
    from . import domain as dom
    from . import pm as pm_mod
except ImportError:
    import db
    import domain as dom
    import pm as pm_mod

BASE = Path(__file__).resolve().parent.parent
templates = Jinja2Templates(directory=str(BASE / "templates"))
templates.env.globals.update(STATES=dom.STATES, PRIORITY=dom.PRIORITY, WO_TYPES=dom.WO_TYPES)

app = FastAPI(title="Open CMMS")


def conn():
    c = db.connect()
    return c


def facility_or_first(conn, fid):
    if fid:
        row = db.one(conn, "SELECT * FROM facility WHERE id = ?", (int(fid),))
        if row:
            return row
    return db.one(conn, "SELECT * FROM facility ORDER BY id LIMIT 1")


def ctx(request: Request, **kw):
    c = conn()
    fac = facility_or_first(c, request.query_params.get("facility"))
    kw.setdefault("facilities", db.all_(c, "SELECT * FROM facility ORDER BY name"))
    kw["facility"] = fac
    kw["today"] = dt.date.today()
    kw["states"] = dom.STATES
    kw["state_label"] = dom.state_label
    kw["active"] = kw.get("active", "")
    c.close()
    return kw


def notes_blocks(text: str | None) -> list[dict]:
    """Split resolution_detail into entries. The instance separates with CRLF CRLF."""
    if not text:
        return []
    blocks = [b.strip() for b in re.split(r"\n\s*\n", text.replace("\r\n", "\n")) if b.strip()]
    out = []
    for b in blocks:
        entry = {"raw": b, "technician": "", "work_date": "", "duration": "", "summary": b}
        summary_lines = []
        for line in b.split("\n"):
            low = line.lower()
            if low.startswith("technician:"):
                entry["technician"] = line.split(":", 1)[1].strip()
            elif low.startswith("work date:"):
                entry["work_date"] = line.split(":", 1)[1].strip()
            elif low.startswith("duration:"):
                entry["duration"] = line.split(":", 1)[1].strip()
            elif low.startswith("summary:"):
                summary_lines.append(line.split(":", 1)[1].strip())
            else:
                summary_lines.append(line.strip())
        entry["summary"] = "\n".join(summary_lines).strip()
        out.append(entry)
    out.reverse()
    return out


def note_entry(tech_name: str, work_date: str, minutes, summary: str) -> str:
    return (f"Technician: {tech_name}\n"
            f"Work Date: {work_date}\n"
            f"Duration: {minutes or 0} Minutes\n"
            f"Summary: {summary.strip()}")


def touch(conn, wo_id: int, actor: str, **fields):
    sets, args = [], []
    for k, v in fields.items():
        sets.append(f"{k} = ?")
        args.append(v)
    sets.append("updated_at = datetime('now')")
    conn.execute(f"UPDATE work_order SET {', '.join(sets)} WHERE id = ?", (*args, wo_id))
    for k, v in fields.items():
        db.log(conn, actor, "update", "work_order", wo_id, k, None, v)


# ---------------------------------------------------------------- dashboard
@app.get("/", response_class=HTMLResponse)
def dashboard(request: Request):
    c = conn()
    kw = ctx(request)
    fac = kw["facility"]
    if not fac:
        c.close()
        return templates.TemplateResponse(request, "empty.html", kw)

    fid = fac["id"]
    y, m = dt.date.today().year, dt.date.today().month
    comp = pm_mod.compliance(c, fid, y, m)
    od = pm_mod.overdue(c, fid)

    counts = db.all_(c, """
        SELECT state, COUNT(*) n FROM work_order
         WHERE facility_id = ? AND state != 3 GROUP BY state""", (fid,))
    open_by_state = {dom.state_label(r["state"]): r["n"] for r in counts}
    open_total = sum(open_by_state.values())

    next_month_due = db.one(c, """
        SELECT COUNT(*) n, MIN(s.next_due) d FROM pm_schedule s
          JOIN asset a ON a.id = s.asset_id
         WHERE s.active = 1 AND a.facility_id = ? AND date(s.next_due) <= date(?)
           AND date(s.next_due) > date(?)""",
                            (fid, dom.month_bounds(y, m)[1].isoformat(),
                             dom.month_bounds(y, m)[1].isoformat()))

    recent = db.all_(c, """
        SELECT number, work_order_type, state, short_description, updated_at
          FROM work_order WHERE facility_id = ? ORDER BY updated_at DESC LIMIT 8""", (fid,))
    techs = db.all_(c, "SELECT * FROM tech WHERE active = 1 ORDER BY name")
    c.close()
    kw.update(open_total=open_total, open_by_state=open_by_state, comp=comp, od=od,
              techs=techs, recent=recent, next_month_due=next_month_due["n"])
    return templates.TemplateResponse(request, "dashboard.html", kw)


# ---------------------------------------------------------------- assets
@app.get("/assets", response_class=HTMLResponse)
def assets(request: Request, q: str = "", status: str = ""):
    c = conn()
    kw = ctx(request)
    fac = kw["facility"]
    sql = """SELECT a.*, c.name class_name, d.name dept_name,
                    (SELECT COUNT(*) FROM work_order w WHERE w.asset_id = a.id AND w.state != 3) open_wos
               FROM asset a
               LEFT JOIN asset_class c ON c.id = a.asset_class_id
               LEFT JOIN department d ON d.id = a.department_id
              WHERE a.facility_id = ?"""
    args = [fac["id"]]
    if q:
        sql += " AND (a.control_number LIKE ? OR a.description LIKE ? OR a.model LIKE ?)"
        args += [f"%{q}%"] * 3
    if status:
        sql += " AND a.install_status = ?"
        args.append(status)
    rows = db.all_(c, sql + " ORDER BY a.control_number LIMIT 500", tuple(args))
    c.close()
    kw.update(rows=rows, q=q, status=status)
    return templates.TemplateResponse(request, "assets.html", kw)


@app.get("/assets/{control}", response_class=HTMLResponse)
def asset_detail(request: Request, control: str):
    c = conn()
    kw = ctx(request)
    a = db.one(c, """SELECT a.*, c.name class_name, c.pm_procedure, c.pm_procedure_title,
                            d.name dept_name
                       FROM asset a LEFT JOIN asset_class c ON c.id = a.asset_class_id
                       LEFT JOIN department d ON d.id = a.department_id
                      WHERE a.control_number = ?""", (control,))
    if not a:
        kw["msg"] = f"No asset with control number {control}"
        c.close()
        return templates.TemplateResponse(request, "empty.html", kw)
    sched = db.all_(c, "SELECT * FROM pm_schedule WHERE asset_id = ? AND active = 1"
                       " ORDER BY level", (a["id"],))
    hist = db.all_(c, """SELECT * FROM work_order WHERE asset_id = ? ORDER BY opened_at DESC
                          LIMIT 40""", (a["id"],))
    c.close()
    kw.update(a=a, sched=sched, hist=hist)
    return templates.TemplateResponse(request, "asset.html", kw)


# ---------------------------------------------------------------- work orders
@app.get("/work-orders", response_class=HTMLResponse)
def wos(request: Request, view: str = "open", q: str = "", tech: str = ""):
    c = conn()
    kw = ctx(request)
    fac = kw["facility"]
    sql = """SELECT w.*, a.control_number, t.name tech_name
               FROM work_order w
               LEFT JOIN asset a ON a.id = w.asset_id
               LEFT JOIN tech t ON t.id = w.assigned_to
              WHERE w.facility_id = ?"""
    args = [fac["id"]]
    if view == "open":
        sql += " AND w.state != 3"
    elif view == "pm":
        sql += " AND w.work_order_type = 'Preventive Maintenance'"
    elif view == "closed":
        sql += " AND w.state = 3"
    if q:
        sql += " AND (w.number LIKE ? OR w.short_description LIKE ? OR a.control_number LIKE ?)"
        args += [f"%{q}%"] * 3
    if tech:
        sql += " AND w.assigned_to = ?"
        args.append(int(tech))
    sql += " ORDER BY CASE w.state WHEN 1 THEN 0 ELSE 1 END, w.due_date LIMIT 400"
    rows = db.all_(c, sql, tuple(args))
    techs = db.all_(c, "SELECT * FROM tech WHERE active = 1 ORDER BY name")
    c.close()
    kw.update(rows=rows, view=view, q=q, techs=techs, tech=tech)
    return templates.TemplateResponse(request, "workorders.html", kw)


@app.post("/work-orders")
async def create_wo(request: Request):
    form = await request.form()
    c = conn()
    fac = facility_or_first(c, form.get("facility_id"))
    asset = db.one(c, "SELECT * FROM asset WHERE control_number = ?",
                   ((form.get("control_number") or "").strip().upper(),))
    if not asset:
        c.close()
        return RedirectResponse(f"/work-orders?msg=asset+not+found", status_code=303)
    wtype = form.get("work_order_type") or "Repair Request"
    number = pm_mod.next_wo_number(c, fac["site_code"])
    tech_id = form.get("assigned_to") or None
    cur = c.execute("""
        INSERT INTO work_order (number, work_order_type, state, priority, urgency, asset_id,
            facility_id, department_id, location, assigned_to, due_date, short_description,
            description)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (number, wtype, 1, int(form.get("priority") or 4), form.get("urgency") or "2 - High",
         asset["id"], fac["id"], asset["department_id"], asset["location"],
         int(tech_id) if tech_id else None,
         (dt.date.today() + dt.timedelta(days=30)).isoformat(),
         form.get("short_description") or f"{wtype} - {asset['control_number']}",
         form.get("description") or ""))
    db.log(c, form.get("actor") or "tech", "create", "work_order", cur.lastrowid, "number",
           None, number)
    c.commit()
    c.close()
    return RedirectResponse(f"/work-orders/{number}", status_code=303)


@app.get("/work-orders/{number}", response_class=HTMLResponse)
def wo_detail(request: Request, number: str):
    c = conn()
    kw = ctx(request)
    w = db.one(c, """SELECT w.*, a.control_number, a.description asset_desc, a.model, a.manufacturer,
                            a.serial_number, a.asset_class_id, c.name class_name,
                            t.name tech_name, cb.name closer
                       FROM work_order w
                       LEFT JOIN asset a ON a.id = w.asset_id
                       LEFT JOIN asset_class c ON c.id = a.asset_class_id
                       LEFT JOIN tech t ON t.id = w.assigned_to
                       LEFT JOIN tech cb ON cb.id = w.closed_by
                      WHERE w.number = ?""", (number,))
    if not w:
        kw["msg"] = f"No work order {number}"
        c.close()
        return templates.TemplateResponse(request, "empty.html", kw)
    items = db.all_(c, """SELECT i.*, t.name tech_name FROM wo_item i
                            LEFT JOIN tech t ON t.id = i.tech_id
                           WHERE i.wo_id = ? ORDER BY i.id""", (w["id"],))
    techs = db.all_(c, "SELECT * FROM tech WHERE active = 1 ORDER BY name")
    result_codes = db.all_(c, "SELECT * FROM code WHERE kind = 'result' ORDER BY CAST(code AS INT)")
    fault_codes = db.all_(c, "SELECT * FROM code WHERE kind = 'fault' ORDER BY CAST(code AS INT)")
    parts = db.all_(c, """SELECT p.* FROM part p
                           WHERE p.asset_class_id = ? OR p.asset_class_id IS NULL
                           ORDER BY p.part_number LIMIT 60""", (w["asset_class_id"],))
    c.close()
    kw.update(w=w, notes=notes_blocks(w["resolution_detail"]), items=items, techs=techs,
              result_codes=result_codes, fault_codes=fault_codes, parts=parts,
              fault_required=(w["work_order_type"] in dom.FAULT_CODE_REQUIRED))
    return templates.TemplateResponse(request, "wo.html", kw)


@app.post("/work-orders/{number}/note")
async def add_note(request: Request, number: str):
    form = await request.form()
    c = conn()
    w = db.one(c, "SELECT * FROM work_order WHERE number = ?", (number,))
    tech = db.one(c, "SELECT * FROM tech WHERE id = ?", (int(form.get("tech_id") or 1),))
    entry = note_entry(tech["name"], form.get("work_date") or dt.date.today().isoformat(),
                       form.get("minutes") or 0, form.get("summary") or "")
    body = (w["resolution_detail"] or "").rstrip()
    new = (body + "\n\n" + entry).strip() if body else entry
    touch(c, w["id"], tech["name"], resolution_detail=new)
    if form.get("minutes"):
        c.execute("""INSERT INTO wo_item (wo_id, kind, tech_id, work_date, minutes, summary)
                     VALUES (?, 'labor', ?, ?, ?, ?)""",
                  (w["id"], tech["id"], form.get("work_date") or dt.date.today().isoformat(),
                   int(form["minutes"]), form.get("summary")))
    c.commit()
    c.close()
    return RedirectResponse(f"/work-orders/{number}", status_code=303)


@app.post("/work-orders/{number}/state")
async def set_state(request: Request, number: str):
    form = await request.form()
    c = conn()
    w = db.one(c, "SELECT * FROM work_order WHERE number = ?", (number,))
    actor = form.get("actor") or "tech"
    state = int(form.get("state"))
    touch(c, w["id"], actor, state=state)
    db.log(c, actor, "update", "work_order", w["id"], "state",
           w["state"], state)
    c.commit()
    c.close()
    return RedirectResponse(f"/work-orders/{number}", status_code=303)


@app.post("/work-orders/{number}/labor")
async def add_labor(request: Request, number: str):
    form = await request.form()
    c = conn()
    w = db.one(c, "SELECT * FROM work_order WHERE number = ?", (number,))
    c.execute("""INSERT INTO wo_item (wo_id, kind, tech_id, work_date, minutes, summary, status)
                 VALUES (?, 'labor', ?, ?, ?, ?, 'submitted')""",
              (w["id"], int(form.get("tech_id") or 1),
               form.get("work_date") or dt.date.today().isoformat(),
               int(form.get("minutes") or 0), form.get("summary") or ""))
    db.log(c, "tech", "create", "wo_item", w["id"], "labor", None, form.get("minutes"))
    touch(c, w["id"], "tech", state=w["state"])
    c.commit()
    c.close()
    return RedirectResponse(f"/work-orders/{number}#cost", status_code=303)


@app.post("/work-orders/{number}/part")
async def add_part(request: Request, number: str):
    form = await request.form()
    c = conn()
    w = db.one(c, "SELECT * FROM work_order WHERE number = ?", (number,))
    pn = (form.get("part_number") or "").strip().upper()
    qty = float(form.get("quantity") or 1)
    unit = form.get("unit_cost")
    if not unit:
        p = db.one(c, "SELECT unit_cost FROM part WHERE part_number = ?", (pn,))
        unit = (p["unit_cost"] if p else 0) or 0
    c.execute("""INSERT INTO wo_item (wo_id, kind, part_number, description, quantity, unit_cost)
                 VALUES (?, 'part', ?, ?, ?, ?)""",
              (w["id"], pn, form.get("description") or "", qty, float(unit)))
    touch(c, w["id"], "tech", state=w["state"])
    c.commit()
    c.close()
    return RedirectResponse(f"/work-orders/{number}#cost", status_code=303)


@app.post("/work-orders/{number}/close")
async def close_wo(request: Request, number: str):
    form = await request.form()
    c = conn()
    w = db.one(c, "SELECT * FROM work_order WHERE number = ?", (number,))
    result = (form.get("result_code") or "").strip()
    fault = (form.get("fault_code") or "").strip()
    is_pm = w["work_order_type"] == dom.PM_TYPE
    error = ""
    if not result:
        error = "A result code is required to close."
    elif w["work_order_type"] in dom.FAULT_CODE_REQUIRED and not fault and result not in ("18", "34"):
        error = "This work order type requires a fault code."
    if error:
        c.close()
        return RedirectResponse(f"/work-orders/{number}?error={error.replace(' ', '+')}",
                                status_code=303)
    # A PM close carries no fault code, per the policy this is modeled on.
    if is_pm:
        fault = ""
    tech_id = int(form.get("tech_id") or 1)
    today = dt.date.today().isoformat()
    summary = (form.get("summary") or "").strip()
    body = (w["resolution_detail"] or "").rstrip()
    if summary:
        entry = note_entry(db.one(c, "SELECT name FROM tech WHERE id = ?", (tech_id,))["name"],
                           today, form.get("minutes") or 0, summary)
        body = (body + "\n\n" + entry).strip() if body else entry
    touch(c, w["id"], "tech", state=3, closed_at=dt.datetime.now().isoformat(" ", "seconds"),
          service_date=today, closed_by=tech_id, result_code=result,
          fault_code=fault or None, resolution_detail=body or None)
    if form.get("minutes"):
        c.execute("""INSERT INTO wo_item (wo_id, kind, tech_id, work_date, minutes, summary)
                     VALUES (?, 'labor', ?, ?, ?, ?)""",
                  (w["id"], tech_id, today, int(form["minutes"]), summary or "close"))
    c.commit()
    c.close()
    return RedirectResponse(f"/work-orders/{number}", status_code=303)


# ---------------------------------------------------------------- PM batches
@app.get("/pm", response_class=HTMLResponse)
def pm_page(request: Request, year: str = "", month: str = ""):
    c = conn()
    kw = ctx(request)
    y = int(year or dt.date.today().year)
    m = int(month or dt.date.today().month)
    comp = pm_mod.compliance(c, kw["facility"]["id"], y, m)
    due = db.all_(c, """SELECT s.*, a.control_number, a.description, c.name class_name,
                               a.manufacturer, a.model
                          FROM pm_schedule s JOIN asset a ON a.id = s.asset_id
                          LEFT JOIN asset_class c ON c.id = a.asset_class_id
                         WHERE s.active = 1 AND a.facility_id = ?
                           AND date(s.next_due) <= date(?)
                      ORDER BY s.next_due""",
                  (kw["facility"]["id"], dom.month_bounds(y, m)[1].isoformat()))
    techs = db.all_(c, "SELECT * FROM tech WHERE active = 1 ORDER BY name")
    c.close()
    kw.update(comp=comp, due=due, year=y, month=m,
              window=dom.month_bounds(y, m),
              facility_techs=techs,
              wd=dom.working_days(dom.month_bounds(y, m)[0], dom.month_bounds(y, m)[1]))
    return templates.TemplateResponse(request, "pm.html", kw)


@app.post("/pm/issue")
async def pm_issue(request: Request):
    form = await request.form()
    c = conn()
    fac = facility_or_first(c, form.get("facility_id"))
    y = int(form.get("year") or dt.date.today().year)
    m = int(form.get("month") or dt.date.today().month)
    res = pm_mod.issue_pm_batch(c, fac["id"], y, m, actor="tech",
                                tech_id=int(form["tech_id"]) if form.get("tech_id") else None)
    c.close()
    return RedirectResponse(f"/pm?year={y}&month={m}&issued={res['issued']}", status_code=303)


# ---------------------------------------------------------------- reports
@app.get("/reports", response_class=HTMLResponse)
def reports(request: Request, year: str = "", month: str = ""):
    c = conn()
    kw = ctx(request)
    y = int(year or dt.date.today().year)
    m = int(month or dt.date.today().month)
    comp = pm_mod.compliance(c, kw["facility"]["id"], y, m)
    od = pm_mod.overdue(c, kw["facility"]["id"])
    techs = db.all_(c, "SELECT * FROM tech WHERE active = 1 ORDER BY name")
    per_tech = []
    for t in techs:
        r = pm_mod.compliance(c, kw["facility"]["id"], y, m, tech_id=t["id"])
        if r["issued"]:
            per_tech.append({"name": t["name"], **r})
    # Touch time by class, from the labour lines (the instance stores it in the note).
    touch = db.all_(c, """
        SELECT c.name class_name, COUNT(*) n,
               CAST(AVG(i.minutes) AS INT) avg_min,
               CAST(MIN(i.minutes) AS INT) min_min,
               CAST(MAX(i.minutes) AS INT) max_min
          FROM wo_item i
          JOIN work_order w ON w.id = i.wo_id
          LEFT JOIN asset a ON a.id = w.asset_id
          LEFT JOIN asset_class c ON c.id = a.asset_class_id
         WHERE i.kind = 'labor' AND i.minutes > 0
         GROUP BY c.name ORDER BY n DESC LIMIT 20""")
    parts = db.all_(c, """
        SELECT i.part_number, COUNT(*) uses, SUM(i.quantity) qty,
               CAST(SUM(i.quantity * i.unit_cost) AS INT) spend
          FROM wo_item i WHERE i.kind = 'part'
         GROUP BY i.part_number ORDER BY uses DESC LIMIT 20""")
    c.close()
    kw.update(comp=comp, od=od, per_tech=per_tech, touch=touch, parts=parts, year=y, month=m)
    return templates.TemplateResponse(request, "reports.html", kw)


@app.get("/parts", response_class=HTMLResponse)
def parts(request: Request, q: str = ""):
    c = conn()
    kw = ctx(request)
    sql = """SELECT p.*, c.name class_name FROM part p
             LEFT JOIN asset_class c ON c.id = p.asset_class_id"""
    args = ()
    if q:
        sql += " WHERE p.part_number LIKE ? OR p.description LIKE ?"
        args = (f"%{q}%", f"%{q}%")
    rows = db.all_(c, sql + " ORDER BY p.part_number LIMIT 300", args)
    c.close()
    kw.update(rows=rows, q=q)
    return templates.TemplateResponse(request, "parts.html", kw)


@app.get("/api/compliance.json")
def api_compliance(facility: int | None = None, year: int | None = None,
                   month: int | None = None):
    c = conn()
    fac = facility_or_first(c, facility)
    y = year or dt.date.today().year
    m = month or dt.date.today().month
    comp = pm_mod.compliance(c, fac["id"], y, m)
    od = pm_mod.overdue(c, fac["id"])
    c.close()
    return JSONResponse({"facility": fac["name"], "compliance": comp, "overdue": od})


@app.get("/healthz")
def healthz():
    c = conn()
    n = db.one(c, "SELECT COUNT(*) n FROM work_order")["n"]
    c.close()
    return {"ok": True, "work_orders": n}


if __name__ == "__main__":
    uvicorn.run(app, host="127.0.0.1", port=8950)
