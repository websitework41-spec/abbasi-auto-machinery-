<?php
/**
 * Abbasi Auto Machinery CRM — Configuration Template
 * Copy this file to config.php (outside public_html or blocked by .htaccess)
 * and fill in your Hostinger MySQL credentials. NEVER commit config.php!
 */

return [
    'env' => getenv('AAM_ENV') ?: 'production', // 'local' | 'production'
    'db' => [
        'host' => getenv('AAM_DB_HOST') ?: '127.0.0.1',
        'port' => getenv('AAM_DB_PORT') ?: '3306',
        'name' => getenv('AAM_DB_NAME') ?: 'YOUR_HOSTINGER_DB_NAME',
        'user' => getenv('AAM_DB_USER') ?: 'YOUR_HOSTINGER_DB_USER',
        'pass' => getenv('AAM_DB_PASS') ?: 'YOUR_STRONG_DB_PASSWORD',
        'charset' => 'utf8mb4',
    ],
    // Single-use token required to create the first Owner account on production.
    // Leave empty in local tests if using CLI seeding. Clear/rotate after setup.
    'setup_token' => getenv('AAM_SETUP_TOKEN') ?: '',
    'storage_dir' => getenv('AAM_STORAGE_DIR') ?: dirname(__DIR__) . '/storage',
    'session_cookie' => 'aam_session',
    'session_ttl_seconds' => 60 * 60 * 12, // 12 hours
    'secure_cookies' => (getenv('AAM_ENV') ?: 'production') === 'production',
];
