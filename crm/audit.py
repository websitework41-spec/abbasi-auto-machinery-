"""Append-only audit logging with redacted summaries."""

import uuid
from .db import utc_now_iso


def log_audit(
    conn,
    *,
    actor_id: str = "",
    actor_name: str = "System",
    actor_role: str = "system",
    category: str,
    action: str,
    entity_type: str = "",
    entity_id: str = "",
    summary: str = "",
    status: str = "Success",
    ip_address: str = "",
    user_agent: str = "",
):
    """Insert an immutable audit event inside an existing DB transaction."""
    safe_summary = (summary or "")[:500]
    conn.execute(
        """
        INSERT INTO audit_events (
            id, actor_id, actor_name, actor_role, category, action,
            entity_type, entity_id, summary, status, ip_address, user_agent, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            f"AUD-{uuid.uuid4().hex[:12].upper()}",
            actor_id or "",
            actor_name or "System",
            actor_role or "system",
            category,
            action,
            entity_type,
            entity_id,
            safe_summary,
            status,
            ip_address or "",
            (user_agent or "")[:200],
            utc_now_iso(),
        ),
    )
