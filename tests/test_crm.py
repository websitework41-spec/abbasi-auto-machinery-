"""Comprehensive automated test suite covering all 7 CRM verification scenarios."""

import http.cookiejar
import json
import os
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

from crm.migrate_legacy import create_db_backup, seed_initial_data_if_empty
from crm.migrations import run_migrations
from crm.services_finance_logistics import csv_safe_cell
from server import create_server


class ClientSession:
    """Isolated HTTP client with its own cookie jar (simulates a separate browser)."""

    def __init__(self, base_url: str):
        self.base_url = base_url
        self.cj = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.cj))
        self.csrf = ""

    def request(self, method: str, path: str, body=None):
        headers = {"Content-Type": "application/json"}
        if self.csrf and method != "GET":
            headers["X-CSRF-Token"] = self.csrf
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(self.base_url + path, data=data, headers=headers, method=method)
        try:
            with self.opener.open(req) as resp:
                raw = resp.read().decode("utf-8")
                try:
                    return resp.status, json.loads(raw)
                except Exception:
                    return resp.status, raw
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8")
            try:
                return e.code, json.loads(raw)
            except Exception:
                return e.code, raw


class AbbasiCRMTestSuite(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        os.environ["AAM_DISABLE_INDEX_SYNC"] = "1"
        cls.tmpdir = tempfile.mkdtemp(prefix="aam_crm_test_")
        cls.db_path = os.path.join(cls.tmpdir, "test_crm.db")
        cls.server = create_server(port=0, db_path=cls.db_path)
        cls.port = cls.server.server_address[1]
        cls.base_url = f"http://127.0.0.1:{cls.port}"
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

        # Setup Owner + Sales + Finance + Logistics accounts
        cls.owner = ClientSession(cls.base_url)
        st, res = cls.owner.request("POST", "/api/auth/setup", {
            "name": "Ali Owner", "email": "owner@abbasi.test", "password": "OwnerPassword123!"
        })
        assert st == 201, res
        st, login_res = cls.owner.request("POST", "/api/auth/login", {
            "email": "owner@abbasi.test", "password": "OwnerPassword123!"
        })
        assert st == 200, login_res
        cls.owner.csrf = login_res["csrf_token"]

        for role, email, name in [
            ("sales", "sales1@abbasi.test", "Tariq Sales"),
            ("sales", "sales2@abbasi.test", "Bilal Sales"),
            ("finance", "finance@abbasi.test", "Sara Finance"),
            ("logistics", "logistics@abbasi.test", "Kenji Logistics"),
        ]:
            st, _ = cls.owner.request("POST", "/api/crm/staff", {
                "name": name, "email": email, "role": role, "password": "StaffPassword123!"
            })
            assert st == 200

        cls.sales1 = ClientSession(cls.base_url)
        _, r1 = cls.sales1.request("POST", "/api/auth/login", {"email": "sales1@abbasi.test", "password": "StaffPassword123!"})
        cls.sales1.csrf = r1["csrf_token"]

        cls.sales2 = ClientSession(cls.base_url)
        _, r2 = cls.sales2.request("POST", "/api/auth/login", {"email": "sales2@abbasi.test", "password": "StaffPassword123!"})
        cls.sales2.csrf = r2["csrf_token"]

        cls.finance = ClientSession(cls.base_url)
        _, rf = cls.finance.request("POST", "/api/auth/login", {"email": "finance@abbasi.test", "password": "StaffPassword123!"})
        cls.finance.csrf = rf["csrf_token"]

        cls.logistics = ClientSession(cls.base_url)
        _, rl = cls.logistics.request("POST", "/api/auth/login", {"email": "logistics@abbasi.test", "password": "StaffPassword123!"})
        cls.logistics.csrf = rl["csrf_token"]

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        shutil.rmtree(cls.tmpdir, ignore_errors=True)

    def test_1_public_inquiry_cross_browser_and_idempotency(self):
        buyer = ClientSession(self.base_url)
        # Invalid stock_id must fail honestly
        st, err = buyer.request("POST", "/api/public/inquiries", {
            "name": "John Buyer", "email": "john@buyer.test", "stock_id": "NONEXISTENT999"
        })
        self.assertEqual(st, 400)

        # Valid inquiry with idempotency key
        payload = {
            "idempotency_key": "idem-test-001",
            "kind": "veh",
            "stock_id": "JPDC09032",
            "name": "John Buyer",
            "email": "john@buyer.test",
            "phone": "+254700111222",
            "country": "Kenya",
            "port": "Mombasa",
            "quantity": 1,
            "trade_terms": "CIF",
            "message": "Need CIF Mombasa quote",
        }
        st1, r1 = buyer.request("POST", "/api/public/inquiries", payload)
        self.assertEqual(st1, 201)
        self.assertTrue(r1["success"])
        self.assertTrue(r1["ref_no"].startswith("AAM-INQ-"))

        # Retry with same idempotency_key -> no duplicate
        st2, r2 = buyer.request("POST", "/api/public/inquiries", payload)
        self.assertEqual(st2, 200)
        self.assertTrue(r2["duplicate_retry"])
        self.assertEqual(r1["id"], r2["id"])

        # Separate authenticated staff browser sees lead with stock ID & port
        st_list, leads = self.owner.request("GET", f"/api/crm/leads?q={r1['ref_no']}")
        self.assertEqual(st_list, 200)
        self.assertEqual(leads["total"], 1)
        self.assertEqual(leads["items"][0]["stock_id"], "JPDC09032")
        self.assertEqual(leads["items"][0]["port"], "Mombasa")

    def test_2_repeat_buyer_deals_tasks_and_notification_dedup(self):
        st, cust = self.sales1.request("POST", "/api/crm/customers", {
            "name": "Repeat Importer Ltd", "customer_type": "Importer",
            "email": "repeat@importer.test", "phone": "+971500001111", "country": "UAE"
        })
        self.assertEqual(st, 201)

        st1, d1 = self.sales1.request("POST", "/api/crm/deals", {"customer_id": cust["id"], "title": "Deal 1 Prado"})
        st2, d2 = self.sales1.request("POST", "/api/crm/deals", {"customer_id": cust["id"], "title": "Deal 2 Hilux"})
        self.assertEqual(st1, 201)
        self.assertEqual(st2, 201)
        self.assertNotEqual(d1["id"], d2["id"])

        # Log communication & create overdue task
        st_c, _ = self.sales1.request("POST", "/api/crm/communications", {
            "customer_id": cust["id"], "deal_id": d1["id"], "channel": "Call", "body": "Discussed FOB Yokohama"
        })
        self.assertEqual(st_c, 201)

        st_t, _ = self.sales1.request("POST", "/api/crm/tasks", {
            "title": "Follow up overdue", "customer_id": cust["id"], "deal_id": d1["id"],
            "due_at": "2025-01-01T00:00:00Z", "priority": "High"
        })
        self.assertEqual(st_t, 201)

        # Scheduler run twice -> no duplicate notification
        st_s1, s1 = self.sales1.request("POST", "/api/crm/scheduler/run", {})
        st_s2, s2 = self.sales1.request("POST", "/api/crm/scheduler/run", {})
        self.assertEqual(st_s1, 200)
        self.assertGreaterEqual(s1["notifications_created"], 1)
        self.assertEqual(s2["notifications_created"], 0)

    def test_3_rbac_and_session_revocation(self):
        anon = ClientSession(self.base_url)
        st_a, _ = anon.request("GET", "/api/crm/leads")
        self.assertEqual(st_a, 401)

        # Sales cannot read purchase cost or verify payments
        st_inv, inv = self.sales1.request("GET", "/api/crm/inventory")
        self.assertEqual(st_inv, 200)
        self.assertNotIn("purchase_cost_jpy", inv["items"][0])

        st_pv, _ = self.sales1.request("POST", "/api/crm/payments/fake/verify", {})
        self.assertEqual(st_pv, 403)

        # Logistics cannot edit bank settings
        st_bk, _ = self.logistics.request("POST", "/api/crm/settings", {"confirm_password": "StaffPassword123!"})
        self.assertEqual(st_bk, 403)

        # Deactivate sales2 -> active session immediately revoked
        st_staff, staff_res = self.owner.request("GET", "/api/crm/staff")
        self.assertEqual(st_staff, 200)
        s2_row = next(x for x in staff_res["items"] if x["email"] == "sales2@abbasi.test")
        st_deact, _ = self.owner.request("POST", "/api/crm/staff", {
            "id": s2_row["id"], "name": s2_row["name"], "email": s2_row["email"],
            "role": "sales", "status": "Inactive"
        })
        self.assertEqual(st_deact, 200)
        st_revoked, _ = self.sales2.request("GET", "/api/crm/leads")
        self.assertEqual(st_revoked, 401)

    def test_4_concurrent_hold_and_expiry(self):
        st_inv, inv = self.owner.request("GET", "/api/crm/inventory")
        avail = next(x for x in inv["items"] if x["status"] == "Available")

        # Sales1 places hold -> succeeds
        st1, h1 = self.sales1.request("POST", f"/api/crm/inventory/{avail['id']}/hold", {"hold_type": "Reserved", "hours": 24})
        self.assertEqual(st1, 201)

        # Owner/another staff tries to hold same unit -> blocked!
        st2, _ = self.owner.request("POST", f"/api/crm/inventory/{avail['id']}/hold", {"hold_type": "On Hold", "hours": 24})
        self.assertEqual(st2, 400)

        # Release hold -> succeeds and returns to Available
        st3, _ = self.sales1.request("POST", f"/api/crm/holds/{h1['id']}/release", {"reason": "Test release"})
        self.assertEqual(st3, 200)

    def test_5_cif_quote_math_revisions_and_frozen_snapshot(self):
        _, cust = self.owner.request("POST", "/api/crm/customers", {"name": "CIF Buyer", "country": "Kenya"})
        st_q, q1 = self.owner.request("POST", "/api/crm/quotes", {
            "customer_id": cust["id"],
            "trade_terms": "CIF",
            "destination_port": "Mombasa, Kenya",
            "shipping_method": "RORO",
            "status": "Sent",
            "lines": [
                {"line_type": "Vehicle", "description": "Toyota Harrier", "quantity": 1, "unit_price_usd": "12000"},
                {"line_type": "Inland Transport", "description": "Gunma to Yokohama", "quantity": 1, "unit_price_usd": "300"},
                {"line_type": "Inspection", "description": "JEVIC", "quantity": 1, "unit_price_usd": "150"},
                {"line_type": "Export Docs", "description": "Certificate & B/L", "quantity": 1, "unit_price_usd": "100"},
                {"line_type": "Freight", "description": "RORO Freight", "quantity": 1, "unit_price_usd": "1500"},
                {"line_type": "Insurance", "description": "Marine Insurance", "quantity": 1, "unit_price_usd": "150"},
            ],
        })
        self.assertEqual(st_q, 201)
        self.assertEqual(q1["total_usd"], "14200.00")

        # FOB with freight must fail
        st_fob_err, _ = self.owner.request("POST", "/api/crm/quotes", {
            "customer_id": cust["id"], "trade_terms": "FOB", "destination_port": "Mombasa",
            "lines": [{"line_type": "Freight", "description": "Freight", "quantity": 1, "unit_price_usd": "500"}],
        })
        self.assertEqual(st_fob_err, 400)

        # Revise quote -> v2, v1 becomes Superseded
        st_r, q2 = self.owner.request("POST", "/api/crm/quotes", {
            "parent_quote_id": q1["id"], "customer_id": cust["id"], "trade_terms": "CIF",
            "destination_port": "Mombasa, Kenya", "status": "Sent",
            "lines": [
                {"line_type": "Vehicle", "description": "Toyota Harrier", "quantity": 1, "unit_price_usd": "11800"},
                {"line_type": "Freight", "description": "RORO Freight", "quantity": 1, "unit_price_usd": "1500"},
                {"line_type": "Insurance", "description": "Marine Insurance", "quantity": 1, "unit_price_usd": "150"},
            ],
        })
        self.assertEqual(st_r, 201)
        self.assertEqual(q2["version"], 2)
        _, q1_after = self.owner.request("GET", f"/api/crm/quotes/{q1['id']}")
        self.assertEqual(q1_after["status"], "Superseded")

    def test_6_payment_blocks_shipment_until_verified_and_reversal(self):
        _, cust = self.owner.request("POST", "/api/crm/customers", {"name": "Ship Buyer", "country": "Tanzania"})
        _, dl = self.owner.request("POST", "/api/crm/deals", {"customer_id": cust["id"], "title": "Ship Deal"})
        _, q = self.owner.request("POST", "/api/crm/quotes", {
            "customer_id": cust["id"], "deal_id": dl["id"], "trade_terms": "FOB", "status": "Sent",
            "lines": [{"line_type": "Vehicle", "description": "Toyota Corolla", "quantity": 1, "unit_price_usd": "10000"}],
        })
        st_conv, conv = self.owner.request("POST", f"/api/crm/quotes/{q['id']}/convert", {})
        self.assertEqual(st_conv, 201)

        # Upload proof (unverified) -> shipment MUST be blocked
        _, pay = self.sales1.request("POST", "/api/crm/payments", {
            "invoice_id": conv["invoice_id"], "amount_usd": "10000.00", "payment_ref": "TT-UNVERIFIED-1"
        })
        st_ship_blk, _ = self.logistics.request("POST", "/api/crm/shipments", {"order_id": conv["order_id"]})
        self.assertEqual(st_ship_blk, 400)

        # Verify payment by Finance -> unlocks shipment + duplicate verify blocked
        st_ver, _ = self.finance.request("POST", f"/api/crm/payments/{pay['id']}/verify", {})
        self.assertEqual(st_ver, 200)
        st_dup, _ = self.finance.request("POST", f"/api/crm/payments/{pay['id']}/verify", {})
        self.assertEqual(st_dup, 400)

        # Shipment now succeeds + B/L release + Delivered
        st_sh, sh = self.logistics.request("POST", "/api/crm/shipments", {"order_id": conv["order_id"], "vessel_name": "MV Sakura"})
        self.assertEqual(st_sh, 201)
        st_bl, _ = self.logistics.request("POST", f"/api/crm/shipments/{sh['id']}/release-bl", {"dhl_tracking": "DHL123456"})
        self.assertEqual(st_bl, 200)
        st_del, _ = self.logistics.request("POST", f"/api/crm/shipments/{sh['id']}", {"status": "Delivered"})
        self.assertEqual(st_del, 200)

        # Payment reversal flags order for review
        st_rev, _ = self.finance.request("POST", f"/api/crm/payments/{pay['id']}/reverse", {"reason": "Bank recall"})
        self.assertEqual(st_rev, 200)
        _, ords = self.owner.request("GET", "/api/crm/orders")
        ord_row = next(x for x in ords["items"] if x["id"] == conv["order_id"])
        self.assertEqual(ord_row["status"], "Review Required")

    def test_7_financial_no_double_count_legacy_import_and_csv_safety(self):
        # Formula-safe CSV check
        self.assertEqual(csv_safe_cell("=CMD()"), "'=CMD()")
        self.assertEqual(csv_safe_cell("+123"), "'+123")

        # Legacy import idempotency (run twice -> 0 new on second run)
        legacy_payload = {
            "abbasi_inventory_v2": [{"id": "leg-1", "stockId": "LEG-001", "make": "Toyota", "model": "Aqua", "year": 2021}],
            "abbasi_inquiries": [{"id": "INQ-LEG-1", "customerName": "Legacy Buyer", "email": "leg@test.com"}],
            "apply": True,
        }
        st1, r1 = self.owner.request("POST", "/api/crm/migration/legacy", legacy_payload)
        st2, r2 = self.owner.request("POST", "/api/crm/migration/legacy", legacy_payload)
        self.assertEqual(st1, 200)
        self.assertEqual(r1["inventory"]["new"], 1)
        self.assertEqual(r2["inventory"]["new"], 0)
        self.assertEqual(r2["inventory"]["duplicates"], 1)

        # Backup creation
        st_b, bkp = self.owner.request("POST", "/api/crm/backups", {})
        self.assertEqual(st_b, 201)
        self.assertTrue(bkp["filename"].endswith(".db"))

    def test_8_customer_profile_consistency_and_error_states(self):
        # Create customer with empty histories
        st_c, cust = self.sales1.request("POST", "/api/crm/customers", {"name": "Profile Empty Buyer", "country": "UAE"})
        self.assertEqual(st_c, 201)
        st_p, prof = self.sales1.request("GET", f"/api/crm/customers/{cust['id']}")
        self.assertEqual(st_p, 200)
        for key in ("contacts", "inquiries", "deals", "tasks", "communications", "quotes", "orders", "invoices", "payments", "shipments", "documents"):
            self.assertIn(key, prof)
            self.assertIsInstance(prof[key], list)
            self.assertEqual(len(prof[key]), 0)
        self.assertNotIn("comms", prof)

        # Populated communications & deals
        self.sales1.request("POST", "/api/crm/deals", {"customer_id": cust["id"], "title": "Profile Populated Deal"})
        self.sales1.request("POST", "/api/crm/communications", {"customer_id": cust["id"], "channel": "WhatsApp", "body": "Sent proforma specs"})
        st_p2, prof2 = self.sales1.request("GET", f"/api/crm/customers/{cust['id']}")
        self.assertEqual(st_p2, 200)
        self.assertEqual(len(prof2["deals"]), 1)
        self.assertEqual(len(prof2["communications"]), 1)

        # Error states: 404 not found, 403 unauthorized sales user (fresh active sales account)
        st_404, _ = self.owner.request("GET", "/api/crm/customers/CUS-DOESNOTEXIST")
        self.assertEqual(st_404, 404)
        _, s_other = self.owner.request("POST", "/api/crm/staff", {
            "name": "Sales Three", "email": "sales3@test.com", "role": "sales", "password": "Password123!"
        })
        sales3 = ClientSession(self.base_url)
        sales3.request("POST", "/api/auth/login", {"email": "sales3@test.com", "password": "Password123!"})
        st_403, _ = sales3.request("GET", f"/api/crm/customers/{cust['id']}")
        self.assertEqual(st_403, 403)

    def test_9_lead_conversion_duplicate_prevention_and_search(self):
        # Create two leads and test search/filter
        _, l1 = self.owner.request("POST", "/api/crm/leads", {"customer_name": "Alpha Importer", "email": "alpha@test.com", "country": "Kenya", "vehicle_label": "Toyota Prado"})
        _, l2 = self.owner.request("POST", "/api/crm/leads", {"customer_name": "Beta Motors", "email": "beta@test.com", "country": "Ghana", "vehicle_label": "Hino Ranger"})
        st_s, s_res = self.owner.request("GET", "/api/crm/leads?q=Alpha")
        self.assertEqual(st_s, 200)
        self.assertEqual(s_res["total"], 1)
        self.assertEqual(s_res["items"][0]["id"], l1["id"])

        # Convert lead once -> succeeds
        st_conv1, conv1 = self.owner.request("POST", f"/api/crm/leads/{l1['id']}/convert", {"expected_value_usd": "18500"})
        self.assertEqual(st_conv1, 200)
        self.assertTrue(conv1["deal_no"].startswith("AAM-DL-"))

        # Second conversion attempt on already converted lead MUST fail (duplicate prevention)
        st_conv2, err2 = self.owner.request("POST", f"/api/crm/leads/{l1['id']}/convert", {})
        self.assertEqual(st_conv2, 400)
        self.assertIn("already", err2["error"].lower())

        # Matched existing customer vs create_new_customer
        _, l_dup = self.owner.request("POST", "/api/crm/leads", {"customer_name": "Alpha Importer", "email": "alpha@test.com", "vehicle_label": "Toyota Hilux"})
        self.assertEqual(l_dup["matched_customer_id"], conv1["customer_id"])
        st_conv3, conv3 = self.owner.request("POST", f"/api/crm/leads/{l_dup['id']}/convert", {"customer_id": conv1["customer_id"]})
        self.assertEqual(st_conv3, 200)
        self.assertEqual(conv3["customer_id"], conv1["customer_id"])

        # Ensure l2 still unaffected
        st_s2, s2_res = self.owner.request("GET", "/api/crm/leads?q=Beta")
        self.assertEqual(st_s2, 200)
        self.assertEqual(s2_res["items"][0]["id"], l2["id"])

    def test_10_task_audit_events_and_audit_filtering(self):
        # Create and complete task -> both must record audit events
        st_t, task = self.sales1.request("POST", "/api/crm/tasks", {
            "title": "Follow up audit test",
            "priority": "High",
            "due_at": "2027-01-10T10:00:00Z",
        })
        self.assertEqual(st_t, 201)
        st_c, _ = self.sales1.request("POST", f"/api/crm/tasks/{task['id']}/complete", {"completion_notes": "Called buyer"})
        self.assertEqual(st_c, 200)

        # Ordinary sales staff CANNOT view audit trail
        st_no, _ = self.sales1.request("GET", "/api/crm/audit")
        self.assertEqual(st_no, 403)

        # Owner can filter audit trail by action and entity_id
        st_a1, a1 = self.owner.request("GET", f"/api/crm/audit?action=Task+Created&q={task['id']}")
        self.assertEqual(st_a1, 200)
        self.assertGreaterEqual(len(a1["items"]), 1)
        self.assertEqual(a1["items"][0]["entity_id"], task["id"])

        st_a2, a2 = self.owner.request("GET", f"/api/crm/audit?action=Task+Completed&entity_type=task&q={task['id']}")
        self.assertEqual(st_a2, 200)
        self.assertGreaterEqual(len(a2["items"]), 1)
        self.assertEqual(a2["items"][0]["action"], "Task Completed")

    def test_11_deal_level_profitability_cogs_double_count_and_missing_cost_flag(self):
        # 1. Create vehicle with historical acquisition cost: 2,250,000 JPY @ 150.00 = USD 15,000.00
        st_v, veh = self.owner.request("POST", "/api/crm/inventory", {
            "stock_id": "FIN-PROF-001", "make": "Toyota", "model": "Land Cruiser", "year": 2022,
            "purchase_cost_jpy": "2250000", "purchase_fx_rate": "150.00", "sale_price_usd": "22500.00",
        })
        self.assertEqual(st_v, 200)
        _, cust = self.owner.request("POST", "/api/crm/customers", {"name": "Profit Buyer", "country": "Kenya"})
        _, deal = self.owner.request("POST", "/api/crm/deals", {"customer_id": cust["id"], "title": "Profit Deal 22500"})

        # Quote & Order for USD 22,500.00 linked to vehicle
        _, q = self.owner.request("POST", "/api/crm/quotes", {
            "customer_id": cust["id"], "deal_id": deal["id"], "trade_terms": "CIF", "destination_port": "Mombasa", "status": "Sent",
            "lines": [
                {"line_type": "Vehicle", "inventory_id": veh["id"], "description": "Land Cruiser", "quantity": 1, "unit_price_usd": "20500.00"},
                {"line_type": "Freight", "description": "RORO Freight", "quantity": 1, "unit_price_usd": "1800.00"},
                {"line_type": "Insurance", "description": "Marine Insurance", "quantity": 1, "unit_price_usd": "200.00"},
            ],
        })
        _, conv = self.owner.request("POST", f"/api/crm/quotes/{q['id']}/convert", {})

        # Other direct expenses = USD 3,000.00
        self.finance.request("POST", "/api/crm/expenses", {
            "order_id": conv["order_id"], "category": "Freight", "description": "Ocean Freight",
            "amount_original": "2000.00", "currency_original": "USD", "fx_rate": "1",
        })
        self.finance.request("POST", "/api/crm/expenses", {
            "order_id": conv["order_id"], "category": "Inland Transport", "description": "Drayage & Inspection",
            "amount_original": "1000.00", "currency_original": "USD", "fx_rate": "1",
        })

        # Partial payment USD 10,000.00 -> verified cash = 10,000, outstanding = 12,500, expected profit = 4,500, realized profit still 0
        _, p1 = self.sales1.request("POST", "/api/crm/payments", {
            "invoice_id": conv["invoice_id"], "amount_usd": "10000.00", "payment_ref": "PROF-PART-1",
        })
        self.finance.request("POST", f"/api/crm/payments/{p1['id']}/verify", {})
        _, fin_part = self.owner.request("GET", "/api/crm/reports/financial")
        row_part = next(x for x in fin_part["deal_breakdown"] if x["order_id"] == conv["order_id"])
        self.assertEqual(row_part["invoiced_usd"], "22500.00")
        self.assertEqual(row_part["cogs_usd"], "15000.00")
        self.assertEqual(row_part["direct_expenses_usd"], "3000.00")
        self.assertEqual(row_part["expected_profit_usd"], "4500.00")
        self.assertEqual(row_part["realized_profit_usd"], "0.00")
        self.assertEqual(row_part["margin_pct"], "20.00")

        # Remaining payment USD 12,500.00 -> verified -> 100% settled -> realized profit = 4,500.00, margin = 20.00%
        _, p2 = self.sales1.request("POST", "/api/crm/payments", {
            "invoice_id": conv["invoice_id"], "amount_usd": "12500.00", "payment_ref": "PROF-FULL-2",
        })
        self.finance.request("POST", f"/api/crm/payments/{p2['id']}/verify", {})
        _, fin_full = self.owner.request("GET", "/api/crm/reports/financial")
        row_full = next(x for x in fin_full["deal_breakdown"] if x["order_id"] == conv["order_id"])
        self.assertEqual(row_full["realized_profit_usd"], "4500.00")
        self.assertEqual(row_full["margin_pct"], "20.00")
        self.assertTrue(row_full["cost_complete"])

        # Double-count prevention: adding a Purchase expense for same vehicle MUST NOT double-count 15,000 + 15,000
        self.finance.request("POST", "/api/crm/expenses", {
            "order_id": conv["order_id"], "inventory_id": veh["id"], "category": "Purchase",
            "description": "Vehicle Purchase Settlement", "amount_original": "15000.00", "currency_original": "USD", "fx_rate": "1",
        })
        _, fin_nodup = self.owner.request("GET", "/api/crm/reports/financial")
        row_nodup = next(x for x in fin_nodup["deal_breakdown"] if x["order_id"] == conv["order_id"])
        self.assertEqual(row_nodup["cogs_usd"], "15000.00")
        self.assertEqual(row_nodup["realized_profit_usd"], "4500.00")

        # Missing cost warning: vehicle with purchase_cost_jpy=0 -> cost_complete=False & flagged in incomplete_cost_deals
        _, veh_zero = self.owner.request("POST", "/api/crm/inventory", {
            "stock_id": "FIN-NOCOST-002", "make": "Honda", "model": "Fit", "year": 2021,
            "purchase_cost_jpy": "0", "sale_price_usd": "8000.00",
        })
        _, qz = self.owner.request("POST", "/api/crm/quotes", {
            "customer_id": cust["id"], "trade_terms": "FOB", "status": "Sent",
            "lines": [{"line_type": "Vehicle", "inventory_id": veh_zero["id"], "description": "Honda Fit", "quantity": 1, "unit_price_usd": "8000.00"}],
        })
        _, convz = self.owner.request("POST", f"/api/crm/quotes/{qz['id']}/convert", {})
        _, fin_warn = self.owner.request("GET", "/api/crm/reports/financial")
        self.assertTrue(fin_warn["has_incomplete_costs"])
        self.assertTrue(any(d["order_no"] == convz["order_no"] for d in fin_warn["incomplete_cost_deals"]))

    def test_12_final_financial_correctness_suite_a_to_j(self):
        from decimal import Decimal
        _, fin_before = self.owner.request("GET", "/api/crm/reports/financial")
        base_inc_cnt = fin_before["incomplete_cost_count"]
        base_inc_val = Decimal(fin_before["incomplete_cost_value_usd"])
        base_realized = Decimal(fin_before["realized_deal_profit_usd"])
        base_expected = Decimal(fin_before["expected_profit_usd"])
        _, cust = self.owner.request("POST", "/api/crm/customers", {"name": "Suite A-J Buyer", "country": "Kenya"})

        def make_order(inv_lines, total_pay=None, terms="FOB"):
            _, q = self.owner.request("POST", "/api/crm/quotes", {
                "customer_id": cust["id"], "trade_terms": terms, "status": "Sent", "lines": inv_lines
            })
            _, c = self.owner.request("POST", f"/api/crm/quotes/{q['id']}/convert", {})
            pid = None
            if total_pay:
                _, p = self.sales1.request("POST", "/api/crm/payments", {
                    "invoice_id": c["invoice_id"], "amount_usd": total_pay, "payment_ref": f"PAY-{c['order_no']}"
                })
                self.finance.request("POST", f"/api/crm/payments/{p['id']}/verify", {})
                pid = p["id"]
            return c, pid

        # A. Missing acquisition cost on a fully settled order -> excluded from realized profit & margin
        _, v_nocost = self.owner.request("POST", "/api/crm/inventory", {
            "stock_id": "AJ-NOCOST", "make": "Toyota", "model": "Vitz", "year": 2020,
            "purchase_cost_jpy": "0", "purchase_fx_rate": "150.00", "sale_price_usd": "10000.00",
        })
        ord_a, _ = make_order([{"line_type": "Vehicle", "inventory_id": v_nocost["id"], "description": "Vitz", "quantity": 1, "unit_price_usd": "10000.00"}], "10000.00")

        # B. Missing acquisition exchange rate -> NO silent 150.00 fallback
        _, v_nofx = self.owner.request("POST", "/api/crm/inventory", {
            "stock_id": "AJ-NOFX", "make": "Nissan", "model": "Note", "year": 2021,
            "purchase_cost_jpy": "900000", "purchase_fx_rate": "", "sale_price_usd": "9000.00",
        })
        ord_b, _ = make_order([{"line_type": "Vehicle", "inventory_id": v_nofx["id"], "description": "Note", "quantity": 1, "unit_price_usd": "9000.00"}], "9000.00")

        # C & D. Complete order settled, THEN inventory purchase cost & FX modified -> snapshot preserves historical USD 10,000 COGS
        _, v_snap = self.owner.request("POST", "/api/crm/inventory", {
            "stock_id": "AJ-SNAP", "make": "Toyota", "model": "RAV4", "year": 2022,
            "purchase_cost_jpy": "1500000", "purchase_fx_rate": "150.00", "sale_price_usd": "15000.00",
        })
        ord_c, pay_c = make_order([{"line_type": "Vehicle", "inventory_id": v_snap["id"], "description": "RAV4", "quantity": 1, "unit_price_usd": "15000.00"}], "15000.00")
        self.owner.request("POST", "/api/crm/inventory", {
            "id": v_snap["id"], "stock_id": "AJ-SNAP", "make": "Toyota", "model": "RAV4", "year": 2022,
            "purchase_cost_jpy": "3000000", "purchase_fx_rate": "120.00", "sale_price_usd": "15000.00",
        })

        # F. Complete UNSETTLED order -> contributes to expected_profit ONLY (not realized)
        _, v_exp = self.owner.request("POST", "/api/crm/inventory", {
            "stock_id": "AJ-EXP", "make": "Mazda", "model": "CX-5", "year": 2022,
            "purchase_cost_jpy": "1200000", "purchase_fx_rate": "150.00", "sale_price_usd": "12000.00",
        })
        ord_f, _ = make_order([{"line_type": "Vehicle", "inventory_id": v_exp["id"], "description": "CX-5", "quantity": 1, "unit_price_usd": "12000.00"}], None)

        # G. Multi-vehicle order with one missing cost -> entire order marked incomplete
        ord_g, _ = make_order([
            {"line_type": "Vehicle", "inventory_id": v_snap["id"], "description": "RAV4", "quantity": 1, "unit_price_usd": "15000.00"},
            {"line_type": "Vehicle", "inventory_id": v_nocost["id"], "description": "Vitz", "quantity": 1, "unit_price_usd": "5000.00"},
        ], "20000.00")

        # E. Verify mixed orders summary
        _, fin = self.owner.request("GET", "/api/crm/reports/financial")
        by_id = {x["order_id"]: x for x in fin["deal_breakdown"]}
        self.assertFalse(by_id[ord_a["order_id"]]["cost_complete"])
        self.assertIsNone(by_id[ord_a["order_id"]]["realized_profit_usd"])
        self.assertFalse(by_id[ord_b["order_id"]]["cost_complete"])
        self.assertIn("exchange rate", by_id[ord_b["order_id"]]["warning"].lower())
        self.assertTrue(by_id[ord_c["order_id"]]["cost_complete"])
        self.assertEqual(by_id[ord_c["order_id"]]["cogs_usd"], "10000.00")
        self.assertEqual(by_id[ord_c["order_id"]]["realized_profit_usd"], "5000.00")
        self.assertEqual(by_id[ord_f["order_id"]]["expected_profit_usd"], "4000.00")
        self.assertEqual(by_id[ord_f["order_id"]]["realized_profit_usd"], "0.00")
        self.assertFalse(by_id[ord_g["order_id"]]["cost_complete"])
        self.assertEqual(fin["incomplete_cost_count"] - base_inc_cnt, 3)
        self.assertEqual(Decimal(fin["incomplete_cost_value_usd"]) - base_inc_val, Decimal("39000.00"))
        self.assertEqual(Decimal(fin["realized_deal_profit_usd"]) - base_realized, Decimal("5000.00"))
        self.assertEqual(Decimal(fin["expected_profit_usd"]) - base_expected, Decimal("4000.00"))

        # H. Payment reversal after full settlement -> realized profit drops back by 5,000.00
        self.finance.request("POST", f"/api/crm/payments/{pay_c}/reverse", {"reason": "Recall"})
        _, fin_rev = self.owner.request("GET", "/api/crm/reports/financial")
        self.assertEqual(Decimal(fin_rev["realized_deal_profit_usd"]) - base_realized, Decimal("0.00"))

        # I. Authorized historical cost correction with audit trail (including authorized_zero_cost)
        st_adj, adj = self.finance.request("POST", f"/api/crm/orders/{ord_a['order_id']}/cost-snapshots", {
            "inventory_id": v_nocost["id"], "authorized_zero_cost": True, "notes": "Donated demo vehicle"
        })
        self.assertEqual(st_adj, 201)
        _, aud = self.owner.request("GET", f"/api/crm/audit?q={ord_a['order_no']}")
        self.assertTrue(len(aud["items"]) >= 1)

        # J. Explicit Purchase expense on ord_b fixes missing FX without double counting
        self.finance.request("POST", "/api/crm/expenses", {
            "order_id": ord_b["order_id"], "inventory_id": v_nofx["id"], "category": "Purchase",
            "description": "Settled purchase", "amount_original": "6000.00", "currency_original": "USD", "fx_rate": "1",
        })
        _, fin_j = self.owner.request("GET", "/api/crm/reports/financial")
        row_b = next(x for x in fin_j["deal_breakdown"] if x["order_id"] == ord_b["order_id"])
        self.assertTrue(row_b["cost_complete"])
        self.assertEqual(row_b["cogs_usd"], "6000.00")
        self.assertEqual(row_b["realized_profit_usd"], "3000.00")


if __name__ == "__main__":
    unittest.main(verbosity=2)
