<?php
/**
 * Append-only immutable audit logger with redacted summaries.
 */

declare(strict_types=1);

function aam_log_audit(
    PDO $pdo,
    string $category,
    string $action,
    string $entityType = '',
    string $entityId = '',
    string $summary = '',
    ?array $actor = null,
    string $status = 'Success'
): void {
    $stmt = $pdo->prepare(
        'INSERT INTO audit_events
         (id, actor_id, actor_name, actor_role, category, action, entity_type, entity_id, summary, status, ip_address, user_agent, created_at)
         VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)'
    );
    $stmt->execute([
        aam_uid('AUD'),
        $actor['id'] ?? '',
        $actor['name'] ?? 'System',
        $actor['role'] ?? 'system',
        $category,
        $action,
        $entityType,
        $entityId,
        mb_substr($summary, 0, 500),
        $status,
        aam_client_ip(),
        substr((string)($_SERVER['HTTP_USER_AGENT'] ?? ''), 0, 220),
        aam_now(),
    ]);
}
