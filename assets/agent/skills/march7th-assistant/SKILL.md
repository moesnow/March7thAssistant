---
name: march7th-assistant
description: 操作「三月七小助手 / March7thAssistant / M7A」（崩坏：星穹铁道 Honkai Star Rail 自动化工具）：查找或安装小助手、查询状态、运行完整运行 / 每日实训 / 清体力 / 差分宇宙 / 货币战争 / 锄大地等任务（可以指定账号，或让多个账号轮流运行）、修改配置与定时任务、查看运行日志并排查失败，导出角色面板并按账号情况推荐混沌回忆 / 虚构叙事 / 末日幻影的配队和打法。用户提到三月七、小助手、M7A，或星铁、崩铁的日常 / 体力 / 自动化 / 多账号 / 配队 / 深渊时使用。
license: GPL-3.0
---

# 三月七小助手（March7thAssistant）

三月七小助手是开源的《崩坏：星穹铁道》自动化工具：识别游戏画面并完成日常、清体力、各类周常玩法。
游戏操作全部由小助手完成；你的工作是**查找 / 安装、运行任务、修改配置、读结果和排查问题**。

**这份说明只提供知识，不限制你使用任何工具。** 这里没写到的，直接读文件、执行命令：
`m7a.exe --help`、`assets/config/config.example.yaml`（每个配置项都有中文注释）、`assets/docs/`（教程、FAQ、任务表）。

**跟用户说话**：用小助手的多是普通玩家，不是程序员。汇报结果或向用户提问时：

- 第一句先说结论和用户要做的事：能不能用、要改什么或换什么、去哪里点。原因放在后面，一两句说完。
- 用界面上看得到的叫法（如「设置 → 运行方式」「免 UAC 运行」），不要把设备序列号、配置键名、退出码、运行编号、系统版本号、分辨率、内部组件名直接写给用户；必须提到时，顺带说一句它对用户意味着什么。
- 要用户动手时，按顺序一步一行。不要拿源码链接当解释。
- 用户自己用技术词提问、要看日志或要提 issue 时，再给完整细节和原始报错。

## 1. 找到安装位置

1. 读安装登记文件：Windows 为 `%LOCALAPPDATA%\March7thAssistant\installs.json`，macOS / Linux 为 `${XDG_DATA_HOME:-~/.local/share}/March7thAssistant/installs.json`；小助手每次启动都会登记安装路径与版本，最近使用的排在最前。
2. 用户给出的路径。
3. 少数常见位置（Windows 如 `~\Games\March7thAssistant`、`D:\March7thAssistant`；macOS 如 `/Applications/March7th Assistant.app`）。**不要全盘搜索**；找不到就问用户。

Windows 安装目录里有 `March7th Launcher.exe`（图形界面）、`March7th Assistant.exe`（命令行，需要管理员权限）、
`m7a.exe`（给脚本与 AI 用的命令行）。macOS 安装版为 `/Applications/March7th Assistant.app`，图形界面入口为 `.app` 本体（可用 `open -a "March7th Assistant"` 启动），命令行入口为 `"/Applications/March7th Assistant.app/Contents/MacOS/m7a"`，只读资源位于 `.app/Contents/Resources/`，可写用户数据默认位于 `~/Library/Application Support/March7thAssistant/userdata`。
`--status` 返回 `data_dir`、`config_file`、`logs_dir` 和 `runs_dir` 的完整路径。
源码目录（有 `main.py`、`app.py`）用 `python main.py` 代替 `m7a.exe` / `m7a`，参数完全相同。
还没安装：按 [安装说明](references/install.md) 操作。

## 2. 用 m7a.exe / m7a 操作

- **Windows**：`m7a.exe` 不需要管理员权限；查询类命令直接返回；运行任务需要管理员权限，默认会弹出一次 UAC 由用户点「是」，用户开启了「免 UAC 运行」时不弹（见第 5 节）。任务在最小化的管理员窗口中执行，**输出会实时转回你的终端，结束后返回任务的真实退出码**。
- **macOS / Linux**：直接执行 `"/Applications/March7th Assistant.app/Contents/MacOS/m7a"`（或源码 `python main.py`），**不需要 UAC 提权**，也没有「免 UAC 运行」设置；`--detach` 仅用于 Windows 未提权移交管理员窗口，在 macOS/Linux 上请直接前台运行等待或使用终端自身的后台运行方式。

