<?php
/**
 * Extended CRM service helpers for full REST & print parity with crm/app.html.
 * Strictly aligned with php-crm/database/database.sql column names & types.
 */
declare(strict_types=1);

function aam_get_setting(PDO $pdo, string $key, array $default = []): array
{
    $st = $pdo->prepare('SELECT `value` FROM app_settings WHERE `key` = ?');
    $st->execute([$key]);
    $raw = $st->fetchColumn();
    if ($raw === false || $raw === null || $raw === '') {
        return $default;
    }
    $dec = json_decode((string)$raw, true);
    return is_array($dec) ? $dec : $default;
}

function aam_set_setting(PDO $pdo, string $key, array $val): void
{
    $now = aam_now();
    $json = json_encode($val, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    $pdo->prepare(
        'INSERT INTO app_settings (`key`, `value`, updated_at) VALUES (?, ?, ?)
         ON DUPLICATE KEY UPDATE `value` = VALUES(`value`), updated_at = VALUES(updated_at)'
    )->execute([$key, $json, $now]);
}

function aam_default_company_settings(): array
{
    return [
        'name' => 'Abbasi Auto Machinery',
        'legal' => 'ABBASI TRADING LLC',
        'address' => '2886-12 Nakano, Oura-machi, Gunma, Japan',
        'phone' => '0276-61-3591',
        'whatsapp' => '090-1765-5641',
        'email' => 'abbasiautomachinery@gmail.com',
        'bank_name' => 'Sumitomo Mitsui Banking Corporation (SMBC)',
        'bank_branch' => 'Tokyo Main Office',
        'bank_swift' => 'SMBCJPJT',
        'bank_account_name' => 'ABBASI TRADING LLC',
        'bank_account_number' => '',
        'invoice_terms' => '100% TT wire transfer prior to vessel loading and B/L release.',
        'quote_validity_days' => 7,
    ];
}

function aam_get_company_settings(PDO $pdo, bool $publicOnly = false): array
{
    $row = array_merge(aam_default_company_settings(), aam_get_setting($pdo, 'company', []));
    if ($publicOnly) {
        return [
            'name' => $row['name'],
            'legal' => $row['legal'],
            'address' => $row['address'],
            'phone' => $row['phone'],
            'whatsapp' => $row['whatsapp'],
            'email' => $row['email'],
        ];
    }
    return $row;
}

function aam_save_company_settings(PDO $pdo, array $p, array $actor): array
{
    $cur = aam_get_company_settings($pdo);
    $allowed = ['name','legal','address','phone','whatsapp','email','bank_name','bank_branch','bank_swift','bank_account_name','bank_account_number','invoice_terms','quote_validity_days'];
    foreach ($allowed as $k) {
        if (array_key_exists($k, $p)) {
            $cur[$k] = $k === 'quote_validity_days' ? max(1, (int)$p[$k]) : trim((string)$p[$k]);
        }
    }
    aam_set_setting($pdo, 'company', $cur);
    aam_log_audit($pdo, 'Settings', 'Company Settings Updated', 'settings', 'company', 'Updated company/bank settings', $actor);
    return $cur;
}

function aam_dashboard_summary(PDO $pdo, array $actor): array
{
    $canProfit = aam_has_perm($actor, 'reports.profit');
    $today = gmdate('Y-m-d');
    $counts = [
        'total_customers' => (int)$pdo->query('SELECT COUNT(*) FROM customers WHERE is_archived = 0')->fetchColumn(),
        'total_leads' => (int)$pdo->query('SELECT COUNT(*) FROM inquiries')->fetchColumn(),
        'new_leads' => (int)$pdo->query("SELECT COUNT(*) FROM inquiries WHERE status = 'New'")->fetchColumn(),
        'unassigned_leads' => (int)$pdo->query("SELECT COUNT(*) FROM inquiries WHERE assigned_staff_id IS NULL AND status NOT IN ('Converted','Closed')")->fetchColumn(),
        'active_deals' => (int)$pdo->query("SELECT COUNT(*) FROM deals WHERE is_archived = 0 AND stage NOT IN ('Completed','Won','Lost')")->fetchColumn(),
        'open_deals' => (int)$pdo->query("SELECT COUNT(*) FROM deals WHERE is_archived = 0 AND stage NOT IN ('Completed','Won','Lost')")->fetchColumn(),
        'won_deals' => (int)$pdo->query("SELECT COUNT(*) FROM deals WHERE is_archived = 0 AND stage IN ('Completed','Won')")->fetchColumn(),
        'available_inventory' => (int)$pdo->query("SELECT COUNT(*) FROM inventory WHERE status IN ('Available','New Arrival')")->fetchColumn(),
        'reserved_inventory' => (int)$pdo->query("SELECT COUNT(*) FROM inventory WHERE status IN ('Reserved','On Hold')")->fetchColumn(),
        'sold_inventory' => (int)$pdo->query("SELECT COUNT(*) FROM inventory WHERE status = 'Sold'")->fetchColumn(),
        'pending_shipments' => (int)$pdo->query("SELECT COUNT(*) FROM shipments WHERE status NOT IN ('Delivered','Cancelled')")->fetchColumn(),
        'overdue_tasks' => (int)$pdo->query("SELECT COUNT(*) FROM tasks WHERE status = 'Open' AND due_at != '' AND SUBSTR(due_at,1,10) < '{$today}'")->fetchColumn(),
        'stock_available' => (int)$pdo->query("SELECT COUNT(*) FROM inventory WHERE status IN ('Available','New Arrival')")->fetchColumn(),
        'stock_reserved' => (int)$pdo->query("SELECT COUNT(*) FROM inventory WHERE status IN ('Reserved','On Hold')")->fetchColumn(),
        'stock_sold' => (int)$pdo->query("SELECT COUNT(*) FROM inventory WHERE status = 'Sold'")->fetchColumn(),
        'followups_today' => (int)$pdo->query("SELECT COUNT(*) FROM tasks WHERE status = 'Open' AND SUBSTR(due_at,1,10) = '{$today}'")->fetchColumn(),
        'pending_payment_proofs' => (int)$pdo->query("SELECT COUNT(*) FROM payments WHERE status = 'Proof Uploaded'")->fetchColumn(),
    ];
    $res = ['counts' => $counts, 'kpis' => $counts];
    if ($canProfit) {
        $res['financial'] = aam_financial_summary($pdo);
    }
    $res['recent_inquiries'] = $pdo->query('SELECT id, ref_no, customer_name, country, vehicle_label, status, created_at FROM inquiries ORDER BY created_at DESC LIMIT 8')->fetchAll();
    $res['upcoming_shipments'] = $pdo->query("SELECT id, shipment_ref, destination_port, vessel_name, etd, eta, status FROM shipments WHERE status NOT IN ('Delivered','Cancelled') ORDER BY created_at DESC LIMIT 8")->fetchAll();
    return $res;
}

function aam_list_quotes(PDO $pdo): array
{
    $rows = $pdo->query(
        'SELECT q.*, c.name AS customer_name, c.country AS customer_country
         FROM quotes q LEFT JOIN customers c ON c.id = q.customer_id
         ORDER BY q.created_at DESC LIMIT 200'
    )->fetchAll();
    $ls = $pdo->prepare('SELECT * FROM quote_lines WHERE quote_id = ? ORDER BY sort_order ASC');
    foreach ($rows as &$r) {
        $ls->execute([$r['id']]);
        $r['lines'] = $ls->fetchAll();
    }
    return ['items' => $rows];
}

function aam_get_quote(PDO $pdo, string $id): array
{
    $st = $pdo->prepare('SELECT q.*, c.name AS customer_name, c.email AS customer_email, c.phone AS customer_phone, c.country AS customer_country, c.address AS customer_address FROM quotes q LEFT JOIN customers c ON c.id = q.customer_id WHERE q.id = ?');
    $st->execute([$id]);
    $q = $st->fetch();
    if (!$q) throw new InvalidArgumentException('Quotation not found.');
    $ls = $pdo->prepare('SELECT * FROM quote_lines WHERE quote_id = ? ORDER BY sort_order ASC');
    $ls->execute([$id]);
    $q['lines'] = $ls->fetchAll();
    return $q;
}

function aam_list_orders(PDO $pdo): array
{
    $rows = $pdo->query(
        'SELECT o.*, c.name AS customer_name, c.country AS customer_country
         FROM orders o LEFT JOIN customers c ON c.id = o.customer_id
         ORDER BY o.created_at DESC LIMIT 200'
    )->fetchAll();
    $sn = $pdo->prepare('SELECT * FROM order_cost_snapshots WHERE order_id = ?');
    foreach ($rows as &$r) {
        $sn->execute([$r['id']]);
        $r['cost_snapshots'] = $sn->fetchAll();
    }
    return ['items' => $rows];
}

function aam_issue_commercial_invoice(PDO $pdo, string $oid, array $actor): array
{
    $os = $pdo->prepare('SELECT * FROM orders WHERE id = ?');
    $os->execute([$oid]);
    $ord = $os->fetch();
    if (!$ord) throw new InvalidArgumentException('Order not found.');
    $cs = $pdo->prepare('SELECT name, company_name, email, phone, country, address FROM customers WHERE id = ?');
    $cs->execute([$ord['customer_id']]);
    $cust = $cs->fetch() ?: [];
    $company = aam_get_company_settings($pdo);

    $iid = aam_uid('INV');
    $ino = 'CI-' . strtoupper(substr(bin2hex(random_bytes(3)), 0, 6));
    $now = aam_now();
    $pdo->prepare(
        'INSERT INTO invoices (id, invoice_no, invoice_type, order_id, quote_id, deal_id, customer_id, created_by, currency, total_usd, paid_usd, status, issued_at, company_snapshot_json, bank_snapshot_json, customer_snapshot_json, terms_snapshot_json, created_at, updated_at)
         VALUES (?, ?, "Commercial", ?, ?, ?, ?, ?, "USD", ?, "0.00", "Issued", ?, ?, ?, ?, ?, ?, ?)'
    )->execute([
        $iid, $ino, $oid, $ord['quote_id'], $ord['deal_id'], $ord['customer_id'], $actor['id'],
        $ord['total_usd'], $now,
        json_encode(['name' => $company['name'], 'legal' => $company['legal'], 'address' => $company['address'], 'phone' => $company['phone'], 'email' => $company['email']]),
        json_encode(['bank_name' => $company['bank_name'], 'bank_branch' => $company['bank_branch'], 'bank_swift' => $company['bank_swift'], 'bank_account_name' => $company['bank_account_name'], 'bank_account_number' => $company['bank_account_number']]),
        json_encode($cust),
        json_encode(['trade_terms' => $ord['trade_terms'], 'invoice_terms' => $company['invoice_terms']]),
        $now, $now,
    ]);
    aam_log_audit($pdo, 'Invoice', 'Commercial Invoice Issued', 'invoice', $iid, "Issued {$ino} for {$ord['order_no']}", $actor);
    return ['invoice_id' => $iid, 'invoice_no' => $ino];
}

function aam_list_staff(PDO $pdo): array
{
    return ['items' => $pdo->query('SELECT id, name, email, phone, role, department, status, mfa_enabled, last_active, created_at FROM staff ORDER BY created_at DESC')->fetchAll()];
}

function aam_save_staff(PDO $pdo, array $p, array $actor): array
{
    $id = trim((string)($p['id'] ?? ''));
    $now = aam_now();
    if ($id === '') {
        $email = strtolower(trim((string)($p['email'] ?? '')));
        $pw = (string)($p['password'] ?? '');
        $role = strtolower(trim((string)($p['role'] ?? 'sales')));
        if ($email === '' || strlen($pw) < 10) {
            throw new InvalidArgumentException('Valid email and password (min 10 chars) are required.');
        }
        if (!in_array($role, ['owner','manager','sales','finance','logistics'], true)) {
            throw new InvalidArgumentException('Invalid role.');
        }
        $nid = aam_uid('STF');
        $pdo->prepare('INSERT INTO staff (id, name, email, phone, role, department, status, password_hash, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, "Active", ?, ?, ?)')
            ->execute([$nid, trim((string)($p['name'] ?? $p['full_name'] ?? $email)), $email, trim((string)($p['phone'] ?? '')), $role, trim((string)($p['department'] ?? '')), password_hash($pw, PASSWORD_DEFAULT), $now, $now]);
        aam_log_audit($pdo, 'Staff', 'Staff Created', 'staff', $nid, "Created {$role}: {$email}", $actor);
        return ['id' => $nid];
    }
    $sets = [];
    $params = [];
    if (array_key_exists('name', $p) || array_key_exists('full_name', $p)) {
        $sets[] = 'name = ?';
        $params[] = trim((string)($p['name'] ?? $p['full_name']));
    }
    foreach (['phone','department'] as $k) {
        if (array_key_exists($k, $p)) { $sets[] = "`{$k}` = ?"; $params[] = trim((string)$p[$k]); }
    }
    if (array_key_exists('role', $p)) {
        $r = strtolower(trim((string)$p['role']));
        if (!in_array($r, ['owner','manager','sales','finance','logistics'], true)) throw new InvalidArgumentException('Invalid role.');
        $sets[] = 'role = ?';
        $params[] = $r;
    }
    if (array_key_exists('status', $p) || array_key_exists('active', $p)) {
        $st = isset($p['status']) ? ((string)$p['status'] === 'Inactive' ? 'Inactive' : 'Active') : (!empty($p['active']) ? 'Active' : 'Inactive');
        $sets[] = 'status = ?';
        $params[] = $st;
        if ($st === 'Inactive') {
            $pdo->prepare('UPDATE sessions SET revoked_at = ? WHERE staff_id = ? AND revoked_at IS NULL')->execute([$now, $id]);
        }
    }
    if (!empty($p['password']) && strlen((string)$p['password']) >= 10) {
        $sets[] = 'password_hash = ?';
        $params[] = password_hash((string)$p['password'], PASSWORD_DEFAULT);
    }
    if ($sets) {
        $sets[] = 'updated_at = ?';
        $params[] = $now;
        $params[] = $id;
        $pdo->prepare('UPDATE staff SET ' . implode(', ', $sets) . ' WHERE id = ?')->execute($params);
        aam_log_audit($pdo, 'Staff', 'Staff Updated', 'staff', $id, 'Updated staff account', $actor);
    }
    return ['id' => $id, 'updated' => true];
}

function aam_mfa_setup(PDO $pdo, array $p, array $actor): array
{
    $action = strtolower(trim((string)($p['action'] ?? 'generate')));
    $now = aam_now();
    $st = $pdo->prepare('SELECT mfa_secret, mfa_enabled, email FROM staff WHERE id = ?');
    $st->execute([$actor['id']]);
    $row = $st->fetch();
    if (!$row) throw new InvalidArgumentException('Staff account not found.');

    if ($action === 'disable') {
        $code = trim((string)($p['code'] ?? ''));
        if ((int)$row['mfa_enabled'] === 1 && !aam_totp_verify((string)$row['mfa_secret'], $code)) {
            throw new InvalidArgumentException('Valid current TOTP code required to disable MFA.');
        }
        $pdo->prepare('UPDATE staff SET mfa_enabled = 0, mfa_secret = "", updated_at = ? WHERE id = ?')->execute([$now, $actor['id']]);
        aam_log_audit($pdo, 'Auth', 'MFA Disabled', 'staff', $actor['id'], 'Disabled TOTP 2FA', $actor);
        return ['mfa_enabled' => false];
    }

    if ($action === 'enable' || $action === 'verify') {
        $secret = trim((string)($p['secret'] ?? $row['mfa_secret'] ?? ''));
        $code = trim((string)($p['code'] ?? ''));
        if ($secret === '' || !aam_totp_verify($secret, $code)) {
            throw new InvalidArgumentException('Invalid TOTP verification code.');
        }
        $pdo->prepare('UPDATE staff SET mfa_enabled = 1, mfa_secret = ?, updated_at = ? WHERE id = ?')->execute([$secret, $now, $actor['id']]);
        aam_log_audit($pdo, 'Auth', 'MFA Enabled', 'staff', $actor['id'], 'Enabled TOTP 2FA', $actor);
        return ['mfa_enabled' => true];
    }

    // Generate a fresh Base32 secret (20 random bytes -> 32 chars)
    $alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
    $secret = '';
    $bytes = random_bytes(20);
    for ($i = 0; $i < 20; $i++) {
        $secret .= $alphabet[ord($bytes[$i]) & 31];
    }
    $pdo->prepare('UPDATE staff SET mfa_secret = ?, updated_at = ? WHERE id = ?')->execute([$secret, $now, $actor['id']]);
    $issuer = rawurlencode('Abbasi Auto Machinery CRM');
    $acct = rawurlencode((string)$row['email']);
    $otpauth = "otpauth://totp/{$issuer}:{$acct}?secret={$secret}&issuer={$issuer}&digits=6&period=30";
    return ['secret' => $secret, 'otpauth_url' => $otpauth, 'mfa_enabled' => (bool)$row['mfa_enabled']];
}

function aam_merge_customers(PDO $pdo, array $p, array $actor): array
{
    $primaryId = trim((string)($p['primary_id'] ?? $p['target_id'] ?? ''));
    $dupId = trim((string)($p['duplicate_id'] ?? $p['source_id'] ?? ''));
    if ($primaryId === '' || $dupId === '' || $primaryId === $dupId) {
        throw new InvalidArgumentException('Distinct primary_id and duplicate_id are required.');
    }
    $pdo->beginTransaction();
    try {
        $c1 = $pdo->prepare('SELECT * FROM customers WHERE id = ? FOR UPDATE');
        $c1->execute([$primaryId]);
        $primary = $c1->fetch();
        $c2 = $pdo->prepare('SELECT * FROM customers WHERE id = ? FOR UPDATE');
        $c2->execute([$dupId]);
        $dup = $c2->fetch();
        if (!$primary || !$dup) {
            throw new InvalidArgumentException('One or both customers were not found.');
        }
        $now = aam_now();
        foreach (['contacts','inquiries','deals','tasks','communications','quotes','orders','invoices','payments','shipments','documents','stock_holds','sourcing_requests'] as $tbl) {
            $pdo->prepare("UPDATE `{$tbl}` SET customer_id = ? WHERE customer_id = ?")->execute([$primaryId, $dupId]);
        }
        $note = trim((string)$primary['notes'] . "\n[Merged from {$dup['customer_code']} ({$dup['name']}) on {$now}]");
        $pdo->prepare('UPDATE customers SET notes = ?, updated_at = ? WHERE id = ?')->execute([$note, $now, $primaryId]);
        $pdo->prepare('UPDATE customers SET is_archived = 1, updated_at = ? WHERE id = ?')->execute([$now, $dupId]);
        aam_log_audit($pdo, 'Customer', 'Customers Merged', 'customer', $primaryId, "Merged {$dup['customer_code']} into {$primary['customer_code']}", $actor);
        $pdo->commit();
        return ['primary_id' => $primaryId, 'archived_duplicate_id' => $dupId, 'merged' => true];
    } catch (Throwable $e) {
        $pdo->rollBack();
        throw $e;
    }
}

function aam_list_backups(): array
{
    $dir = rtrim(aam_config()['storage_dir'], '/\\') . '/backups';
    if (!is_dir($dir)) return ['items' => []];
    $items = [];
    foreach (glob($dir . '/*.sql') ?: [] as $f) {
        $items[] = [
            'name' => basename($f),
            'size_bytes' => filesize($f),
            'created_at' => gmdate('Y-m-d\TH:i:s\Z', filemtime($f) ?: time()),
        ];
    }
    usort($items, fn($a, $b) => strcmp($b['created_at'], $a['created_at']));
    return ['items' => $items];
}

function aam_create_backup(PDO $pdo, array $actor): array
{
    $dir = rtrim(aam_config()['storage_dir'], '/\\') . '/backups';
    if (!is_dir($dir)) mkdir($dir, 0750, true);
    $fname = 'aam_backup_' . gmdate('Ymd_His') . '.sql';
    $path = $dir . '/' . $fname;

    $fh = fopen($path, 'wb');
    if (!$fh) throw new RuntimeException('Unable to write backup file.');
    fwrite($fh, "-- Abbasi Auto Machinery CRM Logical SQL Backup\n-- Generated: " . aam_now() . "\nSET NAMES utf8mb4;\nSET FOREIGN_KEY_CHECKS=0;\n\n");
    $tables = $pdo->query('SHOW TABLES')->fetchAll(PDO::FETCH_COLUMN);
    foreach ($tables as $tbl) {
        $rows = $pdo->query("SELECT * FROM `{$tbl}`")->fetchAll();
        if (!$rows) continue;
        $cols = array_keys($rows[0]);
        $colSql = implode(', ', array_map(fn($c) => "`{$c}`", $cols));
        foreach ($rows as $r) {
            $vals = [];
            foreach ($cols as $c) {
                $v = $r[$c];
                $vals[] = $v === null ? 'NULL' : $pdo->quote((string)$v);
            }
            fwrite($fh, "INSERT IGNORE INTO `{$tbl}` ({$colSql}) VALUES (" . implode(', ', $vals) . ");\n");
        }
        fwrite($fh, "\n");
    }
    fwrite($fh, "SET FOREIGN_KEY_CHECKS=1;\n");
    fclose($fh);

    aam_log_audit($pdo, 'System', 'Backup Created', 'backup', $fname, "Created logical SQL backup {$fname}", $actor);
    return ['name' => $fname, 'size_bytes' => filesize($path), 'created_at' => aam_now()];
}

function aam_import_legacy_json(PDO $pdo, array $p, array $actor): array
{
    $invItems = $p['inventory'] ?? [];
    $company = $p['company'] ?? null;
    $importedInv = 0;
    $now = aam_now();
    $pdo->beginTransaction();
    try {
        if (is_array($invItems)) {
            foreach ($invItems as $row) {
                if (is_array($row) && isset($row[1])) {
                    // Legacy VR array format from index.html/LocalStorage
                    $id = (string)$row[0];
                    $stock = (string)$row[1];
                    $make = (string)$row[2];
                    $model = (string)$row[3];
                    $year = (int)$row[4];
                    $origin = (string)($row[13] ?? 'Japan');
                    $cat = (string)($row[14] ?? 'cars');
                    $status = (string)($row[15] ?? 'Available');
                    $desc = (string)($row[16] ?? '');
                } elseif (is_array($row) && !empty($row['stock_id'])) {
                    $id = (string)($row['id'] ?? aam_uid('VEH'));
                    $stock = (string)$row['stock_id'];
                    $make = (string)($row['make'] ?? '');
                    $model = (string)($row['model'] ?? '');
                    $year = (int)($row['year'] ?? 0);
                    $origin = (string)($row['origin'] ?? 'Japan');
                    $cat = (string)($row['category'] ?? 'cars');
                    $status = (string)($row['status'] ?? 'Available');
                    $desc = (string)($row['description'] ?? '');
                } else {
                    continue;
                }
                if (!in_array($status, ['Available','On Hold','Reserved','Sold','New Arrival'], true)) $status = 'Available';
                $pdo->prepare(
                    'INSERT IGNORE INTO inventory (id, stock_id, category, make, model, year, origin, status, is_published, image, images_json, description, sale_price_usd, created_at, updated_at)
                     VALUES (?, ?, ?, ?, ?, ?, ?, ?, 1, "hero.jpg", "[]", ?, 0.00, ?, ?)'
                )->execute([$id, $stock, $cat, $make, $model, $year, $origin, $status, $desc, $now, $now]);
                $importedInv += $pdo->query('SELECT ROW_COUNT()')->fetchColumn() > 0 ? 1 : 0;
            }
        }
        if (is_array($company) && $company) {
            aam_save_company_settings($pdo, $company, $actor);
        }
        aam_log_audit($pdo, 'Migration', 'Legacy Import', 'migration', 'legacy', "Imported {$importedInv} legacy inventory item(s)", $actor);
        $pdo->commit();
        return ['imported_inventory' => $importedInv, 'company_updated' => is_array($company) && !empty($company)];
    } catch (Throwable $e) {
        $pdo->rollBack();
        throw $e;
    }
}

function aam_export_csv(PDO $pdo, string $kind): void
{
    $allowed = [
        'customers' => 'SELECT id, customer_code, name, company_name, email, phone, country, created_at FROM customers ORDER BY created_at DESC',
        'leads' => 'SELECT id, ref_no, customer_name, email, phone, country, vehicle_label, status, created_at FROM inquiries ORDER BY created_at DESC',
        'inventory' => 'SELECT id, stock_id, make, model, year, category, status, sale_price_usd, created_at FROM inventory ORDER BY created_at DESC',
        'orders' => 'SELECT id, order_no, customer_id, trade_terms, total_usd, status, created_at FROM orders ORDER BY created_at DESC',
        'payments' => 'SELECT id, payment_ref, order_id, invoice_id, amount_usd, method, status, created_at FROM payments ORDER BY created_at DESC',
        'expenses' => 'SELECT id, order_id, category, amount_original, currency_original, fx_rate, amount_usd, created_at FROM expenses ORDER BY created_at DESC',
        'audit' => 'SELECT id, created_at, actor_name, actor_role, category, action, entity_type, entity_id, summary FROM audit_events ORDER BY created_at DESC',
    ];
    if (!isset($allowed[$kind])) throw new InvalidArgumentException('Unknown export type.');
    $rows = $pdo->query($allowed[$kind])->fetchAll();
    header('Content-Type: text/csv; charset=utf-8');
    header('Content-Disposition: attachment; filename="aam_' . $kind . '_' . gmdate('Ymd') . '.csv"');
    $out = fopen('php://output', 'w');
    if ($rows) {
        fputcsv($out, array_keys($rows[0]));
        foreach ($rows as $row) {
            fputcsv($out, array_map('aam_csv_safe', array_values($row)));
        }
    }
    fclose($out);
    exit;
}

function aam_update_shipment(PDO $pdo, string $id, array $p, array $actor): array
{
    $sets = [];
    $params = [];
    foreach (['vessel_name','carrier','booking_ref','etd','eta','bl_no','status','dhl_tracking'] as $k) {
        if (array_key_exists($k, $p)) { $sets[] = "`{$k}` = ?"; $params[] = trim((string)$p[$k]); }
    }
    if ($sets) {
        $sets[] = 'updated_at = ?';
        $params[] = aam_now();
        $params[] = $id;
        $pdo->prepare('UPDATE shipments SET ' . implode(', ', $sets) . ' WHERE id = ?')->execute($params);
        aam_log_audit($pdo, 'Logistics', 'Shipment Updated', 'shipment', $id, 'Updated shipment fields/status', $actor);
    }
    return ['id' => $id, 'updated' => true];
}

function aam_release_bl(PDO $pdo, string $id, array $actor): array
{
    $st = $pdo->prepare('SELECT * FROM shipments WHERE id = ?');
    $st->execute([$id]);
    $sh = $st->fetch();
    if (!$sh) throw new InvalidArgumentException('Shipment not found.');
    $now = aam_now();
    $pdo->prepare('UPDATE shipments SET bl_released_at = ?, updated_at = ? WHERE id = ?')->execute([$now, $now, $id]);
    aam_log_audit($pdo, 'Logistics', 'B/L Released', 'shipment', $id, "Released B/L for {$sh['shipment_ref']}", $actor);
    return ['id' => $id, 'bl_released_at' => $now];
}

function aam_download_document(PDO $pdo, string $id, array $actor): void
{
    $st = $pdo->prepare('SELECT * FROM documents WHERE id = ?');
    $st->execute([$id]);
    $doc = $st->fetch();
    if (!$doc) { http_response_code(404); exit('Not found'); }
    $path = rtrim(aam_config()['storage_dir'], '/\\') . '/private_files/' . basename($doc['stored_name']);
    if (!is_file($path)) { http_response_code(404); exit('File missing'); }
    aam_log_audit($pdo, 'Document', 'Document Downloaded', 'document', $id, "Downloaded {$doc['file_name']}", $actor);
    header('Content-Type: ' . ($doc['mime_type'] ?: 'application/octet-stream'));
    header('Content-Disposition: attachment; filename="' . basename($doc['file_name']) . '"');
    header('Content-Length: ' . filesize($path));
    readfile($path);
    exit;
}

function aam_analytics_report(PDO $pdo): array
{
    $fin = aam_financial_summary($pdo);
    $byCountry = $pdo->query(
        'SELECT COALESCE(NULLIF(c.country,""), "Unknown") AS country, COUNT(o.id) AS orders, COALESCE(SUM(o.total_usd),0) AS sales_usd
         FROM orders o LEFT JOIN customers c ON c.id = o.customer_id
         GROUP BY country ORDER BY sales_usd DESC'
    )->fetchAll();
    $byStaff = $pdo->query(
        'SELECT COALESCE(s.name, "Unassigned") AS staff_name, COUNT(d.id) AS deals, COALESCE(SUM(d.expected_value_usd),0) AS pipeline_usd
         FROM deals d LEFT JOIN staff s ON s.id = d.assigned_staff_id
         GROUP BY staff_name ORDER BY pipeline_usd DESC'
    )->fetchAll();
    return [
        'financial' => $fin,
        'monthly' => $fin['monthly'] ?? [],
        'by_country' => $byCountry,
        'by_staff' => $byStaff,
    ];
}

function aam_render_print_document(PDO $pdo, string $kind, string $id): string
{
    $esc = fn($v) => htmlspecialchars((string)$v, ENT_QUOTES, 'UTF-8');
    $company = aam_get_company_settings($pdo);
    if ($kind === 'quote') {
        $doc = aam_get_quote($pdo, $id);
        $title = 'QUOTATION';
        $ref = $doc['quote_no'] . ' v' . $doc['version'];
        $lines = $doc['lines'] ?? [];
        $bank = !empty($doc['bank_snapshot_json']) ? (json_decode((string)$doc['bank_snapshot_json'], true) ?: $company) : $company;
        $custName = $doc['customer_name'] ?? '';
        $custCountry = $doc['customer_country'] ?? '';
        $custEmail = $doc['customer_email'] ?? '';
        $total = $doc['total_usd'];
        $terms = $doc['trade_terms'];
    } else {
        $st = $pdo->prepare('SELECT i.*, c.name AS customer_name, c.country AS customer_country, c.email AS customer_email FROM invoices i LEFT JOIN customers c ON c.id = i.customer_id WHERE i.id = ?');
        $st->execute([$id]);
        $doc = $st->fetch();
        if (!$doc) throw new InvalidArgumentException('Invoice not found.');
        $ls = $pdo->prepare('SELECT * FROM invoice_lines WHERE invoice_id = ? ORDER BY sort_order ASC');
        $ls->execute([$id]);
        $lines = $ls->fetchAll();
        $bank = !empty($doc['bank_snapshot_json']) ? (json_decode((string)$doc['bank_snapshot_json'], true) ?: $company) : $company;
        $custSnap = !empty($doc['customer_snapshot_json']) ? (json_decode((string)$doc['customer_snapshot_json'], true) ?: []) : [];
        $title = strtoupper((string)$doc['invoice_type']) . ' INVOICE';
        $ref = $doc['invoice_no'];
        $custName = $custSnap['name'] ?? ($doc['customer_name'] ?? '');
        $custCountry = $custSnap['country'] ?? ($doc['customer_country'] ?? '');
        $custEmail = $custSnap['email'] ?? ($doc['customer_email'] ?? '');
        $total = $doc['total_usd'];
        $terms = $doc['notes'] ?: ($company['invoice_terms'] ?? '');
    }

    $rowsHtml = '';
    foreach ($lines as $ln) {
        $rowsHtml .= '<tr><td>' . $esc($ln['line_type']) . '</td><td>' . $esc($ln['description']) . '</td><td style="text-align:right">' . $esc($ln['quantity']) . '</td><td style="text-align:right">USD ' . $esc(number_format((float)$ln['unit_price_usd'], 2)) . '</td><td style="text-align:right">USD ' . $esc(number_format((float)$ln['total_usd'], 2)) . '</td></tr>';
    }
    if ($rowsHtml === '') {
        $rowsHtml = '<tr><td colspan="4">Total Amount</td><td style="text-align:right">USD ' . $esc(number_format((float)$total, 2)) . '</td></tr>';
    }
    return '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>' . $esc($title . ' ' . $ref) . '</title>'
        . '<style>body{font-family:Segoe UI,Arial,sans-serif;color:#0f172a;margin:32px;max-width:860px}header{display:flex;justify-content:space-between;border-bottom:3px solid #f5c518;padding-bottom:14px;margin-bottom:20px}h1{margin:0;color:#0a192f;font-size:22px}.badge{background:#0a192f;color:#f5c518;padding:4px 10px;border-radius:4px;font-weight:700}table{width:100%;border-collapse:collapse;margin:18px 0}th,td{border:1px solid #cbd5e1;padding:8px 10px;font-size:13px}th{background:#0a192f;color:#fff;text-align:left}.tot{text-align:right;font-size:16px;font-weight:700}.box{background:#f8fafc;border:1px solid #cbd5e1;padding:12px;border-radius:6px;margin-top:16px;font-size:12px}</style></head><body>'
        . '<header><div><h1>' . $esc($company['name']) . '</h1><div>' . $esc($company['legal']) . ' · ' . $esc($company['address']) . '</div><div>Tel: ' . $esc($company['phone']) . ' · ' . $esc($company['email']) . '</div></div><div><span class="badge">' . $esc($title) . '</span><div style="margin-top:8px;font-weight:700">' . $esc($ref) . '</div></div></header>'
        . '<div><strong>Bill To:</strong> ' . $esc($custName) . ($custCountry ? ' (' . $esc($custCountry) . ')' : '') . ($custEmail ? ' · ' . $esc($custEmail) : '') . '</div>'
        . '<table><thead><tr><th>Type</th><th>Description</th><th>Qty</th><th>Unit Price</th><th>Amount</th></tr></thead><tbody>' . $rowsHtml . '</tbody></table>'
        . '<div class="tot">Total: USD ' . $esc(number_format((float)$total, 2)) . '</div>'
        . '<div class="box"><strong>Bank Details:</strong> ' . $esc($bank['bank_name'] ?? '') . ' · Branch: ' . $esc($bank['bank_branch'] ?? '') . ' · SWIFT: ' . $esc($bank['bank_swift'] ?? '') . ' · Account: ' . $esc($bank['bank_account_name'] ?? '') . ' ' . $esc($bank['bank_account_number'] ?? '') . '</div>'
        . '<div class="box"><strong>Terms:</strong> ' . $esc($terms) . '</div>'
        . '<p style="margin-top:20px"><button onclick="window.print()">Print Document</button></p></body></html>';
}
