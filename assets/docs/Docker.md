# Docker 部署教程

本教程介绍如何使用 Docker 部署 March7th Assistant（云崩铁模式）。

网易云游戏使用独立后端和 Compose 文件，请按 [网易云游戏部署说明](NeteaseCloud.md) 操作。下文的米游社扫码流程用于官方云游戏。

> **注意**：
> - Docker 部署仅支持**云游戏模式**，不支持本地游戏客户端。
> - 支持 **linux/amd64** 和 **linux/arm64**（如 Apple Silicon Mac、树莓派等） 架构

## 前置要求

- 已安装 [Docker](https://docs.docker.com/get-docker/) 和 [Docker Compose](https://docs.docker.com/compose/install/)（通常已包含在 Docker Desktop 中）
- **amd64/arm64 架构** 的 Linux 主机或虚拟机
- 可用内存 1G 以上

> **关于 `docker compose` 与 `docker-compose` 命令**：
> - 本文档使用 `docker compose`（带空格），这是 **Docker Compose V2** 的命令格式，作为 Docker CLI 的插件运行。
> - 如果执行时提示命令不存在，请尝试使用 `docker-compose`（带连字符），这是 **Docker Compose V1** 的独立命令格式。

## 方式一：使用预编译镜像（推荐）

预编译镜像托管在 [GitHub Container Registry](https://ghcr.io/moesnow/march7thassistant)，开箱即用。

### 1. 创建项目目录

```bash
mkdir march7thassistant && cd march7thassistant
```

### 2. 下载配置文件

```bash
mkdir -p userdata
curl -o userdata/config.yaml https://m7a.top/assets/config/config.example.yaml
```

### 3. 下载 docker-compose.yml

```bash
curl -o docker-compose.yml https://m7a.top/docker-compose.yml
```

下载后，编辑 `docker-compose.yml`，将 `build: .` 注释掉，取消 `image:` 行的注释：

```yaml
services:
  march7thassistant:
    container_name: m7a
    # build: .
    image: ghcr.io/moesnow/march7thassistant:latest
    # image: ghcr.nju.edu.cn/moesnow/march7thassistant:latest
    # ...
```

> **中国大陆用户**：如果从 GitHub Container Registry 下载镜像速度较慢，可以使用南京大学镜像源。

Docker 使用云游戏的单账号登录。容器的循环执行时间由下文的环境变量设置；Windows 主桌面的多账号开关和图形界面的定时计划不会触发容器任务。

### 4. 首次启动（登录云游戏账号）

```bash
docker compose up -d
```

首次运行时，程序会自动切换到**二维码登录**模式。

二维码图片会保存在 `./userdata/logs/qrcode_login.png`，使用手机 **米游社 APP** 扫描完成登录。

查看日志也可以获取二维码内容：

```bash
docker compose logs -f
```

日志中会显示二维码内容（网址），也可以使用在线工具（如 [草料二维码](https://cli.im/)）将网址生成二维码后扫码登录。

### 5. 查看日志

```bash
docker compose logs -f
```

## 方式二：手动构建镜像

如果需要自定义或使用最新代码，可以手动构建镜像。

### 1. 克隆仓库

```bash
git clone https://github.com/moesnow/March7thAssistant.git
cd March7thAssistant
```

### 2. 创建配置文件

```bash
mkdir -p userdata
cp assets/config/config.example.yaml userdata/config.yaml
```

### 3. 构建镜像

```bash
docker compose build
```

> **注意**：构建过程会自动下载 OCR 模型和浏览器，可能需要几分钟。
>
> **中国大陆用户**：如果下载缓慢，可以编辑 `Dockerfile`，取消国内镜像源相关行的注释来加速：
> - 取消 apt 源镜像注释：`sed -i 's/deb.debian.org/mirrors.cloud.tencent.com/g' ...`
> - 取消 pip 镜像注释：`-i https://mirrors.cloud.tencent.com/pypi/simple/`
> - 启用浏览器镜像下载：将 `ENV MARCH7TH_BROWSER_DOWNLOAD_USE_MIRROR=false` 改为 `true`

### 4. 启动并登录

启动和登录流程与方式一相同，参见 [首次启动](#4-首次启动登录云游戏账号)。

## 默认任务执行行为

Docker 部署时已预配置为**自动循环运行模式**，无需手动操作：

- **每天凌晨 4:00** 自动执行完整运行
- 任务完成后**自动循环等待**下一个执行时间
- 容器会持续运行，不会自动退出

循环运行由 `after_finish: Loop` 启用，按 `scheduled_time` 指定的时间等待下一轮（默认 `4:00`）。
`--no-run-immediately` 会先等待下一次指定时间再运行。旧体力循环配置会自动转为定时模式，保留已有的定时时间；正常清体力和体力计划不受影响。

如需修改可通过编辑配置文件或环境变量进行调整（见下方环境变量配置）。

## 启动非完整运行任务

默认情况下，镜像会使用 Dockerfile 中的默认命令：

```bash
python main.py
```

这等价于启动 **完整运行**。如果你想只执行某个子任务，可以在 `docker-compose.yml` 的服务配置里增加 `command`，覆盖 Dockerfile 内的默认命令。

例如，只运行一次 **每日实训**：

```yaml
services:
  march7thassistant:
    container_name: m7a
    build: .
    volumes:
      - ./userdata:/m7a/userdata
    environment:
      - MARCH7TH_LOG_LEVEL=DEBUG
    command: ["python", "main.py", "daily"]
    network_mode: "bridge"
    shm_size: 1g
    restart: "no"
```

常见示例：

- `command: ["python", "main.py", "daily"]`：仅执行每日实训
- `command: ["python", "main.py", "power"]`：仅执行清体力
- `command: ["python", "main.py", "currencywars"]`：仅执行货币战争
- `command: ["python", "main.py", "divergent"]`：仅执行差分宇宙
- `command: ["python", "main.py", "notify"]`：测试消息推送

> **注意**：
> - 如果只是临时执行一次子任务，建议同时将 `restart: unless-stopped` 改为 `restart: "no"`，否则任务执行完后容器会被自动拉起并再次执行。
> - 任务名称与桌面版命令行一致；如果想查看完整列表，可以临时改成 `command: ["python", "main.py", "-l"]` 后再执行一次 `docker compose up`。
> - 想恢复默认的完整运行模式时，删除 `command` 配置即可。

## 环境变量配置

Docker 部署支持通过环境变量覆盖配置文件中的设置，环境变量优先级高于配置文件。

| 环境变量 | 说明 | 默认值 |
|---------|------|-------|
| `MARCH7TH_CLOUD_GAME_ENABLE` | 启用云游戏模式 | `true` |
| `MARCH7TH_BROWSER_HEADLESS_ENABLE` | 启用无头浏览器模式 | `true` |
| `MARCH7TH_BROWSER_HEADLESS_RESTART_ON_NOT_LOGGED_IN` | 未登录时是否重启浏览器 | `false` |
| `MARCH7TH_BROWSER_DOWNLOAD_USE_MIRROR` | 使用镜像下载浏览器 | `false` |
| `MARCH7TH_AFTER_FINISH` | 任务完成后操作 | `Loop` |
| `MARCH7TH_LOG_LEVEL` | 日志等级 | - |
| `MARCH7TH_NO_RUN_IMMEDIATELY` | 启动时禁用立即运行 | `false` |

示例：

```yaml
services:
  march7thassistant:
    # ...
    environment:
      - MARCH7TH_LOG_LEVEL=DEBUG
```

## 数据持久化

新版只需挂载 `./userdata:/m7a/userdata`。宿主机上的设置在 `userdata/config.yaml`，日志在 `userdata/logs/`，云游戏登录状态在 `userdata/browser/`。每个账号的抽卡记录保存在 `userdata/gacha/<UID>.json`。

已经分别挂载 `config.yaml`、`logs`、`3rdparty/WebBrowser/UserProfile` 的部署可继续使用原来的 Compose 文件。这种布局下，每个账号的抽卡记录和备份都保存在宿主机的 `logs/gacha/`。

要切换到单卷挂载，先停容器并备份。在宿主机上把原 `config.yaml` 复制为 `userdata/config.yaml`，把日志和浏览器配置分别复制到 `userdata/logs/` 和 `userdata/browser/`。再将旧 `logs/gacha/` 中的 `<UID>.json` 和 `.bak` 备份复制到 `userdata/gacha/`。如果旧记录还在容器内的 `/m7a/warp.json`，要在重建容器前将它复制到宿主机的 `userdata/gacha/warp.json`。完成后修改 Compose 的挂载并启动。

## 常见问题

### Q: 如何更新到最新版本？

```bash
docker compose pull
docker compose up -d
```

### Q: 登录状态丢失怎么办？

重启容器后查看日志，重新扫描二维码登录：

```bash
docker compose restart
docker compose logs -f
```

### Q: 如何查看容器状态？

```bash
docker compose ps
```

### Q: 如何停止容器？

```bash
docker compose down
```

### Q: 卡在"启动浏览器中..."怎么办？

如果重启后仍卡在浏览器启动，可先停止容器、备份当前浏览器目录，再启动并重新扫码。以下命令适用于新版挂载。

```bash
docker compose stop
mv ./userdata/browser "./userdata/browser_$(date +%Y%m%d-%H%M%S)"
docker compose up -d
```

### Q: 日志内容直接截断怎么办？

如果日志内容直接截断、不完整，很可能是容器内存不足进程被系统强制终止导致的。

可以通过以下方式确认：

```bash
docker inspect m7a | grep -i oom
```

如果看到：

```text
"OOMKilled": true
```

则说明容器曾因内存不足被系统直接杀死，日志会因此被截断。

可尝试启用或增大 swap / zram 以缓解瞬时内存压力，或增加物理内存以从根本上解决问题。

### Q: 报错 "session not created: probably user data directory is already in use"？

如果遇到类似以下错误：

```
Message: session not created: probably user data directory is already in use, 
please specify a unique value for --user-data-dir argument
```

这通常是浏览器用户数据目录被占用导致的，可能原因包括：
- 上一次 Chrome 异常退出，锁文件未清理
- 文件权限问题

解决方法：

1. 尝试多重启几次

2. 如果仍然被占用，按上方「卡在启动浏览器中」的步骤停止容器、备份浏览器目录并重新登录。

### Q: 报错 "Message: tab crashed" 或 shm 相关错误？

如果遇到类似 `Message: tab crashed` 的错误，可能是内存或共享内存（shm）不足导致的。

首先确保 `docker-compose.yml` 中设置了 `shm_size`：

```yaml
services:
  march7thassistant:
    # ...
    shm_size: 1g
```

如果仍然出错，可以尝试增大该值，例如 `shm_size: 2g`。