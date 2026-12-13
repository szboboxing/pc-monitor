"""读取本机硬件状态：CPU/内存/硬盘/GPU/网络/功率。

数据源：LiteMonitor 的 HardwareHistory.json + TrafficHistory.json + 系统性能计数器 + API。
输出 JSON，供 WorkBuddy 与手机端页面直接消费。
"""
import ctypes
import json
import os
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path

# 配置从同目录 config.json 读取；没有配置文件也能跑（相关项显示 --）。
CONFIG = Path(__file__).resolve().parent / "config.json"
def _cfg():
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except Exception:
        return {}
_CFG = _cfg()
_BASE_DIR = Path(__file__).resolve().parent
_LITE_DIR = _CFG.get("litemonitor_dir", "")
# 可移植：配置为空时自动检测包内 LiteMonitor 目录；相对路径基于程序目录解析。
if not _LITE_DIR:
    _auto = _BASE_DIR / "LiteMonitor_v1.3.6-win-x64" / "LiteMonitor_v1.3.6-win-x64"
    if (_auto / "HardwareHistory.json").exists():
        _LITE_DIR = str(_auto)
elif not Path(_LITE_DIR).is_absolute():
    _LITE_DIR = str(_BASE_DIR / _LITE_DIR)
HISTORY = str(Path(_LITE_DIR) / "HardwareHistory.json") if _LITE_DIR else ""
TRAFFIC = str(Path(_LITE_DIR) / "TrafficHistory.json") if _LITE_DIR else ""


def lite_latest():
    # 默认占位：字段结构与成功路径一致，确保 LiteMonitor 缺失/未就绪时
    # 前端读取 .avg 不会抛异常导致整页数据不刷新。
    _zero = {"avg": 0, "min": 0, "max": 0}
    result = {
        "available": False,
        "time": None,
        "cpu_temp": dict(_zero),
        "cpu_load": dict(_zero),
        "mem_load": dict(_zero),
        "disk_temp": dict(_zero),
        "gpu_temp": dict(_zero),
        "gpu_load": dict(_zero),
    }
    try:
        with open(HISTORY, encoding="utf-8") as f:
            points = json.load(f).get("Points", [])
        if not points:
            return result
        last = points[-1]
        values = last.get("Values", {})

        def agg(key):
            v = values.get(key)
            if not v:
                # 无传感器/未启用该项时返回零占位，保持字段结构不变，
                # 避免前端读取 .avg 抛异常导致整页数据不刷新。
                return {"avg": 0, "min": 0, "max": 0}
            return {
                "avg": round(v.get("Avg", 0), 1),
                "min": round(v.get("Min", 0), 1),
                "max": round(v.get("Max", 0), 1),
            }

        result = {
            "available": True,
            "time": last.get("Time"),
            "cpu_temp": agg("CPU.Temp"),
            "cpu_load": agg("CPU.Load"),
            "mem_load": agg("MEM.Load"),
            "disk_temp": agg("DISK.Temp"),
            "gpu_temp": agg("GPU.Temp"),
            "gpu_load": agg("GPU.Load"),
        }
    except Exception as exc:
        result["error"] = str(exc)
    return result


