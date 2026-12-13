"""局域网硬件监控服务 + 温度采样存储（跨平台版：Windows / Linux 容器共用）。

与 Windows 单机版 pc-monitor-server.py 的区别仅在于：
- 按运行平台自动选择采集模块：Windows -> query.py，Linux -> query_linux.py
- 温度采样：Windows 读 LiteMonitor 历史文件；Linux 直接读 lite_latest()（/sys/class/thermal）
其余接口(/, /api/status, /api/history)、字段、页面完全不变。
"""
import json
import os
import socket
import sys
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = Path(__file__).resolve().parent
HTML = BASE / "pc-monitor.html"
sys.path.insert(0, str(BASE))

IS_LINUX = sys.platform.startswith("linux")
if IS_LINUX:
    import query_linux as hwquery
else:
    import query as hwquery

LITE = None  # 跨平台版不依赖 LiteMonitor 历史文件
DATA_DIR = BASE / "data"
try:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
except Exception:
    pass
STORE = DATA_DIR / "history.json"
PORT = int(os.environ.get("PORT", "8765"))
KEEP_HOURS = 48
SAMPLE_INTERVAL = 60
_lock = threading.Lock()
_status_lock = threading.Lock()
_status_cache = {}
_status_stamp = ""
STATUS_INTERVAL = 30
STATUS_LOG = BASE / "server-status.log"


