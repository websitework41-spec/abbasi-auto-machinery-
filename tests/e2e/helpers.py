"""Reusable browser-level helpers independent of backend implementation."""

import re
from playwright.sync_api import Page, expect


def block_external_traffic(page: Page):
    """Prevent any accidental external network calls (emails, WhatsApp, gateways)."""
    def _route(route):
        url = route.request.url
        if url.startswith("http://127.0.0.1") or url.startswith("http://localhost") or url.startswith("data:") or url.startswith("blob:"):
            route.continue_()
        else:
            route.abort()

    page.route("**/*", _route)


def ensure_owner_and_login(page: Page, base_url: str, email: str, password: str, name: str = "QA Owner"):
    """Complete Initial Owner Setup if needed, then sign in via the CRM UI."""
    page.goto(f"{base_url}/crm/", wait_until="networkidle")
    if page.locator("#setup-form").is_visible():
        page.fill('#setup-form input[name="name"]', name)
        page.fill('#setup-form input[name="email"]', email)
        page.fill('#setup-form input[name="phone"]', "+81-90-0000-0001")
        page.fill('#setup-form input[name="password"]', password)
        page.click('#setup-form button[type="submit"]')
        page.locator("#login-form").wait_for(state="visible", timeout=10000)

    if page.locator("#login-form").is_visible():
        login_via_ui(page, base_url, email, password)


def login_via_ui(page: Page, base_url: str, email: str, password: str):
    """Sign in via the /crm/ login form."""
    if not page.locator("#login-form").is_visible():
        page.goto(f"{base_url}/crm/", wait_until="networkidle")
        page.locator("#login-form").wait_for(state="visible", timeout=10000)
    page.fill('#login-form input[name="email"]', email)
    page.fill('#login-form input[name="password"]', password)
    page.click('#login-form button[type="submit"]')
    page.locator("header.topbar").wait_for(state="visible", timeout=10000)


def logout_via_ui(page: Page):
    """Sign out using the sidebar Sign Out button."""
    page.click("#btn-logout")
    page.locator("#login-form").wait_for(state="visible", timeout=10000)


def create_staff_via_ui(page: Page, name: str, email: str, role: str, password: str):
    """Create a staff account through the /crm/staff UI."""
    page.click('button.nav-btn[data-nav="/crm/staff"]')
    page.locator("#btn-new-staff").wait_for(state="visible", timeout=10000)
    page.click("#btn-new-staff")
    page.fill('#m-staff-form input[name="name"]', name)
    page.fill('#m-staff-form input[name="email"]', email)
    page.select_option('#m-staff-form select[name="role"]', role)
    page.fill('#m-staff-form input[name="password"]', password)
    page.click('#m-staff-form button[type="submit"]')
    page.locator("#modal-bg").wait_for(state="hidden", timeout=10000)
    expect(page.locator("table")).to_contain_text(email)


def attach_error_listeners(page: Page) -> list:
    """Attach console.error and uncaught pageerror listeners to a Playwright page."""
    errors = []
    page.on("pageerror", lambda err: errors.append(f"pageerror: {err}"))
    page.on(
        "console",
        lambda msg: errors.append(f"console.error: {msg.text}")
        if msg.type == "error" and "404" not in msg.text and "403" not in msg.text and "401" not in msg.text and "400" not in msg.text
        else None,
    )
    return errors
