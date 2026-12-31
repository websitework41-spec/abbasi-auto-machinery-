"""Payments, Expenses, Management Profit Reporting, Shipments, Private Documents, and Dashboards."""

import base64
import csv
import io
import os
import uuid
from decimal import Decimal

from .audit import log_audit
from .db import PRIVATE_FILES_DIR, readonly, round_usd, row_to_dict, rows_to_dicts, to_decimal, transaction, utc_now_iso
from .services_inventory import sync_public_index_from_db
from .services_leads import notify_staff

ALLOWED_DOC_EXTS = {".pdf", ".jpg", ".jpeg", ".png", ".webp", ".csv", ".txt", ".doc", ".docx", ".xls", ".xlsx"}
MAX_DOC_BYTES = 10 * 1024 * 1024  # 10 MB

SHIPMENT_STAGES = [
    "Inspection",
    "Transport to Port",
    "Booking",
    "Loading",
    "Departure",
    "In Transit",
    "Arrival",
    "Delivered",
]


def csv_safe_cell(val) -> str:
    s = "" if val is None else str(val)
    if s and s[0] in ("=", "+", "-", "@", "\t", "\r"):
        return "'" + s
    return s


def save_private_document(payload: dict, actor: dict, db_path: str = None) -> dict:
    file_name = os.path.basename((payload.get("file_name") or "").strip())
    if not file_name:
        raise ValueError("File name is required.")
    ext = os.path.splitext(file_name)[1].lower()
    if ext not in ALLOWED_DOC_EXTS:
        raise ValueError(f"Unsupported file type: {ext}")

    b64 = payload.get("data") or ""
    if "," in b64:
        b64 = b64.split(",", 1)[1]
    try:
        raw = base64.b64decode(b64, validate=True)
    except Exception:
        raise ValueError("Invalid base64 file content.")

    if len(raw) == 0 or len(raw) > MAX_DOC_BYTES:
        raise ValueError("File size must be between 1 byte and 10 MB.")

    os.makedirs(PRIVATE_FILES_DIR, exist_ok=True)
    stored_name = f"{uuid.uuid4().hex}{ext}"
    stored_path = os.path.join(PRIVATE_FILES_DIR, stored_name)
    with open(stored_path, "wb") as f:
        f.write(raw)

    doc_type = payload.get("doc_type") or "Other"
    valid_types = ("Auction Sheet", "Inspection Report", "Proforma Invoice", "Commercial Invoice", "Payment Proof", "Export Certificate", "Original B/L", "Photos", "Courier Receipt", "Other")
    if doc_type not in valid_types:
        doc_type = "Other"

    doc_id = f"DOC-{uuid.uuid4().hex[:10].upper()}"
    now = utc_now_iso()
    with transaction(db_path) as conn:
        conn.execute(
            """
            INSERT INTO documents (
                id, doc_type, title, version, customer_id, deal_id, order_id,
                shipment_id, inventory_id, payment_id, file_name, stored_path,
                mime_type, file_size, is_private, uploaded_by, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)
            """,
            (
                doc_id, doc_type, (payload.get("title") or file_name).strip(),
                int(payload.get("version") or 1),
                payload.get("customer_id") or None, payload.get("deal_id") or None,
                payload.get("order_id") or None, payload.get("shipment_id") or None,
                payload.get("inventory_id") or None, payload.get("payment_id") or None,
                file_name, stored_name, payload.get("mime_type") or "application/octet-stream",
                len(raw), actor["id"], now,
            ),
        )
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Document",
            action="Private Document Uploaded",
            entity_type="document",
            entity_id=doc_id,
            summary=f"Uploaded {doc_type}: {file_name} ({len(raw)} bytes)",
        )
        return row_to_dict(conn.execute("SELECT id, doc_type, title, version, file_name, mime_type, file_size, created_at FROM documents WHERE id = ?", (doc_id,)).fetchone())


def get_private_document_file(doc_id: str, user: dict, db_path: str = None) -> tuple:
    with readonly(db_path) as conn:
        doc = row_to_dict(conn.execute("SELECT * FROM documents WHERE id = ?", (doc_id,)).fetchone())
        if not doc:
            raise ValueError("Document not found.")
        if user["role"] == "logistics" and doc["doc_type"] == "Payment Proof":
            raise PermissionError("Logistics role cannot access payment proof files.")
        full_path = os.path.join(PRIVATE_FILES_DIR, os.path.basename(doc["stored_path"]))
        if not os.path.exists(full_path):
            raise ValueError("Document file missing from private storage.")
        with open(full_path, "rb") as f:
            data = f.read()
        return doc, data


