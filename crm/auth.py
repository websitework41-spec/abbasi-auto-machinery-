"""Authentication, sessions, CSRF, TOTP MFA, and RBAC for Abbasi Auto Machinery CRM."""

import base64
import hashlib
import hmac
import os
import secrets
import struct
import time
import uuid
from datetime import datetime, timedelta, timezone

from .audit import log_audit
from .db import readonly, row_to_dict, transaction, utc_now_iso

SESSION_COOKIE_NAME = "aam_session"
SESSION_TTL_HOURS = 12
MAX_FAILED_LOGINS = 5
LOCKOUT_MINUTES = 15

ROLE_PERMISSIONS = {
    "owner": {
        "leads.view", "leads.manage", "leads.assign", "leads.merge",
        "customers.view", "customers.manage",
        "deals.view", "deals.manage",
        "tasks.view", "tasks.manage",
        "comms.view", "comms.manage",
        "inventory.view", "inventory.manage", "inventory.hold", "inventory.cost.view",
        "sourcing.view", "sourcing.manage",
        "quotes.view", "quotes.manage", "quotes.cost.view",
        "orders.view", "orders.manage",
        "invoices.view", "invoices.manage",
        "payments.view", "payments.upload_proof", "payments.verify", "payments.reverse",
        "expenses.view", "expenses.manage",
        "reports.view", "reports.profit", "reports.export",
        "shipments.view", "shipments.manage", "shipments.release_bl",
        "documents.view", "documents.manage", "documents.verify",
        "staff.view", "staff.manage",
        "settings.view", "settings.bank.edit",
        "audit.view", "migration.manage",
    },
    "manager": {
        "leads.view", "leads.manage", "leads.assign", "leads.merge",
        "customers.view", "customers.manage",
        "deals.view", "deals.manage",
        "tasks.view", "tasks.manage",
        "comms.view", "comms.manage",
        "inventory.view", "inventory.manage", "inventory.hold", "inventory.cost.view",
        "sourcing.view", "sourcing.manage",
        "quotes.view", "quotes.manage", "quotes.cost.view",
        "orders.view", "orders.manage",
        "invoices.view", "invoices.manage",
        "payments.view", "payments.upload_proof",
        "expenses.view",
        "reports.view", "reports.profit", "reports.export",
        "shipments.view", "shipments.manage",
        "documents.view", "documents.manage", "documents.verify",
        "staff.view",
        "settings.view",
        "audit.view",
    },
    "sales": {
        "leads.view", "leads.manage",
        "customers.view", "customers.manage",
        "deals.view", "deals.manage",
        "tasks.view", "tasks.manage",
        "comms.view", "comms.manage",
        "inventory.view", "inventory.hold",
        "sourcing.view", "sourcing.manage",
        "quotes.view", "quotes.manage",
        "orders.view",
        "invoices.view", "invoices.manage",
        "payments.view", "payments.upload_proof",
        "reports.view",
        "shipments.view",
        "documents.view", "documents.manage",
        "settings.view",
    },
    "finance": {
        "customers.view",
        "deals.view",
        "tasks.view", "tasks.manage",
        "inventory.view", "inventory.cost.view",
        "quotes.view", "quotes.cost.view",
        "orders.view", "orders.manage",
        "invoices.view", "invoices.manage",
        "payments.view", "payments.upload_proof", "payments.verify", "payments.reverse",
        "expenses.view", "expenses.manage",
        "reports.view", "reports.profit", "reports.export",
        "shipments.view",
        "documents.view", "documents.manage", "documents.verify",
        "settings.view",
        "audit.view",
    },
    "logistics": {
        "customers.view",
        "tasks.view", "tasks.manage",
        "comms.view", "comms.manage",
        "inventory.view",
        "orders.view",
        "shipments.view", "shipments.manage", "shipments.release_bl",
        "documents.view", "documents.manage", "documents.verify",
        "reports.view",
    },
}


def hash_password(password: str) -> str:
    if not password or len(password) < 8:
        raise ValueError("Password must be at least 8 characters long.")
    salt = os.urandom(16)
    dk = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=16384, r=8, p=1, dklen=32)
    return "scrypt$16384$8$1$" + base64.b64encode(salt).decode("ascii") + "$" + base64.b64encode(dk).decode("ascii")


def verify_password(password: str, stored_hash: str) -> bool:
    if not password or not stored_hash or not stored_hash.startswith("scrypt$"):
        return False
    try:
        _, n_s, r_s, p_s, salt_b64, dk_b64 = stored_hash.split("$")
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(dk_b64)
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=int(n_s),
            r=int(r_s),
            p=int(p_s),
            dklen=len(expected),
        )
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def generate_totp_secret() -> str:
    return base64.b32encode(os.urandom(20)).decode("ascii")


