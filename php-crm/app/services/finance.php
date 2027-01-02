<?php
declare(strict_types=1);

function aam_record_payment_proof(PDO $pdo, array $p, array $actor): array
{
    $invId = trim((string)($p['invoice_id'] ?? ''));
    $amt = aam_usd($p['amount_usd'] ?? '0');
    $ref = trim((string)($p['payment_ref'] ?? ''));
    if ($invId === '' || $ref === '' || aam_cmp($amt, '0.00') <= 0) {
        throw new InvalidArgumentException('Invoice, positive USD amount, and unique payment reference are required.');
    }
    $st = $pdo->prepare('SELECT * FROM invoices WHERE id = ?');
    $st->execute([$invId]);
    $inv = $st->fetch();
    if (!$inv) throw new InvalidArgumentException('Invoice not found.');
    $id = aam_uid('PAY');
    $now = aam_now();
    $pdo->prepare(
        'INSERT INTO payments (id, payment_ref, invoice_id, order_id, customer_id, recorded_by, amount_usd, bank_fee_usd, received_date, method, status, notes, created_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "Proof Uploaded", ?, ?)'
    )->execute([
        $id, $ref, $invId, $inv['order_id'], $inv['customer_id'], $actor['id'],
        $amt, aam_usd($p['bank_fee_usd'] ?? '0'), $p['received_date'] ?? substr($now, 0, 10),
        $p['method'] ?? 'TT / Wire', $p['notes'] ?? '', $now,
    ]);
    aam_log_audit($pdo, 'Payment', 'Payment Proof Recorded', 'payment', $id, "{$ref}: USD {$amt}", $actor);
    return ['id' => $id, 'payment_ref' => $ref, 'status' => 'Proof Uploaded', 'amount_usd' => $amt];
}

function aam_recalc_invoice_order(PDO $pdo, string $invId, string $now): void
{
    $st = $pdo->prepare('SELECT * FROM invoices WHERE id = ? FOR UPDATE');
    $st->execute([$invId]);
    $inv = $st->fetch();
    if (!$inv) return;
    $ps = $pdo->prepare('SELECT COALESCE(SUM(amount_usd), 0) FROM payment_allocations WHERE invoice_id = ? AND status = "Active"');
    $ps->execute([$invId]);
    $paid = aam_usd((string)$ps->fetchColumn());
    $tot = aam_usd((string)$inv['total_usd']);
    $status = aam_cmp($paid, $tot) >= 0 ? 'Paid' : (aam_cmp($paid, '0.00') > 0 ? 'Partially Paid' : 'Issued');
    $pdo->prepare('UPDATE invoices SET paid_usd = ?, status = ?, updated_at = ? WHERE id = ?')->execute([$paid, $status, $now, $invId]);

    $os = $pdo->prepare('SELECT * FROM orders WHERE id = ? FOR UPDATE');
    $os->execute([$inv['order_id']]);
    $ord = $os->fetch();
    if ($ord) {
        $ops = $pdo->prepare('SELECT COALESCE(SUM(pa.amount_usd), 0) FROM payment_allocations pa JOIN invoices i ON i.id = pa.invoice_id WHERE i.order_id = ? AND pa.status = "Active"');
        $ops->execute([$ord['id']]);
        $ordPaid = aam_usd((string)$ops->fetchColumn());
        if (aam_cmp($ordPaid, (string)$ord['total_usd']) >= 0 && $ord['status'] === 'Pending Payment') {
            $pdo->prepare('UPDATE orders SET status = "Paid", confirmed_at = ?, updated_at = ? WHERE id = ?')->execute([$now, $now, $ord['id']]);
            if ($ord['deal_id']) {
                $pdo->prepare('UPDATE deals SET stage = "Won", won_at = ?, updated_at = ? WHERE id = ?')->execute([$now, $now, $ord['deal_id']]);
            }
        }
    }
}

