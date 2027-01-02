"""Unified inventory, transactional stock holds, and sourcing requests service."""

import html as html_lib
import json
import os
import re
import uuid
from datetime import datetime, timedelta, timezone

from .audit import log_audit
from .auth import redact_inventory_for_role
from .db import BASE_DIR, readonly, row_to_dict, rows_to_dicts, to_decimal, transaction, utc_now_iso
from .services_leads import notify_staff

INDEX_PATH = os.path.join(BASE_DIR, "index.html")


def sync_public_index_from_db(conn):
    """Sync published inventory and company profile from authoritative DB into index.html."""
    if os.environ.get("AAM_DISABLE_INDEX_SYNC") == "1":
        return
    target_path = os.environ.get("AAM_INDEX_PATH") or INDEX_PATH
    if not os.path.exists(target_path):
        return
    try:
        with open(target_path, "r", encoding="utf-8") as f:
            html = f.read()

        items = rows_to_dicts(
            conn.execute(
                "SELECT * FROM inventory WHERE is_published = 1 ORDER BY created_at DESC"
            ).fetchall()
        )
        vr_rows = []
        pool_tags = []
        for item in items:
            vr_rows.append([
                item["id"],
                item["stock_id"],
                item["make"],
                item["model"],
                int(item["year"]),
                item["mileage"],
                item["engine"],
                item["transmission"],
                item["fuel"],
                item["drive"],
                item["steering"],
                item["color"],
                item["doors_seats"],
                item["origin"],
                item["category"],
                item["status"],
                item["description"],
            ])
            img_src = item.get("image") or "hero.jpg"
            try:
                imgs = json.loads(item.get("images_json") or "[]")
                if not isinstance(imgs, list) or not imgs:
                    imgs = [img_src]
            except Exception:
                imgs = [img_src]
            if img_src and imgs[0] != img_src:
                imgs = [img_src] + [x for x in imgs if x != img_src]
            images_attr = html_lib.escape(json.dumps(imgs, ensure_ascii=False), quote=True)
            alt_attr = html_lib.escape(f"{item['make']} {item['model']}".strip(), quote=True)
            pool_tags.append(
                f'        <img data-id="{html_lib.escape(item["id"], quote=True)}" src="{html_lib.escape(img_src, quote=True)}" data-images="{images_attr}" alt="{alt_attr}" />'
            )

        vr_json = json.dumps(vr_rows, ensure_ascii=False)
        html = re.sub(
            r"var VR\s*=\s*\[[\s\S]*?\];\s*</script>",
            lambda _m: f"var VR={vr_json};\n    </script>",
            html,
            count=1,
        )
        pool_block = '<div hidden id="x-pool">\n' + "\n".join(pool_tags) + "\n      </div>"
        html = re.sub(
            r'<div\s+(?:hidden\s+id="x-pool"|id="x-pool"\s+hidden)>[\s\S]*?</div>\s*</div>',
            lambda _m: pool_block + "\n    </div>",
            html,
            count=1,
        )

        cp_row = conn.execute("SELECT value FROM app_settings WHERE key = 'company_profile'").fetchone()
        if cp_row:
            html = re.sub(
                r"var CP\s*=\s*\{[\s\S]*?\};\s*var LISTS",
                lambda _m: f"var CP={cp_row['value']};\nvar LISTS",
                html,
                count=1,
            )

        with open(target_path, "w", encoding="utf-8") as f:
            f.write(html)
    except Exception as e:
        print(f"[Sync] Warning: failed syncing index.html: {e}")


