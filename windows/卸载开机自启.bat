@echo off
chcp 65001 >nul
title 卸载开机自启与守护
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo 请右键本文件 -^> 以管理员身份运行。
    pause
    exit /b 1
)
schtasks /Delete /TN "PCMonitorGuardian" /F
echo.
echo 已卸载开机自启与守护任务。
pause
