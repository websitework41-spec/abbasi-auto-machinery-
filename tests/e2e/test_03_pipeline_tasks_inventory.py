"""Areas 6, 7, 8: Sales Pipeline, Tasks & Follow-ups, Inventory & Holds."""

import pytest
from playwright.sync_api import expect

from tests.e2e.helpers import ensure_owner_and_login

OWNER_EMAIL = "e2e.owner@example.test"
OWNER_PASS = "OwnerPass!2027"


@pytest.mark.e2e
def test_06_sales_pipeline_kanban_list_and_won_guard(page, base_url):
    """Area 6: Deals Kanban & List view, create deal, and Won blocked without verified full payment."""
    ensure_owner_and_login(page, base_url, OWNER_EMAIL, OWNER_PASS)
    # Ensure a customer exists
    page.goto(f"{base_url}/crm/customers", wait_until="networkidle")
    page.click("#btn-new-cust")
    page.fill('#m-cust-form input[name="name"]', "Pipeline Test Buyer")
    page.fill('#m-cust-form input[name="country"]', "Kenya")
    page.click('#m-cust-form button[type="submit"]')
    page.locator("#modal-bg").wait_for(state="hidden", timeout=10000)

    page.goto(f"{base_url}/crm/deals", wait_until="networkidle")
    page.click("#btn-new-deal")
    page.fill('#m-deal-form input[name="title"]', "Pipeline Toyota Hilux Deal")
    page.fill('#m-deal-form input[name="expected_value_usd"]', "18000")
    page.click('#m-deal-form button[type="submit"]')
    page.locator("#modal-bg").wait_for(state="hidden", timeout=10000)
    expect(page.locator(".kanban")).to_contain_text("Pipeline Toyota Hilux Deal")

    # Switch to List view & search
    page.click("#btn-deals-list")
    expect(page.locator("table")).to_contain_text("Pipeline Toyota Hilux Deal")

    # Attempt to move directly to Won -> must trigger alert blocking Won without verified payment
    dialogs = []
    page.on("dialog", lambda d: (dialogs.append(d.message), d.accept()))
    row = page.locator("tr", has_text="Pipeline Toyota Hilux Deal").first
    row.locator("select.deal-stage-sel").select_option("Won")
    page.wait_for_timeout(500)
    assert any("100%" in m or "payment" in m.lower() or "order" in m.lower() for m in dialogs), f"Expected Won guard alert, got {dialogs}"


@pytest.mark.e2e
def test_07_tasks_and_followups(page, base_url):
    """Area 7: Create task, filter buckets, and complete task."""
    ensure_owner_and_login(page, base_url, OWNER_EMAIL, OWNER_PASS)
    page.goto(f"{base_url}/crm/tasks", wait_until="networkidle")
    page.click("#btn-new-task")
    page.fill('#m-task-form input[name="title"]', "Playwright Follow-up Task")
    page.select_option('#m-task-form select[name="priority"]', "High")
    page.click('#m-task-form button[type="submit"]')
    page.locator("#modal-bg").wait_for(state="hidden", timeout=10000)
    expect(page.locator("table")).to_contain_text("Playwright Follow-up Task")

    # Complete task (handle prompt)
    page.on("dialog", lambda d: d.accept("Completed in Playwright E2E"))
    row = page.locator("tr", has_text="Playwright Follow-up Task").first
    row.locator(".task-done").click()
    page.wait_for_load_state("networkidle")
    expect(page.locator("tr", has_text="Playwright Follow-up Task").first).to_contain_text("Completed")


