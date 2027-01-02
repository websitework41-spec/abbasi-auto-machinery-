# PHP/MySQL Migration Status Report

- **Source Branch / Commit:** `crm-ui-finance-upgrade` @ `27c82c0`
- **Migration Branch:** `crm-php-mysql-migration`
- **Target Hosting:** Hostinger Business Web Hosting (PHP 8.x, MySQL/MariaDB, Apache `.htaccess`, Cron Jobs)
- **Production Deployment Status:** **NOT DEPLOYED** (per policy — awaiting user approval & staging verification)

---

## 1. Local Runtime Verification Status

> [!WARNING]
> **PHP (`php`), MySQL (`mysql`/`mysqld`), MariaDB (`mariadb`), and Composer are NOT installed on this local Windows machine.**
> Therefore, PHP syntax checks (`php -l`), live PHP server previews (`php -S`), and live MySQL execution tests are **BLOCKED** locally and have **NOT** been marked as `PASS`. They must be executed in a PHP 8.x / MariaDB staging environment (or after installing local PHP/MariaDB).

---

## 2. Endpoint Compatibility Matrix (Python -> PHP)

| Endpoint | Method | PHP Status | Handler |
|---|---|---|---|
| `/api/status` | GET | Migrated | `router.php` |
| `/api/public/inventory` | GET | Migrated | `services/inventory.php` |
| `/api/public/company` | GET | Migrated | `services/extended.php` |
| `/api/public/inquiries` & `/api/inquiries` | POST | Migrated | `services/leads.php` |
| `/api/auth/setup-status` | GET | Migrated | `auth.php` |
| `/api/auth/setup` | POST | Migrated | `auth.php` (single-use `setup_token`) |
| `/api/auth/login` | POST | Migrated | `auth.php` |
| `/api/auth/logout` | POST | Migrated | `router.php` |
| `/api/auth/me` | GET | Migrated | `router.php` |
| `/api/auth/change-password` | POST | Migrated | `router.php` |
| `/api/auth/mfa/setup` | POST | Pending | TOTP enrollment endpoint to finalize on PHP staging |
| `/api/crm/dashboard` | GET | Migrated | `services/extended.php` |
| `/api/crm/leads` | GET / POST | Migrated | `services/leads.php` |
| `/api/crm/leads/{id}` | POST | Migrated | `services/leads.php` |
| `/api/crm/leads/{id}/convert` | POST | Migrated | `services/leads.php` (`FOR UPDATE`) |
| `/api/crm/customers` | GET / POST | Migrated | `services/crm.php` |
| `/api/crm/customers/{id}` | GET | Migrated | `services/crm.php` |
| `/api/crm/customers/merge` | POST | Pending | Optional merge helper |
| `/api/crm/deals` | GET / POST | Migrated | `services/crm.php` |
| `/api/crm/deals/{id}/stage` | POST | Migrated | `services/crm.php` |
| `/api/crm/tasks` | GET / POST | Migrated | `services/crm.php` |
| `/api/crm/tasks/{id}` & `/complete` | POST | Migrated | `services/crm.php` |
| `/api/crm/comm-templates` | GET | Migrated | `router.php` |
| `/api/crm/communications` | POST | Migrated | `router.php` |
| `/api/crm/notifications` | GET | Migrated | `router.php` |
| `/api/crm/notifications/read` | POST | Migrated | `router.php` |
| `/api/crm/ports` | GET | Migrated | `router.php` |
| `/api/crm/freight-rates` | GET | Migrated | `router.php` |
| `/api/crm/sourcing` | GET | Migrated | `router.php` |
| `/api/crm/inventory` | GET / POST | Migrated | `services/inventory.php` |
| `/api/crm/inventory/{id}/hold` | POST | Migrated | `services/inventory.php` (`FOR UPDATE`) |
| `/api/crm/holds/{id}/release` | POST | Migrated | `services/inventory.php` |
| `/api/crm/quotes` | GET / POST | Migrated | `services/sales.php` & `extended.php` |
| `/api/crm/quotes/{id}` | GET | Migrated | `services/extended.php` |
| `/api/crm/quotes/{id}/convert` | POST | Migrated | `services/sales.php` (freezes cost snapshots) |
| `/api/crm/orders` | GET | Migrated | `services/extended.php` |
| `/api/crm/orders/{id}/commercial-invoice` | POST | Migrated | `services/extended.php` |
| `/api/crm/orders/{id}/cost-snapshots` | POST | Migrated | `services/finance.php` |
| `/api/crm/invoices` | GET | Migrated | `router.php` |
| `/api/crm/payments` | GET / POST | Migrated | `services/finance.php` |
| `/api/crm/payments/{id}/verify` | POST | Migrated | `services/finance.php` |
| `/api/crm/payments/{id}/reverse` | POST | Migrated | `services/finance.php` |
| `/api/crm/expenses` | GET / POST | Migrated | `services/finance.php` |
| `/api/crm/reports/financial` | GET | Migrated | `services/finance.php` |
| `/api/crm/reports/analytics` | GET | Migrated | `services/extended.php` |
| `/api/crm/export/{kind}` | GET | Migrated | `services/extended.php` (CSV formula safe) |
| `/api/crm/shipments` | GET / POST | Migrated | `services/logistics.php` |
| `/api/crm/shipments/{id}` | POST | Migrated | `services/extended.php` |
| `/api/crm/shipments/{id}/release-bl` | POST | Migrated | `services/extended.php` |
| `/api/crm/documents` | GET / POST | Migrated | `services/logistics.php` |
| `/api/crm/documents/{id}/download` | GET | Migrated | `services/extended.php` |
| `/api/crm/staff` | GET / POST | Migrated | `services/extended.php` |
| `/api/crm/settings` | GET / POST | Migrated | `services/extended.php` |
| `/api/crm/audit` | GET | Migrated | `services/admin.php` |
| `/api/crm/backups` | GET / POST | Pending | Hostinger hPanel / phpMyAdmin backup recommended |
| `/api/crm/migration/legacy` | POST | Pending | CLI utility `migrate_sqlite_to_mysql.php` provided |
| `/crm/print/quote/{id}` & `/crm/print/invoice/{id}` | GET | Pending | Print view template port |

