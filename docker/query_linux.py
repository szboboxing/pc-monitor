"""Linux 宿主硬件状态采集（供 Docker 容器挂载 /proc /sys 使用）。

设计目标：输出与 Windows 版 query.py 完全一致的 JSON 结构，使 pc-monitor.html 页面
与 pc-monitor-server.py 无需任何改动即可共用。全部基于 Python 标准库读 /proc /sys。

- CPU 型号/核心/线程/频率：/proc/cpuinfo、/sys/devices/system/cpu
- 内存容量：/proc/meminfo；频率：直读 /sys/firmware/dmi/tables/DMI（SMBIOS Type 17），dmidecode 兜底
- 磁盘空间：os.statvfs
- 网络速率：/proc/net/dev 差分；累计/当日/开机流量：进程内缓存 + 可选落盘
- 温度：优先 /sys/class/hwmon（coretemp/k10temp，NAS 常见），再退 /sys/class/thermal
- CPU 使用率：/proc/stat 两次差分
- 开机时长：/proc/uptime
- 软件运行状态：/proc/*/comm 匹配进程名
- GPU：优先 nvidia-smi（可选），否则 None
- 米家插座功耗：保留可选只读（需 python-miio，未配置显示未配置）
"""
import json
import os
import socket
import subprocess
import time
from pathlib import Path

BASE = Path(__file__).resolve().parent
DATA_DIR = BASE / "data"
try:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
except Exception:
    pass
CONFIG = BASE / "config.json"
TRAFFIC_STORE = DATA_DIR / "traffic.json"

try:
    CFG = json.loads(CONFIG.read_text(encoding="utf-8")) if CONFIG.exists() else {}
except Exception:
    CFG = {}


def _read(path, default=""):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except Exception:
        return default


# ---------------- machine profile ----------------
def machine_profile():
    cpu_model = None
    try:
        for line in _read("/proc/cpuinfo").splitlines():
            if line.startswith("model name"):
                cpu_model = line.split(":", 1)[1].strip()
                break
            if line.startswith("Hardware") and not cpu_model:
                cpu_model = line.split(":", 1)[1].strip()
    except Exception:
        pass
    # 内存容量：/proc/meminfo MemTotal(kB)
    mem_gb = None
    try:
        kb = int(_read("/proc/meminfo").split("MemTotal:")[1].split()[0])
        mem_gb = round(kb / 1024 / 1024)
    except Exception:
        pass
    # 主磁盘型号：优先识别根盘（/ 的 sysfs 块设备 model）
    ssd = None
    try:
        models = set()
        for p in Path("/sys/class/block").glob("*"):
            model_file = p / "device" / "model"
            if model_file.exists():
                m = _read(str(model_file)).strip()
                if m and not p.name.startswith("loop") and not p.name.startswith("ram"):
                    models.add(m)
        if models:
            ssd = sorted(models)[0]
    except Exception:
        pass
    # GPU 型号：nvidia-smi 可选
    gpu = None
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=name", "--format=csv,noheader"],
                           capture_output=True, text=True, timeout=5)
        if r.returncode == 0 and r.stdout.strip():
            gpu = r.stdout.strip().splitlines()[0]
    except Exception:
        pass
    return {
        "cpu": cpu_model,
        "gpu": gpu,
        "ssd": ssd,
        "memory_gb": mem_gb,
        "host": socket.gethostname(),
    }


