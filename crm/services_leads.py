"""Lead capture, inquiry inbox, customer matching, and reviewed merge service."""

import json
import time
import uuid
from collections import defaultdict

from .audit import log_audit
from .db import readonly, row_to_dict, rows_to_dicts, transaction, utc_now_iso
from .migrate_legacy import normalize_email, normalize_phone

# Simple in-memory sliding-window rate limiter for public inquiry forms
_RATE_BUCKETS = defaultdict(list)
RATE_LIMIT_MAX = 15
RATE_LIMIT_WINDOW_SEC = 60


def check_rate_limit(ip: str) -> bool:
    now = time.time()
    bucket = [t for t in _RATE_BUCKETS[ip] if now - t < RATE_LIMIT_WINDOW_SEC]
    _RATE_BUCKETS[ip] = bucket
    if len(bucket) >= RATE_LIMIT_MAX:
        return False
    bucket.append(now)
    return True


def notify_staff(conn, *, staff_id: str, event_key: str, kind: str, title: str, body: str, link: str = ""):
    conn.execute(
        """
        INSERT OR IGNORE INTO notifications (id, staff_id, event_key, kind, title, body, link, is_read, created_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)
        """,
        (f"NTF-{uuid.uuid4().hex[:10].upper()}", staff_id, event_key, kind, title, body, link, utc_now_iso()),
    )


def find_matching_customer(conn, email_norm: str, phone_norm: str):
    if email_norm:
        c = conn.execute(
            "SELECT * FROM customers WHERE is_archived = 0 AND email_norm = ? LIMIT 1",
            (email_norm,),
        ).fetchone()
        if c:
            return row_to_dict(c)
    if phone_norm and len(phone_norm) >= 6:
        c = conn.execute(
            "SELECT * FROM customers WHERE is_archived = 0 AND phone_norm = ? LIMIT 1",
            (phone_norm,),
        ).fetchone()
        if c:
            return row_to_dict(c)
    return None


