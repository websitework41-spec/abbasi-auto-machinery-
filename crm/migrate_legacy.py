"""Idempotent migration & legacy import utilities for Abbasi Auto Machinery CRM."""

import json
import os
import re
import shutil
import uuid
from datetime import datetime, timezone

from .audit import log_audit
from .db import BACKUP_DIR, BASE_DIR, DB_PATH, readonly, transaction, utc_now_iso

DATA_DIR = os.path.join(BASE_DIR, "data")

DEFAULT_PORTS = [
    ("Yokohama, Japan", "Japan", "JPYOK", "Loading"),
    ("Kobe, Japan", "Japan", "JPUKB", "Loading"),
    ("Karachi, Pakistan", "Pakistan", "PKKHI", "Destination"),
    ("Dubai (Jebel Ali), UAE", "United Arab Emirates", "AEJEA", "Destination"),
    ("Mombasa, Kenya", "Kenya", "KEMBA", "Destination"),
    ("Dar es Salaam, Tanzania", "Tanzania", "TZDAR", "Destination"),
    ("Durban, South Africa", "South Africa", "ZADUR", "Destination"),
    ("Kingston, Jamaica", "Jamaica", "JMKIN", "Destination"),
    ("Auckland, New Zealand", "New Zealand", "NZAKL", "Destination"),
    ("Colombo, Sri Lanka", "Sri Lanka", "LKCMB", "Destination"),
    ("Tema, Ghana", "Ghana", "GHTEM", "Destination"),
    ("Lagos, Nigeria", "Nigeria", "NGLOS", "Destination"),
]


def normalize_email(email: str) -> str:
    return (email or "").strip().lower()


def normalize_phone(phone: str) -> str:
    digits = re.sub(r"[^\d+]", "", (phone or "").strip())
    if digits.startswith("00"):
        digits = "+" + digits[2:]
    return digits


