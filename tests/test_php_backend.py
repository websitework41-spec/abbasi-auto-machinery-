"""
Actual PHP 8.3 / MariaDB 13.1 Backend Integration Acceptance Tests.

This suite uses Python strictly as an HTTP test client sending real requests
to the live PHP 8.3 / MariaDB server (default: http://127.0.0.1:8088).
NEVER targets production URLs.
"""

import json
import os
import sys
import unittest
import urllib.error
import urllib.request
from http.cookiejar import CookieJar
from urllib.parse import urlparse

BASE = (os.environ.get("PHP_CRM_BASE_URL") or "http://127.0.0.1:8088").rstrip("/")
OWNER_EMAIL = os.environ.get("PHP_DEMO_OWNER_EMAIL") or "owner@demo.local"
OWNER_PASS = os.environ.get("PHP_DEMO_OWNER_PASS") or "DemoOwner!2026"

parsed = urlparse(BASE)
if (parsed.hostname or "").lower() not in ("127.0.0.1", "localhost", "::1"):
    raise RuntimeError(f"SAFETY BLOCK: Refusing to run PHP tests against non-local URL '{BASE}'.")


class PhpClient:
    def __init__(self, base: str):
        self.base = base
        self.jar = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar))
        self.csrf = ""

    def req(self, method: str, path: str, body=None, headers=None):
        hdrs = {"Accept": "application/json"}
        if self.csrf and method.upper() in ("POST", "PUT", "PATCH", "DELETE"):
            hdrs["X-CSRF-Token"] = self.csrf
        if headers:
            hdrs.update(headers)
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            hdrs["Content-Type"] = "application/json"
        r = urllib.request.Request(self.base + path, data=data, headers=hdrs, method=method.upper())
        try:
            with self.opener.open(r, timeout=15) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                ctype = resp.headers.get("Content-Type", "")
                return resp.status, (json.loads(raw) if "json" in ctype else raw)
        except urllib.error.HTTPError as e:
            raw = e.read().decode("utf-8", errors="replace")
            try:
                return e.code, json.loads(raw)
            except Exception:
                return e.code, raw


