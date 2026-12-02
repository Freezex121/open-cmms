"""Smoke test against a running instance. Exercises every write path over HTTP.

    python scripts/smoke.py http://127.0.0.1:8950
"""
from __future__ import annotations

import json
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8950").rstrip("/")
ok, fail = 0, 0


def check(name, cond, extra=""):
    global ok, fail
    if cond:
        ok += 1
        print(f"  PASS  {name}")
    else:
        fail += 1
        print(f"  FAIL  {name} {extra}")


def get(path):
    with urllib.request.urlopen(BASE + path, timeout=20) as r:
        return r.status, r.read().decode("utf-8", "replace")


def post(path, data):
    body = urllib.parse.urlencode(data).encode()
    req = urllib.request.Request(BASE + path, data=body, method="POST")
    req.add_header("Content-Type", "application/x-www-form-urlencoded")
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.status, r.geturl(), r.read().decode("utf-8", "replace")


print("pages")
for path, needle in (("/", "PM compliance"), ("/work-orders", "Work orders"),
                     ("/pm", "PM batch"), ("/assets", "Asset register"),
                     ("/reports", "Compliance by technician"), ("/parts", "Part number")):
    status, html = get(path)
    check(f"{path} 200 and renders", status == 200 and needle in html)

status, body = get("/api/compliance.json")
api = json.loads(body)
check("api returns percent", "percent" in api["compliance"])
check("api overdue block", "over_30_days" in api["overdue"])

print("repair lifecycle")
_, assets_html = get("/assets")
control = re.search(r'/assets/(\d{9})"', assets_html).group(1)
status, url, html = post("/work-orders", {
    "control_number": control, "work_order_type": "Repair Request",
    "priority": "2", "short_description": "SMOKE TEST - pump will not prime",
    "description": "created by smoke test", "assigned_to": "1", "facility_id": "1"})
check("create work order redirects to detail", status == 200 and "/work-orders/" in url, url)
number = url.rsplit("/", 1)[-1]
check("new number matches site pattern", re.match(r"^[A-Z]{3}\d{7}$", number) is not None, number)

status, url, html = post(f"/work-orders/{number}/note", {
    "tech_id": "1", "work_date": "2026-12-02", "minutes": "30",
    "summary": "Found cracked prime valve, ordered replacement."})
check("note appended", "cracked prime valve" in html)
check("note duration recorded", "30 Minutes" in html)

status, url, html = post(f"/work-orders/{number}/state", {"state": "10", "actor": "smoke"})
check("state change to waiting for parts", "Waiting for Parts" in html)

status, url, html = post(f"/work-orders/{number}/labor", {
    "tech_id": "1", "work_date": "2026-12-02", "minutes": "45", "summary": "diag"})
check("labour line added", "45" in html)

status, url, html = post(f"/work-orders/{number}/part", {
    "part_number": "106740", "quantity": "1", "unit_cost": "212.50"})
check("part line added", "106740" in html)

# close without a fault code on a repair must be refused
status, url, html = post(f"/work-orders/{number}/close", {
    "result_code": "1", "fault_code": "", "tech_id": "1", "summary": "fixed"})
check("close blocked without fault code", "requires+a+fault+code" in url or "requires a fault code" in html, url)

status, url, html = post(f"/work-orders/{number}/close", {
    "result_code": "1", "fault_code": "3", "tech_id": "1", "minutes": "15",
    "summary": "Replaced prime valve, verified flow."})
check("close succeeds with codes", "Closed Complete" in html, url)
check("result code stored", ">1<" in html or "Result code" in html)

print("PM batch idempotency")
status, body = get("/api/compliance.json")
before = json.loads(body)["compliance"]["issued"]
status, url, html = post("/pm/issue", {"facility_id": "1", "year": "2026", "month": "12"})
after = json.loads(get("/api/compliance.json")[1])["compliance"]["issued"]
check("re-issuing the same month adds nothing", after == before, f"{before} -> {after}")

print(f"\n{ok} passed, {fail} failed")
sys.exit(1 if fail else 0)