def seed_initial_data_if_empty(db_path: str = None):
    """Idempotently seed ports, company settings, inventory, and inquiries from data/*.json if DB is empty."""
    now = utc_now_iso()
    with transaction(db_path) as conn:
        # 1. Seed default ports if empty
        port_cnt = conn.execute("SELECT COUNT(*) AS c FROM ports").fetchone()["c"]
        if port_cnt == 0:
            for name, country, code, role in DEFAULT_PORTS:
                conn.execute(
                    "INSERT OR IGNORE INTO ports (id, name, country, code, port_role, is_active) VALUES (?, ?, ?, ?, ?, 1)",
                    (f"PRT-{uuid.uuid4().hex[:8].upper()}", name, country, code, role),
                )

        # 2. Seed timezone setting
        conn.execute(
            "INSERT OR IGNORE INTO app_settings (key, value, updated_at) VALUES ('timezone', 'Asia/Tokyo', ?)",
            (now,),
        )

        # 3. Seed company settings from data/company.json if missing
        cp_row = conn.execute("SELECT value FROM app_settings WHERE key = 'company_profile'").fetchone()
        cp_file = os.path.join(DATA_DIR, "company.json")
        if not cp_row and os.path.exists(cp_file):
            with open(cp_file, "r", encoding="utf-8") as f:
                cp_data = json.load(f)
            conn.execute(
                "INSERT INTO app_settings (key, value, updated_at) VALUES ('company_profile', ?, ?)",
                (json.dumps(cp_data, ensure_ascii=False), now),
            )

        # 4. Seed inventory from data/inventory.json if inventory table is empty
        inv_cnt = conn.execute("SELECT COUNT(*) AS c FROM inventory").fetchone()["c"]
        inv_file = os.path.join(DATA_DIR, "inventory.json")
        if inv_cnt == 0 and os.path.exists(inv_file):
            with open(inv_file, "r", encoding="utf-8") as f:
                inv_list = json.load(f)
            for item in inv_list:
                img = item.get("image") or "hero.jpg"
                imgs = item.get("images") if isinstance(item.get("images"), list) and item.get("images") else [img]
                status = item.get("status") or "Available"
                if status not in ("Available", "On Hold", "Reserved", "Sold", "New Arrival"):
                    status = "Available"
                conn.execute(
                    """
                    INSERT OR IGNORE INTO inventory (
                        id, stock_id, category, make, model, year, mileage, engine,
                        transmission, fuel, drive, steering, color, doors_seats,
                        origin, status, is_published, image, images_json, description,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)
                    """,
                    (
                        item.get("id") or f"veh-{uuid.uuid4().hex[:8]}",
                        item.get("stockId") or f"AAM-{uuid.uuid4().hex[:6].upper()}",
                        item.get("category") or "cars",
                        item.get("make") or "Unknown",
                        item.get("model") or "Vehicle",
                        int(item.get("year") or 2024),
                        item.get("mileage") or "",
                        item.get("engine") or "",
                        item.get("transmission") or "",
                        item.get("fuel") or "",
                        item.get("drive") or "",
                        item.get("steering") or "",
                        item.get("color") or "",
                        item.get("doorsSeats") or "",
                        item.get("origin") or "Japan",
                        status,
                        img,
                        json.dumps(imgs, ensure_ascii=False),
                        item.get("description") or "",
                        now,
                        now,
                    ),
                )

        # 5. Seed inquiries from data/inquiries.json if inquiries table is empty
        inq_cnt = conn.execute("SELECT COUNT(*) AS c FROM inquiries").fetchone()["c"]
        inq_file = os.path.join(DATA_DIR, "inquiries.json")
        if inq_cnt == 0 and os.path.exists(inq_file):
            with open(inq_file, "r", encoding="utf-8") as f:
                inq_list = json.load(f)
            for idx, item in enumerate(inq_list):
                inq_id = item.get("id") or f"INQ-{uuid.uuid4().hex[:8].upper()}"
                ref_no = item.get("ref_no") or f"INQ-LEGACY-{idx+1:04d}"
                email = item.get("email") or ""
                phone = item.get("phone") or ""
                conn.execute(
                    """
                    INSERT OR IGNORE INTO inquiries (
                        id, ref_no, source, kind, priority, status,
                        customer_name, email, email_norm, phone, phone_norm,
                        country, port, vehicle_label, message, raw_data_json,
                        created_at, updated_at
                    ) VALUES (?, ?, 'Legacy JSON', ?, 'Warm', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        inq_id,
                        ref_no,
                        item.get("kind") or "gen",
                        "New" if item.get("status") not in ("New", "Contacted", "Qualified", "Converted", "Closed", "Duplicate") else item.get("status"),
                        item.get("customerName") or "Customer",
                        email,
                        normalize_email(email),
                        phone,
                        normalize_phone(phone),
                        item.get("country") or "",
                        item.get("port") or "",
                        item.get("vehicle") or "General Inquiry",
                        item.get("message") or "",
                        json.dumps(item, ensure_ascii=False),
                        item.get("date") or now,
                        now,
                    ),
                )


def run_legacy_import(payload: dict, *, apply: bool, actor: dict, db_path: str = None) -> dict:
    """
    Owner-only dry-run and idempotent import for legacy browser localStorage / JSON backups.
    Never overwrites populated stock with empty dataset and never imports active_emp_id as identity.
    """
    inv_in = payload.get("abbasi_inventory_v2") or payload.get("inventory") or []
    inq_in = payload.get("abbasi_inquiries") or payload.get("inquiries") or []
    comp_in = payload.get("abbasi_company_v2") or payload.get("company") or None

    report = {
        "dry_run": not apply,
        "inventory": {"total": len(inv_in), "new": 0, "duplicates": 0, "skipped": 0, "missing_images": []},
        "inquiries": {"total": len(inq_in), "new": 0, "duplicates": 0, "skipped": 0},
        "company_conflict": False,
        "applied": False,
    }

    now = utc_now_iso()
    with transaction(db_path) as conn:
        existing_stock = {
            r["stock_id"]: r["id"]
            for r in conn.execute("SELECT id, stock_id FROM inventory").fetchall()
        }
        existing_inqs = {
            r["id"]
            for r in conn.execute("SELECT id FROM inquiries").fetchall()
        }

        for item in inv_in:
            if not isinstance(item, dict) or not item.get("stockId"):
                report["inventory"]["skipped"] += 1
                continue
            sid = str(item["stockId"]).strip()
            img = item.get("image") or "hero.jpg"
            if not img.startswith("data:") and not img.startswith("http") and not os.path.exists(os.path.join(BASE_DIR, img)):
                report["inventory"]["missing_images"].append({"stockId": sid, "image": img})
            if sid in existing_stock:
                report["inventory"]["duplicates"] += 1
                continue
            report["inventory"]["new"] += 1
            if apply:
                imgs = item.get("images") if isinstance(item.get("images"), list) and item.get("images") else [img]
                status = item.get("status") if item.get("status") in ("Available", "On Hold", "Reserved", "Sold", "New Arrival") else "Available"
                vid = item.get("id") or f"veh-{uuid.uuid4().hex[:8]}"
                conn.execute(
                    """
                    INSERT INTO inventory (
                        id, stock_id, category, make, model, year, mileage, engine,
                        transmission, fuel, drive, steering, color, doors_seats,
                        origin, status, is_published, image, images_json, description,
                        created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?)
                    """,
                    (
                        vid, sid, item.get("category") or "cars",
                        item.get("make") or "Unknown", item.get("model") or "Vehicle",
                        int(item.get("year") or 2024), item.get("mileage") or "",
                        item.get("engine") or "", item.get("transmission") or "",
                        item.get("fuel") or "", item.get("drive") or "",
                        item.get("steering") or "", item.get("color") or "",
                        item.get("doorsSeats") or "", item.get("origin") or "Japan",
                        status, img, json.dumps(imgs, ensure_ascii=False),
                        item.get("description") or "", now, now,
                    ),
                )
                existing_stock[sid] = vid

        for item in inq_in:
            if not isinstance(item, dict):
                report["inquiries"]["skipped"] += 1
                continue
            iid = item.get("id") or f"INQ-LEG-{uuid.uuid4().hex[:8].upper()}"
            if iid in existing_inqs:
                report["inquiries"]["duplicates"] += 1
                continue
            report["inquiries"]["new"] += 1
            if apply:
                email = item.get("email") or ""
                phone = item.get("phone") or ""
                ref_no = f"INQ-LEG-{uuid.uuid4().hex[:6].upper()}"
                conn.execute(
                    """
                    INSERT INTO inquiries (
                        id, ref_no, source, kind, priority, status,
                        customer_name, email, email_norm, phone, phone_norm,
                        country, port, vehicle_label, message, raw_data_json,
                        created_at, updated_at
                    ) VALUES (?, ?, 'Legacy Browser Import', ?, 'Warm', 'New', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        iid, ref_no, item.get("kind") or "gen",
                        item.get("customerName") or "Customer",
                        email, normalize_email(email),
                        phone, normalize_phone(phone),
                        item.get("country") or "", item.get("port") or "",
                        item.get("vehicle") or "General Inquiry",
                        item.get("message") or "", json.dumps(item, ensure_ascii=False),
                        item.get("date") or now, now,
                    ),
                )
                existing_inqs.add(iid)

        if comp_in and isinstance(comp_in, dict):
            cp_row = conn.execute("SELECT value FROM app_settings WHERE key = 'company_profile'").fetchone()
            if cp_row:
                current_cp = json.loads(cp_row["value"])
                if current_cp.get("bank", {}).get("accountNo") != comp_in.get("bank", {}).get("accountNo"):
                    report["company_conflict"] = True
            elif apply:
                conn.execute(
                    "INSERT INTO app_settings (key, value, updated_at) VALUES ('company_profile', ?, ?)",
                    (json.dumps(comp_in, ensure_ascii=False), now),
                )

        if apply:
            report["applied"] = True
            log_audit(
                conn,
                actor_id=actor["id"],
                actor_name=actor["name"],
                actor_role=actor["role"],
                category="Migration",
                action="Legacy Import Applied",
                summary=f"Imported {report['inventory']['new']} inventory, {report['inquiries']['new']} inquiries",
            )

    return report


def create_db_backup(db_path: str = None) -> dict:
    src = db_path or DB_PATH
    os.makedirs(BACKUP_DIR, exist_ok=True)
    ts = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    fname = f"crm_backup_{ts}.db"
    dst = os.path.join(BACKUP_DIR, fname)
    # Use sqlite backup API via connection for consistency
    import sqlite3
    s_conn = sqlite3.connect(src)
    d_conn = sqlite3.connect(dst)
    try:
        s_conn.backup(d_conn)
    finally:
        d_conn.close()
        s_conn.close()
    return {"filename": fname, "size": os.path.getsize(dst), "created_at": utc_now_iso()}


def list_db_backups() -> list:
    os.makedirs(BACKUP_DIR, exist_ok=True)
    out = []
    for f in sorted(os.listdir(BACKUP_DIR), reverse=True):
        if f.endswith(".db"):
            p = os.path.join(BACKUP_DIR, f)
            out.append({"filename": f, "size": os.path.getsize(p)})
    return out
