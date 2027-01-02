<?php
declare(strict_types=1);

const AAM_DEAL_STAGES = ['New','Contacted','Qualified','Quote Sent','PI Issued','Awaiting Payment','Paid','Shipping','Won','Lost'];

function aam_list_customers(PDO $pdo, array $qs, array $user): array
{
    $where = ['c.is_archived = 0'];
    $params = [];
    if ($user['role'] === 'sales') {
        $where[] = '(c.assigned_staff_id = ? OR c.assigned_staff_id IS NULL)';
        $params[] = $user['id'];
    }
    if (!empty($qs['q'])) {
        $q = '%' . strtolower(trim((string)$qs['q'])) . '%';
        $where[] = '(LOWER(c.name) LIKE ? OR LOWER(c.company_name) LIKE ? OR LOWER(c.customer_code) LIKE ? OR LOWER(c.email) LIKE ?)';
        array_push($params, $q, $q, $q, $q);
    }
    $st = $pdo->prepare(
        'SELECT c.*, s.name AS assigned_staff_name,
                (SELECT COUNT(*) FROM deals d WHERE d.customer_id = c.id AND d.is_archived = 0) AS deal_count,
                (SELECT COUNT(*) FROM orders o WHERE o.customer_id = c.id) AS order_count
         FROM customers c LEFT JOIN staff s ON s.id = c.assigned_staff_id
         WHERE ' . implode(' AND ', $where) . ' ORDER BY c.updated_at DESC LIMIT 200'
    );
    $st->execute($params);
    return ['items' => $st->fetchAll()];
}

function aam_create_customer(PDO $pdo, array $p, array $actor): array
{
    $name = trim((string)($p['name'] ?? ''));
    if ($name === '') throw new InvalidArgumentException('Customer name is required.');
    $id = aam_uid('CUS');
    $code = 'AAM-C-' . strtoupper(substr(bin2hex(random_bytes(3)), 0, 5));
    $email = trim((string)($p['email'] ?? ''));
    $phone = trim((string)($p['phone'] ?? ''));
    $now = aam_now();
    $pdo->prepare(
        'INSERT INTO customers (id, customer_code, name, company_name, customer_type, email, email_norm, phone, phone_norm, country, default_port, language, address, preferences, notes, assigned_staff_id, created_at, updated_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
    )->execute([
        $id, $code, $name, $p['company_name'] ?? '', $p['customer_type'] ?? 'Individual',
        $email, aam_norm_email($email), $phone, aam_norm_phone($phone),
        $p['country'] ?? '', $p['default_port'] ?? '', $p['language'] ?? 'English',
        $p['address'] ?? '', $p['preferences'] ?? '', $p['notes'] ?? '',
        $p['assigned_staff_id'] ?? $actor['id'], $now, $now,
    ]);
    aam_log_audit($pdo, 'Customer', 'Customer Created', 'customer', $id, "Created {$code} ({$name})", $actor);
    $st = $pdo->prepare('SELECT * FROM customers WHERE id = ?');
    $st->execute([$id]);
    return $st->fetch();
}

function aam_get_customer_profile(PDO $pdo, string $cid, array $user): array
{
    $st = $pdo->prepare('SELECT * FROM customers WHERE id = ?');
    $st->execute([$cid]);
    $cust = $st->fetch();
    if (!$cust) throw new InvalidArgumentException('Customer not found.');
    if ($user['role'] === 'sales' && !in_array($cust['assigned_staff_id'], [null, '', $user['id']], true)) {
        throw new RuntimeException('FORBIDDEN');
    }
    $fetch = function (string $sql, array $params) use ($pdo): array {
        $s = $pdo->prepare($sql);
        $s->execute($params);
        return $s->fetchAll();
    };
    $hideFin = $user['role'] === 'logistics';
    return [
        'customer' => $cust,
        'contacts' => $fetch('SELECT * FROM contacts WHERE customer_id = ? ORDER BY is_primary DESC, created_at ASC', [$cid]),
        'inquiries' => $fetch('SELECT * FROM inquiries WHERE customer_id = ? OR matched_customer_id = ? ORDER BY created_at DESC', [$cid, $cid]),
        'deals' => $fetch('SELECT d.*, s.name AS assigned_staff_name FROM deals d LEFT JOIN staff s ON s.id = d.assigned_staff_id WHERE d.customer_id = ? AND d.is_archived = 0 ORDER BY d.created_at DESC', [$cid]),
        'tasks' => $fetch('SELECT t.*, s.name AS assigned_to_name FROM tasks t LEFT JOIN staff s ON s.id = t.assigned_to WHERE t.customer_id = ? ORDER BY t.due_at ASC', [$cid]),
        'communications' => $fetch('SELECT m.*, s.name AS staff_name FROM communications m LEFT JOIN staff s ON s.id = m.staff_id WHERE m.customer_id = ? ORDER BY m.created_at DESC', [$cid]),
        'quotes' => $hideFin ? [] : $fetch('SELECT * FROM quotes WHERE customer_id = ? ORDER BY created_at DESC', [$cid]),
        'orders' => $fetch('SELECT * FROM orders WHERE customer_id = ? ORDER BY created_at DESC', [$cid]),
        'invoices' => $hideFin ? [] : $fetch('SELECT * FROM invoices WHERE customer_id = ? ORDER BY created_at DESC', [$cid]),
        'payments' => $hideFin ? [] : $fetch('SELECT * FROM payments WHERE customer_id = ? ORDER BY created_at DESC', [$cid]),
        'shipments' => $fetch('SELECT * FROM shipments WHERE customer_id = ? ORDER BY created_at DESC', [$cid]),
        'documents' => $fetch('SELECT id, doc_type, title, version, file_name, mime_type, file_size, verified_at, dispatched_at, created_at FROM documents WHERE customer_id = ? ORDER BY created_at DESC', [$cid]),
    ];
}

