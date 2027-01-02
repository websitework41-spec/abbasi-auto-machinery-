<?php
declare(strict_types=1);

function aam_norm_email(string $e): string { return strtolower(trim($e)); }
function aam_norm_phone(string $p): string { return preg_replace('/\D+/', '', $p); }

function aam_submit_public_inquiry(PDO $pdo, array $p): array
{
    $name = trim((string)($p['name'] ?? $p['Name'] ?? ''));
    $email = trim((string)($p['email'] ?? $p['Email'] ?? ''));
    $phone = trim((string)($p['phone'] ?? $p['Phone'] ?? $p['WhatsApp'] ?? ''));
    if ($name === '' || ($email === '' && $phone === '')) {
        throw new InvalidArgumentException('Name and email or phone are required.');
    }
    $idem = trim((string)($p['idempotency_key'] ?? ''));
    if ($idem !== '') {
        $st = $pdo->prepare('SELECT * FROM inquiries WHERE idempotency_key = ?');
        $st->execute([$idem]);
        if ($dup = $st->fetch()) {
            return ['success' => true, 'id' => $dup['id'], 'ref_no' => $dup['ref_no'], 'duplicate_retry' => true];
        }
    }
    $emailNorm = aam_norm_email($email);
    $phoneNorm = aam_norm_phone($phone);
    $matchedId = null;
    if ($emailNorm !== '' || $phoneNorm !== '') {
        $st = $pdo->prepare('SELECT id FROM customers WHERE is_archived = 0 AND ((? != "" AND email_norm = ?) OR (? != "" AND phone_norm = ?)) LIMIT 1');
        $st->execute([$emailNorm, $emailNorm, $phoneNorm, $phoneNorm]);
        $matchedId = $st->fetchColumn() ?: null;
    }
    $stockId = trim((string)($p['stock_id'] ?? $p['StockID'] ?? ''));
    $invId = null;
    $vehicleLabel = trim((string)($p['vehicle_label'] ?? $p['Requirement'] ?? $stockId));
    if ($stockId !== '') {
        $vs = $pdo->prepare('SELECT id, year, make, model FROM inventory WHERE stock_id = ?');
        $vs->execute([$stockId]);
        if ($vr = $vs->fetch()) {
            $invId = $vr['id'];
            $vehicleLabel = "{$vr['year']} {$vr['make']} {$vr['model']} ({$stockId})";
        }
    }
    $id = aam_uid('INQ');
    $ref = 'AAM-INQ-' . strtoupper(substr(bin2hex(random_bytes(4)), 0, 6));
    $now = aam_now();
    $pdo->prepare(
        'INSERT INTO inquiries
         (id, ref_no, idempotency_key, source, kind, matched_customer_id, priority, status, customer_name, company_name, email, email_norm, phone, phone_norm, country, port, stock_id, inventory_id, desired_quantity, trade_terms, vehicle_label, message, created_at, updated_at)
         VALUES (?, ?, ?, "Website", "website", ?, "Warm", "New", ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
    )->execute([
        $id, $ref, $idem !== '' ? $idem : null, $matchedId, $name,
        trim((string)($p['company_name'] ?? '')), $email, $emailNorm, $phone, $phoneNorm,
        trim((string)($p['country'] ?? $p['Country'] ?? '')),
        trim((string)($p['port'] ?? $p['Port'] ?? '')),
        $stockId, $invId, max(1, (int)($p['quantity'] ?? $p['Quantity'] ?? 1)),
        trim((string)($p['trade_terms'] ?? $p['TradeTerms'] ?? 'FOB')),
        $vehicleLabel, trim((string)($p['message'] ?? $p['Message'] ?? '')), $now, $now,
    ]);
    aam_log_audit($pdo, 'Lead', 'Public Inquiry Submitted', 'inquiry', $id, "Inquiry {$ref} from {$name}", null);
    return ['success' => true, 'id' => $id, 'ref_no' => $ref, 'status' => 'New', 'duplicate_retry' => false];
}

function aam_list_leads(PDO $pdo, array $qs, array $user): array
{
    $where = ['1=1'];
    $params = [];
    if ($user['role'] === 'sales') {
        $where[] = '(i.assigned_staff_id = ? OR i.assigned_staff_id IS NULL)';
        $params[] = $user['id'];
    }
    if (!empty($qs['unassigned'])) $where[] = '(i.assigned_staff_id IS NULL OR i.assigned_staff_id = "")';
    if (!empty($qs['status'])) { $where[] = 'i.status = ?'; $params[] = $qs['status']; }
    if (!empty($qs['priority'])) { $where[] = 'i.priority = ?'; $params[] = $qs['priority']; }
    if (!empty($qs['q'])) {
        $q = '%' . strtolower(trim((string)$qs['q'])) . '%';
        $where[] = '(LOWER(i.ref_no) LIKE ? OR LOWER(i.customer_name) LIKE ? OR LOWER(i.email) LIKE ? OR LOWER(i.phone) LIKE ? OR LOWER(i.country) LIKE ? OR LOWER(i.stock_id) LIKE ? OR LOWER(i.vehicle_label) LIKE ?)';
        array_push($params, $q, $q, $q, $q, $q, $q, $q);
    }
    $page = max(1, (int)($qs['page'] ?? 1));
    $perPage = min(100, max(1, (int)($qs['per_page'] ?? 25)));
    $offset = ($page - 1) * $perPage;
    $wSql = implode(' AND ', $where);
    $stCnt = $pdo->prepare("SELECT COUNT(*) FROM inquiries i WHERE {$wSql}");
    $stCnt->execute($params);
    $total = (int)$stCnt->fetchColumn();
    $st = $pdo->prepare(
        "SELECT i.*, s.name AS assigned_staff_name, c.name AS customer_record_name, c.customer_code,
                c.email AS matched_customer_email, c.phone AS matched_customer_phone
         FROM inquiries i
         LEFT JOIN staff s ON s.id = i.assigned_staff_id
         LEFT JOIN customers c ON c.id = COALESCE(i.customer_id, i.matched_customer_id)
         WHERE {$wSql} ORDER BY i.created_at DESC LIMIT {$perPage} OFFSET {$offset}"
    );
    $st->execute($params);
    return ['items' => $st->fetchAll(), 'total' => $total, 'page' => $page, 'per_page' => $perPage];
}

function aam_create_manual_lead(PDO $pdo, array $p, array $actor): array
{
    $name = trim((string)($p['customer_name'] ?? ''));
    if ($name === '') throw new InvalidArgumentException('Customer name is required.');
    $email = trim((string)($p['email'] ?? ''));
    $phone = trim((string)($p['phone'] ?? ''));
    $en = aam_norm_email($email);
    $pn = aam_norm_phone($phone);
    $matchedId = null;
    if ($en !== '' || $pn !== '') {
        $st = $pdo->prepare('SELECT id FROM customers WHERE is_archived = 0 AND ((? != "" AND email_norm = ?) OR (? != "" AND phone_norm = ?)) LIMIT 1');
        $st->execute([$en, $en, $pn, $pn]);
        $matchedId = $st->fetchColumn() ?: null;
    }
    $id = aam_uid('INQ');
    $ref = 'AAM-INQ-' . strtoupper(substr(bin2hex(random_bytes(4)), 0, 6));
    $now = aam_now();
    $assigned = $p['assigned_staff_id'] ?? $actor['id'];
    $pdo->prepare(
        'INSERT INTO inquiries (id, ref_no, source, kind, matched_customer_id, assigned_staff_id, priority, status, customer_name, company_name, email, email_norm, phone, phone_norm, country, port, stock_id, desired_quantity, trade_terms, vehicle_label, message, created_at, updated_at)
         VALUES (?, ?, ?, "manual", ?, ?, ?, "New", ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
    )->execute([
        $id, $ref, $p['source'] ?? 'Phone Call', $matchedId, $assigned ?: null, $p['priority'] ?? 'Warm',
        $name, $p['company_name'] ?? '', $email, $en, $phone, $pn,
        $p['country'] ?? '', $p['port'] ?? '', $p['stock_id'] ?? '',
        max(1, (int)($p['desired_quantity'] ?? 1)), $p['trade_terms'] ?? 'FOB',
        $p['vehicle_label'] ?? ($p['stock_id'] ?? 'Manual Lead'), $p['message'] ?? '', $now, $now,
    ]);
    aam_log_audit($pdo, 'Lead', 'Manual Lead Created', 'inquiry', $id, "Created {$ref} for {$name}", $actor);
    $st = $pdo->prepare('SELECT * FROM inquiries WHERE id = ?');
    $st->execute([$id]);
    return $st->fetch();
}

function aam_update_lead(PDO $pdo, string $id, array $p, array $actor): array
{
    $st = $pdo->prepare('SELECT * FROM inquiries WHERE id = ?');
    $st->execute([$id]);
    $lead = $st->fetch();
    if (!$lead) throw new InvalidArgumentException('Lead not found.');
    $assigned = array_key_exists('assigned_staff_id', $p) ? ($p['assigned_staff_id'] ?: null) : $lead['assigned_staff_id'];
    $status = $p['status'] ?? $lead['status'];
    $priority = $p['priority'] ?? $lead['priority'];
    $now = aam_now();
    $pdo->prepare('UPDATE inquiries SET assigned_staff_id = ?, status = ?, priority = ?, updated_at = ? WHERE id = ?')
        ->execute([$assigned, $status, $priority, $now, $id]);
    $action = ($assigned && $assigned !== $lead['assigned_staff_id']) ? 'Lead Assigned' : 'Lead Updated';
    aam_log_audit($pdo, 'Lead', $action, 'inquiry', $id, "{$lead['ref_no']} -> status={$status}, priority={$priority}", $actor);
    $st->execute([$id]);
    return $st->fetch();
}

function aam_convert_lead(PDO $pdo, string $id, array $p, array $actor): array
{
    $pdo->beginTransaction();
    try {
        $st = $pdo->prepare('SELECT * FROM inquiries WHERE id = ? FOR UPDATE');
        $st->execute([$id]);
        $lead = $st->fetch();
        if (!$lead) throw new InvalidArgumentException('Lead not found.');
        if ($lead['status'] === 'Converted') throw new InvalidArgumentException('Lead has already been converted to a deal.');
        $exD = $pdo->prepare('SELECT deal_no FROM deals WHERE inquiry_id = ? AND is_archived = 0');
        $exD->execute([$id]);
        if ($dRow = $exD->fetch()) throw new InvalidArgumentException("Lead is already linked to deal {$dRow['deal_no']}.");

        $createNew = !empty($p['create_new_customer']);
        $cid = $createNew ? null : (trim((string)($p['customer_id'] ?? '')) ?: ($lead['customer_id'] ?: $lead['matched_customer_id']));
        $now = aam_now();
        if ($cid) {
            $cs = $pdo->prepare('SELECT id, customer_code, name FROM customers WHERE id = ? AND is_archived = 0');
            $cs->execute([$cid]);
            $cust = $cs->fetch();
            if (!$cust) throw new InvalidArgumentException('Selected customer was not found.');
            $code = $cust['customer_code'];
            $cname = $cust['name'];
        } else {
            $cid = aam_uid('CUS');
            $code = 'AAM-C-' . strtoupper(substr(bin2hex(random_bytes(3)), 0, 5));
            $cname = $lead['customer_name'];
            $pdo->prepare(
                'INSERT INTO customers (id, customer_code, name, company_name, customer_type, email, email_norm, phone, phone_norm, country, default_port, assigned_staff_id, created_at, updated_at)
                 VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
            )->execute([
                $cid, $code, $cname, $lead['company_name'], $lead['company_name'] ? 'Company' : 'Individual',
                $lead['email'], $lead['email_norm'], $lead['phone'], $lead['phone_norm'],
                $lead['country'], $lead['port'], $lead['assigned_staff_id'] ?: $actor['id'], $now, $now,
            ]);
            aam_log_audit($pdo, 'Customer', 'Customer Created', 'customer', $cid, "Created customer {$code} ({$cname}) from {$lead['ref_no']}", $actor);
        }

        $did = aam_uid('DL');
        $dno = 'AAM-DL-' . strtoupper(substr(bin2hex(random_bytes(3)), 0, 6));
        $pdo->prepare(
            'INSERT INTO deals (id, deal_no, title, customer_id, inquiry_id, assigned_staff_id, stage, expected_value_usd, trade_terms, destination_port, last_activity_at, created_at, updated_at)
             VALUES (?, ?, ?, ?, ?, ?, "Contacted", ?, ?, ?, ?, ?, ?)'
        )->execute([
            $did, $dno, $p['deal_title'] ?? "{$lead['customer_name']} — {$lead['vehicle_label']}",
            $cid, $id, $lead['assigned_staff_id'] ?: $actor['id'],
            aam_usd($p['expected_value_usd'] ?? '0.00'),
            $lead['trade_terms'] ?: 'FOB', $lead['port'] ?: '', $now, $now, $now,
        ]);
        $pdo->prepare('UPDATE inquiries SET customer_id = ?, status = "Converted", updated_at = ? WHERE id = ?')->execute([$cid, $now, $id]);
        aam_log_audit($pdo, 'Lead', 'Lead Converted to Deal', 'deal', $did, "Converted {$lead['ref_no']} -> {$code}, {$dno}", $actor);
        $pdo->commit();
        return ['customer_id' => $cid, 'customer_code' => $code, 'customer_name' => $cname, 'deal_id' => $did, 'deal_no' => $dno];
    } catch (Throwable $e) {
        $pdo->rollBack();
        throw $e;
    }
}
