"""Customers, Deals, Tasks, Communications, and Notifications service."""

import uuid
from datetime import datetime, timedelta, timezone

from .audit import log_audit
from .db import readonly, row_to_dict, rows_to_dicts, to_decimal, transaction, utc_now_iso
from .migrate_legacy import normalize_email, normalize_phone
from .services_leads import notify_staff

DEAL_STAGES = [
    "New",
    "Contacted",
    "Requirements Confirmed",
    "Vehicle Selected",
    "Quotation Sent",
    "Negotiation",
    "PI Issued",
    "Payment Pending",
    "Won",
    "Lost",
]

COMM_TEMPLATES = [
    {
        "key": "inquiry_ack",
        "name": "Inquiry Acknowledgement",
        "channel": "WhatsApp",
        "subject": "Abbasi Auto Machinery — Export Inquiry Received",
        "body": "Hello {customer_name},\nThank you for contacting Abbasi Auto Machinery (ABBASI TRADING LLC, Gunma, Japan). We have received your inquiry for {vehicle_label} to {destination_port}. Our export desk is preparing your quotation now.",
    },
    {
        "key": "quote_follow_up",
        "name": "Quotation Follow-Up",
        "channel": "Email",
        "subject": "Proforma / Quotation Follow-Up — {vehicle_label}",
        "body": "Dear {customer_name},\nFollowing up on our quotation for {vehicle_label} ({trade_terms} {destination_port}). Please let us know if you would like us to issue the formal Proforma Invoice or reserve the unit.",
    },
    {
        "key": "pi_payment_reminder",
        "name": "Proforma Payment Instructions (100% Advance T/T)",
        "channel": "Email",
        "subject": "Proforma Invoice & Gunma Bank Wire Instructions",
        "body": "Dear {customer_name},\nPlease find attached your Proforma Invoice in USD. Kindly remit 100% Advance T/T to Gunma Bank (Oura Machi Branch No. 233, Acct 0632572, SWIFT: GUNMAJPT, Beneficiary: ABBASI TRADING LLC) plus USD 25 receiving bank fee, and reply with the TT copy.",
    },
    {
        "key": "shipping_update",
        "name": "Vessel & B/L Dispatch Update",
        "channel": "WhatsApp",
        "subject": "Shipping Update — {vehicle_label}",
        "body": "Hello {customer_name},\nYour shipment update from Abbasi Auto Machinery: {vehicle_label} is scheduled for {destination_port}. We will share B/L and courier tracking details as soon as dispatched.",
    },
]


