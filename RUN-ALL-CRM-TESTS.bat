@echo off
setlocal
cd /d "%~dp0"

echo ========================================================
echo  Abbasi Auto Machinery CRM - Full Automated Test Suite
echo ========================================================
echo.

echo [1/2] Running Backend Integration Tests (10 tests)...
python -m unittest tests/test_crm.py -v
set BACKEND_RC=%ERRORLEVEL%

echo.
echo [2/2] Running Playwright Browser E2E Tests (20 areas)...
python -m pytest tests/e2e -v --report-file test-reports\crm-test-report.html
set E2E_RC=%ERRORLEVEL%

echo.
echo ========================================================
if %BACKEND_RC% EQU 0 if %E2E_RC% EQU 0 (
  echo  ALL BACKEND AND BROWSER TESTS PASSED!
) else (
  echo  SOME TESTS FAILED ^(Backend=%BACKEND_RC%, Browser=%E2E_RC%^)
)
echo  HTML Report: "%~dp0test-reports\crm-test-report.html"
echo ========================================================
if exist "test-reports\crm-test-report.html" start "" "test-reports\crm-test-report.html"
echo.
pause
if %BACKEND_RC% NEQ 0 exit /b %BACKEND_RC%
exit /b %E2E_RC%
