"""Areas 9, 10, 11, 12, 13, 14, 15: Quotes, Invoices, Orders, Payments, Profit, Shipments, Docs."""

import os
import tempfile
import pytest
from playwright.sync_api import expect

from tests.e2e.helpers import ensure_owner_and_login

OWNER_EMAIL = "e2e.owner@example.test"
OWNER_PASS = "OwnerPass!2027"


@pytest.mark.e2e
def test_09_to_15_full_sales_finance_logistics_and_documents_flow(page, base_url):
    """Areas 9-15: Quote -> Revision -> Print -> Order & PI -> Payment Verify -> CI -> Expense/Profit -> Shipment -> B/L -> Doc."""
    ensure_owner_and_login(page, base_url, OWNER_EMAIL, OWNER_PASS)

    # Ensure a customer exists
    page.goto(f"{base_url}/crm/customers", wait_until="networkidle")
    page.click("#btn-new-cust")
    page.fill('#m-cust-form input[name="name"]', "E2E Export Buyer Ltd")
    page.fill('#m-cust-form input[name="email"]', "export.e2e@example.test")
    page.fill('#m-cust-form input[name="country"]', "Kenya")
    page.fill('#m-cust-form input[name="default_port"]', "Mombasa, Kenya")
    page.click('#m-cust-form button[type="submit"]')
    page.locator("#modal-bg").wait_for(state="hidden", timeout=10000)

    # Area 9: Create CIF Quotation (Vehicle 10,000 + Freight 1,500 + Insurance 150 - Discount 150 = 11,500.00)
    page.goto(f"{base_url}/crm/quotes", wait_until="networkidle")
    page.click("#btn-new-quote")
    page.select_option('#m-quote-form select[name="trade_terms"]', "CIF")
    page.fill('#m-quote-form input[name="destination_port"]', "Mombasa, Kenya")
    first_row = page.locator("#q-lines-box > div").nth(0)
    first_row.locator(".ql-type").select_option("Vehicle")
    first_row.locator(".ql-desc").fill("Toyota Hilux Revo E2E")
    first_row.locator(".ql-price").fill("10000")

    page.click("#q-add-line")
    second_row = page.locator("#q-lines-box > div").nth(1)
    second_row.locator(".ql-type").select_option("Freight")
    second_row.locator(".ql-desc").fill("RORO Freight")
    second_row.locator(".ql-price").fill("1500")

    page.click("#q-add-line")
    third_row = page.locator("#q-lines-box > div").nth(2)
    third_row.locator(".ql-type").select_option("Insurance")
    third_row.locator(".ql-desc").fill("Marine Insurance")
    third_row.locator(".ql-price").fill("150")

    page.click("#q-add-line")
    fourth_row = page.locator("#q-lines-box > div").nth(3)
    fourth_row.locator(".ql-type").select_option("Discount")
    fourth_row.locator(".ql-desc").fill("Repeat Buyer Discount")
    fourth_row.locator(".ql-price").fill("150")

    page.click('#m-quote-form button[type="submit"]')
    page.locator("#modal-bg").wait_for(state="hidden", timeout=10000)
    expect(page.locator("table").first).to_contain_text("11,500.00")

    # Revise quote -> v2
    page.locator("tr", has_text="11,500.00").first.locator(".q-revise").click()
    page.click('#m-quote-form button[type="submit"]')
    page.locator("#modal-bg").wait_for(state="hidden", timeout=10000)
    expect(page.locator("table").first).to_contain_text("v2")

    # Check printable quote route
    print_href = page.locator("tr", has_text="v2").first.locator('a:has-text("Print")').get_attribute("href")
    resp_pq = page.request.get(f"{base_url}{print_href}")
    assert resp_pq.status == 200
    assert "ABBASI TRADING LLC" in resp_pq.text()

    # Areas 10 & 11: Convert v2 Quote -> Order & Proforma Invoice
    page.locator("tr", has_text="v2").first.locator(".q-convert").click()
    page.wait_for_load_state("networkidle")
    expect(page).to_have_url(f"{base_url}/crm/orders")
    expect(page.locator("table").nth(0)).to_contain_text("AAM-ORD-")
    expect(page.locator("table").nth(1)).to_contain_text("Proforma")
    expect(page.locator("table").nth(1)).to_contain_text("11,500.00")

    # Issue Commercial Invoice & check printable invoice
    page.locator(".ord-ci").first.click()
    page.wait_for_load_state("networkidle")
    expect(page.locator("table").nth(1)).to_contain_text("Commercial")

    # Area 12 & 13: Partial payment proof -> Verify -> Remaining balance -> Verify -> Expense & Profit
    page.goto(f"{base_url}/crm/finance", wait_until="networkidle")
    page.click("#btn-new-pay")
    page.fill('#m-pay-form input[name="amount_usd"]', "5000.00")
    page.fill('#m-pay-form input[name="payment_ref"]', "PW-TT-PARTIAL-1")
    page.click('#m-pay-form button[type="submit"]')
    page.locator("#modal-bg").wait_for(state="hidden", timeout=10000)
    expect(page.locator('[data-test="tbl-payments"]')).to_contain_text("PW-TT-PARTIAL-1")

    page.locator("tr", has_text="PW-TT-PARTIAL-1").locator(".pay-verify").click()
    page.wait_for_load_state("networkidle")
    expect(page.locator("tr", has_text="PW-TT-PARTIAL-1")).to_contain_text("Verified")

    # Remaining balance
    page.click("#btn-new-pay")
    page.fill('#m-pay-form input[name="amount_usd"]', "6500.00")
    page.fill('#m-pay-form input[name="payment_ref"]', "PW-TT-FINAL-2")
    page.click('#m-pay-form button[type="submit"]')
    page.locator("#modal-bg").wait_for(state="hidden", timeout=10000)
    page.locator("tr", has_text="PW-TT-FINAL-2").locator(".pay-verify").click()
    expect(page.locator("tr", has_text="PW-TT-FINAL-2")).to_contain_text("Verified")
    expect(page.locator("main.content")).to_contain_text("11,500.00")

    # Record Expense (Direct operational expense: Inland Transport)
    page.click("#btn-new-exp")
    page.select_option('#m-exp-form select[name="category"]', "Inland Transport")
    page.fill('#m-exp-form input[name="description"]', "Port Drayage E2E")
    page.fill('#m-exp-form input[name="amount_original"]', "300")
    page.select_option('#m-exp-form select[name="currency_original"]', "USD")
    page.fill('#m-exp-form input[name="fx_rate"]', "1")
    page.click('#m-exp-form button[type="submit"]')
    page.locator("#modal-bg").wait_for(state="hidden", timeout=10000)
    expect(page.locator("main.content")).to_contain_text("Port Drayage E2E")

    # Area 14: Shipment creation, update, B/L release & Delivered
    page.goto(f"{base_url}/crm/shipments", wait_until="networkidle")
    page.click("#btn-new-ship")
    page.fill('#m-ship-form input[name="vessel_name"]', "MV Playwright Star")
    page.click('#m-ship-form button[type="submit"]')
    page.locator("#modal-bg").wait_for(state="hidden", timeout=10000)
    expect(page.locator("table")).to_contain_text("MV Playwright Star")

    page.on("dialog", lambda d: d.accept("DHL-PW-998877"))
    page.locator("tr", has_text="MV Playwright Star").locator(".ship-bl").click()
    page.wait_for_load_state("networkidle")
    expect(page.locator("tr", has_text="MV Playwright Star")).to_contain_text("B/L Released")

    page.locator("tr", has_text="MV Playwright Star").locator(".ship-edit").click()
    page.select_option('#m-ship-upd select[name="status"]', "Delivered")
    page.click('#m-ship-upd button[type="submit"]')
    page.locator("#modal-bg").wait_for(state="hidden", timeout=10000)
    expect(page.locator("tr", has_text="MV Playwright Star")).to_contain_text("Delivered")

    # Area 15: Private document upload & authorized download
    page.goto(f"{base_url}/crm/documents", wait_until="networkidle")
    with tempfile.NamedTemporaryFile(suffix=".txt", delete=False) as tf:
        tf.write(b"Playwright E2E private inspection document content")
        tmp_doc = tf.name
    try:
        page.click("#btn-new-doc")
        page.fill('#m-doc-form input[name="title"]', "PW Inspection Cert")
        page.set_input_files("#m-doc-file", tmp_doc)
        page.click('#m-doc-form button[type="submit"]')
        page.locator("#modal-bg").wait_for(state="hidden", timeout=10000)
        expect(page.locator("table")).to_contain_text("PW Inspection Cert")

        dl_href = page.locator("tr", has_text="PW Inspection Cert").locator('a:has-text("Download")').get_attribute("href")
        dl_resp = page.request.get(f"{base_url}{dl_href}")
        assert dl_resp.status == 200
        assert b"Playwright E2E private inspection document content" in dl_resp.body()
    finally:
        if os.path.exists(tmp_doc):
            os.remove(tmp_doc)