class MemoryStatusEx(ctypes.Structure):
    _fields_ = [
        ("dwLength", wintypes.DWORD),
        ("dwMemoryLoad", wintypes.DWORD),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


_MEM_SPEED = None


def _mem_speed_smbios():
    """纯 ctypes 读 SMBIOS Type 17 内存频率，无子进程，服务/后台会话稳定可用。"""
    kernel32 = ctypes.windll.kernel32
    RSMB = 0x52534D42  # 'RSMB' raw SMBIOS table
    kernel32.GetSystemFirmwareTable.argtypes = [wintypes.UINT, wintypes.UINT,
                                                wintypes.LPVOID, wintypes.UINT]
    kernel32.GetSystemFirmwareTable.restype = wintypes.UINT
    size = kernel32.GetSystemFirmwareTable(RSMB, 0, None, 0)
    if not size or size > 4 * 1024 * 1024:
        return None
    buf = ctypes.create_string_buffer(size)
    got = kernel32.GetSystemFirmwareTable(RSMB, 0, buf, size)
    if not got:
        return None
    data = buf.raw[:got]
    off = 8  # 4-byte signature + 4-byte checksum/length header
    while off + 4 <= len(data):
        rtype = data[off]
        rlen = data[off + 1]
        if rtype == 127 or rlen < 4:  # end-of-table / malformed
            break
        rec = data[off:off + rlen]
        if rtype == 17:  # Memory Device
            try:
                dimm_size = int.from_bytes(rec[0x0C:0x0E], "little")
            except Exception:
                dimm_size = 0
            # 只取已安装内存条（size 有效且非 0xFFFF「未安装」）
            if dimm_size and dimm_size != 0xFFFF:
                speed = int.from_bytes(rec[0x15:0x17], "little")
                cfg = int.from_bytes(rec[0x1C:0x1E], "little") if len(rec) >= 0x1E else 0
                v = speed or cfg
                if 100 <= v <= 20000:
                    return v
        # 跳过格式化区域后的字符串集（以 \0\0 结束）
        p = off + rlen
        while p + 1 < len(data) and not (data[p] == 0 and data[p + 1] == 0):
            p += 1
        off = p + 2
    return None


def _memory_speed_mhz():
    """读取内存频率(MHz)。首选纯 ctypes/SMBIOS（无子进程、后台会话稳定）；
    PowerShell 仅作兜底。失败不永久固化 None，下次调用会重试。"""
    global _MEM_SPEED
    if _MEM_SPEED is not None:
        return _MEM_SPEED
    v = None
    try:
        v = _mem_speed_smbios()
    except Exception:
        v = None
    if v is None:
        try:
            ps = "$m=Get-CimInstance Win32_PhysicalMemory|Select-Object -First 1; if($m){$m.Speed}else{0}"
            r = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps],
                               capture_output=True, text=True, timeout=15,
                               encoding="utf-8", errors="replace",
                               creationflags=subprocess.CREATE_NO_WINDOW)
            v = int(float(r.stdout.strip().splitlines()[0]))
        except Exception:
            v = None
    _MEM_SPEED = v if (v is not None and 100 <= v <= 20000) else None
    return _MEM_SPEED


def memory():
    try:
        status = MemoryStatusEx()
        status.dwLength = ctypes.sizeof(MemoryStatusEx)
        ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
        gb = 1024 ** 3
        return {
            "load_pct": status.dwMemoryLoad,
            "total_gb": round(status.ullTotalPhys / gb, 1),
            "avail_gb": round(status.ullAvailPhys / gb, 1),
            "used_gb": round((status.ullTotalPhys - status.ullAvailPhys) / gb, 1),
            "speed_mhz": _memory_speed_mhz(),
        }
    except Exception as exc:
        return {"error": str(exc)}


def disk_space():
    out = []
    try:
        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
        for i in range(26):
            if not bitmask & (1 << i):
                continue
            letter = chr(ord("A") + i)
            root = u"%s:\\" % letter
            drive_type = ctypes.windll.kernel32.GetDriveTypeW(root)
            if drive_type != 3:  # DRIVE_FIXED
                continue
            free = ctypes.c_ulonglong()
            total = ctypes.c_ulonglong()
            total_free = ctypes.c_ulonglong()
            ok = ctypes.windll.kernel32.GetDiskFreeSpaceExW(
                root, ctypes.byref(free), ctypes.byref(total), ctypes.byref(total_free)
            )
            if not ok or not total.value:
                continue
            gb = 1024 ** 3
            out.append({
                "drive": letter + ":",
                "total_gb": round(total.value / gb, 1),
                "free_gb": round(free.value / gb, 1),
                "used_pct": round((total.value - free.value) / total.value * 100, 1),
            })
    except Exception as exc:
        return {"error": str(exc), "drives": out}
    return {"drives": out}