---

## 3. Financial Accuracy Parity Targets

Both implementations enforce exact decimal arithmetic, no silent `150.00` FX defaults, historical `order_cost_snapshots`, and exclusion of incomplete-cost orders from confirmed profit/margin:

- Invoiced Sales: `USD 100,500.00`
- Verified Receipts: `USD 65,000.00`
- Outstanding Balance: `USD 35,500.00`
- Confirmed Acquisition Costs: `USD 68,000.00`
- Direct Expenses: `USD 4,200.00`
- Expected Unsettled Profit: `USD 11,500.00`
- Realized Profit: `USD 2,800.00`
- Realized Profit Margin: `6.67%`
- Incomplete-Cost Deals: `1` (`USD 14,000.00`)
- CLI demo seeder: `php-crm/database/seed_demo_data.php --allow-demo-seed` (never for production)

---

## 4. Test Environment Isolation Fixes (Python Baseline)

- `crm/services_inventory.py`: Added `AAM_DISABLE_INDEX_SYNC=1` guard and `AAM_INDEX_PATH` override so tests never rewrite `index.html`.
- `tests/test_crm.py` & `tests/e2e/conftest.py`: Set `AAM_DISABLE_INDEX_SYNC=1`.
- `crm/services_finance_logistics.py`: `record_expense()` now requires an explicit positive `fx_rate` for non-USD expenses (no silent `150.00` fallback).
- `crm/services_sales.py`: `create_or_revise_quote()` validates positive `fx_rate_jpy_per_usd` when provided and stores `0` when omitted (no silent `150.00` fallback).

---

## 5. Remaining Blockers Before Production Cutover

1. Install PHP 8.x + MySQL/MariaDB locally (or deploy to a Hostinger staging subdomain) to run `php -l` on all PHP files and execute live MySQL tests against `database.sql` and `seed_demo_data.php`.
2. Finalize `/api/auth/mfa/setup` and `/crm/print/*` routes in PHP if needed for full parity.
3. Run Playwright E2E suite against the PHP/MySQL staging instance and compare financial JSON outputs against the Python baseline.
