<?php
/**
 * Central API Front Controller for Hostinger PHP 8.x / MySQL CRM.
 * Preserves the exact REST paths & JSON contracts used by crm/app.html.
 */

declare(strict_types=1);

require_once __DIR__ . '/bootstrap.php';
require_once __DIR__ . '/audit.php';
require_once __DIR__ . '/auth.php';
require_once __DIR__ . '/services/leads.php';
require_once __DIR__ . '/services/crm.php';
require_once __DIR__ . '/services/inventory.php';
require_once __DIR__ . '/services/sales.php';
require_once __DIR__ . '/services/finance.php';
require_once __DIR__ . '/services/logistics.php';
require_once __DIR__ . '/services/admin.php';
require_once __DIR__ . '/services/extended.php';

$method = $_SERVER['REQUEST_METHOD'] ?? 'GET';
$path = parse_url($_SERVER['REQUEST_URI'] ?? '/', PHP_URL_PATH) ?: '/';
$qs = $_GET;

try {
    $pdo = aam_db();

    // Status & Public endpoints
    if ($method === 'GET' && $path === '/api/status') {
        aam_send_json(['status' => 'ok', 'backend' => 'php-mysql', 'timestamp' => aam_now()]);
    }
    if ($method === 'GET' && $path === '/api/public/inventory') {
        aam_send_json(aam_public_inventory($pdo));
    }
    if ($method === 'GET' && $path === '/api/public/company') {
        aam_send_json(aam_get_company_settings($pdo, true));
    }
    if ($method === 'POST' && in_array($path, ['/api/public/inquiries', '/api/inquiries'], true)) {
        $res = aam_submit_public_inquiry($pdo, aam_json_body());
        aam_send_json($res, !empty($res['duplicate_retry']) ? 200 : 201);
    }

    // Auth endpoints
    if ($method === 'GET' && $path === '/api/auth/setup-status') {
        $cfg = aam_config();
        aam_send_json([
            'needs_setup' => aam_needs_setup($pdo),
            'setup_token_required' => !empty($cfg['setup_token']),
        ]);
    }
    if ($method === 'POST' && $path === '/api/auth/setup') {
        aam_send_json(['user' => aam_setup_owner($pdo, aam_json_body())], 201);
    }
    if ($method === 'POST' && $path === '/api/auth/login') {
        aam_send_json(aam_login($pdo, aam_json_body()));
    }
    if ($method === 'POST' && $path === '/api/auth/logout') {
        $sess = aam_current_session($pdo);
        if ($sess) {
            $pdo->prepare('UPDATE sessions SET revoked_at = ? WHERE token_hash = ?')->execute([aam_now(), $sess['token_hash']]);
            aam_log_audit($pdo, 'Auth', 'Logout', 'staff', $sess['user']['id'], 'Signed out', $sess['user']);
        }
        aam_set_session_cookie('', -3600);
        aam_send_json(['success' => true]);
    }
    if ($method === 'GET' && $path === '/api/auth/me') {
        $sess = aam_require_auth($pdo);
        aam_send_json(['user' => $sess['user'], 'csrf_token' => $sess['csrf_token']]);
    }
    if ($method === 'POST' && $path === '/api/auth/change-password') {
        $s = aam_require_auth($pdo, null, true);
        $p = aam_json_body();
        $st = $pdo->prepare('SELECT password_hash FROM staff WHERE id = ?');
        $st->execute([$s['user']['id']]);
        if (!password_verify((string)($p['current_password'] ?? ''), (string)$st->fetchColumn())) {
            throw new InvalidArgumentException('Current password is incorrect.');
        }
        $newPw = (string)($p['new_password'] ?? '');
        if (strlen($newPw) < 10) throw new InvalidArgumentException('New password must be at least 10 characters.');
        $pdo->prepare('UPDATE staff SET password_hash = ?, updated_at = ? WHERE id = ?')
            ->execute([password_hash($newPw, PASSWORD_DEFAULT), aam_now(), $s['user']['id']]);
        aam_log_audit($pdo, 'Auth', 'Password Changed', 'staff', $s['user']['id'], 'Changed own password', $s['user']);
        aam_send_json(['success' => true]);
    }
    if ($method === 'POST' && $path === '/api/auth/mfa/setup') {
        $s = aam_require_auth($pdo, null, true);
        aam_send_json(aam_mfa_setup($pdo, aam_json_body(), $s['user']));
    }

    // Dashboard
    if ($method === 'GET' && $path === '/api/crm/dashboard') {
        $s = aam_require_auth($pdo);
        aam_send_json(aam_dashboard_summary($pdo, $s['user']));
    }

    // CRM Leads
    if ($method === 'GET' && $path === '/api/crm/leads') {
        $s = aam_require_auth($pdo, 'leads.view');
        aam_send_json(aam_list_leads($pdo, $qs, $s['user']));
    }
    if ($method === 'POST' && $path === '/api/crm/leads') {
        $s = aam_require_auth($pdo, 'leads.manage', true);
        aam_send_json(aam_create_manual_lead($pdo, aam_json_body(), $s['user']), 201);
    }
    if ($method === 'POST' && preg_match('#^/api/crm/leads/([^/]+)/convert$#', $path, $m)) {
        $s = aam_require_auth($pdo, 'deals.manage', true);
        aam_send_json(aam_convert_lead($pdo, $m[1], aam_json_body(), $s['user']));
    }
    if ($method === 'POST' && preg_match('#^/api/crm/leads/([^/]+)$#', $path, $m)) {
        $s = aam_require_auth($pdo, 'leads.manage', true);
        aam_send_json(aam_update_lead($pdo, $m[1], aam_json_body(), $s['user']));
    }

    // Customers
    if ($method === 'POST' && $path === '/api/crm/customers/merge') {
        $s = aam_require_auth($pdo, 'customers.manage', true);
        aam_send_json(aam_merge_customers($pdo, aam_json_body(), $s['user']));
    }
    if ($method === 'GET' && $path === '/api/crm/customers') {
        $s = aam_require_auth($pdo, 'customers.view');
        aam_send_json(aam_list_customers($pdo, $qs, $s['user']));
    }
    if ($method === 'POST' && $path === '/api/crm/customers') {
        $s = aam_require_auth($pdo, 'customers.manage', true);
        aam_send_json(aam_create_customer($pdo, aam_json_body(), $s['user']), 201);
    }
    if ($method === 'GET' && preg_match('#^/api/crm/customers/([^/]+)$#', $path, $m)) {
        $s = aam_require_auth($pdo, 'customers.view');
        aam_send_json(aam_get_customer_profile($pdo, $m[1], $s['user']));
    }

    // Deals & Tasks
    if ($method === 'GET' && $path === '/api/crm/deals') {
        $s = aam_require_auth($pdo, 'deals.view');
        aam_send_json(aam_list_deals($pdo, $qs, $s['user']));
    }
    if ($method === 'POST' && $path === '/api/crm/deals') {
        $s = aam_require_auth($pdo, 'deals.manage', true);
        aam_send_json(aam_create_deal($pdo, aam_json_body(), $s['user']), 201);
    }
    if ($method === 'POST' && preg_match('#^/api/crm/deals/([^/]+)/stage$#', $path, $m)) {
        $s = aam_require_auth($pdo, 'deals.manage', true);
        aam_send_json(aam_transition_deal_stage($pdo, $m[1], aam_json_body(), $s['user']));
    }
    if ($method === 'GET' && $path === '/api/crm/tasks') {
        $s = aam_require_auth($pdo, 'tasks.view');
        aam_send_json(aam_list_tasks($pdo, $qs, $s['user']));
    }
    if ($method === 'POST' && $path === '/api/crm/tasks') {
        $s = aam_require_auth($pdo, 'tasks.manage', true);
        aam_send_json(aam_create_task($pdo, aam_json_body(), $s['user']), 201);
    }
    if ($method === 'POST' && preg_match('#^/api/crm/tasks/([^/]+)(?:/complete)?$#', $path, $m)) {
        $s = aam_require_auth($pdo, 'tasks.manage', true);
        aam_send_json(aam_complete_task($pdo, $m[1], aam_json_body(), $s['user']));
    }

    // Communications, Notifications & Reference Lists
    if ($method === 'GET' && $path === '/api/crm/comm-templates') {
        aam_require_auth($pdo);
        aam_send_json(['items' => $pdo->query('SELECT * FROM comm_templates ORDER BY name ASC')->fetchAll()]);
    }
    if ($method === 'POST' && $path === '/api/crm/communications') {
        $s = aam_require_auth($pdo, 'customers.manage', true);
        $p = aam_json_body();
        $id = aam_uid('COM');
        $now = aam_now();
        $pdo->prepare('INSERT INTO communications (id, customer_id, deal_id, inquiry_id, staff_id, channel, direction, subject, body, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, "Logged", ?)')
            ->execute([$id, $p['customer_id'] ?: null, $p['deal_id'] ?: null, $p['inquiry_id'] ?: null, $s['user']['id'], $p['channel'] ?? 'WhatsApp', $p['direction'] ?? 'Outbound', $p['subject'] ?? '', $p['body'] ?? '', $now]);
        aam_log_audit($pdo, 'CRM', 'Communication Logged', 'communication', $id, "Logged " . ($p['channel'] ?? 'Note'), $s['user']);
        aam_send_json(['id' => $id], 201);
    }
    if ($method === 'GET' && $path === '/api/crm/notifications') {
        $s = aam_require_auth($pdo);
        $st = $pdo->prepare('SELECT * FROM notifications WHERE staff_id = ? ORDER BY created_at DESC LIMIT 50');
        $st->execute([$s['user']['id']]);
        aam_send_json(['items' => $st->fetchAll()]);
    }
    if ($method === 'POST' && $path === '/api/crm/notifications/read') {
        $s = aam_require_auth($pdo, null, true);
        $p = aam_json_body();
        if (!empty($p['id'])) {
            $pdo->prepare('UPDATE notifications SET is_read = 1 WHERE id = ? AND staff_id = ?')->execute([$p['id'], $s['user']['id']]);
        } else {
            $pdo->prepare('UPDATE notifications SET is_read = 1 WHERE staff_id = ? AND is_read = 0')->execute([$s['user']['id']]);
        }
        aam_send_json(['success' => true]);
    }
    if ($method === 'GET' && $path === '/api/crm/ports') {
        aam_require_auth($pdo);
        aam_send_json(['items' => $pdo->query('SELECT * FROM ports ORDER BY country ASC, name ASC')->fetchAll()]);
    }
    if ($method === 'GET' && $path === '/api/crm/freight-rates') {
        aam_require_auth($pdo);
        aam_send_json(['items' => $pdo->query('SELECT * FROM freight_rates ORDER BY updated_at DESC')->fetchAll()]);
    }
    if ($method === 'GET' && $path === '/api/crm/sourcing') {
        aam_require_auth($pdo, 'inventory.view');
        aam_send_json(['items' => $pdo->query('SELECT * FROM sourcing_requests ORDER BY created_at DESC')->fetchAll()]);
    }

    // Inventory & Holds
    if ($method === 'GET' && $path === '/api/crm/inventory') {
        $s = aam_require_auth($pdo, 'inventory.view');
        aam_send_json(['items' => aam_list_inventory_crm($pdo, $s['user'])]);
    }
    if ($method === 'POST' && $path === '/api/crm/inventory') {
        $s = aam_require_auth($pdo, 'inventory.manage', true);
        aam_send_json(aam_save_inventory($pdo, aam_json_body(), $s['user']));
    }
    if ($method === 'POST' && preg_match('#^/api/crm/inventory/([^/]+)/hold$#', $path, $m)) {
        $s = aam_require_auth($pdo, 'inventory.hold', true);
        aam_send_json(aam_place_hold($pdo, $m[1], aam_json_body(), $s['user']), 201);
    }
    if ($method === 'POST' && preg_match('#^/api/crm/holds/([^/]+)/release$#', $path, $m)) {
        $s = aam_require_auth($pdo, 'inventory.hold', true);
        $p = aam_json_body();
        aam_send_json(aam_release_hold($pdo, $m[1], (string)($p['reason'] ?? 'Released'), $s['user']));
    }

    // Quotes, Orders, Invoices & Cost Snapshots
    if ($method === 'GET' && $path === '/api/crm/quotes') {
        aam_require_auth($pdo, 'quotes.view');
        aam_send_json(aam_list_quotes($pdo));
    }
    if ($method === 'GET' && preg_match('#^/api/crm/quotes/([^/]+)$#', $path, $m)) {
        aam_require_auth($pdo, 'quotes.view');
        aam_send_json(aam_get_quote($pdo, $m[1]));
    }
    if ($method === 'POST' && $path === '/api/crm/quotes') {
        $s = aam_require_auth($pdo, 'quotes.manage', true);
        aam_send_json(aam_create_or_revise_quote($pdo, aam_json_body(), $s['user']), 201);
    }
    if ($method === 'POST' && preg_match('#^/api/crm/quotes/([^/]+)/convert$#', $path, $m)) {
        $s = aam_require_auth($pdo, 'invoices.manage', true);
        aam_send_json(aam_convert_quote_to_order($pdo, $m[1], $s['user']), 201);
    }
    if ($method === 'GET' && $path === '/api/crm/orders') {
        aam_require_auth($pdo, 'orders.view');
        aam_send_json(aam_list_orders($pdo));
    }
    if ($method === 'POST' && preg_match('#^/api/crm/orders/([^/]+)/commercial-invoice$#', $path, $m)) {
        $s = aam_require_auth($pdo, 'invoices.manage', true);
        aam_send_json(aam_issue_commercial_invoice($pdo, $m[1], $s['user']), 201);
    }
    if ($method === 'POST' && preg_match('#^/api/crm/orders/([^/]+)/cost-snapshots$#', $path, $m)) {
        $s = aam_require_auth($pdo, 'reports.profit', true);
        aam_send_json(aam_save_cost_snapshot($pdo, $m[1], aam_json_body(), $s['user']), 201);
    }
    if ($method === 'GET' && $path === '/api/crm/invoices') {
        aam_require_auth($pdo, 'invoices.view');
        aam_send_json(['items' => $pdo->query('SELECT i.*, c.name AS customer_name FROM invoices i LEFT JOIN customers c ON c.id = i.customer_id ORDER BY i.created_at DESC LIMIT 200')->fetchAll()]);
    }

    // Finance & Analytics
    if ($method === 'GET' && $path === '/api/crm/payments') {
        aam_require_auth($pdo, 'payments.view');
        aam_send_json(['items' => $pdo->query('SELECT p.*, c.name AS customer_name, o.order_no, i.invoice_no FROM payments p LEFT JOIN customers c ON c.id = p.customer_id LEFT JOIN orders o ON o.id = p.order_id LEFT JOIN invoices i ON i.id = p.invoice_id ORDER BY p.created_at DESC LIMIT 200')->fetchAll()]);
    }
    if ($method === 'POST' && $path === '/api/crm/payments') {
        $s = aam_require_auth($pdo, 'payments.upload_proof', true);
        aam_send_json(aam_record_payment_proof($pdo, aam_json_body(), $s['user']), 201);
    }
    if ($method === 'POST' && preg_match('#^/api/crm/payments/([^/]+)/verify$#', $path, $m)) {
        $s = aam_require_auth($pdo, 'payments.verify', true);
        aam_send_json(aam_verify_payment($pdo, $m[1], $s['user']));
    }
    if ($method === 'POST' && preg_match('#^/api/crm/payments/([^/]+)/reverse$#', $path, $m)) {
        $s = aam_require_auth($pdo, 'payments.reverse', true);
        $p = aam_json_body();
        aam_send_json(aam_reverse_payment($pdo, $m[1], (string)($p['reason'] ?? 'Reversed'), $s['user']));
    }
    if ($method === 'GET' && $path === '/api/crm/expenses') {
        aam_require_auth($pdo, 'expenses.view');
        aam_send_json(['items' => $pdo->query('SELECT * FROM expenses ORDER BY created_at DESC LIMIT 200')->fetchAll()]);
    }
    if ($method === 'POST' && $path === '/api/crm/expenses') {
        $s = aam_require_auth($pdo, 'expenses.manage', true);
        aam_send_json(aam_record_expense($pdo, aam_json_body(), $s['user']), 201);
    }
    if ($method === 'GET' && $path === '/api/crm/reports/financial') {
        aam_require_auth($pdo, 'reports.profit');
        aam_send_json(aam_financial_summary($pdo));
    }
    if ($method === 'GET' && $path === '/api/crm/reports/analytics') {
        $s = aam_require_auth($pdo, 'reports.view');
        aam_send_json(aam_analytics_report($pdo, $s['user'], $qs));
    }
    if ($method === 'GET' && preg_match('#^/api/crm/export/([^/]+)$#', $path, $m)) {
        aam_require_auth($pdo, 'reports.profit');
        aam_export_csv($pdo, $m[1]);
    }

    // Shipments & Documents
    if ($method === 'GET' && $path === '/api/crm/shipments') {
        aam_require_auth($pdo, 'shipments.view');
        aam_send_json(['items' => $pdo->query('SELECT sh.*, c.name AS customer_name, o.order_no FROM shipments sh LEFT JOIN customers c ON c.id = sh.customer_id LEFT JOIN orders o ON o.id = sh.order_id ORDER BY sh.created_at DESC LIMIT 200')->fetchAll()]);
    }
    if ($method === 'POST' && $path === '/api/crm/shipments') {
        $s = aam_require_auth($pdo, 'shipments.manage', true);
        aam_send_json(aam_create_shipment($pdo, aam_json_body(), $s['user']), 201);
    }
    if ($method === 'POST' && preg_match('#^/api/crm/shipments/([^/]+)/release-bl$#', $path, $m)) {
        $s = aam_require_auth($pdo, 'shipments.release_bl', true);
        aam_send_json(aam_release_bl($pdo, $m[1], $s['user']));
    }
    if ($method === 'POST' && preg_match('#^/api/crm/shipments/([^/]+)$#', $path, $m)) {
        $s = aam_require_auth($pdo, 'shipments.manage', true);
        aam_send_json(aam_update_shipment($pdo, $m[1], aam_json_body(), $s['user']));
    }
    if ($method === 'GET' && $path === '/api/crm/documents') {
        aam_require_auth($pdo, 'documents.view');
        aam_send_json(['items' => $pdo->query('SELECT id, doc_type, title, version, customer_id, order_id, shipment_id, file_name, mime_type, file_size, is_private, created_at FROM documents ORDER BY created_at DESC LIMIT 200')->fetchAll()]);
    }
    if ($method === 'GET' && preg_match('#^/api/crm/documents/([^/]+)/download$#', $path, $m)) {
        $s = aam_require_auth($pdo, 'documents.view');
        aam_download_document($pdo, $m[1], $s['user']);
    }
    if ($method === 'POST' && $path === '/api/crm/documents') {
        $s = aam_require_auth($pdo, 'documents.manage', true);
        aam_send_json(aam_save_private_document($pdo, aam_json_body(), $s['user']), 201);
    }

    // Backups & Legacy Migration
    if ($method === 'GET' && $path === '/api/crm/backups') {
        aam_require_auth($pdo, 'migration.manage');
        aam_send_json(aam_list_backups());
    }
    if ($method === 'POST' && $path === '/api/crm/backups') {
        $s = aam_require_auth($pdo, 'migration.manage', true);
        aam_send_json(aam_create_backup($pdo, $s['user']), 201);
    }
    if ($method === 'POST' && $path === '/api/crm/migration/legacy') {
        $s = aam_require_auth($pdo, 'migration.manage', true);
        aam_send_json(aam_import_legacy_json($pdo, aam_json_body(), $s['user']));
    }

    // Printable quote / invoice HTML views
    if ($method === 'GET' && preg_match('#^/crm/print/(quote|invoice)/([^/]+)$#', $path, $m)) {
        aam_require_auth($pdo, $m[1] === 'quote' ? 'quotes.view' : 'invoices.view');
        header('Content-Type: text/html; charset=utf-8');
        echo aam_render_print_document($pdo, $m[1], $m[2]);
        exit;
    }

    // Staff, Settings & Audit
    if ($method === 'GET' && $path === '/api/crm/staff') {
        aam_require_auth($pdo, 'staff.manage');
        aam_send_json(aam_list_staff($pdo));
    }
    if ($method === 'POST' && $path === '/api/crm/staff') {
        $s = aam_require_auth($pdo, 'staff.manage', true);
        aam_send_json(aam_save_staff($pdo, aam_json_body(), $s['user']));
    }
    if ($method === 'GET' && $path === '/api/crm/settings') {
        aam_require_auth($pdo, 'settings.manage');
        aam_send_json(aam_get_company_settings($pdo));
    }
    if ($method === 'POST' && $path === '/api/crm/settings') {
        $s = aam_require_auth($pdo, 'settings.manage', true);
        aam_send_json(aam_save_company_settings($pdo, aam_json_body(), $s['user']));
    }
    if ($method === 'GET' && $path === '/api/crm/audit') {
        aam_require_auth($pdo, 'audit.view');
        aam_send_json(aam_list_audit($pdo, $qs));
    }

    aam_send_json(['error' => 'Endpoint not found'], 404);
} catch (InvalidArgumentException $e) {
    aam_send_json(['error' => $e->getMessage()], 400);
} catch (RuntimeException $e) {
    $code = $e->getMessage() === 'FORBIDDEN' ? 403 : 400;
    aam_send_json(['error' => $e->getMessage()], $code);
} catch (Throwable $e) {
    aam_send_json(['error' => 'Server error occurred.'], 500);
}
