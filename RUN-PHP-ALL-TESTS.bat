@echo off
setlocal
title Abbasi Auto Machinery - All PHP/MySQL Tests
set "REPO=%~dp0"
cd /d "%REPO%"

echo [1/3] Running PHP syntax validation...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p = (Get-ChildItem \"$env:LOCALAPPDATA\Microsoft\WinGet\Packages\PHP.PHP.8.3*\" -Filter php.exe -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1).FullName; if (-not $p) { $p = 'php' }; Get-ChildItem php-crm -Filter *.php -Recurse | ForEach-Object { & $p -l $_.FullName; if ($LASTEXITCODE -ne 0) { exit 1 } }"
if errorlevel 1 goto fail

echo [2/3] Running PHP/MySQL backend integration suite...
python tests\test_php_backend.py
if errorlevel 1 goto fail

echo [3/3] Running Playwright E2E suite against local PHP/MySQL server...
set "CRM_BASE_URL=http://127.0.0.1:8088"
python -m pytest tests\e2e --report-file=test-reports\php-playwright-report.html
if errorlevel 1 goto fail

echo.
echo [PASS] All PHP/MySQL tests passed! Report: test-reports\php-playwright-report.html
pause
exit /b 0

:fail
echo.
echo [FAIL] One or more PHP/MySQL test stages failed.
pause
exit /b 1