def verify_totp(secret_b32: str, code: str, window: int = 1) -> bool:
    if not secret_b32 or not code:
        return False
    code_clean = str(code).strip().replace(" ", "")
    if not code_clean.isdigit() or len(code_clean) != 6:
        return False
    try:
        key = base64.b32decode(secret_b32.upper())
        counter = int(time.time() // 30)
        for delta in range(-window, window + 1):
            msg = struct.pack(">Q", counter + delta)
            digest = hmac.new(key, msg, hashlib.sha1).digest()
            offset = digest[-1] & 0x0F
            otp = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % 1000000
            if hmac.compare_digest(f"{otp:06d}", code_clean):
                return True
    except Exception:
        return False
    return False


def has_permission(user: dict, perm: str) -> bool:
    if not user or user.get("status") != "Active":
        return False
    perms = ROLE_PERMISSIONS.get(user.get("role", ""), set())
    return perm in perms


def has_owner_setup(db_path: str = None) -> bool:
    with readonly(db_path) as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM staff WHERE role = 'owner' AND password_hash != ''"
        ).fetchone()
        return (row["cnt"] if row else 0) > 0


def setup_initial_owner(name: str, email: str, password: str, phone: str = "", db_path: str = None) -> dict:
    email_clean = (email or "").strip().lower()
    if not name or not email_clean or "@" not in email_clean:
        raise ValueError("Valid name and email are required.")
    pw_hash = hash_password(password)
    now = utc_now_iso()
    with transaction(db_path) as conn:
        existing_owner = conn.execute(
            "SELECT id FROM staff WHERE role = 'owner' AND password_hash != ''"
        ).fetchone()
        if existing_owner:
            raise PermissionError("Initial owner setup has already been completed.")

        existing_email = conn.execute(
            "SELECT id FROM staff WHERE lower(email) = ?", (email_clean,)
        ).fetchone()
        if existing_email:
            owner_id = existing_email["id"]
            conn.execute(
                """
                UPDATE staff
                SET name = ?, phone = ?, role = 'owner', status = 'Active',
                    password_hash = ?, must_change_password = 0, updated_at = ?
                WHERE id = ?
                """,
                (name.strip(), phone.strip(), pw_hash, now, owner_id),
            )
        else:
            owner_id = f"EMP-{uuid.uuid4().hex[:8].upper()}"
            conn.execute(
                """
                INSERT INTO staff (
                    id, name, email, phone, role, department, status,
                    password_hash, last_active, created_at, updated_at
                ) VALUES (?, ?, ?, ?, 'owner', 'Executive Management', 'Active', ?, ?, ?, ?)
                """,
                (owner_id, name.strip(), email_clean, phone.strip(), pw_hash, now, now, now),
            )

        log_audit(
            conn,
            actor_id=owner_id,
            actor_name=name.strip(),
            actor_role="owner",
            category="Auth",
            action="Initial Owner Setup",
            entity_type="staff",
            entity_id=owner_id,
            summary=f"Initial owner account configured for {email_clean}",
        )
        return row_to_dict(
            conn.execute(
                "SELECT id, name, email, phone, role, department, status, mfa_enabled FROM staff WHERE id = ?",
                (owner_id,),
            ).fetchone()
        )


