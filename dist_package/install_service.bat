@echo off
setlocal
title [OGK-AGENT] Cai Dat Agent
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0install_service.ps1"
set "RESULT=%errorlevel%"
pause
exit /b %RESULT%