def list_payments(user: dict, db_path: str = None) -> list:
    where = "1=1"
    params = []
    if user["role"] == "sales":
        where = "p.recorded_by = ?"
        params.append(user["id"])
    with readonly(db_path) as conn:
        return rows_to_dicts(
            conn.execute(
                f"""
                SELECT p.*, c.name AS customer_name, o.order_no, i.invoice_no,
                       s1.name AS recorded_by_name, s2.name AS verified_by_name
                FROM payments p
                JOIN customers c ON c.id = p.customer_id
                LEFT JOIN orders o ON o.id = p.order_id
                LEFT JOIN invoices i ON i.id = p.invoice_id
                LEFT JOIN staff s1 ON s1.id = p.recorded_by
                LEFT JOIN staff s2 ON s2.id = p.verified_by
                WHERE {where}
                ORDER BY p.created_at DESC
                """,
                params,
            ).fetchall()
        )


def record_payment_proof(payload: dict, actor: dict, db_path: str = None) -> dict:
    """Record a payment with 'Proof Uploaded' status. Does NOT mark funds as verified."""
    invoice_id = (payload.get("invoice_id") or "").strip()
    amount = round_usd(payload.get("amount_usd") or "0")
    if not invoice_id or amount <= 0:
        raise ValueError("Invoice ID and positive USD amount are required.")
    now = utc_now_iso()
    pid = f"PAY-{uuid.uuid4().hex[:10].upper()}"
    pref = (payload.get("payment_ref") or f"TT-{uuid.uuid4().hex[:8].upper()}").strip()

    with transaction(db_path) as conn:
        inv = row_to_dict(conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone())
        if not inv:
            raise ValueError("Invoice not found.")
        conn.execute(
            """
            INSERT INTO payments (
                id, payment_ref, customer_id, order_id, invoice_id, amount_usd,
                currency, received_date, method, proof_file_id, status,
                recorded_by, notes, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, 'USD', ?, ?, ?, 'Proof Uploaded', ?, ?, ?)
            """,
            (
                pid, pref, inv["customer_id"], inv["order_id"], invoice_id,
                f"{amount:.2f}", payload.get("received_date") or now[:10],
                payload.get("method") or "T/T Wire", payload.get("proof_file_id") or None,
                actor["id"], payload.get("notes") or "", now,
            ),
        )
        # Notify finance & owner
        fin_staff = conn.execute("SELECT id FROM staff WHERE status = 'Active' AND role IN ('owner','finance')").fetchall()
        for fs in fin_staff:
            notify_staff(
                conn,
                staff_id=fs["id"],
                event_key=f"pay_proof_{pid}",
                kind="payment",
                title=f"Payment Proof Uploaded: {pref}",
                body=f"USD {amount:.2f} for {inv['invoice_no']} awaiting Finance verification.",
                link="/crm/finance",
            )
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Payment",
            action="Payment Proof Uploaded",
            entity_type="payment",
            entity_id=pid,
            summary=f"{pref}: USD {amount:.2f} uploaded for {inv['invoice_no']} (unverified)",
        )
        return row_to_dict(conn.execute("SELECT * FROM payments WHERE id = ?", (pid,)).fetchone())


