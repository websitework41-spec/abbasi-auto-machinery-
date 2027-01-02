"""Abbasi Auto Machinery — Unified Public & CRM Server."""

import base64
import json
import os
import sys
import uuid
from http.cookies import SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from crm.audit import log_audit
from crm.auth import (
    SESSION_COOKIE_NAME,
    authenticate_staff,
    generate_totp_secret,
    get_session_user,
    has_owner_setup,
    has_permission,
    hash_password,
    logout_session,
    sanitize_staff_user,
    setup_initial_owner,
    verify_password,
    verify_totp,
)
from crm.db import BASE_DIR, readonly, row_to_dict, rows_to_dicts, transaction, utc_now_iso
from crm.migrate_legacy import create_db_backup, list_db_backups, run_legacy_import, seed_initial_data_if_empty
from crm.migrations import run_migrations
from crm.services_crm import (
    COMM_TEMPLATES,
    add_contact,
    complete_task,
    create_customer,
    create_deal,
    create_task,
    get_customer_profile,
    list_customers,
    list_deals,
    list_tasks,
    log_communication,
    run_due_reminders,
    transition_deal_stage,
    update_customer,
)
from crm.services_finance_logistics import (
    create_shipment,
    export_csv_bytes,
    get_dashboard_data,
    get_management_financial_summary,
    get_private_document_file,
    get_reports_analytics,
    list_payments,
    list_shipments,
    record_expense,
    record_payment_proof,
    release_original_bl,
    reverse_payment,
    save_order_cost_snapshot,
    save_private_document,
    update_shipment,
    verify_payment,
)
from crm.services_inventory import (
    get_public_inventory,
    list_inventory_crm,
    list_sourcing_requests,
    place_stock_hold,
    release_stock_hold,
    save_inventory_item,
    save_sourcing_request,
    sync_public_index_from_db,
)
from crm.services_leads import (
    convert_lead_to_customer_and_deal,
    create_manual_lead,
    list_leads,
    merge_customers,
    submit_public_inquiry,
    update_lead,
)
from crm.services_sales import (
    convert_quote_to_order_and_pi,
    create_or_revise_quote,
    get_quote,
    issue_commercial_invoice,
    list_freight_rates,
    list_invoices,
    list_orders,
    list_ports,
    list_quotes,
    lookup_freight_rate,
    render_printable_document,
    save_freight_rate,
)

CRM_APP_PATH = os.path.join(BASE_DIR, "crm", "app.html")
BLOCKED_PREFIXES = ("/storage/", "/data/", "/crm/db.py", "/crm/migrations.py", "/crm/auth.py", "/crm/audit.py", "/crm/services", "/crm/migrate_legacy.py", "/crm/scheduler.py", "/crm/__init__.py", "/.git", "/.env")


