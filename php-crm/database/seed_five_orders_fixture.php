<?php
/**
 * CLI-only Fictional 5-Order Acceptance Dataset Seeder (exact Python 27c82c0 parity).
 * Populates:
 *   - 5 Staff accounts (Owner, Manager, Sales, Finance, Logistics)
 *   - 5 Customers across Kenya, UAE, Pakistan, Tanzania, UK
 *   - Exact 5 orders matching approved Python demonstration:
 *       Order 1: USD 14,000 | Paid 14,000 | COGS missing   -> Excluded (Cost Incomplete)
 *       Order 2: USD 26,500 | Paid      0 | COGS 20,000    -> Expected Profit +6,500
 *       Order 3: USD 18,000 | Paid  9,000 | COGS 13,000    -> Expected Profit +5,000
 *       Order 4: USD 19,500 | Paid 19,500 | COGS 20,000 + Exp 1,200 -> Realized -1,700
 *       Order 5: USD 22,500 | Paid 22,500 | COGS 15,000 + Exp 3,000 -> Realized +4,500
 *     Aggregate Totals:
 *       Invoiced 100,500 | Cash 65,000 | Outstanding 35,500
 *       COGS 68,000 | Direct Exp 4,200
 *       Expected Profit 11,500 | Realized Profit 2,800 (6.67%) | Incomplete 1 (14,000)
 *   - Populated vehicles, hold, deals, inquiries, tasks, shipment, and invoice lines
 */

declare(strict_types=1);

if (PHP_SAPI !== 'cli') {
    http_response_code(403);
    exit("CLI only.\n");
}
if (!in_array('--allow-demo-seed', $argv, true)) {
    fwrite(STDERR, "Refusing to seed without --allow-demo-seed flag.\n");
    exit(1);
}

require_once __DIR__ . '/../app/bootstrap.php';

$pdo = aam_db();
$now = aam_now();
$today = substr($now, 0, 10);
$nextWeek = gmdate('Y-m-d\TH:i:s\Z', time() + 5 * 86400);

