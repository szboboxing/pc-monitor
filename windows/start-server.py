"""以脱离当前会话的方式常驻启动监控服务。用法：python start-server.py"""
import sys
from pathlib import Path
import subprocess

BASE = Path(__file__).resolve().parent
SRV = BASE / "pc-monitor-server.py"

# 优先用同 python 的 pythonw（无窗口）；找不到就用当前解释器
py = Path(sys.executable)
candidate = py.with_name("pythonw.exe") if py.name.lower().startswith("python") and py.suffix.lower() == ".exe" else py
PY = str(candidate if candidate.exists() else py)

DETACHED_PROCESS = 0x00000008
CREATE_NEW_PROCESS_GROUP = 0x00000200
CREATE_BREAKAWAY_FROM_JOB = 0x01000000
flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP | CREATE_BREAKAWAY_FROM_JOB
try:
    p = subprocess.Popen([PY, str(SRV)], creationflags=flags,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True)
    print("started monitor server pid", p.pid)
except OSError:
    p = subprocess.Popen([PY, str(SRV)],
                         creationflags=DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                         stderr=subprocess.DEVNULL, close_fds=True)
    print("started monitor server pid", p.pid)
