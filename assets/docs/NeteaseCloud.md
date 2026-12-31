# 网易云游戏（实验性）

独立后端 `netease` 使用桌面 Chromium、CDP 截图和触摸输入，复用安卓版 `touch_720` 日常任务。官方云游戏仍使用原来的 `cloud` 后端。

> **实验性功能**　目前只支持网易云游戏普通区。首次运行请在旁观察，特别是排队、时长不足或网络中断时。切换回原来的运行方式即可停用网易后端。

## 在图形界面使用

1. 打开「设置 → 运行方式」，选择独立的「网易云游戏」卡片。首次配置向导也提供同一选项。切换后自动使用触屏任务，支持清体力、每日实训、领取奖励、历战余响和兑换码。
2. 点击「打开浏览器准备登录」。在新开的 Chrome / Chromium 中手动登录网易账号。**输入手机号后选择“密码登录”，不要点击会发送验证码的“下一步”。**小助手不输入密码，也不自动发送验证码。
3. 登录后会自动进入星铁普通区，**开始消耗免费时长**。如果游戏要求登录米哈游账号，请手动完成，并进入游戏主界面。网易账号与游戏账号是两套账号。
4. 返回准备窗口，点「完成并关闭浏览器」。之后可启用「无窗口运行」，在任务页设置副本和次数，再启动任务。

登录准备和任务不能同时使用同一浏览器资料。准备窗口关闭时会等待保存并退出浏览器。等待时间可以在网易设置中调整。网页验证码或安全验证需要本人处理。

设置页的「登录态迁移」支持选择 JSON 导入、导出。可导入本功能导出的文件或 Playwright storage state。导入会替换当前数据目录的网易登录态，下次启动生效，也可用来切换网易账号。导出文件可以登录账号，请仅在自己的设备间私密传输。界面不显示文件正文或 token。

## 兑换码

网易普通区使用国服兑换码。桌面版网易模式与 ADB 触屏模式开放相同的游戏任务。网易通过 Chromium 控制云手机，无需连接实体手机，也不提供 ADB 设备自检或国际服切换。

- 手动兑换时，打开「工具箱 → 兑换码」，每行填写一条，也可点「获取最新兑换码」。开始后会在游戏内实际提交。
- 自动兑换时，在「领取奖励」中勾选「兑换码」，并启用领取奖励。日常流程会获取有效国服码，跳过已处理记录。切换运行方式后原有开关仍会生效。如不希望自动提交，请先取消勾选。
- 命令行单独运行时，先在同一数据目录配置 `redemption_code` 列表，再运行 `python main.py redemption --data-dir /绝对路径/网易测试数据目录 --non-interactive --after-finish None`。

小助手只向网易星铁播放器传入当前兑换码，支持中文、英文字母和数字。它不读取本机剪贴板，也不将云手机内容复制回本机。检测到反向复制提示时会点背景关闭。网易网页改版、剪贴板更新未确认、输入框文字无法核对时，会跳过当前码并保留重试机会。每条码每次尝试最多点击一次提交。只有游戏给出明确结果才会记录为已处理，兑换成功后会尝试领取邮件奖励。

## 源码与命令行运行

使用项目要求的 Python 3.12+ 和运行依赖，安装 Chromium/Chrome。Selenium 需要匹配版本的驱动。可用环境变量 `MARCH7TH_BROWSER_PATH`、`MARCH7TH_DRIVER_PATH` 指定浏览器和驱动路径。

在独立数据目录的 `config.yaml` 中设置：

```yaml
control_backend: netease
ui_profile: touch_720
browser_headless_enable: true
netease_cloud_state_path: /绝对路径/state.json
netease_cloud_start_timeout: 180
netease_cloud_queue_timeout: 600

# 只验证一次花萼，不继续清空体力。
power_plan:
  - ["拟造花萼（金）", "回忆之蕾", 1]
power_plan_continue: false
use_fuel: false
use_reserved_trailblaze_power: false
prefer_fuel_tickets: false
borrow_enable: false
instance_team_enable: false
relic_bag_cleanup_enable: false
```

从项目根目录运行：

```bash
python main.py power --data-dir /绝对路径/网易测试数据目录 --non-interactive --after-finish None
```

按已保存的配置运行完整日常时，把命令中的 `power` 换成 `main`。如果清体力已成功，只需补做每日实训，换成 `daily`。只补查日常领奖可用 `routine --retry-step reward`。单项重试前请先看运行记录，避免重复消耗开拓力。

首次使用需完成使用确认。若返回退出码 3，须由用户在图形界面完成确认。