# ---------------- CPU ----------------
def cpu_info():
    cores = threads = None
    base_mhz = None
    try:
        info = _read("/proc/cpuinfo")
        physical = set()
        processors = 0
        cpu_cores_field = None
        cur_id = None
        cur_core = None
        for line in info.splitlines():
            if line.startswith("processor"):
                processors += 1
            elif line.startswith("physical id"):
                cur_id = line.split(":", 1)[1].strip()
            elif line.startswith("core id"):
                cur_core = line.split(":", 1)[1].strip()
                if cur_id is not None:
                    physical.add((cur_id, cur_core))
            elif line.startswith("cpu cores") and cpu_cores_field is None:
                t = line.split(":", 1)[1].strip()
                if t.isdigit():
                    cpu_cores_field = int(t)
            elif line.startswith("cpu MHz") and base_mhz is None:
                try:
                    base_mhz = float(line.split(":", 1)[1].strip())
                except Exception:
                    pass
        threads = processors or None
        cores = len(physical) if physical else None
        # 兜底 1：/sys 拓扑（ARM NAS / 部分内核 /proc 字段不全时更可靠）
        if cores is None or cores == 0:
            topo = set()
            try:
                for c in Path("/sys/devices/system/cpu").glob("cpu[0-9]*"):
                    cid = _read(str(c / "topology/core_id")).strip()
                    pid = _read(str(c / "topology/physical_package_id")).strip()
                    if cid.isdigit() and pid.isdigit():
                        topo.add((pid, cid))
            except Exception:
                pass
            if topo:
                cores = len(topo)
        # 兜底 2：/proc/cpuinfo 的 "cpu cores" × 插槽数
        if cores is None or cores == 0:
            if cpu_cores_field:
                sockets = len({p for p, _ in physical}) if physical else 1
                cores = cpu_cores_field * max(sockets, 1)
            else:
                cores = processors or None
    except Exception:
        pass
    # 实时主频：优先 /sys 当前频率，再退到 /proc/cpuinfo
    freq = base_mhz
    try:
        cur = _read("/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq").strip()
        if cur:
            freq = int(cur) / 1000
    except Exception:
        pass
    return {
        "cores": cores,
        "threads": threads,
        "freq_ghz": round(freq / 1000, 2) if freq else None,
        "base_ghz": round(base_mhz / 1000, 2) if base_mhz else None,
    }


# ---------------- memory ----------------
def _smbios_mem_speed():
    """直接解析内核暴露的 SMBIOS 原始表 /sys/firmware/dmi/tables/DMI 取内存频率。
    免 dmidecode、免子进程；容器 privileged 且挂载 /sys 时可读。失败返回 None。"""
    try:
        raw = Path("/sys/firmware/dmi/tables/DMI").read_bytes()
    except Exception:
        return None
    try:
        i, n = 0, len(raw)
        found = []
        while i + 4 <= n:
            stype, slen = raw[i], raw[i + 1]
            if slen < 4 or i + slen > n:
                break
            # 跳过字符串区（到连续两个 0）
            j = i + slen
            while j + 1 < n and not (raw[j] == 0 and raw[j + 1] == 0):
                j += 1
            nxt = j + 2
            if stype == 17 and slen >= 0x0E:      # Type 17: Memory Device
                size = raw[i + 0x0C] | (raw[i + 0x0D] << 8)
                if size not in (0, 0xFFFF):        # 0=空槽, 0xFFFF=未知
                    v = None
                    if slen >= 0x22:               # Configured Memory Speed（实际运行频率）
                        cs = raw[i + 0x20] | (raw[i + 0x21] << 8)
                        if 100 <= cs <= 20000:
                            v = cs
                    if v is None and slen >= 0x17:  # Speed（标称频率）
                        sp = raw[i + 0x15] | (raw[i + 0x16] << 8)
                        if 100 <= sp <= 20000:
                            v = sp
                    if v:
                        found.append(v)
            i = nxt
        return max(found) if found else None
    except Exception:
        return None


def _mem_speed_mhz():
    """内存频率：优先直读 SMBIOS 表，其次 dmidecode 兜底，都没有则 None。"""
    v = _smbios_mem_speed()
    if v:
        return v
    try:
        r = subprocess.run(["dmidecode", "-t", "memory"], capture_output=True,
                           text=True, timeout=8)
        if r.returncode == 0:
            cand = []
            for line in r.stdout.splitlines():
                if "Speed:" in line:
                    t = line.split(":", 1)[1].strip().split()
                    if t and t[0].isdigit() and 100 <= int(t[0]) <= 20000:
                        cand.append(int(t[0]))
            if cand:
                return max(cand)
    except Exception:
        pass
    return None


