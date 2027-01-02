<?php
/**
 * Bootstrap: Config loader, PDO MySQL connection, exact decimal helpers, JSON & CSV helpers.
 */

declare(strict_types=1);

function aam_config(): array
{
    static $cfg = null;
    if ($cfg !== null) {
        return $cfg;
    }
    $localFile = __DIR__ . '/config.php';
    if (file_exists($localFile)) {
        $cfg = require $localFile;
    } else {
        $cfg = require __DIR__ . '/config.example.php';
    }
    return $cfg;
}

function aam_db(): PDO
{
    static $pdo = null;
    if ($pdo !== null) {
        return $pdo;
    }
    $c = aam_config()['db'];
    $dsn = sprintf(
        'mysql:host=%s;port=%s;dbname=%s;charset=%s',
        $c['host'],
        $c['port'],
        $c['name'],
        $c['charset']
    );
    $pdo = new PDO($dsn, $c['user'], $c['pass'], [
        PDO::ATTR_ERRMODE => PDO::ERRMODE_EXCEPTION,
        PDO::ATTR_DEFAULT_FETCH_MODE => PDO::FETCH_ASSOC,
        PDO::ATTR_EMULATE_PREPARES => false,
    ]);
    return $pdo;
}

function aam_now(): string
{
    return gmdate('Y-m-d\TH:i:s\Z');
}

function aam_uid(string $prefix): string
{
    return $prefix . '-' . strtoupper(bin2hex(random_bytes(5)));
}

function aam_dec_norm($val, string $default = '0.00'): string
{
    if ($val === null || trim((string)$val) === '') {
        return $default;
    }
    $s = str_replace(',', '', trim((string)$val));
    if (!is_numeric($s)) {
        return $default;
    }
    return function_exists('bcadd') ? bcadd($s, '0', 6) : number_format((float)$s, 6, '.', '');
}

function aam_usd($val): string
{
    $s = aam_dec_norm($val, '0.00');
    if (function_exists('bcadd')) {
        // Half-up rounding to 2 decimals using pure decimal arithmetic
        $neg = str_starts_with($s, '-');
        $abs = ltrim($s, '-');
        $rounded = bcadd($abs, '0.005', 6);
        $parts = explode('.', $rounded);
        $out = $parts[0] . '.' . substr($parts[1] ?? '00', 0, 2);
        return ($neg && $out !== '0.00') ? '-' . $out : $out;
    }
    return number_format((float)$s, 2, '.', '');
}

function aam_add(string $a, string $b, int $scale = 2): string
{
    return function_exists('bcadd') ? bcadd(aam_dec_norm($a), aam_dec_norm($b), $scale) : number_format((float)$a + (float)$b, $scale, '.', '');
}

function aam_sub(string $a, string $b, int $scale = 2): string
{
    return function_exists('bcsub') ? bcsub(aam_dec_norm($a), aam_dec_norm($b), $scale) : number_format((float)$a - (float)$b, $scale, '.', '');
}

function aam_mul(string $a, string $b, int $scale = 2): string
{
    return function_exists('bcmul') ? bcmul(aam_dec_norm($a), aam_dec_norm($b), $scale) : number_format((float)$a * (float)$b, $scale, '.', '');
}

function aam_div(string $a, string $b, int $scale = 6): string
{
    $bn = aam_dec_norm($b, '0');
    if ((float)$bn == 0.0) {
        throw new InvalidArgumentException('Division by zero in currency conversion.');
    }
    return function_exists('bcdiv') ? bcdiv(aam_dec_norm($a), $bn, $scale) : number_format((float)$a / (float)$bn, $scale, '.', '');
}

function aam_cmp(string $a, string $b, int $scale = 2): int
{
    return function_exists('bccomp') ? bccomp(aam_dec_norm($a), aam_dec_norm($b), $scale) : ((float)$a <=> (float)$b);
}

function aam_json_body(): array
{
    $raw = file_get_contents('php://input');
    if (!$raw) {
        return [];
    }
    $decoded = json_decode($raw, true);
    return is_array($decoded) ? $decoded : [];
}

function aam_send_json($data, int $status = 200): void
{
    http_response_code($status);
    header('Content-Type: application/json; charset=utf-8');
    header('X-Content-Type-Options: nosniff');
    header('X-Frame-Options: DENY');
    echo json_encode($data, JSON_UNESCAPED_UNICODE | JSON_UNESCAPED_SLASHES);
    exit;
}

function aam_csv_safe($val): string
{
    $s = (string)($val ?? '');
    if ($s !== '' && in_array($s[0], ['=', '+', '-', '@', "\t", "\r"], true)) {
        return "'" . $s;
    }
    return $s;
}

function aam_client_ip(): string
{
    return substr((string)($_SERVER['REMOTE_ADDR'] ?? ''), 0, 64);
}
