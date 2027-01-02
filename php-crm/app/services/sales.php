<?php
declare(strict_types=1);

function aam_compute_quote_totals(array $lines, string $tradeTerms): array
{
    $subtotal = '0.00';
    $discount = '0.00';
    $freight = '0.00';
    $insurance = '0.00';
    $norm = [];
    foreach ($lines as $idx => $ln) {
        $type = $ln['line_type'] ?? 'Other';
        $qty = max(1, (int)($ln['quantity'] ?? 1));
        $unit = aam_usd($ln['unit_price_usd'] ?? '0');
        $tot = aam_usd(aam_mul($unit, (string)$qty));
        if ($type === 'Discount') {
            $discount = aam_add($discount, $tot);
        } else {
            $subtotal = aam_add($subtotal, $tot);
            if ($type === 'Freight') $freight = aam_add($freight, $tot);
            if ($type === 'Insurance') $insurance = aam_add($insurance, $tot);
        }
        $norm[] = [
            'inventory_id' => $ln['inventory_id'] ?? null,
            'line_type' => $type,
            'description' => trim((string)($ln['description'] ?? $type)),
            'quantity' => $qty,
            'unit_price_usd' => $unit,
            'total_usd' => $tot,
            'cost_jpy' => isset($ln['cost_jpy']) && $ln['cost_jpy'] !== '' ? aam_usd($ln['cost_jpy']) : null,
            'sort_order' => $idx,
        ];
    }
    if ($tradeTerms === 'FOB' && aam_cmp($freight, '0.00') > 0) {
        throw new InvalidArgumentException('FOB quotes cannot include ocean Freight charges.');
    }
    if ($tradeTerms === 'CIF' && aam_cmp($insurance, '0.00') <= 0) {
        throw new InvalidArgumentException('CIF quotes require an explicit Insurance amount (> 0).');
    }
    $total = aam_sub($subtotal, $discount);
    if (aam_cmp($total, '0.00') < 0) $total = '0.00';
    return [$subtotal, $discount, $total, $norm];
}

