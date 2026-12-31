"""Standalone idempotent scheduler entrypoint for cron / Task Scheduler."""

from .migrations import run_migrations
from .services_crm import run_due_reminders

if __name__ == "__main__":
    run_migrations()
    res = run_due_reminders()
    print(f"[Scheduler] Checked at {res['checked_at']}, notifications created: {res['notifications_created']}")