def get_public_inventory(db_path: str = None) -> list:
    with readonly(db_path) as conn:
        rows = conn.execute(
            """
            SELECT id, stock_id, category, make, model, year, mileage, engine,
                   transmission, fuel, drive, steering, color, doors_seats,
                   origin, status, image, images_json, description
            FROM inventory
            WHERE is_published = 1
            ORDER BY created_at DESC
            """
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["images"] = json.loads(d.pop("images_json") or "[]")
            except Exception:
                d["images"] = [d["image"]]
            out.append(d)
        return out


def list_inventory_crm(filters: dict, user: dict, db_path: str = None) -> list:
    where = ["1=1"]
    params = []
    if filters.get("status"):
        where.append("i.status = ?")
        params.append(filters["status"])
    if filters.get("category"):
        where.append("i.category = ?")
        params.append(filters["category"])
    if filters.get("q"):
        q = f"%{filters['q'].strip().lower()}%"
        where.append("(lower(i.stock_id) LIKE ? OR lower(i.make) LIKE ? OR lower(i.model) LIKE ? OR lower(i.chassis_no) LIKE ?)")
        params.extend([q] * 4)

    with readonly(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT i.*,
                   h.id AS active_hold_id, h.hold_type AS active_hold_type,
                   h.expires_at AS active_hold_expires_at, h.customer_id AS active_hold_customer_id,
                   c.name AS active_hold_customer_name, s.name AS active_hold_staff_name
            FROM inventory i
            LEFT JOIN stock_holds h ON h.inventory_id = i.id AND h.status = 'Active'
            LEFT JOIN customers c ON c.id = h.customer_id
            LEFT JOIN staff s ON s.id = h.staff_id
            WHERE {' AND '.join(where)}
            ORDER BY i.created_at DESC
            """,
            params,
        ).fetchall()
        res = []
        for r in rows:
            d = dict(r)
            try:
                d["images"] = json.loads(d.get("images_json") or "[]")
            except Exception:
                d["images"] = [d.get("image") or "hero.jpg"]
            res.append(redact_inventory_for_role(d, user["role"]))
        return res


def save_inventory_item(payload: dict, actor: dict, db_path: str = None) -> dict:
    stock_id = (payload.get("stock_id") or payload.get("stockId") or "").strip()
    make = (payload.get("make") or "").strip()
    model = (payload.get("model") or "").strip()
    if not stock_id or not make or not model:
        raise ValueError("Stock ID, Make, and Model are required.")

    now = utc_now_iso()
    vid = (payload.get("id") or "").strip() or f"veh-{uuid.uuid4().hex[:8]}"
    imgs = payload.get("images")
    if not isinstance(imgs, list) or not imgs:
        img = (payload.get("image") or "hero.jpg").strip()
        imgs = [img]
    else:
        img = imgs[0]

    status = payload.get("status") or "Available"
    if status not in ("Available", "On Hold", "Reserved", "Sold", "New Arrival"):
        status = "Available"

    with transaction(db_path) as conn:
        existing = conn.execute("SELECT * FROM inventory WHERE id = ?", (vid,)).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE inventory
                SET stock_id = ?, category = ?, make = ?, model = ?, year = ?,
                    chassis_no = ?, mileage = ?, engine = ?, transmission = ?,
                    fuel = ?, drive = ?, steering = ?, color = ?, doors_seats = ?,
                    grade = ?, condition_notes = ?, yard_location = ?, origin = ?,
                    status = ?, is_published = ?, image = ?, images_json = ?,
                    description = ?, purchase_cost_jpy = ?, purchase_fx_rate = ?,
                    sale_price_usd = ?, inspection_notes = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    stock_id, payload.get("category") or "cars", make, model,
                    int(payload.get("year") or 2024),
                    payload.get("chassis_no") or "", payload.get("mileage") or "",
                    payload.get("engine") or "", payload.get("transmission") or "",
                    payload.get("fuel") or "", payload.get("drive") or "",
                    payload.get("steering") or "", payload.get("color") or "",
                    payload.get("doors_seats") or payload.get("doorsSeats") or "",
                    payload.get("grade") or "", payload.get("condition_notes") or "",
                    payload.get("yard_location") or "Gunma HQ Yard",
                    payload.get("origin") or "Japan", status,
                    1 if payload.get("is_published", True) else 0,
                    img, json.dumps(imgs, ensure_ascii=False),
                    payload.get("description") or "",
                    str(to_decimal(payload.get("purchase_cost_jpy") if payload.get("purchase_cost_jpy") is not None else (existing["purchase_cost_jpy"] or "0"))),
                    (str(to_decimal(payload["purchase_fx_rate"])) if str(payload.get("purchase_fx_rate")).strip() not in ("", "None") else "") if "purchase_fx_rate" in payload else (existing["purchase_fx_rate"] or ""),
                    str(to_decimal(payload.get("sale_price_usd") or existing["sale_price_usd"] or "0.00")),
                    payload.get("inspection_notes") or "", now, vid,
                ),
            )
            action = "Inventory Updated"
        else:
            conn.execute(
                """
                INSERT INTO inventory (
                    id, stock_id, category, make, model, year, chassis_no, mileage,
                    engine, transmission, fuel, drive, steering, color, doors_seats,
                    grade, condition_notes, yard_location, origin, status, is_published,
                    image, images_json, description, purchase_cost_jpy, purchase_fx_rate,
                    sale_price_usd, inspection_notes, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    vid, stock_id, payload.get("category") or "cars", make, model,
                    int(payload.get("year") or 2024),
                    payload.get("chassis_no") or "", payload.get("mileage") or "",
                    payload.get("engine") or "", payload.get("transmission") or "",
                    payload.get("fuel") or "", payload.get("drive") or "",
                    payload.get("steering") or "", payload.get("color") or "",
                    payload.get("doors_seats") or payload.get("doorsSeats") or "",
                    payload.get("grade") or "", payload.get("condition_notes") or "",
                    payload.get("yard_location") or "Gunma HQ Yard",
                    payload.get("origin") or "Japan", status,
                    1 if payload.get("is_published", True) else 0,
                    img, json.dumps(imgs, ensure_ascii=False),
                    payload.get("description") or "",
                    str(to_decimal(payload.get("purchase_cost_jpy") or "0")),
                    str(to_decimal(payload["purchase_fx_rate"])) if str(payload.get("purchase_fx_rate") or "").strip() != "" else "",
                    str(to_decimal(payload.get("sale_price_usd") or "0.00")),
                    payload.get("inspection_notes") or "", now, now,
                ),
            )
            action = "Inventory Created"

        # Match open sourcing requests and alert assigned employee
        sourcing_matches = conn.execute(
            """
            SELECT * FROM sourcing_requests
            WHERE status IN ('Open','Sourcing')
              AND lower(make) = ? AND lower(model) LIKE ?
            """,
            (make.lower(), f"%{model.lower()}%"),
        ).fetchall()
        for sr in sourcing_matches:
            if sr["assigned_staff_id"]:
                notify_staff(
                    conn,
                    staff_id=sr["assigned_staff_id"],
                    event_key=f"sourcing_match_{sr['id']}_{vid}",
                    kind="sourcing",
                    title=f"Inventory Match for {sr['ref_no']}",
                    body=f"Stock {stock_id} ({payload.get('year')} {make} {model}) matches sourcing request.",
                    link=f"/crm/inventory?q={stock_id}",
                )

        sync_public_index_from_db(conn)
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Inventory",
            action=action,
            entity_type="inventory",
            entity_id=vid,
            summary=f"{stock_id}: {payload.get('year')} {make} {model} ({status})",
        )
        row = row_to_dict(conn.execute("SELECT * FROM inventory WHERE id = ?", (vid,)).fetchone())
        row["images"] = imgs
        return redact_inventory_for_role(row, actor["role"])


