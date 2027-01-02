"""Pytest fixtures, isolated test server, failure screenshots, and HTML reporter."""

import html
import json
import os
import shutil
import tempfile
import threading
import time
from datetime import datetime, timezone

from urllib.parse import urlparse

import pytest
from playwright.sync_api import sync_playwright

from tests.e2e.helpers import attach_error_listeners, block_external_traffic

REPO_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
REPORT_DIR = os.path.join(REPO_DIR, "test-reports")
SCREENSHOT_DIR = os.path.join(REPORT_DIR, "screenshots")

_RESULTS = []
_SESSION_START = None
_ACTIVE_BASE_URL = ""


def pytest_addoption(parser):
    parser.addoption(
        "--report-file",
        action="store",
        default=os.environ.get("CRM_REPORT_FILE", os.path.join(REPORT_DIR, "crm-test-report.html")),
        help="Path to write the HTML test report.",
    )


def pytest_configure(config):
    global _SESSION_START
    _SESSION_START = time.monotonic()
    os.makedirs(REPORT_DIR, exist_ok=True)
    os.makedirs(SCREENSHOT_DIR, exist_ok=True)


@pytest.fixture(scope="session")
def base_url():
    """Provide CRM_BASE_URL if set (strictly localhost-only), else start an isolated local server."""
    global _ACTIVE_BASE_URL
    ext = (os.environ.get("CRM_BASE_URL") or "").strip().rstrip("/")
    if ext:
        parsed = urlparse(ext)
        host = (parsed.hostname or "").lower()
        if host not in ("127.0.0.1", "localhost", "::1"):
            raise RuntimeError(
                f"SAFETY BLOCK: Automated tests are strictly forbidden from running against non-local/production URL '{ext}'."
            )
        _ACTIVE_BASE_URL = ext
        yield ext
        return

    tmp_dir = tempfile.mkdtemp(prefix="aam_e2e_")
    db_path = os.path.join(tmp_dir, "e2e_isolated.db")
    orig_index = None
    index_path = os.path.join(REPO_DIR, "index.html")
    if os.path.exists(index_path):
        with open(index_path, "r", encoding="utf-8") as f:
            orig_index = f.read()

    # Point server/db modules at isolated temporary DB and disable public index.html rewriting
    os.environ["AAM_DB_PATH"] = db_path
    os.environ["AAM_DISABLE_INDEX_SYNC"] = "1"
    import crm.db as crm_db
    crm_db.DB_PATH = db_path
    from server import create_server

    httpd = create_server(port=0, db_path=db_path)
    port = httpd.server_address[1]
    t = threading.Thread(target=httpd.serve_forever, daemon=True)
    t.start()
    url = f"http://127.0.0.1:{port}"
    _ACTIVE_BASE_URL = url
    try:
        yield url
    finally:
        httpd.shutdown()
        httpd.server_close()
        if orig_index is not None:
            with open(index_path, "w", encoding="utf-8") as f:
                f.write(orig_index)
        shutil.rmtree(tmp_dir, ignore_errors=True)


@pytest.fixture(scope="session")
def playwright_browser():
    with sync_playwright() as p:
        browser = None
        last_err = None
        for kwargs in (
            {"headless": True},
            {"headless": True, "channel": "chrome"},
            {"headless": True, "channel": "msedge"},
        ):
            try:
                browser = p.chromium.launch(**kwargs)
                break
            except Exception as e:
                last_err = e
        if browser is None:
            raise last_err
        try:
            yield browser
        finally:
            browser.close()


@pytest.fixture()
def context(playwright_browser):
    ctx = playwright_browser.new_context(viewport={"width": 1280, "height": 800})
    try:
        yield ctx
    finally:
        ctx.close()


@pytest.fixture()
def page(context, request):
    pg = context.new_page()
    block_external_traffic(pg)
    errors = attach_error_listeners(pg)
    request.node._browser_errors = errors
    request.node._playwright_page = pg
    yield pg


@pytest.hookimpl(hookwrapper=True)
def pytest_runtest_makereport(item, call):
    outcome = yield
    rep = outcome.get_result()
    if rep.when != "call" and not (rep.when == "setup" and (rep.skipped or rep.failed)):
        return

    pg = getattr(item, "_playwright_page", None)
    browser_errors = list(getattr(item, "_browser_errors", []))
    screenshot_rel = ""

    # Fail test if uncaught browser JS/console errors occurred during a passing call
    if rep.when == "call" and rep.passed and browser_errors:
        rep.outcome = "failed"
        rep.longrepr = "Uncaught browser errors detected:\n" + "\n".join(browser_errors)

    if rep.failed and pg is not None:
        safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in item.nodeid)
        shot_path = os.path.join(SCREENSHOT_DIR, f"{safe_name}.png")
        try:
            pg.screenshot(path=shot_path, full_page=True)
            screenshot_rel = f"screenshots/{safe_name}.png"
        except Exception:
            pass

    if rep.skipped:
        is_blocked = item.get_closest_marker("blocked") is not None
        status = "BLOCKED" if is_blocked else "SKIPPED"
    elif rep.failed:
        status = "FAIL"
    else:
        status = "PASS"

    detail = ""
    if rep.failed:
        detail = str(rep.longrepr)
    elif rep.skipped and hasattr(rep, "longrepr") and rep.longrepr:
        detail = str(rep.longrepr[-1] if isinstance(rep.longrepr, tuple) else rep.longrepr)

    _RESULTS.append(
        {
            "nodeid": item.nodeid,
            "module": os.path.basename(str(item.fspath)),
            "name": item.name,
            "status": status,
            "duration": round(getattr(rep, "duration", 0.0), 2),
            "detail": detail,
            "browser_errors": browser_errors,
            "screenshot": screenshot_rel,
        }
    )