function aam_verify_payment(PDO $pdo, string $payId, array $actor): array
{
    $pdo->beginTransaction();
    try {
        $st = $pdo->prepare('SELECT * FROM payments WHERE id = ? FOR UPDATE');
        $st->execute([$payId]);
        $pay = $st->fetch();
        if (!$pay) throw new InvalidArgumentException('Payment not found.');
        if ($pay['status'] === 'Verified') throw new InvalidArgumentException('Payment is already verified.');
        if ($pay['status'] !== 'Proof Uploaded') throw new InvalidArgumentException('Only uploaded payment proofs can be verified.');
        $now = aam_now();
        $pdo->prepare('UPDATE payments SET status = "Verified", verified_by = ?, verified_at = ? WHERE id = ?')->execute([$actor['id'], $now, $payId]);
        $pdo->prepare('INSERT INTO payment_allocations (id, payment_id, invoice_id, amount_usd, status, created_at) VALUES (?, ?, ?, ?, "Active", ?)')
            ->execute([aam_uid('PA'), $payId, $pay['invoice_id'], $pay['amount_usd'], $now]);
        aam_recalc_invoice_order($pdo, $pay['invoice_id'], $now);
        aam_log_audit($pdo, 'Payment', 'Payment Verified', 'payment', $payId, "Verified {$pay['payment_ref']} (USD {$pay['amount_usd']})", $actor);
        $pdo->commit();
        return ['id' => $payId, 'status' => 'Verified'];
    } catch (Throwable $e) {
        $pdo->rollBack();
        throw $e;
    }
}

function aam_reverse_payment(PDO $pdo, string $payId, string $reason, array $actor): array
{
    $pdo->beginTransaction();
    try {
        $st = $pdo->prepare('SELECT * FROM payments WHERE id = ? FOR UPDATE');
        $st->execute([$payId]);
        $pay = $st->fetch();
        if (!$pay) throw new InvalidArgumentException('Payment not found.');
        if ($pay['status'] === 'Reversed') throw new InvalidArgumentException('Payment is already reversed.');
        $now = aam_now();
        $pdo->prepare('UPDATE payments SET status = "Reversed", reversed_by = ?, reversed_at = ?, reversal_reason = ? WHERE id = ?')
            ->execute([$actor['id'], $now, $reason, $payId]);
        $pdo->prepare('UPDATE payment_allocations SET status = "Reversed" WHERE payment_id = ?')->execute([$payId]);
        aam_recalc_invoice_order($pdo, $pay['invoice_id'], $now);
        if ($pay['order_id']) {
            $pdo->prepare('UPDATE orders SET status = "Review Required", needs_review = 1, review_reason = ?, updated_at = ? WHERE id = ?')
                ->execute(["Payment reversed: {$reason}", $now, $pay['order_id']]);
        }
        aam_log_audit($pdo, 'Payment', 'Payment Reversed', 'payment', $payId, "Reversed {$pay['payment_ref']}: {$reason}", $actor, 'Warning');
        $pdo->commit();
        return ['id' => $payId, 'status' => 'Reversed'];
    } catch (Throwable $e) {
        $pdo->rollBack();
        throw $e;
    }
}

function aam_record_expense(PDO $pdo, array $p, array $actor): array
{
    $desc = trim((string)($p['description'] ?? ''));
    $orig = aam_usd($p['amount_original'] ?? '0');
    $curr = strtoupper(trim((string)($p['currency_original'] ?? 'JPY')));
    $rawFx = trim((string)($p['fx_rate'] ?? ''));
    if ($desc === '' || aam_cmp($orig, '0.00') <= 0) {
        throw new InvalidArgumentException('Expense description and positive amount are required.');
    }
    if ($curr === 'USD') {
        $fx = $rawFx !== '' ? aam_dec_norm($rawFx) : '1.000000';
    } else {
        // NO silent 150.00 FX fallback!
        if ($rawFx === '' || aam_cmp($rawFx, '0', 6) <= 0) {
            throw new InvalidArgumentException("Explicit positive exchange rate is required for {$curr} expenses.");
        }
        $fx = aam_dec_norm($rawFx);
    }
    $usd = $curr === 'USD' ? $orig : aam_usd(aam_div($orig, $fx));
    $id = aam_uid('EXP');
    $now = aam_now();
    $pdo->prepare(
        'INSERT INTO expenses (id, deal_id, order_id, inventory_id, category, description, amount_original, currency_original, fx_rate, exchange_rate_date, amount_usd, recorded_by, expense_date, created_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
    )->execute([
        $id, $p['deal_id'] ?: null, $p['order_id'] ?: null, $p['inventory_id'] ?: null,
        $p['category'] ?? 'Other', $desc, $orig, $curr, $fx,
        $p['exchange_rate_date'] ?? substr($now, 0, 10), $usd, $actor['id'],
        $p['expense_date'] ?? substr($now, 0, 10), $now,
    ]);
    aam_log_audit($pdo, 'Expense', 'Expense Recorded', 'expense', $id, "{$desc} ({$curr} {$orig} = USD {$usd})", $actor);
    return ['id' => $id, 'amount_usd' => $usd];
}