def submit_public_inquiry(payload: dict, ip: str = "", db_path: str = None) -> dict:
    if not check_rate_limit(ip or "unknown"):
        raise PermissionError("Too many requests. Please wait a minute before submitting again.")

    name = (payload.get("name") or payload.get("Name") or payload.get("customerName") or "").strip()
    email = (payload.get("email") or payload.get("Email") or "").strip()
    phone = (payload.get("phone") or payload.get("WhatsApp") or payload.get("whatsapp") or "").strip()
    country = (payload.get("country") or payload.get("Country") or "").strip()
    port = (payload.get("port") or payload.get("Port") or "").strip()
    company_name = (payload.get("company") or payload.get("Company") or "").strip()
    stock_id = (payload.get("stock_id") or payload.get("stockId") or "").strip()
    inventory_id = (payload.get("inventory_id") or "").strip()
    kind = (payload.get("kind") or "gen").strip()
    trade_terms = (payload.get("trade_terms") or payload.get("TradeTerms") or "FOB").strip()
    message = (payload.get("message") or payload.get("Message") or "").strip()
    idempotency_key = (payload.get("idempotency_key") or "").strip() or None

    try:
        desired_qty = max(1, int(payload.get("quantity") or payload.get("Quantity") or 1))
    except (ValueError, TypeError):
        desired_qty = 1

    if not name:
        raise ValueError("Full name is required.")
    if not email and not phone:
        raise ValueError("Please provide an email address or WhatsApp/phone number.")
    if email and "@" not in email:
        raise ValueError("Please provide a valid email address.")

    email_norm = normalize_email(email)
    phone_norm = normalize_phone(phone)
    now = utc_now_iso()

    with transaction(db_path) as conn:
        # 1. Idempotency check
        if idempotency_key:
            existing = conn.execute(
                "SELECT id, ref_no, status, created_at FROM inquiries WHERE idempotency_key = ?",
                (idempotency_key,),
            ).fetchone()
            if existing:
                return {
                    "success": True,
                    "duplicate_retry": True,
                    "id": existing["id"],
                    "ref_no": existing["ref_no"],
                    "status": existing["status"],
                    "created_at": existing["created_at"],
                }

        # 2. Server-side listing validation if inventory_id or stock_id provided
        veh_row = None
        if inventory_id:
            veh_row = conn.execute("SELECT id, stock_id, year, make, model FROM inventory WHERE id = ?", (inventory_id,)).fetchone()
        elif stock_id:
            veh_row = conn.execute("SELECT id, stock_id, year, make, model FROM inventory WHERE stock_id = ?", (stock_id,)).fetchone()

        if (inventory_id or stock_id) and not veh_row:
            raise ValueError("Referenced vehicle listing was not found.")

        resolved_inv_id = veh_row["id"] if veh_row else None
        resolved_stock_id = veh_row["stock_id"] if veh_row else stock_id
        vehicle_label = (
            f"{veh_row['stock_id']} · {veh_row['year']} {veh_row['make']} {veh_row['model']}"
            if veh_row
            else (payload.get("vehicle") or "General Export Inquiry")
        )

        # 3. Match existing customer by normalized email/phone (never by name alone)
        matched_cust = find_matching_customer(conn, email_norm, phone_norm)
        matched_customer_id = matched_cust["id"] if matched_cust else None

        inq_id = f"INQ-{uuid.uuid4().hex[:10].upper()}"
        ref_no = f"AAM-INQ-{uuid.uuid4().hex[:6].upper()}"

        conn.execute(
            """
            INSERT INTO inquiries (
                id, ref_no, idempotency_key, source, kind,
                customer_id, matched_customer_id, priority, status,
                customer_name, company_name, email, email_norm, phone, phone_norm,
                country, port, stock_id, inventory_id, desired_quantity, trade_terms,
                vehicle_label, message, raw_data_json, created_at, updated_at
            ) VALUES (?, ?, ?, 'Website', ?, ?, ?, 'Warm', 'New', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                inq_id, ref_no, idempotency_key, kind,
                matched_customer_id, matched_customer_id,
                name, company_name, email, email_norm, phone, phone_norm,
                country, port, resolved_stock_id, resolved_inv_id, desired_qty, trade_terms,
                vehicle_label, message, json.dumps(payload, ensure_ascii=False), now, now,
            ),
        )

        # Notify owners & managers of new unassigned lead
        staff_rows = conn.execute(
            "SELECT id FROM staff WHERE status = 'Active' AND role IN ('owner','manager')"
        ).fetchall()
        for sr in staff_rows:
            notify_staff(
                conn,
                staff_id=sr["id"],
                event_key=f"new_lead_{inq_id}",
                kind="lead",
                title=f"New Website Inquiry {ref_no}",
                body=f"{name} ({country or 'International'}) inquired about {vehicle_label}",
                link=f"/crm/leads?id={inq_id}",
            )

        log_audit(
            conn,
            actor_name=name,
            actor_role="public",
            category="Lead",
            action="Public Inquiry Submitted",
            entity_type="inquiry",
            entity_id=inq_id,
            summary=f"{ref_no} for {vehicle_label} ({country})",
            ip_address=ip,
        )

        return {
            "success": True,
            "duplicate_retry": False,
            "id": inq_id,
            "ref_no": ref_no,
            "status": "New",
            "created_at": now,
        }


def list_leads(filters: dict, user: dict, db_path: str = None) -> dict:
    where = ["1=1"]
    params = []

    # Sales sees assigned + unassigned leads; owner/manager sees all
    if user["role"] == "sales":
        where.append("(i.assigned_staff_id = ? OR i.assigned_staff_id IS NULL OR i.assigned_staff_id = '')")
        params.append(user["id"])

    if filters.get("status"):
        where.append("i.status = ?")
        params.append(filters["status"])
    if filters.get("priority"):
        where.append("i.priority = ?")
        params.append(filters["priority"])
    if filters.get("unassigned") == "1":
        where.append("(i.assigned_staff_id IS NULL OR i.assigned_staff_id = '')")
    if filters.get("assigned_to"):
        where.append("i.assigned_staff_id = ?")
        params.append(filters["assigned_to"])
    if filters.get("source"):
        where.append("i.source = ?")
        params.append(filters["source"])
    if filters.get("q"):
        q = f"%{filters['q'].strip().lower()}%"
        where.append("(lower(i.ref_no) LIKE ? OR lower(i.customer_name) LIKE ? OR lower(i.email) LIKE ? OR lower(i.phone) LIKE ? OR lower(i.country) LIKE ? OR lower(i.stock_id) LIKE ? OR lower(i.vehicle_label) LIKE ?)")
        params.extend([q] * 7)

    page = max(1, int(filters.get("page") or 1))
    per_page = min(100, max(1, int(filters.get("per_page") or 25)))
    offset = (page - 1) * per_page

    where_sql = " AND ".join(where)
    with readonly(db_path) as conn:
        total = conn.execute(f"SELECT COUNT(*) AS c FROM inquiries i WHERE {where_sql}", params).fetchone()["c"]
        rows = conn.execute(
            f"""
            SELECT i.*, s.name AS assigned_staff_name,
                   c.name AS customer_record_name, c.customer_code,
                   c.email AS matched_customer_email, c.phone AS matched_customer_phone
            FROM inquiries i
            LEFT JOIN staff s ON s.id = i.assigned_staff_id
            LEFT JOIN customers c ON c.id = COALESCE(i.customer_id, i.matched_customer_id)
            WHERE {where_sql}
            ORDER BY i.created_at DESC
            LIMIT ? OFFSET ?
            """,
            params + [per_page, offset],
        ).fetchall()
        return {"items": rows_to_dicts(rows), "total": total, "page": page, "per_page": per_page}


def create_manual_lead(payload: dict, actor: dict, db_path: str = None) -> dict:
    name = (payload.get("customer_name") or "").strip()
    if not name:
        raise ValueError("Customer name is required.")
    email = (payload.get("email") or "").strip()
    phone = (payload.get("phone") or "").strip()
    email_norm = normalize_email(email)
    phone_norm = normalize_phone(phone)
    now = utc_now_iso()

    with transaction(db_path) as conn:
        matched = find_matching_customer(conn, email_norm, phone_norm)
        inq_id = f"INQ-{uuid.uuid4().hex[:10].upper()}"
        ref_no = f"AAM-INQ-{uuid.uuid4().hex[:6].upper()}"
        assigned = payload.get("assigned_staff_id") or actor["id"]
        stock_id = (payload.get("stock_id") or "").strip()
        inv_id = None
        if stock_id:
            vr = conn.execute("SELECT id FROM inventory WHERE stock_id = ?", (stock_id,)).fetchone()
            if vr:
                inv_id = vr["id"]

        conn.execute(
            """
            INSERT INTO inquiries (
                id, ref_no, source, kind, customer_id, matched_customer_id,
                assigned_staff_id, priority, status, customer_name, company_name,
                email, email_norm, phone, phone_norm, country, port,
                stock_id, inventory_id, desired_quantity, trade_terms,
                vehicle_label, message, next_action, next_action_at,
                created_at, updated_at
            ) VALUES (?, ?, ?, 'manual', ?, ?, ?, ?, 'New', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                inq_id, ref_no, payload.get("source") or "Phone Call",
                matched["id"] if matched else None, matched["id"] if matched else None,
                assigned, payload.get("priority") or "Warm",
                name, payload.get("company_name") or "",
                email, email_norm, phone, phone_norm,
                payload.get("country") or "", payload.get("port") or "",
                stock_id, inv_id, int(payload.get("desired_quantity") or 1),
                payload.get("trade_terms") or "FOB",
                payload.get("vehicle_label") or stock_id or "Manual Lead",
                payload.get("message") or "",
                payload.get("next_action") or "",
                payload.get("next_action_at") or None,
                now, now,
            ),
        )
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Lead",
            action="Manual Lead Created",
            entity_type="inquiry",
            entity_id=inq_id,
            summary=f"Created {ref_no} ({payload.get('source') or 'Phone Call'}) for {name}",
        )
        return row_to_dict(conn.execute("SELECT * FROM inquiries WHERE id = ?", (inq_id,)).fetchone())


