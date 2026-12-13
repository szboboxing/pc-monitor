# PC Monitor · Docker 版部署说明

## 〇、先搞清楚：这个包和 Windows 单机版（V2.3）是什么关系

很多人第一眼会疑惑「你这个包里是不是把 Python 一起打进去了」。**没有。** 两个包完全不同：

| | Windows 单机版 **V2.3** | **Docker 版**（本包） |
| --- | --- | --- |
| 包大小 | 约 88 MB | 约 45 KB |
| Python 从哪来 | 包内自带 `runtime\python.exe`（Windows 版，便携免安装） | **包内没有 Python**；`Dockerfile` 里一句 `FROM python:3.13-slim`，构建镜像时自动拉 Linux 版 Python 装进容器 |
| 包里到底有什么 | python.exe、.NET、LiteMonitor、驱动、页面、源码 | 只有 `.py` 源码文本 + Dockerfile + compose + 页面 + 配置 + 本说明 |
| 适合装在哪 | Windows 10/11、Windows Server 2019/2022/2025 | **Linux（NAS、服务器）**，其次 Windows Server 容器 |
| 要不要自己装 Python | 不要（自带） | 不要（镜像自带 Linux Python） |
| 页面 | 同一套 | **同一套，逐字节相同** |
| 温度 | LiteMonitor + PawnIO 驱动，最准 | 读 Linux 传感器（hwmon/thermal），有就显示 |

**关键结论**：包里的 `.py` 是纯文本源码，任何平台都能读；但 Windows 的 `python.exe` 是 `.exe`，Linux 上跑不了。所以 Docker 版**故意不带 Python**，让容器镜像自己提供 Linux Python。这正是 Docker 的意义——目标机只要有 Docker，不需要预装 Python、不需要管版本。

> 一句话：**V2.3 装 Windows 电脑；Docker 版装 NAS / Linux 服务器。别混用。**

---

## 一、架构

一套页面（`pc-monitor.html`），两套采集层，同一套 HTTP 接口：

| 平台 | 采集模块 | 数据来源 | 温度 |
| --- | --- | --- | --- |
| **Linux 宿主（NAS/服务器，推荐）** | `query_linux.py` | 挂载宿主 `/proc`、`/sys` | 读 `hwmon`（coretemp/k10temp），退 `thermal_zone` |
| Windows Server 容器 | `query.py` | 容器内 Windows API | 需挂 LiteMonitor 历史；一般显示 `--` |

服务端 `pc-monitor-server.py` 会**自动按平台选择**采集模块，接口字段与 Windows 单机版完全一致，页面无需改动。

---

## 二、飞牛 fnOS（fnos）部署 · 实操步骤

飞牛底层是 Debian，Docker 支持完整，是最省事的部署目标。以下按飞牛的实际界面写。

### 2.1 前置检查

1. 飞牛「应用中心」里确认 **Docker** 已安装并启动。
2. 打开飞牛 **终端**（或系统设置里开启 SSH 后用电脑连）执行：

```bash
docker --version
docker compose version      # 看是否有 compose 插件
```

- 如果 `docker compose`（中间空格）报「不是命令」，改用 `docker-compose`（带横杠），本文后面命令同理替换。

### 2.2 放置文件

推荐路径：**`/vol1/1000/docker/pc-monitor`**（`1000` 是你的用户 ID，飞牛存储池一般在 `/vol1` 下）。

两种方式任选：

- **图形界面**：飞牛「文件管理」进入 `/vol1/1000/docker/`，新建文件夹 `pc-monitor`，把解压后的 10 个文件全部上传进去。
- **电脑传**：在电脑上解压后，用 WinSCP / 资源管理器映射盘把 `pc-monitor-docker` 里的文件拷进去。

最终目录里应当直接看到这些文件（不要多一层嵌套目录）：

```
Dockerfile.linux
docker-compose.linux.yml
Dockerfile.windows
docker-compose.windows.yml
pc-monitor-server.py
query_linux.py
query.py
pc-monitor.html
config.json
部署说明-Docker.md      ← 本文件
```

### 2.3 国内镜像加速（飞牛上最容易卡住的一步）

