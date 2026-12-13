@echo off
chcp 65001 >nul
title 环境自检 (V2.2)
cd /d "%~dp0"
echo ============================================
echo   PC Monitor 环境自检
echo ============================================
echo.

echo [1] 操作系统版本:
ver
for /f "tokens=2,*" %%a in ('reg query "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion" /v ProductName 2^>nul') do echo     %%b
for /f "tokens=2,*" %%a in ('reg query "HKLM\SOFTWARE\Microsoft\Windows NT\CurrentVersion" /v DisplayVersion 2^>nul') do echo     Edition: %%b

echo.
echo [2] 内置 Python:
if exist "%~dp0runtime\python.exe" (
    "%~dp0runtime\python.exe" --version
) else (
    echo     [缺失] runtime\python.exe
)

echo.
echo [3] 内置 .NET 运行时:
if exist "%~dp0dotnet\dotnet.exe" (
    dotnet "%~dp0dotnet\dotnet.exe" --list-runtimes 2>nul | findstr "8.0"
    if errorlevel 1 echo     (需用管理员运行以显示，或 .NET 目录不完整)
) else (
    echo     [缺失] dotnet\dotnet.exe
)

echo.
echo [4] PawnIO 温度驱动:
reg query "HKLM\SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall\PawnIO" /v DisplayVersion 2>nul | findstr "2."
if errorlevel 1 echo     未安装（温度曲线将显示 --，可右键 PawnIO_setup.exe 管理员安装）

echo.
echo [5] 防火墙规则 8765:
netsh advfirewall firewall show rule name="PC Monitor 8765" >nul 2>&1
if %errorlevel% equ 0 (
    echo     已放行
) else (
    echo     未放行（右键「防火墙放行.bat」管理员运行）
)

echo.
echo [6] 监控服务端口 8765:
netstat -ano | findstr ":8765" | findstr LISTENING >nul
if %errorlevel% equ 0 (
    echo     正在监听
) else (
    echo     未运行（双击「一键启动.bat」）
)

echo.
echo [7] 本机局域网 IP:
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /c:"IPv4"') do echo     %%a

echo.
echo ============================================
echo   说明：Server Core 无图形界面，LiteMonitor
echo   无法运行，温度/流量显示 -- 属正常降级，
echo   其它监控项（CPU/内存/硬盘/网络）照常。
echo ============================================
pause
