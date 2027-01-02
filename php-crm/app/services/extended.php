<?php
/**
 * Extended CRM service helpers for full REST parity with crm/app.html.
 */
declare(strict_types=1);

function aam_get_company_settings(PDO $pdo, bool $publicOnly = false): array
{
    $row = $pdo->query('SELECT * FROM company_settings WHERE id = 1')->fetch() ?: [];
    if ($publicOnly) {
        return [
            'company_name' => $row['company_name'] ?? 'ABBASI TRADING LLC',
            'address' => $row['address'] ?? '',
            'phone' => $row['phone'] ?? '',
            'email' => $row['email'] ?? '',
            'whatsapp' => $row['whatsapp'] ?? '',
        ];
    }
    return $row;
}

function aam_save_company_settings(PDO $pdo, array $p, array $actor): array
{
    $allowed = ['company_name','address','phone','email','whatsapp','bank_name','bank_branch','bank_swift','bank_account_name','bank_account_number','bank_address','invoice_terms','quote_validity_days'];
    $sets = [];
    $params = [];
    foreach ($allowed as $k) {
        if (array_key_exists($k, $p)) {
            $sets[] = "`{$k}` = ?";
            $params[] = $k === 'quote_validity_days' ? max(1, (int)$p[$k]) : trim((string)$p[$k]);
        }
    }
    if ($sets) {
        $sets[] = 'updated_at = ?';
        $params[] = aam_now();
        $pdo->prepare('UPDATE company_settings SET ' . implode(', ', $sets) . ' WHERE id = 1')->execute($params);
        aam_log_audit($pdo, 'Settings', 'Company Settings Updated', 'settings', '1', 'Updated company/bank settings', $actor);
    }
    return aam_get_company_settings($pdo);
}

function aam_dashboard_summary(PDO $pdo, array $actor): array
{
    $canProfit = aam_has_permission($actor, 'reports.profit');
    $counts = [
        'total_customers' => (int)$pdo->query('SELECT COUNT(*) FROM customers')->fetchColumn(),
        'total_leads' => (int)$pdo->query('SELECT COUNT(*) FROM leads')->fetchColumn(),
        'new_leads' => (int)$pdo->query("SELECT COUNT(*) FROM leads WHERE status = 'New'")->fetchColumn(),
        'active_deals' => (int)$pdo->query("SELECT COUNT(*) FROM deals WHERE stage NOT IN ('Completed','Lost')")->fetchColumn(),
        'available_inventory' => (int)$pdo->query("SELECT COUNT(*) FROM inventory WHERE status = 'Available'")->fetchColumn(),
        'reserved_inventory' => (int)$pdo->query("SELECT COUNT(*) FROM inventory WHERE status = 'Reserved'")->fetchColumn(),
        'sold_inventory' => (int)$pdo->query("SELECT COUNT(*) FROM inventory WHERE status = 'Sold'")->fetchColumn(),
        'pending_shipments' => (int)$pdo->query("SELECT COUNT(*) FROM shipments WHERE status NOT IN ('Delivered','Cancelled')")->fetchColumn(),
        'overdue_tasks' => (int)$pdo->query("SELECT COUNT(*) FROM tasks WHERE status IN ('Open','In Progress') AND due_at != '' AND SUBSTR(due_at,1,10) < '" . gmdate('Y-m-d') . "'")->fetchColumn(),
    ];
    $res = ['counts' => $counts];
    if ($canProfit) {
        $res['financial'] = aam_financial_summary($pdo);
    }
    $res['recent_inquiries'] = $pdo->query('SELECT id, full_name, country, interested_vehicle, status, created_at FROM leads ORDER BY created_at DESC LIMIT 8')->fetchAll();
    $res['upcoming_shipments'] = $pdo->query("SELECT id, shipment_ref, destination_port, vessel_name, etd, eta, status FROM shipments WHERE status NOT IN ('Delivered','Cancelled') ORDER BY created_at DESC LIMIT 8")->fetchAll();
    return $res;
}