function aam_list_deals(PDO $pdo, array $qs, array $user): array
{
    $where = ['d.is_archived = 0'];
    $params = [];
    if ($user['role'] === 'sales') {
        $where[] = '(d.assigned_staff_id = ? OR d.assigned_staff_id IS NULL)';
        $params[] = $user['id'];
    }
    $st = $pdo->prepare(
        'SELECT d.*, c.name AS customer_name, s.name AS assigned_staff_name
         FROM deals d JOIN customers c ON c.id = d.customer_id LEFT JOIN staff s ON s.id = d.assigned_staff_id
         WHERE ' . implode(' AND ', $where) . ' ORDER BY d.updated_at DESC'
    );
    $st->execute($params);
    $deals = $st->fetchAll();
    foreach ($deals as &$dl) {
        $us = $pdo->prepare('SELECT du.*, i.stock_id, i.make, i.model, i.year, i.status AS inventory_status FROM deal_units du JOIN inventory i ON i.id = du.inventory_id WHERE du.deal_id = ?');
        $us->execute([$dl['id']]);
        $dl['units'] = $us->fetchAll();
    }
    return ['items' => $deals, 'stages' => AAM_DEAL_STAGES];
}

function aam_create_deal(PDO $pdo, array $p, array $actor): array
{
    $cid = trim((string)($p['customer_id'] ?? ''));
    $title = trim((string)($p['title'] ?? ''));
    if ($cid === '' || $title === '') throw new InvalidArgumentException('Customer and deal title are required.');
    $id = aam_uid('DL');
    $dno = 'AAM-DL-' . strtoupper(substr(bin2hex(random_bytes(3)), 0, 6));
    $now = aam_now();
    $stage = in_array($p['stage'] ?? '', AAM_DEAL_STAGES, true) && $p['stage'] !== 'Won' ? $p['stage'] : 'New';
    $pdo->prepare(
        'INSERT INTO deals (id, deal_no, title, customer_id, assigned_staff_id, stage, expected_value_usd, trade_terms, destination_port, last_activity_at, created_at, updated_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
    )->execute([$id, $dno, $title, $cid, $p['assigned_staff_id'] ?? $actor['id'], $stage, aam_usd($p['expected_value_usd'] ?? '0'), $p['trade_terms'] ?? 'FOB', $p['destination_port'] ?? '', $now, $now, $now]);
    aam_log_audit($pdo, 'Deal', 'Deal Created', 'deal', $id, "Created {$dno}: {$title}", $actor);
    $st = $pdo->prepare('SELECT * FROM deals WHERE id = ?');
    $st->execute([$id]);
    return $st->fetch();
}