`netease_cloud_state_path` 只用于首次导入。导入后，后端在数据目录的 `netease_cloud/` 下独立保存浏览器资料和 `state.json`（Linux/macOS 上文件权限为 `0600`）。后续优先使用自己保存的状态。登录态失效时，使用 GUI 的登录准备或导入功能更新。更换配置中的首次导入路径不会覆盖已保存的状态。

优先使用环境变量指定的 Chrome / Chromium 和驱动。未指定时，先检查已下载的集成 Chrome 与驱动，再由 Selenium 查找或下载浏览器。网易模式不使用官方云游戏的 WebKit、Edge、缩放、付费时长和登录重启设置。源码部署建议预先安装 Chrome，受限网络中显式指定两个路径，避免首次下载失败。

## Docker 部署

先在桌面端完成首次使用确认、网易及游戏登录准备，在「登录态迁移」中导出 `netease-state.json`。在服务器上准备好项目源码和子模块后，执行以下命令。

```bash
git submodule update --init --recursive
mkdir -p userdata
```

将桌面端已确认的 `config.yaml` 复制到 `userdata/config.yaml`，按需调整任务。将导出的 `netease-state.json` 私密传到仓库根目录，无需复制整个浏览器目录。确认文件存在后再启动容器。

```bash
chmod 600 netease-state.json
docker compose -f docker-compose.netease.yml build
docker compose -f docker-compose.netease.yml up --abort-on-container-exit
```

独立的 [Compose 文件](../../docker-compose.netease.yml) 从当前源码构建镜像，挂载持久数据和只读登录态。容器运行一次 `main` 后退出。要测试一次副本，可将 `command` 中的任务名 `main` 改为 `power` 并配置上面的单次计划。定时运行由宿主机安排，避免免费时长耗尽后不断重试。

amd64 使用镜像构建时下载的集成 Chrome，arm64 使用镜像中的 Chromium 和驱动。无头容器不能处理首次游戏登录、安全验证或过期后的重新登录。需要更新登录态时，在桌面端重新准备并导出。停止容器后替换导入文件，移走 `userdata/netease_cloud/state.json`，再启动以重新导入。

Compose 通过 `MARCH7TH_CONTROL_BACKEND`、`MARCH7TH_UI_PROFILE` 和 `MARCH7TH_NETEASE_CLOUD_STATE_PATH` 覆盖当前进程的运行方式及首次导入路径，不改写配置文件。启动、排队秒数也支持 `MARCH7TH_NETEASE_CLOUD_START_TIMEOUT`、`MARCH7TH_NETEASE_CLOUD_QUEUE_TIMEOUT`。环境变量生效期间，修改同名 GUI 设置不会覆盖环境变量。

退出码 3 表示尚未完成项目原有首次使用确认，请回桌面端完成确认，再复制配置。通用“数据备份”和排查包不包含 `netease_cloud/`，迁移登录态请使用专门的导出功能。

## 行为与限制

- 只选择普通区的实际单选框并确认选中。只读取普通区显示的免费余额。高配区与普通区可能有不同的游戏登录状态。
- 打开网易首页前固定并检查 1280×720 网页视口。进入播放器后切换 Android UA、启用触摸并刷新，保留相同尺寸。无需更改桌面分辨率。
- 启动和重连时，等待横屏视频连续播放且画面中央有内容。截图和触摸使用同一视频区域。布局异常时会暂停输入并尝试恢复，持续异常会显示视口、显示区和视频源尺寸。
- 调试时请复用小助手取得的画面。在 Windows Chrome 140 上，另开 CDP 连接执行带裁剪区域的截图会使模拟视口失效，导致游戏画面移出窗口。
- 视频压缩可能使「获得物品」图标的细线模糊。图标匹配失败时，网易模式会在同一帧上核对顶部标题和底部的「点击空白处关闭」，两处文字都匹配才确认弹窗。
- 自动隐藏网易左侧悬浮球及其角标，并关闭这些控件的触摸响应，避免挡住游戏按钮或干扰识别。规则仅作用于网易播放器，刷新、重连和控件重新创建后仍会应用，不改变账号的原生悬浮球设置。
- 每次触摸开始前检查实际命中元素。目标位置被其他网页弹窗或已展开的网易菜单挡住时，以 `input_obstructed` 停止输入并提示处理。不会隐藏时长、排队或掉线对话框。仍允许结束已有触摸，避免卡住按压。
- 排队有等待上限。剩余时长无法确认、免费时长不足一分钟、真正到时或操作频繁时停止，不自动购买会员或时长。“不足 2 分钟”属于预告，不按已到时处理。
- 视频停滞或连接中断最多尝试重连两次。副本中途断线后可能无法恢复战斗。
- 仅开放已有触屏日常任务。货币战争、差分宇宙等桌面专用任务不可用。任务结束会关闭小助手启动的浏览器。

请妥善保管登录态、浏览器资料和截图，不要分享或提交到版本控制。
