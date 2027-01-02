"""Ports, Freight Rates, Quotations, Orders, and Proforma/Commercial Invoicing service."""

import html as html_lib
import json
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from .audit import log_audit
from .auth import redact_quote_for_role
from .db import money_str, readonly, round_usd, row_to_dict, rows_to_dicts, to_decimal, transaction, utc_now_iso


def _get_company_snapshot(conn) -> tuple:
    row = conn.execute("SELECT value FROM app_settings WHERE key = 'company_profile'").fetchone()
    cp = json.loads(row["value"]) if row else {}
    bank = cp.get("bank", {})
    terms = cp.get("terms", [])
    return cp, bank, terms


def list_ports(db_path: str = None) -> list:
    with readonly(db_path) as conn:
        return rows_to_dicts(conn.execute("SELECT * FROM ports WHERE is_active = 1 ORDER BY port_role, name").fetchall())


def list_freight_rates(db_path: str = None) -> list:
    with readonly(db_path) as conn:
        return rows_to_dicts(conn.execute("SELECT * FROM freight_rates ORDER BY destination_port, shipping_method").fetchall())


def save_freight_rate(payload: dict, actor: dict, db_path: str = None) -> dict:
    origin = (payload.get("origin_port") or "Yokohama, Japan").strip()
    dest = (payload.get("destination_port") or "").strip()
    method = payload.get("shipping_method") or "RORO"
    cat = payload.get("vehicle_category") or "cars"
    rate = round_usd(payload.get("rate_usd") or "0")
    v_from = (payload.get("valid_from") or utc_now_iso()[:10]).strip()
    v_until = (payload.get("valid_until") or (datetime.now(timezone.utc) + timedelta(days=30)).strftime("%Y-%m-%d")).strip()
    if not dest or rate <= 0:
        raise ValueError("Destination port and positive freight rate (USD) are required.")
    if method not in ("RORO", "Container"):
        raise ValueError("Shipping method must be RORO or Container.")
    now = utc_now_iso()
    fid = payload.get("id") or f"FRT-{uuid.uuid4().hex[:8].upper()}"

    with transaction(db_path) as conn:
        conn.execute(
            """
            INSERT INTO freight_rates (id, origin_port, destination_port, shipping_method, vehicle_category, rate_usd, valid_from, valid_until, notes, updated_by, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(origin_port, destination_port, shipping_method, vehicle_category) DO UPDATE SET
                rate_usd = excluded.rate_usd,
                valid_from = excluded.valid_from,
                valid_until = excluded.valid_until,
                notes = excluded.notes,
                updated_by = excluded.updated_by,
                updated_at = excluded.updated_at
            """,
            (fid, origin, dest, method, cat, f"{rate:.2f}", v_from, v_until, payload.get("notes") or "", actor["id"], now),
        )
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Freight",
            action="Freight Rate Saved",
            entity_type="freight_rate",
            entity_id=fid,
            summary=f"{origin} -> {dest} ({method}/{cat}): USD {rate:.2f} valid {v_from}..{v_until}",
        )
        return row_to_dict(
            conn.execute(
                "SELECT * FROM freight_rates WHERE origin_port = ? AND destination_port = ? AND shipping_method = ? AND vehicle_category = ?",
                (origin, dest, method, cat),
            ).fetchone()
        )


def lookup_freight_rate(origin_port: str, destination_port: str, shipping_method: str, vehicle_category: str = "cars", db_path: str = None) -> dict:
    today = utc_now_iso()[:10]
    with readonly(db_path) as conn:
        row = conn.execute(
            """
            SELECT * FROM freight_rates
            WHERE lower(origin_port) = ? AND lower(destination_port) = ?
              AND shipping_method = ? AND vehicle_category = ?
              AND valid_from <= ? AND valid_until >= ?
            LIMIT 1
            """,
            (origin_port.strip().lower(), destination_port.strip().lower(), shipping_method, vehicle_category, today, today),
        ).fetchone()
        if not row:
            return {"found": False, "needs_review": True, "message": "No active freight rate found for this route/date. Manual review required."}
        return {"found": True, "needs_review": False, "rate": dict(row)}


