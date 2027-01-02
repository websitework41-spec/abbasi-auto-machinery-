<?php
declare(strict_types=1);

function aam_public_inventory(PDO $pdo): array
{
    $rows = $pdo->query(
        'SELECT id, stock_id AS stockId, category, make, model, year, mileage, engine, transmission, fuel, drive, steering, color, doors_seats AS doorsSeats, origin, status, image, images_json, description
         FROM inventory WHERE is_published = 1 ORDER BY created_at DESC'
    )->fetchAll();
    foreach ($rows as &$r) {
        $r['images'] = json_decode((string)$r['images_json'], true) ?: [$r['image']];
        unset($r['images_json']);
    }
    return $rows;
}

function aam_list_inventory_crm(PDO $pdo, array $user): array
{
    $showCost = aam_has_perm($user, 'inventory.cost.view');
    $rows = $pdo->query(
        'SELECT i.*, h.id AS active_hold_id, h.hold_type AS active_hold_type, h.expires_at AS active_hold_expires_at,
                c.name AS active_hold_customer_name, s.name AS active_hold_staff_name
         FROM inventory i
         LEFT JOIN stock_holds h ON h.inventory_id = i.id AND h.status = "Active"
         LEFT JOIN customers c ON c.id = h.customer_id
         LEFT JOIN staff s ON s.id = h.staff_id
         ORDER BY i.updated_at DESC'
    )->fetchAll();
    foreach ($rows as &$r) {
        $r['images'] = json_decode((string)$r['images_json'], true) ?: [$r['image']];
        if (!$showCost) {
            unset($r['purchase_cost_jpy'], $r['purchase_fx_rate']);
        }
    }
    return $rows;
}

function aam_save_inventory(PDO $pdo, array $p, array $actor): array
{
    $stockId = trim((string)($p['stock_id'] ?? ''));
    $make = trim((string)($p['make'] ?? ''));
    $model = trim((string)($p['model'] ?? ''));
    if ($stockId === '' || $make === '' || $model === '') {
        throw new InvalidArgumentException('Stock ID, Make, and Model are required.');
    }
    $id = trim((string)($p['id'] ?? ''));
    $now = aam_now();
    $imgs = is_array($p['images'] ?? null) ? $p['images'] : (array)array_filter(array_map('trim', explode(',', (string)($p['images'] ?? 'hero.jpg'))));
    if (!$imgs) $imgs = ['hero.jpg'];
    $costJpy = isset($p['purchase_cost_jpy']) && trim((string)$p['purchase_cost_jpy']) !== '' ? aam_usd($p['purchase_cost_jpy']) : null;
    // NO silent 150.00 FX fallback!
    $fxRate = isset($p['purchase_fx_rate']) && trim((string)$p['purchase_fx_rate']) !== '' ? aam_dec_norm($p['purchase_fx_rate']) : null;
    $saleUsd = aam_usd($p['sale_price_usd'] ?? '0.00');

    if ($id !== '') {
        $pdo->prepare(
            'UPDATE inventory SET stock_id=?, category=?, make=?, model=?, year=?, chassis_no=?, mileage=?, engine=?, transmission=?, fuel=?, drive=?, steering=?, color=?, origin=?, yard_location=?, status=?, image=?, images_json=?, description=?, purchase_cost_jpy=?, purchase_fx_rate=?, sale_price_usd=?, updated_at=? WHERE id=?'
        )->execute([
            $stockId, $p['category'] ?? 'cars', $make, $model, (int)($p['year'] ?? 2024),
            $p['chassis_no'] ?? '', $p['mileage'] ?? '', $p['engine'] ?? '', $p['transmission'] ?? '',
            $p['fuel'] ?? '', $p['drive'] ?? '', $p['steering'] ?? '', $p['color'] ?? '',
            $p['origin'] ?? 'Japan', $p['yard_location'] ?? 'Gunma HQ Yard',
            $p['status'] ?? 'Available', $imgs[0], json_encode($imgs), $p['description'] ?? '',
            $costJpy, $fxRate, $saleUsd, $now, $id,
        ]);
        $action = 'Inventory Updated';
    } else {
        $id = 'veh-' . substr(bin2hex(random_bytes(4)), 0, 8);
        $pdo->prepare(
            'INSERT INTO inventory (id, stock_id, category, make, model, year, chassis_no, mileage, engine, transmission, fuel, drive, steering, color, origin, yard_location, status, is_published, image, images_json, description, purchase_cost_jpy, purchase_fx_rate, sale_price_usd, created_at, updated_at)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?)'
        )->execute([
            $id, $stockId, $p['category'] ?? 'cars', $make, $model, (int)($p['year'] ?? 2024),
            $p['chassis_no'] ?? '', $p['mileage'] ?? '', $p['engine'] ?? '', $p['transmission'] ?? '',
            $p['fuel'] ?? '', $p['drive'] ?? '', $p['steering'] ?? '', $p['color'] ?? '',
            $p['origin'] ?? 'Japan', $p['yard_location'] ?? 'Gunma HQ Yard',
            $p['status'] ?? 'Available', $imgs[0], json_encode($imgs), $p['description'] ?? '',
            $costJpy, $fxRate, $saleUsd, $now, $now,
        ]);
        $action = 'Inventory Added';
    }
    aam_log_audit($pdo, 'Inventory', $action, 'inventory', $id, "{$stockId}: {$make} {$model}", $actor);
    $st = $pdo->prepare('SELECT * FROM inventory WHERE id = ?');
    $st->execute([$id]);
    return $st->fetch();
}

