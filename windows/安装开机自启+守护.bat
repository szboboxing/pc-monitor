@echo off
chcp 65001 >nul
title 安装开机自启与守护 (V2.1)
cd /d "%~dp0"

net session >nul 2>&1
if %errorlevel% neq 0 (
    echo [提示] 需要管理员权限。
    echo 请右键本文件 -^> 以管理员身份运行。
    pause
    exit /b 1
)

echo ============================================
echo   安装开机自启 + 防火墙 + 端口守护 V2.1
echo ============================================
echo.

echo [*] 放行防火墙 TCP 8765 ...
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

set "PYW=%~dp0runtime\pythonw.exe"
set "GUARD=%~dp0guardian.py"
set "TASK=PCMonitorGuardian"

if not exist "%PYW%" (
    echo [错误] 找不到 %PYW%
    pause
    exit /b 1
)

echo [*] 移除旧任务（若存在）...
schtasks /Delete /TN "%TASK%" /F >nul 2>&1

echo [*] 创建守护任务：每 5 分钟检测一次，服务或 LiteMonitor 掉了自动拉起...
schtasks /Create /TN "%TASK%" /TR "\"%PYW%\" \"%GUARD%\"" /SC MINUTE /MO 5 /RL HIGHEST /F /SD 01/01/2020 /ED 12/31/2099

if %errorlevel% equ 0 (
    echo.
    echo [成功] 开机自启与守护已安装。
    echo   - 任务名称: %TASK%
    echo   - 每 5 分钟自动检测并拉起服务/LiteMonitor
    echo   - 开机自动生效，无需手动启动
    echo [*] 立即执行一次...
    schtasks /Run /TN "%TASK%" >nul 2>&1
) else (
    echo [失败] 计划任务创建失败。
)

echo.
pause