def perf_counter(paths):
    """用 typeperf 取一次计数器读数，返回 {path: value}。"""
    out = {}
    try:
        cmd = ["typeperf"] + ["\\" + p for p in paths] + ["-sc", "1"]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=15,
                           encoding="utf-8", errors="replace",
                           creationflags=subprocess.CREATE_NO_WINDOW)
        lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
        if len(lines) >= 2:
            import csv
            header = next(csv.reader([lines[0]]))
            values = next(csv.reader([lines[1]]))
            for h, v in zip(header[1:], values[1:]):
                try:
                    out[h] = float(v)
                except ValueError:
                    pass
    except Exception:
        pass
    return out


_COUNTERS = None
_COUNTERS_TS = 0.0


def all_counters():
    """一次 typeperf 取齐动态计数器；5 秒短缓存，常驻服务每轮会真正重取。"""
    global _COUNTERS, _COUNTERS_TS
    import time
    now = time.time()
    if _COUNTERS is None or now - _COUNTERS_TS > 5:
        c = perf_counter([
            r"GPU Engine(*)\Utilization Percentage",
            r"Network Interface(*)\Bytes Received/sec",
            r"Network Interface(*)\Bytes Sent/sec",
        ])
        if c:
            _COUNTERS = c
            _COUNTERS_TS = now
    return _COUNTERS or {}


_CPUPERF = None
_CPUPERF_TS = 0.0


def cpu_perf_ratio():
    """真实 CPU 频率比例，单独取避免被 GPU 的大量实例挤掉。"""
    global _CPUPERF, _CPUPERF_TS
    import time
    now = time.time()
    if _CPUPERF is None or now - _CPUPERF_TS > 5:
        c = perf_counter([r"Processor Information(_Total)\% Processor Performance"])
        vals = list(c.values())
        if vals:
            _CPUPERF = vals[0]
            _CPUPERF_TS = now
    return _CPUPERF


def gpu_utilization():
    """GPU 引擎利用率：按引擎类型取各 pid 最大值之和。"""
    raw = all_counters()
    # 多进程下简单求和会超 100%，改为按引擎类型取各 pid 最大值之和
    by_engine = {}
    for path, value in raw.items():
        if "engtype_" not in path:
            continue
        eng = path.split("engtype_")[-1].split(")")[0]
        by_engine[eng] = max(by_engine.get(eng, 0), value)
    util = sum(by_engine.values())
    return round(min(util, 100), 1)


_SYSINFO = None
_SYSINFO_TS = 0.0


def system_info():
    """一次 PowerShell 调用同时取 CPU 规格与网卡累计流量（重启归零）。
    5 秒短缓存，常驻服务每轮会真正重取。"""
    global _SYSINFO, _SYSINFO_TS
    import time
    now = time.time()
    if _SYSINFO is not None and now - _SYSINFO_TS <= 5:
        return _SYSINFO
    cpu = {"cores": None, "threads": None, "freq_ghz": None, "base_ghz": None}
    up = down = None
    try:
        ps = (
            "$cpu = Get-CimInstance Win32_Processor | Select-Object -First 1; "
            "$net = @(Get-NetAdapterStatistics | Where-Object { "
            "$_.ReceivedBytes -gt 0 -or $_.SentBytes -gt 0 }); "
            "[pscustomobject]@{ "
            "c=$cpu.NumberOfCores; t=$cpu.NumberOfLogicalProcessors; "
            "b=$cpu.MaxClockSpeed; "
            "up=($net | Measure-Object -Property SentBytes -Sum).Sum; "
            "down=($net | Measure-Object -Property ReceivedBytes -Sum).Sum "
            "} | ConvertTo-Json -Compress"
        )
        r = subprocess.run(["powershell.exe", "-NoProfile", "-Command", ps],
                           capture_output=True, text=True, timeout=15,
                           creationflags=subprocess.CREATE_NO_WINDOW)
        d = json.loads(r.stdout)
        if isinstance(d, list):
            d = d[0] if d else {}
        cpu["cores"] = d.get("c")
        cpu["threads"] = d.get("t")
        cpu["freq_ghz"] = round((d.get("f") or 0) / 1000, 2)
        cpu["base_ghz"] = round((d.get("b") or 0) / 1000, 2)
        gb = 1024 ** 3
        if d.get("up") is not None:
            up = round(d["up"] / gb, 2)
        if d.get("down") is not None:
            down = round(d["down"] / gb, 2)
    except Exception:
        pass
    perf = cpu_perf_ratio()
    if perf is not None and cpu["base_ghz"]:
        cpu["freq_ghz"] = round(cpu["base_ghz"] * perf / 100, 2)
    # 兜底：typeperf 首轮失败导致无实时频率时，沿用上次成功值，再退到基准频率。
    # 避免服务冷启动时偶发显示 0GHz。
    if not cpu.get("freq_ghz"):
        prev_freq = None
        if _SYSINFO and _SYSINFO[0]:
            prev_freq = _SYSINFO[0].get("freq_ghz")
        cpu["freq_ghz"] = prev_freq or cpu.get("base_ghz") or 0.0
    if cpu["cores"] is not None or up is not None:
        _SYSINFO = (cpu, up, down)
        _SYSINFO_TS = now
    return _SYSINFO or (cpu, up, down)


