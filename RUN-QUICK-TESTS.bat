@echo off
setlocal
cd /d "%~dp0"

echo ========================================================
echo  Abbasi Auto Machinery CRM - Quick Smoke Tests
echo ========================================================
echo.

python -m pytest tests/e2e -m quick -v --report-file test-reports\crm-quick-report.html
set QUICK_RC=%ERRORLEVEL%

echo.
echo ========================================================
if %QUICK_RC% EQU 0 (
  echo  ALL QUICK SMOKE TESTS PASSED!
) else (
  echo  QUICK TESTS FAILED ^(Code=%QUICK_RC%^)
)
echo  HTML Report: "%~dp0test-reports\crm-quick-report.html"
echo ========================================================
if exist "test-reports\crm-quick-report.html" start "" "test-reports\crm-quick-report.html"
echo.
pause
exit /b %QUICK_RC%
