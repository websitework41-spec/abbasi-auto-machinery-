<?php
/**
 * Local Development Router for PHP built-in server (`php -S 127.0.0.1:8088`).
 * Emulates Hostinger Apache `.htaccess` rewrite rules locally.
 * CLI-server only — never used on Apache/Hostinger production.
 */

declare(strict_types=1);

if (PHP_SAPI !== 'cli-server') {
    http_response_code(403);
    exit('Local cli-server router only.');
}

$uriPath = parse_url($_SERVER['REQUEST_URI'] ?? '/', PHP_URL_PATH) ?: '/';
$docRoot = rtrim((string)($_SERVER['DOCUMENT_ROOT'] ?? __DIR__), '/\\');

// Block private directories / sensitive extensions just like .htaccess
if (preg_match('#^/(app|cron|database|storage|backups|private|private_files|vendor)(/|$)#i', $uriPath)
    || preg_match('#\.(sql|sqlite|db|log|bak|ini|sh|py)$#i', $uriPath)
    || preg_match('#(^|/)\.(git|env|htaccess)#i', $uriPath)) {
    http_response_code(403);
    header('Content-Type: application/json; charset=utf-8');
    echo json_encode(['error' => 'Forbidden']);
    return true;
}

// Route /api/* and /crm/print/* through the API front controller
if (preg_match('#^/api(/|$)#', $uriPath) || preg_match('#^/crm/print/(quote|invoice)/[^/]+$#', $uriPath)) {
    require $docRoot . '/api/index.php';
    return true;
}

// Serve static file if it exists directly in the simulated public_html root
$candidate = realpath($docRoot . $uriPath);
if ($candidate !== false && str_starts_with($candidate, realpath($docRoot)) && is_file($candidate)) {
    return false;
}

// Route /crm and /crm/* SPA deep links to crm/app.html
if ($uriPath === '/crm' || str_starts_with($uriPath, '/crm/')) {
    $appHtml = $docRoot . '/crm/app.html';
    if (is_file($appHtml)) {
        header('Content-Type: text/html; charset=utf-8');
        readfile($appHtml);
        return true;
    }
}

// Default / -> index.html
if ($uriPath === '/' && is_file($docRoot . '/index.html')) {
    header('Content-Type: text/html; charset=utf-8');
    readfile($docRoot . '/index.html');
    return true;
}

return false;
