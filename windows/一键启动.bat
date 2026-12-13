@echo off
chcp 65001 >nul
title PC Monitor V2.1 启动中...
cd /d "%~dp0"

rem 检测是否为 Server Core（无图形界面）：温度数据源 LiteMonitor 无法运行
set "ISCORE=0"
reg query "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion" /v InstallationType 2>nul | findstr /i "Server Core" >nul
if %errorlevel% equ 0 set "ISCORE=1"
if "%ISCORE%"=="1" (
    echo [提示] 检测到 Server Core 无图形界面，LiteMonitor 无法运行，
    echo         温度/流量曲线将显示 --，其它监控项照常，属正常降级。
    echo.
)

echo ============================================
echo   PC Monitor V2.1 硬件状态监控 - 一键启动
echo ============================================
echo.

set "PYW=%~dp0runtime\pythonw.exe"

if not exist "%PYW%" (
    echo [错误] 找不到内置 Python runtime\pythonw.exe
    echo 请确认解压完整，runtime 目录与本文件在同一层。
    pause
    exit /b 1
)

echo [*] 正在放行防火墙端口 8765（手机访问需要）...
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
echo [*] 正在启动监控服务...
start "" "%PYW%" "%~dp0start-server.py"

echo [*] 正在启动 LiteMonitor（温度数据来源，用包内 .NET）...
set "DOTNET_ROOT=%~dp0dotnet"
set "DOTNET_MULTILEVEL_LOOKUP=0"
if exist "%~dp0LiteMonitor_v1.3.6-win-x64\LiteMonitor_v1.3.6-win-x64\LiteMonitor.exe" (
    start "" "%~dp0LiteMonitor_v1.3.6-win-x64\LiteMonitor_v1.3.6-win-x64\LiteMonitor.exe"
)

timeout /t 4 >nul

echo [*] 正在检测本机局域网 IP...
set "IP="
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /c:"IPv4"') do (
    set "IP=%%a"
    goto :showip
)
:showip
set "IP=%IP: =%"
echo.
echo ============================================
echo   启动完成！
echo.
echo   电脑本机访问:  http://127.0.0.1:8765
echo   手机同一WiFi:  http://%IP%:8765
echo.
echo   手机浏览器打开后，菜单里选"添加到主屏幕"
echo   即可当独立 App 使用。
echo ============================================
echo.
echo 关闭本窗口不影响服务运行。
timeout /t 8 >nul
