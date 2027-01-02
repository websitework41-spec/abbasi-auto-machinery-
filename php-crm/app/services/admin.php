<?php
declare(strict_types=1);

function aam_list_audit(PDO $pdo, array $qs): array
{
    $where = ['1=1'];
    $params = [];
    foreach (['actor_id', 'action', 'entity_type'] as $k) {
        if (!empty($qs[$k])) { $where[] = "{$k} = ?"; $params[] = trim((string)$qs[$k]); }
    }
    if (!empty($qs['date_from'])) { $where[] = 'SUBSTR(created_at,1,10) >= ?'; $params[] = trim((string)$qs['date_from']); }
    if (!empty($qs['date_to'])) { $where[] = 'SUBSTR(created_at,1,10) <= ?'; $params[] = trim((string)$qs['date_to']); }
    if (!empty($qs['q'])) {
        $q = '%' . strtolower(trim((string)$qs['q'])) . '%';
        $where[] = '(LOWER(id) LIKE ? OR LOWER(entity_id) LIKE ? OR LOWER(summary) LIKE ? OR LOWER(actor_name) LIKE ? OR LOWER(action) LIKE ?)';
        array_push($params, $q, $q, $q, $q, $q);
    }
    $limit = min(200, max(1, (int)($qs['limit'] ?? 50)));
    $offset = max(0, (int)($qs['offset'] ?? 0));
    $wSql = implode(' AND ', $where);
    $stCnt = $pdo->prepare("SELECT COUNT(*) FROM audit_events WHERE {$wSql}");
    $stCnt->execute($params);
    $total = (int)$stCnt->fetchColumn();
    $st = $pdo->prepare("SELECT * FROM audit_events WHERE {$wSql} ORDER BY created_at DESC LIMIT {$limit} OFFSET {$offset}");
    $st->execute($params);
    return [
        'items' => $st->fetchAll(),
        'total' => $total,
        'actions' => $pdo->query("SELECT DISTINCT action FROM audit_events ORDER BY action ASC")->fetchAll(PDO::FETCH_COLUMN),
        'entity_types' => $pdo->query("SELECT DISTINCT entity_type FROM audit_events WHERE entity_type != '' ORDER BY entity_type ASC")->fetchAll(PDO::FETCH_COLUMN),
        'actors' => $pdo->query("SELECT DISTINCT actor_id, actor_name FROM audit_events WHERE actor_id != '' ORDER BY actor_name ASC")->fetchAll(),
    ];
}
