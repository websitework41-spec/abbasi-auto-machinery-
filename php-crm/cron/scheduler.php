<?php
/**
 * Hostinger Cron Job Scheduler (CLI only).
 * Example Hostinger hPanel Cron command (every 15 minutes):
 *   /usr/bin/php /home/uXXXX/domains/yourdomain.com/private/php-crm/cron/scheduler.php
 */

declare(strict_types=1);

if (PHP_SAPI !== 'cli') {
    http_response_code(403);
    exit("CLI only.\n");
}

require_once __DIR__ . '/../app/bootstrap.php';
require_once __DIR__ . '/../app/audit.php';

function aam_run_scheduler(PDO $pdo): array
{
    $now = aam_now();
    $today = substr($now, 0, 10);
    $releasedHolds = 0;
    $createdReminders = 0;

    // 1. Release expired reservations safely inside transaction
    $pdo->beginTransaction();
    try {
        $st = $pdo->prepare(
            "SELECT id, inventory_id FROM stock_holds
             WHERE status = 'Active' AND expires_at IS NOT NULL AND expires_at != '' AND expires_at <= ?
             FOR UPDATE"
        );
        $st->execute([$now]);
        $expired = $st->fetchAll();

        foreach ($expired as $h) {
            $pdo->prepare("UPDATE stock_holds SET status = 'Expired', released_at = ?, release_reason = 'Auto-expired by scheduler' WHERE id = ?")
                ->execute([$now, $h['id']]);
            $pdo->prepare("UPDATE inventory SET status = 'Available', updated_at = ? WHERE id = ? AND status IN ('Reserved','On Hold')")
                ->execute([$now, $h['inventory_id']]);
            aam_log_audit($pdo, 'Inventory', 'Hold Expired', 'stock_hold', $h['id'], "Auto-expired hold on {$h['inventory_id']}", ['id' => 'SYSTEM', 'name' => 'Cron Scheduler', 'role' => 'owner']);
            $releasedHolds++;
        }
        $pdo->commit();
    } catch (Throwable $e) {
        $pdo->rollBack();
        throw $e;
    }

    // 2. Create due/overdue task reminders (idempotent via UNIQUE event_key)
    $stTasks = $pdo->prepare(
        "SELECT id, title, due_at, assigned_to FROM tasks
         WHERE status = 'Open' AND due_at != '' AND SUBSTR(due_at, 1, 10) <= ?"
    );
    $stTasks->execute([$today]);
    $insNotif = $pdo->prepare(
        "INSERT IGNORE INTO notifications (id, staff_id, event_key, kind, title, body, link, is_read, created_at)
         VALUES (?, ?, ?, ?, ?, ?, '/crm/tasks', 0, ?)"
    );
    foreach ($stTasks->fetchAll() as $t) {
        if (empty($t['assigned_to'])) continue;
        $isOverdue = substr($t['due_at'], 0, 10) < $today;
        $eventKey = ($isOverdue ? 'task-overdue:' : 'task-due:') . $t['id'] . ':' . $today;
        $insNotif->execute([
            aam_uid('NTF'),
            $t['assigned_to'],
            $eventKey,
            $isOverdue ? 'warning' : 'info',
            $isOverdue ? 'Overdue Follow-up' : 'Follow-up Due Today',
            $t['title'] . ' (Due: ' . substr($t['due_at'], 0, 10) . ')',
            $now,
        ]);
        if ($insNotif->rowCount() > 0) $createdReminders++;
    }

    return ['ran_at' => $now, 'released_holds' => $releasedHolds, 'created_reminders' => $createdReminders];
}

echo json_encode(aam_run_scheduler(aam_db()), JSON_PRETTY_PRINT) . "\n";