def boot_traffic_gb():
    _, up, down = system_info()
    return up, down


def cpu_info():
    cpu, _, _ = system_info()
    return cpu


_MACHINE = None


def _short_gpu(names):
    """从显卡列表里挑出真实显卡并精简：优先独显，过滤虚拟/软件适配器。"""
    bad = ("virtual", "gameviewer", "basic render", "microsoft", "remote", "mirror")
    cands = [n for n in names if n and not any(b in n.lower() for b in bad)]
    if not cands:
        cands = [n for n in names if n]
    if not cands:
        return None
    dedicated = [n for n in cands if any(k in n.lower() for k in
                 ("nvidia", "geforce", "rtx", "gtx", "radeon", "amd", "arc"))]
    pick = dedicated[0] if dedicated else cands[0]
    import re
    m = re.search(r"(RTX\s?\d{3,4}\w*|GTX\s?\d{3,4}\w*|GeForce\s?[\w ]+?\d{3,4}\w*|"
                  r"Radeon\s?[\w ]+?\d{3,4}\w*|UHD\s?Graphics\s?\d+|Arc\s?A\d+|"
                  r"Iris\s?\w+)", pick, re.I)
    if m:
        s = m.group(0)
        s = re.sub(r"GeForce\s*", "", s)
        return re.sub(r"\s+", " ", s).strip()
    return pick[:28]


def _short_ssd(models):
    """从磁盘列表挑出 SSD/NVMe 并精简为 品牌+型号+容量。"""
    import re
    cands = [m for m in models if m and any(k in m.lower() for k in
             ("nvme", "ssd", "sn740", "970", "980", "990", "wd_", "samsung", "kingston"))]
    if not cands:
        cands = models
    if not cands:
        return None
    mdl = cands[0]
    m = re.search(r"(SN\d{3,4}|9[0789]\d\s?\w*|MX\d{3}|870\s?\w*|860\s?\w*|A200|GW\d{4}|WD_BLACK)", mdl, re.I)
    cap = re.search(r"(\d{2,4})\s?GB", mdl, re.I)
    brand = "WD " if "wd" in mdl.lower() else ("Samsung " if "samsung" in mdl.lower() else "")
    name = re.sub(r"\s+", " ", m.group(0)).strip() if m else mdl.replace("SCSI Disk Device", "").strip()[:18].strip()
    gb = (cap.group(1) + "G") if cap else ""
    return (brand + name + (" " + gb if gb else "")).strip()


def _reg_values(root, path, value_name=None):
    """只读注册表：返回指定键下所有子键的某值，或全部值名。"""
    import winreg
    out = []
    try:
        k = winreg.OpenKey(root, path)
    except OSError:
        return out
    i = 0
    while True:
        try:
            sub = winreg.EnumKey(k, i)
        except OSError:
            break
        i += 1
        try:
            sk = winreg.OpenKey(k, sub)
            if value_name:
                try:
                    out.append(winreg.QueryValueEx(sk, value_name)[0])
                except OSError:
                    pass
            else:
                j = 0
                while True:
                    try:
                        inst = winreg.EnumKey(sk, j)
                    except OSError:
                        break
                    j += 1
                    try:
                        isk = winreg.OpenKey(sk, inst)
                        try:
                            out.append(winreg.QueryValueEx(isk, "FriendlyName")[0])
                        except OSError:
                            pass
                    except OSError:
                        pass
        except OSError:
            pass
    return out