def compute_quote_totals(lines_in: list, trade_terms: str) -> tuple:
    """Compute subtotal, discount, and total using exact Decimal arithmetic and trade term rules."""
    if trade_terms not in ("FOB", "C&F", "CIF"):
        raise ValueError("Trade terms must be FOB, C&F, or CIF.")

    subtotal = Decimal("0.00")
    discount = Decimal("0.00")
    freight_sum = Decimal("0.00")
    insurance_sum = Decimal("0.00")
    normalized_lines = []

    for idx, ln in enumerate(lines_in):
        ltype = ln.get("line_type") or "Other"
        if ltype not in ("Vehicle", "Inland Transport", "Inspection", "Export Docs", "Freight", "Insurance", "Other", "Discount"):
            raise ValueError(f"Unsupported line type: {ltype}")
        qty = max(1, int(ln.get("quantity") or 1))
        unit_price = round_usd(ln.get("unit_price_usd") or "0")
        line_total = round_usd(unit_price * qty)
        cost_jpy = str(to_decimal(ln.get("cost_jpy") or "0"))

        if ltype == "Discount":
            discount += abs(line_total)
            line_total = -abs(line_total)
        else:
            subtotal += line_total
            if ltype == "Freight":
                freight_sum += line_total
            elif ltype == "Insurance":
                insurance_sum += line_total

        normalized_lines.append({
            "inventory_id": ln.get("inventory_id") or None,
            "line_type": ltype,
            "description": (ln.get("description") or ltype).strip(),
            "quantity": qty,
            "unit_price_usd": f"{unit_price:.2f}",
            "total_usd": f"{line_total:.2f}",
            "cost_jpy": cost_jpy,
            "sort_order": idx,
        })

    if trade_terms == "FOB" and (freight_sum > 0 or insurance_sum > 0):
        raise ValueError("FOB quotes must not include ocean Freight or Insurance charges.")
    if trade_terms == "C&F" and insurance_sum > 0:
        raise ValueError("C&F quotes must not include Insurance (use CIF for freight + insurance).")
    if trade_terms in ("C&F", "CIF") and freight_sum <= 0:
        raise ValueError(f"{trade_terms} quotes require an explicit Freight amount (> 0). Never assume free freight.")
    if trade_terms == "CIF" and insurance_sum <= 0:
        raise ValueError("CIF quotes require an explicit Insurance amount (> 0).")

    total = round_usd(subtotal - discount)
    if total < 0:
        raise ValueError("Total quote amount cannot be negative.")
    return subtotal, discount, total, normalized_lines


