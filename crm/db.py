"""Database connection, transaction helpers, and decimal utilities for Abbasi Auto Machinery CRM."""

import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STORAGE_DIR = os.path.join(BASE_DIR, "storage")
PRIVATE_FILES_DIR = os.path.join(STORAGE_DIR, "private_files")
BACKUP_DIR = os.path.join(STORAGE_DIR, "backups")
DB_PATH = os.environ.get("AAM_DB_PATH", os.path.join(STORAGE_DIR, "crm.db"))

_DB_LOCK = threading.RLock()


def ensure_storage_dirs():
    os.makedirs(STORAGE_DIR, exist_ok=True)
    os.makedirs(PRIVATE_FILES_DIR, exist_ok=True)
    os.makedirs(BACKUP_DIR, exist_ok=True)


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def to_decimal(val, default="0") -> Decimal:
    if val is None or val == "":
        return Decimal(default)
    if isinstance(val, Decimal):
        return val
    return Decimal(str(val).replace(",", "").strip())


def round_usd(val) -> Decimal:
    return to_decimal(val).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def round_jpy(val) -> Decimal:
    return to_decimal(val).quantize(Decimal("1"), rounding=ROUND_HALF_UP)


def money_str(val, currency="USD") -> str:
    d = to_decimal(val)
    if currency == "JPY":
        return str(round_jpy(d))
    return f"{round_usd(d):.2f}"


def get_connection(db_path: str = None) -> sqlite3.Connection:
    ensure_storage_dirs()
    path = db_path or DB_PATH
    conn = sqlite3.connect(path, timeout=30.0, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA busy_timeout = 10000;")
    return conn


@contextmanager
def transaction(db_path: str = None):
    """Context manager for an ACID IMMEDIATE transaction."""
    with _DB_LOCK:
        conn = get_connection(db_path)
        try:
            conn.execute("BEGIN IMMEDIATE;")
            yield conn
            if conn.in_transaction:
                conn.execute("COMMIT;")
        except Exception:
            try:
                if conn.in_transaction:
                    conn.execute("ROLLBACK;")
            except Exception:
                pass
            raise
        finally:
            conn.close()


@contextmanager
def readonly(db_path: str = None):
    """Context manager for read-only queries."""
    conn = get_connection(db_path)
    try:
        yield conn
    finally:
        conn.close()


def rows_to_dicts(rows) -> list:
    return [dict(r) for r in rows]


def row_to_dict(row):
    return dict(row) if row is not None else None
