# Abbasi Auto Machinery — CRM Implementation Progress

Branch: `crm-development`
Stack: Python 3.14 + SQLite (relational DB with foreign keys, indexes, ACID transactions) + Same-Origin Web App (`/crm/`, `/admin.html`, `/invoice.html`, `/`)

## Checklist
- [x] **Phase 0: Repository & Environment Inspection**
  - [x] Isolated `crm-development` branch created
  - [x] Inspected `index.html`, `admin.html`, `invoice.html`, `server.py`, `data/*.json`
  - [x] Identified bugs in existing forms (capitalized field names, silent POST failure, `#x-pool` regex mismatch, no auth)
- [x] **Phase 1: Shared Database, Migrations, Auth, RBAC & Audit**
  - [x] `crm/db.py` (SQLite connection, WAL, foreign keys, transactions, Decimal helpers)
  - [x] `crm/migrations.py` (versioned schema migrations for all CRM tables)
  - [x] `crm/auth.py` (owner setup, scrypt password hashing, HMAC HttpOnly sessions, CSRF, throttling, TOTP MFA, RBAC, field redaction)
  - [x] `crm/audit.py` (append-only audit log with redacted summaries)
  - [x] `crm/migrate_legacy.py` (idempotent import of `data/*.json` + owner-only legacy localStorage dry-run/import + DB backup)
- [x] **Phase 2: Website Integration & Lead Inbox**
  - [x] Public `/api/public/inventory` & `/api/public/inquiries` (rate-limited, idempotent, validated)
  - [x] Fixed `index.html` forms (all fields, stock ID validation, loading/error states, confirmed inquiry ref)
  - [x] Leads API (`/api/crm/leads`, assignment, priority, duplicate/customer match suggestions, merge)
- [x] **Phase 3: Customers, Deals, Tasks, Notifications & Communications**
  - [x] Customers & Contacts API (`/api/crm/customers`, repeat buyer timelines)
  - [x] Deals Kanban & List API (`/api/crm/deals`, stage transitions enforcing payment/stock rules)
  - [x] Tasks, Calendar & Notifications (`/api/crm/tasks`, `/api/crm/notifications`, `crm/scheduler.py`)
  - [x] Communication templates & manual logging (`/api/crm/communications`)
- [x] **Phase 4: Unified Inventory, Stock Holds & Sourcing**
  - [x] Inventory CRUD with private cost/margin fields & public sync
  - [x] Transactional holds/reservations (`Available`, `On Hold`, `Reserved`, `Sold`, expiration release)
  - [x] Sourcing requests & inventory match alerts (`/api/crm/sourcing`)
- [x] **Phase 5: Quotations, Orders, Freight Rates & Invoicing**
  - [x] Ports & Freight rates (`/api/crm/ports`, `/api/crm/freight-rates`)
  - [x] Quotes with Decimal arithmetic, JPY/USD FX, FOB/C&F/CIF rules, versions, printable view
  - [x] Orders, Proforma Invoices & Commercial Invoices with frozen snapshots
- [x] **Phase 6: Payments, Profit Reporting & Export Logistics**
  - [x] Payments & allocations (proof upload, Finance/Owner verification, reversals, shipment blocking)
  - [x] Management profit reporting (no PI+CI double counting)
  - [x] Shipments & export document checklist (private file storage + authorized downloads)
- [x] **Phase 7: CRM Frontend (`/crm/`), Dashboards, CSV Export & Full Verification**
  - [x] `/crm/` SPA with deep links (`/crm/leads`, `/crm/customers/{id}`, etc.) & dark navy/gold theme
  - [x] `/admin.html` authenticated redirect & `/invoice.html` preservation
  - [x] Role dashboards & formula-safe CSV exports
  - [x] Automated `unittest` suite (`tests/test_crm.py` — 7/7 passing)
  - [x] `.env.example`, `.gitignore` (`storage/`), and `DEPLOYMENT.md`
