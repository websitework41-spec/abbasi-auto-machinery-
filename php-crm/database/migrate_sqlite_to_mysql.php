<?php
/**
 * SQLite -> MySQL/MariaDB Migration & Reconciliation Utility (CLI only).
 *
 * Usage:
 *   php migrate_sqlite_to_mysql.php /path/to/storage/crm.db [--dry-run]
 *
 * Preserves IDs, stock references, order numbers, invoice numbers, and relationships.
 * Flags any legacy orders without verifiable acquisition cost snapshots for Owner review
 * (never silently substitutes current inventory costs or hardcoded exchange rates).
 */

declare(strict_types=1);

if (PHP_SAPI !== 'cli') {
    http_response_code(403);
    exit("CLI only.\n");
}

require_once __DIR__ . '/../app/bootstrap.php';

$args = array_slice($argv, 1);
$dryRun = in_array('--dry-run', $args, true);
$sqlitePath = '';
foreach ($args as $a) {
    if ($a !== '--dry-run') { $sqlitePath = $a; break; }
}
if ($sqlitePath === '' || !is_file($sqlitePath)) {
    fwrite(STDERR, "Usage: php migrate_sqlite_to_mysql.php /path/to/crm.db [--dry-run]\n");
    exit(1);
}

$src = new PDO('sqlite:' . $sqlitePath);
$src->setAttribute(PDO::ATTR_ERRMODE, PDO::ERRMODE_EXCEPTION);
$src->setAttribute(PDO::ATTR_DEFAULT_FETCH_MODE, PDO::FETCH_ASSOC);

$dst = aam_db();

$tables = [
    'staff', 'company_settings', 'ports', 'freight_rates', 'comm_templates',
    'customers', 'customer_contacts', 'leads', 'inventory', 'stock_holds',
    'sourcing_requests', 'deals', 'deal_units', 'tasks', 'communications',
    'quotes', 'quote_lines', 'orders', 'invoices', 'invoice_lines',
    'payments', 'payment_allocations', 'expenses', 'order_cost_snapshots',
    'shipments', 'documents', 'notifications', 'audit_events',
];

$existingSrcTables = $src->query("SELECT name FROM sqlite_master WHERE type='table'")->fetchAll(PDO::FETCH_COLUMN);
$report = [];

if (!$dryRun) {
    $dst->exec('SET FOREIGN_KEY_CHECKS = 0');
}

foreach ($tables as $tbl) {
    if (!in_array($tbl, $existingSrcTables, true)) {
        $report[$tbl] = ['src' => 0, 'migrated' => 0, 'status' => 'not_in_sqlite'];
        continue;
    }
    $rows = $src->query("SELECT * FROM `{$tbl}`")->fetchAll();
    $srcCount = count($rows);
    $migrated = 0;

    if (!$dryRun && $srcCount > 0) {
        $dstCols = $dst->query("SHOW COLUMNS FROM `{$tbl}`")->fetchAll(PDO::FETCH_COLUMN);
        $commonCols = array_values(array_intersect(array_keys($rows[0]), $dstCols));
        $colList = implode(', ', array_map(fn($c) => "`{$c}`", $commonCols));
        $phList = implode(', ', array_fill(0, count($commonCols), '?'));
        $st = $dst->prepare("INSERT IGNORE INTO `{$tbl}` ({$colList}) VALUES ({$phList})");
        foreach ($rows as $row) {
            $vals = [];
            foreach ($commonCols as $c) {
                $vals[] = $row[$c];
            }
            $st->execute($vals);
            $migrated += $st->rowCount();
        }
    }

    $dstCount = $dryRun ? 0 : (int)$dst->query("SELECT COUNT(*) FROM `{$tbl}`")->fetchColumn();
    $report[$tbl] = [
        'src' => $srcCount,
        'migrated' => $migrated,
        'dst_total' => $dstCount,
        'status' => $dryRun ? 'dry_run' : ($dstCount >= $srcCount ? 'ok' : 'mismatch'),
    ];
}

// Identify legacy orders missing order_cost_snapshots
$legacyMissingSnapshots = [];
if (in_array('orders', $existingSrcTables, true)) {
    $hasSnaps = in_array('order_cost_snapshots', $existingSrcTables, true);
    $sql = $hasSnaps
        ? "SELECT o.id, o.order_no, o.total_usd FROM orders o WHERE NOT EXISTS (SELECT 1 FROM order_cost_snapshots s WHERE s.order_id = o.id)"
        : "SELECT id, order_no, total_usd FROM orders";
    $legacyMissingSnapshots = $src->query($sql)->fetchAll();
}

if (!$dryRun) {
    $dst->exec('SET FOREIGN_KEY_CHECKS = 1');
}

$output = [
    'sqlite_source' => $sqlitePath,
    'dry_run' => $dryRun,
    'reconciliation' => $report,
    'legacy_orders_missing_cost_snapshot' => $legacyMissingSnapshots,
    'legacy_orders_missing_count' => count($legacyMissingSnapshots),
];
echo json_encode($output, JSON_PRETTY_PRINT) . "\n";