def pytest_sessionfinish(session, exitstatus):
    report_path = session.config.getoption("--report-file")
    os.makedirs(os.path.dirname(report_path), exist_ok=True)
    total_dur = round(time.monotonic() - (_SESSION_START or time.monotonic()), 2)
    counts = {"PASS": 0, "FAIL": 0, "BLOCKED": 0, "SKIPPED": 0}
    for r in _RESULTS:
        counts[r["status"]] = counts.get(r["status"], 0) + 1

    rows_html = []
    for r in _RESULTS:
        st = r["status"]
        badge_cls = {
            "PASS": "b-pass",
            "FAIL": "b-fail",
            "BLOCKED": "b-blocked",
            "SKIPPED": "b-skip",
        }.get(st, "b-skip")
        shot_html = (
            f'<a href="{html.escape(r["screenshot"])}" target="_blank">View Screenshot</a>'
            if r["screenshot"]
            else "—"
        )
        err_html = "<br>".join(html.escape(e) for e in r["browser_errors"]) if r["browser_errors"] else "None"
        detail_html = f"<pre>{html.escape(r['detail'][:2500])}</pre>" if r["detail"] else "—"
        rows_html.append(
            f"""<tr>
              <td><b>{html.escape(r['module'])}</b><br><small>{html.escape(r['name'])}</small></td>
              <td><span class="badge {badge_cls}">{st}</span></td>
              <td>{r['duration']}s</td>
              <td>{err_html}</td>
              <td>{shot_html}</td>
              <td>{detail_html}</td>
            </tr>"""
        )

    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    doc = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Abbasi Auto Machinery · CRM Automated Test Report</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; background: #0b1026; color: #f1f5f9; margin: 0; padding: 24px; }}
    .wrap {{ max-width: 1320px; margin: 0 auto; }}
    h1 {{ margin: 0 0 6px; color: #ffd400; }}
    .meta {{ color: #94a3b8; font-size: 13px; margin-bottom: 18px; }}
    .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 12px; margin-bottom: 20px; }}
    .kpi {{ background: #141c3f; border: 1px solid rgba(255,255,255,.12); border-radius: 10px; padding: 14px; }}
    .kpi__lbl {{ font-size: 11px; text-transform: uppercase; color: #94a3b8; }}
    .kpi__val {{ font-size: 26px; font-weight: 700; margin-top: 4px; }}
    table {{ width: 100%; border-collapse: collapse; background: #141c3f; border-radius: 10px; overflow: hidden; font-size: 13px; }}
    th {{ text-align: left; padding: 10px 12px; background: #101736; color: #94a3b8; font-size: 11.5px; text-transform: uppercase; }}
    td {{ padding: 10px 12px; border-top: 1px solid rgba(255,255,255,.08); vertical-align: top; }}
    .badge {{ display: inline-block; padding: 2px 9px; border-radius: 99px; font-weight: 700; font-size: 11.5px; }}
    .b-pass {{ background: rgba(16,185,129,.2); color: #34d399; }}
    .b-fail {{ background: rgba(239,68,68,.2); color: #f87171; }}
    .b-blocked {{ background: rgba(245,158,11,.2); color: #fbbf24; }}
    .b-skip {{ background: rgba(148,163,184,.2); color: #cbd5e1; }}
    pre {{ margin: 0; white-space: pre-wrap; word-break: break-word; font-size: 11.5px; color: #fca5a5; max-width: 500px; }}
    a {{ color: #ffd400; }}
  </style>
</head>
<body>
  <div class="wrap">
    <h1>Abbasi Auto Machinery · CRM Automated Browser QA Report</h1>
    <div class="meta">Generated: {now_str} · Target: {html.escape(_ACTIVE_BASE_URL or "N/A")} · Duration: {total_dur}s</div>
    <div class="kpis">
      <div class="kpi"><div class="kpi__lbl">Total</div><div class="kpi__val">{len(_RESULTS)}</div></div>
      <div class="kpi"><div class="kpi__lbl">PASS</div><div class="kpi__val" style="color:#34d399">{counts['PASS']}</div></div>
      <div class="kpi"><div class="kpi__lbl">FAIL</div><div class="kpi__val" style="color:#f87171">{counts['FAIL']}</div></div>
      <div class="kpi"><div class="kpi__lbl">BLOCKED</div><div class="kpi__val" style="color:#fbbf24">{counts['BLOCKED']}</div></div>
      <div class="kpi"><div class="kpi__lbl">SKIPPED</div><div class="kpi__val" style="color:#cbd5e1">{counts['SKIPPED']}</div></div>
    </div>
    <table>
      <thead><tr><th>Test</th><th>Status</th><th>Time</th><th>Browser Errors</th><th>Screenshot</th><th>Expected / Actual Details</th></tr></thead>
      <tbody>{''.join(rows_html)}</tbody>
    </table>
  </div>
</body>
</html>"""
    with open(report_path, "w", encoding="utf-8") as f:
        f.write(doc)
    json_path = os.path.join(REPORT_DIR, "e2e-results.json")
    with open(json_path, "w", encoding="utf-8") as jf:
        json.dump({"base_url": _ACTIVE_BASE_URL, "duration": total_dur, "results": _RESULTS}, jf, indent=2)
