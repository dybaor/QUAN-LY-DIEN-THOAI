@echo off
title [OGK-AGENT] Go Cai Dat Agent
:: Go cai dat hop phap: bat buoc tai khoan phu huynh, co ghi log cuc bo va audit log tren may chu.
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo [ERROR] Chuot phai vao file nay va chon "Run as administrator".
    pause
    exit /b 1
)
"%~dp0agent_service.exe" uninstall
pause
