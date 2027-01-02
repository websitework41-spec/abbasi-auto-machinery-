@echo off
setlocal
title Abbasi Auto Machinery - PHP Quick Tests
set "REPO=%~dp0"
cd /d "%REPO%"

echo [1/2] Checking PHP syntax (php -l)...
powershell -NoProfile -ExecutionPolicy Bypass -Command "$p = (Get-ChildItem \"$env:LOCALAPPDATA\Microsoft\WinGet\Packages\PHP.PHP.8.3*\" -Filter php.exe -Recurse -ErrorAction SilentlyContinue | Select-Object -First 1).FullName; if (-not $p) { $p = 'php' }; Get-ChildItem php-crm -Filter *.php -Recurse | ForEach-Object { & $p -l $_.FullName; if ($LASTEXITCODE -ne 0) { exit 1 } }"
if errorlevel 1 (
  echo [FAIL] PHP syntax check failed.
  pause
  exit /b 1
)

echo [2/2] Running PHP/MySQL backend acceptance tests...
python tests\test_php_backend.py
if errorlevel 1 (
  echo [FAIL] PHP backend tests failed.
  pause
  exit /b 1
)
echo [PASS] PHP Quick Tests succeeded!
pause
endlocal