class AbbasiCRMHandler(SimpleHTTPRequestHandler):
    db_path = None  # Allows isolated DB path in automated tests

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=BASE_DIR, **kwargs)

    def log_message(self, format, *args):
        # Keep logs clean and avoid printing sensitive tokens
        pass

    def end_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "SAMEORIGIN")
        self.send_header("Cache-Control", "no-cache, no-store, must-revalidate")
        super().end_headers()

    def _client_ip(self) -> str:
        return self.headers.get("X-Forwarded-For", "").split(",")[0].strip() or (self.client_address[0] if self.client_address else "")

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length", 0))
        if length > 15 * 1024 * 1024:
            raise ValueError("Payload too large.")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def _get_cookie_token(self) -> str:
        cookie_hdr = self.headers.get("Cookie", "")
        if not cookie_hdr:
            return ""
        c = SimpleCookie()
        try:
            c.load(cookie_hdr)
            if SESSION_COOKIE_NAME in c:
                return c[SESSION_COOKIE_NAME].value
        except Exception:
            pass
        return ""

    def _require_auth(self, perm: str = None, check_csrf: bool = False):
        token = self._get_cookie_token()
        user, sess = get_session_user(token, db_path=self.db_path)
        if not user:
            self.send_json({"error": "Authentication required."}, status=401)
            return None, None
        if check_csrf:
            hdr_csrf = self.headers.get("X-CSRF-Token", "")
            if not hdr_csrf or hdr_csrf != sess["csrf_token"]:
                self.send_json({"error": "Invalid or missing CSRF token."}, status=403)
                return None, None
        if perm and not has_permission(user, perm):
            self.send_json({"error": "Permission denied for your role."}, status=403)
            return None, None
        return user, sess

    def send_json(self, data, status: int = 200, extra_headers: dict = None):
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        if extra_headers:
            for k, v in extra_headers.items():
                self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def send_html(self, html_str: str, status: int = 200):
        body = html_str.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        parsed = urlparse(self.path)
        path = parsed.path
        qs = {k: v[0] for k, v in parse_qs(parsed.query).items()}

        # Block sensitive/internal files from static serving
        low_path = path.lower()
        if any(low_path.startswith(p) or low_path.endswith(".py") or low_path.endswith(".db") for p in BLOCKED_PREFIXES):
            self.send_json({"error": "Not found"}, status=404)
            return

        # Printable CRM documents (authenticated)
        if path.startswith("/crm/print/"):
            user, _ = self._require_auth()
            if not user:
                return
            parts = path.strip("/").split("/")
            if len(parts) == 4 and parts[2] in ("quote", "invoice"):
                try:
                    html_doc = render_printable_document(parts[2], parts[3], db_path=self.db_path)
                    self.send_html(html_doc)
                except ValueError as e:
                    self.send_html(f"<h1>404</h1><p>{e}</p>", status=404)
                return

        # Serve CRM SPA for /crm, /crm/, and deep links like /crm/leads, /crm/customers/CUS-...
        if path == "/crm" or path.startswith("/crm/"):
            if os.path.exists(CRM_APP_PATH):
                with open(CRM_APP_PATH, "r", encoding="utf-8") as f:
                    self.send_html(f.read())
                return
            self.send_json({"error": "CRM frontend not found"}, status=404)
            return

        # API: status & auth
        if path == "/api/status":
            self.send_json({"status": "online", "mode": "sqlite_crm", "utc_now": utc_now_iso()})
            return

        if path == "/api/auth/setup-status":
            self.send_json({"needs_setup": not has_owner_setup(self.db_path)})
            return

        if path == "/api/auth/me":
            user, sess = self._require_auth()
            if not user:
                return
            self.send_json({"user": user, "csrf_token": sess["csrf_token"], "expires_at": sess["expires_at"]})
            return

        # Public API
        if path == "/api/public/inventory":
            self.send_json(get_public_inventory(self.db_path))
            return

        if path == "/api/public/company":
            with readonly(self.db_path) as conn:
                row = conn.execute("SELECT value FROM app_settings WHERE key = 'company_profile'").fetchone()
                self.send_json(json.loads(row["value"]) if row else {})
            return

        # CRM Authenticated GET routes
        if path == "/api/crm/dashboard":
            user, _ = self._require_auth()
            if not user:
                return
            self.send_json(get_dashboard_data(user, qs, self.db_path))
            return

        if path == "/api/crm/leads":
            user, _ = self._require_auth("leads.view")
            if not user:
                return
            self.send_json(list_leads(qs, user, self.db_path))
            return

        if path == "/api/crm/customers":
            user, _ = self._require_auth("customers.view")
            if not user:
                return
            self.send_json(list_customers(qs, user, self.db_path))
            return

        if path.startswith("/api/crm/customers/"):
            user, _ = self._require_auth("customers.view")
            if not user:
                return
            cid = path.split("/")[4]
            try:
                self.send_json(get_customer_profile(cid, user, self.db_path))
            except ValueError as e:
                self.send_json({"error": str(e)}, status=404)
            except PermissionError as e:
                self.send_json({"error": str(e)}, status=403)
            return

        if path == "/api/crm/deals":
            user, _ = self._require_auth("deals.view")
            if not user:
                return
            self.send_json(list_deals(qs, user, self.db_path))
            return

        if path == "/api/crm/tasks":
            user, _ = self._require_auth("tasks.view")
            if not user:
                return
            self.send_json(list_tasks(qs, user, self.db_path))
            return

        if path == "/api/crm/comm-templates":
            user, _ = self._require_auth("comms.view")
            if not user:
                return
            self.send_json({"templates": COMM_TEMPLATES})
            return

        if path == "/api/crm/notifications":
            user, _ = self._require_auth()
            if not user:
                return
            with readonly(self.db_path) as conn:
                items = rows_to_dicts(
                    conn.execute("SELECT * FROM notifications WHERE staff_id = ? ORDER BY created_at DESC LIMIT 50", (user["id"],)).fetchall()
                )
            self.send_json({"items": items, "unread": sum(1 for x in items if not x["is_read"])})
            return

        if path == "/api/crm/inventory":
            user, _ = self._require_auth("inventory.view")
            if not user:
                return
            self.send_json({"items": list_inventory_crm(qs, user, self.db_path)})
            return

        if path == "/api/crm/sourcing":
            user, _ = self._require_auth("sourcing.view")
            if not user:
                return
            self.send_json({"items": list_sourcing_requests(user, self.db_path)})
            return

        if path == "/api/crm/ports":
            user, _ = self._require_auth()
            if not user:
                return
            self.send_json({"items": list_ports(self.db_path)})
            return

        if path == "/api/crm/freight-rates":
            user, _ = self._require_auth("quotes.view")
            if not user:
                return
            self.send_json({"items": list_freight_rates(self.db_path)})
            return

        if path == "/api/crm/freight-rates/lookup":
            user, _ = self._require_auth("quotes.view")
            if not user:
                return
            self.send_json(
                lookup_freight_rate(
                    qs.get("origin", "Yokohama, Japan"),
                    qs.get("destination", ""),
                    qs.get("method", "RORO"),
                    qs.get("category", "cars"),
                    self.db_path,
                )
            )
            return

        if path == "/api/crm/quotes":
            user, _ = self._require_auth("quotes.view")
            if not user:
                return
            self.send_json({"items": list_quotes(user, self.db_path)})
            return

        if path.startswith("/api/crm/quotes/"):
            user, _ = self._require_auth("quotes.view")
            if not user:
                return
            qid = path.split("/")[4]
            try:
                self.send_json(get_quote(qid, user, self.db_path))
            except ValueError as e:
                self.send_json({"error": str(e)}, status=404)
            return

        if path == "/api/crm/orders":
            user, _ = self._require_auth("orders.view")
            if not user:
                return
            self.send_json({"items": list_orders(user, self.db_path)})
            return

        if path == "/api/crm/invoices":
            user, _ = self._require_auth("invoices.view")
            if not user:
                return
            self.send_json({"items": list_invoices(user, self.db_path)})
            return

        if path == "/api/crm/payments":
            user, _ = self._require_auth("payments.view")
            if not user:
                return
            self.send_json({"items": list_payments(user, self.db_path)})
            return

        if path == "/api/crm/expenses":
            user, _ = self._require_auth("expenses.view")
            if not user:
                return
            with readonly(self.db_path) as conn:
                items = rows_to_dicts(conn.execute("SELECT * FROM expenses ORDER BY created_at DESC LIMIT 200").fetchall())
            self.send_json({"items": items})
            return

        if path == "/api/crm/reports/financial":
            user, _ = self._require_auth("reports.profit")
            if not user:
                return
            self.send_json(get_management_financial_summary(self.db_path))
            return

        if path == "/api/crm/reports/analytics":
            user, _ = self._require_auth("reports.view")
            if not user:
                return
            self.send_json(get_reports_analytics(qs, user, self.db_path))
            return

        if path == "/api/crm/shipments":
            user, _ = self._require_auth("shipments.view")
            if not user:
                return
            self.send_json({"items": list_shipments(self.db_path)})
            return

        if path == "/api/crm/documents":
            user, _ = self._require_auth("documents.view")
            if not user:
                return
            with readonly(self.db_path) as conn:
                where = "doc_type != 'Payment Proof'" if user["role"] == "logistics" else "1=1"
                items = rows_to_dicts(
                    conn.execute(
                        f"SELECT id, doc_type, title, version, customer_id, deal_id, order_id, shipment_id, inventory_id, file_name, mime_type, file_size, verified_at, dispatched_at, created_at FROM documents WHERE {where} ORDER BY created_at DESC LIMIT 200"
                    ).fetchall()
                )
            self.send_json({"items": items})
            return

        if path.startswith("/api/crm/documents/") and path.endswith("/download"):
            user, _ = self._require_auth("documents.view")
            if not user:
                return
            doc_id = path.split("/")[4]
            try:
                doc, data = get_private_document_file(doc_id, user, self.db_path)
                self.send_response(200)
                self.send_header("Content-Type", doc["mime_type"] or "application/octet-stream")
                self.send_header("Content-Disposition", f'attachment; filename="{os.path.basename(doc["file_name"])}"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except PermissionError as e:
                self.send_json({"error": str(e)}, status=403)
            except ValueError as e:
                self.send_json({"error": str(e)}, status=404)
            return

        if path == "/api/crm/staff":
            user, _ = self._require_auth("staff.view")
            if not user:
                return
            with readonly(self.db_path) as conn:
                rows = conn.execute("SELECT id, name, email, phone, role, department, status, mfa_enabled, last_active, created_at FROM staff ORDER BY created_at ASC").fetchall()
            self.send_json({"items": rows_to_dicts(rows)})
            return

        if path == "/api/crm/settings":
            user, _ = self._require_auth("settings.view")
            if not user:
                return
            with readonly(self.db_path) as conn:
                cp = conn.execute("SELECT value FROM app_settings WHERE key = 'company_profile'").fetchone()
                tz = conn.execute("SELECT value FROM app_settings WHERE key = 'timezone'").fetchone()
            self.send_json({
                "company": json.loads(cp["value"]) if cp else {},
                "timezone": tz["value"] if tz else "Asia/Tokyo",
            })
            return

        if path == "/api/crm/audit":
            user, _ = self._require_auth("audit.view")
            if not user:
                return
            where = ["1=1"]
            params = []
            if qs.get("actor_id"):
                where.append("actor_id = ?")
                params.append(qs["actor_id"].strip())
            if qs.get("action"):
                where.append("action = ?")
                params.append(qs["action"].strip())
            if qs.get("entity_type"):
                where.append("entity_type = ?")
                params.append(qs["entity_type"].strip())
            if qs.get("date_from"):
                where.append("substr(created_at, 1, 10) >= ?")
                params.append(qs["date_from"].strip())
            if qs.get("date_to"):
                where.append("substr(created_at, 1, 10) <= ?")
                params.append(qs["date_to"].strip())
            if qs.get("q"):
                q = f"%{qs['q'].strip().lower()}%"
                where.append("(lower(id) LIKE ? OR lower(entity_id) LIKE ? OR lower(summary) LIKE ? OR lower(actor_name) LIKE ? OR lower(action) LIKE ?)")
                params.extend([q] * 5)
            limit = min(int(qs.get("limit", 50)), 200)
            offset = max(int(qs.get("offset", 0)), 0)
            w_sql = " AND ".join(where)
            with readonly(self.db_path) as conn:
                total = conn.execute(f"SELECT COUNT(*) FROM audit_events WHERE {w_sql}", params).fetchone()[0]
                items = rows_to_dicts(
                    conn.execute(
                        f"SELECT * FROM audit_events WHERE {w_sql} ORDER BY created_at DESC LIMIT ? OFFSET ?",
                        params + [limit, offset],
                    ).fetchall()
                )
                actions = [r[0] for r in conn.execute("SELECT DISTINCT action FROM audit_events ORDER BY action ASC").fetchall() if r[0]]
                entity_types = [r[0] for r in conn.execute("SELECT DISTINCT entity_type FROM audit_events WHERE entity_type != '' ORDER BY entity_type ASC").fetchall()]
                actors = rows_to_dicts(conn.execute("SELECT DISTINCT actor_id, actor_name FROM audit_events WHERE actor_id != '' ORDER BY actor_name ASC").fetchall())
            self.send_json({"items": items, "total": total, "actions": actions, "entity_types": entity_types, "actors": actors})
            return

        if path.startswith("/api/crm/export/"):
            user, _ = self._require_auth("reports.export")
            if not user:
                return
            kind = path.split("/")[4]
            try:
                data = export_csv_bytes(kind, user, self.db_path)
                self.send_response(200)
                self.send_header("Content-Type", "text/csv; charset=utf-8")
                self.send_header("Content-Disposition", f'attachment; filename="aam_{kind}.csv"')
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
            except ValueError as e:
                self.send_json({"error": str(e)}, status=400)
            return

        if path == "/api/crm/backups":
            user, _ = self._require_auth("migration.manage")
            if not user:
                return
            self.send_json({"items": list_db_backups()})
            return

        return super().do_GET()

    def do_POST(self):
        parsed = urlparse(self.path)
        path = parsed.path

        try:
            # Public endpoints (no auth/CSRF required, rate-limited)
            if path in ("/api/public/inquiries", "/api/inquiries"):
                payload = self._read_json()
                res = submit_public_inquiry(payload, ip=self._client_ip(), db_path=self.db_path)
                self.send_json(res, status=201 if not res.get("duplicate_retry") else 200)
                return

            # Auth endpoints
            if path == "/api/auth/setup":
                payload = self._read_json()
                owner = setup_initial_owner(
                    payload.get("name", ""),
                    payload.get("email", ""),
                    payload.get("password", ""),
                    payload.get("phone", ""),
                    db_path=self.db_path,
                )
                self.send_json({"success": True, "owner": owner}, status=201)
                return

            if path == "/api/auth/login":
                payload = self._read_json()
                res = authenticate_staff(
                    payload.get("email", ""),
                    payload.get("password", ""),
                    payload.get("totp_code", ""),
                    ip=self._client_ip(),
                    ua=self.headers.get("User-Agent", ""),
                    db_path=self.db_path,
                )
                cookie_flags = f"{SESSION_COOKIE_NAME}={res['session_token']}; Path=/; HttpOnly; SameSite=Lax; Max-Age={12*3600}"
                self.send_json(
                    {"user": res["user"], "csrf_token": res["csrf_token"], "expires_at": res["expires_at"]},
                    extra_headers={"Set-Cookie": cookie_flags},
                )
                return

            if path == "/api/auth/logout":
                user, _ = self._require_auth(check_csrf=True)
                if not user:
                    return
                logout_session(self._get_cookie_token(), db_path=self.db_path)
                self.send_json(
                    {"success": True},
                    extra_headers={"Set-Cookie": f"{SESSION_COOKIE_NAME}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0"},
                )
                return

            if path == "/api/auth/change-password":
                user, _ = self._require_auth(check_csrf=True)
                if not user:
                    return
                payload = self._read_json()
                cur_pw = payload.get("current_password", "")
                new_pw = payload.get("new_password", "")
                with transaction(self.db_path) as conn:
                    row = conn.execute("SELECT password_hash FROM staff WHERE id = ?", (user["id"],)).fetchone()
                    if not row or not verify_password(cur_pw, row["password_hash"]):
                        self.send_json({"error": "Current password is incorrect."}, status=403)
                        return
                    conn.execute(
                        "UPDATE staff SET password_hash = ?, must_change_password = 0, updated_at = ? WHERE id = ?",
                        (hash_password(new_pw), utc_now_iso(), user["id"]),
                    )
                    log_audit(conn, actor_id=user["id"], actor_name=user["name"], actor_role=user["role"], category="Auth", action="Password Changed", entity_type="staff", entity_id=user["id"], summary="User changed own password")
                self.send_json({"success": True})
                return

            if path == "/api/auth/mfa/setup":
                user, _ = self._require_auth(check_csrf=True)
                if not user:
                    return
                payload = self._read_json()
                if payload.get("action") == "enable":
                    secret = (payload.get("secret") or "").strip()
                    code = (payload.get("code") or "").strip()
                    if not verify_totp(secret, code):
                        self.send_json({"error": "Invalid 6-digit authenticator code."}, status=400)
                        return
                    with transaction(self.db_path) as conn:
                        conn.execute("UPDATE staff SET mfa_secret = ?, mfa_enabled = 1, updated_at = ? WHERE id = ?", (secret, utc_now_iso(), user["id"]))
                        log_audit(conn, actor_id=user["id"], actor_name=user["name"], actor_role=user["role"], category="Auth", action="MFA Enabled", entity_type="staff", entity_id=user["id"], summary="TOTP MFA enabled")
                    self.send_json({"success": True, "mfa_enabled": True})
                    return
                secret = generate_totp_secret()
                self.send_json({"secret": secret, "otpauth_uri": f"otpauth://totp/AbbasiCRM:{user['email']}?secret={secret}&issuer=AbbasiAutoMachinery"})
                return

            # Upload public vehicle photo (authenticated staff only)
            if path == "/api/upload":
                user, _ = self._require_auth("inventory.manage", check_csrf=True)
                if not user:
                    return
                req = self._read_json()
                filename = os.path.basename(req.get("filename", f"v-{uuid.uuid4().hex[:8]}.jpg"))
                ext = os.path.splitext(filename)[1].lower()
                if ext not in (".jpg", ".jpeg", ".png", ".webp"):
                    self.send_json({"error": "Only JPG, PNG, and WEBP vehicle images are allowed."}, status=400)
                    return
                if not filename.startswith("v-"):
                    filename = "v-" + filename
                b64_data = req.get("data", "")
                if "," in b64_data:
                    b64_data = b64_data.split(",", 1)[1]
                raw_bytes = base64.b64decode(b64_data)
                if len(raw_bytes) == 0 or len(raw_bytes) > 10 * 1024 * 1024:
                    self.send_json({"error": "Image size must be under 10 MB."}, status=400)
                    return
                with open(os.path.join(BASE_DIR, filename), "wb") as f:
                    f.write(raw_bytes)
                self.send_json({"success": True, "filename": filename, "url": filename})
                return

            # CRM Lead endpoints
            if path == "/api/crm/leads":
                user, _ = self._require_auth("leads.manage", check_csrf=True)
                if not user:
                    return
                self.send_json(create_manual_lead(self._read_json(), user, self.db_path), status=201)
                return

            if path.startswith("/api/crm/leads/") and path.endswith("/convert"):
                user, _ = self._require_auth("leads.manage", check_csrf=True)
                if not user:
                    return
                inq_id = path.split("/")[4]
                self.send_json(convert_lead_to_customer_and_deal(inq_id, self._read_json(), user, self.db_path))
                return

            if path.startswith("/api/crm/leads/"):
                user, _ = self._require_auth("leads.manage", check_csrf=True)
                if not user:
                    return
                inq_id = path.split("/")[4]
                payload = self._read_json()
                if "assigned_staff_id" in payload and not has_permission(user, "leads.assign") and payload["assigned_staff_id"] != user["id"]:
                    self.send_json({"error": "Permission denied to assign leads to other staff."}, status=403)
                    return
                self.send_json(update_lead(inq_id, payload, user, self.db_path))
                return

            if path == "/api/crm/customers/merge":
                user, _ = self._require_auth("leads.merge", check_csrf=True)
                if not user:
                    return
                p = self._read_json()
                self.send_json(merge_customers(p.get("source_id", ""), p.get("target_id", ""), user, self.db_path))
                return

            if path == "/api/crm/customers":
                user, _ = self._require_auth("customers.manage", check_csrf=True)
                if not user:
                    return
                self.send_json(create_customer(self._read_json(), user, self.db_path), status=201)
                return

            if path.startswith("/api/crm/customers/") and path.endswith("/contacts"):
                user, _ = self._require_auth("customers.manage", check_csrf=True)
                if not user:
                    return
                cid = path.split("/")[4]
                self.send_json(add_contact(cid, self._read_json(), user, self.db_path), status=201)
                return

            if path.startswith("/api/crm/customers/"):
                user, _ = self._require_auth("customers.manage", check_csrf=True)
                if not user:
                    return
                cid = path.split("/")[4]
                self.send_json(update_customer(cid, self._read_json(), user, self.db_path))
                return

            if path == "/api/crm/deals":
                user, _ = self._require_auth("deals.manage", check_csrf=True)
                if not user:
                    return
                self.send_json(create_deal(self._read_json(), user, self.db_path), status=201)
                return

            if path.startswith("/api/crm/deals/") and path.endswith("/stage"):
                user, _ = self._require_auth("deals.manage", check_csrf=True)
                if not user:
                    return
                did = path.split("/")[4]
                p = self._read_json()
                self.send_json(transition_deal_stage(did, p.get("stage", ""), p, user, self.db_path))
                return

            if path == "/api/crm/tasks":
                user, _ = self._require_auth("tasks.manage", check_csrf=True)
                if not user:
                    return
                self.send_json(create_task(self._read_json(), user, self.db_path), status=201)
                return

            if path.startswith("/api/crm/tasks/"):
                user, _ = self._require_auth("tasks.manage", check_csrf=True)
                if not user:
                    return
                tid = path.split("/")[4]
                self.send_json(complete_task(tid, self._read_json(), user, self.db_path))
                return

            if path == "/api/crm/communications":
                user, _ = self._require_auth("comms.manage", check_csrf=True)
                if not user:
                    return
                self.send_json(log_communication(self._read_json(), user, self.db_path), status=201)
                return

            if path == "/api/crm/notifications/read":
                user, _ = self._require_auth(check_csrf=True)
                if not user:
                    return
                p = self._read_json()
                with transaction(self.db_path) as conn:
                    if p.get("id"):
                        conn.execute("UPDATE notifications SET is_read = 1 WHERE id = ? AND staff_id = ?", (p["id"], user["id"]))
                    else:
                        conn.execute("UPDATE notifications SET is_read = 1 WHERE staff_id = ?", (user["id"],))
                self.send_json({"success": True})
                return

            if path == "/api/crm/scheduler/run":
                user, _ = self._require_auth(check_csrf=True)
                if not user:
                    return
                self.send_json(run_due_reminders(self.db_path))
                return

            if path == "/api/crm/inventory":
                user, _ = self._require_auth("inventory.manage", check_csrf=True)
                if not user:
                    return
                self.send_json(save_inventory_item(self._read_json(), user, self.db_path))
                return

            if path.startswith("/api/crm/inventory/") and path.endswith("/hold"):
                user, _ = self._require_auth("inventory.hold", check_csrf=True)
                if not user:
                    return
                inv_id = path.split("/")[4]
                self.send_json(place_stock_hold(inv_id, self._read_json(), user, self.db_path), status=201)
                return

            if path.startswith("/api/crm/holds/") and path.endswith("/release"):
                user, _ = self._require_auth("inventory.hold", check_csrf=True)
                if not user:
                    return
                hold_id = path.split("/")[4]
                p = self._read_json()
                self.send_json(release_stock_hold(hold_id, p.get("reason", ""), user, self.db_path))
                return

            if path == "/api/crm/sourcing":
                user, _ = self._require_auth("sourcing.manage", check_csrf=True)
                if not user:
                    return
                self.send_json(save_sourcing_request(self._read_json(), user, self.db_path))
                return

            if path == "/api/crm/freight-rates":
                user, _ = self._require_auth("quotes.manage", check_csrf=True)
                if not user:
                    return
                self.send_json(save_freight_rate(self._read_json(), user, self.db_path))
                return

            if path == "/api/crm/quotes":
                user, _ = self._require_auth("quotes.manage", check_csrf=True)
                if not user:
                    return
                self.send_json(create_or_revise_quote(self._read_json(), user, self.db_path), status=201)
                return

            if path.startswith("/api/crm/quotes/") and path.endswith("/convert"):
                user, _ = self._require_auth("invoices.manage", check_csrf=True)
                if not user:
                    return
                qid = path.split("/")[4]
                self.send_json(convert_quote_to_order_and_pi(qid, user, self.db_path), status=201)
                return

            if path.startswith("/api/crm/orders/") and path.endswith("/commercial-invoice"):
                user, _ = self._require_auth("invoices.manage", check_csrf=True)
                if not user:
                    return
                oid = path.split("/")[4]
                self.send_json(issue_commercial_invoice(oid, user, self.db_path), status=201)
                return

            if path.startswith("/api/crm/orders/") and path.endswith("/cost-snapshots"):
                user, _ = self._require_auth("reports.profit", check_csrf=True)
                if not user:
                    return
                oid = path.split("/")[4]
                self.send_json(save_order_cost_snapshot(oid, self._read_json(), user, self.db_path), status=201)
                return

            if path == "/api/crm/payments":
                user, _ = self._require_auth("payments.upload_proof", check_csrf=True)
                if not user:
                    return
                self.send_json(record_payment_proof(self._read_json(), user, self.db_path), status=201)
                return

            if path.startswith("/api/crm/payments/") and path.endswith("/verify"):
                user, _ = self._require_auth("payments.verify", check_csrf=True)
                if not user:
                    return
                pid = path.split("/")[4]
                self.send_json(verify_payment(pid, user, self.db_path))
                return

            if path.startswith("/api/crm/payments/") and path.endswith("/reverse"):
                user, _ = self._require_auth("payments.reverse", check_csrf=True)
                if not user:
                    return
                pid = path.split("/")[4]
                p = self._read_json()
                self.send_json(reverse_payment(pid, p.get("reason", ""), user, self.db_path))
                return

            if path == "/api/crm/expenses":
                user, _ = self._require_auth("expenses.manage", check_csrf=True)
                if not user:
                    return
                self.send_json(record_expense(self._read_json(), user, self.db_path), status=201)
                return

            if path == "/api/crm/shipments":
                user, _ = self._require_auth("shipments.manage", check_csrf=True)
                if not user:
                    return
                self.send_json(create_shipment(self._read_json(), user, self.db_path), status=201)
                return

            if path.startswith("/api/crm/shipments/") and path.endswith("/release-bl"):
                user, _ = self._require_auth("shipments.release_bl", check_csrf=True)
                if not user:
                    return
                sid = path.split("/")[4]
                p = self._read_json()
                self.send_json(release_original_bl(sid, p.get("dhl_tracking", ""), user, self.db_path))
                return

            if path.startswith("/api/crm/shipments/"):
                user, _ = self._require_auth("shipments.manage", check_csrf=True)
                if not user:
                    return
                sid = path.split("/")[4]
                self.send_json(update_shipment(sid, self._read_json(), user, self.db_path))
                return

            if path == "/api/crm/documents":
                user, _ = self._require_auth("documents.manage", check_csrf=True)
                if not user:
                    return
                self.send_json(save_private_document(self._read_json(), user, self.db_path), status=201)
                return

            if path == "/api/crm/staff":
                user, _ = self._require_auth("staff.manage", check_csrf=True)
                if not user:
                    return
                p = self._read_json()
                now = utc_now_iso()
                sid = (p.get("id") or "").strip() or f"EMP-{uuid.uuid4().hex[:8].upper()}"
                email = (p.get("email") or "").strip().lower()
                name = (p.get("name") or "").strip()
                role = (p.get("role") or "sales").strip().lower()
                if role not in ("owner", "manager", "sales", "finance", "logistics"):
                    raise ValueError("Invalid role.")
                if not name or not email:
                    raise ValueError("Name and email are required.")
                status = "Inactive" if p.get("status") == "Inactive" else "Active"

                with transaction(self.db_path) as conn:
                    existing = row_to_dict(conn.execute("SELECT * FROM staff WHERE id = ?", (sid,)).fetchone())
                    if existing:
                        pw_hash = hash_password(p["password"]) if p.get("password") else existing["password_hash"]
                        conn.execute(
                            "UPDATE staff SET name = ?, email = ?, phone = ?, role = ?, department = ?, status = ?, password_hash = ?, updated_at = ? WHERE id = ?",
                            (name, email, p.get("phone") or "", role, p.get("department") or "", status, pw_hash, now, sid),
                        )
                        if status == "Inactive":
                            conn.execute("UPDATE sessions SET revoked_at = ? WHERE staff_id = ? AND revoked_at IS NULL", (now, sid))
                        action = "Staff Updated"
                    else:
                        pw_hash = hash_password(p.get("password", ""))
                        conn.execute(
                            "INSERT INTO staff (id, name, email, phone, role, department, status, password_hash, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (sid, name, email, p.get("phone") or "", role, p.get("department") or "", status, pw_hash, now, now),
                        )
                        action = "Staff Created"
                    log_audit(conn, actor_id=user["id"], actor_name=user["name"], actor_role=user["role"], category="Staff", action=action, entity_type="staff", entity_id=sid, summary=f"{name} ({role}, {status})")
                    created = row_to_dict(conn.execute("SELECT id, name, email, phone, role, department, status, mfa_enabled FROM staff WHERE id = ?", (sid,)).fetchone())
                self.send_json(created)
                return

            if path == "/api/crm/settings":
                user, _ = self._require_auth("settings.bank.edit", check_csrf=True)
                if not user:
                    return
                p = self._read_json()
                # Require current password reauthentication for sensitive bank edits
                cur_pw = p.get("confirm_password", "")
                now = utc_now_iso()
                with transaction(self.db_path) as conn:
                    u_row = conn.execute("SELECT password_hash FROM staff WHERE id = ?", (user["id"],)).fetchone()
                    if not u_row or not verify_password(cur_pw, u_row["password_hash"]):
                        self.send_json({"error": "Password confirmation is required to update company/bank settings."}, status=403)
                        return
                    if "company" in p:
                        conn.execute(
                            "INSERT INTO app_settings (key, value, updated_at) VALUES ('company_profile', ?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                            (json.dumps(p["company"], ensure_ascii=False), now),
                        )
                    if "timezone" in p:
                        conn.execute(
                            "INSERT INTO app_settings (key, value, updated_at) VALUES ('timezone', ?, ?) ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at",
                            (p["timezone"], now),
                        )
                    sync_public_index_from_db(conn)
                    log_audit(conn, actor_id=user["id"], actor_name=user["name"], actor_role=user["role"], category="Settings", action="Company/Bank Settings Updated", entity_type="settings", entity_id="company_profile", summary="Updated company profile and Gunma Bank settings")
                self.send_json({"success": True})
                return

            if path == "/api/crm/migration/legacy":
                user, _ = self._require_auth("migration.manage", check_csrf=True)
                if not user:
                    return
                p = self._read_json()
                self.send_json(run_legacy_import(p, apply=bool(p.get("apply")), actor=user, db_path=self.db_path))
                return

            if path == "/api/crm/backups":
                user, _ = self._require_auth("migration.manage", check_csrf=True)
                if not user:
                    return
                self.send_json(create_db_backup(self.db_path), status=201)
                return

            self.send_json({"error": "Endpoint not found"}, status=404)
        except PermissionError as e:
            self.send_json({"error": str(e)}, status=403)
        except ValueError as e:
            self.send_json({"error": str(e)}, status=400)
        except Exception as e:
            self.send_json({"error": f"Server error: {str(e)}"}, status=500)


def create_server(port: int = 8000, db_path: str = None):
    run_migrations(db_path)
    seed_initial_data_if_empty(db_path)
    handler_cls = type("ConfiguredAbbasiHandler", (AbbasiCRMHandler,), {"db_path": db_path})
    ThreadingHTTPServer.allow_reuse_address = (os.name != "nt")
    return ThreadingHTTPServer(("0.0.0.0", port), handler_cls)


def run():
    port = int(os.environ.get("PORT", sys.argv[1] if len(sys.argv) > 1 else 8000))
    httpd = create_server(port=port)
    print(f"==================================================")
    print(f" Abbasi Auto Machinery Website & CRM Server")
    print(f" Public Site:  http://localhost:{port}/")
    print(f" CRM Portal:   http://localhost:{port}/crm/")
    print(f" Admin Entry:  http://localhost:{port}/admin.html")
    print(f"==================================================", flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    run()
