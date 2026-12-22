# PlayCover（实验性）

PlayCover 运行方式可以在 Apple Silicon 芯片的 Mac 上直接运行 iOS 版《崩坏：星穹铁道》。小助手通过游戏进程内的 MaaTools 接口截图和点击，不占用鼠标，也不会把游戏切到前台，任务运行时可以照常使用电脑。

> 这是实验性功能，仅支持 Apple Silicon（M 系列）芯片的 Mac，不支持 Intel Mac。带 MaaTools 接口的 PlayCover 和 iOS 版游戏需要用户自行准备；PlayCover 本身、游戏大版本更新引起的闪退或兼容问题，以及 MaaTools 上游接口变动，不在小助手的维护范围内。

## 使用前提

- **Apple Silicon 芯片的 Mac（macOS 15 及以上）**：前往 [Releases](https://github.com/moesnow/March7thAssistant/releases/latest) 直接下载 `March7thAssistant_full_macos_arm64.dmg` 安装包即可使用，无需安装 Python（首次打开如遇未公证安全提示，见 [使用教程](/assets/docs/Tutorial.md#macos)）。如果系统版本低于 macOS 15 或希望自行调试，仍可按 [项目 README](/README.md) 的「源码运行」使用 Python 3.12–3.14 运行小助手。
- **带 MaaTools 接口的 PlayCover**：请安装 [hguandl/PlayCover](https://github.com/hguandl/PlayCover/releases) 分支。官方原版 PlayCover 没有 MaaTools 接口，无法使用。
- **iOS 版《崩坏：星穹铁道》**：PlayCover 需要使用砸壳后的 `.ipa` 安装包，无法直接运行 App Store 原包。请自行准备对应区服（国服或国际服，国际服尚未充分实机验证）的砸壳 `.ipa` 文件并拖入 PlayCover 安装；游戏内语言设为简体中文，并手动启动、登录进入过游戏一次。遇到游戏大版本更新时，需要自行获取新版砸壳 `.ipa` 重新拖入 PlayCover 覆盖安装。
- **PlayCover 游戏设置**：在 PlayCover 中右键游戏，打开游戏设置，开启 MaaTools、把分辨率设为 1280×720（必须是 16:9），并关闭键位映射。开启 MaaTools 或修改端口后，需要完全退出并重新打开游戏才会生效。

## 开始使用

1. 打开小助手。第一次打开时会进入首次配置向导，也可以随时前往「设置 → 运行方式」选择「PlayCover」作为运行方式。
2. 在向导的「准备 PlayCover」一步，或者在「设置 → 运行方式 → PlayCover → 环境检查」点「开始检查」，环境检查会依次核对芯片、PlayCover、游戏客户端、MaaTools 开关和端口，以及游戏连接。整个过程不会启动游戏，也不会点击画面。游戏未运行时跳过「游戏连接」检查属于正常情况；如果想提前确认能否连上 MaaTools，可以先在 PlayCover 中打开游戏再检查一次。
3. 检查没有报错后，到「任务」页选好要做的日常和副本，回到总览点「开始完整运行」即可。

游戏路径和端口都不需要手动填写。小助手会自动选择正在运行的星穹铁道；都没在运行时，会使用 PlayCover 中唯一安装的那个客户端，并在任务开始时在后台自动打开它。MaaTools 端口直接读取 PlayCover 保存的游戏设置，读不到时按默认端口 `1717` 连接。如果同时安装了国服和国际服，请在运行任务前先只打开要运行的那一个。

习惯用命令行的话，也可以直接在配置文件中写入 `control_backend: playcover` 后运行：

- **安装包用户**：配置文件位于 `~/Library/Application Support/March7thAssistant/userdata/config.yaml`，在终端执行 `"/Applications/March7th Assistant.app/Contents/MacOS/m7a"`（完整运行，可用 `-h` 查看全部子命令）。
- **源码运行用户**：配置文件位于仓库目录的 `userdata/config.yaml`，执行 `python main.py`（使用 `uv` 时为 `uv run python main.py`）。

## 运行限制

- **支持的任务**：与安卓设备相同，支持清体力（含体力计划、培养目标和默认副本）、历战余响、每日实训和领取奖励。活动、货币战争、差分宇宙、模拟宇宙、锄大地、逐光捡金、自动对话、解锁帧率和多账号轮流暂不支持。
- **完整运行顺序固定**：与安卓设备一致，不能调整顺序。
- **窗口不能最小化**：任务期间游戏窗口可以被其他窗口挡住，也可以放在其他屏幕或虚拟桌面，但不能最小化或隐藏。最小化后 PlayCover 不会更新画面，也收不到点击，小助手检测到后会停止任务并提示还原窗口。
- **不支持文字输入和兑换码**：与触屏模式一致，不支持文字输入，也暂不支持兑换码。
- **任务结束后**：一轮任务结束默认只断开连接、保留游戏运行。在「设置 → 任务结束后 → 任务完成后」选「退出」时，小助手会通知游戏自行退出，超时后再结束进程。

## 常见问题

| 提示 | 处理方法 |
| --- | --- |
| PlayCover 运行方式仅支持 Apple Silicon 芯片的 Mac | Intel Mac 不支持 PlayCover，请改用「云·星穹铁道」或「安卓设备」 |
| MaaTools 端口未开启 / 游戏已经运行，但连不上 MaaTools 端口 | 开启 MaaTools 或修改端口后，要完全退出游戏再重新打开。如果游戏设置里看不到 MaaTools，说明装的不是 [hguandl/PlayCover](https://github.com/hguandl/PlayCover/releases) 分支 |
| 端口上的服务不是 MaaTools / 端口上运行的是其他应用 | MaaTools 端口被其他程序或另一个 PlayCover 应用占用了。关掉冲突的应用，或者在 PlayCover 里给其中一个应用换个端口后重启游戏 |
| PlayCover 中的游戏分辨率需要 16:9 | 在 PlayCover 的游戏设置里把分辨率改成 1280×720，完全退出并重新打开游戏 |
| 星穹铁道的窗口被最小化或隐藏了 | 还原游戏窗口后重试。运行期间可以挡住窗口或移到其他屏幕，不要最小化 |
| 同时安装了国服和国际服 / 两个游戏正在同时运行 | 小助手没法判断要操作哪一个。只保留要运行的那一个打开，关掉另一个后再运行或重新检查 |
| 识别失败或点击位置不对 | 确认游戏内语言是简体中文、PlayCover 里已经关闭键位映射，且分辨率是 16:9 |
