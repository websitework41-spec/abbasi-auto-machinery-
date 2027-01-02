-- Abbasi Auto Machinery CRM — Production MySQL / MariaDB Schema
-- Compatible with phpMyAdmin & Hostinger Business Web Hosting
-- Engine: InnoDB | Charset: utf8mb4 | NO sample business records included.

SET NAMES utf8mb4;
SET time_zone = '+00:00';
SET FOREIGN_KEY_CHECKS = 0;

CREATE TABLE IF NOT EXISTS schema_migrations (
  version INT NOT NULL PRIMARY KEY,
  name VARCHAR(120) NOT NULL,
  applied_at VARCHAR(32) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS app_settings (
  `key` VARCHAR(100) NOT NULL PRIMARY KEY,
  `value` LONGTEXT NOT NULL,
  updated_at VARCHAR(32) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS staff (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  name VARCHAR(150) NOT NULL,
  email VARCHAR(190) NOT NULL UNIQUE,
  phone VARCHAR(60) DEFAULT '',
  role ENUM('owner','manager','sales','finance','logistics') NOT NULL DEFAULT 'sales',
  department VARCHAR(100) DEFAULT '',
  status ENUM('Active','Inactive') NOT NULL DEFAULT 'Active',
  password_hash VARCHAR(255) NOT NULL,
  mfa_enabled TINYINT(1) NOT NULL DEFAULT 0,
  mfa_secret VARCHAR(128) DEFAULT '',
  failed_logins INT NOT NULL DEFAULT 0,
  locked_until VARCHAR(32) DEFAULT NULL,
  last_active VARCHAR(32) DEFAULT NULL,
  created_at VARCHAR(32) NOT NULL,
  updated_at VARCHAR(32) NOT NULL,
  INDEX idx_staff_role (role),
  INDEX idx_staff_status (status)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sessions (
  token_hash CHAR(64) NOT NULL PRIMARY KEY,
  staff_id VARCHAR(40) NOT NULL,
  csrf_token VARCHAR(128) NOT NULL,
  ip_address VARCHAR(64) DEFAULT '',
  user_agent VARCHAR(255) DEFAULT '',
  expires_at VARCHAR(32) NOT NULL,
  revoked_at VARCHAR(32) DEFAULT NULL,
  created_at VARCHAR(32) NOT NULL,
  INDEX idx_sessions_staff (staff_id),
  CONSTRAINT fk_sessions_staff FOREIGN KEY (staff_id) REFERENCES staff(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS customers (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  customer_code VARCHAR(40) NOT NULL UNIQUE,
  name VARCHAR(190) NOT NULL,
  company_name VARCHAR(190) DEFAULT '',
  customer_type ENUM('Individual','Dealer','Importer','Company') NOT NULL DEFAULT 'Individual',
  email VARCHAR(190) DEFAULT '',
  email_norm VARCHAR(190) DEFAULT '',
  phone VARCHAR(60) DEFAULT '',
  phone_norm VARCHAR(40) DEFAULT '',
  country VARCHAR(100) DEFAULT '',
  default_port VARCHAR(120) DEFAULT '',
  language VARCHAR(40) DEFAULT 'English',
  address TEXT,
  preferences TEXT,
  notes TEXT,
  assigned_staff_id VARCHAR(40) DEFAULT NULL,
  is_archived TINYINT(1) NOT NULL DEFAULT 0,
  created_at VARCHAR(32) NOT NULL,
  updated_at VARCHAR(32) NOT NULL,
  INDEX idx_cust_email_norm (email_norm),
  INDEX idx_cust_phone_norm (phone_norm),
  INDEX idx_cust_assigned (assigned_staff_id),
  CONSTRAINT fk_cust_staff FOREIGN KEY (assigned_staff_id) REFERENCES staff(id) ON DELETE SET NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS contacts (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  customer_id VARCHAR(40) NOT NULL,
  name VARCHAR(150) NOT NULL,
  role_title VARCHAR(100) DEFAULT '',
  email VARCHAR(190) DEFAULT '',
  phone VARCHAR(60) DEFAULT '',
  is_primary TINYINT(1) NOT NULL DEFAULT 0,
  created_at VARCHAR(32) NOT NULL,
  CONSTRAINT fk_contacts_cust FOREIGN KEY (customer_id) REFERENCES customers(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS inventory (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  stock_id VARCHAR(60) NOT NULL UNIQUE,
  category VARCHAR(40) NOT NULL DEFAULT 'cars',
  make VARCHAR(80) NOT NULL,
  model VARCHAR(120) NOT NULL,
  year INT NOT NULL,
  chassis_no VARCHAR(80) DEFAULT '',
  mileage VARCHAR(60) DEFAULT '',
  engine VARCHAR(80) DEFAULT '',
  transmission VARCHAR(60) DEFAULT '',
  fuel VARCHAR(60) DEFAULT '',
  drive VARCHAR(40) DEFAULT '',
  steering VARCHAR(40) DEFAULT '',
  color VARCHAR(60) DEFAULT '',
  doors_seats VARCHAR(60) DEFAULT '',
  grade VARCHAR(40) DEFAULT '',
  condition_notes TEXT,
  yard_location VARCHAR(120) DEFAULT 'Gunma HQ Yard',
  origin VARCHAR(80) NOT NULL DEFAULT 'Japan',
  status ENUM('Available','On Hold','Reserved','Sold','New Arrival') NOT NULL DEFAULT 'Available',
  is_published TINYINT(1) NOT NULL DEFAULT 1,
  image VARCHAR(255) NOT NULL DEFAULT 'hero.jpg',
  images_json LONGTEXT NOT NULL,
  description TEXT,
  purchase_cost_jpy DECIMAL(18,2) DEFAULT NULL,
  purchase_fx_rate DECIMAL(18,6) DEFAULT NULL,
  sale_price_usd DECIMAL(18,2) NOT NULL DEFAULT 0.00,
  inspection_notes TEXT,
  created_at VARCHAR(32) NOT NULL,
  updated_at VARCHAR(32) NOT NULL,
  INDEX idx_inv_status (status),
  INDEX idx_inv_category (category)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS stock_holds (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  inventory_id VARCHAR(40) NOT NULL,
  customer_id VARCHAR(40) DEFAULT NULL,
  deal_id VARCHAR(40) DEFAULT NULL,
  staff_id VARCHAR(40) NOT NULL,
  hold_type ENUM('On Hold','Reserved','Sold') NOT NULL,
  status ENUM('Active','Released','Expired','Converted') NOT NULL DEFAULT 'Active',
  expires_at VARCHAR(32) DEFAULT NULL,
  notes TEXT,
  released_at VARCHAR(32) DEFAULT NULL,
  released_by VARCHAR(40) DEFAULT NULL,
  release_reason TEXT,
  created_at VARCHAR(32) NOT NULL,
  INDEX idx_holds_inv_status (inventory_id, status),
  CONSTRAINT fk_holds_inv FOREIGN KEY (inventory_id) REFERENCES inventory(id) ON DELETE CASCADE,
  CONSTRAINT fk_holds_staff FOREIGN KEY (staff_id) REFERENCES staff(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS inquiries (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  ref_no VARCHAR(40) NOT NULL UNIQUE,
  idempotency_key VARCHAR(120) DEFAULT NULL UNIQUE,
  source VARCHAR(60) NOT NULL DEFAULT 'Website',
  kind VARCHAR(40) NOT NULL DEFAULT 'website',
  customer_id VARCHAR(40) DEFAULT NULL,
  matched_customer_id VARCHAR(40) DEFAULT NULL,
  assigned_staff_id VARCHAR(40) DEFAULT NULL,
  priority ENUM('Hot','Warm','Cold') NOT NULL DEFAULT 'Warm',
  status ENUM('New','Contacted','Qualified','Converted','Closed','Duplicate') NOT NULL DEFAULT 'New',
  customer_name VARCHAR(190) NOT NULL,
  company_name VARCHAR(190) DEFAULT '',
  email VARCHAR(190) DEFAULT '',
  email_norm VARCHAR(190) DEFAULT '',
  phone VARCHAR(60) DEFAULT '',
  phone_norm VARCHAR(40) DEFAULT '',
  country VARCHAR(100) DEFAULT '',
  port VARCHAR(120) DEFAULT '',
  stock_id VARCHAR(60) DEFAULT '',
  inventory_id VARCHAR(40) DEFAULT NULL,
  desired_quantity INT NOT NULL DEFAULT 1,
  trade_terms VARCHAR(20) DEFAULT 'FOB',
  vehicle_label VARCHAR(190) DEFAULT '',
  message TEXT,
  next_action TEXT,
  next_action_at VARCHAR(32) DEFAULT NULL,
  created_at VARCHAR(32) NOT NULL,
  updated_at VARCHAR(32) NOT NULL,
  INDEX idx_inq_status (status),
  INDEX idx_inq_assigned (assigned_staff_id),
  INDEX idx_inq_email_norm (email_norm)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS deals (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  deal_no VARCHAR(40) NOT NULL UNIQUE,
  title VARCHAR(220) NOT NULL,
  customer_id VARCHAR(40) NOT NULL,
  inquiry_id VARCHAR(40) DEFAULT NULL,
  assigned_staff_id VARCHAR(40) DEFAULT NULL,
  stage VARCHAR(60) NOT NULL DEFAULT 'New',
  expected_value_usd DECIMAL(18,2) NOT NULL DEFAULT 0.00,
  trade_terms VARCHAR(20) DEFAULT 'FOB',
  destination_port VARCHAR(120) DEFAULT '',
  loss_reason TEXT,
  last_activity_at VARCHAR(32) DEFAULT NULL,
  next_action TEXT,
  next_action_at VARCHAR(32) DEFAULT NULL,
  won_at VARCHAR(32) DEFAULT NULL,
  lost_at VARCHAR(32) DEFAULT NULL,
  is_archived TINYINT(1) NOT NULL DEFAULT 0,
  created_at VARCHAR(32) NOT NULL,
  updated_at VARCHAR(32) NOT NULL,
  INDEX idx_deals_cust (customer_id),
  INDEX idx_deals_stage (stage),
  INDEX idx_deals_inq (inquiry_id),
  CONSTRAINT fk_deals_cust FOREIGN KEY (customer_id) REFERENCES customers(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS deal_units (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  deal_id VARCHAR(40) NOT NULL,
  inventory_id VARCHAR(40) NOT NULL,
  unit_price_usd DECIMAL(18,2) NOT NULL DEFAULT 0.00,
  notes TEXT,
  created_at VARCHAR(32) NOT NULL,
  UNIQUE KEY uq_deal_inv (deal_id, inventory_id),
  CONSTRAINT fk_du_deal FOREIGN KEY (deal_id) REFERENCES deals(id) ON DELETE CASCADE,
  CONSTRAINT fk_du_inv FOREIGN KEY (inventory_id) REFERENCES inventory(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS deal_stage_history (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  deal_id VARCHAR(40) NOT NULL,
  from_stage VARCHAR(60) DEFAULT '',
  to_stage VARCHAR(60) NOT NULL,
  changed_by VARCHAR(40) DEFAULT NULL,
  note TEXT,
  created_at VARCHAR(32) NOT NULL,
  CONSTRAINT fk_dsh_deal FOREIGN KEY (deal_id) REFERENCES deals(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS tasks (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  title VARCHAR(220) NOT NULL,
  description TEXT,
  customer_id VARCHAR(40) DEFAULT NULL,
  deal_id VARCHAR(40) DEFAULT NULL,
  inquiry_id VARCHAR(40) DEFAULT NULL,
  assigned_to VARCHAR(40) DEFAULT NULL,
  created_by VARCHAR(40) DEFAULT NULL,
  priority ENUM('High','Medium','Low') NOT NULL DEFAULT 'Medium',
  status ENUM('Open','Completed','Cancelled') NOT NULL DEFAULT 'Open',
  due_at VARCHAR(32) NOT NULL,
  remind_at VARCHAR(32) DEFAULT NULL,
  completed_at VARCHAR(32) DEFAULT NULL,
  completion_notes TEXT,
  created_at VARCHAR(32) NOT NULL,
  updated_at VARCHAR(32) NOT NULL,
  INDEX idx_tasks_due (status, due_at),
  INDEX idx_tasks_assigned (assigned_to)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS communications (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  customer_id VARCHAR(40) DEFAULT NULL,
  deal_id VARCHAR(40) DEFAULT NULL,
  inquiry_id VARCHAR(40) DEFAULT NULL,
  staff_id VARCHAR(40) DEFAULT NULL,
  channel ENUM('WhatsApp','Email','Call','Meeting','Note') NOT NULL DEFAULT 'Note',
  direction VARCHAR(20) NOT NULL DEFAULT 'Outbound',
  template_key VARCHAR(80) DEFAULT '',
  subject VARCHAR(220) DEFAULT '',
  body TEXT NOT NULL,
  status VARCHAR(30) NOT NULL DEFAULT 'Logged',
  next_action TEXT,
  created_at VARCHAR(32) NOT NULL,
  INDEX idx_comm_cust (customer_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS sourcing_requests (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  ref_no VARCHAR(40) NOT NULL UNIQUE,
  customer_id VARCHAR(40) DEFAULT NULL,
  staff_id VARCHAR(40) DEFAULT NULL,
  make VARCHAR(80) NOT NULL,
  model VARCHAR(120) NOT NULL,
  year_min INT DEFAULT NULL,
  year_max INT DEFAULT NULL,
  max_budget_usd DECIMAL(18,2) DEFAULT NULL,
  destination_port VARCHAR(120) DEFAULT '',
  quantity INT NOT NULL DEFAULT 1,
  specs TEXT,
  status VARCHAR(40) NOT NULL DEFAULT 'Open',
  created_at VARCHAR(32) NOT NULL,
  updated_at VARCHAR(32) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS ports (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  name VARCHAR(120) NOT NULL UNIQUE,
  country VARCHAR(100) DEFAULT '',
  is_loading_port TINYINT(1) NOT NULL DEFAULT 0
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS freight_rates (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  origin_port VARCHAR(120) NOT NULL,
  destination_port VARCHAR(120) NOT NULL,
  shipping_method ENUM('RORO','Container') NOT NULL DEFAULT 'RORO',
  vehicle_category VARCHAR(40) NOT NULL DEFAULT 'cars',
  rate_usd DECIMAL(18,2) NOT NULL,
  valid_from VARCHAR(32) NOT NULL,
  valid_until VARCHAR(32) NOT NULL,
  notes TEXT,
  updated_by VARCHAR(40) DEFAULT NULL,
  created_at VARCHAR(32) NOT NULL,
  updated_at VARCHAR(32) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS quotes (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  quote_no VARCHAR(40) NOT NULL,
  version INT NOT NULL DEFAULT 1,
  parent_quote_id VARCHAR(40) DEFAULT NULL,
  customer_id VARCHAR(40) NOT NULL,
  deal_id VARCHAR(40) DEFAULT NULL,
  created_by VARCHAR(40) DEFAULT NULL,
  trade_terms VARCHAR(20) NOT NULL DEFAULT 'FOB',
  loading_port VARCHAR(120) NOT NULL DEFAULT 'Yokohama, Japan',
  destination_port VARCHAR(120) DEFAULT '',
  shipping_method VARCHAR(30) NOT NULL DEFAULT 'RORO',
  currency VARCHAR(10) NOT NULL DEFAULT 'USD',
  fx_rate_jpy_per_usd DECIMAL(18,6) DEFAULT NULL,
  fx_rate_date VARCHAR(32) DEFAULT '',
  subtotal_usd DECIMAL(18,2) NOT NULL DEFAULT 0.00,
  discount_usd DECIMAL(18,2) NOT NULL DEFAULT 0.00,
  total_usd DECIMAL(18,2) NOT NULL DEFAULT 0.00,
  valid_until VARCHAR(32) NOT NULL,
  status ENUM('Draft','Sent','Accepted','Superseded','Expired') NOT NULL DEFAULT 'Draft',
  notes TEXT,
  company_snapshot_json LONGTEXT,
  bank_snapshot_json LONGTEXT,
  issued_at VARCHAR(32) DEFAULT NULL,
  created_at VARCHAR(32) NOT NULL,
  updated_at VARCHAR(32) NOT NULL,
  UNIQUE KEY uq_quote_ver (quote_no, version),
  CONSTRAINT fk_quotes_cust FOREIGN KEY (customer_id) REFERENCES customers(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS quote_lines (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  quote_id VARCHAR(40) NOT NULL,
  inventory_id VARCHAR(40) DEFAULT NULL,
  line_type ENUM('Vehicle','Inland Transport','Inspection','Export Docs','Freight','Insurance','Other','Discount') NOT NULL,
  description VARCHAR(255) NOT NULL,
  quantity INT NOT NULL DEFAULT 1,
  unit_price_usd DECIMAL(18,2) NOT NULL DEFAULT 0.00,
  total_usd DECIMAL(18,2) NOT NULL DEFAULT 0.00,
  cost_jpy DECIMAL(18,2) DEFAULT NULL,
  sort_order INT NOT NULL DEFAULT 0,
  CONSTRAINT fk_ql_quote FOREIGN KEY (quote_id) REFERENCES quotes(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS orders (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  order_no VARCHAR(40) NOT NULL UNIQUE,
  quote_id VARCHAR(40) DEFAULT NULL,
  deal_id VARCHAR(40) DEFAULT NULL,
  customer_id VARCHAR(40) NOT NULL,
  assigned_staff_id VARCHAR(40) DEFAULT NULL,
  trade_terms VARCHAR(20) NOT NULL DEFAULT 'FOB',
  loading_port VARCHAR(120) NOT NULL DEFAULT 'Yokohama, Japan',
  destination_port VARCHAR(120) DEFAULT '',
  shipping_method VARCHAR(30) NOT NULL DEFAULT 'RORO',
  currency VARCHAR(10) NOT NULL DEFAULT 'USD',
  total_usd DECIMAL(18,2) NOT NULL DEFAULT 0.00,
  status ENUM('Pending Payment','Paid','In Fulfillment','Shipped','Delivered','Review Required','Cancelled') NOT NULL DEFAULT 'Pending Payment',
  needs_review TINYINT(1) NOT NULL DEFAULT 0,
  review_reason TEXT,
  confirmed_at VARCHAR(32) DEFAULT NULL,
  created_at VARCHAR(32) NOT NULL,
  updated_at VARCHAR(32) NOT NULL,
  INDEX idx_orders_cust (customer_id),
  INDEX idx_orders_status (status),
  CONSTRAINT fk_orders_cust FOREIGN KEY (customer_id) REFERENCES customers(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS order_cost_snapshots (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  order_id VARCHAR(40) NOT NULL,
  deal_id VARCHAR(40) DEFAULT NULL,
  inventory_id VARCHAR(40) DEFAULT NULL,
  stock_id VARCHAR(60) DEFAULT '',
  vehicle_label VARCHAR(220) DEFAULT '',
  original_purchase_amount DECIMAL(18,2) DEFAULT NULL,
  original_purchase_currency VARCHAR(10) NOT NULL DEFAULT 'JPY',
  exchange_rate DECIMAL(18,6) DEFAULT NULL,
  exchange_rate_date VARCHAR(32) DEFAULT '',
  exchange_rate_direction VARCHAR(30) NOT NULL DEFAULT 'JPY_PER_USD',
  acquisition_cost_usd DECIMAL(18,2) DEFAULT NULL,
  cost_allocation VARCHAR(40) NOT NULL DEFAULT '100%',
  authorized_zero_cost TINYINT(1) NOT NULL DEFAULT 0,
  source VARCHAR(40) NOT NULL DEFAULT 'quote_convert',
  notes TEXT,
  recorded_by VARCHAR(40) DEFAULT '',
  created_at VARCHAR(32) NOT NULL,
  updated_at VARCHAR(32) NOT NULL,
  INDEX idx_ocs_order (order_id),
  INDEX idx_ocs_inv (inventory_id),
  CONSTRAINT fk_ocs_order FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS invoices (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  invoice_no VARCHAR(40) NOT NULL UNIQUE,
  invoice_type ENUM('Proforma','Commercial') NOT NULL,
  order_id VARCHAR(40) NOT NULL,
  quote_id VARCHAR(40) DEFAULT NULL,
  deal_id VARCHAR(40) DEFAULT NULL,
  customer_id VARCHAR(40) NOT NULL,
  created_by VARCHAR(40) DEFAULT NULL,
  currency VARCHAR(10) NOT NULL DEFAULT 'USD',
  total_usd DECIMAL(18,2) NOT NULL DEFAULT 0.00,
  paid_usd DECIMAL(18,2) NOT NULL DEFAULT 0.00,
  status ENUM('Draft','Issued','Partially Paid','Paid','Void') NOT NULL DEFAULT 'Issued',
  issued_at VARCHAR(32) DEFAULT NULL,
  due_at VARCHAR(32) DEFAULT NULL,
  company_snapshot_json LONGTEXT,
  bank_snapshot_json LONGTEXT,
  customer_snapshot_json LONGTEXT,
  terms_snapshot_json LONGTEXT,
  notes TEXT,
  created_at VARCHAR(32) NOT NULL,
  updated_at VARCHAR(32) NOT NULL,
  INDEX idx_inv_order (order_id),
  CONSTRAINT fk_invoices_order FOREIGN KEY (order_id) REFERENCES orders(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS invoice_lines (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  invoice_id VARCHAR(40) NOT NULL,
  inventory_id VARCHAR(40) DEFAULT NULL,
  line_type VARCHAR(40) NOT NULL,
  description VARCHAR(255) NOT NULL,
  quantity INT NOT NULL DEFAULT 1,
  unit_price_usd DECIMAL(18,2) NOT NULL DEFAULT 0.00,
  total_usd DECIMAL(18,2) NOT NULL DEFAULT 0.00,
  sort_order INT NOT NULL DEFAULT 0,
  CONSTRAINT fk_iln_inv FOREIGN KEY (invoice_id) REFERENCES invoices(id) ON DELETE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS payments (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  payment_ref VARCHAR(120) NOT NULL UNIQUE,
  invoice_id VARCHAR(40) DEFAULT NULL,
  order_id VARCHAR(40) DEFAULT NULL,
  customer_id VARCHAR(40) NOT NULL,
  recorded_by VARCHAR(40) DEFAULT NULL,
  verified_by VARCHAR(40) DEFAULT NULL,
  reversed_by VARCHAR(40) DEFAULT NULL,
  amount_usd DECIMAL(18,2) NOT NULL,
  bank_fee_usd DECIMAL(18,2) NOT NULL DEFAULT 0.00,
  received_date VARCHAR(32) NOT NULL,
  method VARCHAR(40) NOT NULL DEFAULT 'TT / Wire',
  status ENUM('Proof Uploaded','Verified','Reversed','Rejected') NOT NULL DEFAULT 'Proof Uploaded',
  notes TEXT,
  reversal_reason TEXT,
  verified_at VARCHAR(32) DEFAULT NULL,
  reversed_at VARCHAR(32) DEFAULT NULL,
  created_at VARCHAR(32) NOT NULL,
  INDEX idx_pay_status (status),
  INDEX idx_pay_order (order_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS payment_allocations (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  payment_id VARCHAR(40) NOT NULL,
  invoice_id VARCHAR(40) NOT NULL,
  amount_usd DECIMAL(18,2) NOT NULL,
  status ENUM('Active','Reversed') NOT NULL DEFAULT 'Active',
  created_at VARCHAR(32) NOT NULL,
  INDEX idx_pa_inv (invoice_id),
  CONSTRAINT fk_pa_pay FOREIGN KEY (payment_id) REFERENCES payments(id) ON DELETE CASCADE,
  CONSTRAINT fk_pa_inv FOREIGN KEY (invoice_id) REFERENCES invoices(id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS expenses (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  deal_id VARCHAR(40) DEFAULT NULL,
  order_id VARCHAR(40) DEFAULT NULL,
  inventory_id VARCHAR(40) DEFAULT NULL,
  category VARCHAR(60) NOT NULL,
  description VARCHAR(255) NOT NULL,
  amount_original DECIMAL(18,2) NOT NULL,
  currency_original VARCHAR(10) NOT NULL DEFAULT 'JPY',
  fx_rate DECIMAL(18,6) NOT NULL,
  exchange_rate_date VARCHAR(32) DEFAULT '',
  amount_usd DECIMAL(18,2) NOT NULL,
  recorded_by VARCHAR(40) NOT NULL,
  expense_date VARCHAR(32) NOT NULL,
  created_at VARCHAR(32) NOT NULL,
  INDEX idx_exp_order (order_id),
  INDEX idx_exp_deal (deal_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS shipments (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  shipment_ref VARCHAR(40) NOT NULL UNIQUE,
  order_id VARCHAR(40) NOT NULL,
  customer_id VARCHAR(40) NOT NULL,
  consignee_name VARCHAR(190) DEFAULT '',
  loading_port VARCHAR(120) DEFAULT 'Yokohama, Japan',
  destination_port VARCHAR(120) DEFAULT '',
  shipping_method VARCHAR(30) DEFAULT 'RORO',
  vessel_name VARCHAR(150) DEFAULT '',
  carrier VARCHAR(120) DEFAULT '',
  booking_ref VARCHAR(120) DEFAULT '',
  etd VARCHAR(32) DEFAULT '',
  eta VARCHAR(32) DEFAULT '',
  bl_no VARCHAR(120) DEFAULT '',
  bl_released_at VARCHAR(32) DEFAULT NULL,
  dhl_tracking VARCHAR(120) DEFAULT '',
  status VARCHAR(60) NOT NULL DEFAULT 'Inspection',
  created_by VARCHAR(40) DEFAULT NULL,
  created_at VARCHAR(32) NOT NULL,
  updated_at VARCHAR(32) NOT NULL,
  INDEX idx_ship_order (order_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS documents (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  doc_type VARCHAR(80) NOT NULL,
  title VARCHAR(220) NOT NULL,
  version INT NOT NULL DEFAULT 1,
  customer_id VARCHAR(40) DEFAULT NULL,
  deal_id VARCHAR(40) DEFAULT NULL,
  order_id VARCHAR(40) DEFAULT NULL,
  shipment_id VARCHAR(40) DEFAULT NULL,
  inventory_id VARCHAR(40) DEFAULT NULL,
  file_name VARCHAR(255) NOT NULL,
  stored_name VARCHAR(255) NOT NULL,
  mime_type VARCHAR(120) DEFAULT 'application/octet-stream',
  file_size INT NOT NULL DEFAULT 0,
  is_private TINYINT(1) NOT NULL DEFAULT 1,
  uploaded_by VARCHAR(40) DEFAULT NULL,
  verified_at VARCHAR(32) DEFAULT NULL,
  dispatched_at VARCHAR(32) DEFAULT NULL,
  created_at VARCHAR(32) NOT NULL
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS notifications (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  staff_id VARCHAR(40) NOT NULL,
  event_key VARCHAR(160) NOT NULL UNIQUE,
  kind VARCHAR(40) NOT NULL DEFAULT 'info',
  title VARCHAR(220) NOT NULL,
  body TEXT,
  link VARCHAR(255) DEFAULT '',
  is_read TINYINT(1) NOT NULL DEFAULT 0,
  created_at VARCHAR(32) NOT NULL,
  INDEX idx_notif_staff (staff_id, is_read)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

CREATE TABLE IF NOT EXISTS audit_events (
  id VARCHAR(40) NOT NULL PRIMARY KEY,
  actor_id VARCHAR(40) DEFAULT '',
  actor_name VARCHAR(150) NOT NULL,
  actor_role VARCHAR(40) NOT NULL DEFAULT 'system',
  category VARCHAR(60) NOT NULL,
  action VARCHAR(120) NOT NULL,
  entity_type VARCHAR(60) DEFAULT '',
  entity_id VARCHAR(80) DEFAULT '',
  summary VARCHAR(500) NOT NULL,
  status VARCHAR(30) NOT NULL DEFAULT 'Success',
  ip_address VARCHAR(64) DEFAULT '',
  user_agent VARCHAR(220) DEFAULT '',
  created_at VARCHAR(32) NOT NULL,
  INDEX idx_audit_created (created_at),
  INDEX idx_audit_actor (actor_id),
  INDEX idx_audit_action (action),
  INDEX idx_audit_entity (entity_type, entity_id)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;

INSERT IGNORE INTO schema_migrations (version, name, applied_at) VALUES
  (1, 'initial_schema', '2027-01-02T00:00:00Z'),
  (2, 'order_cost_snapshots', '2027-01-02T00:00:00Z');

SET FOREIGN_KEY_CHECKS = 1;