def create_or_revise_quote(payload: dict, actor: dict, db_path: str = None) -> dict:
    customer_id = (payload.get("customer_id") or "").strip()
    if not customer_id:
        raise ValueError("Customer is required.")
    trade_terms = (payload.get("trade_terms") or "FOB").strip()
    lines_in = payload.get("lines") or []
    if not lines_in:
        raise ValueError("At least one line item is required.")

    subtotal, discount, total, norm_lines = compute_quote_totals(lines_in, trade_terms)
    now = utc_now_iso()
    qid = f"QTE-{uuid.uuid4().hex[:10].upper()}"
    parent_id = payload.get("parent_quote_id") or None
    raw_fx = str(payload.get("fx_rate_jpy_per_usd") if payload.get("fx_rate_jpy_per_usd") is not None else "").strip()
    if raw_fx:
        fx_rate = to_decimal(raw_fx)
        if fx_rate <= 0:
            raise ValueError("Quotation exchange rate must be positive.")
    else:
        fx_rate = Decimal("0")
    fx_date = (payload.get("fx_date") or now[:10]).strip()
    fx_source = (payload.get("fx_source") or "Manual").strip()
    valid_until = (payload.get("valid_until") or (datetime.now(timezone.utc) + timedelta(days=7)).strftime("%Y-%m-%d")).strip()
    dest_port = (payload.get("destination_port") or "").strip()
    if not dest_port and trade_terms != "FOB":
        raise ValueError("Destination port is required for C&F and CIF quotations.")

    with transaction(db_path) as conn:
        cust = row_to_dict(conn.execute("SELECT * FROM customers WHERE id = ?", (customer_id,)).fetchone())
        if not cust:
            raise ValueError("Customer not found.")

        cp, bank, terms = _get_company_snapshot(conn)
        if parent_id:
            parent = row_to_dict(conn.execute("SELECT * FROM quotes WHERE id = ?", (parent_id,)).fetchone())
            if not parent:
                raise ValueError("Parent quotation not found.")
            quote_no = parent["quote_no"]
            max_v = conn.execute("SELECT MAX(version) AS mv FROM quotes WHERE quote_no = ?", (quote_no,)).fetchone()["mv"] or 1
            version = int(max_v) + 1
            conn.execute("UPDATE quotes SET status = 'Superseded', updated_at = ? WHERE quote_no = ? AND status IN ('Draft','Sent')", (now, quote_no))
        else:
            quote_no = f"AAM-QT-{uuid.uuid4().hex[:6].upper()}"
            version = 1

        status = payload.get("status") or "Draft"
        if status not in ("Draft", "Sent"):
            status = "Draft"
        issued_at = now if status == "Sent" else None

        conn.execute(
            """
            INSERT INTO quotes (
                id, quote_no, version, parent_quote_id, deal_id, customer_id, created_by,
                trade_terms, currency, fx_rate_jpy_per_usd, fx_date, fx_source,
                loading_port, destination_port, shipping_method, valid_until,
                subtotal_usd, discount_usd, total_usd, status, notes,
                company_snapshot_json, bank_snapshot_json, customer_snapshot_json, terms_snapshot_json,
                issued_at, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'USD', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                qid, quote_no, version, parent_id, payload.get("deal_id") or None, customer_id, actor["id"],
                trade_terms, f"{fx_rate:.4f}", fx_date, fx_source,
                payload.get("loading_port") or "Yokohama, Japan", dest_port or "TBD",
                payload.get("shipping_method") or "RORO", valid_until,
                f"{subtotal:.2f}", f"{discount:.2f}", f"{total:.2f}", status, payload.get("notes") or "",
                json.dumps(cp, ensure_ascii=False), json.dumps(bank, ensure_ascii=False),
                json.dumps({"id": cust["id"], "name": cust["name"], "company_name": cust["company_name"], "email": cust["email"], "phone": cust["phone"], "country": cust["country"], "address": cust["address"]}, ensure_ascii=False),
                json.dumps(terms, ensure_ascii=False),
                issued_at, now, now,
            ),
        )

        for ln in norm_lines:
            conn.execute(
                """
                INSERT INTO quote_lines (id, quote_id, inventory_id, line_type, description, quantity, unit_price_usd, total_usd, cost_jpy, sort_order)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"QLN-{uuid.uuid4().hex[:10].upper()}", qid, ln["inventory_id"],
                    ln["line_type"], ln["description"], ln["quantity"],
                    ln["unit_price_usd"], ln["total_usd"], ln["cost_jpy"], ln["sort_order"],
                ),
            )

        if payload.get("deal_id") and status == "Sent":
            conn.execute(
                "UPDATE deals SET stage = 'Quotation Sent', expected_value_usd = ?, last_activity_at = ?, updated_at = ? WHERE id = ? AND stage IN ('New','Contacted','Requirements Confirmed','Vehicle Selected')",
                (f"{total:.2f}", now, now, payload["deal_id"]),
            )

        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Quote",
            action="Quotation Created" if version == 1 else "Quotation Revised",
            entity_type="quote",
            entity_id=qid,
            summary=f"{quote_no} v{version} ({trade_terms}) Total USD {total:.2f}",
        )
        return get_quote(qid, actor, db_path=db_path, _conn=conn)