def place_stock_hold(inv_id: str, payload: dict, actor: dict, db_path: str = None) -> dict:
    """Transactionally hold or reserve an inventory unit so two staff cannot claim the same unit."""
    hold_type = payload.get("hold_type") or "On Hold"
    if hold_type not in ("On Hold", "Reserved"):
        raise ValueError("Hold type must be 'On Hold' or 'Reserved'.")
    hours = max(1, min(168, int(payload.get("hours") or 48)))
    now_dt = datetime.now(timezone.utc)
    now = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    expires_at = payload.get("expires_at") or (now_dt + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%SZ")

    with transaction(db_path) as conn:
        # Release any expired holds first
        conn.execute(
            "UPDATE stock_holds SET status = 'Expired', released_at = ?, release_reason = 'Expired before new hold' WHERE inventory_id = ? AND status = 'Active' AND expires_at IS NOT NULL AND expires_at <= ?",
            (now, inv_id, now),
        )
        inv = row_to_dict(conn.execute("SELECT * FROM inventory WHERE id = ?", (inv_id,)).fetchone())
        if not inv:
            raise ValueError("Inventory unit not found.")
        if inv["status"] == "Sold":
            raise ValueError("Unit is already Sold and cannot be held.")

        active_hold = row_to_dict(
            conn.execute("SELECT * FROM stock_holds WHERE inventory_id = ? AND status = 'Active'", (inv_id,)).fetchone()
        )
        if active_hold:
            raise ValueError(f"Unit is already {active_hold['hold_type']} by another allocation (Hold {active_hold['id']}).")

        hold_id = f"HLD-{uuid.uuid4().hex[:10].upper()}"
        conn.execute(
            """
            INSERT INTO stock_holds (
                id, inventory_id, customer_id, deal_id, staff_id,
                hold_type, status, expires_at, notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'Active', ?, ?, ?)
            """,
            (
                hold_id, inv_id, payload.get("customer_id") or None,
                payload.get("deal_id") or None, actor["id"],
                hold_type, expires_at, payload.get("notes") or "", now,
            ),
        )
        conn.execute("UPDATE inventory SET status = ?, updated_at = ? WHERE id = ?", (hold_type, now, inv_id))
        sync_public_index_from_db(conn)
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Inventory",
            action=f"Stock {hold_type}",
            entity_type="inventory",
            entity_id=inv_id,
            summary=f"{inv['stock_id']} set to {hold_type} until {expires_at}",
        )
        return row_to_dict(conn.execute("SELECT * FROM stock_holds WHERE id = ?", (hold_id,)).fetchone())