def _recalculate_invoice_and_order(conn, invoice_id: str, now: str, actor: dict):
    inv = row_to_dict(conn.execute("SELECT * FROM invoices WHERE id = ?", (invoice_id,)).fetchone())
    if not inv:
        return
    alloc_sum = conn.execute(
        "SELECT COALESCE(SUM(CAST(amount_usd AS REAL)), 0) AS s FROM payment_allocations WHERE invoice_id = ? AND status = 'Active'",
        (invoice_id,),
    ).fetchone()["s"]
    paid = round_usd(alloc_sum)
    total = round_usd(inv["total_usd"])
    if paid <= 0:
        inv_status = "Issued"
    elif paid < total:
        inv_status = "Partially Paid"
    else:
        inv_status = "Paid"

    conn.execute("UPDATE invoices SET paid_usd = ?, status = ?, updated_at = ? WHERE id = ?", (f"{paid:.2f}", inv_status, now, invoice_id))

    if inv.get("order_id"):
        order = row_to_dict(conn.execute("SELECT * FROM orders WHERE id = ?", (inv["order_id"],)).fetchone())
        if order:
            if inv_status == "Paid":
                conn.execute(
                    "UPDATE orders SET status = CASE WHEN status = 'Pending Payment' THEN 'Paid' ELSE status END, confirmed_at = COALESCE(confirmed_at, ?), updated_at = ? WHERE id = ?",
                    (now, now, order["id"]),
                )
                # Mark linked units Sold and convert active holds
                lines = rows_to_dicts(conn.execute("SELECT inventory_id FROM invoice_lines WHERE invoice_id = ? AND inventory_id IS NOT NULL", (invoice_id,)).fetchall())
                for ln in lines:
                    conn.execute("UPDATE inventory SET status = 'Sold', updated_at = ? WHERE id = ?", (now, ln["inventory_id"]))
                    conn.execute("UPDATE stock_holds SET status = 'Converted', released_at = ?, release_reason = 'Full payment verified' WHERE inventory_id = ? AND status = 'Active'", (now, ln["inventory_id"]))
                if lines:
                    sync_public_index_from_db(conn)
                if order.get("deal_id"):
                    conn.execute("UPDATE deals SET stage = 'Won', won_at = COALESCE(won_at, ?), last_activity_at = ?, updated_at = ? WHERE id = ?", (now, now, now, order["deal_id"]))
            elif paid > 0 and order["status"] == "Pending Payment":
                if order.get("deal_id"):
                    conn.execute("UPDATE deals SET stage = 'Payment Pending', last_activity_at = ?, updated_at = ? WHERE id = ? AND stage NOT IN ('Won','Lost')", (now, now, order["deal_id"]))


def verify_payment(payment_id: str, actor: dict, db_path: str = None) -> dict:
    """Only Finance or Owner may verify cleared funds and allocate to invoice."""
    now = utc_now_iso()
    with transaction(db_path) as conn:
        pay = row_to_dict(conn.execute("SELECT * FROM payments WHERE id = ?", (payment_id,)).fetchone())
        if not pay:
            raise ValueError("Payment not found.")
        if pay["status"] == "Verified":
            raise ValueError("Payment is already verified (duplicate allocation prevented).")
        if pay["status"] == "Reversed":
            raise ValueError("Reversed payments cannot be verified.")

        existing_alloc = conn.execute(
            "SELECT 1 FROM payment_allocations WHERE payment_id = ? AND status = 'Active'",
            (payment_id,),
        ).fetchone()
        if existing_alloc:
            raise ValueError("Payment already has an active allocation.")

        conn.execute(
            "UPDATE payments SET status = 'Verified', verified_by = ?, verified_at = ? WHERE id = ?",
            (actor["id"], now, payment_id),
        )
        conn.execute(
            "INSERT INTO payment_allocations (id, payment_id, invoice_id, order_id, amount_usd, status, created_at) VALUES (?, ?, ?, ?, ?, 'Active', ?)",
            (f"PAL-{uuid.uuid4().hex[:10].upper()}", payment_id, pay["invoice_id"], pay["order_id"], pay["amount_usd"], now),
        )
        _recalculate_invoice_and_order(conn, pay["invoice_id"], now, actor)

        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Payment",
            action="Payment Verified",
            entity_type="payment",
            entity_id=payment_id,
            summary=f"Verified {pay['payment_ref']} (USD {pay['amount_usd']})",
        )
        return row_to_dict(conn.execute("SELECT * FROM payments WHERE id = ?", (payment_id,)).fetchone())