def get_quote(qid: str, user: dict, db_path: str = None, _conn=None) -> dict:
    def _fetch(conn):
        q = row_to_dict(
            conn.execute(
                """
                SELECT q.*, c.name AS customer_name, c.customer_code, s.name AS created_by_name
                FROM quotes q
                JOIN customers c ON c.id = q.customer_id
                LEFT JOIN staff s ON s.id = q.created_by
                WHERE q.id = ?
                """,
                (qid,),
            ).fetchone()
        )
        if not q:
            raise ValueError("Quotation not found.")
        q["lines"] = rows_to_dicts(conn.execute("SELECT * FROM quote_lines WHERE quote_id = ? ORDER BY sort_order ASC", (qid,)).fetchall())
        return redact_quote_for_role(q, user["role"])

    if _conn is not None:
        return _fetch(_conn)
    with readonly(db_path) as conn:
        return _fetch(conn)


def list_quotes(user: dict, db_path: str = None) -> list:
    where = "1=1"
    params = []
    if user["role"] == "sales":
        where = "q.created_by = ?"
        params.append(user["id"])
    with readonly(db_path) as conn:
        rows = conn.execute(
            f"""
            SELECT q.*, c.name AS customer_name, c.customer_code, s.name AS created_by_name
            FROM quotes q
            JOIN customers c ON c.id = q.customer_id
            LEFT JOIN staff s ON s.id = q.created_by
            WHERE {where}
            ORDER BY q.created_at DESC
            """,
            params,
        ).fetchall()
        return rows_to_dicts(rows)


