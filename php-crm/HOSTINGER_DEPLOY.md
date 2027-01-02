# Hostinger Business Web Hosting Deployment Guide (PHP 8.x / MySQL)

This guide deploys the **Abbasi Auto Machinery CRM** to Hostinger Business Web Hosting using **PHP 8.x** and **MySQL / MariaDB** with zero Python, VPS, Docker, or root requirements.

> [!IMPORTANT]
> Do **not** upload `storage/`, `*.db`, `*.sqlite`, `config.php` with secrets to GitHub, or `seed_demo_data.php` to production web root.

---

## 1. Directory Layout on Hostinger

Place private application files **outside** `public_html`:

```text
/home/uXXXXXXXX/domains/yourdomain.com/
├── private/
│   └── php-crm/
│       ├── app/
│       │   ├── config.php          <-- Copy from config.example.php (never commit!)
│       │   ├── bootstrap.php
│       │   ├── auth.php
│       │   ├── audit.php
│       │   ├── router.php
│       │   └── services/
│       ├── cron/
│       │   └── scheduler.php
│       ├── database/
│       │   ├── database.sql
│       │   └── migrate_sqlite_to_mysql.php
│       └── storage/
│           ├── private_files/      <-- chmod 750
│           └── backups/            <-- chmod 750
└── public_html/
    ├── index.html
    ├── admin.html
    ├── invoice.html
    ├── .htaccess                   <-- Copy from php-crm/public/.htaccess
    ├── api/
    │   └── index.php               <-- Points to ../../private/php-crm/app/router.php
    └── crm/
        └── app.html                <-- Preserved approved frontend
```

---

## 2. Database Setup (hPanel -> Databases -> MySQL Databases)

1. Create a new MySQL/MariaDB database and user with full privileges on that database.
2. Open **phpMyAdmin** for the new database.
3. Import `php-crm/database/database.sql` (InnoDB, `utf8mb4_unicode_ci`, zero sample records).
4. Record the DB host (usually `127.0.0.1` or `localhost`), database name, username, and password.

---

## 3. Configure `config.php`

1. Copy `private/php-crm/app/config.example.php` to `private/php-crm/app/config.php`.
2. Fill in your MySQL credentials, `storage_dir` (`/home/uXXXXXXXX/domains/yourdomain.com/private/php-crm/storage`), and a strong random one-time `setup_token`.
3. Ensure `session_cookie_secure` is `true` (HTTPS enforced).
4. Protect `config.php` with `chmod 600`.

---

## 4. Initial Owner Setup

1. Open `https://yourdomain.com/crm/` in your browser.
2. Complete first-time Owner registration using the single-use `setup_token` from `config.php`.
3. Immediately after the Owner account is created:
   - Public Owner registration is automatically disabled by the backend (`aam_needs_setup()` returns `false`).
   - Remove or blank `setup_token` in `config.php`.
4. Enable TOTP 2FA on the Owner account.

---

## 5. Hostinger Cron Job

In **hPanel -> Advanced -> Cron Jobs**, add:

- **Schedule:** Every 15 minutes (`*/15 * * * *`)
- **Command:**
  ```bash
  /usr/bin/php /home/uXXXXXXXX/domains/yourdomain.com/private/php-crm/cron/scheduler.php
  ```

This safely releases expired vehicle holds and generates idempotent due/overdue task reminders.

---

## 6. Optional SQLite Data Migration

If migrating existing records from the Python SQLite database (`storage/crm.db`):

```bash
cd /home/uXXXXXXXX/domains/yourdomain.com/private/php-crm/database
php migrate_sqlite_to_mysql.php /path/to/crm.db --dry-run
php migrate_sqlite_to_mysql.php /path/to/crm.db
```

Review `legacy_orders_missing_cost_snapshot` in the JSON output and record authorized historical acquisition costs before finalizing financial reports.

---

## 7. Backup & Rollback Procedure

### Backup
- Export MySQL database via hPanel -> Backups / phpMyAdmin (weekly + before updates).
- Back up `private/php-crm/storage/private_files/` and `config.php`.

### Rollback
1. Keep the previous `public_html/` archive and SQL dump before each release.
2. Restore the previous SQL dump in phpMyAdmin if a schema migration fails.
3. Restore the previous `private/php-crm/` and `public_html/` directories.
4. Keep the approved Python reference branch (`crm-ui-finance-upgrade` @ `27c82c0`) in GitHub for full rollback reference.