def list_customers(filters: dict, user: dict, db_path: str = None) -> dict:
    where = ["c.is_archived = 0"]
    params = []
    if user["role"] == "sales":
        where.append("(c.assigned_staff_id = ? OR c.assigned_staff_id IS NULL)")
        params.append(user["id"])
    if filters.get("type"):
        where.append("c.customer_type = ?")
        params.append(filters["type"])
    if filters.get("country"):
        where.append("lower(c.country) LIKE ?")
        params.append(f"%{filters['country'].strip().lower()}%")
    if filters.get("q"):
        q = f"%{filters['q'].strip().lower()}%"
        where.append("(lower(c.name) LIKE ? OR lower(c.company_name) LIKE ? OR lower(c.customer_code) LIKE ? OR lower(c.email) LIKE ? OR lower(c.phone) LIKE ?)")
        params.extend([q] * 5)

    with readonly(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT c.*, s.name AS assigned_staff_name,
                   (SELECT COUNT(*) FROM deals d WHERE d.customer_id = c.id AND d.is_archived = 0) AS deal_count,
                   (SELECT COUNT(*) FROM orders o WHERE o.customer_id = c.id) AS order_count
            FROM customers c
            LEFT JOIN staff s ON s.id = c.assigned_staff_id
            WHERE {' AND '.join(where)}
            ORDER BY c.updated_at DESC
            LIMIT 200
            """,
            params,
        ).fetchall()
        return {"items": rows_to_dicts(rows)}


def create_customer(payload: dict, actor: dict, db_path: str = None) -> dict:
    name = (payload.get("name") or "").strip()
    if not name:
        raise ValueError("Customer name is required.")
    email = (payload.get("email") or "").strip()
    phone = (payload.get("phone") or "").strip()
    now = utc_now_iso()
    cid = f"CUS-{uuid.uuid4().hex[:10].upper()}"
    code = f"AAM-C-{uuid.uuid4().hex[:5].upper()}"
    ctype = payload.get("customer_type") or "Individual"
    if ctype not in ("Individual", "Dealer", "Importer", "Company"):
        ctype = "Individual"

    with transaction(db_path) as conn:
        conn.execute(
            """
            INSERT INTO customers (
                id, customer_code, name, company_name, customer_type,
                email, email_norm, phone, phone_norm, country, default_port,
                language, address, preferences, notes, assigned_staff_id,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cid, code, name, payload.get("company_name") or "", ctype,
                email, normalize_email(email), phone, normalize_phone(phone),
                payload.get("country") or "", payload.get("default_port") or "",
                payload.get("language") or "English", payload.get("address") or "",
                payload.get("preferences") or "", payload.get("notes") or "",
                payload.get("assigned_staff_id") or actor["id"], now, now,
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
            entity_id=cid,
            summary=f"Created customer {code} ({name})",
        )
        return row_to_dict(conn.execute("SELECT * FROM customers WHERE id = ?", (cid,)).fetchone())


def get_customer_profile(cid: str, user: dict, db_path: str = None) -> dict:
    with readonly(db_path) as conn:
        cust = row_to_dict(conn.execute("SELECT * FROM customers WHERE id = ?", (cid,)).fetchone())
        if not cust:
            raise ValueError("Customer not found.")
        if user["role"] == "sales" and cust.get("assigned_staff_id") not in (None, "", user["id"]):
            raise PermissionError("You do not have access to this customer.")

        contacts = rows_to_dicts(conn.execute("SELECT * FROM contacts WHERE customer_id = ? ORDER BY is_primary DESC, created_at ASC", (cid,)).fetchall())
        inquiries = rows_to_dicts(conn.execute("SELECT * FROM inquiries WHERE customer_id = ? OR matched_customer_id = ? ORDER BY created_at DESC", (cid, cid)).fetchall())
        deals = rows_to_dicts(conn.execute("SELECT d.*, s.name AS assigned_staff_name FROM deals d LEFT JOIN staff s ON s.id = d.assigned_staff_id WHERE d.customer_id = ? AND d.is_archived = 0 ORDER BY d.created_at DESC", (cid,)).fetchall())
        tasks = rows_to_dicts(conn.execute("SELECT t.*, s.name AS assigned_to_name FROM tasks t LEFT JOIN staff s ON s.id = t.assigned_to WHERE t.customer_id = ? ORDER BY t.due_at ASC", (cid,)).fetchall())
        comms = rows_to_dicts(conn.execute("SELECT m.*, s.name AS staff_name FROM communications m LEFT JOIN staff s ON s.id = m.staff_id WHERE m.customer_id = ? ORDER BY m.created_at DESC", (cid,)).fetchall())
        quotes = rows_to_dicts(conn.execute("SELECT * FROM quotes WHERE customer_id = ? ORDER BY created_at DESC", (cid,)).fetchall())
        orders = rows_to_dicts(conn.execute("SELECT * FROM orders WHERE customer_id = ? ORDER BY created_at DESC", (cid,)).fetchall())
        invoices = rows_to_dicts(conn.execute("SELECT * FROM invoices WHERE customer_id = ? ORDER BY created_at DESC", (cid,)).fetchall())
        payments = rows_to_dicts(conn.execute("SELECT * FROM payments WHERE customer_id = ? ORDER BY created_at DESC", (cid,)).fetchall())
        shipments = rows_to_dicts(conn.execute("SELECT * FROM shipments WHERE customer_id = ? ORDER BY created_at DESC", (cid,)).fetchall())
        documents = rows_to_dicts(conn.execute("SELECT id, doc_type, title, version, file_name, mime_type, file_size, is_private, verified_at, dispatched_at, created_at FROM documents WHERE customer_id = ? ORDER BY created_at DESC", (cid,)).fetchall())

        # Hide financial details from logistics role
        if user["role"] == "logistics":
            quotes = []
            payments = []
            invoices = []

        return {
            "customer": cust,
            "contacts": contacts,
            "inquiries": inquiries,
            "deals": deals,
            "tasks": tasks,
            "communications": comms,
            "quotes": quotes,
            "orders": orders,
            "invoices": invoices,
            "payments": payments,
            "shipments": shipments,
            "documents": documents,
        }


def update_customer(cid: str, payload: dict, actor: dict, db_path: str = None) -> dict:
    now = utc_now_iso()
    with transaction(db_path) as conn:
        cust = row_to_dict(conn.execute("SELECT * FROM customers WHERE id = ?", (cid,)).fetchone())
        if not cust:
            raise ValueError("Customer not found.")
        email = payload.get("email", cust["email"])
        phone = payload.get("phone", cust["phone"])
        conn.execute(
            """
            UPDATE customers
            SET name = ?, company_name = ?, customer_type = ?, email = ?, email_norm = ?,
                phone = ?, phone_norm = ?, country = ?, default_port = ?, language = ?,
                address = ?, preferences = ?, notes = ?, assigned_staff_id = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                payload.get("name", cust["name"]),
                payload.get("company_name", cust["company_name"]),
                payload.get("customer_type", cust["customer_type"]),
                email, normalize_email(email),
                phone, normalize_phone(phone),
                payload.get("country", cust["country"]),
                payload.get("default_port", cust["default_port"]),
                payload.get("language", cust["language"]),
                payload.get("address", cust["address"]),
                payload.get("preferences", cust["preferences"]),
                payload.get("notes", cust["notes"]),
                payload.get("assigned_staff_id", cust["assigned_staff_id"]),
                now, cid,
            ),
        )
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Customer",
            action="Customer Updated",
            entity_type="customer",
            entity_id=cid,
            summary=f"Updated customer {cust['customer_code']}",
        )
        return row_to_dict(conn.execute("SELECT * FROM customers WHERE id = ?", (cid,)).fetchone())


def add_contact(cid: str, payload: dict, actor: dict, db_path: str = None) -> dict:
    name = (payload.get("name") or "").strip()
    if not name:
        raise ValueError("Contact name is required.")
    ct_id = f"CNT-{uuid.uuid4().hex[:10].upper()}"
    now = utc_now_iso()
    with transaction(db_path) as conn:
        conn.execute(
            "INSERT INTO contacts (id, customer_id, name, role_title, email, phone, whatsapp, is_primary, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ct_id, cid, name, payload.get("role_title") or "", payload.get("email") or "", payload.get("phone") or "", payload.get("whatsapp") or "", 1 if payload.get("is_primary") else 0, now),
        )
        return row_to_dict(conn.execute("SELECT * FROM contacts WHERE id = ?", (ct_id,)).fetchone())


def list_deals(filters: dict, user: dict, db_path: str = None) -> dict:
    where = ["d.is_archived = 0"]
    params = []
    if user["role"] == "sales":
        where.append("(d.assigned_staff_id = ? OR d.assigned_staff_id IS NULL)")
        params.append(user["id"])
    if filters.get("stage"):
        where.append("d.stage = ?")
        params.append(filters["stage"])
    if filters.get("customer_id"):
        where.append("d.customer_id = ?")
        params.append(filters["customer_id"])
    if filters.get("assigned_to"):
        where.append("d.assigned_staff_id = ?")
        params.append(filters["assigned_to"])
    if filters.get("q"):
        q = f"%{filters['q'].strip().lower()}%"
        where.append("(lower(d.deal_no) LIKE ? OR lower(d.title) LIKE ? OR lower(c.name) LIKE ?)")
        params.extend([q] * 3)

    with readonly(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT d.*, c.name AS customer_name, c.customer_code, c.country, s.name AS assigned_staff_name
            FROM deals d
            JOIN customers c ON c.id = d.customer_id
            LEFT JOIN staff s ON s.id = d.assigned_staff_id
            WHERE {' AND '.join(where)}
            ORDER BY d.updated_at DESC
            """,
            params,
        ).fetchall()
        deals = rows_to_dicts(rows)
        for dl in deals:
            dl["units"] = rows_to_dicts(
                conn.execute(
                    """
                    SELECT du.*, i.stock_id, i.make, i.model, i.year, i.status AS inventory_status
                    FROM deal_units du JOIN inventory i ON i.id = du.inventory_id
                    WHERE du.deal_id = ?
                    """,
                    (dl["id"],),
                ).fetchall()
            )
        return {"items": deals, "stages": DEAL_STAGES}


def create_deal(payload: dict, actor: dict, db_path: str = None) -> dict:
    cid = (payload.get("customer_id") or "").strip()
    title = (payload.get("title") or "").strip()
    if not cid or not title:
        raise ValueError("Customer and deal title are required.")
    now = utc_now_iso()
    did = f"DL-{uuid.uuid4().hex[:10].upper()}"
    dno = f"AAM-DL-{uuid.uuid4().hex[:6].upper()}"
    stage = payload.get("stage") or "New"
    if stage not in DEAL_STAGES or stage == "Won":
        stage = "New"

    with transaction(db_path) as conn:
        cust = conn.execute("SELECT id FROM customers WHERE id = ?", (cid,)).fetchone()
        if not cust:
            raise ValueError("Customer not found.")
        conn.execute(
            """
            INSERT INTO deals (
                id, deal_no, title, customer_id, inquiry_id, assigned_staff_id,
                stage, expected_value_usd, trade_terms, destination_port,
                last_activity_at, next_action, next_action_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                did, dno, title, cid, payload.get("inquiry_id") or None,
                payload.get("assigned_staff_id") or actor["id"], stage,
                str(to_decimal(payload.get("expected_value_usd") or "0.00")),
                payload.get("trade_terms") or "FOB",
                payload.get("destination_port") or "",
                now, payload.get("next_action") or "", payload.get("next_action_at") or None,
                now, now,
            ),
        )
        conn.execute(
            "INSERT INTO deal_stage_history (id, deal_id, from_stage, to_stage, changed_by, note, created_at) VALUES (?, ?, '', ?, ?, 'Deal created', ?)",
            (f"DSH-{uuid.uuid4().hex[:10].upper()}", did, stage, actor["id"], now),
        )
        for inv_id in (payload.get("inventory_ids") or []):
            conn.execute(
                "INSERT OR IGNORE INTO deal_units (id, deal_id, inventory_id, unit_price_usd, created_at) VALUES (?, ?, ?, '0.00', ?)",
                (f"DU-{uuid.uuid4().hex[:10].upper()}", did, inv_id, now),
            )
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Deal",
            action="Deal Created",
            entity_type="deal",
            entity_id=did,
            summary=f"Created deal {dno}: {title}",
        )
        return row_to_dict(conn.execute("SELECT * FROM deals WHERE id = ?", (did,)).fetchone())


def transition_deal_stage(deal_id: str, new_stage: str, payload: dict, actor: dict, db_path: str = None) -> dict:
    if new_stage not in DEAL_STAGES:
        raise ValueError("Invalid deal stage.")
    now = utc_now_iso()
    with transaction(db_path) as conn:
        deal = row_to_dict(conn.execute("SELECT * FROM deals WHERE id = ?", (deal_id,)).fetchone())
        if not deal:
            raise ValueError("Deal not found.")
        old_stage = deal["stage"]

        # Enforce 100% verified settlement for Won under current payment policy
        if new_stage == "Won":
            orders = rows_to_dicts(conn.execute("SELECT * FROM orders WHERE deal_id = ? AND status != 'Cancelled'", (deal_id,)).fetchall())
            if not orders:
                raise ValueError("Cannot mark deal Won: an order and 100% verified USD T/T settlement are required.")
            for o in orders:
                invs = rows_to_dicts(conn.execute("SELECT * FROM invoices WHERE order_id = ? AND status != 'Void'", (o["id"],)).fetchall())
                paid_total = sum((to_decimal(inv["paid_usd"]) for inv in invs), to_decimal("0"))
                order_total = to_decimal(o["total_usd"])
                if order_total <= 0 or paid_total < order_total:
                    raise ValueError("Cannot mark deal Won: verified full payment has not cleared for this deal's order.")

        if new_stage == "Lost" and not (payload.get("loss_reason") or deal.get("loss_reason")):
            raise ValueError("Please provide a loss reason when closing a deal as Lost.")

        won_at = now if new_stage == "Won" else deal.get("won_at")
        lost_at = now if new_stage == "Lost" else deal.get("lost_at")
        loss_reason = payload.get("loss_reason", deal.get("loss_reason") or "")

        conn.execute(
            """
            UPDATE deals
            SET stage = ?, loss_reason = ?, won_at = ?, lost_at = ?,
                last_activity_at = ?, updated_at = ?
            WHERE id = ?
            """,
            (new_stage, loss_reason, won_at, lost_at, now, now, deal_id),
        )
        conn.execute(
            "INSERT INTO deal_stage_history (id, deal_id, from_stage, to_stage, changed_by, note, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (f"DSH-{uuid.uuid4().hex[:10].upper()}", deal_id, old_stage, new_stage, actor["id"], payload.get("note") or "", now),
        )
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Deal",
            action="Deal Stage Changed",
            entity_type="deal",
            entity_id=deal_id,
            summary=f"{deal['deal_no']}: {old_stage} -> {new_stage}",
        )
        return row_to_dict(conn.execute("SELECT * FROM deals WHERE id = ?", (deal_id,)).fetchone())


def list_tasks(filters: dict, user: dict, db_path: str = None) -> dict:
    where = ["1=1"]
    params = []
    if user["role"] == "sales":
        where.append("t.assigned_to = ?")
        params.append(user["id"])
    elif filters.get("assigned_to"):
        where.append("t.assigned_to = ?")
        params.append(filters["assigned_to"])

    if filters.get("status"):
        where.append("t.status = ?")
        params.append(filters["status"])

    now_iso = utc_now_iso()
    today_prefix = now_iso[:10]
    bucket = filters.get("bucket")
    if bucket == "today":
        where.append("t.status = 'Open' AND substr(t.due_at, 1, 10) = ?")
        params.append(today_prefix)
    elif bucket == "overdue":
        where.append("t.status = 'Open' AND t.due_at < ?")
        params.append(now_iso)
    elif bucket == "upcoming":
        where.append("t.status = 'Open' AND t.due_at >= ?")
        params.append(now_iso)

    with readonly(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT t.*, s.name AS assigned_to_name, c.name AS customer_name, d.deal_no
            FROM tasks t
            LEFT JOIN staff s ON s.id = t.assigned_to
            LEFT JOIN customers c ON c.id = t.customer_id
            LEFT JOIN deals d ON d.id = t.deal_id
            WHERE {' AND '.join(where)}
            ORDER BY t.due_at ASC
            """,
            params,
        ).fetchall()
        return {"items": rows_to_dicts(rows), "now": now_iso}


def create_task(payload: dict, actor: dict, db_path: str = None) -> dict:
    title = (payload.get("title") or "").strip()
    due_at = (payload.get("due_at") or "").strip()
    if not title or not due_at:
        raise ValueError("Task title and due date/time are required.")
    now = utc_now_iso()
    tid = f"TSK-{uuid.uuid4().hex[:10].upper()}"
    assigned_to = payload.get("assigned_to") or actor["id"]
    with transaction(db_path) as conn:
        conn.execute(
            """
            INSERT INTO tasks (
                id, title, description, customer_id, deal_id, inquiry_id,
                assigned_to, created_by, priority, status, due_at, remind_at,
                created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Open', ?, ?, ?, ?)
            """,
            (
                tid, title, payload.get("description") or "",
                payload.get("customer_id") or None, payload.get("deal_id") or None, payload.get("inquiry_id") or None,
                assigned_to, actor["id"], payload.get("priority") or "Medium",
                due_at, payload.get("remind_at") or due_at, now, now,
            ),
        )
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Task",
            action="Task Created",
            entity_type="task",
            entity_id=tid,
            summary=f"Created task '{title}' (priority={payload.get('priority') or 'Medium'}, assigned_to={assigned_to}, due={due_at[:16]})",
        )
        return row_to_dict(conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone())