def convert_quote_to_order_and_pi(qid: str, actor: dict, db_path: str = None) -> dict:
    """Convert a quotation into an Order + frozen Proforma Invoice without retyping."""
    now = utc_now_iso()
    with transaction(db_path) as conn:
        q = row_to_dict(conn.execute("SELECT * FROM quotes WHERE id = ?", (qid,)).fetchone())
        if not q:
            raise ValueError("Quotation not found.")
        if q["status"] == "Superseded":
            raise ValueError("Cannot convert a superseded quotation version.")

        lines = rows_to_dicts(conn.execute("SELECT * FROM quote_lines WHERE quote_id = ? ORDER BY sort_order ASC", (qid,)).fetchall())
        cp, bank, terms = _get_company_snapshot(conn)
        cust = row_to_dict(conn.execute("SELECT * FROM customers WHERE id = ?", (q["customer_id"],)).fetchone())

        conn.execute("UPDATE quotes SET status = 'Accepted', issued_at = COALESCE(issued_at, ?), updated_at = ? WHERE id = ?", (now, now, qid))

        order_id = f"ORD-{uuid.uuid4().hex[:10].upper()}"
        order_no = f"AAM-ORD-{uuid.uuid4().hex[:6].upper()}"
        conn.execute(
            """
            INSERT INTO orders (
                id, order_no, quote_id, deal_id, customer_id, assigned_staff_id,
                trade_terms, loading_port, destination_port, shipping_method,
                currency, total_usd, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'USD', ?, 'Pending Payment', ?, ?)
            """,
            (
                order_id, order_no, qid, q["deal_id"], q["customer_id"], actor["id"],
                q["trade_terms"], q["loading_port"], q["destination_port"], q["shipping_method"],
                q["total_usd"], now, now,
            ),
        )

        inv_id = f"INV-{uuid.uuid4().hex[:10].upper()}"
        inv_no = f"PI-{uuid.uuid4().hex[:6].upper()}"
        conn.execute(
            """
            INSERT INTO invoices (
                id, invoice_no, invoice_type, order_id, quote_id, deal_id, customer_id, created_by,
                currency, total_usd, paid_usd, status, issued_at, due_at,
                company_snapshot_json, bank_snapshot_json, customer_snapshot_json, terms_snapshot_json,
                notes, created_at, updated_at
            ) VALUES (?, ?, 'Proforma', ?, ?, ?, ?, ?, 'USD', ?, '0.00', 'Issued', ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                inv_id, inv_no, order_id, qid, q["deal_id"], q["customer_id"], actor["id"],
                q["total_usd"], now, q["valid_until"],
                json.dumps(cp, ensure_ascii=False), json.dumps(bank, ensure_ascii=False),
                json.dumps({"id": cust["id"], "name": cust["name"], "company_name": cust["company_name"], "email": cust["email"], "phone": cust["phone"], "country": cust["country"], "address": cust["address"]}, ensure_ascii=False),
                json.dumps(terms, ensure_ascii=False),
                q["notes"], now, now,
            ),
        )

        for ln in lines:
            conn.execute(
                """
                INSERT INTO invoice_lines (id, invoice_id, inventory_id, line_type, description, quantity, unit_price_usd, total_usd, sort_order)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    f"ILN-{uuid.uuid4().hex[:10].upper()}", inv_id, ln["inventory_id"],
                    ln["line_type"], ln["description"], ln["quantity"],
                    ln["unit_price_usd"], ln["total_usd"], ln["sort_order"],
                ),
            )

        # Freeze historical acquisition-cost snapshots for every linked vehicle (no silent FX fallback)
        snap_inv_ids = []
        seen_inv = set()
        for ln in lines:
            if ln.get("inventory_id") and ln["inventory_id"] not in seen_inv:
                seen_inv.add(ln["inventory_id"])
                snap_inv_ids.append(ln["inventory_id"])
        if q["deal_id"]:
            for du in conn.execute("SELECT inventory_id FROM deal_units WHERE deal_id = ?", (q["deal_id"],)).fetchall():
                if du["inventory_id"] not in seen_inv:
                    seen_inv.add(du["inventory_id"])
                    snap_inv_ids.append(du["inventory_id"])

        for iid in snap_inv_ids:
            inv_row = row_to_dict(conn.execute("SELECT * FROM inventory WHERE id = ?", (iid,)).fetchone())
            if not inv_row:
                continue
            raw_amt = (inv_row.get("purchase_cost_jpy") or "").strip()
            raw_fx = (inv_row.get("purchase_fx_rate") or "").strip()
            amt_dec = to_decimal(raw_amt) if raw_amt else None
            fx_dec = to_decimal(raw_fx) if raw_fx else None
            acq_usd = None
            if amt_dec is not None and amt_dec > 0 and fx_dec is not None and fx_dec > 0:
                acq_usd = f"{round_usd(amt_dec / fx_dec):.2f}"
            conn.execute(
                """
                INSERT INTO order_cost_snapshots (
                    id, order_id, deal_id, inventory_id, stock_id, vehicle_label,
                    original_purchase_amount, original_purchase_currency,
                    exchange_rate, exchange_rate_date, exchange_rate_direction,
                    acquisition_cost_usd, cost_allocation, authorized_zero_cost,
                    source, notes, recorded_by, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'JPY', ?, ?, 'JPY_PER_USD', ?, '100%', 0, 'quote_convert', '', ?, ?, ?)
                """,
                (
                    f"OCS-{uuid.uuid4().hex[:10].upper()}",
                    order_id, q["deal_id"], iid,
                    inv_row.get("stock_id") or "",
                    f"{inv_row.get('year', '')} {inv_row.get('make', '')} {inv_row.get('model', '')}".strip(),
                    str(amt_dec) if (amt_dec is not None and amt_dec > 0) else None,
                    str(fx_dec) if (fx_dec is not None and fx_dec > 0) else None,
                    now[:10] if (fx_dec is not None and fx_dec > 0) else "",
                    acq_usd,
                    actor["id"], now, now,
                ),
            )

        if q["deal_id"]:
            conn.execute(
                "UPDATE deals SET stage = 'PI Issued', expected_value_usd = ?, last_activity_at = ?, updated_at = ? WHERE id = ?",
                (q["total_usd"], now, now, q["deal_id"]),
            )

        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Invoice",
            action="Proforma Invoice & Order Issued",
            entity_type="invoice",
            entity_id=inv_id,
            summary=f"Converted {q['quote_no']} v{q['version']} -> Order {order_no}, PI {inv_no} (USD {q['total_usd']})",
        )
        return {"order_id": order_id, "order_no": order_no, "invoice_id": inv_id, "invoice_no": inv_no}