function aam_create_or_revise_quote(PDO $pdo, array $p, array $actor): array
{
    $cid = trim((string)($p['customer_id'] ?? ''));
    $lines = $p['lines'] ?? [];
    if ($cid === '' || !is_array($lines) || !$lines) {
        throw new InvalidArgumentException('Customer and at least one quote line are required.');
    }
    $tradeTerms = (string)($p['trade_terms'] ?? 'FOB');
    [$subtotal, $discount, $total, $normLines] = aam_compute_quote_totals($lines, $tradeTerms);

    // NO silent 150.00 FX fallback!
    $rawFx = trim((string)($p['fx_rate_jpy_per_usd'] ?? ''));
    $fx = null;
    if ($rawFx !== '') {
        $fx = aam_dec_norm($rawFx);
        if (aam_cmp($fx, '0', 6) <= 0) {
            throw new InvalidArgumentException('Quotation exchange rate must be positive.');
        }
    }
    $fxDate = trim((string)($p['fx_rate_date'] ?? ''));
    $currency = strtoupper(trim((string)($p['currency'] ?? 'USD')));
    if ($currency !== 'USD' && $fx === null) {
        throw new InvalidArgumentException("Explicit exchange rate is required for {$currency} quotations.");
    }

    $pdo->beginTransaction();
    try {
        $now = aam_now();
        $parentId = $p['parent_quote_id'] ?? null;
        $quoteNo = 'AAM-Q-' . strtoupper(substr(bin2hex(random_bytes(3)), 0, 6));
        $version = 1;
        if ($parentId) {
            $ps = $pdo->prepare('SELECT * FROM quotes WHERE id = ? FOR UPDATE');
            $ps->execute([$parentId]);
            if ($parent = $ps->fetch()) {
                $quoteNo = $parent['quote_no'];
                $version = (int)$parent['version'] + 1;
                $pdo->prepare('UPDATE quotes SET status = "Superseded", updated_at = ? WHERE id = ?')->execute([$now, $parentId]);
            }
        }
        $qid = aam_uid('QT');
        $validUntil = $p['valid_until'] ?? gmdate('Y-m-d', time() + 7 * 86400);
        $pdo->prepare(
            'INSERT INTO quotes (id, quote_no, version, parent_quote_id, customer_id, deal_id, created_by, trade_terms, loading_port, destination_port, shipping_method, currency, fx_rate_jpy_per_usd, fx_rate_date, subtotal_usd, discount_usd, total_usd, valid_until, status, notes, created_at, updated_at)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "USD", ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
        )->execute([
            $qid, $quoteNo, $version, $parentId, $cid, $p['deal_id'] ?: null, $actor['id'],
            $tradeTerms, $p['loading_port'] ?? 'Yokohama, Japan', $p['destination_port'] ?? '',
            $p['shipping_method'] ?? 'RORO', $fx, $fxDate, $subtotal, $discount, $total,
            $validUntil, $p['status'] ?? 'Sent', $p['notes'] ?? '', $now, $now,
        ]);
        $ls = $pdo->prepare('INSERT INTO quote_lines (id, quote_id, inventory_id, line_type, description, quantity, unit_price_usd, total_usd, cost_jpy, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)');
        foreach ($normLines as $ln) {
            $ls->execute([aam_uid('QLN'), $qid, $ln['inventory_id'], $ln['line_type'], $ln['description'], $ln['quantity'], $ln['unit_price_usd'], $ln['total_usd'], $ln['cost_jpy'], $ln['sort_order']]);
        }
        aam_log_audit($pdo, 'Quote', $parentId ? 'Quote Revised' : 'Quote Created', 'quote', $qid, "{$quoteNo} v{$version} ({$tradeTerms}, USD {$total})", $actor);
        $pdo->commit();
        return ['id' => $qid, 'quote_no' => $quoteNo, 'version' => $version, 'total_usd' => $total];
    } catch (Throwable $e) {
        $pdo->rollBack();
        throw $e;
    }
}

