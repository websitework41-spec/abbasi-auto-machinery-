"""Combined Backend + Playwright Browser Test Runner & Unified HTML Report Generator."""

import html
import json
import os
import subprocess
import sys
import time
import unittest
from datetime import datetime, timezone

REPO_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, REPO_DIR)
REPORT_DIR = os.path.join(REPO_DIR, "test-reports")
os.makedirs(REPORT_DIR, exist_ok=True)


class RecordingResult(unittest.TestResult):
    def __init__(self):
        super().__init__()
        self.records = []
        self._starts = {}

    def startTest(self, test):
        super().startTest(test)
        self._starts[test.id()] = time.monotonic()

    def _dur(self, test):
        return round(time.monotonic() - self._starts.get(test.id(), time.monotonic()), 2)

    def addSuccess(self, test):
        super().addSuccess(test)
        self.records.append({"suite": "Backend", "name": test.id(), "status": "PASS", "duration": self._dur(test), "detail": "", "browser_errors": [], "screenshot": ""})

    def addFailure(self, test, err):
        super().addFailure(test, err)
        self.records.append({"suite": "Backend", "name": test.id(), "status": "FAIL", "duration": self._dur(test), "detail": self._exc_info_to_string(err, test), "browser_errors": [], "screenshot": ""})

    def addError(self, test, err):
        super().addError(test, err)
        self.records.append({"suite": "Backend", "name": test.id(), "status": "FAIL", "duration": self._dur(test), "detail": self._exc_info_to_string(err, test), "browser_errors": [], "screenshot": ""})

    def addSkip(self, test, reason):
        super().addSkip(test, reason)
        self.records.append({"suite": "Backend", "name": test.id(), "status": "SKIPPED", "duration": self._dur(test), "detail": reason, "browser_errors": [], "screenshot": ""})


def run_backend():
    print("[1/2] Running Backend Integration Tests (tests/test_crm.py)...")
    suite = unittest.defaultTestLoader.loadTestsFromName("tests.test_crm")
    res = RecordingResult()
    t0 = time.monotonic()
    suite.run(res)
    dur = round(time.monotonic() - t0, 2)
    for r in res.records:
        print(f"  {r['name']} ... {r['status']} ({r['duration']}s)")
    rc = 0 if res.wasSuccessful() else 1
    return rc, dur, res.records


def run_browser():
    print("\n[2/2] Running Playwright Browser E2E Tests (tests/e2e)...")
    e2e_report = os.path.join(REPORT_DIR, "crm-test-report.html")
    proc = subprocess.run(
        [sys.executable, "-m", "pytest", "tests/e2e", "-v", "--report-file", e2e_report],
        cwd=REPO_DIR,
    )
    json_path = os.path.join(REPORT_DIR, "e2e-results.json")
    e2e_records = []
    e2e_dur = 0.0
    if os.path.exists(json_path):
        with open(json_path, "r", encoding="utf-8") as f:
            data = json.load(f)
            e2e_dur = data.get("duration", 0.0)
            for item in data.get("results", []):
                e2e_records.append(
                    {
                        "suite": "Browser E2E",
                        "name": f"{item['module']}::{item['name']}",
                        "status": item["status"],
                        "duration": item["duration"],
                        "detail": item.get("detail", ""),
                        "browser_errors": item.get("browser_errors", []),
                        "screenshot": item.get("screenshot", ""),
                    }
                )
    return proc.returncode, e2e_dur, e2e_records


