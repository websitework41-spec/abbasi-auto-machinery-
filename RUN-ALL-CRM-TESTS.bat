@echo off
setlocal
cd /d "%~dp0"

echo ========================================================
echo  Abbasi Auto Machinery CRM - Combined Test Suite
echo ========================================================
echo.

python tests/run_all_reports.py
set RC=%ERRORLEVEL%

echo.
echo ========================================================
if %RC% EQU 0 (
  echo  ALL BACKEND AND BROWSER TESTS PASSED!
) else (
  echo  SOME TESTS FAILED ^(Exit=%RC%^)
)
echo  Combined HTML Report: "%~dp0test-reports\crm-combined-report.html"
echo ========================================================
if exist "test-reports\crm-combined-report.html" start "" "test-reports\crm-combined-report.html"
echo.
pause
exit /b %RC%