飞牛在国内，直连 Docker Hub 经常拉不动 `python:3.13-slim`。三选一：

**方案 A（推荐，本包已内置）**：构建时直接指定国内镜像地址

```bash
cd /vol1/1000/docker/pc-monitor
BASE_IMAGE=docker.m.daocloud.io/library/python:3.13-slim \
APT_MIRROR=mirrors.aliyun.com \
docker compose -f docker-compose.linux.yml up -d --build
```

也可以编辑 `docker-compose.linux.yml`，把 `BASE_IMAGE` 那行的注释换过来，之后每次 `up` 都生效。

**方案 B**：在飞牛 Docker 的「设置 → 镜像仓库/Registry 镜像」里添加加速地址（如 `https://docker.m.daocloud.io`），再正常构建。

**方案 C**：先手动拉镜像再构建

```bash
docker pull docker.m.daocloud.io/library/python:3.13-slim
docker tag docker.m.daocloud.io/library/python:3.13-slim python:3.13-slim
docker compose -f docker-compose.linux.yml up -d --build
```

> `APT_MIRROR` 只影响容器内 `apt-get` 装 `dmidecode` 的速度；不填也能构建，只是慢或偶发超时。

### 2.4 构建并启动

```bash
cd /vol1/1000/docker/pc-monitor
docker compose -f docker-compose.linux.yml up -d --build
```

首次构建约 1–3 分钟（取决于网速）。完成后确认：

```bash
docker ps
# 应看到 pc-monitor  Up ...  0.0.0.0:8765->8765/tcp
```

### 2.5 验证（三条命令，全过即部署成功）

```bash
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8765/          # 期望 200
curl -s http://127.0.0.1:8765/api/status | head -c 400                    # 期望有 machine/cpu/memory 等
curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8765/api/history?hours=24
```

再在电脑/手机浏览器打开 **`http://飞牛IP:8765`**（例如 `http://192.168.1.50:8765`）。手机可「添加到主屏幕」当 App。

### 2.6 数据持久化

历史与流量数据落在宿主机 `./data/`（即 `/vol1/1000/docker/pc-monitor/data/`）：
- `data/history.json` 温度曲线历史
- `data/traffic.json` 流量累计

容器重建、升级都不会丢。备份这个目录即可。

### 2.7 常用命令

```bash
docker compose -f docker-compose.linux.yml logs -f     # 看日志
docker compose -f docker-compose.linux.yml restart     # 重启
docker compose -f docker-compose.linux.yml down        # 停止并移除容器（data 目录保留）
docker compose -f docker-compose.linux.yml up -d --build  # 改代码后重建
```

---

## 三、其他 Linux（群晖 / Ubuntu / Debian 服务器）

步骤与飞牛完全一致，只是路径换成各自习惯的位置（群晖如 `/volume1/docker/pc-monitor`）。前置只需 `docker` + `docker compose`。

---

## 四、字段在 Linux 上分别怎么取（对照表）

| 页面字段 | Linux 取法 | 取不到的典型原因 |
| --- | --- | --- |
| CPU 型号 | `/proc/cpuinfo` 的 `model name`（ARM 退 `Hardware`） | — |
| CPU 核心 / 线程 | `/proc/cpuinfo` 的 `physical id`+`core id`，兜底 `/sys/.../topology`，再兜底 `cpu cores` | 极老内核字段缺失 → 核心数按线程数显示 |
| CPU 主频 | `/sys/.../cpufreq/scaling_cur_freq`，退 `cpu MHz` | 部分 ARM 无 cpufreq，显示标称频率 |
| CPU 使用率 | `/proc/stat` 两次差分（真实利用率） | 服务刚启动第一次为 `--`，30 秒后有值 |
| 内存容量 | `/proc/meminfo` `MemTotal` | — |
| 内存频率 | 直读 `/sys/firmware/dmi/tables/DMI`（SMBIOS Type 17），dmidecode 兜底 | **焊接内存/LPDDR/ARM 板通常没有 SMBIOS 记录 → 显示 `--`，属正常** |
| 磁盘容量 | `os.statvfs` 遍历真实挂载点 | — |
| 磁盘温度 | `hwmon` 里 `nvme`/`drivetemp` 的 `temp*_input` | 机械盘/老 SSD 无传感器 → `--` |
| CPU 温度 | 优先 `hwmon`（coretemp/k10temp/zenpower，取 Package/Tctl），退 `thermal_zone` | 虚拟机/部分 ARM 无传感器 → `--` |
| 网络速率/流量 | `/proc/net/dev` 差分 | — |
| 开机时长 | `/proc/uptime` | — |
| 软件运行状态 | `/proc/*/comm` 匹配进程名（WorkBuddy/RustDesk 等） | 名字不匹配则显示未运行，可按需改 `query_linux.py` 的 `targets` |
| 米家插座功耗 | 可选，`config.json` 填 `plug` + `pip install python-miio` | 未配置则显示未配置 |