def complete_task(tid: str, payload: dict, actor: dict, db_path: str = None) -> dict:
    now = utc_now_iso()
    with transaction(db_path) as conn:
        t = row_to_dict(conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone())
        if not t:
            raise ValueError("Task not found.")
        status = payload.get("status") or "Completed"
        if status not in ("Open", "Completed", "Cancelled"):
            status = "Completed"
        comp_at = now if status == "Completed" else None
        conn.execute(
            "UPDATE tasks SET status = ?, completed_at = ?, completion_notes = ?, updated_at = ? WHERE id = ?",
            (status, comp_at, payload.get("completion_notes") or "", now, tid),
        )
        action = "Task Completed" if status == "Completed" else f"Task {status}"
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Task",
            action=action,
            entity_type="task",
            entity_id=tid,
            summary=f"{t['title']}: {t['status']} -> {status}",
        )
        return row_to_dict(conn.execute("SELECT * FROM tasks WHERE id = ?", (tid,)).fetchone())


def log_communication(payload: dict, actor: dict, db_path: str = None) -> dict:
    body = (payload.get("body") or "").strip()
    channel = payload.get("channel") or "Note"
    if not body:
        raise ValueError("Communication message/note is required.")
    if channel not in ("WhatsApp", "Email", "Call", "Meeting", "Note"):
        channel = "Note"
    status = payload.get("status") or "Logged"
    if status not in ("Draft", "Opened Link", "Logged"):
        status = "Logged"
    now = utc_now_iso()
    cid = payload.get("customer_id") or None
    did = payload.get("deal_id") or None
    iid = payload.get("inquiry_id") or None
    mid = f"COM-{uuid.uuid4().hex[:10].upper()}"

    with transaction(db_path) as conn:
        conn.execute(
            """
            INSERT INTO communications (
                id, customer_id, deal_id, inquiry_id, staff_id,
                channel, direction, template_key, subject, body, status, next_action, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                mid, cid, did, iid, actor["id"], channel,
                payload.get("direction") or "Outbound",
                payload.get("template_key") or "",
                payload.get("subject") or "",
                body, status, payload.get("next_action") or "", now,
            ),
        )
        if did:
            conn.execute(
                "UPDATE deals SET last_activity_at = ?, next_action = COALESCE(NULLIF(?, ''), next_action), updated_at = ? WHERE id = ?",
                (now, payload.get("next_action") or "", now, did),
            )
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Communication",
            action=f"{channel} {status}",
            entity_type="communication",
            entity_id=mid,
            summary=f"{channel} ({status}): {body[:120]}",
        )
        return row_to_dict(conn.execute("SELECT * FROM communications WHERE id = ?", (mid,)).fetchone())


def run_due_reminders(db_path: str = None) -> dict:
    """Idempotent scheduler check for overdue tasks, expiring holds/quotes, and upcoming shipments."""
    now_dt = datetime.now(timezone.utc)
    now = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")
    soon = (now_dt + timedelta(hours=48)).strftime("%Y-%m-%dT%H:%M:%SZ")
    created = 0

    with transaction(db_path) as conn:
        # 1. Due / Overdue tasks
        due_tasks = conn.execute(
            "SELECT * FROM tasks WHERE status = 'Open' AND (due_at <= ? OR (remind_at IS NOT NULL AND remind_at <= ?))",
            (now, now),
        ).fetchall()
        for t in due_tasks:
            ev_key = f"task_due_{t['id']}_{t['due_at']}"
            exists = conn.execute("SELECT 1 FROM notifications WHERE staff_id = ? AND event_key = ?", (t["assigned_to"], ev_key)).fetchone()
            if not exists:
                is_overdue = t["due_at"] < now
                notify_staff(
                    conn,
                    staff_id=t["assigned_to"],
                    event_key=ev_key,
                    kind="overdue" if is_overdue else "task",
                    title=("Overdue Task: " if is_overdue else "Task Due: ") + t["title"],
                    body=f"Due at {t['due_at']}",
                    link="/crm/tasks",
                )
                conn.execute("UPDATE tasks SET reminder_sent_at = ? WHERE id = ?", (now, t["id"]))
                created += 1

        # 2. Expiring quotes within 48h
        exp_quotes = conn.execute(
            "SELECT * FROM quotes WHERE status = 'Sent' AND valid_until <= ? AND valid_until >= ?",
            (soon, now[:10]),
        ).fetchall()
        for q in exp_quotes:
            ev_key = f"quote_exp_{q['id']}_{q['valid_until']}"
            exists = conn.execute("SELECT 1 FROM notifications WHERE staff_id = ? AND event_key = ?", (q["created_by"], ev_key)).fetchone()
            if not exists:
                notify_staff(
                    conn,
                    staff_id=q["created_by"],
                    event_key=ev_key,
                    kind="quote",
                    title=f"Quotation Expiring: {q['quote_no']} v{q['version']}",
                    body=f"Valid until {q['valid_until']}",
                    link=f"/crm/quotes?id={q['id']}",
                )
                created += 1

        # 3. Release expired stock holds safely
        expired_holds = conn.execute(
            "SELECT * FROM stock_holds WHERE status = 'Active' AND expires_at IS NOT NULL AND expires_at <= ?",
            (now,),
        ).fetchall()
        for h in expired_holds:
            conn.execute(
                "UPDATE stock_holds SET status = 'Expired', released_at = ?, release_reason = 'Hold expired automatically' WHERE id = ?",
                (now, h["id"]),
            )
            # Only revert inventory to Available if no other active holds exist
            other = conn.execute(
                "SELECT 1 FROM stock_holds WHERE inventory_id = ? AND status = 'Active'",
                (h["inventory_id"],),
            ).fetchone()
            if not other:
                conn.execute(
                    "UPDATE inventory SET status = 'Available', updated_at = ? WHERE id = ? AND status IN ('On Hold','Reserved')",
                    (now, h["inventory_id"]),
                )
            notify_staff(
                conn,
                staff_id=h["staff_id"],
                event_key=f"hold_exp_{h['id']}",
                kind="inventory",
                title="Stock Hold Expired",
                body=f"Hold {h['id']} expired and unit was released back to Available.",
                link="/crm/inventory",
            )
            created += 1

        # 4. Upcoming shipment departures/arrivals within 48h
        ships = conn.execute(
            "SELECT * FROM shipments WHERE status NOT IN ('Delivered') AND ((etd != '' AND etd <= ? AND etd >= ?) OR (eta != '' AND eta <= ? AND eta >= ?))",
            (soon[:10], now[:10], soon[:10], now[:10]),
        ).fetchall()
        logistics_staff = conn.execute("SELECT id FROM staff WHERE status = 'Active' AND role IN ('owner','logistics')").fetchall()
        for sh in ships:
            for ls in logistics_staff:
                ev_key = f"ship_upcoming_{sh['id']}_{sh['etd']}_{sh['eta']}"
                exists = conn.execute("SELECT 1 FROM notifications WHERE staff_id = ? AND event_key = ?", (ls["id"], ev_key)).fetchone()
                if not exists:
                    notify_staff(
                        conn,
                        staff_id=ls["id"],
                        event_key=ev_key,
                        kind="shipment",
                        title=f"Upcoming Shipment: {sh['shipment_ref']}",
                        body=f"Destination {sh['destination_port']} · ETD {sh['etd'] or '—'} / ETA {sh['eta'] or '—'}",
                        link="/crm/shipments",
                    )
                    created += 1

    return {"notifications_created": created, "checked_at": now}
