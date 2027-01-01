# [Linux](https://www.kernel.org/) 使用指南

## 1. 安装系统依赖

需要 [Python](https://python.org) **3.12 至 3.14**、[Git](https://git-scm.com) 和可用的图形桌面。以下命令以 [Debian](https://www.debian.org/)/[Ubuntu](https://ubuntu.com/) 为例，其他发行版请换成对应的软件包名：

```bash
sudo apt install git python3-venv python3-pip python3-tk libegl1 libgl1 libxkbcommon0 libxkbcommon-x11-0 libdbus-1-3 libxcb-cursor0 xwayland xclip wl-clipboard
```

如果使用 [Arch Linux](https://archlinux.org/):
```bash
sudo pacman -S --needed git python python-pip tk mesa libxkbcommon libxkbcommon-x11 dbus xcb-util-cursor xorg-xwayland xclip wl-clipboard
```

## 2. 安装并启动小助手

```bash
git clone --recurse-submodules https://github.com/moesnow/March7thAssistant
cd March7thAssistant

python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt python3-xlib

python -m tools.i18n compile
python app.py
```
也可以使用项目自带的 [uv](https://docs.astral.sh/uv/) 工作流，`uv sync` 会按 `pyproject.toml`/`uv.lock` 安装依赖：

```bash
uv sync
uv run python -m tools.i18n compile
uv run python app.py
```

首次启动会显示免责声明，然后进入首次配置向导。之后每次新开终端，先进入仓库目录并执行 `source .venv/bin/activate`（使用 uv 时则用 `uv run`），再运行 `python app.py`。

请用登录桌面的同一用户运行小助手和启动器，**不要用 `sudo` 或 `root` 用户启动它们**。助手会按当前用户读取 [Flatpak](https://flatpak.org/) 配置、[Wine prefix](https://wiki.winehq.org/Wine_User%27s_Guide#WINEPREFIX) 并查找游戏进程。

## 3. 准备游戏

### 方式一：Honkers Railway Launcher（Flatpak，推荐）

推荐使用 [Honkers Railway Launcher](https://github.com/an-anime-team/the-honkers-railway-launcher) 的 **[Flatpak](https://flatpak.org/) 版本**。

1. 按 [Flatpak 官方文档](https://flathub.org/en/setup) 安装 [Flatpak](https://flatpak.org/)。
2. 添加 [Flathub](https://flathub.org/) 并安装启动器：

```bash
flatpak remote-add --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo
flatpak remote-modify flathub --url=https://mirrors.ustc.edu.cn/flathub

flatpak install flathub moe.launcher.the-honkers-railway-launcher
```

3. 先打开一次启动器，安装或更新游戏，并登录过一次游戏：

**安装后，应用菜单中通常会显示「The Honkers Railway Launcher」。** 如果看不到它，请运行：
```bash
flatpak run moe.launcher.the-honkers-railway-launcher
```

4. 回到小助手的「设置 → 运行方式」，选择「本地客户端」。首次配置会列出检测到的游戏路径；启用「启用自动配置游戏路径」且路径为空或失效时，启动时也会读取启动器配置。如果没找到，请手动选择游戏目录里的 `StarRail.exe`，再把「游戏启动方式」设为「通过启动器启动」。

助手是在系统的普通用户环境中运行的，不需要放进 [Flatpak](https://flatpak.org/) 里，也不会代替启动器更新游戏。无人值守运行前，请先在启动器中完成更新和补丁。国服和国际服都安装时，启动器当前选择的区服必须和助手里的游戏目录一致，否则助手会提示区服不一致并停止启动。

其他安装方式（非 Flatpak 版本，**不建议**）见 [Honkers Railway Launcher 安装文档](https://github.com/an-anime-team/the-honkers-railway-launcher/wiki/Installation)。助手不会读取这些版本启动器的配置；使用它们时，请自行启动游戏让助手接管，或配置系统 [Wine](https://www.winehq.org/) 后使用「直接启动」。

### 方式二：[Wine](https://www.winehq.org/) 直接启动 (不推荐)

> 使用 [Wine](https://www.winehq.org/) 运行游戏可能还需要额外配置（例如 [DXVK](https://github.com/doitsujin/dxvk)），因此**不建议**使用 Wine 直接运行。

不通过 [Flatpak](https://flatpak.org/) 时，可以先安装系统的 `wine` 或 `wine64`（包名和安装方式因发行版而异）。
注意：助手选择「直接启动」时会执行 `wine <StarRail.exe 的完整路径>`。

游戏路径要选择 [Wine](https://www.winehq.org/) 虚拟盘里的 `StarRail.exe`，例如：

```text
~/.wine/drive_c/Program Files/Star Rail/StarRail.exe
```

在启用自动配置且当前路径为空或失效时，助手会从 `WINEPREFIX` 指向的目录（未设置时是 `~/.wine`）中查找游戏。使用自定义 [Wine prefix](https://wiki.winehq.org/Wine_User%27s_Guide#WINEPREFIX) 时，必须在启动助手之前设置同一个变量，否则助手可能找不到游戏，或者用另一个前缀启动：

```bash
export WINEPREFIX="$HOME/.wine-starrail"
python app.py
```

使用 [Steam](https://store.steampowered.com/) 的 [Proton](https://github.com/ValveSoftware/Proton) 时，启动环境由 Steam 管理，助手不会扫描 `steamapps/compatdata`，也不一定能找到系统的 `wine` 命令。这种情况请先在 Steam 中手动启动游戏，再让小助手接管已经运行的游戏窗口，并手动指定 `StarRail.exe` 的路径。如果希望助手自己能启动游戏，建议让 Honkers [Flatpak](https://flatpak.org/) 启动器安装并管理一份游戏，再按上面的方式一配置；助手不会把 Steam 的 Proton 环境当作 Wine 启动参数。

### 方式三：云游戏或[安卓设备](https://www.android.com/)

这两类不需要 [Wine](https://www.winehq.org/)、[Flatpak](https://flatpak.org/) 或本地游戏窗口：

- **云·星穹铁道**：在首次配置或「设置 → 运行方式」中直接选择即可。使用默认的「集成（[Chrome for Testing](https://developer.chrome.com/blog/chrome-for-testing/)）」浏览器时，首次运行会下载浏览器和驱动。准备在没有图形桌面的 [Linux](https://www.kernel.org/) 主机上运行时，请看 [Docker 部署](https://m7a.top/docs/#/assets/docs/Docker)。
- **安卓设备**：在「设置 → 运行方式」中选择「安卓设备」，再按 [安卓设备](https://m7a.top/docs/#/assets/docs/Reference?id=安卓设备) 连接手机或模拟器。

## 4. 首次配置与运行

1. 运行 `python app.py`，在向导中选择「本地客户端」。
2. 确认「游戏路径」指向真正的 `StarRail.exe`，不是启动器或桌面快捷方式。
3. 确认「游戏启动方式」：Flatpak 启动器管理的游戏选择「通过启动器启动」，自己用 Wine 启动的游戏选择「直接启动」。
4. 完成其他通用设置后开始运行任务。游戏语言需为简体中文，分辨率建议使用 1920×1080 窗口模式；详细准备事项见 [使用教程](https://m7a.top/docs/#/assets/docs/Tutorial)。

[Linux](https://www.kernel.org/) 本地客户端只使用前台输入，界面不显示「本地操作模式」「优先使用后台截图」「重试失败时短暂锁定鼠标」这些 [Windows](https://www.microsoft.com/windows) 设置；截图默认读取游戏窗口本身。全局热键、多账号轮流、开机自启、解锁帧率和触屏模式也仅 Windows 支持；自动对话和常规任务不受影响。

本地客户端会实际切换游戏窗口并使用鼠标键盘，因此运行期间不要锁屏，也不要让其他窗口挡住需要点击的位置。游戏暂时没有运行时，助手会按「游戏路径」和「游戏启动方式」启动它；如果已运行，则直接接管现有窗口。

## 5. 更新

[Linux](https://www.kernel.org/) 版没有应用内自动更新。更新时，请先停止小助手，然后在仓库目录执行：

```bash
git pull
git submodule update --init --recursive
python -m pip install -r requirements.txt python3-xlib
python -m tools.i18n compile
```

如果使用 [uv](https://docs.astral.sh/uv/)，把上面的 `python -m pip install ...`的**整行命令** 换成 `uv sync`。

## 6. 常见问题

**提示「未找到 wine」**：安装系统 [Wine](https://www.winehq.org/)，并确认终端里能执行 `wine --version`；或者改用 Honkers [Flatpak](https://flatpak.org/) 启动器管理游戏。使用 [Steam](https://store.steampowered.com/)/[Proton](https://github.com/ValveSoftware/Proton) 时也可以先手动启动游戏，让助手接管已运行的实例。

**提示「未找到 flatpak」或「未安装 Flatpak 应用」**：确认终端中能执行 `flatpak --version`，再执行 `flatpak info moe.launcher.the-honkers-railway-launcher`。如果应用未安装，按第 3 节的命令安装，并先打开一次启动器。

**提示「缺少 python3-xlib」或「无法连接 X 显示」**：执行 `python -m pip install python3-xlib`，确认当前是图形会话且 `DISPLAY` 已设置。[Wayland](https://wayland.freedesktop.org/) 下请确认系统已启用 [XWayland](https://wayland.freedesktop.org/xserver.html)。远程 [SSH](https://www.ssh.com/academy/ssh) 等没有图形会话的环境无法使用本地客户端。

**启动时报 [Qt](https://www.qt.io/) 的 `xcb` 平台插件错误**：补装 [X11](https://www.x.org/) 依赖，Debian/Ubuntu 至少安装 `libxcb-cursor0`；其他缺失的库可以根据终端报错中的库名换成对应软件包。

**截图失败、画面全黑或识别不到游戏**：确认游戏窗口没有最小化、桌面没有锁屏，并让其他窗口不要挡住需要点击的位置。[Linux](https://www.kernel.org/) 默认使用后台截图，界面不显示这个选项；[Wayland](https://wayland.freedesktop.org/) 下通过 [XWayland](https://wayland.freedesktop.org/xserver.html) 读取游戏窗口，不受覆盖在窗口上方的其他窗口影响。

**启动时提示「启动器当前选择的区服……与助手配置的游戏目录不一致」**：在 Honkers 启动器中切换到助手使用的那个服务器，或在助手里把游戏路径改成启动器当前选中的游戏目录。

**复制文本失败**：安装 `xclip` 或 `xsel`（[Wayland](https://wayland.freedesktop.org/) 下可以安装 `wl-clipboard`）。小助手会依次尝试可用的剪贴板工具。