def machine_profile():
    """动态读取当前主机真实硬件配置（CPU/显卡/SSD/内存/主机名）。
    纯注册表 + ctypes 读取，不依赖子进程，服务(pythonw)环境可靠。
    硬件不变故进程内缓存一次；换机器部署自动显示该机器配置。"""
    import re
    import socket
    import winreg
    global _MACHINE
    if _MACHINE is not None:
        return _MACHINE
    info = {"cpu": None, "gpu": None, "ssd": None, "memory_gb": None, "host": None}
    try:
        # CPU
        try:
            k = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                               r"HARDWARE\DESCRIPTION\System\CentralProcessor\0")
            cpu = winreg.QueryValueEx(k, "ProcessorNameString")[0]
            mcpu = re.search(r"(i[3579]-?\d{4,5}[A-Z]{0,2}|Ryzen\s?\d\s?\d{4}[A-Z]*|"
                             r"Ultra\s?\d+|Core\s?(?:i[3579])[^,]+)", cpu, re.I)
            info["cpu"] = (mcpu.group(0).strip() if mcpu
                           else cpu.replace("(R)", "").replace("(TM)", "").strip()[:24]) or None
        except OSError:
            pass
        # GPU：显卡类 GUID，读 DriverDesc
        gpus = _reg_values(winreg.HKEY_LOCAL_MACHINE,
                           r"SYSTEM\CurrentControlSet\Control\Class"
                           r"\{4d36e968-e325-11ce-bfc1-08002be10318}", "DriverDesc")
        info["gpu"] = _short_gpu(gpus)
        # SSD：SCSI 枚举的 FriendlyName
        disks = _reg_values(winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Enum\SCSI")
        info["ssd"] = _short_ssd(disks)
        # 内存总量：GlobalMemoryStatusEx
        try:
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                            ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            st = MEMORYSTATUSEX()
            st.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st))
            info["memory_gb"] = round(st.ullTotalPhys / 1024 ** 3)
        except Exception:
            pass
        # 主机名
        try:
            info["host"] = socket.gethostname()
        except Exception:
            pass
    except Exception:
        pass
    _MACHINE = info
    return info


def uptime_hours():
    """开机以来时长（小时），GetTickCount64 重启归零。"""
    try:
        ms = ctypes.windll.kernel32.GetTickCount64()
        return round(ms / 3600000, 1)
    except Exception:
        return None


def network():
    """网络实时上下行速率 + 当日/开机累计流量 + 开机时长。"""
    result = {"up_bps": 0, "down_bps": 0, "today_up_gb": None, "today_down_gb": None}
    raw = all_counters()
    for path, value in raw.items():
        low = path.lower()
        if "received" in low:
            result["down_bps"] += value
        elif "sent" in low:
            result["up_bps"] += value
    result["down_bps"] = round(result["down_bps"])
    result["up_bps"] = round(result["up_bps"])
    try:
        with open(TRAFFIC, encoding="utf-8") as f:
            history = json.load(f).get("History", {})
        if history:
            today = max(history.keys())
            d = history[today]
            result["today"] = today
            result["today_up_gb"] = round(d.get("Upload", 0) / 1024 ** 3, 2)
            result["today_down_gb"] = round(d.get("Download", 0) / 1024 ** 3, 2)
            all_up = sum(v.get("Upload", 0) for v in history.values())
            all_down = sum(v.get("Download", 0) for v in history.values())
            result["total_up_gb"] = round(all_up / 1024 ** 3, 2)
            result["total_down_gb"] = round(all_down / 1024 ** 3, 2)
            result["days"] = len(history)
    except Exception:
        pass
    boot_up, boot_down = boot_traffic_gb()
    result["boot_up_gb"] = boot_up
    result["boot_down_gb"] = boot_down
    result["uptime_h"] = uptime_hours()
    return result