def memory():
    try:
        d = {}
        for line in _read("/proc/meminfo").splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                d[k.strip()] = v.strip()
        kb = lambda k: int(d.get(k, "0").split()[0]) if d.get(k) else 0
        total, avail = kb("MemTotal"), kb("MemAvailable")
        used = total - avail
        g = 1024 * 1024
        return {
            "load_pct": round(used / total * 100) if total else 0,
            "total_gb": round(total / g, 1),
            "avail_gb": round(avail / g, 1),
            "used_gb": round(used / g, 1),
            "speed_mhz": _mem_speed_mhz(),
        }
    except Exception as e:
        return {"error": str(e)}


# ---------------- disk space ----------------
def disk_space():
    drives = []
    try:
        for m in _mount_points():
            try:
                st = os.statvfs(m)
                total = st.f_blocks * st.f_frsize
                free = st.f_bavail * st.f_frsize
                if total <= 0:
                    continue
                drives.append({
                    "drive": m,
                    "total_gb": round(total / 1024 ** 3, 1),
                    "free_gb": round(free / 1024 ** 3, 1),
                    "used_pct": round((total - free) / total * 100, 1),
                })
            except Exception:
                continue
    except Exception:
        pass
    if drives:
        drives.sort(key=lambda x: x["total_gb"], reverse=True)
        drives = drives[:6]
    return {"drives": drives}


def _mount_points():
    """取真实挂载点（排除伪文件系统、cgroup、容器 overlay 的只读层）。"""
    out = []
    try:
        seen = set()
        for line in _read("/proc/mounts").splitlines():
            parts = line.split()
            if len(parts) < 3:
                continue
            dev, mp, fstype = parts[0], parts[1], parts[2]
            if fstype in ("proc", "sysfs", "devtmpfs", "tmpfs", "devpts", "cgroup",
                          "cgroup2", "mqueue", "securityfs", "debugfs", "tracefs",
                          "none", "overlay"):
                continue
            if mp in seen or mp.startswith("/proc") or mp.startswith("/sys"):
                continue
            seen.add(mp)
            out.append(mp)
    except Exception:
        out = ["/"]
    return out or ["/"]


# ---------------- temperature ----------------
def _hwmon_celsius():
    """从 /sys/class/hwmon 读 CPU 温度（coretemp / k10temp / zenpower 等）。
    飞牛等 NAS 常无 thermal_zone，温度只在 hwmon 里，因此优先这里。"""
    best = None
    try:
        for h in Path("/sys/class/hwmon").glob("hwmon*"):
            name = _read(str(h / "name")).strip().lower()
            # 只要 CPU 相关的 hwmon 驱动
            if not any(k in name for k in ("coretemp", "k10temp", "zenpower",
                                           "cpu_thermal", "soc_thermal", "acpitz")):
                continue
            for f in sorted(h.glob("temp*_input")):
                t = _read(str(f)).strip()
                if not t:
                    continue
                try:
                    c = int(t) / 1000
                except Exception:
                    continue
                if c <= 0 or c > 150:
                    continue
                # Package / Tctl / Tdie 这类封装温度更贴近整颗 CPU
                lab = (_read(str(f).replace("_input", "_label")) or name).lower()
                w = 2 if ("package" in lab or "tctl" in lab or "tdie" in lab
                          or "physical" in lab) else 1
                if best is None or (w, c) > best:
                    best = (w, c)
    except Exception:
        pass
    return max(best[1], 0) if best else None


def _thermal_celsius():
    """温度：优先 hwmon（NAS 常见），再遍历 thermal_zone（PC / 部分机型）。"""
    hw = _hwmon_celsius()
    if hw:
        return round(hw, 1)
    vals = []
    try:
        for z in Path("/sys/class/thermal").glob("thermal_zone*"):
            t = _read(str(z / "temp")).strip()
            typ = _read(str(z / "type")).strip().lower()
            if not t:
                continue
            try:
                c = int(t) / 1000
            except Exception:
                continue
            if c <= 0 or c > 150:
                continue
            # 倾向 cpu/package，其次 soc；其余也纳入
            weight = 2 if ("cpu" in typ or "package" in typ or "x86" in typ) else 1
            vals.append((weight, c))
    except Exception:
        pass
    if not vals:
        return None
    cpu_vals = [c for w, c in vals if w == 2]
    return round(max(cpu_vals) if cpu_vals else max(c for _, c in vals), 1)