---

## 五、常见问题排查

| 现象 | 原因 | 处理 |
| --- | --- | --- |
| `pull access denied` / 拉取超时 | Docker Hub 被墙 | 用 2.3 的方案 A/B/C 换国内镜像 |
| `apt-get` 卡住或失败 | 容器内访问 Debian 源慢 | 构建时加 `APT_MIRROR=mirrors.aliyun.com` |
| `docker compose` 不存在 | 飞牛只装了 docker 未装 compose 插件 | 改用 `docker-compose`，或用飞牛 Docker 图形界面导入 compose |
| 页面能打开但数据全是 `--` | `/proc`、`/sys` 没挂载，或没 `privileged` | 确认用 `docker-compose.linux.yml`（已含挂载与 `privileged: true`） |
| 温度一直 `--` | NAS 无对应传感器，或被虚拟机屏蔽 | 终端执行 `ls /sys/class/hwmon/*/name` 看有没有 coretemp/k10temp |
| 内存频率 `--` | 板载/焊接内存无 SMBIOS Type 17 记录 | 属硬件限制，非程序问题；其余字段不受影响 |
| 端口被占用 | 8765 已有其他服务 | 改 compose 的 `ports` 与 `environment: PORT`，两处要一致 |
| 容器起来了但访问不了 | 飞牛防火墙 | 放行 TCP 8765 |

---

## 六、Windows Server 容器部署（次选，配置较麻烦）

### 1. 镜像版本必须与宿主内核一致

编辑 `Dockerfile.windows` 的 `FROM` 标签：

| 宿主系统 | 基础镜像 |
| --- | --- |
| Windows Server 2025 | `mcr.microsoft.com/windows/servercore:ltsc2025` |
| Windows Server 2022 | `mcr.microsoft.com/windows/servercore:ltsc2022` |
| Windows Server 2019 | `mcr.microsoft.com/windows/servercore:ltsc2019` |

版本不匹配会报 `no matching manifest / exec: ... not supported`。

### 2. 启动

```powershell
cd D:\pc-monitor\docker
docker compose -f docker-compose.windows.yml up -d --build
```

### 3. 说明与限制

- 普通 Windows 容器（process 隔离）读的是**容器视角**的系统信息，CPU/内存共享宿主内核，温度通常显示 `--`。
- 若必须读取**宿主机完整硬件**，请使用 **Host Process 容器**（Windows Server 2022+/Win11），它以宿主身份运行、能访问宿主 WMI，但需 credential spec / HostProcess 清单，配置复杂。
- **结论：Windows 上要监控硬件，直接用单机版 V2.3，别绕容器。**

---

## 七、接口（两套完全一致）

- `GET /` 监控页面
- `GET /api/status` 当前状态 JSON（9 个顶层字段，与 Windows 版一致）
- `GET /api/history?hours=24` 温度曲线数据

## 八、端口

默认 8765，可通过环境变量 `PORT` 修改（compose 里加 `environment: PORT=xxxx`，并同步改 `ports` 映射）。

## 九、安全

- 米家插座代码**只有 `get_properties` 读属性，没有任何开关指令**，不会误关给设备供电的插座。
- `privileged` / `pid: host` 仅在 Linux 版为读宿主硬件所需；若不放心可去掉（温度、内存频率会降级为 `--`，CPU/内存/磁盘/网络仍正常）。