function aam_save_cost_snapshot(PDO $pdo, string $orderId, array $p, array $actor): array
{
    $authZero = !empty($p['authorized_zero_cost']) ? 1 : 0;
    $curr = strtoupper(trim((string)($p['original_purchase_currency'] ?? 'JPY')));
    $dir = strtoupper(trim((string)($p['exchange_rate_direction'] ?? ($curr === 'USD' ? 'USD_PER_USD' : 'JPY_PER_USD'))));
    $rawAmt = trim((string)($p['original_purchase_amount'] ?? ''));
    $rawFx = trim((string)($p['exchange_rate'] ?? ''));
    if ($authZero) {
        $amt = '0.00'; $fx = $rawFx !== '' ? aam_dec_norm($rawFx) : null; $usd = '0.00';
    } elseif ($curr === 'USD' && $rawAmt !== '' && aam_cmp($rawAmt, '0') > 0) {
        $amt = aam_usd($rawAmt); $fx = '1.000000'; $usd = $amt;
    } elseif ($rawAmt !== '' && aam_cmp($rawAmt, '0') > 0) {
        if ($rawFx === '' || aam_cmp($rawFx, '0', 6) <= 0) {
            throw new InvalidArgumentException('Exchange rate is required for non-USD purchase amounts.');
        }
        $amt = aam_usd($rawAmt);
        $fx = aam_dec_norm($rawFx);
        $usd = $dir === 'USD_PER_UNIT' ? aam_usd(aam_mul($amt, $fx)) : aam_usd(aam_div($amt, $fx));
    } else {
        throw new InvalidArgumentException('Provide a positive acquisition cost or enable Authorized Zero Cost.');
    }
    $id = aam_uid('OCS');
    $now = aam_now();
    $pdo->prepare(
        'INSERT INTO order_cost_snapshots (id, order_id, inventory_id, stock_id, vehicle_label, original_purchase_amount, original_purchase_currency, exchange_rate, exchange_rate_date, exchange_rate_direction, acquisition_cost_usd, cost_allocation, authorized_zero_cost, source, notes, recorded_by, created_at, updated_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, "manual_adjustment", ?, ?, ?, ?)'
    )->execute([
        $id, $orderId, $p['inventory_id'] ?: null, $p['stock_id'] ?? '', $p['vehicle_label'] ?? '',
        $amt, $curr, $fx, $p['exchange_rate_date'] ?? substr($now, 0, 10), $dir,
        $usd, $p['cost_allocation'] ?? '100%', $authZero, $p['notes'] ?? '', $actor['id'], $now, $now,
    ]);
    aam_log_audit($pdo, 'Finance', 'Historical Cost Snapshot Recorded', 'order_cost_snapshot', $id, "Order {$orderId}: USD {$usd} (auth_zero={$authZero})", $actor);
    return ['id' => $id, 'acquisition_cost_usd' => $usd];
}