@pytest.mark.e2e
def test_12_13_18_exact_financials_partial_full_reversal_and_dashboard(page, base_url):
    """Areas 12, 13, 18 (Hardening): Verify exact dedicated data-test financial metrics, reversal -> Review Required, and Dashboard sync."""
    ensure_owner_and_login(page, base_url, OWNER_EMAIL, OWNER_PASS)

    # 1. Verify exact financial numbers using dedicated data-test identifiers
    page.goto(f"{base_url}/crm/finance", wait_until="networkidle")
    expect(page.locator('[data-test="fin-invoiced-sales"]')).to_have_text("USD 11,500.00")
    expect(page.locator('[data-test="fin-verified-cash"]')).to_have_text("USD 11,500.00")
    expect(page.locator('[data-test="fin-outstanding"]')).to_have_text("USD 0.00")
    expect(page.locator('[data-test="fin-direct-expenses"]')).to_have_text("USD 300.00")

    # 2. Reverse PW-TT-FINAL-2 (6,500.00) via UI -> verified cash must drop by 6,500.00 to 5,000.00
    page.on("dialog", lambda d: d.accept("Fictional bank recall test"))
    page.locator("tr", has_text="PW-TT-FINAL-2").locator(".pay-reverse").click()
    expect(page.locator("tr", has_text="PW-TT-FINAL-2")).to_contain_text("Reversed")

    expect(page.locator('[data-test="fin-verified-cash"]')).to_have_text("USD 5,000.00")
    expect(page.locator('[data-test="fin-outstanding"]')).to_have_text("USD 6,500.00")
    expect(page.locator('[data-test="fin-realized-profit"]')).to_have_text("USD 0.00")

    # Verify affected Order is flagged Review Required on /crm/orders
    page.goto(f"{base_url}/crm/orders", wait_until="networkidle")
    expect(page.locator("table").nth(0)).to_contain_text("Review Required")

    # Verify Dashboard KPIs & Financials reflect exact post-reversal Outstanding = USD 6,500.00 and Cash Received = USD 5,000.00
    page.goto(f"{base_url}/crm/", wait_until="networkidle")
    expect(page.locator('[data-test="dash-verified-cash"]')).to_have_text("USD 5,000.00")
    expect(page.locator('[data-test="dash-outstanding"]')).to_have_text("USD 6,500.00")
    expect(page.locator('[data-test="dash-realized-profit"]')).to_have_text("USD 0.00")