def write_combined_report(backend_records, browser_records, total_dur):
    all_records = backend_records + browser_records
    counts = {"PASS": 0, "FAIL": 0, "BLOCKED": 0, "SKIPPED": 0}
    for r in all_records:
        counts[r["status"]] = counts.get(r["status"], 0) + 1

    rows = []
    for r in all_records:
        st = r["status"]
        cls = {"PASS": "b-pass", "FAIL": "b-fail", "BLOCKED": "b-blocked", "SKIPPED": "b-skip"}.get(st, "b-skip")
        errs = "<br>".join(html.escape(e) for e in r["browser_errors"]) if r["browser_errors"] else "None"
        shot = f'<a href="{html.escape(r["screenshot"])}" target="_blank">View Screenshot</a>' if r["screenshot"] else "—"
        detail = f"<pre>{html.escape(r['detail'][:2500])}</pre>" if r["detail"] else "—"
        rows.append(
            f"""<tr>
              <td><span class="badge b-suite">{html.escape(r['suite'])}</span></td>
              <td><small>{html.escape(r['name'])}</small></td>
              <td><span class="badge {cls}">{st}</span></td>
              <td>{r['duration']}s</td>
              <td>{errs}</td>
              <td>{shot}</td>
              <td>{detail}</td>
            </tr>"""
        )

    now_str = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    out_path = os.path.join(REPORT_DIR, "crm-combined-report.html")
    doc = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <title>Abbasi Auto Machinery · Combined Backend &amp; Browser QA Report</title>
  <style>
    body {{ font-family: system-ui, -apple-system, sans-serif; background: #0b1026; color: #f1f5f9; margin: 0; padding: 24px; }}
    .wrap {{ max-width: 1360px; margin: 0 auto; }}
    h1 {{ margin: 0 0 6px; color: #ffd400; }}
    .meta {{ color: #94a3b8; font-size: 13px; margin-bottom: 18px; }}
    .kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(145px, 1fr)); gap: 12px; margin-bottom: 20px; }}
    .kpi {{ background: #141c3f; border: 1px solid rgba(255,255,255,.12); border-radius: 10px; padding: 14px; }}
    .kpi__lbl {{ font-size: 11px; text-transform: uppercase; color: #94a3b8; }}
    .kpi__val {{ font-size: 26px; font-weight: 700; margin-top: 4px; }}
    table {{ width: 100%; border-collapse: collapse; background: #141c3f; border-radius: 10px; overflow: hidden; font-size: 13px; }}
    th {{ text-align: left; padding: 10px 12px; background: #101736; color: #94a3b8; font-size: 11.5px; text-transform: uppercase; }}
    td {{ padding: 10px 12px; border-top: 1px solid rgba(255,255,255,.08); vertical-align: top; }}
    .badge {{ display: inline-block; padding: 2px 9px; border-radius: 99px; font-weight: 700; font-size: 11px; }}
    .b-suite {{ background: rgba(255,212,0,.15); color: #ffd400; }}
    .b-pass {{ background: rgba(16,185,129,.2); color: #34d399; }}
    .b-fail {{ background: rgba(239,68,68,.2); color: #f87171; }}
    .b-blocked {{ background: rgba(245,158,11,.2); color: #fbbf24; }}
    .b-skip {{ background: rgba(148,163,184,.2); color: #cbd5e1; }}
    pre {{ margin: 0; white-space: pre-wrap; word-break: break-word; font-size: 11.5px; color: #fca5a5; max-width: 480px; }}
    a {{ color: #ffd400; }}
  </style>
</head>
<body>
  <div class="wrap">
    <h1>Abbasi Auto Machinery · Combined Backend &amp; Browser QA Report</h1>
    <div class="meta">Generated: {now_str} · Backend Tests: {len(backend_records)} · Browser Tests: {len(browser_records)} · Total Duration: {total_dur}s</div>
    <div class="kpis">
      <div class="kpi"><div class="kpi__lbl">Total Tests</div><div class="kpi__val">{len(all_records)}</div></div>
      <div class="kpi"><div class="kpi__lbl">PASS</div><div class="kpi__val" style="color:#34d399">{counts['PASS']}</div></div>
      <div class="kpi"><div class="kpi__lbl">FAIL</div><div class="kpi__val" style="color:#f87171">{counts['FAIL']}</div></div>
      <div class="kpi"><div class="kpi__lbl">BLOCKED</div><div class="kpi__val" style="color:#fbbf24">{counts['BLOCKED']}</div></div>
      <div class="kpi"><div class="kpi__lbl">SKIPPED</div><div class="kpi__val" style="color:#cbd5e1">{counts['SKIPPED']}</div></div>
    </div>
    <table>
      <thead><tr><th>Suite</th><th>Test Case</th><th>Status</th><th>Time</th><th>Browser Errors</th><th>Screenshot</th><th>Expected / Actual Details</th></tr></thead>
      <tbody>{''.join(rows)}</tbody>
    </table>
  </div>
</body>
</html>"""
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(doc)
    return out_path


def main():
    t0 = time.monotonic()
    b_rc, _, b_recs = run_backend()
    e_rc, _, e_recs = run_browser()
    total_dur = round(time.monotonic() - t0, 2)
    report_path = write_combined_report(b_recs, e_recs, total_dur)
    print(f"\nCombined HTML Report: {report_path}")
    sys.exit(0 if (b_rc == 0 and e_rc == 0) else 1)


if __name__ == "__main__":
    main()