def _disk_celsius():
    """磁盘温度：NVMe / SATA 温度通常挂在 block 设备的 hwmon 下。"""
    best = None
    try:
        for h in Path("/sys/class/hwmon").glob("hwmon*"):
            name = _read(str(h / "name")).strip().lower()
            if not any(k in name for k in ("nvme", "drivetemp", "sata")):
                continue
            for f in sorted(h.glob("temp*_input")):
                t = _read(str(f)).strip()
                if not t:
                    continue
                try:
                    c = int(t) / 1000
                except Exception:
                    continue
                if 0 < c <= 120 and (best is None or c > best):
                    best = c
        if best is None:
            for d in Path("/sys/class/block").glob("*"):
                if not (d.name.startswith("nvme") or d.name.startswith("sd")):
                    continue
                for f in d.glob("device/hwmon*/temp1_input"):
                    t = _read(str(f)).strip()
                    if not t:
                        continue
                    try:
                        c = int(t) / 1000
                    except Exception:
                        continue
                    if 0 < c <= 120 and (best is None or c > best):
                        best = c
    except Exception:
        pass
    return round(best, 1) if best else None


_CPU_PREV = None


def _cpu_load_pct():
    """按 /proc/stat 两次差分算真实 CPU 使用率（0-100）。首次无基线返回 None。"""
    global _CPU_PREV
    try:
        line = _read("/proc/stat").splitlines()[0]
        vals = [int(x) for x in line.split()[1:]]
        idle = vals[3] + (vals[4] if len(vals) > 4 else 0)  # idle + iowait
        total = sum(vals)
        prev = _CPU_PREV
        _CPU_PREV = (total, idle)
        if prev is None:
            return None
        dt = total - prev[0]
        di = idle - prev[1]
        if dt <= 0:
            return None
        pct = (1 - di / dt) * 100
        return round(min(100.0, max(0.0, pct)), 1)
    except Exception:
        return None


def lite_latest():
    """伪装成 Windows 版 litemonitor 结构；温度来自 /sys，负载来自 CPU/mem。"""
    temp = _thermal_celsius()
    dt = _disk_celsius()
    cpu_load = _cpu_load_pct()
    mem_load = memory().get("load_pct")
    base = {"avg": 0, "min": 0, "max": 0}
    def wrap(v):
        return {"avg": v, "min": v, "max": v} if v is not None else dict(base)
    return {
        "available": True,
        "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
        "cpu_temp": wrap(temp),
        "cpu_load": wrap(cpu_load),
        "mem_load": wrap(mem_load),
        "disk_temp": wrap(dt),
        "gpu_temp": dict(base),
        "gpu_load": dict(base),
    }


# ---------------- GPU ----------------
def gpu_utilization():
    try:
        r = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                           capture_output=True, text=True, timeout=5)
        if r.returncode == 0 and r.stdout.strip():
            return round(float(r.stdout.strip().splitlines()[0]))
    except Exception:
        pass
    return None


# ---------------- running apps ----------------
def running_apps():
    targets = [
        ("wb", "WorkBuddy", ("workbuddy",)),
        ("rd", "RustDesk", ("rustdesk",)),
        ("lm", "LiteMonitor", ("litemonitor",)),
        ("deepseek", "DeepSeek", ("deepseek",)),
        ("marvis", "Marvis", ("marvis",)),
    ]
    names = set()
    try:
        for p in Path("/proc").iterdir():
            if not p.name.isdigit():
                continue
            names.add(_read(str(p / "comm")).strip().lower())
    except Exception:
        pass
    return [{"key": k, "name": n, "running": any(t in x for x in names)}
            for k, n, t in targets]


