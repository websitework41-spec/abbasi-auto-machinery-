<?php
declare(strict_types=1);

function aam_create_shipment(PDO $pdo, array $p, array $actor): array
{
    $oid = trim((string)($p['order_id'] ?? ''));
    $os = $pdo->prepare('SELECT * FROM orders WHERE id = ?');
    $os->execute([$oid]);
    $ord = $os->fetch();
    if (!$ord) throw new InvalidArgumentException('Order not found.');
    if ($ord['status'] === 'Review Required' || (int)$ord['needs_review'] === 1) {
        throw new InvalidArgumentException('Order is flagged for review and cannot be shipped.');
    }
    $ps = $pdo->prepare('SELECT COALESCE(SUM(pa.amount_usd), 0) FROM payment_allocations pa JOIN invoices i ON i.id = pa.invoice_id WHERE i.order_id = ? AND pa.status = "Active"');
    $ps->execute([$oid]);
    $paid = aam_usd((string)$ps->fetchColumn());
    if (aam_cmp($paid, (string)$ord['total_usd']) < 0) {
        throw new InvalidArgumentException("Shipment blocked: 100% cleared payment required (Verified USD {$paid} / USD {$ord['total_usd']}).");
    }
    $id = aam_uid('SHP');
    $ref = 'AAM-SHP-' . strtoupper(substr(bin2hex(random_bytes(3)), 0, 6));
    $now = aam_now();
    $pdo->prepare(
        'INSERT INTO shipments (id, shipment_ref, order_id, customer_id, consignee_name, loading_port, destination_port, shipping_method, vessel_name, carrier, booking_ref, etd, eta, bl_no, status, created_by, created_at, updated_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "Inspection", ?, ?, ?)'
    )->execute([
        $id, $ref, $oid, $ord['customer_id'], $p['consignee_name'] ?? '',
        $ord['loading_port'], $ord['destination_port'], $ord['shipping_method'],
        $p['vessel_name'] ?? '', $p['carrier'] ?? '', $p['booking_ref'] ?? '',
        $p['etd'] ?? '', $p['eta'] ?? '', $p['bl_no'] ?? '', $actor['id'], $now, $now,
    ]);
    aam_log_audit($pdo, 'Logistics', 'Shipment Created', 'shipment', $id, "Created {$ref} for {$ord['order_no']}", $actor);
    return ['id' => $id, 'shipment_ref' => $ref];
}

function aam_save_private_document(PDO $pdo, array $p, array $actor): array
{
    $allowed = ['pdf','jpg','jpeg','png','csv','docx','xlsx','txt'];
    $fname = basename((string)($p['file_name'] ?? 'document.bin'));
    $ext = strtolower(pathinfo($fname, PATHINFO_EXTENSION));
    if (!in_array($ext, $allowed, true)) {
        throw new InvalidArgumentException('File type not permitted.');
    }
    $b64 = (string)($p['data'] ?? '');
    if (str_contains($b64, ',')) $b64 = explode(',', $b64, 2)[1];
    $raw = base64_decode($b64, true);
    if ($raw === false || strlen($raw) === 0 || strlen($raw) > 10 * 1024 * 1024) {
        throw new InvalidArgumentException('File size must be between 1 byte and 10 MB.');
    }
    $dir = rtrim(aam_config()['storage_dir'], '/\\') . '/private_files';
    if (!is_dir($dir)) mkdir($dir, 0750, true);
    $stored = bin2hex(random_bytes(16)) . '.' . $ext;
    file_put_contents($dir . '/' . $stored, $raw);
    $id = aam_uid('DOC');
    $now = aam_now();
    $pdo->prepare(
        'INSERT INTO documents (id, doc_type, title, version, customer_id, order_id, shipment_id, file_name, stored_name, mime_type, file_size, is_private, uploaded_by, created_at)
         VALUES (?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?)'
    )->execute([
        $id, $p['doc_type'] ?? 'Other', trim((string)($p['title'] ?? $fname)),
        $p['customer_id'] ?: null, $p['order_id'] ?: null, $p['shipment_id'] ?: null,
        $fname, $stored, $p['mime_type'] ?? 'application/octet-stream', strlen($raw), $actor['id'], $now,
    ]);
    aam_log_audit($pdo, 'Document', 'Document Uploaded', 'document', $id, "Uploaded private {$fname}", $actor);
    return ['id' => $id, 'file_name' => $fname, 'file_size' => strlen($raw)];
}