function aam_place_hold(PDO $pdo, string $invId, array $p, array $actor): array
{
    $pdo->beginTransaction();
    try {
        // InnoDB row lock prevents concurrent double-booking
        $st = $pdo->prepare('SELECT * FROM inventory WHERE id = ? FOR UPDATE');
        $st->execute([$invId]);
        $inv = $st->fetch();
        if (!$inv) throw new InvalidArgumentException('Vehicle not found.');
        if (!in_array($inv['status'], ['Available', 'New Arrival'], true)) {
            throw new InvalidArgumentException("Cannot hold {$inv['stock_id']}: status is currently {$inv['status']}.");
        }
        $active = $pdo->prepare('SELECT id FROM stock_holds WHERE inventory_id = ? AND status = "Active" FOR UPDATE');
        $active->execute([$invId]);
        if ($active->fetch()) {
            throw new InvalidArgumentException('Vehicle already has an active hold.');
        }
        $holdType = ($p['hold_type'] ?? 'On Hold') === 'Reserved' ? 'Reserved' : 'On Hold';
        $hours = max(1, min(168, (int)($p['hours'] ?? 48)));
        $expires = gmdate('Y-m-d\TH:i:s\Z', time() + $hours * 3600);
        $hid = aam_uid('HLD');
        $now = aam_now();
        $pdo->prepare('INSERT INTO stock_holds (id, inventory_id, customer_id, staff_id, hold_type, status, expires_at, notes, created_at) VALUES (?, ?, ?, ?, ?, "Active", ?, ?, ?)')
            ->execute([$hid, $invId, $p['customer_id'] ?: null, $actor['id'], $holdType, $expires, $p['notes'] ?? '', $now]);
        $pdo->prepare('UPDATE inventory SET status = ?, updated_at = ? WHERE id = ?')->execute([$holdType, $now, $invId]);
        aam_log_audit($pdo, 'Inventory', "Stock {$holdType}", 'stock_hold', $hid, "{$inv['stock_id']} held ({$holdType}) until {$expires}", $actor);
        $pdo->commit();
        return ['id' => $hid, 'status' => $holdType, 'expires_at' => $expires];
    } catch (Throwable $e) {
        $pdo->rollBack();
        throw $e;
    }
}

function aam_release_hold(PDO $pdo, string $holdId, string $reason, array $actor): array
{
    $pdo->beginTransaction();
    try {
        $st = $pdo->prepare('SELECT * FROM stock_holds WHERE id = ? FOR UPDATE');
        $st->execute([$holdId]);
        $h = $st->fetch();
        if (!$h || $h['status'] !== 'Active') throw new InvalidArgumentException('Active hold not found.');
        $now = aam_now();
        $pdo->prepare('UPDATE stock_holds SET status = "Released", released_at = ?, released_by = ?, release_reason = ? WHERE id = ?')
            ->execute([$now, $actor['id'], $reason, $holdId]);
        $pdo->prepare('UPDATE inventory SET status = "Available", updated_at = ? WHERE id = ?')->execute([$now, $h['inventory_id']]);
        aam_log_audit($pdo, 'Inventory', 'Stock Hold Released', 'stock_hold', $holdId, "Released hold {$holdId}: {$reason}", $actor);
        $pdo->commit();
        return ['id' => $holdId, 'status' => 'Released'];
    } catch (Throwable $e) {
        $pdo->rollBack();
        throw $e;
    }
}
