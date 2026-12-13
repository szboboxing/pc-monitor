"""监控守护脚本：由计划任务每分钟执行一次（静默）。
- 若 8765 端口未监听，则拉起 pc-monitor 服务。
- 若 LiteMonitor 未运行，则拉起 LiteMonitor。
设计：单次执行、快速退出，不常驻；由 Windows 计划任务负责定时。
进程检测用纯 ctypes（不启动任何子进程）。
"""
import ctypes
import os
import socket
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

BASE = Path(__file__).resolve().parent
PYW = Path(sys.executable).with_name("pythonw.exe")
if not PYW.exists():
    PYW = Path(sys.executable)
SRV = BASE / "pc-monitor-server.py"
LITE_EXE = BASE / "LiteMonitor_v1.3.6-win-x64" / "LiteMonitor_v1.3.6-win-x64" / "LiteMonitor.exe"
DOTNET = BASE / "dotnet"


def port_open(port=8765, host="127.0.0.1"):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(1)
    try:
        return s.connect_ex((host, port)) == 0
    finally:
        s.close()


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD), ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", wintypes.DWORD), ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD), ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD), ("szExeFile", wintypes.WCHAR * 260),
    ]


def proc_running(exe_name):
    target = exe_name.lower()
    snap = ctypes.windll.kernel32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
    if snap == -1:
        return False
    try:
        entry = PROCESSENTRY32W()
        entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = ctypes.windll.kernel32.Process32FirstW(snap, ctypes.byref(entry))
        while ok:
            if entry.szExeFile.lower() == target:
                return True
            ok = ctypes.windll.kernel32.Process32NextW(snap, ctypes.byref(entry))
        return False
    finally:
        ctypes.windll.kernel32.CloseHandle(snap)


DETACHED = 0x00000008 | 0x00000200 | 0x01000000  # DETACHED|NEW_GROUP|BREAKAWAY

if not port_open():
    try:
        subprocess.Popen([str(PYW), str(SRV)], cwd=str(BASE),
                         creationflags=DETACHED,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True)
    except Exception:
        pass

if LITE_EXE.exists() and not proc_running("LiteMonitor.exe"):
    try:
        env = os.environ.copy()
        if DOTNET.exists():
            env["DOTNET_ROOT"] = str(DOTNET)
            env["DOTNET_MULTILEVEL_LOOKUP"] = "0"
        subprocess.Popen([str(LITE_EXE)], cwd=str(LITE_EXE.parent), env=env,
                         creationflags=DETACHED,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True)
    except Exception:
        pass