def log(msg):
    line = "[%s] %s\n" % (datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    try:
        STATUS_LOG.parent.mkdir(parents=True, exist_ok=True)
        with open(STATUS_LOG, "a", encoding="utf-8") as f:
            f.write(line)
    except Exception:
        pass


def _parse(t):
    return datetime.fromisoformat(t)


def read_lite_points():
    """Linux 下直接从采集层读当前温度，包成单点；Windows 容器下读 LiteMonitor 文件。"""
    if IS_LINUX:
        try:
            snap = hwquery.lite_latest()
            cpu = (snap.get("cpu_temp") or {}).get("avg")
            ssd = (snap.get("disk_temp") or {}).get("avg") or 0
            if cpu is None:
                return []
            return [{"Time": snap.get("time") or datetime.now().isoformat(timespec="seconds"),
                     "Values": {"CPU.Temp": {"Avg": cpu}, "DISK.Temp": {"Avg": ssd}}}]
        except Exception:
            return []
    # Windows 容器：沿用文件方式（若挂载了 LiteMonitor 历史）
    lite = getattr(hwquery, "HISTORY", None)
    if not lite:
        return []
    try:
        with open(lite, encoding="utf-8") as f:
            return json.load(f).get("Points", [])
    except Exception:
        return []


def extract_pair(pt):
    v = pt.get("Values", {})
    cpu = (v.get("CPU.Temp") or {}).get("Avg")
    ssd = (v.get("DISK.Temp") or {}).get("Avg")
    if cpu is None:
        return None
    return {"t": pt.get("Time"), "cpu": round(cpu, 1), "ssd": round(ssd or 0, 1)}


def _prune(samples, cutoff):
    kept = []
    for s in samples:
        try:
            if _parse(s["t"]) >= cutoff:
                kept.append(s)
        except Exception:
            pass
    return kept


def bootstrap():
    cutoff = datetime.now() - timedelta(hours=KEEP_HOURS)
    merged = {}
    try:
        data = json.loads(STORE.read_text(encoding="utf-8"))
        for s in data.get("samples", []):
            if _parse(s["t"]) >= cutoff:
                merged[s["t"]] = s
    except Exception:
        pass
    for pt in read_lite_points():
        try:
            if _parse(pt["Time"]) < cutoff:
                continue
        except Exception:
            continue
        pair = extract_pair(pt)
        if pair:
            merged[pair["t"]] = pair
    samples = [merged[k] for k in sorted(merged)]
    with _lock:
        STORE.write_text(json.dumps({"samples": samples}, ensure_ascii=False), encoding="utf-8")
    log(f"[history] bootstrapped {len(samples)} samples")


def sample_once():
    points = read_lite_points()
    if not points:
        return
    with _lock:
        try:
            data = json.loads(STORE.read_text(encoding="utf-8"))
        except Exception:
            data = {"samples": []}
        samples = data.get("samples", [])
        seen = {s["t"] for s in samples}
        added = 0
        for pt in points:
            pair = extract_pair(pt)
            if pair and pair["t"] not in seen:
                samples.append(pair)
                seen.add(pair["t"])
                added += 1
        if not added:
            return
        samples.sort(key=lambda s: s["t"])
        cutoff = datetime.now() - timedelta(hours=KEEP_HOURS)
        samples = _prune(samples, cutoff)
        STORE.write_text(json.dumps({"samples": samples}, ensure_ascii=False), encoding="utf-8")


def sample_loop():
    while True:
        try:
            sample_once()
        except Exception as e:
            log("[history] sample error: %r" % (e,))
        time.sleep(SAMPLE_INTERVAL)


def get_history(hours):
    cutoff = datetime.now() - timedelta(hours=hours)
    with _lock:
        try:
            data = json.loads(STORE.read_text(encoding="utf-8"))
        except Exception:
            return []
        samples = data.get("samples", [])
    out = _prune(samples, cutoff)
    maxp = 180
    if len(out) > maxp:
        bucket_min = hours * 60 / maxp
        buckets = {}
        for s in out:
            try:
                key = int(_parse(s["t"]).timestamp() // (bucket_min * 60))
            except Exception:
                continue
            buckets.setdefault(key, []).append(s)
        out = []
        for key in sorted(buckets):
            chunk = buckets[key]
            out.append({
                "t": chunk[-1]["t"],
                "cpu": round(sum(x["cpu"] for x in chunk) / len(chunk), 1),
                "ssd": round(sum(x["ssd"] for x in chunk) / len(chunk), 1),
            })
    return out


def query_status():
    try:
        return hwquery.collect()
    except Exception as e:
        log("[status] collect failed: %r" % (e,))
        return None


def refresh_status():
    global _status_stamp
    data = query_status()
    if not data:
        return
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    with _status_lock:
        _status_cache.clear()
        _status_cache.update(data)
        _status_stamp = stamp
    log("[status] refreshed " + stamp)


def status_loop():
    while True:
        try:
            refresh_status()
        except Exception as e:
            log("[status] refresh error: %r" % (e,))
        time.sleep(STATUS_INTERVAL)


class Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        path = self.path.split("?")[0]
        if path in ("/", "/index.html", "/pc-monitor.html"):
            try:
                body = HTML.read_bytes()
                self._send(200, "text/html; charset=utf-8", body)
            except Exception:
                self._send(404, "text/plain", b"not found")
        elif path == "/api/status":
            with _status_lock:
                body = json.dumps(_status_cache, ensure_ascii=False).encode("utf-8")
            self._send(200, "application/json; charset=utf-8", body)
        elif path == "/api/history":
            try:
                hours = int(self.path.split("hours=", 1)[1].split("&")[0])
            except Exception:
                hours = 24
            body = json.dumps({"points": get_history(hours)}, ensure_ascii=False).encode("utf-8")
            self._send(200, "application/json; charset=utf-8", body)
        else:
            self._send(404, "text/plain", b"not found")

    def _send(self, code, ctype, body):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        try:
            self.wfile.write(body)
        except Exception:
            pass

    def log_message(self, fmt, *args):
        pass


def port_in_use(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(1)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


def main():
    global PORT
    if len(sys.argv) >= 3 and sys.argv[1] == "--port":
        try:
            PORT = int(sys.argv[2])
        except ValueError:
            pass
    if port_in_use(PORT):
        log(f"Port {PORT} already in use, exiting.")
        return
    bootstrap()
    refresh_status()
    threading.Thread(target=status_loop, daemon=True).start()
    threading.Thread(target=sample_loop, daemon=True).start()
    log(f"Serving on http://0.0.0.0:{PORT} (platform={'linux' if IS_LINUX else 'windows'})")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


if __name__ == "__main__":
    main()