class PROCESSENTRY32W(ctypes.Structure):
    """Windows Toolhelp32 进程快照条目。"""
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_void_p),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def process_names():
    """纯 ctypes 枚举进程名：不启动 tasklist，pythonw 服务不会闪黑框。"""
    names = set()
    try:
        k32 = ctypes.windll.kernel32
        k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
        k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        k32.Process32FirstW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        k32.Process32FirstW.restype = wintypes.BOOL
        k32.Process32NextW.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESSENTRY32W)]
        k32.Process32NextW.restype = wintypes.BOOL
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        snap = k32.CreateToolhelp32Snapshot(0x00000002, 0)  # TH32CS_SNAPPROCESS
        if not snap or snap == wintypes.HANDLE(-1).value:
            return names
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(entry)
            ok = k32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                name = entry.szExeFile
                if name:
                    names.add(str(name).lower())
                ok = k32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            k32.CloseHandle(snap)
    except Exception:
        pass
    return names


def running_apps():
    """检测常用第三方软件是否在运行。返回 [{key,name,running}, ...]。"""
    targets = [
        ("wb", "WorkBuddy", ["workbuddy-app.exe", "workbuddy.exe"]),
        ("rd", "RustDesk", ["rustdesk.exe"]),
        ("lm", "LiteMonitor", ["litemonitor.exe"]),
        ("deepseek", "DeepSeek", ["deepseek"]),
        ("marvis", "Marvis", ["marvis.exe"]),
    ]
    names = process_names()
    return [
        {
            "key": key,
            "name": name,
            "running": any(any(p in n for n in names) for p in pats),
        }
        for key, name, pats in targets
    ]


# 米家智能插座（可选，只读）。在 config.json 里填 plug 才会启用。
# 安全红线：只允许 get_properties，严禁任何 set 控制指令（可能断掉供电设备）。
PLUG_CFG = _CFG.get("plug", {})


def plug_power():
    """从米家插座读实时功率与插座温度（只读）。未配置或失败则降级 unavailable。"""
    if not PLUG_CFG.get("ip") or not PLUG_CFG.get("token"):
        return {"available": False, "reason": "未配置 plug"}
    try:
        import warnings
        warnings.filterwarnings("ignore")
        from miio import Device
        dev = Device(PLUG_CFG["ip"], PLUG_CFG["token"])
        # 只读属性：开关 / 实时功率(W) / 插座温度(℃)
        raw = dev.send("get_properties", [
            {"siid": 2, "piid": 1}, {"siid": 11, "piid": 2}, {"siid": 12, "piid": 2},
        ])
        p = temp = on = None
        for i in raw:
            if i.get("code") != 0:
                continue
            if i.get("siid") == 2 and i.get("piid") == 1:
                on = i.get("value")
            if i.get("siid") == 11 and i.get("piid") == 2:
                p = i.get("value")
            if i.get("siid") == 12 and i.get("piid") == 2:
                temp = i.get("value")
        return {
            "available": True,
            "source": PLUG_CFG.get("name", "米家智能插座"),
            "power_w": round(p, 1) if isinstance(p, (int, float)) else None,
            "socket_temp_c": temp,
            "on": on,
        }
    except Exception as e:
        return {"available": False, "reason": "插座读取失败: %s" % type(e).__name__}


def collect():
    """采集所有硬件状态并返回 dict；命令行和服务共用。"""
    return {
        "apps": running_apps(),
        "machine": machine_profile(),
        "cpu": cpu_info(),
        "litemonitor": lite_latest(),
        "memory": memory(),
        "disk_space": disk_space(),
        "gpu": {"util_pct": gpu_utilization(), "temp": None},
        "network": network(),
        "power": plug_power(),
    }


def main():
    data = collect()
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    # --out FILE：写到文件供无窗口服务读取（pythonw 没有 stdout）；
    # 不指定则照常打印，供命令行查询使用。
    if len(sys.argv) >= 3 and sys.argv[1] == "--out":
        with open(sys.argv[2], "w", encoding="utf-8") as f:
            f.write(payload)
    else:
        print(payload)


if __name__ == "__main__":
    main()
