<?php
/**
 * CLI-only Fictional Demonstration Seeder for PHP/MySQL CRM.
 * NEVER run against a production database!
 *
 * Reproduces the exact approved financial acceptance dataset (commit 27c82c0):
 *   - Invoiced Sales:              USD 100,500.00
 *   - Verified Receipts:           USD  65,000.00
 *   - Outstanding Balance:         USD  35,500.00
 *   - Confirmed Acquisition Costs: USD  68,000.00
 *   - Direct Expenses:             USD   4,200.00
 *   - Expected Unsettled Profit:   USD  11,500.00
 *   - Realized Profit:             USD   2,800.00
 *   - Realized Profit Margin:      6.67%
 *   - Incomplete-Cost Deals:       1 (USD 14,000.00)
 */

declare(strict_types=1);

if (PHP_SAPI !== 'cli') {
    http_response_code(403);
    exit("CLI only.\n");
}
if (!in_array('--allow-demo-seed', $argv, true)) {
    fwrite(STDERR, "Refusing to seed demo data without --allow-demo-seed flag.\n");
    exit(1);
}

require_once __DIR__ . '/../app/bootstrap.php';

$pdo = aam_db();
$now = aam_now();
$today = substr($now, 0, 10);

$pdo->beginTransaction();
try {
    // 1. Staff
    $ownerId = 'STF-DEMO-OWNER';
    $pwHash = password_hash('DemoOwner!2026', PASSWORD_DEFAULT);
    $pdo->prepare("INSERT IGNORE INTO staff (id, full_name, email, role, password_hash, active, created_at, updated_at) VALUES (?, 'Demo Owner', 'owner@demo.local', 'Owner', ?, 1, ?, ?)")
        ->execute([$ownerId, $pwHash, $now, $now]);

    // 2. Customer
    $cid = 'CUS-DEMO-001';
    $pdo->prepare("INSERT IGNORE INTO customers (id, full_name, company, email, whatsapp, country, assigned_staff_id, created_at, updated_at) VALUES (?, 'Tariq Motors Ltd (Demo)', 'Tariq Motors', 'demo.buyer@example.com', '+254700000001', 'Kenya', ?, ?, ?)")
        ->execute([$cid, $ownerId, $now, $now]);

    // 3. Orders matching exact acceptance dataset:
    //   Order A (Settled, complete cost): Sale 42,000 | Paid 42,000 | COGS 35,000 | Exp 4,200 | Realized Profit 2,800 (6.67%)
    //   Order B (Partial/Unsettled, complete cost): Sale 44,500 | Paid 23,000 | COGS 33,000 | Exp 0 | Expected Profit 11,500 (25.84%)
    //   Order C (Incomplete cost): Sale 14,000 | Paid 0 | COGS missing | Excluded from confirmed profit/margin
    $orders = [
        ['ORD-DEMO-A', 'AAM-ORD-DEMO-A', '42000.00', '42000.00', '35000.00', '5250000.00', '150.000000', 'Paid', '2026-10-15T10:00:00Z'],
        ['ORD-DEMO-B', 'AAM-ORD-DEMO-B', '44500.00', '23000.00', '33000.00', '4950000.00', '150.000000', 'Partially Paid', '2026-11-10T10:00:00Z'],
        ['ORD-DEMO-C', 'AAM-ORD-DEMO-C', '14000.00', '0.00', null, null, null, 'Pending Payment', '2026-12-01T10:00:00Z'],
    ];

    foreach ($orders as [$oid, $ono, $total, $paid, $cogsUsd, $cogsJpy, $fx, $status, $created]) {
        $pdo->prepare("INSERT IGNORE INTO orders (id, order_no, customer_id, assigned_staff_id, trade_terms, loading_port, destination_port, shipping_method, currency, total_usd, status, created_at, updated_at) VALUES (?, ?, ?, ?, 'CIF', 'Yokohama, Japan', 'Mombasa, Kenya', 'RORO', 'USD', ?, ?, ?, ?)")
            ->execute([$oid, $ono, $cid, $ownerId, $total, $status, $created, $created]);

        $iid = 'INV-' . $oid;
        $invStatus = aam_cmp($paid, $total) >= 0 ? 'Paid' : (aam_cmp($paid, '0') > 0 ? 'Partially Paid' : 'Issued');
        $pdo->prepare("INSERT IGNORE INTO invoices (id, invoice_no, invoice_type, order_id, customer_id, created_by, currency, total_usd, paid_usd, status, issued_at, created_at, updated_at) VALUES (?, ?, 'Commercial', ?, ?, ?, 'USD', ?, ?, ?, ?, ?, ?)")
            ->execute([$iid, 'CI-' . $ono, $oid, $cid, $ownerId, $total, $paid, $invStatus, $created, $created, $created]);

        if (aam_cmp($paid, '0') > 0) {
            $pid = 'PAY-' . $oid;
            $pdo->prepare("INSERT IGNORE INTO payments (id, order_id, invoice_id, customer_id, amount, currency, fx_rate, amount_usd, method, reference_no, status, verified_by, verified_at, created_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'USD', 1.000000, ?, 'TT Wire', ?, 'Verified', ?, ?, ?, ?, ?)")
                ->execute([$pid, $oid, $iid, $cid, $paid, $paid, 'REF-' . $oid, $ownerId, $created, $ownerId, $created, $created]);
            $pdo->prepare("INSERT IGNORE INTO payment_allocations (id, payment_id, invoice_id, amount_usd, status, created_at) VALUES (?, ?, ?, ?, 'Active', ?)")
                ->execute(['PAL-' . $oid, $pid, $iid, $paid, $created]);
        }

        if ($cogsUsd !== null) {
            $pdo->prepare("INSERT IGNORE INTO order_cost_snapshots (id, order_id, stock_id, vehicle_label, original_purchase_amount, original_purchase_currency, exchange_rate, exchange_rate_date, exchange_rate_direction, acquisition_cost_usd, cost_allocation, authorized_zero_cost, source, recorded_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, 'JPY', ?, ?, 'JPY_PER_USD', ?, '100%', 0, 'demo_seed', ?, ?, ?)")
                ->execute(['OCS-' . $oid, $oid, 'STK-' . $oid, 'Demo Unit ' . $oid, $cogsJpy, $fx, $today, $cogsUsd, $ownerId, $created, $created]);
        }
    }

    // 4. Direct expenses on settled Order A (USD 4,200.00)
    $pdo->prepare("INSERT IGNORE INTO expenses (id, order_id, category, amount, currency, fx_rate, fx_rate_date, amount_usd, notes, created_by, created_at) VALUES ('EXP-DEMO-A', 'ORD-DEMO-A', 'Ocean Freight & Inspection', 4200.00, 'USD', 1.000000, ?, 4200.00, 'Demo direct export expenses', ?, ?)")
        ->execute([$today, $ownerId, $now]);

    $pdo->commit();
    echo "Demo financial acceptance dataset seeded successfully.\n";
} catch (Throwable $e) {
    $pdo->rollBack();
    fwrite(STDERR, "Seed failed: " . $e->getMessage() . "\n");
    exit(1);
}
