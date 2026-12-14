# PC Monitor · 主机硬件状态监控页

一个**单文件前端 + 一个 HTTP 服务**的轻量主机监控页：浏览器（含手机）打开就能看 CPU、内存、磁盘、网络、温度曲线、软件运行状态，可选接入米家插座读到整机功耗。

自带两套采集层，**页面与接口完全一致**：

| 形态 | 适用 | 采集实现 | 温度 |
| --- | --- | --- | --- |
| **Windows 单机版** | Windows 10/11、Server 2019/2022/2025 | `query.py`（注册表 / WMI / SMBIOS / ctypes，纯标准库） | LiteMonitor 历史文件 |
| **Docker 版** | Linux NAS（飞牛 fnOS、群晖）、Linux 服务器 | `query_linux.py`（`/proc`、`/sys`） | `/sys/class/hwmon`、`thermal_zone` |

界面无外部依赖（图标 base64 内嵌），支持 PWA「添加到主屏幕」，手机可当 App 用。

---

## 特性

- **零第三方依赖**：两套采集层都只用 Python 标准库，不需要装 pip 包（米家功耗为可选项）。
- **动态硬件识别**：CPU 型号 / 核心 / 线程 / 主频、内存容量与频率、磁盘型号与温度、GPU 型号，换机器自动显示真实配置。
- **温度曲线**：服务端每 60 秒采样写入 `history.json`，滚动保留 48 小时，页面自动重绘（状态缓存为 30 秒，故数字最迟半分钟内变化）。
- **流量统计**：实时上/下行速率、今日流量、开机以来流量、累计流量。
- **软件运行状态**：按进程名检测 WorkBuddy / RustDesk / LiteMonitor 等是否在跑。
- **可选米家插座功耗**：**只读**，见下方安全红线。
- **跨平台服务端**：同一个 `pc-monitor-server.py` 按平台自动选择采集模块。

---

## 快速开始

### A. Windows 单机版

1. 到 **Releases** 下载 `pc-monitor-V2.3.zip`（内置便携 Python 3.13 与 .NET 8，解压即用，目标机无需装 Python）。
2. 解压到任意目录，双击 `一键启动.bat`。
3. 浏览器打开 `http://127.0.0.1:8765`；手机同 WiFi 打开 `http://电脑IP:8765`。

> 想开机自启：双击 `安装开机自启+守护.bat`（每 5 分钟检查服务，掉了自动拉起）。
> 详细步骤见 [`docs/Windows-部署说明.md`](docs/Windows-部署说明.md)。

**从源码运行**（不带内置 runtime 时，本机需 Python 3.9+）：

```bat
python start-server.py
```

### B. Docker 版（Linux / NAS）

```bash
# 目录里放好 docker/ 下所有文件
cd /vol1/1000/docker/pc-monitor

# 国内网络拉不到 Docker Hub 时，用国内镜像构建
BASE_IMAGE=docker.m.daocloud.io/library/python:3.13-slim \
APT_MIRROR=mirrors.aliyun.com \
docker compose -f docker-compose.linux.yml up -d --build

# 验证
curl -s http://127.0.0.1:8765/api/status | head -c 300
```

浏览器打开 `http://NAS_IP:8765`。

> 飞牛 fnOS 的界面路径、镜像加速、常见报错处理，见 [`docs/Docker-部署说明.md`](docs/Docker-部署说明.md)。

---

## 目录结构

