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
    raw_fx = str(payload.get("fx_rate") if payload.get("fx_rate") is not None else "").strip()
    if curr == "USD":
        fx = to_decimal(raw_fx) if raw_fx else Decimal("1.00")
    else:
        if not raw_fx or to_decimal(raw_fx) <= 0:
            raise ValueError(f"Explicit positive exchange rate is required for {curr} expenses (no silent default allowed).")
        fx = to_decimal(raw_fx)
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


def save_order_cost_snapshot(order_id: str, payload: dict, actor: dict, db_path: str = None) -> dict:
    """
    Authorized, audited historical acquisition-cost adjustment for an order.
    Preserves original currency, purchase amount, exchange rate, direction, date, and allocation.
    Never uses a silent fallback exchange rate.
    """
    now = utc_now_iso()
    auth_zero = 1 if payload.get("authorized_zero_cost") else 0
    currency = (payload.get("original_purchase_currency") or "JPY").strip().upper()
    direction = (payload.get("exchange_rate_direction") or ("USD_PER_USD" if currency == "USD" else "JPY_PER_USD")).strip().upper()
    fx_date = (payload.get("exchange_rate_date") or "").strip()
    allocation = (payload.get("cost_allocation") or "100%").strip()
    notes = (payload.get("notes") or "").strip()
    inv_id = (payload.get("inventory_id") or "").strip() or None
    stock_id = (payload.get("stock_id") or "").strip()
    vehicle_label = (payload.get("vehicle_label") or "").strip()

    raw_amt = str(payload.get("original_purchase_amount") if payload.get("original_purchase_amount") is not None else "").strip()
    raw_fx = str(payload.get("exchange_rate") if payload.get("exchange_rate") is not None else "").strip()
    raw_usd = str(payload.get("acquisition_cost_usd") if payload.get("acquisition_cost_usd") is not None else "").strip()

    amt_dec = to_decimal(raw_amt) if raw_amt != "" else None
    fx_dec = to_decimal(raw_fx) if raw_fx != "" else None

    if auth_zero:
        amt_str = "0.00"
        fx_str = str(fx_dec) if (fx_dec is not None and fx_dec > 0) else ""
        usd_str = "0.00"
    elif raw_usd != "" and to_decimal(raw_usd) > 0:
        usd_dec = round_usd(raw_usd)
        amt_str = str(amt_dec) if amt_dec is not None else str(usd_dec)
        fx_str = str(fx_dec) if (fx_dec is not None and fx_dec > 0) else ("1.00" if currency == "USD" else "")
        usd_str = f"{usd_dec:.2f}"
    elif amt_dec is not None and amt_dec > 0:
        if currency == "USD":
            fx_dec = fx_dec if (fx_dec is not None and fx_dec > 0) else Decimal("1.00")
            usd_str = f"{round_usd(amt_dec):.2f}"
            amt_str = f"{round_usd(amt_dec):.2f}"
            fx_str = str(fx_dec)
        else:
            if fx_dec is None or fx_dec <= 0:
                raise ValueError("Exchange rate is required for non-USD purchase amounts (no silent fallback allowed).")
            if direction == "USD_PER_UNIT":
                usd_str = f"{round_usd(amt_dec * fx_dec):.2f}"
            else:
                usd_str = f"{round_usd(amt_dec / fx_dec):.2f}"
            amt_str = str(amt_dec)
            fx_str = str(fx_dec)
    else:
        raise ValueError("Provide a positive acquisition cost, or explicitly enable Authorized Zero Cost.")

    with transaction(db_path) as conn:
        order = row_to_dict(conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone())
        if not order:
            raise ValueError("Order not found.")
        if inv_id and not stock_id:
            inv_row = row_to_dict(conn.execute("SELECT stock_id, year, make, model FROM inventory WHERE id = ?", (inv_id,)).fetchone())
            if inv_row:
                stock_id = inv_row["stock_id"]
                vehicle_label = vehicle_label or f"{inv_row['year']} {inv_row['make']} {inv_row['model']}".strip()

        existing = None
        if payload.get("id"):
            existing = row_to_dict(conn.execute("SELECT * FROM order_cost_snapshots WHERE id = ? AND order_id = ?", (payload["id"], order_id)).fetchone())
        elif inv_id:
            existing = row_to_dict(conn.execute("SELECT * FROM order_cost_snapshots WHERE order_id = ? AND inventory_id = ?", (order_id, inv_id)).fetchone())

        if existing:
            snap_id = existing["id"]
            old_usd = existing.get("acquisition_cost_usd")
            conn.execute(
                """
                UPDATE order_cost_snapshots
                SET stock_id = ?, vehicle_label = ?, original_purchase_amount = ?, original_purchase_currency = ?,
                    exchange_rate = ?, exchange_rate_date = ?, exchange_rate_direction = ?,
                    acquisition_cost_usd = ?, cost_allocation = ?, authorized_zero_cost = ?,
                    source = 'manual_adjustment', notes = ?, recorded_by = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    stock_id or existing["stock_id"], vehicle_label or existing["vehicle_label"],
                    amt_str, currency, fx_str or None, fx_date or now[:10], direction,
                    usd_str, allocation, auth_zero, notes, actor["id"], now, snap_id,
                ),
            )
            action = "Historical Cost Adjusted"
            summary = f"{order['order_no']} ({stock_id or snap_id}): USD {old_usd or 'INCOMPLETE'} -> USD {usd_str} ({currency} {amt_str} @ {fx_str or 'N/A'}, auth_zero={auth_zero})"
        else:
            snap_id = f"OCS-{uuid.uuid4().hex[:10].upper()}"
            conn.execute(
                """
                INSERT INTO order_cost_snapshots (
                    id, order_id, deal_id, inventory_id, stock_id, vehicle_label,
                    original_purchase_amount, original_purchase_currency,
                    exchange_rate, exchange_rate_date, exchange_rate_direction,
                    acquisition_cost_usd, cost_allocation, authorized_zero_cost,
                    source, notes, recorded_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'manual_adjustment', ?, ?, ?, ?)
                """,
                (
                    snap_id, order_id, order.get("deal_id"), inv_id, stock_id, vehicle_label,
                    amt_str, currency, fx_str or None, fx_date or now[:10], direction,
                    usd_str, allocation, auth_zero, notes, actor["id"], now, now,
                ),
            )
            action = "Historical Cost Snapshot Recorded"
            summary = f"{order['order_no']} ({stock_id or 'Order'}): USD {usd_str} ({currency} {amt_str} @ {fx_str or 'N/A'}, auth_zero={auth_zero})"

        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Finance",
            action=action,
            entity_type="order_cost_snapshot",
            entity_id=snap_id,
            summary=summary,
        )
        return row_to_dict(conn.execute("SELECT * FROM order_cost_snapshots WHERE id = ?", (snap_id,)).fetchone())


def _compute_order_financials(conn, order: dict, all_expenses: list) -> dict:
    """
    Compute accurate per-order/deal profitability using frozen historical cost snapshots.
    - Never silently substitutes missing acquisition cost or missing exchange rate with zero/150.00.
    - Distinguishes authorized_zero_cost from missing cost.
    - Excludes incomplete-cost orders from confirmed expected/realized profit & margin.
    - Prevents double-counting explicit Purchase expenses against snapshots/inventory cost.
    """
    oid = order["id"]
    did = order.get("deal_id")
    qid = order.get("quote_id")

    invs = rows_to_dicts(
        conn.execute("SELECT * FROM invoices WHERE order_id = ? AND status != 'Void'", (oid,)).fetchall()
    )
    ci = next((x for x in invs if x["invoice_type"] == "Commercial"), None)
    pi = next((x for x in invs if x["invoice_type"] == "Proforma"), None)
    chosen = ci or pi
    invoiced_usd = round_usd(chosen["total_usd"]) if chosen else round_usd(order["total_usd"])

    paid_row = conn.execute(
        """
        SELECT COALESCE(SUM(CAST(pa.amount_usd AS REAL)), 0) AS s
        FROM payment_allocations pa
        JOIN invoices i ON i.id = pa.invoice_id
        WHERE i.order_id = ? AND pa.status = 'Active'
        """,
        (oid,),
    ).fetchone()
    verified_paid_usd = round_usd(paid_row["s"])

    # Load frozen historical cost snapshots for this order
    snapshots = rows_to_dicts(
        conn.execute("SELECT * FROM order_cost_snapshots WHERE order_id = ? ORDER BY created_at ASC", (oid,)).fetchall()
    )
    snap_by_inv = {s["inventory_id"]: s for s in snapshots if s.get("inventory_id")}
    order_level_snaps = [s for s in snapshots if not s.get("inventory_id")]

    # Collect linked vehicles from snapshots, quote_lines, or deal_units
    inv_ids = set(snap_by_inv.keys())
    if qid:
        for ql in conn.execute("SELECT inventory_id FROM quote_lines WHERE quote_id = ? AND inventory_id IS NOT NULL", (qid,)).fetchall():
            inv_ids.add(ql["inventory_id"])
    if did:
        for du in conn.execute("SELECT inventory_id FROM deal_units WHERE deal_id = ?", (did,)).fetchall():
            inv_ids.add(du["inventory_id"])

    # Partition linked expenses into Purchase (acquisition) vs Direct operational expenses
    linked_expenses = [
        e for e in all_expenses
        if e.get("order_id") == oid
        or (did and e.get("deal_id") == did and not e.get("order_id"))
        or (e.get("inventory_id") in inv_ids and not e.get("order_id") and not e.get("deal_id"))
    ]
    purchase_exps = [e for e in linked_expenses if e.get("category") == "Purchase"]
    direct_exps = [e for e in linked_expenses if e.get("category") != "Purchase"]

    purchase_exp_by_inv = {}
    unassigned_purchase_usd = Decimal("0.00")
    for pe in purchase_exps:
        amt = round_usd(pe["amount_usd"])
        if pe.get("inventory_id"):
            purchase_exp_by_inv[pe["inventory_id"]] = purchase_exp_by_inv.get(pe["inventory_id"], Decimal("0.00")) + amt
        else:
            unassigned_purchase_usd += amt

    cogs_usd = Decimal("0.00")
    missing_cost_reasons = []
    if inv_ids:
        for iid in sorted(inv_ids):
            snap = snap_by_inv.get(iid)
            if snap:
                if snap.get("authorized_zero_cost"):
                    continue
                if snap.get("acquisition_cost_usd") is not None and str(snap.get("acquisition_cost_usd")).strip() != "":
                    cogs_usd += round_usd(snap["acquisition_cost_usd"])
                    continue
                # Snapshot exists but cost or FX rate was missing when frozen -> check explicit Purchase expense
                if iid in purchase_exp_by_inv:
                    cogs_usd += round_usd(purchase_exp_by_inv[iid])
                    continue
                if unassigned_purchase_usd > 0:
                    continue
                lbl = snap.get("stock_id") or snap.get("vehicle_label") or iid
                if snap.get("original_purchase_amount") and not snap.get("exchange_rate"):
                    missing_cost_reasons.append(f"Missing exchange rate for {lbl}")
                else:
                    missing_cost_reasons.append(f"Missing acquisition cost for {lbl}")
                continue

            # Legacy fallback when no snapshot row exists for this vehicle
            if iid in purchase_exp_by_inv:
                cogs_usd += round_usd(purchase_exp_by_inv[iid])
                continue
            inv_row = row_to_dict(conn.execute("SELECT stock_id, make, model, purchase_cost_jpy, purchase_fx_rate FROM inventory WHERE id = ?", (iid,)).fetchone())
            raw_jpy = str(inv_row.get("purchase_cost_jpy") or "").strip() if inv_row else ""
            raw_fx = str(inv_row.get("purchase_fx_rate") or "").strip() if inv_row else ""
            cost_jpy = to_decimal(raw_jpy) if raw_jpy else Decimal("0")
            fx_rate = to_decimal(raw_fx) if raw_fx else Decimal("0")
            if cost_jpy > 0 and fx_rate > 0:
                if unassigned_purchase_usd <= 0:
                    cogs_usd += round_usd(cost_jpy / fx_rate)
            elif cost_jpy > 0 and fx_rate <= 0:
                if unassigned_purchase_usd <= 0:
                    lbl = f"{inv_row['stock_id']} ({inv_row['make']} {inv_row['model']})" if inv_row else iid
                    missing_cost_reasons.append(f"Missing exchange rate for {lbl}")
            else:
                if unassigned_purchase_usd <= 0:
                    lbl = f"{inv_row['stock_id']} ({inv_row['make']} {inv_row['model']})" if inv_row else iid
                    missing_cost_reasons.append(f"Missing acquisition cost for {lbl}")
        cogs_usd += round_usd(unassigned_purchase_usd)
    elif order_level_snaps:
        for s in order_level_snaps:
            if s.get("authorized_zero_cost"):
                continue
            if s.get("acquisition_cost_usd") is not None and str(s.get("acquisition_cost_usd")).strip() != "":
                cogs_usd += round_usd(s["acquisition_cost_usd"])
            else:
                missing_cost_reasons.append(f"Incomplete cost snapshot ({s.get('stock_id') or s['id']})")
    else:
        if unassigned_purchase_usd > 0:
            cogs_usd += round_usd(unassigned_purchase_usd)
        else:
            missing_cost_reasons.append("No linked vehicle or Purchase cost recorded")

    direct_exp_usd = round_usd(sum((to_decimal(e["amount_usd"]) for e in direct_exps), Decimal("0")))
    cost_complete = len(missing_cost_reasons) == 0
    total_cost_usd = round_usd(cogs_usd + direct_exp_usd)

    is_settled = (
        order["status"] in ("Paid", "In Fulfillment", "Shipped", "Delivered")
        and not order.get("needs_review")
        and invoiced_usd > 0
        and verified_paid_usd >= invoiced_usd
    )

    if cost_complete:
        computed_profit = round_usd(invoiced_usd - total_cost_usd)
        expected_profit_usd = f"{computed_profit:.2f}" if not is_settled else "0.00"
        realized_profit_usd = f"{computed_profit:.2f}" if is_settled else "0.00"
        margin_pct = f"{round(float(computed_profit / invoiced_usd * 100), 2):.2f}" if invoiced_usd > 0 else "0.00"
    else:
        expected_profit_usd = None
        realized_profit_usd = None
        margin_pct = None

    deal_no = ""
    if did:
        d_row = conn.execute("SELECT deal_no FROM deals WHERE id = ?", (did,)).fetchone()
        if d_row:
            deal_no = d_row["deal_no"]
    cust_row = conn.execute("SELECT name FROM customers WHERE id = ?", (order["customer_id"],)).fetchone()
    cust_name = cust_row["name"] if cust_row else ""

    return {
        "order_id": oid,
        "order_no": order["order_no"],
        "deal_id": did or "",
        "deal_no": deal_no,
        "customer_id": order["customer_id"],
        "customer_name": cust_name,
        "status": order["status"],
        "invoiced_usd": f"{invoiced_usd:.2f}",
        "verified_paid_usd": f"{verified_paid_usd:.2f}",
        "cogs_usd": f"{cogs_usd:.2f}",
        "direct_expenses_usd": f"{direct_exp_usd:.2f}",
        "total_cost_usd": f"{total_cost_usd:.2f}",
        "expected_profit_usd": expected_profit_usd,
        "realized_profit_usd": realized_profit_usd,
        "margin_pct": margin_pct,
        "is_realized": is_settled and cost_complete,
        "is_settled": is_settled,
        "cost_complete": cost_complete,
        "warning": "; ".join(missing_cost_reasons),
        "cost_snapshots": snapshots,
        "created_at": order["created_at"],
        "linked_expense_ids": [e["id"] for e in linked_expenses],
    }


def get_management_financial_summary(db_path: str = None) -> dict:
    """
    Management reporting summary strictly separating:
    - All invoiced sales / verified cash / outstanding balance / known expenses
    - Expected profit (complete-cost UNSETTLED orders only)
    - Realized profit (complete-cost 100% SETTLED non-reversed orders only)
    - Incomplete-cost orders (excluded from confirmed profit & margin)
    """
    with readonly(db_path) as conn:
        quoted_row = conn.execute(
            "SELECT COALESCE(SUM(CAST(total_usd AS REAL)), 0) AS s FROM quotes WHERE status IN ('Sent', 'Accepted')"
        ).fetchone()
        quoted_revenue = round_usd(quoted_row["s"])

        orders = rows_to_dicts(conn.execute("SELECT * FROM orders WHERE status != 'Cancelled' ORDER BY created_at DESC").fetchall())
        all_expenses = rows_to_dicts(conn.execute("SELECT * FROM expenses").fetchall())

        invoiced_sales = Decimal("0.00")
        confirmed_cogs = Decimal("0.00")
        known_cogs_incomplete = Decimal("0.00")
        total_direct_exp = Decimal("0.00")

        expected_rev = Decimal("0.00")
        expected_profit = Decimal("0.00")
        realized_rev = Decimal("0.00")
        realized_profit = Decimal("0.00")
        incomplete_value = Decimal("0.00")

        linked_exp_ids = set()
        deal_breakdown = []
        incomplete_cost_deals = []

        for o in orders:
            od = _compute_order_financials(conn, o, all_expenses)
            deal_breakdown.append({k: v for k, v in od.items() if k != "linked_expense_ids"})
            linked_exp_ids.update(od["linked_expense_ids"])
            invoiced_sales += round_usd(od["invoiced_usd"])
            total_direct_exp += round_usd(od["direct_expenses_usd"])

            if od["cost_complete"]:
                confirmed_cogs += round_usd(od["cogs_usd"])
                if od["is_settled"]:
                    realized_rev += round_usd(od["invoiced_usd"])
                    realized_profit += round_usd(od["realized_profit_usd"])
                else:
                    expected_rev += round_usd(od["invoiced_usd"])
                    expected_profit += round_usd(od["expected_profit_usd"])
            else:
                known_cogs_incomplete += round_usd(od["cogs_usd"])
                incomplete_value += round_usd(od["invoiced_usd"])
                incomplete_cost_deals.append({
                    "order_id": od["order_id"],
                    "order_no": od["order_no"],
                    "deal_no": od["deal_no"],
                    "customer_name": od["customer_name"],
                    "invoiced_usd": od["invoiced_usd"],
                    "reason": od["warning"],
                })

        unlinked_non_purchase = sum(
            (to_decimal(e["amount_usd"]) for e in all_expenses if e["id"] not in linked_exp_ids and e.get("category") != "Purchase"),
            Decimal("0"),
        )
        total_direct_exp = round_usd(total_direct_exp + unlinked_non_purchase)

        cash_row = conn.execute("SELECT COALESCE(SUM(CAST(amount_usd AS REAL)), 0) AS s FROM payments WHERE status = 'Verified'").fetchone()
        cash_received = round_usd(cash_row["s"])
        outstanding = round_usd(max(Decimal("0.00"), invoiced_sales - cash_received))

        total_cost = round_usd(confirmed_cogs + total_direct_exp)
        realized_margin_pct = round(float(realized_profit / realized_rev * 100), 2) if realized_rev > 0 else 0.0
        expected_margin_pct = round(float(expected_profit / expected_rev * 100), 2) if expected_rev > 0 else 0.0

        return {
            "report_label": "Management Reporting (Unaudited)",
            "quoted_revenue_usd": f"{quoted_revenue:.2f}",
            "invoiced_sales_usd": f"{invoiced_sales:.2f}",
            "cash_received_usd": f"{cash_received:.2f}",
            "outstanding_usd": f"{outstanding:.2f}",
            "cogs_usd": f"{confirmed_cogs:.2f}",
            "known_cogs_incomplete_usd": f"{known_cogs_incomplete:.2f}",
            "direct_expenses_usd": f"{total_direct_exp:.2f}",
            "total_expenses_usd": f"{total_direct_exp:.2f}",
            "total_cost_usd": f"{total_cost:.2f}",
            "expected_revenue_usd": f"{expected_rev:.2f}",
            "expected_margin_usd": f"{expected_profit:.2f}",
            "expected_profit_usd": f"{expected_profit:.2f}",
            "expected_margin_pct": f"{expected_margin_pct:.2f}",
            "realized_revenue_usd": f"{realized_rev:.2f}",
            "realized_deal_profit_usd": f"{realized_profit:.2f}",
            "profit_margin_pct": f"{realized_margin_pct:.2f}",
            "has_incomplete_costs": len(incomplete_cost_deals) > 0,
            "incomplete_cost_count": len(incomplete_cost_deals),
            "incomplete_cost_value_usd": f"{incomplete_value:.2f}",
            "incomplete_cost_deals": incomplete_cost_deals,
            "deal_breakdown": deal_breakdown,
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
    month_prefix = now[:7]
    date_from = (filters.get("date_from") or "").strip()
    date_to = (filters.get("date_to") or "").strip()
    can_fin = user["role"] in ("owner", "manager", "finance")

    with readonly(db_path) as conn:
        total_customers = conn.execute("SELECT COUNT(*) AS c FROM customers WHERE is_archived = 0").fetchone()["c"]
        new_leads = conn.execute("SELECT COUNT(*) AS c FROM inquiries WHERE status = 'New'").fetchone()["c"]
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
        pending_payments_cnt = conn.execute("SELECT COUNT(*) AS c FROM payments WHERE status = 'Proof Uploaded'").fetchone()["c"]

        monthly_sales_row = conn.execute(
            "SELECT COALESCE(SUM(CAST(total_usd AS REAL)), 0) AS s FROM orders WHERE status != 'Cancelled' AND substr(created_at,1,7) = ?",
            (month_prefix,),
        ).fetchone()
        monthly_sales_usd = round_usd(monthly_sales_row["s"])

        # Charts (100% real DB data)
        pipeline_funnel = rows_to_dicts(
            conn.execute("SELECT stage, COUNT(*) AS count, COALESCE(SUM(CAST(expected_value_usd AS REAL)), 0) AS value_usd FROM deals WHERE is_archived = 0 GROUP BY stage").fetchall()
        )
        country_sales = rows_to_dicts(
            conn.execute(
                """
                SELECT COALESCE(NULLIF(c.country,''), 'Unspecified') AS country,
                       COUNT(o.id) AS orders_count,
                       COALESCE(SUM(CAST(o.total_usd AS REAL)), 0) AS total_usd
                FROM orders o JOIN customers c ON c.id = o.customer_id
                WHERE o.status != 'Cancelled'
                GROUP BY COALESCE(NULLIF(c.country,''), 'Unspecified')
                ORDER BY total_usd DESC LIMIT 8
                """
            ).fetchall()
        )
        inventory_distribution = rows_to_dicts(
            conn.execute("SELECT category, status, COUNT(*) AS count FROM inventory GROUP BY category, status").fetchall()
        )
        lead_conversion_trends = rows_to_dicts(
            conn.execute(
                """
                SELECT substr(created_at,1,7) AS month,
                       COUNT(*) AS total_leads,
                       SUM(CASE WHEN status = 'Converted' THEN 1 ELSE 0 END) AS converted_leads
                FROM inquiries
                GROUP BY substr(created_at,1,7)
                ORDER BY month ASC LIMIT 12
                """
            ).fetchall()
        )
        employee_performance = rows_to_dicts(
            conn.execute(
                """
                SELECT s.id, s.name, s.role,
                       (SELECT COUNT(*) FROM inquiries i WHERE i.assigned_staff_id = s.id) AS leads_count,
                       (SELECT COUNT(*) FROM deals d WHERE d.assigned_staff_id = s.id AND d.is_archived = 0) AS deals_count,
                       (SELECT COUNT(*) FROM deals d WHERE d.assigned_staff_id = s.id AND d.stage = 'Won' AND d.is_archived = 0) AS won_count
                FROM staff s WHERE s.status = 'Active'
                ORDER BY won_count DESC, deals_count DESC
                """
            ).fetchall()
        )

        # Monthly revenue & profit (from deal breakdown when authorized)
        monthly_rev_profit = []
        fin_summary = None
        if can_fin:
            fin_summary = get_management_financial_summary(db_path)
            by_month = {}
            for db_item in fin_summary.get("deal_breakdown", []):
                if date_from and db_item["created_at"][:10] < date_from:
                    continue
                if date_to and db_item["created_at"][:10] > date_to:
                    continue
                m = (db_item["created_at"] or "")[:7]
                if not m:
                    continue
                if m not in by_month:
                    by_month[m] = {
                        "month": m,
                        "invoiced_sales_usd": Decimal("0.00"),
                        "verified_cash_usd": Decimal("0.00"),
                        "outstanding_usd": Decimal("0.00"),
                        "expected_profit_usd": Decimal("0.00"),
                        "realized_profit_usd": Decimal("0.00"),
                        "incomplete_cost_count": 0,
                        "incomplete_cost_value_usd": Decimal("0.00"),
                    }
                inv_a = round_usd(db_item["invoiced_usd"])
                paid_a = round_usd(db_item["verified_paid_usd"])
                by_month[m]["invoiced_sales_usd"] += inv_a
                by_month[m]["verified_cash_usd"] += paid_a
                by_month[m]["outstanding_usd"] += max(Decimal("0.00"), inv_a - paid_a)
                if db_item["cost_complete"]:
                    if db_item["is_settled"]:
                        by_month[m]["realized_profit_usd"] += round_usd(db_item["realized_profit_usd"])
                    else:
                        by_month[m]["expected_profit_usd"] += round_usd(db_item["expected_profit_usd"])
                else:
                    by_month[m]["incomplete_cost_count"] += 1
                    by_month[m]["incomplete_cost_value_usd"] += inv_a
            monthly_rev_profit = [
                {
                    "month": k,
                    "revenue_usd": float(v["invoiced_sales_usd"]),
                    "invoiced_sales_usd": f"{v['invoiced_sales_usd']:.2f}",
                    "verified_cash_usd": f"{v['verified_cash_usd']:.2f}",
                    "outstanding_usd": f"{v['outstanding_usd']:.2f}",
                    "expected_profit_usd": f"{v['expected_profit_usd']:.2f}",
                    "realized_profit_usd": f"{v['realized_profit_usd']:.2f}",
                    "incomplete_cost_count": v["incomplete_cost_count"],
                    "incomplete_cost_value_usd": f"{v['incomplete_cost_value_usd']:.2f}",
                }
                for k, v in sorted(by_month.items())
            ]

        # Operational sections
        recent_inquiries = rows_to_dicts(
            conn.execute("SELECT id, ref_no, customer_name, vehicle_label, country, priority, status, created_at FROM inquiries ORDER BY created_at DESC LIMIT 6").fetchall()
        )
        todays_followups = rows_to_dicts(
            conn.execute(
                """
                SELECT t.id, t.title, t.due_at, t.priority, t.status, c.name AS customer_name
                FROM tasks t LEFT JOIN customers c ON c.id = t.customer_id
                WHERE t.status = 'Open' AND (? IN ('owner','manager') OR t.assigned_to = ?)
                ORDER BY t.due_at ASC LIMIT 6
                """,
                (user["role"], user["id"]),
            ).fetchall()
        )
        pending_payments_list = []
        if user["role"] in ("owner", "manager", "finance", "sales"):
            pending_payments_list = rows_to_dicts(
                conn.execute(
                    """
                    SELECT p.id, p.payment_ref, p.amount_usd, p.received_date, c.name AS customer_name
                    FROM payments p JOIN customers c ON c.id = p.customer_id
                    WHERE p.status = 'Proof Uploaded' ORDER BY p.created_at DESC LIMIT 6
                    """
                ).fetchall()
            )
        upcoming_shipments_list = rows_to_dicts(
            conn.execute(
                """
                SELECT sh.id, sh.shipment_ref, sh.vessel_name, sh.destination_port, sh.etd, sh.status, c.name AS customer_name
                FROM shipments sh JOIN customers c ON c.id = sh.customer_id
                WHERE sh.status != 'Delivered' ORDER BY sh.created_at DESC LIMIT 6
                """
            ).fetchall()
        )
        expiring_reservations = rows_to_dicts(
            conn.execute(
                """
                SELECT h.id, h.hold_type, h.expires_at, i.stock_id, i.make, i.model, c.name AS customer_name
                FROM stock_holds h
                JOIN inventory i ON i.id = h.inventory_id
                LEFT JOIN customers c ON c.id = h.customer_id
                WHERE h.status = 'Active' ORDER BY h.expires_at ASC LIMIT 6
                """
            ).fetchall()
        )
        recent_completed_deals = rows_to_dicts(
            conn.execute(
                """
                SELECT d.id, d.deal_no, d.title, d.expected_value_usd, d.won_at, c.name AS customer_name
                FROM deals d JOIN customers c ON c.id = d.customer_id
                WHERE d.stage = 'Won' AND d.is_archived = 0 ORDER BY COALESCE(d.won_at, d.updated_at) DESC LIMIT 6
                """
            ).fetchall()
        )

        res = {
            "role": user["role"],
            "kpis": {
                "total_customers": total_customers,
                "new_leads": new_leads,
                "unassigned_leads": unassigned_leads,
                "tasks_today": my_tasks_today,
                "overdue_tasks": overdue_tasks,
                "active_deals": open_deals,
                "open_deals": open_deals,
                "won_deals": won_deals,
                "conversion_rate_pct": round((won_deals / total_deals * 100), 1) if total_deals else 0.0,
                "inventory_available": inv_counts.get("Available", 0) + inv_counts.get("New Arrival", 0),
                "inventory_reserved": inv_counts.get("Reserved", 0) + inv_counts.get("On Hold", 0),
                "inventory_sold": inv_counts.get("Sold", 0),
                "monthly_sales_usd": f"{monthly_sales_usd:.2f}" if can_fin else None,
                "upcoming_shipments": upcoming_shipments,
                "pending_payment_verifications": pending_payments_cnt,
            },
            "charts": {
                "monthly_revenue_profit": monthly_rev_profit,
                "pipeline_funnel": pipeline_funnel,
                "country_sales": country_sales if can_fin else [{"country": x["country"], "orders_count": x["orders_count"]} for x in country_sales],
                "inventory_distribution": inventory_distribution,
                "lead_conversion_trends": lead_conversion_trends,
                "employee_performance": employee_performance,
            },
            "operational": {
                "recent_inquiries": recent_inquiries,
                "todays_followups": todays_followups,
                "pending_payments": pending_payments_list,
                "upcoming_shipments": upcoming_shipments_list,
                "expiring_reservations": expiring_reservations,
                "recent_completed_deals": recent_completed_deals,
            },
        }
        if fin_summary is not None:
            res["financials"] = fin_summary
        return res


def get_reports_analytics(filters: dict, user: dict, db_path: str = None) -> dict:
    """Comprehensive analytics endpoint for Reports & Analytics (respects RBAC)."""
    can_fin = user["role"] in ("owner", "manager", "finance")
    date_from = (filters.get("date_from") or "").strip()
    date_to = (filters.get("date_to") or "").strip()
    group_by = (filters.get("group_by") or "monthly").strip().lower()
    country_f = (filters.get("country") or "").strip().lower()
    staff_f = (filters.get("staff_id") or "").strip()
    cat_f = (filters.get("category") or "").strip().lower()

    def _bucket(iso_str: str) -> str:
        if not iso_str:
            return "Unknown"
        d = iso_str[:10]
        if group_by == "daily":
            return d
        if group_by == "yearly":
            return d[:4]
        if group_by == "weekly":
            return d[:7] + " W" + str((int(d[8:10]) - 1) // 7 + 1)
        return d[:7]

    with readonly(db_path) as conn:
        # Lead source performance
        inq_where = ["1=1"]
        inq_params = []
        if date_from:
            inq_where.append("substr(created_at,1,10) >= ?")
            inq_params.append(date_from)
        if date_to:
            inq_where.append("substr(created_at,1,10) <= ?")
            inq_params.append(date_to)
        if staff_f:
            inq_where.append("assigned_staff_id = ?")
            inq_params.append(staff_f)
        if country_f:
            inq_where.append("lower(country) LIKE ?")
            inq_params.append(f"%{country_f}%")
        lead_sources = rows_to_dicts(
            conn.execute(
                f"""
                SELECT source, COUNT(*) AS total,
                       SUM(CASE WHEN status='Converted' THEN 1 ELSE 0 END) AS converted
                FROM inquiries WHERE {' AND '.join(inq_where)}
                GROUP BY source ORDER BY total DESC
                """,
                inq_params,
            ).fetchall()
        )

        # Inventory aging & best-selling vehicles
        inv_where = ["1=1"]
        inv_params = []
        if cat_f:
            inv_where.append("lower(category) = ?")
            inv_params.append(cat_f)
        inventory_aging = rows_to_dicts(
            conn.execute(
                f"""
                SELECT stock_id, make, model, year, category, status,
                       CAST(julianday('now') - julianday(substr(created_at,1,10)) AS INTEGER) AS age_days,
                       sale_price_usd
                FROM inventory WHERE {' AND '.join(inv_where)}
                ORDER BY age_days DESC LIMIT 50
                """,
                inv_params,
            ).fetchall()
        )
        best_selling = rows_to_dicts(
            conn.execute(
                """
                SELECT make, model, COUNT(*) AS units_sold
                FROM inventory WHERE status = 'Sold'
                GROUP BY make, model ORDER BY units_sold DESC LIMIT 15
                """
            ).fetchall()
        )

        # Repeat customers
        repeat_customers = rows_to_dicts(
            conn.execute(
                """
                SELECT c.customer_code, c.name, c.country,
                       COUNT(o.id) AS order_count,
                       COALESCE(SUM(CAST(o.total_usd AS REAL)), 0) AS total_usd
                FROM customers c JOIN orders o ON o.customer_id = c.id
                WHERE o.status != 'Cancelled'
                GROUP BY c.id HAVING order_count >= 1
                ORDER BY order_count DESC, total_usd DESC LIMIT 20
                """
            ).fetchall()
        )
        if not can_fin:
            for rc in repeat_customers:
                rc.pop("total_usd", None)

        # Shipment performance
        shipment_perf = rows_to_dicts(
            conn.execute(
                """
                SELECT status, shipping_method, COUNT(*) AS count
                FROM shipments GROUP BY status, shipping_method
                """
            ).fetchall()
        )

        # Country-wise & Employee performance
        country_perf = rows_to_dicts(
            conn.execute(
                """
                SELECT COALESCE(NULLIF(c.country,''),'Unspecified') AS country,
                       COUNT(o.id) AS orders_count,
                       COALESCE(SUM(CAST(o.total_usd AS REAL)), 0) AS sales_usd
                FROM orders o JOIN customers c ON c.id = o.customer_id
                WHERE o.status != 'Cancelled'
                GROUP BY COALESCE(NULLIF(c.country,''),'Unspecified')
                ORDER BY sales_usd DESC
                """
            ).fetchall()
        )
        if not can_fin:
            for cp in country_perf:
                cp.pop("sales_usd", None)

        emp_perf = rows_to_dicts(
            conn.execute(
                """
                SELECT s.id, s.name, s.role,
                       (SELECT COUNT(*) FROM inquiries i WHERE i.assigned_staff_id = s.id) AS leads,
                       (SELECT COUNT(*) FROM deals d WHERE d.assigned_staff_id = s.id AND d.is_archived = 0) AS deals,
                       (SELECT COUNT(*) FROM deals d WHERE d.assigned_staff_id = s.id AND d.stage = 'Won' AND d.is_archived = 0) AS won_deals
                FROM staff s WHERE s.status = 'Active'
                """
            ).fetchall()
        )

        # Financial & time-series sales/profitability (authorized roles only)
        financials = None
        sales_series = []
        outstanding_orders = []
        if can_fin:
            financials = get_management_financial_summary(db_path)
            buckets = {}
            for bd in financials.get("deal_breakdown", []):
                d_str = (bd.get("created_at") or "")[:10]
                if date_from and d_str < date_from:
                    continue
                if date_to and d_str > date_to:
                    continue
                b = _bucket(bd.get("created_at") or "")
                if b not in buckets:
                    buckets[b] = {
                        "period": b,
                        "orders": 0,
                        "sales_usd": Decimal("0.00"),
                        "verified_cash_usd": Decimal("0.00"),
                        "outstanding_usd": Decimal("0.00"),
                        "cogs_usd": Decimal("0.00"),
                        "expected_profit_usd": Decimal("0.00"),
                        "realized_profit_usd": Decimal("0.00"),
                        "incomplete_cost_count": 0,
                        "incomplete_cost_value_usd": Decimal("0.00"),
                    }
                inv_a = round_usd(bd["invoiced_usd"])
                paid_a = round_usd(bd["verified_paid_usd"])
                bal_a = max(Decimal("0.00"), inv_a - paid_a)
                buckets[b]["orders"] += 1
                buckets[b]["sales_usd"] += inv_a
                buckets[b]["verified_cash_usd"] += paid_a
                buckets[b]["outstanding_usd"] += bal_a
                if bd["cost_complete"]:
                    buckets[b]["cogs_usd"] += round_usd(bd["cogs_usd"])
                    if bd["is_settled"]:
                        buckets[b]["realized_profit_usd"] += round_usd(bd["realized_profit_usd"])
                    else:
                        buckets[b]["expected_profit_usd"] += round_usd(bd["expected_profit_usd"])
                else:
                    buckets[b]["incomplete_cost_count"] += 1
                    buckets[b]["incomplete_cost_value_usd"] += inv_a
                if inv_a > paid_a:
                    outstanding_orders.append({
                        "order_no": bd["order_no"],
                        "customer_name": bd["customer_name"],
                        "invoiced_usd": bd["invoiced_usd"],
                        "verified_paid_usd": bd["verified_paid_usd"],
                        "balance_usd": f"{bal_a:.2f}",
                        "status": bd["status"],
                        "cost_complete": bd["cost_complete"],
                    })
            sales_series = [
                {
                    "period": k,
                    "orders": v["orders"],
                    "sales_usd": f"{v['sales_usd']:.2f}",
                    "verified_cash_usd": f"{v['verified_cash_usd']:.2f}",
                    "outstanding_usd": f"{v['outstanding_usd']:.2f}",
                    "cogs_usd": f"{v['cogs_usd']:.2f}",
                    "expected_profit_usd": f"{v['expected_profit_usd']:.2f}",
                    "realized_profit_usd": f"{v['realized_profit_usd']:.2f}",
                    "incomplete_cost_count": v["incomplete_cost_count"],
                    "incomplete_cost_value_usd": f"{v['incomplete_cost_value_usd']:.2f}",
                }
                for k, v in sorted(buckets.items())
            ]

        return {
            "can_financials": can_fin,
            "financials": financials,
            "sales_series": sales_series,
            "outstanding_orders": outstanding_orders,
            "country_performance": country_perf,
            "employee_performance": emp_perf,
            "lead_sources": lead_sources,
            "inventory_aging": inventory_aging,
            "best_selling": best_selling,
            "repeat_customers": repeat_customers,
            "shipment_performance": shipment_perf,
        }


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
