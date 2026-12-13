"""局域网硬件监控服务 + 48 小时温度采样存储。

启动：python pc-monitor-server.py
手机访问：http://电脑局域网IP:8765  （需和电脑连同一个 WiFi）

后台线程每 60 秒采样一次 CPU/SSD 温度写入 history.json，
滚动保留最近 48 小时；启动时用 LiteMonitor 历史回填。
"""
import json
import os
import socket
import subprocess
import sys
import threading
import time
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

BASE = Path(__file__).resolve().parent
HTML = BASE / "pc-monitor.html"
# 直接在进程内 import query.py 采集，不开子进程：
# - 带控制台的 python.exe 子进程每 30 秒弹一次黑框；
# - 任何隐藏窗口手段（CREATE_NO_WINDOW / SW_HIDE）都会让孙进程 typeperf 以 exit 5 失败；
# - 从服务会话启动的子进程还会被会话隔离偶发 rc=5。
# 进程内调用没有以上任何问题，采集结果直接进内存。
sys.path.insert(0, str(BASE))
import query as hwquery
LITE = Path(hwquery.HISTORY) if hwquery.HISTORY else None
STORE = BASE / "history.json"
PORT = 8765
KEEP_HOURS = 48
SAMPLE_INTERVAL = 60
_lock = threading.Lock()
_status_lock = threading.Lock()
_status_cache = {}
_status_stamp = ""
STATUS_INTERVAL = 30  # 后台预取周期；页面 60 秒刷新，因此感知不到采集耗时
STATUS_LOG = BASE / "server-status.log"


def log(msg):
    """pythonw 没有 stdout，诊断信息写文件；print 在后台线程抛异常会打挂线程。"""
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
    if not LITE:
        return []
    if not LITE:
        return []
    try:
        with open(LITE, encoding="utf-8") as f:
            return json.load(f).get("Points", [])
    except Exception:
        return []


def extract_pair(pt):
    v = pt.get("Values", {})
    cpu = (v.get("CPU.Temp") or {}).get("Avg")
    ssd = (v.get("DISK.Temp") or {}).get("Avg")
    if cpu is None or ssd is None:
        return None
    return {"t": pt.get("Time"), "cpu": round(cpu, 1), "ssd": round(ssd, 1)}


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
    """合并现有存储与 LiteMonitor 历史，回填最近 48 小时。"""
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
        STORE.write_text(json.dumps({"samples": samples}, ensure_ascii=False),
                         encoding="utf-8")
    log(f"[history] bootstrapped {len(samples)} samples")


def sample_once():
    # 合并 LiteMonitor 的全部新点，而非只取 points[-1]：
    # 只取最后一个点会漏掉两次采样间落盘的中间点，导致曲线稀疏/断裂。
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
        STORE.write_text(json.dumps({"samples": samples}, ensure_ascii=False),
                         encoding="utf-8")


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
        # 按时间分桶（不是按点数），空桶不放样本，保留关机造成的数据空档。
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
    """进程内直接采集，无子进程、无窗口、无 stdout 依赖。"""
    try:
        return hwquery.collect()
    except Exception as e:
        log("[status] collect failed: %r" % (e,))
        return None


def refresh_status():
    """后台刷新缓存，HTTP 请求只读缓存，不再等待 6 秒的采集进程。"""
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
            self._send(200, "text/html; charset=utf-8", HTML.read_bytes())
        elif path == "/api/status":
            # 只读后台预取缓存，请求在毫秒级返回；缓存未建立时才同步兜底一次。
            with _status_lock:
                data = dict(_status_cache)
                stamp = _status_stamp
            if not data:
                refresh_status()
                with _status_lock:
                    data = dict(_status_cache)
                    stamp = _status_stamp
            if not data:
                self._send(500, "application/json; charset=utf-8",
                           b'{"error":"query failed"}')
                return
            data["stamp"] = stamp or datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            self._send(200, "application/json; charset=utf-8",
                       json.dumps(data, ensure_ascii=False).encode("utf-8"),
                       no_cache=True)
        elif path == "/api/history":
            try:
                hours = int(self.path.split("hours=", 1)[1].split("&")[0]) \
                        if "hours=" in self.path else 6
            except ValueError:
                hours = 6
            hours = min(max(hours, 1), 48)
            self._send(200, "application/json; charset=utf-8",
                       json.dumps({"hours": hours, "points": get_history(hours)},
                                  ensure_ascii=False).encode("utf-8"),
                       no_cache=True)
        elif path == "/manifest.json":
            self._send(200, "application/manifest+json; charset=utf-8",
                       (BASE / "manifest.json").read_bytes())
        elif path in ("/icon-192.png", "/icon-512.png"):
            self._send(200, "image/png", (BASE / path.lstrip("/")).read_bytes())
        elif path == "/favicon.ico":
            self._send(204, "image/x-icon", b"")
        else:
            self._send(404, "text/plain; charset=utf-8", "Not Found".encode())

    def _send(self, code, ctype, data, no_cache=False):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        if no_cache:
            self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


def port_in_use(port):
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    s.settimeout(1)
    try:
        return s.connect_ex(("127.0.0.1", port)) == 0
    finally:
        s.close()


if __name__ == "__main__":
    # 防止开机自启与手动启动重复占用端口
    if port_in_use(PORT):
        log(f"Port {PORT} already in use, exiting.")
        sys.exit(0)
    bootstrap()
    threading.Thread(target=sample_loop, daemon=True).start()
    # 先同步取一次，保证页面首屏不落空；之后交给后台线程每 30 秒刷新。
    refresh_status()
    threading.Thread(target=status_loop, daemon=True).start()
    log(f"Serving on http://0.0.0.0:{PORT}")
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