```
.
├── windows/                    Windows 单机版源码
│   ├── pc-monitor.html         前端页面（单文件，图标内嵌）
│   ├── query.py                采集层：注册表/WMI/SMBIOS/ctypes
│   ├── pc-monitor-server.py    HTTP 服务 + 60s 采样 + history.json
│   ├── start-server.py         脱离会话常驻启动
│   ├── guardian.py             守护：端口/进程掉了自动拉起
│   ├── config.example.json     配置模板（LiteMonitor 目录、米家插座）
│   ├── manifest.json / icon-*.png   PWA 图标
│   └── *.bat                   一键启动 / 自启 / 停止 / 自检 / 防火墙
├── docker/                      Docker 版
│   ├── Dockerfile.linux        Linux 镜像（python:3.13-slim，支持国内镜像源）
│   ├── docker-compose.linux.yml    挂载 /proc /sys，privileged
│   ├── Dockerfile.windows      Windows 容器（需匹配宿主内核版本）
│   ├── docker-compose.windows.yml
│   ├── query_linux.py          Linux 采集层：/proc /sys
│   ├── query.py                与 windows/query.py 相同（供 Windows 容器用）
│   ├── pc-monitor-server.py    跨平台自适应服务端
│   ├── pc-monitor.html         与 windows/pc-monitor.html 相同
│   └── config.json
└── docs/
    ├── Windows-部署说明.md
    ├── Docker-部署说明.md
    └── 开发交接.md              单文件完整交接文档（V2.3，17 章）
```

> `docker/query.py`、`docker/pc-monitor.html` 是 `windows/` 下同名文件的副本——因为 Docker 构建上下文必须自包含。两处如需修改，请同步。

---

## 接口

| 路径 | 说明 |
| --- | --- |
| `GET /` | 监控页面 |
| `GET /api/status` | 当前状态 JSON（9 个顶层字段：`machine` `cpu` `memory` `disk_space` `gpu` `network` `litemonitor` `apps` `power`） |
| `GET /api/history?hours=24` | 温度曲线历史数据 |

默认端口 **8765**，可用环境变量 `PORT` 覆盖。

### `/api/status` 关键字段示例

```json
{
  "machine": {
    "host": "MY-PC",
    "cpu": "12th Gen Intel(R) Core(TM) i5-12500",
    "gpu": "Intel(R) UHD Graphics 770",
    "ssd": "WD PC SN740 SDDQNQD-512G-1201",
    "memory_gb": 16
  },
  "cpu": { "cores": 6, "threads": 12, "freq_ghz": 3.49, "base_ghz": 3.0 },
  "memory": { "load_pct": 42, "total_gb": 15.9, "used_gb": 6.7, "speed_mhz": 3200 },
  "litemonitor": {
    "cpu_temp": { "avg": 51.0, "min": 44.0, "max": 68.0 },
    "cpu_load": { "avg": 12.5, "min": 3.0, "max": 40.0 },
    "disk_temp": { "avg": 0, "min": 0, "max": 0 }
  }
}
```

---

## 安全红线

给设备供电的米家插座，**代码只读取状态，绝不下发开关指令**。

`query.py` / `query_linux.py` 的插座逻辑中只有一个 `dev.send("get_properties", ...)`，**不存在任何 `set_properties`**。修改代码时请务必保留这一点，否则可能误关供电插座、造成设备断电。

其余安全说明：

- Docker 版需要 `privileged: true` 与 `pid: host` 才能读宿主硬件；不放心可去掉，温度与内存频率会降级为 `--`，其余字段不受影响。
- 服务只监听局域网，未内置鉴权。**不要直接暴露到公网**；如需外网访问，请套反向代理并加认证。

---

## 开发文档

需要改代码、换机器接手、或交给别的 AI 工具继续开发，读 [`docs/开发交接.md`](docs/开发交接.md)。

它是单文件自包含的：30 个文件逐个职责、`/api/status` 9 个顶层字段完整契约、两套采集层（Windows / Linux）实现细节、服务端线程模型、已知问题清单（11 条，含图纸与代码不符处）、安全红线、修改指南。不需要再读其他文档。

---

## 已知限制

| 项 | 说明 |
| --- | --- |
| 内存频率（Linux） | 直读内核 SMBIOS 表；板载/焊接内存、ARM 板通常没有 Type 17 记录，会显示 `--`，属硬件限制 |
| 磁盘温度 | 机械盘、无传感器的老 SSD 显示 `--` |
| CPU 温度（Linux） | 虚拟机、部分 ARM 设备无传感器时显示 `--` |
| Windows 容器 | 普通 process 隔离容器只能看到容器视角信息，温度基本为 `--`；Windows 上建议直接用单机版 |
| Server Core | 无 GUI 环境，LiteMonitor 不可用，温度降级为 `--` |

---

## License

[MIT](LICENSE)