def reverse_payment(payment_id: str, reason: str, actor: dict, db_path: str = None) -> dict:
    if not (reason or "").strip():
        raise ValueError("Reversal reason is required.")
    now = utc_now_iso()
    with transaction(db_path) as conn:
        pay = row_to_dict(conn.execute("SELECT * FROM payments WHERE id = ?", (payment_id,)).fetchone())
        if not pay:
            raise ValueError("Payment not found.")
        if pay["status"] == "Reversed":
            raise ValueError("Payment is already reversed.")

        conn.execute(
            "UPDATE payments SET status = 'Reversed', reversed_by = ?, reversed_at = ?, reversal_reason = ? WHERE id = ?",
            (actor["id"], now, reason.strip(), payment_id),
        )
        conn.execute(
            "UPDATE payment_allocations SET status = 'Reversed', reversed_at = ? WHERE payment_id = ? AND status = 'Active'",
            (now, payment_id),
        )
        if pay.get("invoice_id"):
            _recalculate_invoice_and_order(conn, pay["invoice_id"], now, actor)
        if pay.get("order_id"):
            conn.execute(
                "UPDATE orders SET status = 'Review Required', needs_review = 1, review_reason = ?, updated_at = ? WHERE id = ?",
                (f"Payment {pay['payment_ref']} reversed: {reason.strip()}", now, pay["order_id"]),
            )

        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Payment",
            action="Payment Reversed",
            entity_type="payment",
            entity_id=payment_id,
            summary=f"Reversed {pay['payment_ref']} (USD {pay['amount_usd']}): {reason.strip()}",
            status="Warning",
        )
        return row_to_dict(conn.execute("SELECT * FROM payments WHERE id = ?", (payment_id,)).fetchone())


