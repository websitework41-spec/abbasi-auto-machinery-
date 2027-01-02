<?php
/**
 * Hostinger Cron Job Scheduler (CLI only).
 * Example Hostinger cPanel/hPanel Cron command (every 15 minutes):
 *   /usr/bin/php /home/uXXXX/domains/yourdomain.com/private/php-crm/cron/scheduler.php
 *
 * Performs idempotent maintenance:
 *   1. Releases expired vehicle reservations (holds).
 *   2. Creates overdue/due-today task reminder notifications (deduplicated by event_key).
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
             WHERE status = 'Active' AND expires_at != '' AND expires_at <= ?
             FOR UPDATE"
        );
        $st->execute([$now]);
        $expired = $st->fetchAll();

        foreach ($expired as $h) {
            $pdo->prepare("UPDATE stock_holds SET status = 'Expired', release_reason = 'Auto-expired by scheduler', updated_at = ? WHERE id = ?")
                ->execute([$now, $h['id']]);
            $pdo->prepare("UPDATE inventory SET status = 'Available', updated_at = ? WHERE id = ? AND status = 'Reserved'")
                ->execute([$now, $h['inventory_id']]);
            aam_log_audit($pdo, 'Inventory', 'Hold Expired', 'stock_hold', $h['id'], "Auto-expired hold on {$h['inventory_id']}", ['id' => 'SYSTEM', 'full_name' => 'Cron Scheduler', 'role' => 'Owner']);
            $releasedHolds++;
        }
        $pdo->commit();
    } catch (Throwable $e) {
        $pdo->rollBack();
        throw $e;
    }

    // 2. Create due/overdue task reminders (idempotent via UNIQUE event_key)
    $stTasks = $pdo->prepare(
        "SELECT id, title, due_at, assigned_staff_id, related_entity_type, related_entity_id
         FROM tasks
         WHERE status IN ('Open', 'In Progress')
           AND due_at != ''
           AND SUBSTR(due_at, 1, 10) <= ?"
    );
    $stTasks->execute([$today]);
    $tasks = $stTasks->fetchAll();

    $insNotif = $pdo->prepare(
        "INSERT IGNORE INTO notifications (id, event_key, staff_id, severity, title, body, link_path, created_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?)"
    );
    foreach ($tasks as $t) {
        $isOverdue = substr($t['due_at'], 0, 10) < $today;
        $eventKey = ($isOverdue ? 'task-overdue:' : 'task-due:') . $t['id'] . ':' . $today;
        $insNotif->execute([
            aam_uid('NTF'),
            $eventKey,
            $t['assigned_staff_id'] ?: null,
            $isOverdue ? 'warning' : 'info',
            $isOverdue ? 'Overdue Follow-up' : 'Follow-up Due Today',
            $t['title'] . ' (Due: ' . substr($t['due_at'], 0, 10) . ')',
            '/crm/tasks',
            $now,
        ]);
        if ($insNotif->rowCount() > 0) {
            $createdReminders++;
        }
    }

    return [
        'ran_at' => $now,
        'released_holds' => $releasedHolds,
        'created_reminders' => $createdReminders,
    ];
}

$result = aam_run_scheduler(aam_db());
echo json_encode($result, JSON_PRETTY_PRINT) . "\n";