| 命令（Windows 在安装目录执行；macOS 把 `.\m7a.exe` 换为 `"/Applications/March7th Assistant.app/Contents/MacOS/m7a"`） | 作用 |
|---|---|
| `.\m7a.exe --status` | 版本、首次使用是否已确认、游戏路径是否有效、图形界面是否在运行、运行任务是否会弹 UAC、多账号（`accounts`）、正在运行的任务、最近 5 次运行（JSON） |
| `.\m7a.exe --list --json` | 全部任务 ID 与名称 |
| `.\m7a.exe <任务ID> --after-finish None` | 运行任务并等待结束 |
| `.\m7a.exe --workflow-name "流程名称"` | 运行用户在「流程编排」里建好的流程（`--list-workflows` 查看名称） |
| `.\m7a.exe <任务ID> --after-finish None --detach` | 仅 Windows 未提权移交时生效：启动后立即返回运行编号，不等待（长任务用） |
| `.\m7a.exe --follow latest` | 跟随最近一次运行的输出直到结束（也可写运行编号） |
| `.\m7a.exe --control current pause` | 暂停 / 继续 / 停止正在运行的任务（`pause` / `resume` / `stop`），图形界面启动的任务也可以 |
| `.\m7a.exe --report [运行编号] --json` | 把一次运行（默认最近一次）的日志、电脑信息和出错截图发给开发者，返回诊断编号；先征得用户同意，见第 7 节 |