def issue_commercial_invoice(order_id: str, actor: dict, db_path: str = None) -> dict:
    now = utc_now_iso()
    with transaction(db_path) as conn:
        order = row_to_dict(conn.execute("SELECT * FROM orders WHERE id = ?", (order_id,)).fetchone())
        if not order:
            raise ValueError("Order not found.")
        pi = row_to_dict(conn.execute("SELECT * FROM invoices WHERE order_id = ? AND invoice_type = 'Proforma' ORDER BY created_at DESC LIMIT 1", (order_id,)).fetchone())
        if not pi:
            raise ValueError("Proforma Invoice not found for this order.")

        existing_ci = row_to_dict(conn.execute("SELECT * FROM invoices WHERE order_id = ? AND invoice_type = 'Commercial' AND status != 'Void'", (order_id,)).fetchone())
        if existing_ci:
            return existing_ci

        cp, bank, terms = _get_company_snapshot(conn)
        cust = row_to_dict(conn.execute("SELECT * FROM customers WHERE id = ?", (order["customer_id"],)).fetchone())
        ci_id = f"INV-{uuid.uuid4().hex[:10].upper()}"
        ci_no = f"CI-{uuid.uuid4().hex[:6].upper()}"
        conn.execute(
            """
            INSERT INTO invoices (
                id, invoice_no, invoice_type, order_id, quote_id, deal_id, customer_id, created_by,
                currency, total_usd, paid_usd, status, issued_at,
                company_snapshot_json, bank_snapshot_json, customer_snapshot_json, terms_snapshot_json,
                notes, created_at, updated_at
            ) VALUES (?, ?, 'Commercial', ?, ?, ?, ?, ?, 'USD', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                ci_id, ci_no, order_id, order["quote_id"], order["deal_id"], order["customer_id"], actor["id"],
                pi["total_usd"], pi["paid_usd"], pi["status"], now,
                json.dumps(cp, ensure_ascii=False), json.dumps(bank, ensure_ascii=False),
                json.dumps({"id": cust["id"], "name": cust["name"], "company_name": cust["company_name"], "email": cust["email"], "phone": cust["phone"], "country": cust["country"], "address": cust["address"]}, ensure_ascii=False),
                json.dumps(terms, ensure_ascii=False),
                pi["notes"], now, now,
            ),
        )
        pi_lines = rows_to_dicts(conn.execute("SELECT * FROM invoice_lines WHERE invoice_id = ? ORDER BY sort_order ASC", (pi["id"],)).fetchall())
        for ln in pi_lines:
            conn.execute(
                "INSERT INTO invoice_lines (id, invoice_id, inventory_id, line_type, description, quantity, unit_price_usd, total_usd, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (f"ILN-{uuid.uuid4().hex[:10].upper()}", ci_id, ln["inventory_id"], ln["line_type"], ln["description"], ln["quantity"], ln["unit_price_usd"], ln["total_usd"], ln["sort_order"]),
            )
        log_audit(
            conn,
            actor_id=actor["id"],
            actor_name=actor["name"],
            actor_role=actor["role"],
            category="Invoice",
            action="Commercial Invoice Issued",
            entity_type="invoice",
            entity_id=ci_id,
            summary=f"Issued Commercial Invoice {ci_no} for Order {order['order_no']}",
        )
        return row_to_dict(conn.execute("SELECT * FROM invoices WHERE id = ?", (ci_id,)).fetchone())


def list_orders(user: dict, db_path: str = None) -> list:
    where = "1=1"
    params = []
    if user["role"] == "sales":
        where = "o.assigned_staff_id = ?"
        params.append(user["id"])
    with readonly(db_path) as conn:
        return rows_to_dicts(
            conn.execute(
                f"""
                SELECT o.*, c.name AS customer_name, c.customer_code, s.name AS assigned_staff_name
                FROM orders o
                JOIN customers c ON c.id = o.customer_id
                LEFT JOIN staff s ON s.id = o.assigned_staff_id
                WHERE {where}
                ORDER BY o.created_at DESC
                """,
                params,
            ).fetchall()
        )


def list_invoices(user: dict, db_path: str = None) -> list:
    where = "1=1"
    params = []
    if user["role"] == "sales":
        where = "i.created_by = ?"
        params.append(user["id"])
    with readonly(db_path) as conn:
        return rows_to_dicts(
            conn.execute(
                f"""
                SELECT i.*, c.name AS customer_name, o.order_no
                FROM invoices i
                JOIN customers c ON c.id = i.customer_id
                LEFT JOIN orders o ON o.id = i.order_id
                WHERE {where}
                ORDER BY i.created_at DESC
                """,
                params,
            ).fetchall()
        )


def render_printable_document(doc_kind: str, doc_id: str, db_path: str = None) -> str:
    """Render printable HTML (Save as PDF ready) from frozen historical snapshots."""
    with readonly(db_path) as conn:
        if doc_kind == "quote":
            doc = row_to_dict(conn.execute("SELECT * FROM quotes WHERE id = ?", (doc_id,)).fetchone())
            if not doc:
                raise ValueError("Quotation not found.")
            lines = rows_to_dicts(conn.execute("SELECT * FROM quote_lines WHERE quote_id = ? ORDER BY sort_order ASC", (doc_id,)).fetchall())
            title = f"QUOTATION {doc['quote_no']} (v{doc['version']})"
            doc_no = f"{doc['quote_no']} v{doc['version']}"
            date_str = (doc.get("issued_at") or doc["created_at"])[:10]
        else:
            doc = row_to_dict(conn.execute("SELECT * FROM invoices WHERE id = ?", (doc_id,)).fetchone())
            if not doc:
                raise ValueError("Invoice not found.")
            lines = rows_to_dicts(conn.execute("SELECT * FROM invoice_lines WHERE invoice_id = ? ORDER BY sort_order ASC", (doc_id,)).fetchall())
            title = f"{doc['invoice_type'].upper()} INVOICE {doc['invoice_no']}"
            doc_no = doc["invoice_no"]
            date_str = doc["issued_at"][:10]

        bank = json.loads(doc.get("bank_snapshot_json") or "{}")
        cust = json.loads(doc.get("customer_snapshot_json") or "{}")
        terms = json.loads(doc.get("terms_snapshot_json") or "[]")

        rows_html = "".join(
            f"<tr><td>{i+1}</td><td>{html_lib.escape(ln['line_type'])}</td><td>{html_lib.escape(ln['description'])}</td><td style='text-align:center'>{ln['quantity']}</td><td style='text-align:right'>USD {html_lib.escape(ln['unit_price_usd'])}</td><td style='text-align:right'><b>USD {html_lib.escape(ln['total_usd'])}</b></td></tr>"
            for i, ln in enumerate(lines)
        )

        terms_html = "".join(
            f"<li><b>{html_lib.escape(str(t[0]))}. {html_lib.escape(str(t[1]))}:</b> " + " ".join(html_lib.escape(str(x)) for x in t[2]) + "</li>"
            for t in terms
        )

        return f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>{html_lib.escape(title)} — Abbasi Trading LLC</title>
  <style>
    body {{ font-family: 'Segoe UI', Arial, sans-serif; color: #141a33; margin: 0; padding: 28px; background: #f5f6fa; }}
    .sheet {{ max-width: 860px; margin: 0 auto; background: #fff; padding: 36px; border-radius: 12px; box-shadow: 0 8px 30px rgba(0,0,0,.08); border-top: 6px solid #283374; }}
    .top {{ display: flex; justify-content: space-between; align-items: flex-start; border-bottom: 2px solid #e3e6ef; padding-bottom: 18px; margin-bottom: 20px; }}
    .brand h1 {{ margin: 0; font-size: 20px; color: #283374; }}
    .brand p {{ margin: 3px 0; font-size: 12.5px; color: #5b6280; }}
    .meta {{ text-align: right; }}
    .meta .tag {{ display: inline-block; background: #FFD400; color: #0A0F24; font-weight: 700; padding: 4px 12px; border-radius: 99px; font-size: 12px; margin-bottom: 6px; }}
    .grid2 {{ display: grid; grid-template-columns: 1fr 1fr; gap: 18px; margin-bottom: 22px; }}
    .box {{ background: #f8f9fc; border: 1px solid #e3e6ef; border-radius: 8px; padding: 12px 14px; font-size: 13px; }}
    .box h3 {{ margin: 0 0 6px; font-size: 12px; text-transform: uppercase; letter-spacing: .05em; color: #283374; }}
    table {{ width: 100%; border-collapse: collapse; margin-bottom: 18px; font-size: 13px; }}
    th {{ background: #283374; color: #fff; text-align: left; padding: 9px 10px; font-size: 12px; }}
    td {{ border-bottom: 1px solid #e3e6ef; padding: 9px 10px; }}
    .total-box {{ text-align: right; font-size: 18px; font-weight: 700; color: #283374; margin: 12px 0 22px; }}
    .terms {{ font-size: 11px; color: #5b6280; line-height: 1.5; border-top: 1px solid #e3e6ef; padding-top: 14px; }}
    .terms ol, .terms ul {{ padding-left: 16px; margin: 6px 0; }}
    .print-bar {{ text-align: center; margin-bottom: 14px; }}
    .btn-print {{ background: #283374; color: #fff; border: 0; padding: 10px 22px; border-radius: 8px; cursor: pointer; font-weight: 600; }}
    @media print {{ body {{ background: #fff; padding: 0; }} .sheet {{ box-shadow: none; border-radius: 0; }} .print-bar {{ display: none; }} }}
  </style>
</head>
<body>
  <div class="print-bar"><button class="btn-print" onclick="window.print()">Print / Save as PDF</button></div>
  <div class="sheet">
    <div class="top">
      <div class="brand">
        <h1>ABBASI TRADING LLC (Abbasi Auto Machinery)</h1>
        <p>2886-12 Nakano, Oura-machi, Gunma 370-0603, Japan</p>
        <p>Tel/Fax: +81-276-61-3591 · Mobile/WhatsApp: +81-90-1765-5641 · Email: abbasiautomachinery@gmail.com</p>
      </div>
      <div class="meta">
        <div class="tag">{html_lib.escape(title)}</div>
        <div><b>No:</b> {html_lib.escape(doc_no)}</div>
        <div><b>Date:</b> {html_lib.escape(date_str)}</div>
        <div><b>Currency:</b> USD ($)</div>
      </div>
    </div>
    <div class="grid2">
      <div class="box">
        <h3>Consignee / Buyer</h3>
        <div><b>{html_lib.escape(cust.get('name', ''))}</b></div>
        <div>{html_lib.escape(cust.get('company_name', ''))}</div>
        <div>{html_lib.escape(cust.get('email', ''))} · {html_lib.escape(cust.get('phone', ''))}</div>
        <div>{html_lib.escape(cust.get('address', ''))} {html_lib.escape(cust.get('country', ''))}</div>
      </div>
      <div class="box">
        <h3>Remittance Bank (100% Advance USD T/T)</h3>
        <div><b>Bank:</b> {html_lib.escape(bank.get('name', 'Gunma Bank'))}</div>
        <div><b>Branch:</b> {html_lib.escape(bank.get('branch', ''))}</div>
        <div><b>Account No:</b> {html_lib.escape(bank.get('accountNo', '0632572'))} · <b>SWIFT:</b> {html_lib.escape(bank.get('swift', 'GUNMAJPT'))}</div>
        <div><b>Beneficiary:</b> {html_lib.escape(bank.get('beneficiary', 'ABBASI TRADING LLC'))}</div>
      </div>
    </div>
    <table>
      <thead><tr><th>#</th><th>Item Type</th><th>Description</th><th style="text-align:center">Qty</th><th style="text-align:right">Unit Price</th><th style="text-align:right">Total</th></tr></thead>
      <tbody>{rows_html}</tbody>
    </table>
    <div class="total-box">TOTAL PAYABLE: USD {html_lib.escape(doc['total_usd'])}</div>
    <div class="terms">
      <b>Standard Export Terms &amp; Conditions:</b>
      <ul>{terms_html}</ul>
    </div>
  </div>
</body>
</html>"""