# ---------------- network ----------------
def _net_bytes():
    up = down = 0
    try:
        for line in _read("/proc/net/dev").splitlines()[2:]:
            if ":" not in line:
                continue
            name, vals = line.split(":", 1)
            name = name.strip()
            if name == "lo" or name.startswith("veth") or name.startswith("docker"):
                continue
            f = vals.split()
            down += int(f[0]); up += int(f[8])
    except Exception:
        pass
    return up, down


_NET_PREV = None
_NET_TS = 0.0


def network():
    global _NET_PREV, _NET_TS
    up, down = _net_bytes()
    now = time.time()
    up_bps = down_bps = 0
    if _NET_PREV is not None and now - _NET_TS > 0:
        dt = now - _NET_TS
        up_bps = max(0, round((up - _NET_PREV[0]) / dt))
        down_bps = max(0, round((down - _NET_PREV[1]) / dt))
    _NET_PREV, _NET_TS = (up, down), now

    uptime_h = 0.0
    try:
        uptime_h = round(float(_read("/proc/uptime").split()[0]) / 3600, 1)
    except Exception:
        pass

    # 累计/当日/开机流量：落盘缓存，重启容器后累计仍可延续
    state = _load_traffic()
    today = time.strftime("%Y-%m-%d")
    if state.get("date") != today:
        state.update({"date": today, "today_up": 0, "today_down": 0})
    if state.get("boot_base") is None:
        state["boot_base"] = {"up": up, "down": down}
    delta_up = max(0, up - state["boot_base"]["up"])
    delta_down = max(0, down - state["boot_base"]["down"])
    prev = state.get("prev_bytes")
    if prev is not None:
        state["today_up"] += max(0, up - prev[0])
        state["today_down"] += max(0, down - prev[1])
    state["prev_bytes"] = [up, down]
    _save_traffic(state)

    g = 1024 ** 3
    return {
        "up_bps": up_bps,
        "down_bps": down_bps,
        "today_up_gb": round(state.get("today_up", 0) / g, 2),
        "today_down_gb": round(state.get("today_down", 0) / g, 2),
        "today": today,
        "total_up_gb": round(state.get("total_up", 0) / g + up / g, 2),
        "total_down_gb": round(state.get("total_down", 0) / g + down / g, 2),
        "days": state.get("days", 1),
        "boot_up_gb": round(delta_up / g, 2),
        "boot_down_gb": round(delta_down / g, 2),
        "uptime_h": uptime_h,
    }


def _load_traffic():
    try:
        return json.loads(TRAFFIC_STORE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _save_traffic(state):
    try:
        TRAFFIC_STORE.write_text(json.dumps(state), encoding="utf-8")
    except Exception:
        pass


# ---------------- power (米家插座，只读，可选) ----------------
def plug_power():
    plug = CFG.get("plug") or {}
    if not plug.get("ip") or not plug.get("token"):
        return {"available": False, "reason": "未配置 plug"}
    try:
        from miio import Plug  # 可选依赖
        dev = Plug(plug["ip"], plug["token"])
        props = dev.send("get_properties", [
            {"siid": 2, "piid": 1}, {"siid": 4, "piid": 1}, {"siid": 12, "piid": 2},
        ])
        p = on = temp = None
        for i in props or []:
            if i.get("siid") == 2 and i.get("piid") == 1:
                p = i.get("value")
            if i.get("siid") == 4 and i.get("piid") == 1:
                on = i.get("value")
            if i.get("siid") == 12 and i.get("piid") == 2:
                temp = i.get("value")
        return {
            "available": True,
            "source": plug.get("name", "米家智能插座"),
            "power_w": round(p, 1) if isinstance(p, (int, float)) else None,
            "socket_temp_c": temp,
            "on": on,
        }
    except Exception as e:
        return {"available": False, "reason": "插座读取失败: %s" % type(e).__name__}


def collect():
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


if __name__ == "__main__":
    print(json.dumps(collect(), ensure_ascii=False, indent=2))
