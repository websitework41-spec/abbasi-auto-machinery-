# Abbasi Auto Machinery — CRM Deployment, Operations & Rollback Guide

## 1. Initial Owner Setup (First Launch)
1. Start the server: `python server.py 8000`
2. Open `/crm/` (or `/admin.html`).
3. Because no default credentials exist, the **Initial Owner Setup** screen appears automatically.
4. Enter the Owner Name, Email, and a strong Password (minimum 8 characters).
5. Sign in and immediately enable **Two-Factor Authentication (TOTP)** under **Security** in the top bar.
6. Create individual accounts for Manager, Sales, Finance, and Logistics staff under **Staff & Roles**.

## 2. Scheduler Setup (Reminders & Hold Expiry)
Run `crm/scheduler.py` every 5–15 minutes (safe to rerun; notifications are deduplicated by `event_key`):
- **Linux/Hostinger Cron:**
  `*/10 * * * * cd /path/to/abbasi-auto-machinery- && /usr/bin/python3 -m crm.scheduler >> storage/scheduler.log 2>&1`
- **Windows Task Scheduler:**
  Action: `python -m crm.scheduler` in the repository directory.

## 3. Hostinger Deployment Notes
- **Hosting requirement:** The CRM requires a Python 3.10+ runtime (Hostinger VPS, Cloud/Python app, or reverse-proxied WSGI/ASGI/HTTP service) with persistent disk for `storage/crm.db` and `storage/private_files/`.
- **Important:** Standard static shared hosting only serves HTML/CSS/JS and cannot run `server.py` or SQLite. Do **not** deploy `crm-development` to a static-only host without a Python runtime.
- **Reverse Proxy (Nginx/Apache):** Proxy `/`, `/crm`, `/crm/*`, `/api/*` to `http://127.0.0.1:8000`. Block direct web access to `/storage/`, `/data/`, and `*.py`.
- **HTTPS:** Enable SSL (Let's Encrypt) and Force HTTPS on Hostinger before staff sign in on production.

## 4. Backup & Rollback
- **Online Backup:** Owner can click **Create SQLite Backup Now** in `/crm/migration` (saved to `storage/backups/crm_backup_YYYYMMDD_HHMMSS.db`).
- **Restore:** Stop `server.py`, copy the backup file over `storage/crm.db`, and restart `server.py`.
- **Code Rollback:** Switch back to `main` (`git checkout main`) if needed while keeping `storage/` backed up.

## 5. Staff Quick Guide
- **Public Website (`/`):** All inquiry forms persist directly to the CRM database and return a reference number (`AAM-INQ-...`).
- **Lead Inbox (`/crm/leads`):** Filter unassigned leads, set Hot/Warm/Cold priority, assign staff, or click **Convert → Deal**.
- **Deals (`/crm/deals`):** Use Kanban or List view. Moving to **Won** requires a linked Order with 100% verified USD T/T settlement.
- **Inventory (`/crm/inventory`):** Place 48h holds/reserves transactionally; upload multiple vehicle photos per listing.
- **Quotes & Invoices (`/crm/quotes`, `/crm/orders`):** Create FOB/C&F/CIF quotes, print PDFs, convert to Proforma Invoice & Order, and issue Commercial Invoices.
- **Finance (`/crm/finance`):** Sales/Staff upload payment proof; Finance/Owner verifies cleared funds. Reversals flag affected orders for review.
- **Logistics (`/crm/shipments`):** Shipments and Original B/L release unlock only after 100% verified payment.