function aam_convert_quote_to_order(PDO $pdo, string $qid, array $actor): array
{
    $pdo->beginTransaction();
    try {
        $qs = $pdo->prepare('SELECT * FROM quotes WHERE id = ? FOR UPDATE');
        $qs->execute([$qid]);
        $q = $qs->fetch();
        if (!$q) throw new InvalidArgumentException('Quotation not found.');
        if ($q['status'] === 'Superseded') throw new InvalidArgumentException('Cannot convert a superseded quotation version.');

        $ls = $pdo->prepare('SELECT * FROM quote_lines WHERE quote_id = ? ORDER BY sort_order ASC');
        $ls->execute([$qid]);
        $lines = $ls->fetchAll();
        $now = aam_now();
        $pdo->prepare('UPDATE quotes SET status = "Accepted", issued_at = COALESCE(issued_at, ?), updated_at = ? WHERE id = ?')->execute([$now, $now, $qid]);

        $oid = aam_uid('ORD');
        $ono = 'AAM-ORD-' . strtoupper(substr(bin2hex(random_bytes(3)), 0, 6));
        $pdo->prepare(
            'INSERT INTO orders (id, order_no, quote_id, deal_id, customer_id, assigned_staff_id, trade_terms, loading_port, destination_port, shipping_method, currency, total_usd, status, created_at, updated_at)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "USD", ?, "Pending Payment", ?, ?)'
        )->execute([$oid, $ono, $qid, $q['deal_id'], $q['customer_id'], $actor['id'], $q['trade_terms'], $q['loading_port'], $q['destination_port'], $q['shipping_method'], $q['total_usd'], $now, $now]);

        $iid = aam_uid('INV');
        $ino = 'PI-' . strtoupper(substr(bin2hex(random_bytes(3)), 0, 6));
        $pdo->prepare(
            'INSERT INTO invoices (id, invoice_no, invoice_type, order_id, quote_id, deal_id, customer_id, created_by, currency, total_usd, paid_usd, status, issued_at, due_at, notes, created_at, updated_at)
             VALUES (?, ?, "Proforma", ?, ?, ?, ?, ?, "USD", ?, "0.00", "Issued", ?, ?, ?, ?, ?)'
        )->execute([$iid, $ino, $oid, $qid, $q['deal_id'], $q['customer_id'], $actor['id'], $q['total_usd'], $now, $q['valid_until'], $q['notes'], $now, $now]);

        $il = $pdo->prepare('INSERT INTO invoice_lines (id, invoice_id, inventory_id, line_type, description, quantity, unit_price_usd, total_usd, sort_order) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)');
        $seenInv = [];
        foreach ($lines as $ln) {
            $il->execute([aam_uid('ILN'), $iid, $ln['inventory_id'], $ln['line_type'], $ln['description'], $ln['quantity'], $ln['unit_price_usd'], $ln['total_usd'], $ln['sort_order']]);
            if (!empty($ln['inventory_id'])) $seenInv[$ln['inventory_id']] = true;
        }
        if ($q['deal_id']) {
            $dus = $pdo->prepare('SELECT inventory_id FROM deal_units WHERE deal_id = ?');
            $dus->execute([$q['deal_id']]);
            foreach ($dus->fetchAll() as $du) $seenInv[$du['inventory_id']] = true;
        }

        // Freeze historical acquisition-cost snapshots (NO silent FX fallback!)
        $insSnap = $pdo->prepare(
            'INSERT INTO order_cost_snapshots (id, order_id, deal_id, inventory_id, stock_id, vehicle_label, original_purchase_amount, original_purchase_currency, exchange_rate, exchange_rate_date, exchange_rate_direction, acquisition_cost_usd, cost_allocation, authorized_zero_cost, source, notes, recorded_by, created_at, updated_at)
             VALUES (?, ?, ?, ?, ?, ?, ?, "JPY", ?, ?, "JPY_PER_USD", ?, "100%", 0, "quote_convert", "", ?, ?, ?)'
        );
        foreach (array_keys($seenInv) as $invId) {
            $is = $pdo->prepare('SELECT * FROM inventory WHERE id = ?');
            $is->execute([$invId]);
            $iv = $is->fetch();
            if (!$iv) continue;
            $amt = ($iv['purchase_cost_jpy'] !== null && aam_cmp((string)$iv['purchase_cost_jpy'], '0') > 0) ? (string)$iv['purchase_cost_jpy'] : null;
            $fx = ($iv['purchase_fx_rate'] !== null && aam_cmp((string)$iv['purchase_fx_rate'], '0', 6) > 0) ? (string)$iv['purchase_fx_rate'] : null;
            $usd = ($amt !== null && $fx !== null) ? aam_usd(aam_div($amt, $fx)) : null;
            $insSnap->execute([
                aam_uid('OCS'), $oid, $q['deal_id'], $invId, $iv['stock_id'],
                trim("{$iv['year']} {$iv['make']} {$iv['model']}"),
                $amt, $fx, $fx ? substr($now, 0, 10) : '', $usd, $actor['id'], $now, $now,
            ]);
        }

        if ($q['deal_id']) {
            $pdo->prepare('UPDATE deals SET stage = "PI Issued", expected_value_usd = ?, last_activity_at = ?, updated_at = ? WHERE id = ?')
                ->execute([$q['total_usd'], $now, $now, $q['deal_id']]);
        }
        aam_log_audit($pdo, 'Invoice', 'Proforma Invoice & Order Issued', 'invoice', $iid, "Converted {$q['quote_no']} v{$q['version']} -> {$ono}, {$ino}", $actor);
        $pdo->commit();
        return ['order_id' => $oid, 'order_no' => $ono, 'invoice_id' => $iid, 'invoice_no' => $ino];
    } catch (Throwable $e) {
        $pdo->rollBack();
        throw $e;
    }
}
