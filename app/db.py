"""SQLite access. One connection per request, WAL so the reader never blocks the writer."""
import os
import sqlite3
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DB_PATH = os.environ.get("CMMS_DB", str(ROOT / "data" / "cmms.db"))
SCHEMA = Path(__file__).resolve().parent / "schema.sql"


def connect(path: str | None = None) -> sqlite3.Connection:
    conn = sqlite3.connect(path or DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))
    conn.commit()


def log(conn, actor, action, table_name=None, row_id=None, field=None,
        old=None, new=None) -> None:
    conn.execute(
        "INSERT INTO event_log (actor, action, table_name, row_id, field, old_value, new_value)"
        " VALUES (?,?,?,?,?,?,?)",
        (actor, action, table_name, row_id, field,
         None if old is None else str(old), None if new is None else str(new)),
    )


def one(conn, sql, args=()):
    return conn.execute(sql, args).fetchone()


def all_(conn, sql, args=()):
    return conn.execute(sql, args).fetchall()
