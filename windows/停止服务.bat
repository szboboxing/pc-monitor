@echo off
chcp 65001 >nul
title 停止 PC Monitor V2.1
cd /d "%~dp0"

echo [*] 正在关闭监控服务与 LiteMonitor...
for /f "tokens=5" %%p in ('netstat -ano ^| findstr ":8765" ^| findstr LISTENING') do taskkill /F /PID %%p >nul 2>&1
taskkill /F /IM LiteMonitor.exe >nul 2>&1

echo.
echo 已停止。（若装了守护，5 分钟内会自动重新拉起）
echo 如需彻底停止，请先运行"卸载开机自启.bat"。
timeout /t 5 >nul