def update_lead(inq_id: str, payload: dict, actor: dict, db_path: str = None) -> dict:
    now = utc_now_iso()
    with transaction(db_path) as conn:
        lead = row_to_dict(conn.execute("SELECT * FROM inquiries WHERE id = ?", (inq_id,)).fetchone())
        if not lead:
            raise ValueError("Lead not found.")

        assigned = payload.get("assigned_staff_id", lead["assigned_staff_id"])
        status = payload.get("status", lead["status"])
        priority = payload.get("priority", lead["priority"])
        next_action = payload.get("next_action", lead["next_action"])
        next_action_at = payload.get("next_action_at", lead["next_action_at"])

        conn.execute(
            """
            UPDATE inquiries
            SET assigned_staff_id = ?, status = ?, priority = ?,
                next_action = ?, next_action_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (assigned, status, priority, next_action, next_action_at, now, inq_id),
        )

        if assigned and assigned != lead["assigned_staff_id"]:
            notify_staff(
                conn,
                staff_id=assigned,
                event_key=f"lead_assign_{inq_id}_{assigned}",
                kind="lead",
                title=f"Lead Assigned: {lead['ref_no']}",
                body=f"{lead['customer_name']} ({lead['vehicle_label']}) assigned to you.",
                link=f"/crm/leads?id={inq_id}",
            )

        action = "Lead Assigned" if (assigned and assigned != lead["assigned_staff_id"]) else "Lead Updated"
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Lead",
            action=action,
            entity_type="inquiry",
            entity_id=inq_id,
            summary=f"{lead['ref_no']} -> status={status}, priority={priority}, assigned={assigned or 'unassigned'}",
        )
        return row_to_dict(conn.execute("SELECT * FROM inquiries WHERE id = ?", (inq_id,)).fetchone())


def convert_lead_to_customer_and_deal(inq_id: str, payload: dict, actor: dict, db_path: str = None) -> dict:
    now = utc_now_iso()
    with transaction(db_path) as conn:
        lead = row_to_dict(conn.execute("SELECT * FROM inquiries WHERE id = ?", (inq_id,)).fetchone())
        if not lead:
            raise ValueError("Lead not found.")
        if lead.get("status") == "Converted":
            raise ValueError("Lead has already been converted to a deal.")
        existing_deal = row_to_dict(conn.execute("SELECT id, deal_no FROM deals WHERE inquiry_id = ? AND is_archived = 0", (inq_id,)).fetchone())
        if existing_deal:
            raise ValueError(f"Lead is already linked to deal {existing_deal['deal_no']}.")

        create_new = bool(payload.get("create_new_customer"))
        if create_new:
            customer_id = None
        else:
            customer_id = (payload.get("customer_id") or "").strip() or lead.get("customer_id") or lead.get("matched_customer_id")

        if customer_id:
            cust_row = row_to_dict(conn.execute("SELECT id, customer_code, name FROM customers WHERE id = ? AND is_archived = 0", (customer_id,)).fetchone())
            if not cust_row:
                raise ValueError("Selected customer was not found.")
            code = cust_row["customer_code"]
            customer_name = cust_row["name"]
        else:
            # Create new customer
            customer_id = f"CUS-{uuid.uuid4().hex[:10].upper()}"
            code = f"AAM-C-{uuid.uuid4().hex[:5].upper()}"
            customer_name = lead["customer_name"]
            conn.execute(
                """
                INSERT INTO customers (
                    id, customer_code, name, company_name, customer_type,
                    email, email_norm, phone, phone_norm, country, default_port,
                    assigned_staff_id, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    customer_id, code, customer_name, lead["company_name"] or "",
                    payload.get("customer_type") or ("Company" if lead["company_name"] else "Individual"),
                    lead["email"], lead["email_norm"], lead["phone"], lead["phone_norm"],
                    lead["country"], lead["port"],
                    lead["assigned_staff_id"] or actor["id"], now, now,
                ),
            )
            log_audit(
                conn,
                actor_id=actor["id"],
                actor_name=actor["name"],
                actor_role=actor["role"],
                category="Customer",
                action="Customer Created",
                entity_type="customer",
                entity_id=customer_id,
                summary=f"Created customer {code} ({customer_name}) from lead {lead['ref_no']}",
            )

        # Create deal
        deal_id = f"DL-{uuid.uuid4().hex[:10].upper()}"
        deal_no = f"AAM-DL-{uuid.uuid4().hex[:6].upper()}"
        title = payload.get("deal_title") or f"{lead['customer_name']} — {lead['vehicle_label']}"
        assigned = lead["assigned_staff_id"] or actor["id"]
        conn.execute(
            """
            INSERT INTO deals (
                id, deal_no, title, customer_id, inquiry_id, assigned_staff_id,
                stage, expected_value_usd, trade_terms, destination_port,
                last_activity_at, next_action, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'Contacted', ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                deal_id, deal_no, title, customer_id, inq_id, assigned,
                payload.get("expected_value_usd") or "0.00",
                lead["trade_terms"] or "FOB",
                lead["port"] or "",
                now, lead["next_action"] or "Confirm requirements and send quote", now, now,
            ),
        )
        conn.execute(
            "INSERT INTO deal_stage_history (id, deal_id, from_stage, to_stage, changed_by, note, created_at) VALUES (?, ?, '', 'Contacted', ?, 'Converted from inquiry', ?)",
            (f"DSH-{uuid.uuid4().hex[:10].upper()}", deal_id, actor["id"], now),
        )
        if lead.get("inventory_id"):
            conn.execute(
                "INSERT OR IGNORE INTO deal_units (id, deal_id, inventory_id, unit_price_usd, created_at) VALUES (?, ?, ?, '0.00', ?)",
                (f"DU-{uuid.uuid4().hex[:10].upper()}", deal_id, lead["inventory_id"], now),
            )

        conn.execute(
            "UPDATE inquiries SET customer_id = ?, status = 'Converted', updated_at = ? WHERE id = ?",
            (customer_id, now, inq_id),
        )
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Lead",
            action="Lead Converted to Deal",
            entity_type="deal",
            entity_id=deal_id,
            summary=f"Converted {lead['ref_no']} -> Customer {customer_id} ({code}), Deal {deal_no}",
        )
        return {
            "customer_id": customer_id,
            "customer_code": code,
            "customer_name": customer_name,
            "deal_id": deal_id,
            "deal_no": deal_no,
        }


def merge_customers(source_id: str, target_id: str, actor: dict, db_path: str = None) -> dict:
    """Reviewed merge of duplicate customer records (never automatic by name alone)."""
    if source_id == target_id:
        raise ValueError("Source and target customer cannot be the same.")
    now = utc_now_iso()
    with transaction(db_path) as conn:
        src = row_to_dict(conn.execute("SELECT * FROM customers WHERE id = ?", (source_id,)).fetchone())
        tgt = row_to_dict(conn.execute("SELECT * FROM customers WHERE id = ?", (target_id,)).fetchone())
        if not src or not tgt:
            raise ValueError("Customer not found.")

        for tbl in ("contacts", "inquiries", "deals", "tasks", "communications", "sourcing_requests", "quotes", "orders", "invoices", "payments", "shipments", "documents"):
            conn.execute(f"UPDATE {tbl} SET customer_id = ? WHERE customer_id = ?", (target_id, source_id))
        conn.execute("UPDATE inquiries SET matched_customer_id = ? WHERE matched_customer_id = ?", (target_id, source_id))
        conn.execute("UPDATE customers SET is_archived = 1, notes = ?, updated_at = ? WHERE id = ?", (f"[Merged into {tgt['customer_code']}] " + (src.get("notes") or ""), now, source_id))
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Customer",
            action="Customer Merged",
            entity_type="customer",
            entity_id=target_id,
            summary=f"Merged {src['customer_code']} into {tgt['customer_code']}",
        )
        return {"merged_into": target_id}
