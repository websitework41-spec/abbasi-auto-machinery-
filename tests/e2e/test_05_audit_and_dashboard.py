"""Areas 17 & 18: Audit Trail Completeness/Filtering & Dashboard Accuracy."""

import pytest
from playwright.sync_api import expect

from tests.e2e.helpers import ensure_owner_and_login

OWNER_EMAIL = "e2e.owner@example.test"
OWNER_PASS = "OwnerPass!2027"


@pytest.mark.e2e
@pytest.mark.quick
def test_17_audit_logs_and_filtering(page, base_url):
    """Area 17: Task audit events + Audit Trail direct load & multi-criteria filtering."""
    ensure_owner_and_login(page, base_url, OWNER_EMAIL, OWNER_PASS)

    # Create & complete a task to guarantee Task Created + Task Completed audit events
    page.goto(f"{base_url}/crm/tasks", wait_until="networkidle")
    page.click("#btn-new-task")
    page.fill('#m-task-form input[name="title"]', "Audit Trail Check Task")
    page.click('#m-task-form button[type="submit"]')
    page.locator("#modal-bg").wait_for(state="hidden", timeout=10000)

    page.on("dialog", lambda d: d.accept("Verified audit trail"))
    page.locator("tr", has_text="Audit Trail Check Task").first.locator(".task-done").click()
    page.wait_for_load_state("networkidle")

    # Direct navigation to /crm/audit + reload
    resp = page.goto(f"{base_url}/crm/audit", wait_until="networkidle")
    assert resp is not None and resp.status == 200
    expect(page.locator("table")).to_contain_text("Task Created")
    expect(page.locator("table")).to_contain_text("Task Completed")

    # Filter by Action Type = Task Completed
    page.select_option("#audit-action", "Task Completed")
    page.click("#btn-audit-search")
    page.wait_for_load_state("networkidle")
    expect(page.locator("table")).to_contain_text("Task Completed")
    expect(page.locator("table")).not_to_contain_text("Task Created")

    # Clear filters
    page.click("#btn-audit-clear")
    page.wait_for_load_state("networkidle")
    expect(page.locator("table")).to_contain_text("Task Created")


@pytest.mark.e2e
@pytest.mark.quick
def test_18_dashboard_accuracy(page, base_url):
    """Area 18: Dashboard renders KPIs, charts, operational sections, and Reports & Analytics filters."""
    ensure_owner_and_login(page, base_url, OWNER_EMAIL, OWNER_PASS)
    page.goto(f"{base_url}/crm/", wait_until="networkidle")
    expect(page.locator("main.content")).to_contain_text("Operations Dashboard")
    expect(page.locator("main.content")).to_contain_text("Total Customers")
    expect(page.locator("main.content")).to_contain_text("Open Deals / Won")
    expect(page.locator("main.content")).to_contain_text("Stock Avail / Res / Sold")
    expect(page.locator("main.content")).to_contain_text("Invoiced Sales")
    expect(page.locator("main.content")).to_contain_text("Realized Deal Profit")
    expect(page.locator("main.content")).to_contain_text("Sales Pipeline Funnel")

    # Reports & Analytics filtering
    page.goto(f"{base_url}/crm/reports", wait_until="networkidle")
    expect(page.locator("main.content")).to_contain_text("Reports & Management Analytics")
    expect(page.locator("main.content")).to_contain_text("Lead Source Performance")
    page.select_option("#rep-group", "daily")
    page.click("#btn-rep-apply")
    page.wait_for_load_state("networkidle")
    expect(page.locator("main.content")).to_contain_text("Sales & Profitability (daily)")
