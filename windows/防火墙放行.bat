@echo off
chcp 65001 >nul
title 放行防火墙端口 8765 (V2.1)
net session >nul 2>&1
if %errorlevel% neq 0 (
    echo [提示] 需要管理员权限。
    echo 请右键本文件 -^> 以管理员身份运行。
    pause
    exit /b 1
)
echo [*] 放行 TCP 8765 入站规则（手机访问监控页面需要）...
set "FWNAME=PC Monitor 8765"
netsh advfirewall firewall delete rule name="%FWNAME%" >nul 2>&1
netsh advfirewall firewall add rule name="%FWNAME%" dir=in action=allow protocol=TCP localport=8765 >nul 2>&1
if %errorlevel% equ 0 (
    echo [*] 防火墙已放行 TCP 8765
) else (
    echo [!] 防火墙放行失败（可能非管理员运行），手机可能访问不了。
    echo     请右键「防火墙放行.bat」-^> 以管理员身份运行一次。
)

echo.
echo 完成。现在同一 WiFi 下的手机可访问 http://电脑IP:8765
pause