def release_stock_hold(hold_id: str, reason: str, actor: dict, db_path: str = None) -> dict:
    now = utc_now_iso()
    with transaction(db_path) as conn:
        hold = row_to_dict(conn.execute("SELECT * FROM stock_holds WHERE id = ?", (hold_id,)).fetchone())
        if not hold:
            raise ValueError("Hold record not found.")
        if hold["status"] != "Active":
            raise ValueError("Hold is not active.")
        if actor["role"] == "sales" and hold["staff_id"] != actor["id"]:
            raise PermissionError("You can only release your own holds.")

        conn.execute(
            "UPDATE stock_holds SET status = 'Released', released_at = ?, released_by = ?, release_reason = ? WHERE id = ?",
            (now, actor["id"], reason or "Manual release", hold_id),
        )
        conn.execute(
            "UPDATE inventory SET status = 'Available', updated_at = ? WHERE id = ? AND status IN ('On Hold','Reserved')",
            (now, hold["inventory_id"]),
        )
        sync_public_index_from_db(conn)
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Inventory",
            action="Stock Hold Released",
            entity_type="inventory",
            entity_id=hold["inventory_id"],
            summary=f"Released hold {hold_id}: {reason or 'Manual release'}",
        )
        return {"released": True, "hold_id": hold_id}


def list_sourcing_requests(user: dict, db_path: str = None) -> list:
    where = "1=1"
    params = []
    if user["role"] == "sales":
        where = "(sr.assigned_staff_id = ? OR sr.assigned_staff_id IS NULL)"
        params.append(user["id"])
    with readonly(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT sr.*, c.name AS customer_name, s.name AS assigned_staff_name
            FROM sourcing_requests sr
            LEFT JOIN customers c ON c.id = sr.customer_id
            LEFT JOIN staff s ON s.id = sr.assigned_staff_id
            WHERE {where}
            ORDER BY sr.created_at DESC
            """,
            params,
        ).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["candidates"] = json.loads(d.pop("candidate_vehicles_json") or "[]")
            except Exception:
                d["candidates"] = []
            out.append(d)
        return out


def save_sourcing_request(payload: dict, actor: dict, db_path: str = None) -> dict:
    make = (payload.get("make") or "").strip()
    model = (payload.get("model") or "").strip()
    if not make or not model:
        raise ValueError("Make and Model are required for sourcing requests.")
    now = utc_now_iso()
    srid = payload.get("id") or f"SRC-{uuid.uuid4().hex[:10].upper()}"
    ref_no = payload.get("ref_no") or f"AAM-SRC-{uuid.uuid4().hex[:6].upper()}"
    candidates = payload.get("candidates") or []

    with transaction(db_path) as conn:
        existing = conn.execute("SELECT * FROM sourcing_requests WHERE id = ?", (srid,)).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE sourcing_requests
                SET customer_id = ?, deal_id = ?, assigned_staff_id = ?, category = ?,
                    make = ?, model = ?, min_year = ?, max_year = ?, max_budget_usd = ?,
                    destination_port = ?, quantity = ?, specs = ?, auction_supplier_ref = ?,
                    candidate_vehicles_json = ?, customer_approved = ?, status = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    payload.get("customer_id") or existing["customer_id"],
                    payload.get("deal_id") or existing["deal_id"],
                    payload.get("assigned_staff_id") or existing["assigned_staff_id"],
                    payload.get("category") or existing["category"],
                    make, model,
                    payload.get("min_year"), payload.get("max_year"),
                    str(to_decimal(payload.get("max_budget_usd") or "0.00")),
                    payload.get("destination_port") or "",
                    int(payload.get("quantity") or 1),
                    payload.get("specs") or "",
                    payload.get("auction_supplier_ref") or "",
                    json.dumps(candidates, ensure_ascii=False),
                    1 if payload.get("customer_approved") else 0,
                    payload.get("status") or existing["status"],
                    now, srid,
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO sourcing_requests (
                    id, ref_no, customer_id, deal_id, assigned_staff_id, category,
                    make, model, min_year, max_year, max_budget_usd, destination_port,
                    quantity, specs, auction_supplier_ref, candidate_vehicles_json,
                    customer_approved, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    srid, ref_no, payload.get("customer_id") or None, payload.get("deal_id") or None,
                    payload.get("assigned_staff_id") or actor["id"], payload.get("category") or "cars",
                    make, model, payload.get("min_year"), payload.get("max_year"),
                    str(to_decimal(payload.get("max_budget_usd") or "0.00")),
                    payload.get("destination_port") or "",
                    int(payload.get("quantity") or 1),
                    payload.get("specs") or "",
                    payload.get("auction_supplier_ref") or "",
                    json.dumps(candidates, ensure_ascii=False),
                    1 if payload.get("customer_approved") else 0,
                    payload.get("status") or "Open", now, now,
                ),
            )
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Sourcing",
            action="Sourcing Request Saved",
            entity_type="sourcing",
            entity_id=srid,
            summary=f"{make} {model} (Qty {payload.get('quantity') or 1}) -> {payload.get('destination_port') or 'TBD'}",
        )
        return row_to_dict(conn.execute("SELECT * FROM sourcing_requests WHERE id = ?", (srid,)).fetchone())
