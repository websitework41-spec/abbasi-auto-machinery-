@echo off
setlocal
title Abbasi Auto Machinery - All PHP/MySQL Tests (Isolated 8089)
set "REPO=%~dp0"
set "RUNTIME=%REPO%.local-runtime"
cd /d "%REPO%"

echo [1/4] Checking PHP syntax (php -l)...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p = (Get-ChildItem \"$env:LOCALAPPDATA\Microsoft\WinGet\Packages\PHP.PHP.8.3*\" -Filter php.exe -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1).FullName; if (-not $p) { $p = 'php' }; Get-ChildItem php-crm -Filter *.php -Recurse | ForEach-Object { & $p -l $_.FullName; if ($LASTEXITCODE -ne 0) { exit 1 } }"
if errorlevel 1 goto fail

echo [2/4] Starting isolated PHP/MariaDB test instance on 127.0.0.1:8089 (DB: aam_crm_test)...
set "PHP_CRM_BASE_URL=http://127.0.0.1:8089"
set "CRM_BASE_URL=http://127.0.0.1:8089"
powershell -NoProfile -ExecutionPolicy Bypass -File "%RUNTIME%\php-crm-server.ps1" -Action start -DbName aam_crm_test -HttpPort 8089
if errorlevel 1 goto fail

echo [3/4] Running PHP/MySQL backend acceptance tests against 127.0.0.1:8089...
python tests\test_php_backend.py
if errorlevel 1 goto fail

echo [4/4] Running Playwright E2E suite against 127.0.0.1:8089...
python -m pytest tests\e2e --report-file=test-reports\php-playwright-report.html
if errorlevel 1 goto fail

echo.
echo [PASS] All PHP/MySQL acceptance tests passed! Report: test-reports\php-playwright-report.html
pause
exit /b 0

:fail
echo.
echo [FAIL] One or more PHP/MySQL test stages failed.
pause
exit /b 1
