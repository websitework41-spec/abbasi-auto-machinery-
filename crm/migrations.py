"""Versioned relational schema migrations for Abbasi Auto Machinery CRM."""

from .db import transaction, utc_now_iso

MIGRATIONS = [
    (
        1,
        "initial_crm_schema",
        """
        CREATE TABLE IF NOT EXISTS schema_migrations (
            version INTEGER PRIMARY KEY,
            name TEXT NOT NULL,
            applied_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS staff (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            email TEXT NOT NULL UNIQUE,
            phone TEXT DEFAULT '',
            role TEXT NOT NULL CHECK(role IN ('owner','manager','sales','finance','logistics')),
            department TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'Active' CHECK(status IN ('Active','Inactive')),
            password_hash TEXT NOT NULL DEFAULT '',
            mfa_secret TEXT DEFAULT '',
            mfa_enabled INTEGER NOT NULL DEFAULT 0,
            failed_login_attempts INTEGER NOT NULL DEFAULT 0,
            locked_until TEXT DEFAULT NULL,
            must_change_password INTEGER NOT NULL DEFAULT 0,
            last_active TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS sessions (
            id TEXT PRIMARY KEY,
            staff_id TEXT NOT NULL REFERENCES staff(id) ON DELETE CASCADE,
            token_hash TEXT NOT NULL UNIQUE,
            csrf_token TEXT NOT NULL,
            ip_address TEXT DEFAULT '',
            user_agent TEXT DEFAULT '',
            expires_at TEXT NOT NULL,
            revoked_at TEXT DEFAULT NULL,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_sessions_staff ON sessions(staff_id);
        CREATE INDEX IF NOT EXISTS idx_sessions_token ON sessions(token_hash);

        CREATE TABLE IF NOT EXISTS password_resets (
            id TEXT PRIMARY KEY,
            staff_id TEXT NOT NULL REFERENCES staff(id) ON DELETE CASCADE,
            token_hash TEXT NOT NULL UNIQUE,
            expires_at TEXT NOT NULL,
            used_at TEXT DEFAULT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS customers (
            id TEXT PRIMARY KEY,
            customer_code TEXT NOT NULL UNIQUE,
            name TEXT NOT NULL,
            company_name TEXT DEFAULT '',
            customer_type TEXT NOT NULL DEFAULT 'Individual' CHECK(customer_type IN ('Individual','Dealer','Importer','Company')),
            email TEXT DEFAULT '',
            email_norm TEXT DEFAULT '',
            phone TEXT DEFAULT '',
            phone_norm TEXT DEFAULT '',
            country TEXT DEFAULT '',
            default_port TEXT DEFAULT '',
            language TEXT DEFAULT 'English',
            address TEXT DEFAULT '',
            preferences TEXT DEFAULT '',
            notes TEXT DEFAULT '',
            assigned_staff_id TEXT REFERENCES staff(id) ON DELETE SET NULL,
            is_archived INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_customers_email_norm ON customers(email_norm);
        CREATE INDEX IF NOT EXISTS idx_customers_phone_norm ON customers(phone_norm);

        CREATE TABLE IF NOT EXISTS contacts (
            id TEXT PRIMARY KEY,
            customer_id TEXT NOT NULL REFERENCES customers(id) ON DELETE CASCADE,
            name TEXT NOT NULL,
            role_title TEXT DEFAULT '',
            email TEXT DEFAULT '',
            phone TEXT DEFAULT '',
            whatsapp TEXT DEFAULT '',
            is_primary INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_contacts_customer ON contacts(customer_id);

        CREATE TABLE IF NOT EXISTS inventory (
            id TEXT PRIMARY KEY,
            stock_id TEXT NOT NULL UNIQUE,
            category TEXT NOT NULL DEFAULT 'cars',
            make TEXT NOT NULL,
            model TEXT NOT NULL,
            year INTEGER NOT NULL,
            chassis_no TEXT DEFAULT '',
            mileage TEXT DEFAULT '',
            engine TEXT DEFAULT '',
            transmission TEXT DEFAULT '',
            fuel TEXT DEFAULT '',
            drive TEXT DEFAULT '',
            steering TEXT DEFAULT '',
            color TEXT DEFAULT '',
            doors_seats TEXT DEFAULT '',
            grade TEXT DEFAULT '',
            condition_notes TEXT DEFAULT '',
            yard_location TEXT DEFAULT 'Gunma HQ Yard',
            origin TEXT NOT NULL DEFAULT 'Japan',
            status TEXT NOT NULL DEFAULT 'Available' CHECK(status IN ('Available','On Hold','Reserved','Sold','New Arrival')),
            is_published INTEGER NOT NULL DEFAULT 1,
            image TEXT NOT NULL DEFAULT 'hero.jpg',
            images_json TEXT NOT NULL DEFAULT '[]',
            description TEXT DEFAULT '',
            purchase_cost_jpy TEXT DEFAULT '0',
            purchase_fx_rate TEXT DEFAULT '150.00',
            sale_price_usd TEXT DEFAULT '0.00',
            inspection_notes TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_inventory_status ON inventory(status);
        CREATE INDEX IF NOT EXISTS idx_inventory_stock_id ON inventory(stock_id);

        CREATE TABLE IF NOT EXISTS stock_holds (
            id TEXT PRIMARY KEY,
            inventory_id TEXT NOT NULL REFERENCES inventory(id) ON DELETE CASCADE,
            customer_id TEXT REFERENCES customers(id) ON DELETE SET NULL,
            deal_id TEXT DEFAULT NULL,
            staff_id TEXT NOT NULL REFERENCES staff(id),
            hold_type TEXT NOT NULL CHECK(hold_type IN ('On Hold','Reserved','Sold')),
            status TEXT NOT NULL DEFAULT 'Active' CHECK(status IN ('Active','Released','Expired','Converted')),
            expires_at TEXT DEFAULT NULL,
            notes TEXT DEFAULT '',
            released_at TEXT DEFAULT NULL,
            released_by TEXT REFERENCES staff(id),
            release_reason TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_holds_inv_status ON stock_holds(inventory_id, status);

        CREATE TABLE IF NOT EXISTS inquiries (
            id TEXT PRIMARY KEY,
            ref_no TEXT NOT NULL UNIQUE,
            idempotency_key TEXT DEFAULT NULL UNIQUE,
            source TEXT NOT NULL DEFAULT 'Website',
            kind TEXT NOT NULL DEFAULT 'gen',
            customer_id TEXT REFERENCES customers(id) ON DELETE SET NULL,
            matched_customer_id TEXT REFERENCES customers(id) ON DELETE SET NULL,
            assigned_staff_id TEXT REFERENCES staff(id) ON DELETE SET NULL,
            priority TEXT NOT NULL DEFAULT 'Warm' CHECK(priority IN ('Hot','Warm','Cold')),
            status TEXT NOT NULL DEFAULT 'New' CHECK(status IN ('New','Contacted','Qualified','Converted','Closed','Duplicate')),
            customer_name TEXT NOT NULL,
            company_name TEXT DEFAULT '',
            email TEXT DEFAULT '',
            email_norm TEXT DEFAULT '',
            phone TEXT DEFAULT '',
            phone_norm TEXT DEFAULT '',
            country TEXT DEFAULT '',
            port TEXT DEFAULT '',
            stock_id TEXT DEFAULT '',
            inventory_id TEXT REFERENCES inventory(id) ON DELETE SET NULL,
            desired_quantity INTEGER NOT NULL DEFAULT 1,
            trade_terms TEXT DEFAULT 'FOB',
            vehicle_label TEXT DEFAULT '',
            message TEXT DEFAULT '',
            next_action TEXT DEFAULT '',
            next_action_at TEXT DEFAULT NULL,
            raw_data_json TEXT DEFAULT '{}',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_inquiries_status ON inquiries(status);
        CREATE INDEX IF NOT EXISTS idx_inquiries_assigned ON inquiries(assigned_staff_id);
        CREATE INDEX IF NOT EXISTS idx_inquiries_email_norm ON inquiries(email_norm);
        CREATE INDEX IF NOT EXISTS idx_inquiries_phone_norm ON inquiries(phone_norm);

        CREATE TABLE IF NOT EXISTS deals (
            id TEXT PRIMARY KEY,
            deal_no TEXT NOT NULL UNIQUE,
            title TEXT NOT NULL,
            customer_id TEXT NOT NULL REFERENCES customers(id) ON DELETE RESTRICT,
            inquiry_id TEXT REFERENCES inquiries(id) ON DELETE SET NULL,
            assigned_staff_id TEXT REFERENCES staff(id) ON DELETE SET NULL,
            stage TEXT NOT NULL DEFAULT 'New' CHECK(stage IN (
                'New','Contacted','Requirements Confirmed','Vehicle Selected',
                'Quotation Sent','Negotiation','PI Issued','Payment Pending','Won','Lost'
            )),
            expected_value_usd TEXT NOT NULL DEFAULT '0.00',
            currency TEXT NOT NULL DEFAULT 'USD',
            trade_terms TEXT NOT NULL DEFAULT 'FOB',
            destination_port TEXT DEFAULT '',
            last_activity_at TEXT NOT NULL,
            next_action TEXT DEFAULT '',
            next_action_at TEXT DEFAULT NULL,
            loss_reason TEXT DEFAULT '',
            won_at TEXT DEFAULT NULL,
            lost_at TEXT DEFAULT NULL,
            is_archived INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_deals_customer ON deals(customer_id);
        CREATE INDEX IF NOT EXISTS idx_deals_stage ON deals(stage);
        CREATE INDEX IF NOT EXISTS idx_deals_assigned ON deals(assigned_staff_id);

        CREATE TABLE IF NOT EXISTS deal_units (
            id TEXT PRIMARY KEY,
            deal_id TEXT NOT NULL REFERENCES deals(id) ON DELETE CASCADE,
            inventory_id TEXT NOT NULL REFERENCES inventory(id) ON DELETE RESTRICT,
            unit_price_usd TEXT NOT NULL DEFAULT '0.00',
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            UNIQUE(deal_id, inventory_id)
        );

        CREATE TABLE IF NOT EXISTS deal_stage_history (
            id TEXT PRIMARY KEY,
            deal_id TEXT NOT NULL REFERENCES deals(id) ON DELETE CASCADE,
            from_stage TEXT DEFAULT '',
            to_stage TEXT NOT NULL,
            changed_by TEXT REFERENCES staff(id),
            note TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS tasks (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            description TEXT DEFAULT '',
            customer_id TEXT REFERENCES customers(id) ON DELETE CASCADE,
            deal_id TEXT REFERENCES deals(id) ON DELETE CASCADE,
            inquiry_id TEXT REFERENCES inquiries(id) ON DELETE CASCADE,
            assigned_to TEXT NOT NULL REFERENCES staff(id),
            created_by TEXT NOT NULL REFERENCES staff(id),
            priority TEXT NOT NULL DEFAULT 'Medium' CHECK(priority IN ('High','Medium','Low')),
            status TEXT NOT NULL DEFAULT 'Open' CHECK(status IN ('Open','Completed','Cancelled')),
            due_at TEXT NOT NULL,
            remind_at TEXT DEFAULT NULL,
            reminder_sent_at TEXT DEFAULT NULL,
            completed_at TEXT DEFAULT NULL,
            completion_notes TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_tasks_assigned_due ON tasks(assigned_to, status, due_at);

        CREATE TABLE IF NOT EXISTS communications (
            id TEXT PRIMARY KEY,
            customer_id TEXT REFERENCES customers(id) ON DELETE CASCADE,
            deal_id TEXT REFERENCES deals(id) ON DELETE SET NULL,
            inquiry_id TEXT REFERENCES inquiries(id) ON DELETE SET NULL,
            staff_id TEXT NOT NULL REFERENCES staff(id),
            channel TEXT NOT NULL CHECK(channel IN ('WhatsApp','Email','Call','Meeting','Note')),
            direction TEXT NOT NULL DEFAULT 'Outbound' CHECK(direction IN ('Inbound','Outbound','Internal')),
            template_key TEXT DEFAULT '',
            subject TEXT DEFAULT '',
            body TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Logged' CHECK(status IN ('Draft','Opened Link','Logged')),
            next_action TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_comms_customer ON communications(customer_id);

        CREATE TABLE IF NOT EXISTS sourcing_requests (
            id TEXT PRIMARY KEY,
            ref_no TEXT NOT NULL UNIQUE,
            customer_id TEXT REFERENCES customers(id) ON DELETE SET NULL,
            deal_id TEXT REFERENCES deals(id) ON DELETE SET NULL,
            assigned_staff_id TEXT REFERENCES staff(id) ON DELETE SET NULL,
            category TEXT DEFAULT 'cars',
            make TEXT NOT NULL,
            model TEXT NOT NULL,
            min_year INTEGER DEFAULT NULL,
            max_year INTEGER DEFAULT NULL,
            max_budget_usd TEXT DEFAULT '0.00',
            destination_port TEXT DEFAULT '',
            quantity INTEGER NOT NULL DEFAULT 1,
            specs TEXT DEFAULT '',
            auction_supplier_ref TEXT DEFAULT '',
            candidate_vehicles_json TEXT NOT NULL DEFAULT '[]',
            customer_approved INTEGER NOT NULL DEFAULT 0,
            matched_inventory_id TEXT REFERENCES inventory(id) ON DELETE SET NULL,
            status TEXT NOT NULL DEFAULT 'Open' CHECK(status IN ('Open','Sourcing','Quoted','Approved','Fulfilled','Cancelled')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS ports (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL UNIQUE,
            country TEXT NOT NULL,
            code TEXT DEFAULT '',
            port_role TEXT NOT NULL DEFAULT 'Destination' CHECK(port_role IN ('Loading','Destination','Both')),
            is_active INTEGER NOT NULL DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS freight_rates (
            id TEXT PRIMARY KEY,
            origin_port TEXT NOT NULL,
            destination_port TEXT NOT NULL,
            shipping_method TEXT NOT NULL CHECK(shipping_method IN ('RORO','Container')),
            vehicle_category TEXT NOT NULL DEFAULT 'cars',
            rate_usd TEXT NOT NULL,
            valid_from TEXT NOT NULL,
            valid_until TEXT NOT NULL,
            notes TEXT DEFAULT '',
            updated_by TEXT REFERENCES staff(id),
            updated_at TEXT NOT NULL,
            UNIQUE(origin_port, destination_port, shipping_method, vehicle_category)
        );

        CREATE TABLE IF NOT EXISTS quotes (
            id TEXT PRIMARY KEY,
            quote_no TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            parent_quote_id TEXT REFERENCES quotes(id) ON DELETE SET NULL,
            deal_id TEXT REFERENCES deals(id) ON DELETE SET NULL,
            customer_id TEXT NOT NULL REFERENCES customers(id),
            created_by TEXT NOT NULL REFERENCES staff(id),
            trade_terms TEXT NOT NULL CHECK(trade_terms IN ('FOB','C&F','CIF')),
            currency TEXT NOT NULL DEFAULT 'USD',
            fx_rate_jpy_per_usd TEXT NOT NULL DEFAULT '150.00',
            fx_date TEXT NOT NULL,
            fx_source TEXT NOT NULL DEFAULT 'Manual',
            loading_port TEXT NOT NULL DEFAULT 'Yokohama, Japan',
            destination_port TEXT NOT NULL,
            shipping_method TEXT NOT NULL DEFAULT 'RORO' CHECK(shipping_method IN ('RORO','Container')),
            valid_until TEXT NOT NULL,
            subtotal_usd TEXT NOT NULL DEFAULT '0.00',
            discount_usd TEXT NOT NULL DEFAULT '0.00',
            total_usd TEXT NOT NULL DEFAULT '0.00',
            status TEXT NOT NULL DEFAULT 'Draft' CHECK(status IN ('Draft','Sent','Accepted','Superseded','Expired','Rejected')),
            notes TEXT DEFAULT '',
            company_snapshot_json TEXT NOT NULL DEFAULT '{}',
            bank_snapshot_json TEXT NOT NULL DEFAULT '{}',
            customer_snapshot_json TEXT NOT NULL DEFAULT '{}',
            terms_snapshot_json TEXT NOT NULL DEFAULT '[]',
            issued_at TEXT DEFAULT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            UNIQUE(quote_no, version)
        );

        CREATE TABLE IF NOT EXISTS quote_lines (
            id TEXT PRIMARY KEY,
            quote_id TEXT NOT NULL REFERENCES quotes(id) ON DELETE CASCADE,
            inventory_id TEXT REFERENCES inventory(id) ON DELETE SET NULL,
            line_type TEXT NOT NULL CHECK(line_type IN ('Vehicle','Inland Transport','Inspection','Export Docs','Freight','Insurance','Other','Discount')),
            description TEXT NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 1,
            unit_price_usd TEXT NOT NULL DEFAULT '0.00',
            total_usd TEXT NOT NULL DEFAULT '0.00',
            cost_jpy TEXT NOT NULL DEFAULT '0',
            sort_order INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS orders (
            id TEXT PRIMARY KEY,
            order_no TEXT NOT NULL UNIQUE,
            quote_id TEXT REFERENCES quotes(id) ON DELETE SET NULL,
            deal_id TEXT REFERENCES deals(id) ON DELETE SET NULL,
            customer_id TEXT NOT NULL REFERENCES customers(id),
            assigned_staff_id TEXT REFERENCES staff(id),
            trade_terms TEXT NOT NULL DEFAULT 'FOB',
            loading_port TEXT NOT NULL DEFAULT 'Yokohama, Japan',
            destination_port TEXT NOT NULL DEFAULT '',
            shipping_method TEXT NOT NULL DEFAULT 'RORO',
            currency TEXT NOT NULL DEFAULT 'USD',
            total_usd TEXT NOT NULL DEFAULT '0.00',
            status TEXT NOT NULL DEFAULT 'Pending Payment' CHECK(status IN ('Pending Payment','Paid','In Fulfillment','Shipped','Delivered','Review Required','Cancelled')),
            needs_review INTEGER NOT NULL DEFAULT 0,
            review_reason TEXT DEFAULT '',
            confirmed_at TEXT DEFAULT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS invoices (
            id TEXT PRIMARY KEY,
            invoice_no TEXT NOT NULL UNIQUE,
            invoice_type TEXT NOT NULL CHECK(invoice_type IN ('Proforma','Commercial')),
            order_id TEXT REFERENCES orders(id) ON DELETE SET NULL,
            quote_id TEXT REFERENCES quotes(id) ON DELETE SET NULL,
            deal_id TEXT REFERENCES deals(id) ON DELETE SET NULL,
            customer_id TEXT NOT NULL REFERENCES customers(id),
            created_by TEXT NOT NULL REFERENCES staff(id),
            currency TEXT NOT NULL DEFAULT 'USD',
            total_usd TEXT NOT NULL DEFAULT '0.00',
            paid_usd TEXT NOT NULL DEFAULT '0.00',
            status TEXT NOT NULL DEFAULT 'Issued' CHECK(status IN ('Draft','Issued','Partially Paid','Paid','Void')),
            issued_at TEXT NOT NULL,
            due_at TEXT DEFAULT NULL,
            company_snapshot_json TEXT NOT NULL DEFAULT '{}',
            bank_snapshot_json TEXT NOT NULL DEFAULT '{}',
            customer_snapshot_json TEXT NOT NULL DEFAULT '{}',
            terms_snapshot_json TEXT NOT NULL DEFAULT '[]',
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS invoice_lines (
            id TEXT PRIMARY KEY,
            invoice_id TEXT NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
            inventory_id TEXT REFERENCES inventory(id) ON DELETE SET NULL,
            line_type TEXT NOT NULL,
            description TEXT NOT NULL,
            quantity INTEGER NOT NULL DEFAULT 1,
            unit_price_usd TEXT NOT NULL DEFAULT '0.00',
            total_usd TEXT NOT NULL DEFAULT '0.00',
            sort_order INTEGER NOT NULL DEFAULT 0
        );

        CREATE TABLE IF NOT EXISTS payments (
            id TEXT PRIMARY KEY,
            payment_ref TEXT NOT NULL UNIQUE,
            customer_id TEXT NOT NULL REFERENCES customers(id),
            order_id TEXT REFERENCES orders(id) ON DELETE SET NULL,
            invoice_id TEXT REFERENCES invoices(id) ON DELETE SET NULL,
            amount_usd TEXT NOT NULL,
            currency TEXT NOT NULL DEFAULT 'USD',
            received_date TEXT NOT NULL,
            method TEXT NOT NULL DEFAULT 'T/T Wire',
            proof_file_id TEXT DEFAULT NULL,
            status TEXT NOT NULL DEFAULT 'Proof Uploaded' CHECK(status IN ('Proof Uploaded','Verified','Reversed')),
            recorded_by TEXT NOT NULL REFERENCES staff(id),
            verified_by TEXT REFERENCES staff(id),
            verified_at TEXT DEFAULT NULL,
            reversed_by TEXT REFERENCES staff(id),
            reversed_at TEXT DEFAULT NULL,
            reversal_reason TEXT DEFAULT '',
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS payment_allocations (
            id TEXT PRIMARY KEY,
            payment_id TEXT NOT NULL REFERENCES payments(id) ON DELETE CASCADE,
            invoice_id TEXT NOT NULL REFERENCES invoices(id) ON DELETE CASCADE,
            order_id TEXT REFERENCES orders(id) ON DELETE SET NULL,
            amount_usd TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Active' CHECK(status IN ('Active','Reversed')),
            created_at TEXT NOT NULL,
            reversed_at TEXT DEFAULT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_pay_alloc_inv ON payment_allocations(invoice_id, status);

        CREATE TABLE IF NOT EXISTS expenses (
            id TEXT PRIMARY KEY,
            deal_id TEXT REFERENCES deals(id) ON DELETE SET NULL,
            order_id TEXT REFERENCES orders(id) ON DELETE SET NULL,
            inventory_id TEXT REFERENCES inventory(id) ON DELETE SET NULL,
            category TEXT NOT NULL CHECK(category IN ('Purchase','Inland Transport','Inspection','Freight','Insurance','Export Docs','Other')),
            description TEXT NOT NULL,
            amount_original TEXT NOT NULL,
            currency_original TEXT NOT NULL DEFAULT 'JPY',
            fx_rate TEXT NOT NULL DEFAULT '150.00',
            amount_usd TEXT NOT NULL,
            recorded_by TEXT NOT NULL REFERENCES staff(id),
            expense_date TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS shipments (
            id TEXT PRIMARY KEY,
            shipment_ref TEXT NOT NULL UNIQUE,
            order_id TEXT NOT NULL REFERENCES orders(id) ON DELETE RESTRICT,
            customer_id TEXT NOT NULL REFERENCES customers(id),
            consignee_name TEXT NOT NULL,
            loading_port TEXT NOT NULL DEFAULT 'Yokohama, Japan',
            destination_port TEXT NOT NULL,
            shipping_method TEXT NOT NULL DEFAULT 'RORO' CHECK(shipping_method IN ('RORO','Container')),
            carrier TEXT DEFAULT '',
            vessel_name TEXT DEFAULT '',
            voyage_no TEXT DEFAULT '',
            booking_ref TEXT DEFAULT '',
            container_no TEXT DEFAULT '',
            bl_no TEXT DEFAULT '',
            etd TEXT DEFAULT '',
            atd TEXT DEFAULT '',
            eta TEXT DEFAULT '',
            ata TEXT DEFAULT '',
            status TEXT NOT NULL DEFAULT 'Inspection' CHECK(status IN ('Inspection','Transport to Port','Booking','Loading','Departure','In Transit','Arrival','Delivered')),
            dhl_tracking TEXT DEFAULT '',
            bl_released_at TEXT DEFAULT NULL,
            bl_released_by TEXT REFERENCES staff(id),
            notes TEXT DEFAULT '',
            updated_by TEXT REFERENCES staff(id),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS shipment_units (
            id TEXT PRIMARY KEY,
            shipment_id TEXT NOT NULL REFERENCES shipments(id) ON DELETE CASCADE,
            inventory_id TEXT NOT NULL REFERENCES inventory(id),
            order_id TEXT NOT NULL REFERENCES orders(id),
            UNIQUE(shipment_id, inventory_id)
        );

        CREATE TABLE IF NOT EXISTS documents (
            id TEXT PRIMARY KEY,
            doc_type TEXT NOT NULL CHECK(doc_type IN ('Auction Sheet','Inspection Report','Proforma Invoice','Commercial Invoice','Payment Proof','Export Certificate','Original B/L','Photos','Courier Receipt','Other')),
            title TEXT NOT NULL,
            version INTEGER NOT NULL DEFAULT 1,
            customer_id TEXT REFERENCES customers(id) ON DELETE SET NULL,
            deal_id TEXT REFERENCES deals(id) ON DELETE SET NULL,
            order_id TEXT REFERENCES orders(id) ON DELETE SET NULL,
            shipment_id TEXT REFERENCES shipments(id) ON DELETE SET NULL,
            inventory_id TEXT REFERENCES inventory(id) ON DELETE SET NULL,
            payment_id TEXT REFERENCES payments(id) ON DELETE SET NULL,
            file_name TEXT NOT NULL,
            stored_path TEXT NOT NULL,
            mime_type TEXT NOT NULL DEFAULT 'application/octet-stream',
            file_size INTEGER NOT NULL DEFAULT 0,
            is_private INTEGER NOT NULL DEFAULT 1,
            verified_by TEXT REFERENCES staff(id),
            verified_at TEXT DEFAULT NULL,
            dispatched_at TEXT DEFAULT NULL,
            uploaded_by TEXT REFERENCES staff(id),
            created_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS notifications (
            id TEXT PRIMARY KEY,
            staff_id TEXT NOT NULL REFERENCES staff(id) ON DELETE CASCADE,
            event_key TEXT NOT NULL,
            kind TEXT NOT NULL DEFAULT 'info',
            title TEXT NOT NULL,
            body TEXT NOT NULL,
            link TEXT DEFAULT '',
            is_read INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            UNIQUE(staff_id, event_key)
        );
        CREATE INDEX IF NOT EXISTS idx_notif_staff ON notifications(staff_id, is_read);

        CREATE TABLE IF NOT EXISTS sales_targets (
            id TEXT PRIMARY KEY,
            staff_id TEXT NOT NULL REFERENCES staff(id) ON DELETE CASCADE,
            period_month TEXT NOT NULL,
            target_deals INTEGER NOT NULL DEFAULT 0,
            target_revenue_usd TEXT NOT NULL DEFAULT '0.00',
            created_by TEXT REFERENCES staff(id),
            created_at TEXT NOT NULL,
            UNIQUE(staff_id, period_month)
        );

        CREATE TABLE IF NOT EXISTS audit_events (
            id TEXT PRIMARY KEY,
            actor_id TEXT DEFAULT '',
            actor_name TEXT NOT NULL,
            actor_role TEXT NOT NULL DEFAULT 'system',
            category TEXT NOT NULL,
            action TEXT NOT NULL,
            entity_type TEXT DEFAULT '',
            entity_id TEXT DEFAULT '',
            summary TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'Success',
            ip_address TEXT DEFAULT '',
            user_agent TEXT DEFAULT '',
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_events(created_at DESC);
        """
    ),
    (
        2,
        "order_cost_snapshots",
        """
        CREATE TABLE IF NOT EXISTS order_cost_snapshots (
            id TEXT PRIMARY KEY,
            order_id TEXT NOT NULL REFERENCES orders(id) ON DELETE CASCADE,
            deal_id TEXT DEFAULT NULL,
            inventory_id TEXT DEFAULT NULL,
            stock_id TEXT DEFAULT '',
            vehicle_label TEXT DEFAULT '',
            original_purchase_amount TEXT DEFAULT NULL,
            original_purchase_currency TEXT NOT NULL DEFAULT 'JPY',
            exchange_rate TEXT DEFAULT NULL,
            exchange_rate_date TEXT DEFAULT '',
            exchange_rate_direction TEXT NOT NULL DEFAULT 'JPY_PER_USD',
            acquisition_cost_usd TEXT DEFAULT NULL,
            cost_allocation TEXT NOT NULL DEFAULT '100%',
            authorized_zero_cost INTEGER NOT NULL DEFAULT 0,
            source TEXT NOT NULL DEFAULT 'quote_convert',
            notes TEXT DEFAULT '',
            recorded_by TEXT DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_ocs_order ON order_cost_snapshots(order_id);
        CREATE INDEX IF NOT EXISTS idx_ocs_inventory ON order_cost_snapshots(inventory_id);
        """
    ),
]


def run_migrations(db_path: str = None):
    with transaction(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                applied_at TEXT NOT NULL
            );
            """
        )
        applied = {
            r["version"]
            for r in conn.execute("SELECT version FROM schema_migrations").fetchall()
        }
        now = utc_now_iso()
        for version, name, sql in MIGRATIONS:
            if version in applied:
                continue
            conn.executescript(sql)
            conn.execute(
                "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                (version, name, now),
            )
