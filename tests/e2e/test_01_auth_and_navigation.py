"""Areas 1, 16, 19, 20: Authentication, Staff RBAC, Mobile Responsiveness & Navigation."""

import pytest
from playwright.sync_api import expect

from tests.e2e.helpers import create_staff_via_ui, ensure_owner_and_login, generate_totp, login_via_ui, logout_via_ui

OWNER_EMAIL = "e2e.owner@example.test"
OWNER_PASS = "OwnerPass!2027"


@pytest.mark.e2e
@pytest.mark.quick
def test_01_owner_setup_login_reload_and_logout(page, base_url):
    """Area 1: Initial Owner Setup, invalid login rejection, valid login, reload persistence, logout."""
    ensure_owner_and_login(page, base_url, OWNER_EMAIL, OWNER_PASS, name="E2E Owner")
    expect(page.locator("header.topbar")).to_contain_text("OWNER")

    # Reload should keep authenticated session
    page.reload(wait_until="networkidle")
    expect(page.locator("header.topbar")).to_contain_text("OWNER")

    # Logout & invalid password check
    logout_via_ui(page)
    page.fill('#login-form input[name="email"]', OWNER_EMAIL)
    page.fill('#login-form input[name="password"]', "WrongPass123!")
    page.click('#login-form button[type="submit"]')
    expect(page.locator(".alert--err")).to_be_visible()

    # Valid re-login
    login_via_ui(page, base_url, OWNER_EMAIL, OWNER_PASS)
    expect(page.locator("header.topbar")).to_contain_text("OWNER")


@pytest.mark.e2e
def test_01b_totp_two_factor_authentication(page, base_url):
    """Area 1 (Hardening): Enable TOTP 2FA via Security modal, block login without code, succeed with valid TOTP."""
    ensure_owner_and_login(page, base_url, OWNER_EMAIL, OWNER_PASS, name="E2E Owner")
    mfa_email = "e2e.mfa@example.test"
    mfa_pass = "MfaPass!2027"
    create_staff_via_ui(page, "E2E MFA Staff", mfa_email, "manager", mfa_pass)

    logout_via_ui(page)
    login_via_ui(page, base_url, mfa_email, mfa_pass)

    # Open Security modal and enable TOTP
    page.click("#btn-security")
    page.click("#m-mfa-gen")
    secret_el = page.locator("#m-mfa-box code")
    secret_el.wait_for(state="visible", timeout=10000)
    secret = secret_el.inner_text().strip()
    assert len(secret) >= 16

    code = generate_totp(secret)
    page.fill("#m-mfa-code", code)
    page.click("#m-mfa-verify")
    page.locator("#modal-bg").wait_for(state="hidden", timeout=10000)

    # Logout and verify login WITHOUT TOTP code is rejected
    logout_via_ui(page)
    page.fill('#login-form input[name="email"]', mfa_email)
    page.fill('#login-form input[name="password"]', mfa_pass)
    page.click('#login-form button[type="submit"]')
    expect(page.locator(".alert--err")).to_be_visible()

    # Login WITH valid TOTP code succeeds
    page.fill('#login-form input[name="email"]', mfa_email)
    page.fill('#login-form input[name="password"]', mfa_pass)
    page.fill('#login-form input[name="totp_code"]', generate_totp(secret))
    page.click('#login-form button[type="submit"]')
    page.locator("header.topbar").wait_for(state="visible", timeout=10000)
    expect(page.locator("header.topbar")).to_contain_text("MANAGER")


