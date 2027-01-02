<?php
/**
 * Authentication, sessions, CSRF, login throttling, TOTP 2FA, and 5-role RBAC matrix.
 */

declare(strict_types=1);

const AAM_ROLE_PERMS = [
    'owner' => ['*'],
    'manager' => [
        'leads.view','leads.manage','leads.assign','customers.view','customers.manage',
        'deals.view','deals.manage','tasks.view','tasks.manage','comms.view','comms.manage',
        'inventory.view','inventory.manage','inventory.hold','inventory.cost.view',
        'sourcing.view','sourcing.manage','quotes.view','quotes.manage','orders.view',
        'invoices.view','invoices.manage','payments.view','payments.upload_proof','payments.verify',
        'expenses.view','expenses.manage','shipments.view','shipments.manage','shipments.release_bl',
        'documents.view','documents.manage','reports.view','reports.profit','reports.export',
        'staff.view','settings.view','audit.view',
    ],
    'sales' => [
        'leads.view','leads.manage','customers.view','customers.manage','deals.view','deals.manage',
        'tasks.view','tasks.manage','comms.view','comms.manage','inventory.view','inventory.hold',
        'sourcing.view','sourcing.manage','quotes.view','quotes.manage','orders.view','invoices.view',
        'payments.view','payments.upload_proof','shipments.view','documents.view','reports.view',
    ],
    'finance' => [
        'customers.view','orders.view','invoices.view','invoices.manage','payments.view',
        'payments.upload_proof','payments.verify','payments.reverse','expenses.view','expenses.manage',
        'inventory.view','inventory.cost.view','documents.view','documents.manage',
        'reports.view','reports.profit','reports.export','audit.view',
    ],
    'logistics' => [
        'customers.view','inventory.view','orders.view','shipments.view','shipments.manage',
        'shipments.release_bl','documents.view','documents.manage','tasks.view','tasks.manage',
    ],
];

function aam_perms_for_role(string $role): array
{
    if ($role === 'owner') {
        $all = array_merge(
            ['staff.manage','settings.bank.edit','migration.manage','settings.manage'],
            ...array_values(array_filter(AAM_ROLE_PERMS, fn($k) => $k !== 'owner', ARRAY_FILTER_USE_KEY))
        );
        return array_values(array_unique($all));
    }
    return AAM_ROLE_PERMS[$role] ?? [];
}

function aam_has_perm(array $user, ?string $perm): bool
{
    if ($perm === null || $perm === '') {
        return true;
    }
    if (($user['role'] ?? '') === 'owner') {
        return true;
    }
    return in_array($perm, aam_perms_for_role($user['role'] ?? ''), true);
}

function aam_sanitize_user(array $row): array
{
    return [
        'id' => $row['id'],
        'name' => $row['name'],
        'email' => $row['email'],
        'phone' => $row['phone'] ?? '',
        'role' => $row['role'],
        'department' => $row['department'] ?? '',
        'status' => $row['status'],
        'mfa_enabled' => (bool)$row['mfa_enabled'],
        'permissions' => aam_perms_for_role($row['role']),
    ];
}

function aam_set_session_cookie(string $token, int $ttl): void
{
    $cfg = aam_config();
    setcookie($cfg['session_cookie'], $token, [
        'expires' => time() + $ttl,
        'path' => '/',
        'secure' => (bool)$cfg['secure_cookies'],
        'httponly' => true,
        'samesite' => 'Lax',
    ]);
}

function aam_needs_setup(PDO $pdo): bool
{
    $cnt = (int)$pdo->query("SELECT COUNT(*) FROM staff WHERE role = 'owner'")->fetchColumn();
    return $cnt === 0;
}

