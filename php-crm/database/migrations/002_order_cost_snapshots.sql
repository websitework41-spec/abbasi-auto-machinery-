-- Migration 002: Historical Acquisition Cost Snapshots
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

INSERT IGNORE INTO schema_migrations (version, name, applied_at)
VALUES (2, 'order_cost_snapshots', UTC_TIMESTAMP());
