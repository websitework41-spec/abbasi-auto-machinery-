<?php
/**
 * Local Development Configuration Template (localhost only, NEVER for production).
 * Copy to `config.php` outside Git (ignored by .gitignore) or pass AAM_* env vars.
 */

return [
    'env' => 'local',
    'db' => [
        'host' => getenv('AAM_DB_HOST') ?: '127.0.0.1',
        'port' => getenv('AAM_DB_PORT') ?: '3307',
        'name' => getenv('AAM_DB_NAME') ?: 'aam_crm_local',
        'user' => getenv('AAM_DB_USER') ?: 'aam_local',
        'pass' => getenv('AAM_DB_PASS') ?: 'CHANGE_ME_LOCAL_ONLY',
        'charset' => 'utf8mb4',
    ],
    // Leave empty in local tests when bootstrapping Owner via setup form or CLI
    'setup_token' => getenv('AAM_SETUP_TOKEN') ?: '',
    'storage_dir' => getenv('AAM_STORAGE_DIR') ?: dirname(__DIR__) . '/storage',
    'session_cookie' => 'aam_session',
    'session_ttl_seconds' => 60 * 60 * 12,
    'secure_cookies' => false, // localhost HTTP only
];