def authenticate_staff(email: str, password: str, totp_code: str = "", ip: str = "", ua: str = "", db_path: str = None) -> dict:
    email_clean = (email or "").strip().lower()
    now_dt = datetime.now(timezone.utc)
    now = now_dt.strftime("%Y-%m-%dT%H:%M:%SZ")

    with transaction(db_path) as conn:
        user = row_to_dict(
            conn.execute("SELECT * FROM staff WHERE lower(email) = ?", (email_clean,)).fetchone()
        )
        if not user:
            log_audit(
                conn,
                actor_name=email_clean or "unknown",
                actor_role="anonymous",
                category="Auth",
                action="Login Failed",
                summary=f"Unknown email login attempt: {email_clean}",
                status="Warning",
                ip_address=ip,
                user_agent=ua,
            )
            raise PermissionError("Invalid email or password.")

        if user["status"] != "Active":
            log_audit(
                conn,
                actor_id=user["id"],
                actor_name=user["name"],
                actor_role=user["role"],
                category="Auth",
                action="Login Blocked (Inactive)",
                entity_type="staff",
                entity_id=user["id"],
                summary="Deactivated account attempted login",
                status="Warning",
                ip_address=ip,
                user_agent=ua,
            )
            raise PermissionError("Account is deactivated. Contact the owner.")

        if user.get("locked_until"):
            locked_dt = datetime.strptime(user["locked_until"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
            if now_dt < locked_dt:
                raise PermissionError("Too many failed login attempts. Try again later.")

        if not user.get("password_hash") or not verify_password(password, user["password_hash"]):
            attempts = int(user.get("failed_login_attempts") or 0) + 1
            locked_until = None
            if attempts >= MAX_FAILED_LOGINS:
                locked_until = (now_dt + timedelta(minutes=LOCKOUT_MINUTES)).strftime("%Y-%m-%dT%H:%M:%SZ")
            conn.execute(
                "UPDATE staff SET failed_login_attempts = ?, locked_until = ?, updated_at = ? WHERE id = ?",
                (attempts, locked_until, now, user["id"]),
            )
            log_audit(
                conn,
                actor_id=user["id"],
                actor_name=user["name"],
                actor_role=user["role"],
                category="Auth",
                action="Login Failed",
                entity_type="staff",
                entity_id=user["id"],
                summary=f"Invalid password (attempt {attempts})",
                status="Warning",
                ip_address=ip,
                user_agent=ua,
            )
            raise PermissionError("Invalid email or password.")

        if user.get("mfa_enabled"):
            if not totp_code:
                raise ValueError("MFA_REQUIRED")
            if not verify_totp(user["mfa_secret"], totp_code):
                log_audit(
                    conn,
                    actor_id=user["id"],
                    actor_name=user["name"],
                    actor_role=user["role"],
                    category="Auth",
                    action="MFA Failed",
                    entity_type="staff",
                    entity_id=user["id"],
                    summary="Invalid TOTP code during login",
                    status="Warning",
                    ip_address=ip,
                    user_agent=ua,
                )
                raise PermissionError("Invalid authenticator code.")

        raw_token = secrets.token_urlsafe(32)
        csrf_token = secrets.token_urlsafe(24)
        expires_at = (now_dt + timedelta(hours=SESSION_TTL_HOURS)).strftime("%Y-%m-%dT%H:%M:%SZ")
        sess_id = f"SES-{uuid.uuid4().hex[:12].upper()}"

        conn.execute(
            "UPDATE staff SET failed_login_attempts = 0, locked_until = NULL, last_active = ?, updated_at = ? WHERE id = ?",
            (now, now, user["id"]),
        )
        conn.execute(
            """
            INSERT INTO sessions (id, staff_id, token_hash, csrf_token, ip_address, user_agent, expires_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (sess_id, user["id"], hash_token(raw_token), csrf_token, ip, (ua or "")[:200], expires_at, now),
        )
        log_audit(
            conn,
            actor_id=user["id"],
            actor_name=user["name"],
            actor_role=user["role"],
            category="Auth",
            action="Login Success",
            entity_type="staff",
            entity_id=user["id"],
            summary=f"Staff session started",
            ip_address=ip,
            user_agent=ua,
        )

        return {
            "session_token": raw_token,
            "csrf_token": csrf_token,
            "expires_at": expires_at,
            "user": sanitize_staff_user(user),
        }


def get_session_user(raw_token: str, db_path: str = None):
    if not raw_token:
        return None, None
    now = utc_now_iso()
    with readonly(db_path) as conn:
        row = conn.execute(
            """
            SELECT s.id AS sess_id, s.csrf_token, s.expires_at, s.revoked_at,
                   u.id, u.name, u.email, u.phone, u.role, u.department, u.status, u.mfa_enabled, u.must_change_password
            FROM sessions s
            JOIN staff u ON u.id = s.staff_id
            WHERE s.token_hash = ?
            """,
            (hash_token(raw_token),),
        ).fetchone()
        if not row:
            return None, None
        if row["revoked_at"] is not None or row["expires_at"] <= now or row["status"] != "Active":
            return None, None
        user = {
            "id": row["id"],
            "name": row["name"],
            "email": row["email"],
            "phone": row["phone"],
            "role": row["role"],
            "department": row["department"],
            "status": row["status"],
            "mfa_enabled": bool(row["mfa_enabled"]),
            "must_change_password": bool(row["must_change_password"]),
            "permissions": sorted(ROLE_PERMISSIONS.get(row["role"], set())),
        }
        sess = {"id": row["sess_id"], "csrf_token": row["csrf_token"], "expires_at": row["expires_at"]}
        return user, sess


def logout_session(raw_token: str, db_path: str = None):
    if not raw_token:
        return
    now = utc_now_iso()
    with transaction(db_path) as conn:
        row = conn.execute(
            """
            SELECT s.id, u.id AS uid, u.name, u.role
            FROM sessions s JOIN staff u ON u.id = s.staff_id
            WHERE s.token_hash = ?
            """,
            (hash_token(raw_token),),
        ).fetchone()
        if row:
            conn.execute("UPDATE sessions SET revoked_at = ? WHERE id = ?", (now, row["id"]))
            log_audit(
                conn,
                actor_id=row["uid"],
                actor_name=row["name"],
                actor_role=row["role"],
                category="Auth",
                action="Logout",
                entity_type="staff",
                entity_id=row["uid"],
                summary="Staff logged out",
            )


def sanitize_staff_user(u: dict) -> dict:
    return {
        "id": u["id"],
        "name": u["name"],
        "email": u["email"],
        "phone": u.get("phone", ""),
        "role": u["role"],
        "department": u.get("department", ""),
        "status": u["status"],
        "mfa_enabled": bool(u.get("mfa_enabled", 0)),
        "must_change_password": bool(u.get("must_change_password", 0)),
        "permissions": sorted(ROLE_PERMISSIONS.get(u["role"], set())),
    }


def redact_inventory_for_role(item: dict, role: str) -> dict:
    out = dict(item)
    if role not in ("owner", "manager", "finance"):
        out.pop("purchase_cost_jpy", None)
        out.pop("purchase_fx_rate", None)
    return out


def redact_quote_for_role(quote: dict, role: str) -> dict:
    out = dict(quote)
    if role not in ("owner", "manager", "finance") and "lines" in out:
        for ln in out["lines"]:
            ln.pop("cost_jpy", None)
    return out