function aam_list_quotes(PDO $pdo): array
{
    $rows = $pdo->query(
        'SELECT q.*, c.full_name AS customer_name, c.country AS customer_country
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
    $st = $pdo->prepare('SELECT q.*, c.full_name AS customer_name, c.email AS customer_email, c.country AS customer_country FROM quotes q LEFT JOIN customers c ON c.id = q.customer_id WHERE q.id = ?');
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
        'SELECT o.*, c.full_name AS customer_name, c.country AS customer_country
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
    $iid = aam_uid('INV');
    $ino = 'CI-' . strtoupper(substr(bin2hex(random_bytes(3)), 0, 6));
    $now = aam_now();
    $pdo->prepare(
        'INSERT INTO invoices (id, invoice_no, invoice_type, order_id, quote_id, deal_id, customer_id, created_by, currency, total_usd, paid_usd, status, issued_at, created_at, updated_at)
         VALUES (?, ?, "Commercial", ?, ?, ?, ?, ?, "USD", ?, "0.00", "Issued", ?, ?, ?)'
    )->execute([$iid, $ino, $oid, $ord['quote_id'], $ord['deal_id'], $ord['customer_id'], $actor['id'], $ord['total_usd'], $now, $now, $now]);
    aam_log_audit($pdo, 'Invoice', 'Commercial Invoice Issued', 'invoice', $iid, "Issued {$ino} for {$ord['order_no']}", $actor);
    return ['invoice_id' => $iid, 'invoice_no' => $ino];
}

function aam_list_staff(PDO $pdo): array
{
    return ['items' => $pdo->query('SELECT id, full_name, email, role, phone, active, mfa_enabled, last_login_at, created_at FROM staff ORDER BY created_at DESC')->fetchAll()];
}

function aam_save_staff(PDO $pdo, array $p, array $actor): array
{
    $id = trim((string)($p['id'] ?? ''));
    $now = aam_now();
    if ($id === '') {
        $email = strtolower(trim((string)($p['email'] ?? '')));
        $pw = (string)($p['password'] ?? '');
        $role = (string)($p['role'] ?? 'Sales');
        if ($email === '' || strlen($pw) < 10) {
            throw new InvalidArgumentException('Valid email and password (min 10 chars) are required.');
        }
        if (!in_array($role, ['Owner','Manager','Sales','Finance','Logistics'], true)) {
            throw new InvalidArgumentException('Invalid role.');
        }
        $nid = aam_uid('STF');
        $pdo->prepare('INSERT INTO staff (id, full_name, email, role, phone, password_hash, active, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)')
            ->execute([$nid, trim((string)($p['full_name'] ?? $email)), $email, $role, trim((string)($p['phone'] ?? '')), password_hash($pw, PASSWORD_DEFAULT), $now, $now]);
        aam_log_audit($pdo, 'Staff', 'Staff Created', 'staff', $nid, "Created {$role}: {$email}", $actor);
        return ['id' => $nid];
    }
    $sets = [];
    $params = [];
    foreach (['full_name', 'role', 'phone'] as $k) {
        if (array_key_exists($k, $p)) { $sets[] = "`{$k}` = ?"; $params[] = trim((string)$p[$k]); }
    }
    if (array_key_exists('active', $p)) {
        $sets[] = 'active = ?';
        $params[] = (int)!empty($p['active']);
        if (empty($p['active'])) {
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

function aam_export_csv(PDO $pdo, string $kind): void
{
    $allowed = [
        'customers' => 'SELECT id, full_name, company, email, whatsapp, country, created_at FROM customers ORDER BY created_at DESC',
        'leads' => 'SELECT id, lead_ref, full_name, email, whatsapp, country, interested_vehicle, status, created_at FROM leads ORDER BY created_at DESC',
        'inventory' => 'SELECT id, stock_id, make, model, year, category, status, price_usd, created_at FROM inventory ORDER BY created_at DESC',
        'orders' => 'SELECT id, order_no, customer_id, trade_terms, total_usd, status, created_at FROM orders ORDER BY created_at DESC',
        'payments' => 'SELECT id, order_id, invoice_id, amount_usd, method, reference_no, status, created_at FROM payments ORDER BY created_at DESC',
        'expenses' => 'SELECT id, order_id, category, amount, currency, fx_rate, amount_usd, created_at FROM expenses ORDER BY created_at DESC',
        'audit' => 'SELECT id, created_at, actor_name, actor_role, module, action, entity_type, entity_id, summary FROM audit_events ORDER BY created_at DESC',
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
    foreach (['vessel_name','carrier','booking_ref','etd','eta','bl_no','status','courier_tracking','notes'] as $k) {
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
    $pdo->prepare('UPDATE shipments SET bl_released_at = ?, bl_released_by = ?, updated_at = ? WHERE id = ?')
        ->execute([$now, $actor['id'], $now, $id]);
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
        'SELECT COALESCE(s.full_name, "Unassigned") AS staff_name, COUNT(d.id) AS deals, COALESCE(SUM(d.expected_value_usd),0) AS pipeline_usd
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
