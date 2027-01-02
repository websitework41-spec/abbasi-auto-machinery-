@echo off
setlocal
title Abbasi Auto Machinery - Start Local PHP/MySQL CRM
set "REPO=%~dp0"
set "RUNTIME=%REPO%.local-runtime"

if not exist "%RUNTIME%\php-crm-server.ps1" (
  echo [ERROR] Local PHP/MariaDB runtime helper not found at %RUNTIME%\php-crm-server.ps1
  echo Run setup first or see php-crm\MIGRATION_STATUS.md.
  pause
  exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -File "%RUNTIME%\php-crm-server.ps1" -Action start
if errorlevel 1 (
  echo [ERROR] Failed to start local PHP/MySQL CRM.
  pause
  exit /b 1
)

echo.
echo Abbasi Auto Machinery PHP/MySQL CRM is running at:
echo   http://127.0.0.1:8088/crm/
echo   http://127.0.0.1:8088/
echo.
start "" "http://127.0.0.1:8088/crm/"
endlocal