@pytest.mark.e2e
def test_08_inventory_crud_multi_image_holds_and_public_sync(page, base_url):
    """Area 8: Add vehicle with multi-images, edit, search, place hold, release hold, verify public sync."""
    ensure_owner_and_login(page, base_url, OWNER_EMAIL, OWNER_PASS)
    page.goto(f"{base_url}/crm/inventory", wait_until="networkidle")
    page.click("#btn-new-inv")
    page.fill('#m-inv-form input[name="stock_id"]', "PW-TEST-901")
    page.fill('#m-inv-form input[name="make"]', "Toyota")
    page.fill('#m-inv-form input[name="model"]', "Prado TX-L")
    page.fill('#m-inv-form input[name="sale_price_usd"]', "24500")
    page.fill("#m-inv-imgs", "hero.jpg, logo-dark.png")
    page.click('#m-inv-form button[type="submit"]')
    page.locator("#modal-bg").wait_for(state="hidden", timeout=10000)

    # Search inventory & retain query
    page.fill('.mod-q[data-mod="inventory"]', "PW-TEST-901")
    page.press('.mod-q[data-mod="inventory"]', "Enter")
    expect(page.locator('.mod-q[data-mod="inventory"]')).to_have_value("PW-TEST-901")
    expect(page.locator("table")).to_contain_text("Prado TX-L")

    # Edit vehicle
    page.locator("tr", has_text="PW-TEST-901").locator(".inv-edit").click()
    page.fill('#m-inv-form input[name="yard_location"]', "Kobe Port Yard")
    page.click('#m-inv-form button[type="submit"]')
    page.locator("#modal-bg").wait_for(state="hidden", timeout=10000)
    expect(page.locator("tr", has_text="PW-TEST-901")).to_contain_text("Kobe Port Yard")

    # Place Hold & then Release
    page.locator("tr", has_text="PW-TEST-901").locator(".inv-hold").click()
    page.select_option('#m-hold-form select[name="hold_type"]', "Reserved")
    page.click('#m-hold-form button[type="submit"]')
    page.locator("#modal-bg").wait_for(state="hidden", timeout=10000)
    expect(page.locator("tr", has_text="PW-TEST-901")).to_contain_text("Reserved")

    page.locator("tr", has_text="PW-TEST-901").locator(".inv-release").click()
    page.wait_for_load_state("networkidle")
    expect(page.locator("tr", has_text="PW-TEST-901")).to_contain_text("Available")

    # Verify live public website API integration (real browser check, index.html untouched)
    page.goto(f"{base_url}/", wait_until="networkidle")
    page.wait_for_function("() => window.__aamInventoryLoaded === true", timeout=10000)
    page.fill("#f-q", "PW-TEST-901")
    expect(page.locator("#x-rgrid")).to_contain_text("Prado TX-L")
    expect(page.locator("#x-rgrid")).to_contain_text("Available")
    # Open vehicle detail modal and verify specs
    page.locator("#x-rgrid article, #x-rgrid .x-card, #x-rgrid a, #x-rgrid button").filter(has_text="PW-TEST-901").first.click()
    expect(page.locator("#m-veh")).to_contain_text("PW-TEST-901")
    expect(page.locator("#m-veh")).to_contain_text("Toyota")

    # Change availability to Reserved through CRM & re-verify on refreshed public website
    page.goto(f"{base_url}/crm/inventory", wait_until="networkidle")
    page.fill('.mod-q[data-mod="inventory"]', "PW-TEST-901")
    page.press('.mod-q[data-mod="inventory"]', "Enter")
    page.locator("tr", has_text="PW-TEST-901").locator(".inv-hold").click()
    page.select_option('#m-hold-form select[name="hold_type"]', "Reserved")
    page.click('#m-hold-form button[type="submit"]')
    page.locator("#modal-bg").wait_for(state="hidden", timeout=10000)
    expect(page.locator("tr", has_text="PW-TEST-901")).to_contain_text("Reserved")

    page.goto(f"{base_url}/", wait_until="networkidle")
    page.wait_for_function("() => window.__aamInventoryLoaded === true", timeout=10000)
    page.fill("#f-q", "PW-TEST-901")
    expect(page.locator("#x-rgrid")).to_contain_text("Reserved")