class TestPhpMysqlBackend(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.c = PhpClient(BASE)
        st, me = cls.c.req("POST", "/api/auth/login", {"email": OWNER_EMAIL, "password": OWNER_PASS})
        assert st == 200, f"Login failed ({st}): {me}"
        cls.c.csrf = me.get("csrf_token", "")
        if not cls.c.csrf:
            st2, me2 = cls.c.req("GET", "/api/auth/me")
            assert st2 == 200
            cls.c.csrf = me2.get("csrf_token", "")

    def test_01_status_and_hostinger_private_dirs_blocked(self):
        st, body = self.c.req("GET", "/api/status")
        self.assertEqual(st, 200)
        self.assertEqual(body.get("backend"), "php-mysql")
        for blocked in ("/app/config.php", "/database/database.sql", "/private/php-crm/app/router.php"):
            bst, _ = self.c.req("GET", blocked)
            self.assertIn(bst, (403, 404), f"Expected {blocked} blocked, got {bst}")

    def test_02_public_inventory_returns_list_and_live_item(self):
        st, body = self.c.req("GET", "/api/public/inventory")
        self.assertEqual(st, 200)
        self.assertIsInstance(body, list)
        self.assertTrue(any(it.get("stockId") == "JPDC99001" for it in body))

    def test_03_public_inquiry_and_idempotency(self):
        key = "PHP-IDEMP-001"
        payload = {
            "name": "PHP Test Buyer",
            "email": "phptest@example.com",
            "phone": "+254711000999",
            "country": "Kenya",
            "message": "Interested in Land Cruiser Prado",
            "idempotency_key": key,
        }
        st1, r1 = self.c.req("POST", "/api/public/inquiries", payload)
        self.assertIn(st1, (200, 201), r1)
        st2, r2 = self.c.req("POST", "/api/public/inquiries", payload)
        self.assertEqual(st2, 200, r2)
        self.assertEqual(r1.get("id"), r2.get("id"))

    def test_04_financial_reconciliation_exact_dataset(self):
        st, fin = self.c.req("GET", "/api/crm/reports/financial")
        self.assertEqual(st, 200, fin)
        self.assertEqual(fin["invoiced_sales_usd"], "100500.00")
        self.assertEqual(fin["cash_received_usd"], "65000.00")
        self.assertEqual(fin["outstanding_usd"], "35500.00")
        self.assertEqual(fin["cogs_usd"], "68000.00")
        self.assertEqual(fin["direct_expenses_usd"], "4200.00")
        self.assertEqual(fin["expected_profit_usd"], "11500.00")
        self.assertEqual(fin["realized_deal_profit_usd"], "2800.00")
        self.assertEqual(fin["profit_margin_pct"], "6.67")
        self.assertEqual(fin["incomplete_cost_count"], 1)
        self.assertEqual(fin["incomplete_cost_value_usd"], "14000.00")

        # Verify each of the exact 5 orders individually
        by_id = {d["order_id"]: d for d in fin["deal_breakdown"]}
        self.assertFalse(by_id["ORD-5-1"]["cost_complete"])
        self.assertIsNone(by_id["ORD-5-1"]["realized_profit_usd"])
        self.assertEqual(by_id["ORD-5-2"]["expected_profit_usd"], "6500.00")
        self.assertEqual(by_id["ORD-5-3"]["expected_profit_usd"], "5000.00")
        self.assertEqual(by_id["ORD-5-4"]["realized_profit_usd"], "-1700.00")
        self.assertEqual(by_id["ORD-5-5"]["realized_profit_usd"], "4500.00")

    def test_05_no_silent_fx_default_on_non_usd_expense(self):
        st, res = self.c.req("POST", "/api/crm/expenses", {
            "description": "Missing FX test",
            "amount_original": "15000",
            "currency_original": "JPY",
            "fx_rate": "",
        })
        self.assertEqual(st, 400, f"Expected 400 for missing FX rate, got {st}: {res}")

    def test_06_no_silent_fx_default_on_non_usd_quote(self):
        st, res = self.c.req("POST", "/api/crm/quotes", {
            "customer_id": "CUS-DEMO-001",
            "trade_terms": "FOB",
            "currency": "JPY",
            "fx_rate_jpy_per_usd": "",
            "lines": [{"line_type": "Vehicle", "description": "Unit", "quantity": 1, "unit_price_usd": "10000"}],
        })
        self.assertEqual(st, 400, f"Expected 400 for missing quote FX rate, got {st}: {res}")

    def test_07_dashboard_analytics_and_customer_profile(self):
        st, dash = self.c.req("GET", "/api/crm/dashboard")
        self.assertEqual(st, 200, dash)
        self.assertIn("kpis", dash)
        self.assertIn("charts", dash)
        self.assertIn("operational", dash)
        self.assertIn("financials", dash)
        self.assertTrue(len(dash["charts"]["pipeline_funnel"]) > 0)
        self.assertTrue(len(dash["charts"]["country_sales"]) > 0)
        self.assertTrue(len(dash["charts"]["inventory_distribution"]) > 0)
        self.assertTrue(len(dash["charts"]["lead_conversion_trends"]) > 0)
        self.assertTrue(len(dash["charts"]["employee_performance"]) > 0)
        self.assertTrue(len(dash["charts"]["monthly_revenue_profit"]) > 0)
        st2, prof = self.c.req("GET", "/api/crm/customers/CUS-DEMO-001")
        self.assertEqual(st2, 200, prof)
        self.assertIn("communications", prof)

    def test_13_five_role_rbac_restrictions(self):
        for email, pw, allowed_fin in (
            ("manager@demo.local", "DemoMgr!2026", True),
            ("finance@demo.local", "DemoFin!2026", True),
            ("sales@demo.local", "DemoSales!2026", False),
            ("logistics@demo.local", "DemoLog!2026", False),
        ):
            cl = PhpClient(BASE)
            st, res = cl.req("POST", "/api/auth/login", {"email": email, "password": pw})
            self.assertEqual(st, 200, f"Login failed for {email}: {res}")
            fst, _ = cl.req("GET", "/api/crm/reports/financial")
            self.assertEqual(fst, 200 if allowed_fin else 403, f"Role {email} fin access got {fst}")
            bst, _ = cl.req("GET", "/api/crm/backups")
            self.assertEqual(bst, 403, f"Non-owner {email} should not access backups, got {bst}")

    def test_14_reports_analytics_contract_filters_and_rbac(self):
        # Owner gets full analytics & financials
        st, rep = self.c.req("GET", "/api/crm/reports/analytics?grouping=monthly")
        self.assertEqual(st, 200, rep)
        self.assertTrue(rep["can_financials"])
        self.assertEqual(rep["financials"]["invoiced_sales_usd"], "100500.00")
        self.assertEqual(len(rep["sales_series"]), 3)
        self.assertEqual(len(rep["country_performance"]), 5)
        self.assertEqual(len(rep["employee_performance"]), 5)
        self.assertEqual(len(rep["outstanding_orders"]), 2)

        # Country + yearly filter modifies real SQL queries
        st2, rep_k = self.c.req("GET", "/api/crm/reports/analytics?country=Kenya&grouping=yearly&category=machinery")
        self.assertEqual(st2, 200, rep_k)
        self.assertEqual(len(rep_k["country_performance"]), 1)
        self.assertEqual(rep_k["country_performance"][0]["country"], "Kenya")
        self.assertEqual(rep_k["sales_series"][0]["period"], "2026")
        self.assertEqual(rep_k["sales_series"][0]["sales_usd"], "14000.00")
        self.assertTrue(all(it["category"] == "machinery" for it in rep_k["inventory_aging"]))

        # Sales role does NOT receive financial totals in analytics response
        sc = PhpClient(BASE)
        sl, _ = sc.req("POST", "/api/auth/login", {"email": "sales@demo.local", "password": "DemoSales!2026"})
        self.assertEqual(sl, 200)
        st3, rep_s = sc.req("GET", "/api/crm/reports/analytics")
        self.assertEqual(st3, 200, rep_s)
        self.assertFalse(rep_s["can_financials"])
        self.assertIsNone(rep_s["financials"])

    def test_08_audit_trail_and_rbac_unauthenticated_blocked(self):
        st, aud = self.c.req("GET", "/api/crm/audit")
        self.assertEqual(st, 200, aud)
        self.assertIn("items", aud)
        anon = PhpClient(BASE)
        st2, _ = anon.req("GET", "/api/crm/reports/financial")
        self.assertEqual(st2, 401)
        st3, _ = anon.req("GET", "/api/crm/backups")
        self.assertEqual(st3, 401)

    def test_09_backups_endpoint_creates_private_sql_dump(self):
        st, created = self.c.req("POST", "/api/crm/backups", {})
        self.assertEqual(st, 201, created)
        self.assertTrue(created.get("name", "").endswith(".sql"))
        st2, lst = self.c.req("GET", "/api/crm/backups")
        self.assertEqual(st2, 200, lst)
        self.assertTrue(any(it.get("name") == created["name"] for it in lst.get("items", [])))

    def test_10_print_invoice_view_renders_branding_and_bank(self):
        st, html = self.c.req("GET", "/crm/print/invoice/INV-ORD-5-5")
        self.assertEqual(st, 200)
        self.assertIn("ABBASI TRADING LLC", html)
        self.assertIn("22,500.00", html)
        self.assertIn("JPDM99004", html)
        self.assertIn("Bank Details", html)

    def test_11_mfa_setup_generates_totp_secret(self):
        st, res = self.c.req("POST", "/api/auth/mfa/setup", {"action": "generate"})
        self.assertEqual(st, 200, res)
        self.assertTrue(len(res.get("secret", "")) >= 16)
        self.assertIn("otpauth://totp/", res.get("otpauth_url", ""))

    def test_12_unauthenticated_owner_setup_disabled(self):
        st, status = self.c.req("GET", "/api/auth/setup-status")
        self.assertEqual(st, 200)
        self.assertFalse(status.get("needs_setup"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