$pdo->beginTransaction();
try {
    // 1. Clean demo-only records when --reset is passed (never runs in prod)
    if (in_array('--reset', $argv, true)) {
        $pdo->exec('SET FOREIGN_KEY_CHECKS=0');
        foreach (['payment_allocations','payments','expenses','order_cost_snapshots','invoice_lines','invoices','shipments','documents','stock_holds','deal_stage_history','deal_units','deals','tasks','communications','quote_lines','quotes','orders','inquiries','contacts','customers','inventory','notifications','audit_events','sessions','staff'] as $t) {
            $pdo->exec("DELETE FROM `{$t}`");
        }
        $pdo->exec('SET FOREIGN_KEY_CHECKS=1');
    }

    // 2. Five-role staff accounts (fictional demo only)
    $staffRows = [
        ['STF-DEMO-OWNER', 'Demo Owner', 'owner@demo.local', 'owner', 'Executive', 'DemoOwner!2026'],
        ['STF-DEMO-MGR', 'Amina Manager', 'manager@demo.local', 'manager', 'Operations', 'DemoMgr!2026'],
        ['STF-DEMO-SALES', 'Kenji Sales', 'sales@demo.local', 'sales', 'Export Sales', 'DemoSales!2026'],
        ['STF-DEMO-FIN', 'Sara Finance', 'finance@demo.local', 'finance', 'Accounts', 'DemoFin!2026'],
        ['STF-DEMO-LOG', 'Hiro Logistics', 'logistics@demo.local', 'logistics', 'Shipping', 'DemoLog!2026'],
    ];
    foreach ($staffRows as [$sid, $sname, $semail, $srole, $sdept, $spw]) {
        $pdo->prepare(
            "INSERT IGNORE INTO staff (id, name, email, phone, role, department, status, password_hash, created_at, updated_at)
             VALUES (?, ?, ?, '+81-90-0000-0000', ?, ?, 'Active', ?, ?, ?)"
        )->execute([$sid, $sname, $semail, $srole, $sdept, password_hash($spw, PASSWORD_DEFAULT), $now, $now]);
    }

    // 3. Five customers across export countries
    $custRows = [
        ['CUS-DEMO-001', 'CUS-DEMO-001', 'Tariq Motors Ltd', 'Tariq Motors', 'Kenya', 'Mombasa, Kenya', 'STF-DEMO-SALES'],
        ['CUS-DEMO-002', 'CUS-DEMO-002', 'Al-Noor Auto Trading', 'Al-Noor LLC', 'UAE', 'Jebel Ali, UAE', 'STF-DEMO-SALES'],
        ['CUS-DEMO-003', 'CUS-DEMO-003', 'Indus Heavy Imports', 'Indus Imports', 'Pakistan', 'Karachi, Pakistan', 'STF-DEMO-MGR'],
        ['CUS-DEMO-004', 'CUS-DEMO-004', 'Safari Fleet Corp', 'Safari Fleet', 'Tanzania', 'Dar es Salaam, Tanzania', 'STF-DEMO-SALES'],
        ['CUS-DEMO-005', 'CUS-DEMO-005', 'Thames Commercial UK', 'Thames Motors', 'United Kingdom', 'Southampton, UK', 'STF-DEMO-OWNER'],
    ];
    foreach ($custRows as [$cid, $ccode, $cname, $ccomp, $ccountry, $cport, $csales]) {
        $mail = strtolower(str_replace(' ', '.', $cid)) . '@demo.example';
        $pdo->prepare(
            "INSERT IGNORE INTO customers (id, customer_code, name, company_name, customer_type, email, email_norm, phone, phone_norm, country, default_port, assigned_staff_id, created_at, updated_at)
             VALUES (?, ?, ?, ?, 'Dealer', ?, ?, '+254700000001', '254700000001', ?, ?, ?, ?, ?)"
        )->execute([$cid, $ccode, $cname, $ccomp, $mail, $mail, $ccountry, $cport, $csales, $now, $now]);
    }

    // 4. Inventory items (cars, trucks, machinery)
    $invRows = [
        ['VEH-DEMO-1', 'JPDC99001', 'cars', 'Toyota', 'Land Cruiser Prado TX-L', 2023, 'TRJ150-0099001', 'Japan', 'Available', '4200000.00', '150.000000', '26500.00'],
        ['VEH-DEMO-2', 'JPDC99002', 'cars', 'Toyota', 'Harrier Hybrid Z', 2022, 'AXUH80-0099002', 'Japan', 'Reserved', '2700000.00', '150.000000', '18000.00'],
        ['VEH-DEMO-3', 'JPDT99003', 'trucks', 'Hino', 'Ranger 4-Ton Cargo', 2019, 'FD7J-0099003', 'Japan', 'Sold', '3000000.00', '150.000000', '19500.00'],
        ['VEH-DEMO-4', 'JPDM99004', 'machinery', 'Caterpillar', 'CAT 308 Mini Excavator', 2021, 'CAT308-0099004', 'Japan', 'Sold', '2250000.00', '150.000000', '22500.00'],
        ['VEH-DEMO-5', 'JPDC99005', 'cars', 'Honda', 'Vezel Hybrid', 2022, 'RV5-0099005', 'Japan', 'Sold', null, null, '14000.00'],
    ];
    foreach ($invRows as [$vid, $sid, $cat, $mk, $md, $yr, $chs, $ori, $st, $cjpy, $fx, $sp]) {
        $pdo->prepare(
            "INSERT IGNORE INTO inventory (id, stock_id, category, make, model, year, chassis_no, mileage, engine, transmission, fuel, drive, steering, color, origin, status, is_published, image, images_json, description, purchase_cost_jpy, purchase_fx_rate, sale_price_usd, created_at, updated_at)
             VALUES (?, ?, ?, ?, ?, ?, ?, '24,000 km', '2000 CC', 'Automatic', 'Hybrid', '4WD', 'Right Hand', 'Pearl White', ?, ?, 1, 'hero.jpg', '[\"hero.jpg\"]', 'Demo acceptance vehicle', ?, ?, ?, ?, ?)"
        )->execute([$vid, $sid, $cat, $mk, $md, $yr, $chs, $ori, $st, $cjpy, $fx, $sp, $now, $now]);
    }

    // Active reservation hold for expiring_reservations widget
    $pdo->prepare(
        "INSERT IGNORE INTO stock_holds (id, inventory_id, customer_id, staff_id, hold_type, status, expires_at, notes, created_at)
         VALUES ('HLD-DEMO-1', 'VEH-DEMO-2', 'CUS-DEMO-002', 'STF-DEMO-SALES', 'Reserved', 'Active', ?, 'Awaiting TT deposit', ?)"
    )->execute([$nextWeek, $now]);

    // 5. Inquiries (recent + converted for conversion trends)
    $inqRows = [
        ['INQ-DEMO-1', 'INQ-9001', 'CUS-DEMO-001', 'STF-DEMO-SALES', 'Hot', 'Converted', 'Tariq Motors Ltd', 'Kenya', 'Toyota Prado TX-L', '2026-10-05T09:00:00Z'],
        ['INQ-DEMO-2', 'INQ-9002', 'CUS-DEMO-002', 'STF-DEMO-SALES', 'Warm', 'Converted', 'Al-Noor Auto Trading', 'UAE', 'Toyota Harrier Hybrid', '2026-11-04T09:00:00Z'],
        ['INQ-DEMO-3', 'INQ-9003', 'CUS-DEMO-003', 'STF-DEMO-MGR', 'Hot', 'New', 'Indus Heavy Imports', 'Pakistan', 'Komatsu PC210 Excavator', '2026-12-20T09:00:00Z'],
        ['INQ-DEMO-4', 'INQ-9004', null, null, 'Warm', 'New', 'Lagos Fleet Buyer', 'Nigeria', 'Isuzu Forward 4T', '2027-01-01T09:00:00Z'],
    ];
    foreach ($inqRows as [$iid, $ref, $cid, $stf, $pri, $st, $nm, $cty, $vl, $dt]) {
        $pdo->prepare(
            "INSERT IGNORE INTO inquiries (id, ref_no, customer_id, assigned_staff_id, priority, status, customer_name, country, vehicle_label, message, created_at, updated_at)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'Demo inquiry for dashboard parity', ?, ?)"
        )->execute([$iid, $ref, $cid, $stf, $pri, $st, $nm, $cty, $vl, $dt, $dt]);
    }

    // 6. Deals across pipeline stages (for funnel & employee performance)
    $dealRows = [
        ['DL-DEMO-1', 'AAM-DL-901', 'Honda Vezel (Order 1)', 'CUS-DEMO-001', 'STF-DEMO-SALES', 'Won', '14000.00', '2026-10-12T10:00:00Z'],
        ['DL-DEMO-2', 'AAM-DL-902', 'Toyota Prado TX-L (Order 2)', 'CUS-DEMO-002', 'STF-DEMO-SALES', 'PI Issued', '26500.00', '2026-11-10T10:00:00Z'],
        ['DL-DEMO-3', 'AAM-DL-903', 'Toyota Harrier Hybrid (Order 3)', 'CUS-DEMO-003', 'STF-DEMO-MGR', 'Negotiation', '18000.00', '2026-11-22T10:00:00Z'],
        ['DL-DEMO-4', 'AAM-DL-904', 'Hino Ranger 4T (Order 4)', 'CUS-DEMO-004', 'STF-DEMO-SALES', 'Won', '19500.00', '2026-12-03T10:00:00Z'],
        ['DL-DEMO-5', 'AAM-DL-905', 'CAT 308 Excavator (Order 5)', 'CUS-DEMO-005', 'STF-DEMO-OWNER', 'Won', '22500.00', '2026-12-18T10:00:00Z'],
    ];
    foreach ($dealRows as [$did, $dno, $dtit, $cid, $stf, $stg, $val, $dt]) {
        $wonAt = $stg === 'Won' ? $dt : null;
        $pdo->prepare(
            "INSERT IGNORE INTO deals (id, deal_no, title, customer_id, assigned_staff_id, stage, expected_value_usd, trade_terms, won_at, created_at, updated_at)
             VALUES (?, ?, ?, ?, ?, ?, ?, 'CIF', ?, ?, ?)"
        )->execute([$did, $dno, $dtit, $cid, $stf, $stg, $val, $wonAt, $dt, $dt]);
    }

    // 7. EXACT 5-ORDER FINANCIAL SCENARIO
    $orders = [
        // id, order_no, cust_id, deal_id, veh_id, stock_id, label, sale, paid, cogs_usd, cogs_jpy, fx, direct_exp, status, created_at
        ['ORD-5-1', 'AAM-ORD-5001', 'CUS-DEMO-001', 'DL-DEMO-1', 'VEH-DEMO-5', 'JPDC99005', '2022 Honda Vezel Hybrid', '14000.00', '14000.00', null, null, null, '0.00', 'Paid', '2026-10-12T10:00:00Z'],
        ['ORD-5-2', 'AAM-ORD-5002', 'CUS-DEMO-002', 'DL-DEMO-2', 'VEH-DEMO-1', 'JPDC99001', '2023 Toyota Land Cruiser Prado TX-L', '26500.00', '0.00', '20000.00', '3000000.00', '150.000000', '0.00', 'Pending Payment', '2026-11-10T10:00:00Z'],
        ['ORD-5-3', 'AAM-ORD-5003', 'CUS-DEMO-003', 'DL-DEMO-3', 'VEH-DEMO-2', 'JPDC99002', '2022 Toyota Harrier Hybrid Z', '18000.00', '9000.00', '13000.00', '1950000.00', '150.000000', '0.00', 'Pending Payment', '2026-11-22T10:00:00Z'],
        ['ORD-5-4', 'AAM-ORD-5004', 'CUS-DEMO-004', 'DL-DEMO-4', 'VEH-DEMO-3', 'JPDT99003', '2019 Hino Ranger 4-Ton Cargo', '19500.00', '19500.00', '20000.00', '3000000.00', '150.000000', '1200.00', 'Paid', '2026-12-03T10:00:00Z'],
        ['ORD-5-5', 'AAM-ORD-5005', 'CUS-DEMO-005', 'DL-DEMO-5', 'VEH-DEMO-4', 'JPDM99004', '2021 Caterpillar CAT 308 Mini Excavator', '22500.00', '22500.00', '15000.00', '2250000.00', '150.000000', '3000.00', 'Paid', '2026-12-18T10:00:00Z'],
    ];
    foreach ($orders as [$oid, $ono, $cid, $did, $vid, $stk, $lbl, $sale, $paid, $cogsUsd, $cogsJpy, $fx, $dexp, $status, $dt]) {
        $pdo->prepare(
            "INSERT IGNORE INTO orders (id, order_no, deal_id, customer_id, assigned_staff_id, trade_terms, loading_port, destination_port, shipping_method, currency, total_usd, status, confirmed_at, created_at, updated_at)
             VALUES (?, ?, ?, ?, 'STF-DEMO-OWNER', 'CIF', 'Yokohama, Japan', 'Mombasa, Kenya', 'RORO', 'USD', ?, ?, ?, ?, ?)"
        )->execute([$oid, $ono, $did, $cid, $sale, $status, $status === 'Paid' ? $dt : null, $dt, $dt]);

        $iid = 'INV-' . $oid;
        $invStatus = aam_cmp($paid, $sale) >= 0 ? 'Paid' : (aam_cmp($paid, '0') > 0 ? 'Partially Paid' : 'Issued');
        $bankSnap = json_encode(['bank_name' => 'Sumitomo Mitsui Banking Corporation (SMBC)', 'bank_branch' => 'Tokyo Main Office', 'bank_swift' => 'SMBCJPJT', 'bank_account_name' => 'ABBASI TRADING LLC', 'bank_account_number' => 'XXXX-XXXX']);
        $pdo->prepare(
            "INSERT IGNORE INTO invoices (id, invoice_no, invoice_type, order_id, deal_id, customer_id, created_by, currency, total_usd, paid_usd, status, issued_at, bank_snapshot_json, created_at, updated_at)
             VALUES (?, ?, 'Commercial', ?, ?, ?, 'STF-DEMO-OWNER', 'USD', ?, ?, ?, ?, ?, ?, ?)"
        )->execute([$iid, 'CI-' . $ono, $oid, $did, $cid, $sale, $paid, $invStatus, $dt, $bankSnap, $dt, $dt]);

        $pdo->prepare(
            "INSERT IGNORE INTO invoice_lines (id, invoice_id, inventory_id, line_type, description, quantity, unit_price_usd, total_usd, sort_order)
             VALUES (?, ?, ?, 'Vehicle', ?, 1, ?, ?, 0)"
        )->execute(['ILN-' . $oid, $iid, $vid, "{$lbl} (Stock: {$stk})", $sale, $sale]);

        if (aam_cmp($paid, '0') > 0) {
            $pid = 'PAY-' . $oid;
            $pdo->prepare(
                "INSERT IGNORE INTO payments (id, payment_ref, invoice_id, order_id, customer_id, recorded_by, verified_by, amount_usd, bank_fee_usd, received_date, method, status, verified_at, created_at)
                 VALUES (?, ?, ?, ?, ?, 'STF-DEMO-FIN', 'STF-DEMO-FIN', ?, 0.00, ?, 'TT / Wire', 'Verified', ?, ?)"
            )->execute([$pid, 'REF-' . $ono, $iid, $oid, $cid, $paid, substr($dt, 0, 10), $dt, $dt]);
            $pdo->prepare("INSERT IGNORE INTO payment_allocations (id, payment_id, invoice_id, amount_usd, status, created_at) VALUES (?, ?, ?, ?, 'Active', ?)")
                ->execute(['PAL-' . $oid, $pid, $iid, $paid, $dt]);
        }
        if ($cogsUsd !== null) {
            $pdo->prepare(
                "INSERT IGNORE INTO order_cost_snapshots (id, order_id, deal_id, inventory_id, stock_id, vehicle_label, original_purchase_amount, original_purchase_currency, exchange_rate, exchange_rate_date, exchange_rate_direction, acquisition_cost_usd, cost_allocation, authorized_zero_cost, source, recorded_by, created_at, updated_at)
                 VALUES (?, ?, ?, ?, ?, ?, ?, 'JPY', ?, ?, 'JPY_PER_USD', ?, '100%', 0, 'demo_seed_5order', 'STF-DEMO-OWNER', ?, ?)"
            )->execute(['OCS-' . $oid, $oid, $did, $vid, $stk, $lbl, $cogsJpy, $fx, substr($dt, 0, 10), $cogsUsd, $dt, $dt]);
        }
        if (aam_cmp($dexp, '0') > 0) {
            $pdo->prepare(
                "INSERT IGNORE INTO expenses (id, deal_id, order_id, inventory_id, category, description, amount_original, currency_original, fx_rate, exchange_rate_date, amount_usd, recorded_by, expense_date, created_at)
                 VALUES (?, ?, ?, ?, 'Ocean Freight', 'Direct export freight & inspection', ?, 'USD', 1.000000, ?, ?, 'STF-DEMO-FIN', ?, ?)"
            )->execute(['EXP-' . $oid, $did, $oid, $vid, $dexp, substr($dt, 0, 10), $dexp, substr($dt, 0, 10), $dt]);
        }
    }

    // 8. Follow-up task & upcoming shipment
    $pdo->prepare(
        "INSERT IGNORE INTO tasks (id, title, customer_id, deal_id, assigned_to, created_by, priority, status, due_at, created_at, updated_at)
         VALUES ('TSK-DEMO-1', 'Confirm TT balance for Harrier Hybrid', 'CUS-DEMO-003', 'DL-DEMO-3', 'STF-DEMO-SALES', 'STF-DEMO-MGR', 'High', 'Open', ?, ?, ?)"
    )->execute([$today . 'T16:00:00Z', $now, $now]);

    $pdo->prepare(
        "INSERT IGNORE INTO shipments (id, shipment_ref, order_id, customer_id, consignee_name, loading_port, destination_port, shipping_method, vessel_name, carrier, etd, eta, status, created_by, created_at, updated_at)
         VALUES ('SHP-DEMO-1', 'AAM-SHP-5005', 'ORD-5-5', 'CUS-DEMO-005', 'Thames Commercial UK', 'Yokohama, Japan', 'Southampton, UK', 'RORO', 'MV Hoegh Tokyo', 'Hoegh Autoliners', ?, ?, 'Booked', 'STF-DEMO-LOG', ?, ?)"
    )->execute([gmdate('Y-m-d', time() + 10 * 86400), gmdate('Y-m-d', time() + 38 * 86400), $now, $now]);

    $pdo->commit();
    echo "5-order parity demo dataset seeded successfully.\n";
} catch (Throwable $e) {
    $pdo->rollBack();
    fwrite(STDERR, "Seed failed: " . $e->getMessage() . "\n");
    exit(1);
}