- 运行类命令加 `--json`，最后一行输出完整运行记录；所有 JSON 输出只含 ASCII，中文以 `\uXXXX` 转义。
- PowerShell 读取中文输出前先执行 `[Console]::OutputEncoding = [Text.Encoding]::UTF8`，否则可能出现个别乱码字符。
- **仅 Windows** 安装目录里没有 `m7a.exe` 才说明是旧版本：见 [排查说明](references/troubleshooting.md#旧版本没有-m7aexe) 的替代做法，并建议用户更新（macOS 安装版没有 `m7a.exe`，对应入口是 `.app/Contents/MacOS/m7a`）。

| 退出码 | 含义 | 该怎么做 |
|---|---|---|
| 0 | 成功 | 汇报结果 |
| 1 | 任务失败 | 看运行记录的 `error` 与日志，按 [排查说明](references/troubleshooting.md) 处理 |
| 2 | 参数错误，或当前不能按账号运行 | 输出或运行记录的 `reason` 以 `account_` 开头时，见第 3 节「按账号运行」；其他情况看 `--help` 修正参数 |
| 3 | 首次使用尚未确认 | 打开 `March7th Launcher.exe`，请用户**本人**阅读并确认免责声明 |
| 4 | 已有任务在运行，本次未执行 | 等它结束（`--follow current`）或询问用户；确需同时运行才加 `--force` |
| 5 | 没有获得管理员权限（UAC 被取消，或免 UAC 运行没能启动任务） | 看输出里的原因：UAC 被取消就告诉用户需要在弹窗中点「是」；免 UAC 运行失败就请用户在图形界面把开关关掉再打开 |
| 6 | 任务被停止指令中止 | 按用户意图决定是否重跑 |

## 3. 运行任务前先确认

1. 执行 `--status`：
   - `first_run_completed` 为 false：小助手要求用户先在图形界面阅读并确认免责声明（其中包含使用自动化工具的账号风险提示）。**由用户本人完成，不要代为确认，也不要用修改文件之类的方式绕过。**
   - `game_path_exists` 为 false 且 `cloud_game_enable` 为 false：先修正 `config.yaml` 的 `game_path`（找 `StarRail.exe` 或问用户）。
   - `active_run` 不为空：已有任务在操控游戏，不要再启动第二个。
   - `elevation`：运行任务时怎样获得管理员权限。`uac` 会弹出 UAC，需要用户在电脑前点「是」；
     `task` 表示用户已开启免 UAC 运行，不会弹窗；`admin` 表示你本身就在管理员权限下运行。
2. **默认加 `--after-finish None`**：用户配置里的「完成后操作」可能是关机、睡眠或运行脚本，只在用户明确要求时才去掉。
3. 运行期间小助手会操控键盘鼠标并切换到游戏窗口，提醒用户不要同时操作电脑。
4. 耗时参考：`daily` 几分钟，`main`（完整运行）常见 10～40 分钟，模拟宇宙 / 锄大地可能数小时。
   你的命令有超时限制时用 `--detach`，再用 `--follow` 或 `--status` 跟进；命令超时不会中断任务。
5. 用户不在电脑前时：`elevation` 为 `task` 或 `admin` 可以照常运行；为 `uac` 时没人能点 UAC，任务无法启动，见第 5 节。

常用任务 ID：`main` 完整运行、`daily` 每日实训（含领奖励）、`power` 清体力、`routine` 日常、`divergent` 差分宇宙、
`currencywars` 货币战争、`universe` 模拟宇宙、`fight` 锄大地、`forgottenhall` 混沌回忆、`purefiction` 虚构叙事、
`apocalyptic` 末日幻影、`character_export` 角色面板导出、`redemption` 兑换码、`game` 启动游戏、`app_update` 更新小助手。
每个任务做什么见 `assets/docs/TasksTable.md`。

### 按账号运行

`m7a.exe` 和图形界面一样支持多账号：`--account <UID或名称>` 只运行这一个账号，`--account all` 让参与轮流的账号依次运行。账号不在 `config.yaml` 里，`--help` 也看不出是否已经设置好；用户问能不能多账号，或要求按账号运行时，先读 `--status` 的 `accounts`：

- `effective` 为真才可以指定账号。`enabled` 是保存的开关，`current` 是当前查看的 UID，`switch_methods.cn` 是国服账号的切换方式（`game` 或 `snapshot`，见下文）。
- `list` 按轮流顺序列出账号，每项含 `uid`、`name`、`rotate`（是否参与轮流）、`server`、本账号实际使用的 `switch_method` 和 `issue`。`issue` 为 `null` 表示账号页没发现问题（快照内容和游戏里的登录记录要到实际切换时才核对）；`no_hint` 是没填「登录记录中的账号」，`missing` 是没有登录快照，`stale` 是快照需要重新保存，`expired` 是上次登录已过期，`path` 是本账号的游戏路径无效或与服务器不符。有 `issue` 的账号需要切换过去时会失败（当前登录的正是这个账号时不受影响），先请用户处理。
- 用户只指定某个账号时，传 `--account <UID或名称>`，重名时用 UID。未指定账号的任务沿用已登录身份。

`effective` 为假时不要回答「不支持」，按下面逐项核对，再告诉用户怎样设置。添加账号、填写登录记录、保存快照和打开开关都由用户在图形界面完成，不要用命令或修改文件代劳：

1. 只支持 Windows 主桌面，并且「设置 → 运行方式」选的是「本地客户端」。云·星穹铁道、安卓设备、桌面分身、macOS 和 Linux 只能按单账号运行。
2. `list` 为空：请用户在游戏里登录第一个账号，看到角色后打开图形界面侧栏顶部的账号卡，点「添加账号」；再逐个登录、添加其余账号。
3. `enabled` 为假：请用户在账号页打开「多账号轮流运行」。

国服账号的切换方式在账号页左侧的「国服账号切换方式」里选，对所有国服账号生效：

- `game`（游戏登录记录，新安装的默认值）：关闭并重启游戏，在标题页登出，再在登录框的账号列表里点目标账号。每个国服账号都要先在游戏里登录一次，登出时选「退出并保留登录记录」，并在账号详情的「登录记录中的账号」填登录框里显示的号码（如 `138******66`）。只支持国服官服的电脑界面。
- `snapshot`（登录快照）：把账号页保存的登录信息写回注册表，再启动游戏。国际服账号始终用它，B 服和触屏模式也要选它。每个账号登录后，要在账号详情保存「游戏登录快照」。

两种方式进入游戏后都会核对 UID。每换一个账号都要重启一次游戏，比单账号多花几分钟；当前已是目标账号时直接核对。

用户要求轮流时，运行 `.\m7a.exe main --account all --after-finish None --detach`。常用任务 ID 里除 `game`、`app_update` 外都可以轮流；流程编排（`--workflow-name`）不能轮流。中途接管任务与 workflow 带账号时只核对当前登录。

记下返回的父编号，用 `--control <父运行编号> skip` 跳过当前账号，`stop` 停止整轮。读父 JSON 的 `rotation.accounts`，逐项核对 `uid`、`status`、`reason` 和子 `run_id`。用子编号读取 `<编号>.json` 的 `account`、`parent_run_id`、`steps`、`detail`，再查 `<编号>.log`。向用户汇报每个账号的结果。要标记本次调用来自 AI，可在启动命令的进程环境中设置 `M7A_RUN_TRIGGER=ai`。

| 原因码 | 处理 |
| --- | --- |
| `account_unsupported` | 看输出里的原因：不是 Windows 主桌面的本地客户端、在桌面分身里、B 服或触屏模式用了游戏登录记录（请用户改用登录快照）、任务不支持轮流，或没有参与轮流的账号。 |
| `account_not_found` | 名称或 UID 不对，或名称重复。输出里列出了可选的账号，重名时用 UID。 |
| `account_no_login_record` | 请用户在账号详情的「登录记录中的账号」填写登录框里显示的号码。 |
| `account_record_missing` | 游戏登录框里没有这个账号的记录：请用户在游戏里登录一次这个账号，登出时选「退出并保留登录记录」。 |
| `account_record_ambiguous` | 有几条记录都像填写的号码：请用户照登录框里显示的样子，补全「登录记录中的账号」的开头和结尾。 |
| `account_verification` | 游戏要求安全验证或验证码，小助手已停下并保留游戏画面：请账号持有人本人完成验证，再单独运行这个账号。 |
| `account_login_expired` | 登录已失效。游戏登录记录：请持有人在游戏里重新登录，登出时选「退出并保留登录记录」。登录快照：请持有人登录、看到角色后，在账号详情的「游戏登录快照」点「重新保存」。 |
| `account_no_login`、`stale_snapshot` | 没有可用的登录：游戏里没有已登录的账号，或登录快照缺失、需要重新保存。请持有人在客户端登录，看到角色后，登录快照方式还要在账号详情点「重新保存」。 |
| `account_mismatch`、`account_server_mismatch` | 核对 UID、服务器和本账号的游戏路径（账号详情的「游戏客户端」）。 |
| `account_switch_failed` | 看错误详情和失败截图：确认游戏已退出、临时画质已恢复；登录快照方式确认快照属于此账号，游戏登录记录方式看停在登录的哪一步。 |
| `account_timeout`、`child_failed`、`child_error`、`child_crashed`、`child_record_missing` | 查该账号的子记录和输出，确认整轮是否已继续。 |
| `rotation_parent_lost`、`rotation_finish_failed` | 查父记录和日志里的退出或收尾错误。 |
## 4. 修改配置

- 直接编辑 `--status` 的 `config_file` 指向的文件（YAML）。改之前先在 `assets/config/config.example.yaml` 里找到同名配置项，读它的注释与可选值。
- 只改需要改的键，保留其余内容和注释，不要整份重写。图形界面会自动重新加载被外部修改的配置；**正在运行的任务不一定读取新值**，下次运行生效。
- 推送令牌、Mirror酱 CDK、账号等敏感值不要显示在对话中；需要填写时让用户在图形界面里输入。
- 账号列表、国服账号切换方式、登录记录和登录快照不在 `config.yaml` 里，都在图形界面的账号页管理，见第 3 节「按账号运行」。
- 常见修改（体力计划、副本、定时任务、消息推送、云游戏）见 [配置说明](references/config.md)。

## 5. 定时与无人值守

- 优先用小助手自己的定时：`config.yaml` 的 `scheduled_tasks`（界面入口在「运行」的「定时计划」，支持星期和链式执行；内置任务的 `account` 可设为 UID 或 `all`），由**图形界面**执行，图形界面需要保持运行（最小化到托盘即可）；开机自启在图形界面「设置 → 高级」配置。
- 不要让自己充当调度器，也不要另建 Windows 计划任务，除非用户明确要求。

### 免 UAC 运行（用户不在电脑前时）

用户在外面远程让你运行任务时，UAC 弹窗没人能点，任务无法启动。小助手为此提供了可选的「免 UAC 运行」：

- **作用**：开启后，`m7a.exe` 运行任务时由计划任务 `March7thAssistantNoUAC` 以管理员权限启动，不弹 UAC。
  命令、参数、输出和退出码都与平时相同，你不需要改变任何用法。
- **只能由用户本人开启**：在图形界面「设置 → 高级 → 免 UAC 运行」打开开关，阅读风险说明后确认。
  这是用户自己的安全决定：**不要代为开启，不要替用户点确认，也不要自己创建计划任务、修改 UAC 设置或用其他方式绕过 UAC。**
- **向用户说明风险**（用自己的话转述）：开启后，这台电脑上以用户账户运行的其他程序（包括你执行的命令）
  也能借助小助手获得管理员权限，不再需要用户确认；电脑中了病毒或 AI 助手被他人冒用时，损害可能更大。
  建议只在自己的电脑上、并且信任所用的 AI 助手时开启，不需要时随时可以关闭。
- **确认是否生效**：`--status` 的 `elevation` 为 `task`。`uac_free` 为 `other` 表示开关是在另一个安装目录开启的
  （或移动过安装目录），为 `disabled` 表示计划任务在任务计划程序中被禁用，这两种情况都请用户在当前目录的图形界面中重新打开开关。
  更新小助手后不需要重新开启。
- **远程运行的前提**：电脑保持开机、已登录且没有锁屏（锁屏时任务能启动，但小助手无法操作游戏）。
  仍然默认加 `--after-finish None`：关机、睡眠会让你和用户都无法再操作这台电脑。

## 6. 按账号情况推荐高难关卡打法

用户问混沌回忆、虚构叙事、末日幻影怎么打、怎么配队时，先看用户的账号再回答，不要只给通用攻略。

1. **导出角色面板**：运行 `.\m7a.exe character_export --after-finish None`，运行前按第 3 节确认。
   后台模式实测 57 个角色约 13 分钟，角色多时按第 3 节用 `--detach`。目前只支持简体中文游戏客户端。
   已有 `characters.json`、`exported_at` 之后用户也没有换过遗器和光锥、没有抽到新角色时，可以直接用，不必重新导出。
2. **读 `--status` 的 `characters_file` 指向的角色面板**：每个角色约 5 KB，不要整份读进对话，先用脚本筛出需要的角色和字段。
   - `complete` 为 false 或 `failed` 不为空时结果不完整，要告诉用户缺了哪些角色。任务中途停止时，这次的结果在 `characters.partial.json`，`characters.json` 还是上一次的。
   - `characters` 每项的字段：`name`、`path`（命途）、`element`（属性）、`level`、`eidolon`（星魂）、`stats`（面板属性）、
     `light_cone`（光锥，`superimposition` 是叠影）、`skills`（技能等级）、`relics`（`sets` 是套装，`pieces` 是每件的主词条和副词条）、
     `warnings`（重读后仍未解决的问题，相关数值不要全信）。百分数按游戏显示值保存，`81.1` 表示 `81.1%`。
   - 文件里没有的内容：背包里未装备的遗器、单件遗器的名字、行迹的额外能力和属性加成，主角和三月七也只有当前命途。需要这些信息时问用户，不要猜。
3. **联网查当期关卡**：BOSS、弱点和增益每期都变，不要凭记忆回答；查不到就告诉用户。
4. **给方案**：只用 `characters` 里有的角色，每队说明为什么这样配、依据哪些面板数值；先给不花资源的调整，再给需要养成或合成的；事实和推测分开说。
5. **让小助手按方案打**（用户同意后）：把队伍写进 `config.yaml` 的 `forgottenhall_team1`、`purefiction_team1`、`apocalyptic_team1` 等配置项，
   格式和秘技次数的含义见 `assets/config/config.example.yaml`；这里要写角色英文名，对照表是 `assets/config/character_names.json`。
   星启模式默认关闭（`forgottenhall_stellar_enable` 等），多数玩家用常规模式就能拿满常规奖励，用户没有明确要求时不要打开。

## 7. 排查失败

1. `.\m7a.exe --follow latest` 查看最近一次运行的末尾输出与结论；或看 `--status` 的 `recent_runs`。
2. 在 `--status` 的 `runs_dir` 中读取 `<运行编号>.json`：`status`、`reason`、`error`、`screenshot`（失败时的游戏截图，可以直接查看图片）。
3. 完整输出在 `runs_dir` 的 `<运行编号>.log`，当天全部日志在 `logs_dir` 的 `<日期>.log`（含图形界面启动的任务）。
4. 对照 `assets/docs/FAQ.md` 与 [排查说明](references/troubleshooting.md)。确认原因、修正配置后再重跑；不确定时把证据和推测分开告诉用户。
5. 用手机或模拟器（「设置 → 运行方式」选了「安卓设备」）时，先看排查说明的 [安卓设备（ADB）](references/troubleshooting.md#安卓设备adb) 一节，Windows 和 macOS 相同。
6. 自己解决不了、需要开发者看时，**先征得用户同意**，再运行 `.\m7a.exe --report <运行编号> --json`：会上传这次运行的日志、电脑信息和出错截图（已在本机脱敏）。用户不想发截图就加 `--report-no-frames`，用户想补充的情况用 `--report-note "..."` 传。把返回的 `code`（诊断编号）告诉用户，说明如需反馈带上这个编号即可，不要主动指定去哪里反馈。`already: true` 表示这次运行之前上报过，`code` 是当时的编号。`ok: false` 时看 `error`：`network` 检查网络，`limit` 等 `retry_after` 秒后再试，`running` 等运行结束，`missing` 核对运行编号，`clock` 请用户打开系统的自动设置时间；其他情况请用户在图形界面「设置 → 数据与备份」导出排查包，上传到 GitHub Issues。

## 8. 更新与其他

- 更新小助手：
  - **Windows**：运行 `.\m7a.exe app_update` 或在图形界面检查更新；不要用完整包直接覆盖未备份的旧目录。
  - **macOS 安装版（`.app`）**：支持应用内自动更新（GitHub / Mirror 酱双渠道）及命令行 `"/Applications/March7th Assistant.app/Contents/MacOS/m7a" app_update`（若安装目录需要管理员权限，请在图形界面内更新以弹出系统授权框）；也可手动下载兼容的 `March7thAssistant_full_macos_arm64.dmg`，关闭小助手后拖入「应用程序」替换原 `.app`（用户数据单独保存在 `~/Library/Application Support/March7thAssistant/userdata`，升级不会丢失）。源码运行暂不支持 `app_update`。
- 这份说明复制到技能目录后，小助手启动时会自动更新副本，不需要你处理。`--status` 的 `agent_skill_copies` 列出各副本的状态：`updated` 表示刚更新过，重新读一遍再继续；`modified` 表示副本被改过，不会自动覆盖，由用户决定是否换成随包版本。
- 这里写的与 `--help` 或实际行为不符时，以 `--status` 的 `agent_skill` 指向的随包说明为准。
- 打开图形界面：Windows 运行 `March7th Launcher.exe`（会弹 UAC）；macOS 运行 `open -a "March7th Assistant"` 或直接从「应用程序」打开「三月七小助手」。
- Mirror酱 是可选的付费下载加速（支持项目维护，支持 Windows 与 macOS 安装版自动更新），只在 GitHub 下载困难时提及，不要索要或代填 CDK。