def record_expense(payload: dict, actor: dict, db_path: str = None) -> dict:
    desc = (payload.get("description") or "").strip()
    cat = payload.get("category") or "Other"
    if not desc:
        raise ValueError("Expense description is required.")
    orig_amt = to_decimal(payload.get("amount_original") or "0")
    curr = (payload.get("currency_original") or "JPY").upper()
    fx = to_decimal(payload.get("fx_rate") or "150.00")
    if orig_amt <= 0:
        raise ValueError("Expense amount must be positive.")
    amt_usd = round_usd(orig_amt if curr == "USD" else (orig_amt / fx))
    now = utc_now_iso()
    eid = f"EXP-{uuid.uuid4().hex[:10].upper()}"

    with transaction(db_path) as conn:
        conn.execute(
            """
            INSERT INTO expenses (
                id, deal_id, order_id, inventory_id, category, description,
                amount_original, currency_original, fx_rate, amount_usd,
                recorded_by, expense_date, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                eid, payload.get("deal_id") or None, payload.get("order_id") or None,
                payload.get("inventory_id") or None, cat, desc,
                str(orig_amt), curr, str(fx), f"{amt_usd:.2f}",
                actor["id"], payload.get("expense_date") or now[:10], now,
            ),
        )
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Expense",
            action="Expense Recorded",
            entity_type="expense",
            entity_id=eid,
            summary=f"{cat}: {desc} ({curr} {orig_amt} = USD {amt_usd:.2f})",
        )
        return row_to_dict(conn.execute("SELECT * FROM expenses WHERE id = ?", (eid,)).fetchone())


def get_management_financial_summary(db_path: str = None) -> dict:
    """
    Management reporting summary.
    Never double-counts Proforma + Commercial Invoice on the same order:
    uses one authoritative invoice per order (Commercial if issued, else Proforma).
    """
    with readonly(db_path) as conn:
        orders = rows_to_dicts(conn.execute("SELECT * FROM orders WHERE status != 'Cancelled'").fetchall())
        invoiced_sales = Decimal("0.00")
        for o in orders:
            invs = rows_to_dicts(conn.execute("SELECT * FROM invoices WHERE order_id = ? AND status != 'Void'", (o["id"],)).fetchall())
            ci = next((x for x in invs if x["invoice_type"] == "Commercial"), None)
            pi = next((x for x in invs if x["invoice_type"] == "Proforma"), None)
            chosen = ci or pi
            if chosen:
                invoiced_sales += round_usd(chosen["total_usd"])

        cash_row = conn.execute("SELECT COALESCE(SUM(CAST(amount_usd AS REAL)), 0) AS s FROM payments WHERE status = 'Verified'").fetchone()
        cash_received = round_usd(cash_row["s"])
        outstanding = round_usd(max(Decimal("0.00"), invoiced_sales - cash_received))

        exp_row = conn.execute("SELECT COALESCE(SUM(CAST(amount_usd AS REAL)), 0) AS s FROM expenses").fetchone()
        total_expenses = round_usd(exp_row["s"])

        # Realized profit = cash received on Paid/Shipped/Delivered orders minus expenses on those orders
        paid_order_ids = [o["id"] for o in orders if o["status"] in ("Paid", "In Fulfillment", "Shipped", "Delivered")]
        realized_rev = Decimal("0.00")
        realized_exp = Decimal("0.00")
        for oid in paid_order_ids:
            o = next(x for x in orders if x["id"] == oid)
            realized_rev += round_usd(o["total_usd"])
            e_row = conn.execute("SELECT COALESCE(SUM(CAST(amount_usd AS REAL)), 0) AS s FROM expenses WHERE order_id = ?", (oid,)).fetchone()
            realized_exp += round_usd(e_row["s"])

        realized_profit = round_usd(realized_rev - realized_exp)
        expected_margin = round_usd(invoiced_sales - total_expenses)

        return {
            "report_label": "Management Reporting (Unaudited)",
            "invoiced_sales_usd": f"{invoiced_sales:.2f}",
            "cash_received_usd": f"{cash_received:.2f}",
            "outstanding_usd": f"{outstanding:.2f}",
            "total_expenses_usd": f"{total_expenses:.2f}",
            "expected_margin_usd": f"{expected_margin:.2f}",
            "realized_deal_profit_usd": f"{realized_profit:.2f}",
        }


def _check_order_fully_settled(conn, order_id: str):
    order = row_to_dict(conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone())
    if not order:
        raise ValueError("Order not found.")
    if order["status"] == "Review Required" or order.get("needs_review"):
        raise ValueError("Order is flagged for review (e.g. payment reversal) and cannot be shipped.")
    paid_row = conn.execute(
        """
        SELECT COALESCE(SUM(CAST(pa.amount_usd AS REAL)), 0) AS s
        FROM payment_allocations pa
        JOIN invoices i ON i.id = pa.invoice_id
        WHERE i.order_id = ? AND pa.status = 'Active'
        """,
        (order_id,),
    ).fetchone()
    paid = round_usd(paid_row["s"])
    total = round_usd(order["total_usd"])
    if total <= 0 or paid < total:
        raise ValueError(f"Shipment blocked: 100% cleared payment required (Verified USD {paid:.2f} / USD {total:.2f}).")
    return order


def create_shipment(payload: dict, actor: dict, db_path: str = None) -> dict:
    order_id = (payload.get("order_id") or "").strip()
    if not order_id:
        raise ValueError("Order ID is required.")
    now = utc_now_iso()
    sid = f"SHP-{uuid.uuid4().hex[:10].upper()}"
    sref = f"AAM-SHP-{uuid.uuid4().hex[:6].upper()}"

    with transaction(db_path) as conn:
        order = _check_order_fully_settled(conn, order_id)
        cust = row_to_dict(conn.execute("SELECT name FROM customers WHERE id = ?", (order["customer_id"],)).fetchone())
        conn.execute(
            """
            INSERT INTO shipments (
                id, shipment_ref, order_id, customer_id, consignee_name,
                loading_port, destination_port, shipping_method, carrier,
                vessel_name, voyage_no, booking_ref, container_no, bl_no,
                etd, eta, status, notes, updated_by, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'Inspection', ?, ?, ?, ?)
            """,
            (
                sid, sref, order_id, order["customer_id"],
                payload.get("consignee_name") or (cust["name"] if cust else "Consignee"),
                payload.get("loading_port") or order["loading_port"],
                payload.get("destination_port") or order["destination_port"],
                payload.get("shipping_method") or order["shipping_method"],
                payload.get("carrier") or "", payload.get("vessel_name") or "",
                payload.get("voyage_no") or "", payload.get("booking_ref") or "",
                payload.get("container_no") or "", payload.get("bl_no") or "",
                payload.get("etd") or "", payload.get("eta") or "",
                payload.get("notes") or "", actor["id"], now, now,
            ),
        )
        conn.execute("UPDATE orders SET status = 'In Fulfillment', updated_at = ? WHERE id = ?", (now, order_id))
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Logistics",
            action="Shipment Created",
            entity_type="shipment",
            entity_id=sid,
            summary=f"Created shipment {sref} for Order {order['order_no']}",
        )
        return row_to_dict(conn.execute("SELECT * FROM shipments WHERE id = ?", (sid,)).fetchone())


def update_shipment(sid: str, payload: dict, actor: dict, db_path: str = None) -> dict:
    now = utc_now_iso()
    with transaction(db_path) as conn:
        sh = row_to_dict(conn.execute("SELECT * FROM shipments WHERE id = ?", (sid,)).fetchone())
        if not sh:
            raise ValueError("Shipment not found.")
        _check_order_fully_settled(conn, sh["order_id"])

        new_status = payload.get("status") or sh["status"]
        if new_status not in SHIPMENT_STAGES:
            raise ValueError("Invalid shipment status.")

        conn.execute(
            """
            UPDATE shipments
            SET carrier = ?, vessel_name = ?, voyage_no = ?, booking_ref = ?,
                container_no = ?, bl_no = ?, etd = ?, atd = ?, eta = ?, ata = ?,
                status = ?, dhl_tracking = ?, notes = ?, updated_by = ?, updated_at = ?
            WHERE id = ?
            """,
            (
                payload.get("carrier", sh["carrier"]),
                payload.get("vessel_name", sh["vessel_name"]),
                payload.get("voyage_no", sh["voyage_no"]),
                payload.get("booking_ref", sh["booking_ref"]),
                payload.get("container_no", sh["container_no"]),
                payload.get("bl_no", sh["bl_no"]),
                payload.get("etd", sh["etd"]),
                payload.get("atd", sh["atd"]),
                payload.get("eta", sh["eta"]),
                payload.get("ata", sh["ata"]),
                new_status,
                payload.get("dhl_tracking", sh["dhl_tracking"]),
                payload.get("notes", sh["notes"]),
                actor["id"], now, sid,
            ),
        )
        if new_status in ("Departure", "In Transit", "Arrival"):
            conn.execute("UPDATE orders SET status = 'Shipped', updated_at = ? WHERE id = ?", (now, sh["order_id"]))
        elif new_status == "Delivered":
            conn.execute("UPDATE orders SET status = 'Delivered', updated_at = ? WHERE id = ?", (now, sh["order_id"]))

        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Logistics",
            action="Shipment Updated",
            entity_type="shipment",
            entity_id=sid,
            summary=f"{sh['shipment_ref']} -> {new_status} (DHL: {payload.get('dhl_tracking', sh['dhl_tracking']) or '—'})",
        )
        return row_to_dict(conn.execute("SELECT * FROM shipments WHERE id = ?", (sid,)).fetchone())


def release_original_bl(sid: str, dhl_tracking: str, actor: dict, db_path: str = None) -> dict:
    now = utc_now_iso()
    with transaction(db_path) as conn:
        sh = row_to_dict(conn.execute("SELECT * FROM shipments WHERE id = ?", (sid,)).fetchone())
        if not sh:
            raise ValueError("Shipment not found.")
        _check_order_fully_settled(conn, sh["order_id"])
        conn.execute(
            "UPDATE shipments SET bl_released_at = ?, bl_released_by = ?, dhl_tracking = COALESCE(NULLIF(?, ''), dhl_tracking), updated_at = ? WHERE id = ?",
            (now, actor["id"], (dhl_tracking or "").strip(), now, sid),
        )
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Logistics",
            action="Original B/L Released",
            entity_type="shipment",
            entity_id=sid,
            summary=f"Released Original B/L for {sh['shipment_ref']} (DHL: {dhl_tracking or sh['dhl_tracking'] or '—'})",
        )
        return row_to_dict(conn.execute("SELECT * FROM shipments WHERE id = ?", (sid,)).fetchone())


def list_shipments(db_path: str = None) -> list:
    with readonly(db_path) as conn:
        return rows_to_dicts(
            conn.execute(
                """
                SELECT sh.*, o.order_no, o.status AS order_status, c.name AS customer_name
                FROM shipments sh
                JOIN orders o ON o.id = sh.order_id
                JOIN customers c ON c.id = sh.customer_id
                ORDER BY sh.created_at DESC
                """
            ).fetchall()
        )


def get_dashboard_data(user: dict, filters: dict, db_path: str = None) -> dict:
    now = utc_now_iso()
    today = now[:10]
    with readonly(db_path) as conn:
        unassigned_leads = conn.execute("SELECT COUNT(*) AS c FROM inquiries WHERE (assigned_staff_id IS NULL OR assigned_staff_id = '') AND status = 'New'").fetchone()["c"]
        my_tasks_today = conn.execute("SELECT COUNT(*) AS c FROM tasks WHERE status = 'Open' AND substr(due_at,1,10) = ? AND (? IN ('owner','manager') OR assigned_to = ?)", (today, user["role"], user["id"])).fetchone()["c"]
        overdue_tasks = conn.execute("SELECT COUNT(*) AS c FROM tasks WHERE status = 'Open' AND due_at < ? AND (? IN ('owner','manager') OR assigned_to = ?)", (now, user["role"], user["id"])).fetchone()["c"]
        open_deals = conn.execute("SELECT COUNT(*) AS c FROM deals WHERE is_archived = 0 AND stage NOT IN ('Won','Lost')").fetchone()["c"]
        won_deals = conn.execute("SELECT COUNT(*) AS c FROM deals WHERE is_archived = 0 AND stage = 'Won'").fetchone()["c"]
        total_deals = conn.execute("SELECT COUNT(*) AS c FROM deals WHERE is_archived = 0").fetchone()["c"]
        inv_counts = {
            r["status"]: r["c"]
            for r in conn.execute("SELECT status, COUNT(*) AS c FROM inventory GROUP BY status").fetchall()
        }
        upcoming_shipments = conn.execute("SELECT COUNT(*) AS c FROM shipments WHERE status NOT IN ('Delivered')").fetchone()["c"]
        pending_payments = conn.execute("SELECT COUNT(*) AS c FROM payments WHERE status = 'Proof Uploaded'").fetchone()["c"]

        res = {
            "role": user["role"],
            "kpis": {
                "unassigned_leads": unassigned_leads,
                "tasks_today": my_tasks_today,
                "overdue_tasks": overdue_tasks,
                "open_deals": open_deals,
                "won_deals": won_deals,
                "conversion_rate_pct": round((won_deals / total_deals * 100), 1) if total_deals else 0.0,
                "inventory_available": inv_counts.get("Available", 0) + inv_counts.get("New Arrival", 0),
                "inventory_reserved": inv_counts.get("Reserved", 0) + inv_counts.get("On Hold", 0),
                "inventory_sold": inv_counts.get("Sold", 0),
                "upcoming_shipments": upcoming_shipments,
                "pending_payment_verifications": pending_payments,
            },
        }
        if user["role"] in ("owner", "manager", "finance"):
            res["financials"] = get_management_financial_summary(db_path)
        return res


def export_csv_bytes(kind: str, user: dict, db_path: str = None) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    with readonly(db_path) as conn:
        if kind == "leads":
            rows = conn.execute("SELECT ref_no, source, status, priority, customer_name, email, phone, country, port, stock_id, created_at FROM inquiries ORDER BY created_at DESC").fetchall()
            writer.writerow(["Ref No", "Source", "Status", "Priority", "Customer", "Email", "Phone", "Country", "Port", "Stock ID", "Created At"])
            for r in rows:
                writer.writerow([csv_safe_cell(x) for x in tuple(r)])
        elif kind == "orders":
            rows = conn.execute("SELECT o.order_no, c.name, o.trade_terms, o.loading_port, o.destination_port, o.shipping_method, o.total_usd, o.status, o.created_at FROM orders o JOIN customers c ON c.id = o.customer_id ORDER BY o.created_at DESC").fetchall()
            writer.writerow(["Order No", "Customer", "Trade Terms", "Loading Port", "Destination Port", "Method", "Total USD", "Status", "Created At"])
            for r in rows:
                writer.writerow([csv_safe_cell(x) for x in tuple(r)])
        elif kind == "audit":
            rows = conn.execute("SELECT created_at, actor_name, actor_role, category, action, entity_id, summary, status FROM audit_events ORDER BY created_at DESC").fetchall()
            writer.writerow(["Timestamp", "Actor", "Role", "Category", "Action", "Entity ID", "Summary", "Status"])
            for r in rows:
                writer.writerow([csv_safe_cell(x) for x in tuple(r)])
        else:
            raise ValueError("Unsupported export kind.")
    return buf.getvalue().encode("utf-8")