function aam_setup_owner(PDO $pdo, array $payload): array
{
    if (!aam_needs_setup($pdo)) {
        throw new RuntimeException('Initial Owner account already exists. Public setup is disabled.');
    }
    $cfg = aam_config();
    if (!empty($cfg['setup_token'])) {
        $provided = (string)($payload['setup_token'] ?? $_SERVER['HTTP_X_SETUP_TOKEN'] ?? '');
        if (!hash_equals($cfg['setup_token'], $provided)) {
            throw new RuntimeException('Invalid or missing single-use setup authorization token.');
        }
    }
    $name = trim((string)($payload['name'] ?? ''));
    $email = strtolower(trim((string)($payload['email'] ?? '')));
    $pass = (string)($payload['password'] ?? '');
    if ($name === '' || !filter_var($email, FILTER_VALIDATE_EMAIL) || strlen($pass) < 8) {
        throw new InvalidArgumentException('Valid name, email, and password (min 8 chars) are required.');
    }
    $id = aam_uid('EMP');
    $now = aam_now();
    $hash = password_hash($pass, PASSWORD_DEFAULT);
    $pdo->prepare(
        'INSERT INTO staff (id, name, email, phone, role, department, status, password_hash, created_at, updated_at)
         VALUES (?, ?, ?, ?, "owner", "Executive", "Active", ?, ?, ?)'
    )->execute([$id, $name, $email, trim((string)($payload['phone'] ?? '')), $hash, $now, $now]);
    $user = $pdo->query("SELECT * FROM staff WHERE id = " . $pdo->quote($id))->fetch();
    aam_log_audit($pdo, 'Auth', 'Initial Owner Created', 'staff', $id, "Created initial owner {$email}", $user);
    return aam_sanitize_user($user);
}

function aam_base32_decode(string $b32): string
{
    $alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
    $clean = strtoupper(preg_replace('/[^A-Z2-7]/', '', $b32));
    $bits = '';
    for ($i = 0, $n = strlen($clean); $i < $n; $i++) {
        $pos = strpos($alphabet, $clean[$i]);
        if ($pos === false) continue;
        $bits .= str_pad(decbin($pos), 5, '0', STR_PAD_LEFT);
    }
    $out = '';
    for ($i = 0; $i + 8 <= strlen($bits); $i += 8) {
        $out .= chr(bindec(substr($bits, $i, 8)));
    }
    return $out;
}

function aam_totp_code(string $secret, int $timeSlice): string
{
    $key = aam_base32_decode($secret);
    $msg = pack('N*', 0) . pack('N*', $timeSlice);
    $hm = hash_hmac('sha1', $msg, $key, true);
    $offset = ord($hm[19]) & 0x0F;
    $val = (unpack('N', substr($hm, $offset, 4))[1] & 0x7FFFFFFF) % 1000000;
    return str_pad((string)$val, 6, '0', STR_PAD_LEFT);
}

function aam_verify_totp(string $secret, string $code): bool
{
    $code = trim($code);
    if (!preg_match('/^\d{6}$/', $code)) return false;
    $ts = intdiv(time(), 30);
    for ($i = -1; $i <= 1; $i++) {
        if (hash_equals(aam_totp_code($secret, $ts + $i), $code)) {
            return true;
        }
    }
    return false;
}

function aam_generate_totp_secret(): string
{
    $alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567';
    $s = '';
    for ($i = 0; $i < 32; $i++) {
        $s .= $alphabet[random_int(0, 31)];
    }
    return $s;
}