@pytest.mark.e2e
def test_16_staff_roles_and_permissions(page, base_url):
    """Area 16: Create Manager, Sales, Finance, Logistics roles and verify RBAC UI & API."""
    ensure_owner_and_login(page, base_url, OWNER_EMAIL, OWNER_PASS, name="E2E Owner")

    roles = [
        ("E2E Manager", "e2e.manager@example.test", "manager", "MgrPass!2027"),
        ("E2E Sales", "e2e.sales@example.test", "sales", "SalesPass!2027"),
        ("E2E Finance", "e2e.finance@example.test", "finance", "FinPass!2027"),
        ("E2E Logistics", "e2e.logistics@example.test", "logistics", "LogPass!2027"),
    ]
    for rname, remail, role, rpw in roles:
        create_staff_via_ui(page, rname, remail, role, rpw)

    # Verify Sales cannot see Audit Trail or Staff & Roles, and purchase cost is hidden
    logout_via_ui(page)
    login_via_ui(page, base_url, "e2e.sales@example.test", "SalesPass!2027")
    expect(page.locator("header.topbar")).to_contain_text("SALES")
    expect(page.locator('button.nav-btn[data-nav="/crm/audit"]')).to_have_count(0)
    expect(page.locator('button.nav-btn[data-nav="/crm/staff"]')).to_have_count(0)
    page.click('button.nav-btn[data-nav="/crm/inventory"]')
    expect(page.locator("table")).not_to_contain_text("Cost: JPY")

    # Verify Finance can access Payments & Profit
    logout_via_ui(page)
    login_via_ui(page, base_url, "e2e.finance@example.test", "FinPass!2027")
    expect(page.locator("header.topbar")).to_contain_text("FINANCE")
    expect(page.locator('button.nav-btn[data-nav="/crm/finance"]')).to_be_visible()

    # Verify Logistics cannot see Payments & Profit
    logout_via_ui(page)
    login_via_ui(page, base_url, "e2e.logistics@example.test", "LogPass!2027")
    expect(page.locator("header.topbar")).to_contain_text("LOGISTICS")
    expect(page.locator('button.nav-btn[data-nav="/crm/finance"]')).to_have_count(0)
    expect(page.locator('button.nav-btn[data-nav="/crm/shipments"]')).to_be_visible()


@pytest.mark.e2e
@pytest.mark.quick
def test_19_mobile_responsiveness_and_drawer(page, base_url):
    """Area 19 (Phase 8): Mobile & Tablet/Desktop viewports (375, 390, 430, 768, 1024, 1440, 1920) have zero horizontal overflow."""
    ensure_owner_and_login(page, base_url, OWNER_EMAIL, OWNER_PASS)

    for w, h in ((375, 812), (390, 844), (430, 932), (768, 1024), (1024, 768), (1440, 900), (1920, 1080)):
        page.set_viewport_size({"width": w, "height": h})
        for route in ("/crm/", "/crm/leads", "/crm/audit"):
            page.goto(f"{base_url}{route}", wait_until="networkidle")
            scroll_w = page.evaluate("document.documentElement.scrollWidth")
            client_w = page.evaluate("document.documentElement.clientWidth")
            assert scroll_w <= client_w + 1, f"Horizontal overflow at {w}x{h} on {route}: scrollWidth={scroll_w} > clientWidth={client_w}"
            sec_box = page.locator("#btn-security").bounding_box()
            assert sec_box is not None and sec_box["x"] + sec_box["width"] <= w, f"Security button clipped at {w} on {route}: {sec_box}"

    # Drawer open & navigate on mobile 375x812
    page.set_viewport_size({"width": 375, "height": 812})
    page.goto(f"{base_url}/crm/", wait_until="networkidle")
    page.click("#btn-mob-nav")
    expect(page.locator("aside.side.is-open")).to_be_visible()
    page.click('button.nav-btn[data-nav="/crm/customers"]')
    expect(page).to_have_url(f"{base_url}/crm/customers")


@pytest.mark.e2e
@pytest.mark.quick
def test_20_navigation_direct_urls_and_back_forward(page, base_url):
    """Area 20: All sidebar links, direct URL loads, and browser Back/Forward work cleanly."""
    ensure_owner_and_login(page, base_url, OWNER_EMAIL, OWNER_PASS)

    routes = [
        "/crm/",
        "/crm/leads",
        "/crm/customers",
        "/crm/deals",
        "/crm/tasks",
        "/crm/inventory",
        "/crm/sourcing",
        "/crm/quotes",
        "/crm/orders",
        "/crm/finance",
        "/crm/shipments",
        "/crm/documents",
        "/crm/reports",
        "/crm/staff",
        "/crm/settings",
        "/crm/audit",
        "/crm/migration",
    ]
    for r in routes:
        resp = page.goto(f"{base_url}{r}", wait_until="networkidle")
        assert resp is not None and resp.status == 200, f"Direct URL {r} returned {resp.status if resp else None}"
        expect(page.locator("main.content")).not_to_contain_text("Page not found")

    # Back / Forward navigation
    page.go_back(wait_until="networkidle")
    expect(page).to_have_url(f"{base_url}/crm/audit")
    page.go_forward(wait_until="networkidle")
    expect(page).to_have_url(f"{base_url}/crm/migration")