function aam_financial_summary(PDO $pdo): array
{
    $quoted = aam_usd((string)$pdo->query("SELECT COALESCE(SUM(total_usd), 0) FROM quotes WHERE status IN ('Sent','Accepted')")->fetchColumn());
    $orders = $pdo->query("SELECT * FROM orders WHERE status != 'Cancelled' ORDER BY created_at DESC")->fetchAll();
    $expenses = $pdo->query("SELECT * FROM expenses")->fetchAll();

    $invoicedTotal = '0.00';
    $confirmedCogs = '0.00';
    $directExpTotal = '0.00';
    $expectedRev = '0.00';
    $expectedProfit = '0.00';
    $realizedRev = '0.00';
    $realizedProfit = '0.00';
    $incompleteVal = '0.00';
    $incompleteDeals = [];
    $breakdown = [];
    $linkedExpIds = [];

    foreach ($orders as $o) {
        $oid = $o['id'];
        $invs = $pdo->prepare("SELECT * FROM invoices WHERE order_id = ? AND status != 'Void'");
        $invs->execute([$oid]);
        $invRows = $invs->fetchAll();
        $chosen = null;
        foreach ($invRows as $ir) if ($ir['invoice_type'] === 'Commercial') $chosen = $ir;
        if (!$chosen) foreach ($invRows as $ir) if ($ir['invoice_type'] === 'Proforma') $chosen = $ir;
        $invUsd = aam_usd((string)($chosen['total_usd'] ?? $o['total_usd']));

        $ps = $pdo->prepare('SELECT COALESCE(SUM(pa.amount_usd), 0) FROM payment_allocations pa JOIN invoices i ON i.id = pa.invoice_id WHERE i.order_id = ? AND pa.status = "Active"');
        $ps->execute([$oid]);
        $paidUsd = aam_usd((string)$ps->fetchColumn());

        $ss = $pdo->prepare('SELECT * FROM order_cost_snapshots WHERE order_id = ?');
        $ss->execute([$oid]);
        $snaps = $ss->fetchAll();
        $linkedExp = array_filter($expenses, fn($e) => $e['order_id'] === $oid);
        foreach ($linkedExp as $le) $linkedExpIds[$le['id']] = true;
        $direct = '0.00';
        $purchExpUsd = '0.00';
        foreach ($linkedExp as $le) {
            if ($le['category'] === 'Purchase') $purchExpUsd = aam_add($purchExpUsd, (string)$le['amount_usd']);
            else $direct = aam_add($direct, (string)$le['amount_usd']);
        }

        $cogs = '0.00';
        $missing = [];
        if ($snaps) {
            foreach ($snaps as $sn) {
                if ((int)$sn['authorized_zero_cost'] === 1) continue;
                if ($sn['acquisition_cost_usd'] !== null && $sn['acquisition_cost_usd'] !== '') {
                    $cogs = aam_add($cogs, (string)$sn['acquisition_cost_usd']);
                } elseif (aam_cmp($purchExpUsd, '0.00') > 0) {
                    $cogs = aam_add($cogs, $purchExpUsd);
                    $purchExpUsd = '0.00';
                } else {
                    $missing[] = $sn['original_purchase_amount'] && !$sn['exchange_rate']
                        ? "Missing exchange rate for {$sn['stock_id']}"
                        : "Missing acquisition cost for {$sn['stock_id']}";
                }
            }
        } elseif (aam_cmp($purchExpUsd, '0.00') > 0) {
            $cogs = $purchExpUsd;
        } else {
            $missing[] = 'No linked vehicle or Purchase cost recorded';
        }

        $complete = empty($missing);
        $settled = in_array($o['status'], ['Paid','In Fulfillment','Shipped','Delivered'], true) && !$o['needs_review'] && aam_cmp($invUsd, '0.00') > 0 && aam_cmp($paidUsd, $invUsd) >= 0;
        $invoicedTotal = aam_add($invoicedTotal, $invUsd);
        $directExpTotal = aam_add($directExpTotal, $direct);

        if ($complete) {
            $prof = aam_sub(aam_sub($invUsd, $cogs), $direct);
            $confirmedCogs = aam_add($confirmedCogs, $cogs);
            if ($settled) {
                $realizedRev = aam_add($realizedRev, $invUsd);
                $realizedProfit = aam_add($realizedProfit, $prof);
            } else {
                $expectedRev = aam_add($expectedRev, $invUsd);
                $expectedProfit = aam_add($expectedProfit, $prof);
            }
            $margin = aam_cmp($invUsd, '0.00') > 0 ? number_format((float)aam_div(aam_mul($prof, '100', 4), $invUsd, 4), 2, '.', '') : '0.00';
            $breakdown[] = ['order_id' => $oid, 'order_no' => $o['order_no'], 'created_at' => $o['created_at'] ?? '', 'invoiced_usd' => $invUsd, 'verified_paid_usd' => $paidUsd, 'cogs_usd' => $cogs, 'direct_expenses_usd' => $direct, 'expected_profit_usd' => $settled ? '0.00' : $prof, 'realized_profit_usd' => $settled ? $prof : '0.00', 'margin_pct' => $margin, 'cost_complete' => true, 'is_settled' => $settled, 'warning' => ''];
        } else {
            $incompleteVal = aam_add($incompleteVal, $invUsd);
            $reason = implode('; ', $missing);
            $incompleteDeals[] = ['order_id' => $oid, 'order_no' => $o['order_no'], 'invoiced_usd' => $invUsd, 'reason' => $reason];
            $breakdown[] = ['order_id' => $oid, 'order_no' => $o['order_no'], 'created_at' => $o['created_at'] ?? '', 'invoiced_usd' => $invUsd, 'verified_paid_usd' => $paidUsd, 'cogs_usd' => $cogs, 'direct_expenses_usd' => $direct, 'expected_profit_usd' => null, 'realized_profit_usd' => null, 'margin_pct' => null, 'cost_complete' => false, 'is_settled' => $settled, 'warning' => $reason];
        }
    }

    // Include unallocated direct expenses (not linked to a specific order) in total direct expenses
    $unallocatedDirect = '0.00';
    foreach ($expenses as $ex) {
        if (!empty($linkedExpIds[$ex['id']])) continue;
        if (($ex['category'] ?? '') === 'Purchase') continue;
        $unallocatedDirect = aam_add($unallocatedDirect, (string)$ex['amount_usd']);
    }
    $directExpTotal = aam_add($directExpTotal, $unallocatedDirect);

    $cash = aam_usd((string)$pdo->query("SELECT COALESCE(SUM(amount_usd), 0) FROM payments WHERE status = 'Verified'")->fetchColumn());
    $outstanding = aam_cmp($invoicedTotal, $cash) > 0 ? aam_sub($invoicedTotal, $cash) : '0.00';
    $realizedMargin = aam_cmp($realizedRev, '0.00') > 0 ? number_format((float)aam_div(aam_mul($realizedProfit, '100', 4), $realizedRev, 4), 2, '.', '') : '0.00';
    $expectedMargin = aam_cmp($expectedRev, '0.00') > 0 ? number_format((float)aam_div(aam_mul($expectedProfit, '100', 4), $expectedRev, 4), 2, '.', '') : '0.00';

    return [
        'report_label' => 'Management Reporting (Unaudited)',
        'quoted_revenue_usd' => $quoted,
        'invoiced_sales_usd' => $invoicedTotal,
        'cash_received_usd' => $cash,
        'outstanding_usd' => $outstanding,
        'cogs_usd' => $confirmedCogs,
        'direct_expenses_usd' => $directExpTotal,
        'total_cost_usd' => aam_add($confirmedCogs, $directExpTotal),
        'expected_revenue_usd' => $expectedRev,
        'expected_profit_usd' => $expectedProfit,
        'expected_margin_pct' => $expectedMargin,
        'realized_revenue_usd' => $realizedRev,
        'realized_deal_profit_usd' => $realizedProfit,
        'profit_margin_pct' => $realizedMargin,
        'has_incomplete_costs' => count($incompleteDeals) > 0,
        'incomplete_cost_count' => count($incompleteDeals),
        'incomplete_cost_value_usd' => $incompleteVal,
        'incomplete_cost_deals' => $incompleteDeals,
        'deal_breakdown' => $breakdown,
    ];
}