function aam_login(PDO $pdo, array $payload): array
{
    $email = strtolower(trim((string)($payload['email'] ?? '')));
    $pass = (string)($payload['password'] ?? '');
    $totp = (string)($payload['totp_code'] ?? '');
    $stmt = $pdo->prepare('SELECT * FROM staff WHERE email = ?');
    $stmt->execute([$email]);
    $user = $stmt->fetch();
    if (!$user) {
        aam_log_audit($pdo, 'Auth', 'Login Failed', 'staff', '', "Unknown email {$email}", null, 'Warning');
        throw new RuntimeException('Invalid email or password.');
    }
    if ($user['status'] !== 'Active') {
        throw new RuntimeException('Account is deactivated.');
    }
    if (!empty($user['locked_until']) && $user['locked_until'] > aam_now()) {
        throw new RuntimeException('Account temporarily locked due to failed attempts.');
    }
    if (!password_verify($pass, $user['password_hash'])) {
        $fails = (int)$user['failed_logins'] + 1;
        $lock = $fails >= 5 ? gmdate('Y-m-d\TH:i:s\Z', time() + 900) : null;
        $pdo->prepare('UPDATE staff SET failed_logins = ?, locked_until = ? WHERE id = ?')->execute([$fails, $lock, $user['id']]);
        aam_log_audit($pdo, 'Auth', 'Login Failed', 'staff', $user['id'], "Bad password for {$email}", $user, 'Warning');
        throw new RuntimeException('Invalid email or password.');
    }
    if ((int)$user['mfa_enabled'] === 1) {
        if ($totp === '') {
            throw new RuntimeException('MFA_REQUIRED');
        }
        if (!aam_verify_totp((string)$user['mfa_secret'], $totp)) {
            throw new RuntimeException('Invalid 6-digit authenticator code.');
        }
    }

    $rawToken = bin2hex(random_bytes(32));
    $tokenHash = hash('sha256', $rawToken);
    $csrf = bin2hex(random_bytes(24));
    $ttl = (int)aam_config()['session_ttl_seconds'];
    $now = aam_now();
    $exp = gmdate('Y-m-d\TH:i:s\Z', time() + $ttl);

    $pdo->prepare('UPDATE staff SET failed_logins = 0, locked_until = NULL, last_active = ? WHERE id = ?')->execute([$now, $user['id']]);
    $pdo->prepare('INSERT INTO sessions (token_hash, staff_id, csrf_token, ip_address, user_agent, expires_at, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)')
        ->execute([$tokenHash, $user['id'], $csrf, aam_client_ip(), substr((string)($_SERVER['HTTP_USER_AGENT'] ?? ''), 0, 220), $exp, $now]);
    aam_set_session_cookie($rawToken, $ttl);
    aam_log_audit($pdo, 'Auth', 'Login Success', 'staff', $user['id'], "Signed in as {$email}", $user);
    return ['user' => aam_sanitize_user($user), 'csrf_token' => $csrf];
}

function aam_current_session(PDO $pdo): ?array
{
    $cookie = aam_config()['session_cookie'];
    $raw = (string)($_COOKIE[$cookie] ?? '');
    if ($raw === '') return null;
    $hash = hash('sha256', $raw);
    $stmt = $pdo->prepare(
        'SELECT s.token_hash, s.csrf_token, s.expires_at, s.revoked_at, u.*
         FROM sessions s JOIN staff u ON u.id = s.staff_id
         WHERE s.token_hash = ?'
    );
    $stmt->execute([$hash]);
    $row = $stmt->fetch();
    if (!$row || $row['revoked_at'] !== null || $row['expires_at'] < aam_now() || $row['status'] !== 'Active') {
        return null;
    }
    return ['user' => aam_sanitize_user($row), 'csrf_token' => $row['csrf_token'], 'token_hash' => $row['token_hash']];
}

function aam_require_auth(PDO $pdo, ?string $perm = null, bool $checkCsrf = false): array
{
    $sess = aam_current_session($pdo);
    if (!$sess) {
        aam_send_json(['error' => 'Authentication required.'], 401);
    }
    if ($checkCsrf) {
        $hdr = (string)($_SERVER['HTTP_X_CSRF_TOKEN'] ?? '');
        if ($hdr === '' || !hash_equals($sess['csrf_token'], $hdr)) {
            aam_send_json(['error' => 'Invalid CSRF token.'], 403);
        }
    }
    if (!aam_has_perm($sess['user'], $perm)) {
        aam_send_json(['error' => 'Permission denied.'], 403);
    }
    return $sess;
}
