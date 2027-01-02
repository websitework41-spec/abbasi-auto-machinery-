@echo off
setlocal
title Abbasi Auto Machinery - Stop Local PHP/MySQL CRM
set "REPO=%~dp0"
set "RUNTIME=%REPO%.local-runtime"

if exist "%RUNTIME%\php-crm-server.ps1" (
  powershell -NoProfile -ExecutionPolicy Bypass -File "%RUNTIME%\php-crm-server.ps1" -Action stop
) else (
  echo No local runtime controller found.
)
echo Done.
endlocal
