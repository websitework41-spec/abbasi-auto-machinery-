<?php
/**
 * Abbasi Auto Machinery CRM — API Front Controller Entry Point.
 *
 * Resolves the private application directory (`router.php`) safely across:
 *   1. Explicit environment override (`AAM_APP_DIR`).
 *   2. Hostinger production layout:
 *        /home/uXXXX/domains/yourdomain.com/private/php-crm/app/router.php
 *      relative to:
 *        /home/uXXXX/domains/yourdomain.com/public_html/api/index.php
 *   3. Repository / local development layout:
 *        php-crm/app/router.php
 *      relative to:
 *        php-crm/public/api/index.php
 */

declare(strict_types=1);

$candidates = [];

$envDir = getenv('AAM_APP_DIR');
if ($envDir !== false && trim($envDir) !== '') {
    $candidates[] = rtrim($envDir, '/\\') . '/router.php';
}

// Hostinger production layout: public_html/api/index.php -> ../../private/php-crm/app/router.php
$candidates[] = dirname(__DIR__, 2) . '/private/php-crm/app/router.php';

// Repository / local layout: php-crm/public/api/index.php -> ../../app/router.php
$candidates[] = dirname(__DIR__, 2) . '/app/router.php';

$resolved = null;
foreach ($candidates as $path) {
    if (is_file($path)) {
        $resolved = $path;
        break;
    }
}

if ($resolved === null) {
    http_response_code(500);
    header('Content-Type: application/json; charset=utf-8');
    echo json_encode(['error' => 'CRM application bootstrap not found.']);
    exit(1);
}

require_once $resolved;
