"""Areas 2, 3, 4, 5: Website Inquiry, Lead Search, Customer Profiles & Lead Conversion."""

import pytest
from playwright.sync_api import expect

from tests.e2e.helpers import ensure_owner_and_login

OWNER_EMAIL = "e2e.owner@example.test"
OWNER_PASS = "OwnerPass!2027"


@pytest.mark.e2e
@pytest.mark.quick
def test_02_03_04_05_inquiry_lead_search_conversion_and_customer_profile(page, base_url):
    """Areas 2, 3, 4, 5: Full flow from public inquiry -> Lead search -> Conversion modal -> Customer Profile."""
    # Area 2: Public website inquiry submission
    page.goto(f"{base_url}/", wait_until="networkidle")
    page.locator('button[data-open="m-quote"]').first.click()
    modal = page.locator("#m-quote")
    modal.wait_for(state="visible", timeout=10000)
    page.fill('#m-quote input[name="Name"]', "Playwright Fictional Buyer")
    page.fill('#m-quote input[name="Email"]', "pw.buyer@example.test")
    page.fill('#m-quote input[name="Phone"]', "+254700999888")
    page.fill('#m-quote input[name="Country"]', "Kenya")
    page.fill('#m-quote input[name="Port"]', "Mombasa")
    page.select_option('#m-quote select[name="TradeTerms"]', "CIF")
    page.fill('#m-quote textarea[name="Message"]', "Playwright E2E inquiry test")
    page.click('#m-quote button[type="submit"]')
    expect(page.locator("#m-quote")).to_contain_text("AAM-INQ-")

    # Area 3: Lead management & retained search state
    ensure_owner_and_login(page, base_url, OWNER_EMAIL, OWNER_PASS)
    page.goto(f"{base_url}/crm/leads", wait_until="networkidle")
    expect(page.locator("table")).to_contain_text("Playwright Fictional Buyer")

    page.fill("#lead-q", "Playwright Fictional")
    page.press("#lead-q", "Enter")
    page.wait_for_load_state("networkidle")
    expect(page.locator("#lead-q")).to_have_value("Playwright Fictional")
    expect(page.locator(".alert--info")).to_contain_text("1")

    page.click("#btn-lead-clear")
    page.wait_for_load_state("networkidle")
    expect(page.locator("#lead-q")).to_have_value("")

    # Area 5: Lead conversion confirmation modal (Cancel then Confirm)
    row = page.locator("tr", has_text="Playwright Fictional Buyer").first
    row.locator(".lead-convert").click()
    expect(page.locator("#modal-bg")).to_contain_text("Confirm Lead Conversion")
    expect(page.locator("#modal-bg")).to_contain_text("Playwright Fictional Buyer")
    page.click("#m-close")
    expect(page.locator("#modal-bg")).to_have_count(0)
    expect(row.locator(".lead-convert")).to_be_visible()

    row.locator(".lead-convert").click()
    page.fill('#m-convert-form input[name="expected_value_usd"]', "19500")
    page.click("#m-confirm-convert")
    expect(page.locator(".alert--ok")).to_contain_text("AAM-DL-")

    # Area 4: Customer profile loads all sections, survives reload, and handles 404 safely
    page.click('.alert--ok button:has-text("Open Customer Profile")')
    page.wait_for_load_state("networkidle")
    expect(page.locator("main.content")).to_contain_text("Playwright Fictional Buyer")
    expect(page.locator("main.content")).to_contain_text("Communications & Timeline")
    expect(page.locator("main.content")).to_contain_text("Quotations")
    expect(page.locator("main.content")).to_contain_text("Documents")
    expect(page.locator("main.content")).not_to_contain_text("Loading...")

    page.reload(wait_until="networkidle")
    expect(page.locator("main.content")).to_contain_text("Playwright Fictional Buyer")

    # 404 Customer Not Found shows Retry button (never stuck on Loading...)
    page.goto(f"{base_url}/crm/customers/CUS-DOESNOTEXIST", wait_until="networkidle")
    expect(page.locator(".alert--err")).to_be_visible()
    expect(page.locator("#btn-retry-profile")).to_be_visible()


@pytest.mark.e2e
def test_04_manual_customer_creation_and_search(page, base_url):
    """Area 4: Manual customer creation and Customers search retention."""
    ensure_owner_and_login(page, base_url, OWNER_EMAIL, OWNER_PASS)
    page.goto(f"{base_url}/crm/customers", wait_until="networkidle")
    page.click("#btn-new-cust")
    page.fill('#m-cust-form input[name="name"]', "Manual Test Importer")
    page.fill('#m-cust-form input[name="email"]', "manual.imp@example.test")
    page.fill('#m-cust-form input[name="country"]', "Tanzania")
    page.click('#m-cust-form button[type="submit"]')
    page.locator("#modal-bg").wait_for(state="hidden", timeout=10000)
    expect(page.locator("main.content")).to_contain_text("Manual Test Importer")
    page.click('button[data-nav="/crm/customers"]')
    page.wait_for_load_state("networkidle")
    expect(page.locator("table")).to_contain_text("Manual Test Importer")

    page.fill('.mod-q[data-mod="customers"]', "Manual Test Importer")
    page.press('.mod-q[data-mod="customers"]', "Enter")
    expect(page.locator('.mod-q[data-mod="customers"]')).to_have_value("Manual Test Importer")
    expect(page.locator("table")).to_contain_text("Manual Test Importer")