function aam_transition_deal_stage(PDO $pdo, string $dealId, array $p, array $actor): array
{
    $newStage = (string)($p['stage'] ?? '');
    if (!in_array($newStage, AAM_DEAL_STAGES, true)) throw new InvalidArgumentException('Invalid deal stage.');
    $st = $pdo->prepare('SELECT * FROM deals WHERE id = ?');
    $st->execute([$dealId]);
    $deal = $st->fetch();
    if (!$deal) throw new InvalidArgumentException('Deal not found.');
    if ($newStage === 'Won') {
        $os = $pdo->prepare('SELECT id, total_usd FROM orders WHERE deal_id = ? AND status != "Cancelled"');
        $os->execute([$dealId]);
        $ords = $os->fetchAll();
        if (!$ords) throw new InvalidArgumentException('Cannot mark deal Won: an order and 100% verified USD T/T settlement are required.');
        foreach ($ords as $o) {
            $ps = $pdo->prepare('SELECT COALESCE(SUM(pa.amount_usd), 0) FROM payment_allocations pa JOIN invoices i ON i.id = pa.invoice_id WHERE i.order_id = ? AND pa.status = "Active"');
            $ps->execute([$o['id']]);
            if (aam_cmp((string)$ps->fetchColumn(), (string)$o['total_usd']) < 0) {
                throw new InvalidArgumentException('Cannot mark deal Won: verified full payment has not cleared.');
            }
        }
    }
    if ($newStage === 'Lost' && trim((string)($p['loss_reason'] ?? '')) === '') {
        throw new InvalidArgumentException('Please provide a loss reason when closing a deal as Lost.');
    }
    $now = aam_now();
    $pdo->prepare('UPDATE deals SET stage = ?, loss_reason = ?, won_at = ?, lost_at = ?, last_activity_at = ?, updated_at = ? WHERE id = ?')
        ->execute([$newStage, $p['loss_reason'] ?? $deal['loss_reason'], $newStage === 'Won' ? $now : $deal['won_at'], $newStage === 'Lost' ? $now : $deal['lost_at'], $now, $now, $dealId]);
    aam_log_audit($pdo, 'Deal', 'Deal Stage Changed', 'deal', $dealId, "{$deal['deal_no']}: {$deal['stage']} -> {$newStage}", $actor);
    $st->execute([$dealId]);
    return $st->fetch();
}

function aam_list_tasks(PDO $pdo, array $qs, array $user): array
{
    $where = ['1=1'];
    $params = [];
    if (!in_array($user['role'], ['owner','manager'], true)) {
        $where[] = 't.assigned_to = ?';
        $params[] = $user['id'];
    }
    $today = substr(aam_now(), 0, 10);
    if (($qs['bucket'] ?? '') === 'today') { $where[] = 't.status = "Open" AND SUBSTR(t.due_at,1,10) = ?'; $params[] = $today; }
    if (($qs['bucket'] ?? '') === 'overdue') { $where[] = 't.status = "Open" AND t.due_at < ?'; $params[] = aam_now(); }
    if (($qs['bucket'] ?? '') === 'upcoming') { $where[] = 't.status = "Open" AND SUBSTR(t.due_at,1,10) > ?'; $params[] = $today; }
    $st = $pdo->prepare('SELECT t.*, s.name AS assigned_to_name, c.name AS customer_name, d.deal_no FROM tasks t LEFT JOIN staff s ON s.id = t.assigned_to LEFT JOIN customers c ON c.id = t.customer_id LEFT JOIN deals d ON d.id = t.deal_id WHERE ' . implode(' AND ', $where) . ' ORDER BY t.due_at ASC');
    $st->execute($params);
    return ['items' => $st->fetchAll()];
}

function aam_create_task(PDO $pdo, array $p, array $actor): array
{
    $title = trim((string)($p['title'] ?? ''));
    $due = trim((string)($p['due_at'] ?? ''));
    if ($title === '' || $due === '') throw new InvalidArgumentException('Task title and due date/time are required.');
    $id = aam_uid('TSK');
    $now = aam_now();
    $assigned = $p['assigned_to'] ?? $actor['id'];
    $pdo->prepare(
        'INSERT INTO tasks (id, title, description, customer_id, deal_id, inquiry_id, assigned_to, created_by, priority, status, due_at, remind_at, created_at, updated_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, "Open", ?, ?, ?, ?)'
    )->execute([$id, $title, $p['description'] ?? '', $p['customer_id'] ?: null, $p['deal_id'] ?: null, $p['inquiry_id'] ?: null, $assigned, $actor['id'], $p['priority'] ?? 'Medium', $due, $due, $now, $now]);
    aam_log_audit($pdo, 'Task', 'Task Created', 'task', $id, "Created task '{$title}'", $actor);
    $st = $pdo->prepare('SELECT * FROM tasks WHERE id = ?');
    $st->execute([$id]);
    return $st->fetch();
}

function aam_complete_task(PDO $pdo, string $id, array $p, array $actor): array
{
    $st = $pdo->prepare('SELECT * FROM tasks WHERE id = ?');
    $st->execute([$id]);
    $t = $st->fetch();
    if (!$t) throw new InvalidArgumentException('Task not found.');
    $status = in_array($p['status'] ?? '', ['Open','Completed','Cancelled'], true) ? $p['status'] : 'Completed';
    $now = aam_now();
    $pdo->prepare('UPDATE tasks SET status = ?, completed_at = ?, completion_notes = ?, updated_at = ? WHERE id = ?')
        ->execute([$status, $status === 'Completed' ? $now : null, $p['completion_notes'] ?? '', $now, $id]);
    aam_log_audit($pdo, 'Task', $status === 'Completed' ? 'Task Completed' : "Task {$status}", 'task', $id, "{$t['title']}: {$t['status']} -> {$status}", $actor);
    $st->execute([$id]);
    return $st->fetch();
}
