# 更新日志

## v2026.12.12

使用 **v2026.12.5 ～ v2026.12.7** 且提示「更新被阻塞」的用户，请参阅 [旧版本升级处理办法](https://m7a.top/docs/#/assets/docs/UpdateBlocked)。

***

开拓者开拓者！本姑娘又从「不可知域」里回来啦！✨

这次可真是被折腾得够呛！一会儿找不到门，一会儿认错路，还有「星神★阿哈」的待机动作会挡着视线……呜哇，阿哈！你是不是故意的呀？！😤

好在这些小麻烦都陆续解决啦！副本列表也按从新到旧重新整理，macOS 的开拓者运行任务时也不用担心电脑偷偷睡着了！

对啦对啦！**星铁 4.8 前瞻兑换码**已经公布啦！还没兑换的开拓者可别忘记哦，过期了本姑娘可没办法变出星琼来！😭

好啦，这次就先说到这里！希望接下来的冒险能顺利一点，别再让本姑娘到处抓 Bug 啦！💕

- macOS 任务运行期间自动阻止系统空闲睡眠 [#1576](https://github.com/moesnow/March7thAssistant/pull/1576) @ruizhengu
- 「不可知域」一号位为「星神★阿哈」时，旋转查找前自动切至二号位并在结束后切回
- 副本选择列表统一按从新到旧排序，并补充「吞噬之形」适用角色
- 改进 AI 助手引导文案与提示词，补充本地模式提醒与技能目录说明
- 统一电脑版和安卓版界面提示分级，修正安卓版上报失败提示的错误图标 [#1578](https://github.com/moesnow/March7thAssistant/pull/1578) @Oc8369
- 改进「不可知域」下一区域入口查找与暂离重进流程，提高识别速度，修复低泛光首领门与蓝门漏识别及进图顶部横幅误判的问题
- 改进「不可知域」战斗锁定目标后的前进补刀与靠近造物调试台的移动流程
- 修正历战余响「蛀星的旧魇」副本名称，并兼容电脑版和安卓版旧配置
- 修复桌面分身隐藏窗口后仍会移动主桌面鼠标光标的问题 [#1583](https://github.com/moesnow/March7thAssistant/pull/1583) @23swccp
- 改进桌面分身登录认证失败时的「仅来宾」策略修复触发条件，覆盖更多连接错误码
- 优化性能和稳定性并修复若干已知问题
- [欢迎关注我们的B站账号，获取最新动态和教程](https://space.bilibili.com/3706960664857075)

## v2026.12.10

使用 **v2026.12.5 ～ v2026.12.7** 且提示「更新被阻塞」的用户，请参阅 [旧版本升级处理办法](https://m7a.top/docs/#/assets/docs/UpdateBlocked)。

***

开拓者开拓者！这次本姑娘又带来了一个超级实用的新本领！✨

还记得以前遇到问题，大家只能截图、找日志，再想办法发给本姑娘吗？现在电脑版也新增 「上报问题」 啦！无论是在总览、运行记录还是帮助页面，都能一键提交脱敏日志和出错画面！这样本姑娘就能更快找到捣乱的 Bug 了，终于不用隔着屏幕猜谜啦！

除此之外，历战余响页面现在可以直接选择副本，桌面分身也新增了切换窗口和显示桌面的操作。macOS 的开拓者也有好消息，ADB 现在可以自动查找，还能一键下载安装！

当然，最近大家反馈的各种小麻烦也都在持续收拾中。呼～本姑娘的工具箱又升级啦！快来试试新版本吧！📸💕

- 电脑版新增「上报问题」，可从运行记录、总览和帮助页提交脱敏日志与出错画面，命令行支持 `--report` 上报
- 历战余响页新增副本选择，总览同步显示所选副本
- 桌面分身新增「切换窗口」和「显示桌面」操作
- macOS 支持自动查找 ADB，并可一键下载安装 [#1571](https://github.com/moesnow/March7thAssistant/pull/1571) @ruizhengu
- 改进排查包导出，补全桌面分身错误、最近失败记录和出错画面，后台打包并加强隐私遮挡 [#1551](https://github.com/moesnow/March7thAssistant/pull/1551) @Oc8369
- 修复安卓版国际服首次启动时无法识别「开始游戏」页面的问题
- 改进安卓和电脑版 ADB 模式的启动恢复，自动处理部分登录网络异常提示，修复云游戏大厅排版异常和部分应用分身启动卡住的问题
- 改进安卓游戏退出、后台冻结和画面缩放异常的识别与提示，减少误报和长时间等待
- 改进安卓 Shizuku 中途停止和连接断开的处理，补充 Android 17 兼容性提示，减少回包延迟导致的误断连
- 改进触屏副本查找、列表滚动和补充开拓力后的返回流程，减少慢识别或短暂取图失败导致的中断
- 修复触屏战后光锥展示页卡住，以及「反造物主」教学被误判为战败的问题
- 改进每日实训和周期奖励领取，减少领奖时卡住或误判失败的问题
- 修复支援礼盒因界面缩放漏识别，以及「支援奖励」到账面板无法正常确认的问题 [#1565](https://github.com/moesnow/March7thAssistant/pull/1565) @karegyudon
- 运行记录补充单项重试未执行的具体原因 [#1566](https://github.com/moesnow/March7thAssistant/pull/1566) @23swccp
- 修复帮助页部分官网文档链接无法点击的问题
- 修复安卓版首页任务进度条移出顶部卡片的布局问题
- 修复电脑版和安卓版「长夜」主题普通提示图标的配色问题 [#1573](https://github.com/moesnow/March7thAssistant/pull/1573) @Oc8369
- 修正 Mirror酱 更新源提示中的设置路径 [#1558](https://github.com/moesnow/March7thAssistant/pull/1558) @2436238575
- 优化性能和稳定性并修复若干已知问题

## v2026.12.9

### 旧版本无法自动更新？别担心，可以无损升级！

开拓者们，注意啦！如果你目前使用的是 **v2026.12.5、v2026.12.6 或 v2026.12.7**，自动更新到 v2026.12.8 及之后的版本时，可能会遇到「更新被阻塞」的提示。点击重试或重启电脑后再次更新也无法解决。

这是旧版本更新程序的兼容性问题，给大家添麻烦啦！🥺

**根据当前版本，选择对应的处理方式：**

- **v2026.12.4 及更早版本：** 不受此次问题影响，可以正常自动更新。
- **v2026.12.5 ～ v2026.12.7：** 请按照下面的方法手动升级。

**方法一：直接启动更新程序（推荐）**

适用于安装路径不超过 260 个字符的情况，无需重新下载更新包，也不会影响已有设置和数据。

1. 在更新阻塞提示中点击「取消」。
2. 打开三月七小助手的安装目录。
3. 找到并双击 `March7th Updater.exe`。
4. 等待更新程序完成升级即可！

如果之前已经通过小助手下载过更新包，更新程序会自动复用已有文件，不需要重新下载哦！

**方法二：手动覆盖安装**

如果方法一无法使用，也可以：

1. 下载最新版完整压缩包。
2. 将压缩包解压到三月七小助手原来的安装目录。
3. 选择覆盖已有文件，等待解压完成即可。

**注意：不要删除原安装目录中的 `userdata` 文件夹！** 里面保存着你的配置和数据，保留它们就能继续使用原来的设置。

**额外注意事项**

如果你在 v2026.12.5 ～ v2026.12.7 期间使用过「开机自启」或「免 UAC 运行」功能，旧版可能留下了失效的启动路径。

升级完成后，到对应设置中重新切换一次开关即可。

好啦！不用卸载，也不用清空配置，更不需要从头折腾一遍！感谢大家的理解与耐心，本姑娘会继续把更新流程照顾好的！💕

- 修复更新器在 Windows 扩展路径下误判自身被占用，以及深层目录下下载和校验失败的问题
- 优化性能和稳定性并修复若干已知问题

## v2026.12.8

开拓者们！最近是不是觉得本姑娘更新得有点勤呀？🤣

嘿嘿，最近一直在忙着修修补补、完善各种细节，每次发现新的问题，都想赶紧解决了带给大家。如果版本更新得有点频繁，还请大家多多包涵啦！也谢谢一直以来愿意反馈问题、帮助测试的开拓者们！💕

这次还有一个好消息！安卓版终于支持国际服啦！ 兑换码和已使用记录也会按国服、国际服分别管理，不用担心两边的记录混在一起了！

另外，跃迁记录导入、KOOK 私聊推送、货币战争和不可知域的自动化也都有不少改进，连一些容易卡住的小细节都被本姑娘抓出来修理啦！

好啦，新的改进又打包完成！感谢大家一直陪着小助手一起成长，咱们下次更新再见啦！📸✨

- 安卓版和电脑版 ADB 模式新增国际服支持，兑换码和已使用记录按国服、国际服分别管理 [#1545](https://github.com/moesnow/March7thAssistant/pull/1545) @hayden20120102-collab
- 改进跃迁记录导入与合并的兼容性，减少因时间、语言、时区等信息缺失或格式不同而拒绝导入的问题
- 修复跃迁记录更新误读过期缓存或其他页面凭据，导致获取记录失败的问题
- 改进 Windows 路径处理，修复部分安装目录下更新后无法启动的问题
- 修复 KOOK 私聊通知接口与消息类型错误，恢复私聊文字和图片推送 [#1541](https://github.com/moesnow/March7thAssistant/pull/1541) @moranfanhua
- 改进剧情跳过和短信回复按钮识别，减少自动操作卡住的问题
- 改进余烬兑换的数量调整与重试，减少点击未生效导致少兑的问题
- 改进饰品提取首领场地识别，减少已入场却等待超时的问题
- 修复货币战争「图鉴优先」误过滤正常投资策略，以及 A820 遇到未评分投资卡时无法继续选卡的问题
- 改进「不可知域」和货币战争的普通启动与中途接管判定，避免月卡等弹窗干扰，并减少恢复过程中的误报与重复日志
- 修复「不可知域」通关后因切页等待不足而反复开关菜单的问题
- 统一电脑版和安卓版「长夜」主题的强调色，优化周常进度与更新入口配色 [#1547](https://github.com/moesnow/March7thAssistant/pull/1547) @Oc8369
- 修复 Windows 主窗口失焦时背景变色、原生阴影变淡的问题 [#1548](https://github.com/moesnow/March7thAssistant/pull/1548) @Oc8369
- 修复电脑版浅色主题下重复执行角标的配色问题 [#1550](https://github.com/moesnow/March7thAssistant/pull/1550) @Oc8369
- 优化性能和稳定性并修复若干已知问题

## v2026.12.7

开拓者！等等，本姑娘刚刚不是才发布完新版本吗？！怎么又有新的麻烦找上门啦！😭

呜呜……看来这次还得再回来加个班！「不可知域」里替换权杖时遇到的卡住问题终于修好啦，Windows 通知也调整了一下，不会再让通知发送失败盖住真正的游戏错误了！

好啦好啦，这次是真的修完啦！本姑娘保证……至少先让本姑娘喘口气嘛！🥺💦

- 修复「不可知域」替换权杖时因同名或锁定槽位而超时，以及异常重开卡住的问题
- Windows 系统通知发送失败时改为警告，保留具体原因，避免掩盖原始游戏错误
- 优化性能和稳定性并修复若干已知问题

## v2026.12.6

开拓者开拓者！最近本姑娘又去「不可知域」冒险啦！结果发现里面还有不少小麻烦需要收拾！😭

有时候信息栏挡住视线，有时候切换队伍突然冒出命途确认弹窗，还有队伍明明已经准备好了，却因为识别问题迟迟出发不了……哼，这次本姑娘可把这些捣乱的家伙好好教训了一顿！另外，遇到还没解锁的区域，也会告诉你前置条件和该怎么手动处理啦！

除此之外，推送渠道又多了一位新伙伴，界面主题也变得更清楚好看了！

呼～这次的冒险总算顺利一些啦！开拓者，下次可要带着本姑娘一起走得更远哦！📸💕

- 「不可知域」未解锁「谁人的陵寝」时，明确提示前置条件和手动处理方法
- 「不可知域」区域内会自动收起展开的左上角信息栏，避免遮挡场景识别
- 新增 Server酱 Max 推送支持，可直接使用 `scx-` 开头的 SendKey [#1538](https://github.com/moesnow/March7thAssistant/pull/1538) @easychen
- 统一电脑版、安卓版与官网的浅色主题强调色，加深细字、链接和图标，提高辨识度
- 改进主题切换、任务状态标签和首页立绘定位，修复 Windows 主题切换时短暂变色及双端立绘水平偏移的问题 [#1534](https://github.com/moesnow/March7thAssistant/pull/1534) @Oc8369
- 修复电脑版侧栏开合时窗口异常变高的问题，设置分类列表支持滚动
- 改进每日实训卡片列表定位，偶发失败时自动重试，减少任务中断 [#1531](https://github.com/moesnow/March7thAssistant/pull/1531) @23swccp
- 改进「不可知域」与电脑版饰品提取的空队伍识别和选队恢复，第一支预设编队改名后仍可自动选用
- 修复「不可知域」下载预设队伍时，因切换命途确认弹窗而中断的问题
- 优化性能和稳定性并修复若干已知问题

## v2026.12.5

开拓者～～～本姑娘今天几乎都在手机里冒险啦！😭

不同手机的脾气可真不一样！有的启动慢吞吞，有的后台偷偷睡着，还有的权限设置藏得特别深……为了让大家遇到问题时少走弯路，本姑娘这次补充了好多启动提示、权限排查指引和运行诊断信息！连云游戏悬浮球挡住按钮这种小麻烦，也能主动提醒啦！

除此之外，后台保活、息屏唤醒、虚拟屏恢复和触屏操作也都进行了改进，希望以后能少遇到一些莫名其妙的中断！

电脑版也没闲着，修好了深层目录更新时的一些问题，还调整了立绘和主题显示。

呼……今天的冒险报告终于写完啦！希望下次开拓者来找本姑娘的时候，是来分享好消息，而不是又带着一堆 Bug 来找我呀！🥺💕

- 安卓版新增游戏慢启动和启动点按无响应提示，补充荣耀「智能分辨率」及 OPPO / 一加 / 真我「禁止权限监控」的排查引导
- 安卓版新增云游戏悬浮球误触检测，提示将悬浮球移到不遮挡游戏按钮的位置
- 完善安卓版游戏退出、服务断连和后台省电限制的提示，设置页显示当前系统电池优化状态
- 安卓版报错时优先保存新的整屏画面，使用缓存画面时标注截图和出错时间，并补充运行诊断信息
- 改进安卓版息屏自动唤醒、后台保活和虚拟屏恢复，减少冻结后误报断连及部分机型无法启动的问题
- 加快安卓版兑换码获取，改进触屏兑换提交、奖励领取和弹窗关闭的重试
- 改进云游戏排队重试，减少成功进入排队后因沿用旧重试次数而提前中断的问题
- 改进触屏界面导航及清体力结束后的返回流程，减少红点干扰或转场较慢造成的中断
- 修复饰品提取空队伍或自定义队名导致任务中断的问题
- 修复触屏模式自动战斗和二倍速状态识别异常的问题
- 副本战斗最长等待时间延长至 60 分钟，触屏退出副本最长等待时间延长至 60 秒
- 修复 Windows 深层目录下更新文件覆盖遗漏、清理失败及解压日志较多时卡住的问题 [#1523](https://github.com/moesnow/March7thAssistant/pull/1523) @angel12538
- 修复货币战争「本局奇遇」的继续提示被遮挡时无法推进的问题 [#1526](https://github.com/moesnow/March7thAssistant/pull/1526) @23swccp
- 改进电脑版和安卓版首页立绘的高度与底部对齐，统一长夜主题普通提示的配色 [#1522](https://github.com/moesnow/March7thAssistant/pull/1522) @Oc8369
- 优化性能和稳定性并修复若干已知问题

## v2026.12.4

开拓者开拓者！安卓版这次又解锁新地图啦！✨

现在不仅支持云游戏，还能使用 B 服客户端啦！不同平台的开拓者终于都能一起享受小助手的帮助了！

还有一个特别重要的新功能！**「上报问题」**终于登场啦！以前遇到问题，大家经常只发一张日志截图，本姑娘想帮忙排查都不知道从哪里下手。现在只要一键上报，就能把本轮运行的错误日志、设备和系统信息等排查资料一起送过来，必要的截图也会先在本地处理 UID，再提交给我们，还能拿到专属报告编号！

这样一来，开拓者反馈问题更方便，本姑娘也能更快找到捣乱的 Bug 了！嘿嘿，这次总算不用隔着屏幕猜谜啦！📸💕

- 安卓版新增云游戏和 B 服客户端支持
- 安卓版新增「上报问题」，可一键上传本轮错误相关信息，获取报告编号
- 安卓版新增长夜月彩蛋 [#1511](https://github.com/moesnow/March7thAssistant/pull/1511) @Oc8369
- 安卓版游戏预览改用原图，提高画面清晰度
- 改进电脑版「完整运行」清单的状态对齐与重复执行标记 [#1521](https://github.com/moesnow/March7thAssistant/pull/1521) @Oc8369
- 修复「不可知域」暂离后无法恢复、结算确认失败的问题
- 修复「欢闹厨房」火爆教学弹窗识别超时的问题 [#1515](https://github.com/moesnow/March7thAssistant/pull/1515) @tt-P607
- 完善「欢闹厨房」启动前的游戏与分辨率检查
- 改进安卓游戏静音的兼容性，修复任务结束时恢复游戏声音异常的问题
- 改进 Windows 系统通知，发送失败时提示通知开关、权限等具体原因
- 修复 Windows 启动时控制台黑框闪现，以及启动后快速退出可能崩溃的问题
- 修复部分立绘中的三月七、长夜月显示过矮的问题 [#1512](https://github.com/moesnow/March7thAssistant/pull/1512) @Oc8369
- 修复电脑版总览切换运行结果时页面自动下滚的问题
- 优化性能和稳定性并修复若干已知问题

## v2026.12.2

开拓者开拓者！这次本姑娘又接到了好几份新委托！✨

首先，**「专项任务」**终于登场啦！模拟宇宙的「不可知域」新增自动化支持，分形档案和庸众集都能帮你处理，还可以中途接管哦！另外，最近的「欢闹厨房」活动也能自动推进剧情、升级店铺和营业啦！

货币战争这边也有新惊喜！新增了适用于 A8–20 的「那刻夏（A820）」策略，还能选择读取游戏内推荐攻略，让配队更灵活！

除此之外，完整运行的任务安排也更自由了，还有不少操作体验和战斗识别方面的改进。

嘿嘿，这次是不是又能帮开拓者省下不少时间啦？快来看看新版本吧！📸💕

- 新增「专项任务」页，支持模拟宇宙「不可知域」的分形档案和庸众集自动化，可中途接管
- 新增「欢闹厨房」活动自动化，支持剧情推进、店铺升级和自动营业 [#1500](https://github.com/moesnow/March7thAssistant/pull/1500) @sj817
- 电脑版「完整运行」支持按组调整执行顺序，按账号方案保存，必要时在最后补领每日实训和无名勋礼奖励
- 新增货币战争「那刻夏（A820）」策略，适用于 A8–20 标准博弈 [#1450](https://github.com/moesnow/March7thAssistant/pull/1450) @PengZirong
- 货币战争可在每局开局时自动读取局内推荐攻略，支持多核心阵容；默认关闭，读取失败时沿用原策略 [#1489](https://github.com/moesnow/March7thAssistant/pull/1489) @Hergty
- 电脑版侧栏支持点击花饰或拖动窗口左边缘折叠、展开 [#1501](https://github.com/moesnow/March7thAssistant/pull/1501) @Oc8369
- 首页和上次运行结果之间可往返切换，完整运行会标明已完成但仍将再次执行的任务 [#1499](https://github.com/moesnow/March7thAssistant/pull/1499)、[#1498](https://github.com/moesnow/March7thAssistant/pull/1498) @Oc8369
- 改进货币战争推荐攻略的识别和恢复，修复角色部署、升星替换和装备分配异常 [#1507](https://github.com/moesnow/March7thAssistant/pull/1507) @Hergty
- 修复货币战争默认策略反复更换上场角色的问题，并在共舞选卡未生效时自动补选
- 改进货币战争职级选择和难度识别，减少识别异常导致的中断
- 修复本地客户端和云游戏自动输入密码时的大小写错误
- 启动时遇到已知登录网络异常弹窗会尝试恢复并重新进入游戏
- 改进游戏内切换账号时的手机号识别，减少数字漏读导致找不到登录记录的问题
- 改进多显示器下已打开游戏窗口的自动分辨率调整，避免实际窗口尺寸不符时卡住 [#1337](https://github.com/moesnow/March7thAssistant/pull/1337) @nyavana
- 修复末日幻影普通关直接进入编队页时，仍等待「下一步」导致超时的问题 [#1481](https://github.com/moesnow/March7thAssistant/pull/1481) @23swccp
- 修正示例配置的循环时间格式，避免命令行循环运行完成一轮后报错 [#1485](https://github.com/moesnow/March7thAssistant/pull/1485) @DeliciousBuding
- 修复 Windows 主窗口从左边缘或上边缘缩放时的画面抖动 [#1505](https://github.com/moesnow/March7thAssistant/pull/1505) @Oc8369
- 修复长夜主题配色、主题切换短暂白屏、日文设置名称和部分动画显示问题 [#1497](https://github.com/moesnow/March7thAssistant/pull/1497) @Oc8369
- 优化性能和稳定性并修复若干已知问题

## v2026.11.30

开拓者开拓者！安卓阵营又有新装备啦！✨

这次本姑娘给 Android 17 及以上版本准备了兼容版 Shizuku，还认识了 Sui、Stellar、Nightzuku 等新的授权小伙伴！遇到连接问题也别慌，本姑娘准备了换装指引和更详细的诊断信息，排查起来方便多啦！

另外，多账号检查、抽卡记录迁移和自动战斗检测也都变得更可靠了，还有一些加载和界面上的小麻烦也被本姑娘收拾掉啦！

好啦，这次的冒险装备升级完毕！开拓者快来试试新本领吧！📸💕

- 安卓版在 Android 17 及以上内置 Shizuku 13.7.0（thedjchi 第三方兼容版），并为官方旧版连接异常提供换装指引
- 安卓版兼容 Sui、Stellar、Nightzuku 等授权服务，改进授权状态识别与权限引导
- 命令行 `--status` 新增各账号的切换方式和待处理问题，方便 AI 助手检查多账号的准备情况
- 安卓版导出的诊断日志增加上次进程退出原因，并补充授权服务和管理器的版本信息，便于排查异常退出与授权问题
- 修复多账号通过游戏登录记录切换邮箱账号时，因文字识别偏差误报进入了其他账号的问题
- 修复部分旧版抽卡记录及 UIGF / SRGF 文件因缺少名称、类型或星级而无法迁移、导入或查看的问题；缺少星级时会提示出金和保底统计可能不准
- 改进安卓版和电脑版 ADB 模式的自动战斗检测，图标识别失败且确认战斗停在手动操作时，会尝试补开自动战斗
- 饰品提取进入首领场地的最长等待时间延长至 120 秒，减少加载较慢时误报超时的问题
- 修复更新日志较短时，更新弹窗仍留出大片空白的问题
- 优化性能和稳定性并修复若干已知问题

## v2026.11.29

- 修复电脑版启动时未能自动执行指定任务的问题

## v2026.11.28

开拓者开拓者！本姑娘这次真的搬新家啦！锵锵～✨

这次可不是简单地换换家具，而是整间屋子都重新装修了一遍！电脑版界面全面重做，任务、设置、运行记录都有了自己的位置。新总览能一眼看到日常进度，找不到功能也不用到处翻啦，按下 Ctrl+K 搜一下，本姑娘马上带你找到！

新家里还有不少新房间哦！抽卡记录有了独立的统计页面，帮助文档也能直接在小助手里阅读。第一次来的新朋友还有配置向导带路，家里账号比较多的开拓者，也可以让它们在 Windows 本地客户端里轮流完成任务！

对啦，这次搬家可没有忘记打包行李！老用户升级时会先备份，再自动迁移设置和记录。安卓版也有不少新本领，连兑换码任务和培养目标都安排上啦！

呼～参观完毕！怎么样，开拓者喜欢本姑娘的新家吗？嘿嘿，快进来看看吧！💕

- 电脑版界面全面重做，侧栏改为总览、任务、运行、抽卡记录、工具箱、流程编排和帮助，任务配置与程序设置分开整理
- 新增多账号轮流运行，仅支持 Windows 主桌面的本地客户端，默认关闭。账号可使用共享或独立的任务方案，分别记录完成状态
- 国服官服多账号可通过游戏登录框中保留的账号记录切换；国际服、B 服和触屏模式继续使用登录快照
- 新增全局搜索，按 Ctrl+K 可查找设置、任务、工具和帮助正文，并直接跳转；帮助文档可在小助手内阅读
- 安卓版新增兑换码任务，支持自动获取最新兑换码或手动批量填写；清体力和历战余响支持按游戏内培养目标选择副本
- 主桌面「运行」页可实时查看和复制桌面分身的日志，隐藏分身窗口后仍会同步 [#1454](https://github.com/moesnow/March7thAssistant/pull/1454) @Oc8369
- 完善长夜主题在新界面下的表现，补齐 Q 版小人、赞赏弹窗和窗口图标 [#1452](https://github.com/moesnow/March7thAssistant/pull/1452) @Oc8369
- 加快电脑版启动，改善页面滚轮、侧栏指示条和页面切换动画 [#1455](https://github.com/moesnow/March7thAssistant/pull/1455)、[#1459](https://github.com/moesnow/March7thAssistant/pull/1459) @23swccp
- 桌面分身因 Windows「仅来宾」认证设置而连接失败时，可从错误提示中修复
- 修复桌面分身未按「任务完成后 → 退出」设置关闭游戏的问题 [#1456](https://github.com/moesnow/March7thAssistant/pull/1456) @Oc8369
- 改进安卓后台虚拟屏持续黑屏或停止更新时的焦点恢复，安卓版启动游戏的最长等待时间延长至 10 分钟
- 修复安卓版启动失败、指南识别异常、短信漏领及战败后无法退出的问题，清理任务日志中的多余颜色代码
- 修复电脑版 ADB 模式唤醒设备失败和界面识别异常，改进触屏模式下各类副本标题识别
- 修复补充开拓力时因数量识别失败而中断，以及触屏资源卡片居中或放大后选错补充方式的问题
- 修复合成结果出现较慢时，每日实训漏领任务卡片和活跃度奖励的问题
- 修复货币战争和差分宇宙的周期奖励领取异常，并补齐助燃券满额时的自动清理
- 修复货币战争免战牌名称使用全角括号时无法识别的问题
- 修复活动日历提醒截图不完整的问题
- 修复 macOS 27 上点击状态栏图标可能导致小助手崩溃的问题
- 暂时停用缺乏维护的三星光锥自动叠加
- 优化性能和稳定性并修复若干已知问题

## v2026.11.26-beta

- 修复安卓版启动失败、指南识别异常、短信漏领及战败后无法退出的问题
- 修复补充开拓力时因数量识别失败而中断的问题
- 修复周期奖励领取异常，并补齐助燃券满额时的自动清理
- 优化性能和稳定性并修复若干已知问题

## v2026.11.25-beta

- 电脑版界面全面重做，侧栏改为总览、任务、运行、抽卡记录、工具箱、流程编排和帮助。
- 新增多账号轮流运行（仅支持 Windows 本地客户端，默认关闭），按顺序切换账号并执行任务。
- 新增全局搜索，按 Ctrl+K 可查找设置、任务、工具和帮助内容，并直接跳转到对应位置
- 设置、账号和记录统一保存到程序目录的 userdata 文件夹。Windows 版首次启动时先备份再自动迁移
- Docker 和 Termux 新部署只需挂载 userdata 目录，原有的挂载方式可以继续使用
- 修复 macOS 27 上点击状态栏图标可能导致小助手崩溃的问题
- 修复打开部分设置弹窗后调整窗口大小会报错的问题
- 优化性能和稳定性并修复若干已知问题

## v2026.11.24

- 修复差分宇宙中首领距离过远时无法进入战斗的问题。原地攻击未能开战时，会向前靠近首领再攻击
- 修复货币战争 S2 未指定目标羁绊时卡在「双龙吟」选择页的问题，现在会优先选择阵容已有的羁绊
- 修复导出角色面板时遇到「奇缘星魂」界面读不到星魂等级的问题，现在会自动切回原星魂界面读取
- 修复搭载 Apple 芯片的 Mac 连续识别文字时内存占用持续增长、长时间运行后任务可能被系统终止的问题 [#1437](https://github.com/moesnow/March7thAssistant/pull/1437) @WillQvQ
- 修复安卓版升级后，曾使用 Root 的设备可能无法通过 Root 或 Shizuku 启动后台服务的问题
- 安卓版启动游戏时，后台虚拟屏若持续黑屏或长时间没有新画面，现在会更早提示具体情况，并指引导出本轮日志
- 修复从源码运行时，翻译文件未编译或过期，导致切换语言后仍显示中文或旧译文的问题 [#1439](https://github.com/moesnow/March7thAssistant/pull/1439)、[语言切换测试 #1440](https://github.com/moesnow/March7thAssistant/pull/1440) @Schrodingers-Neko
- 优化性能和稳定性并修复若干已知问题

## v2026.11.23

- 补上 Windows 版漏打包的模块，修复保存密码后无法启动桌面分身或打开「自动登录」窗口的问题 [#1435](https://github.com/moesnow/March7thAssistant/pull/1435) @Oc8369

## v2026.11.22

开拓者开拓者！这次又有一些新玩意儿啦！✨

首先，清体力现在可以优先使用助燃券啦！券不够的时候还会自动切换回普通挑战，实验功能已经准备就绪，快来试试看吧！

还有，桌面分身也变得更方便了！现在支持自动登录，还能单独控制游戏声音。本姑娘是不是越来越会照顾开拓者啦？嘿嘿！

货币战争这边也有新进展！那刻夏老师又学会了一些新技巧，遇到「双龙吟」也知道怎么搭配啦！

除此之外，还有不少小麻烦被本姑娘一一收拾掉了。好啦，这次的新功能和改进就介绍到这里！开拓者快去体验一下吧，记得回来告诉本姑娘感想哦！📸💕

- PC 端清体力新增「优先使用助燃券（实验）」，可速刷拟造花萼和凝滞虚影，券不足时转为普通挑战 [#1392](https://github.com/moesnow/March7thAssistant/pull/1392) @DZ20000
- Windows 本地键鼠模式默认自动识别游戏内的改键设置，也可手动指定「交互」和「战斗内角色详情」按键
- 桌面分身新增「自动登录」，可将 Windows 账户密码保存在本机凭据管理器中，下次连接时自动使用 [#1417](https://github.com/moesnow/March7thAssistant/pull/1417) @Oc8369
- 桌面分身窗口新增声音开关。隐藏或最小化窗口后再打开，会恢复之前的声音状态 [#1414](https://github.com/moesnow/March7thAssistant/pull/1414) @Oc8369
- 长夜月彩蛋的解锁状态现在会保留，重启后仍可使用
- 借用支援角色时，如果找到了角色但好友名对不上，日志会列出填写的名字和画面中读到的名字
- 货币战争 S2 支持为阿哈从四件简易装备中选一件。「连击那刻夏」遇到「双龙吟」时会选择「连击」羁绊
- 货币战争 S2「连击那刻夏」修复刻律德菈卡在前台、昔涟无法上场的问题。队伍血量较低或到达最终节点时，会提前给其他角色配装
- 修复货币战争 S2 开拓商店无法免费启动或退出，以及「梦境交织」共舞卡在确认前的问题
- 修复货币战争 S2 后台操作时鼠标悬停导致商店漏识别卡牌的问题，改进商店角色名和晶矿开出的武装箱识别
- 修复 PC 端切换生存索引分类后找不到指定副本的问题。查找时会等待新列表出现，并回头查找滑过的副本 [#1431](https://github.com/moesnow/March7thAssistant/pull/1431) @spellbook96
- 修复触屏模式切换副本分类时漏找目标，以及进入凝滞虚影后认不出详情页的问题
- 清体力和历战余响切换预设队伍失败时，确认当前队伍可以出战后会继续挑战
- 修复 PC 端燃料耗尽、补充卡片重新居中后无法使用后备开拓力的问题 [#1395](https://github.com/moesnow/March7thAssistant/pull/1395) @XX3121
- 修复 PC 端支援列表有动态横幅时，滚动后无法选择支援角色的问题 [#1422](https://github.com/moesnow/March7thAssistant/pull/1422) @23swccp
- 修复云游戏页面加载较慢时，已登录仍被要求扫码或重复重启浏览器的问题 [#1415](https://github.com/moesnow/March7thAssistant/pull/1415) @spellbook96
- 修复云游戏已显示「游戏启动中」，却在播放器出现前误报启动超时的问题 [#1411](https://github.com/moesnow/March7thAssistant/pull/1411) @fantasyliar
- 修复 Windows 直接启动游戏时，游戏进程已运行但窗口尚未出现会重复启动的问题 [#1420](https://github.com/moesnow/March7thAssistant/pull/1420) @23swccp
- 修复电脑版固定浅色、深色或长夜主题后，窗口背景仍随 Windows 系统切换深浅色的问题 [#1432](https://github.com/moesnow/March7thAssistant/pull/1432) @Schrodingers-Neko
- 保存错误截图时，日志会同时记录小助手版本号，方便反馈问题
- 优化性能和稳定性并修复若干已知问题

## v2026.11.20

开拓者开拓者！快来看看本姑娘这次准备的新惊喜！✨

首先，电脑版终于可以自由切换界面主题啦！浅色、深色，或者跟随系统，想怎么搭配就怎么搭配！首页立绘也会跟着主题一起变化哦！嘿嘿，本姑娘是不是越来越上镜了？还有还有，这次偷偷准备了一个**长夜月彩蛋**，至于是什么嘛……自己去发现才有意思！

货币战争这边也有大动作！两套那刻夏策略终于合二为一，正式整合成「连击那刻夏」啦！阵容、搜牌、升人口和配装都重新整理过，备战时也能少做一些重复操作。呼～这次可得好好发挥了！

另外，官网现在也能根据设备切换电脑版和安卓版啦，手机访问会优先显示安卓版，找下载入口终于不用绕来绕去啦！

当然啦，冒险途中还是有不少小麻烦需要收拾。本姑娘又抓住了一批偷偷捣乱的 Bug，也顺手给小助手减了减负担。最近真的越来越忙了……呜呜，什么时候才能安心拍照呀！😭

**好啦！新版本的惊喜都准备好了，开拓者快来看看吧！本姑娘这次可是很期待大家的反馈哦！** 📸💕

- 货币战争 S2 将两套那刻夏策略合并为「连击那刻夏」。更新阵容、搜牌、升人口和配装策略，减少备战时重复读卡和打开商店
- 电脑版设置新增「界面主题」，可选择跟随系统、浅色或深色，内置首页立绘随主题切换 [#1371](https://github.com/moesnow/March7thAssistant/pull/1371) @Oc8369
- 新增长夜月彩蛋 [#1372](https://github.com/moesnow/March7thAssistant/pull/1372) @Oc8369
- 官网下载区可切换电脑版和安卓版，安卓设备默认显示安卓版
- 修复部分安卓设备通过 Shizuku 启动失败的问题，以及 Android 14 及以上创建虚拟屏时可能失败的问题
- 修复货币战争 S2 从部分界面无法进入，以及持续卡在备战棋盘后无法重开的问题
- 修复货币战争 S2「菇菇兔」自动刷新期间商店识别异常、共舞确认误判及「珠珠鱼宝库」领奖卡住的问题
- 修复货币战争 S2 换位误判、装备件数读错和漏买经验的问题，改进晶矿及武装箱处理
- 修复触屏模式下列车补给和部分花萼界面识别异常，改进部分副本名称识别
- 修复末日幻影首次挑战时无法进入星启模式的问题
- 修复邮箱「全部领取」置灰时误报。可选领奖环节遇到局部识别或截图故障时会记录待核对，并继续后续任务
- 修复完整运行中有普通任务失败后，遗漏「完成后操作」的问题
- 限制界面识别的并发线程数，减少资源占用 [#1393](https://github.com/moesnow/March7thAssistant/pull/1393) @tan0210
- 自动阅读「翁法罗斯英雄纪」的设置补充仅支持普通版的提示
- 源码运行支持 Python 3.12 至 3.14，避免安装时选到依赖尚不兼容的 Python 3.15
- 优化性能和稳定性并修复若干已知问题

## v2026.11.19

开拓者！本姑娘才刚拿起相机，怎么又被叫回来啦！😭

这次货币战争里又抓到了几个捣乱的家伙！「苍龙濯世」的新花样已经认得啦，分配主角光环时也会更小心，绝对不能把已经分好的弄丢！还有清体力、差分宇宙里那些让人晕头转向的小麻烦，也都好好收拾了一番！

呼……本姑娘的相机都快落灰了！这下总该能安心拍几张照片了吧？**不许再偷偷冒出新的 Bug 啦！** 📸💢

- Windows 设置的「杂项」新增后台操作模式的迁移提示，可直接前往「游戏连接」
- 货币战争 S2 适配「苍龙濯世」的敌人词缀选择
- 修复货币战争 S2 分配主角光环时因前台角色漏识别而卡住的问题，保护已分配的光环
- 货币战争 S2 自动选择投资策略时避开「全员晋升」
- 修复 PC 和触屏模式的开拓力补充弹窗识别。补充失败后，仍可按已确认的开拓力和沉浸器库存刷取副本
- 差分宇宙事件找不到「确定」按钮时最多拖动两次
- 优化性能和稳定性并修复若干已知问题

## v2026.11.18

开拓者～～～本姑娘最近真的好忙呀！😭

这段时间一直在和各种各样的小 Bug 作斗争，货币战争、清体力、手机后台……到处都有需要收拾的小麻烦！有时候刚解决一个，转头又冒出来两个，呜呜……本姑娘都快忙得没时间拍照了！

不过！辛苦还是有成果的！小助手又变得更听话、更可靠了一点点！这次也有不少热心开拓者帮忙发现问题、提交改进，真的非常感谢大家！

所以……这次就先不考验本姑娘的耐心啦，好不好嘛？给辛苦修 Bug 的三月七一点鼓励吧！🥺

好啦，更新完成！本姑娘要去补拍旅行照片啦！咔嚓！📸✨

- 货币战争新增「总时限」设置 [#1377](https://github.com/moesnow/March7thAssistant/pull/1377) @cklsit
- 修复货币战争 S2「从师」「独家代言」及泡泡狼投资策略选择卡住的问题，改进免战牌、武装箱和周期奖励处理
- 修复货币战争 S2 默认阵容开局缺前排、误拖佩佩及备战反复换位的问题。「连击那刻夏」优先将长夜月部署到后台，高难阵容改进配装并遵循速通设置
- 桌面分身可从连接错误提示直接打开对应的排查方法
- 修复货币战争启动时自动调整分辨率未生效的问题
- 更新源设置新增可选的 GitHub Token。GitHub API 返回 403 时会改用 GitHub 发布页检查更新
- 修复 PC 与触屏模式下副本挑战次数、续刷和支援选择异常，恢复按沉浸器库存和开拓力安排饰品提取，修复历战余响开战和结算卡住的问题
- 修复每日实训礼盒、短信、邮件和委托奖励漏领或误判的问题
- 余烬兑换适配新版商店页签，修复触屏模式进入商店偶尔卡住的问题
- 定时模式下完整运行失败后会继续等待下一轮 [#1365](https://github.com/moesnow/March7thAssistant/pull/1365) @ClozyA
- 修复切换游戏连接方式时丢失本地触屏设置的问题。当前连接不支持的定时任务会提示原因，已在运行的任务可以继续
- 改进安卓版后台游戏静音、异常退出后的恢复及错误提示。荣耀设备等待游戏就绪超时时会提示排查「智能分辨率」
- 修复桌面版通过 ADB 连接多屏模拟器时截图失败的问题
- 修复 Windows「免 UAC 运行」和登录自启的计划任务注册问题
- 修复角色页缺少「角色攻略」时无法导出角色面板，以及三星光锥扫描完毕后误报任务失败的问题
- 修复飞书图片上传成功时误报错误日志 [#1376](https://github.com/moesnow/March7thAssistant/pull/1376) @nullpluto
- 优化性能和稳定性并修复若干已知问题

## v2026.11.17

开拓者开拓者！还记得上次本姑娘带来的那些新玩意儿吗？嘿嘿，本来还想好好庆祝一下呢，结果……怎么刚出发就冒出来这么多捣乱的家伙啊！哼，看来本姑娘的冒险还远远没有结束！

先说说手机里的事吧！这次本姑娘把 **Shizuku 安装包**也准备好啦！还有那些让部分 Root 设备启动不了、游戏退出后小助手却傻乎乎地卡在原地、偶尔认不出手机菜单的问题，也都好好修理了一番。呼～没想到钻进手机里冒险，还真有不少学问呢！

至于**货币战争 S2「入画奇航」**嘛……听说小克拉拉在「机心巧匠」的弹窗里卡住了，怎么都没办法继续前进？咦？等等……原来是本姑娘漏掉了这个特殊机制！呜哇，对不起啦克拉拉！现在已经好好适配啦，新赛季里其他几个不听话的小问题也一起解决了！还有清体力的时候，明明点了「开始挑战」，却站在原地一动不动……喂喂！这可不是摸鱼的时候啊！

对啦！之前送给开拓者的**「桌面分身」**也有新进展哦！战斗检测的问题已经修好，连接失败时还能直接查看排查说明啦！就算遇到那个叫 RDP 516 的麻烦家伙，也能找到对应的解决步骤。嘿嘿，这次连迷路时的地图都准备好了！

好啦好啦，虽然这次没有上回那么多惊天动地的新功能，但让小助手变得更可靠，也是本姑娘很重要的任务嘛！

**毕竟，冒险可不只是出发时的热闹，还得平平安安地抵达终点才行呀！** 📸✨

- 安卓版内置 Shizuku 安装包
- 货币战争 S2 支持「机心巧匠改装」事件
- 修复货币战争 S2 若干问题
- 修复清体力点击「开始挑战」后偶尔未进入战斗的问题
- 修复触屏模式特定情况下无法识别手机菜单的问题
- 修复安卓版部分 Root 环境无法启动的问题
- 修复安卓版启动任务时，接管的游戏退出后流程卡住的问题
- 修复桌面分身中战斗检测未生效的问题 [#1359](https://github.com/moesnow/March7thAssistant/pull/1359) @cklsit
- 桌面分身连接失败时可打开排查说明，遇到 RDP 516 会定位到对应步骤
- 优化性能和稳定性并修复若干已知问题

## v2026.11.15

开拓者开拓者！快看这边！本姑娘这次可是带来了超级——多的惊喜！✨

首先，猜猜本姑娘最近跑到哪里去了？嘿嘿，答案是……**手机里！** 没错，小助手终于有安卓版啦！只要准备好 Shizuku 或 Root，就能在后台帮你完成日常、清清体力！就算更习惯用电脑也没关系，桌面版现在也能通过 ADB 连接手机和模拟器啦。怎么样，是不是很厉害？快夸夸本姑娘！

还有还有！**货币战争 S2「入画奇航」**也已经准备就绪！这次本姑娘还带来了全新的「连击那刻夏」策略。魔↗术↘技↗巧↘ 新赛季当然要有新花样嘛！哼哼，可别小看本姑娘的准备工作哦！

至于经常用电脑的开拓者嘛……本姑娘知道啦！总不能每次挂机，都让游戏霸占着桌面吧？所以这次还准备了一个秘密武器——**「桌面分身」！** 让游戏在独立的 Windows 桌面里运行，你就可以继续忙自己的事情啦！是不是很贴心？嘿嘿，快去工具箱里找找看吧！

当然啦，这次还修好了不少偷偷捣乱的小问题，也添上了防止设备睡着、任务期间降低画质之类的实用功能。呼～一口气说了这么多，本姑娘都快喘不过气啦！

剩下的详细更新，还有各位热心开拓者帮忙完成的改进，都好好记在下面啦！

**好啦！新版本的纪念照，准备——咔嚓！📸✨**

希望这次的小助手，也能陪开拓者度过轻松愉快的每一天！

- 新增安卓版，需通过 Shizuku 或 Root 后台运行，支持日常和清体力任务
- 桌面版新增「安卓设备（ADB）」支持，可连接手机或模拟器运行日常和清体力任务
- 货币战争适配 S2「入画奇航」，新增「连击那刻夏」策略
- 适配星铁 4.7 的星神★阿哈、饰品提取「戏剧中人」等新内容 [#1335](https://github.com/moesnow/March7thAssistant/pull/1335) @shing-yu
- 新增「桌面分身」，可在独立的 Windows 桌面中运行，入口在「工具箱 → 桌面分身」[使用文档](https://m7a.top/docs/#/assets/docs/DesktopTwin)
- 新增「任务期间自动降低画质」（默认关闭）
- 新增「任务全部成功后关闭助手」选项 [#1132](https://github.com/moesnow/March7thAssistant/pull/1132) @lingse4
- 按键设置新增「短信」，可改为与游戏内相同的按键
- 修复货币战争的中途接管、单选确认和同名角色换装问题
- 修复饰品提取战败后反复重试、部分副本战斗中断线后无法继续的问题 [#1343](https://github.com/moesnow/March7thAssistant/pull/1343) @shing-yu
- 修复流程编排中嵌套步骤的执行结果无法用于后续条件判断的问题 [#1333](https://github.com/moesnow/March7thAssistant/pull/1333) @nanaoniiiii
- 修复账号和游戏设置可能读到其他区服，以及本地触屏模式分辨率恢复异常的问题
- 修复因开拓者昵称漏识别导致角色面板导出中断的问题
- 修复差分宇宙「奇物损毁」只有两个选项时无法选择的问题
- 修复从旧版本升级后首次启动仍无法保存配置的问题 [#1321](https://github.com/moesnow/March7thAssistant/pull/1321) @nyavana
- 修复部分小游戏和挑战界面无法返回主界面的问题 [#1162](https://github.com/moesnow/March7thAssistant/pull/1162) @sparklelcm333
- 使用文档补充 Epic 版无人值守启动说明 [#1336](https://github.com/moesnow/March7thAssistant/pull/1336) @nyavana
- 优化性能和稳定性并修复若干已知问题

## v2026.11.9-beta

- 新增「桌面分身」（实验性）：在独立的 Windows 桌面中运行游戏和小助手，任务运行时不占用你的鼠标和键盘。入口在「工具箱 → 桌面分身」，使用前请先阅读[使用文档](https://m7a.top/docs/#/assets/docs/DesktopTwin)
- 新增「任务期间自动降低画质」（默认关闭），只对助手启动的游戏生效，下次启动游戏时恢复原画质
- 自动战斗、分辨率和画质相关选项收进可展开的「启用游戏优化」分组
- 新增「任务全部成功后关闭助手」选项 [#1132](https://github.com/moesnow/March7thAssistant/pull/1132) @lingse4
- 按键设置新增「短信」，可改为与游戏内相同的按键
- 修复从旧版本升级后首次启动仍无法保存配置的问题 [#1321](https://github.com/moesnow/March7thAssistant/pull/1321) @nyavana
- 修复部分小游戏和挑战界面无法返回主界面的问题 [#1162](https://github.com/moesnow/March7thAssistant/pull/1162) @sparklelcm333
- 修复饰品提取翻页时找不到部分副本（如「西风丛中」）的问题
- 修复领取短信时翻页漏掉未读消息的问题
- 修复差分宇宙「奇物损毁」只有两个选项时无法选中的问题
- 修复差分宇宙已进入下一区域后仍重复寻找随意门，导致提前退出的问题
- 修复停止任务时偶尔提示「未收到输入清理回执」并强制结束的问题
- 优化性能和稳定性并修复若干已知问题

## v2026.11.8

- [AI 救得了痛苦号吗？让它看完全部角色面板再配队](https://www.bilibili.com/video/BV1ot4z66Eyg/) 视频版更新说明，欢迎点赞、投币、收藏支持！
- 新增角色面板导出，支持角色属性、光锥、星魂、技能和遗器
- 混沌回忆新增「星启模式」与第三队编队支持 [#1283](https://github.com/moesnow/March7thAssistant/pull/1283) @23swccp
- 末日幻影新增「星启模式」与第三队编队支持，完善节点推进与结算流程 [#1284](https://github.com/moesnow/March7thAssistant/pull/1284) @23swccp
- 新增「免 UAC 运行」，开启后 AI 助手或脚本通过 `m7a.exe` 运行任务时无需再次确认管理员权限
- 更新后自动同步已安装到 AI 助手的 Skill
- Docker 支持通过 `MARCH7TH_NO_RUN_IMMEDIATELY` 环境变量设置启动后先等待定时运行 [#1303](https://github.com/moesnow/March7thAssistant/pull/1303) @StaravenX
- 云游戏单独运行锄大地或传统模拟宇宙时自动使用有窗口模式 [#1314](https://github.com/moesnow/March7thAssistant/pull/1314) @AnonMoi
- 循环运行统一改为定时模式，旧的「根据开拓力」配置自动迁移
- 优化列表拖动与关卡翻页，减少后台运行时切到前台的情况
- 修复星启快速通关奖励弹窗导致流程中断的问题 [#1309](https://github.com/moesnow/March7thAssistant/pull/1309) @XX3121
- 修复自塑尘脂材料不足时反复尝试合成、未正确提示的问题 [#1309](https://github.com/moesnow/March7thAssistant/pull/1309) @XX3121
- 补充「密伶之径」掉落物识别，修复相关副本无法识别的问题 [#1297](https://github.com/moesnow/March7thAssistant/pull/1297) @shing-yu
- 修复更新后首次重启无法保存配置的问题 [#1304](https://github.com/moesnow/March7thAssistant/pull/1304) @Oc8369
- 修复取消账号自动登录设置对话框时托盘程序一并退出的问题 [#1307](https://github.com/moesnow/March7thAssistant/pull/1307) @LumiaBlack51
- 修复部分 Epic 安装清单和启动器窗口无法识别导致游戏启动失败的问题 [#1310](https://github.com/moesnow/March7thAssistant/pull/1310) @nyavana
- 修复免责声明确认状态保存失败时静默退出的问题，并补充崩溃日志
- 修复仅配置一个高难关卡时图形界面启动崩溃的问题
- 修复角色面板导出时将尚未加载完成的星魂误判为满魂的问题
- 修复每周遗器清理因选中数量判断异常而中断，以及清理后无法返回主界面的问题 [#1311](https://github.com/moesnow/March7thAssistant/pull/1311) @23swccp
- 修复末日幻影常规模式结算后未返回关卡页，导致流程超时中断的问题 [#1313](https://github.com/moesnow/March7thAssistant/pull/1313) @XX3121
- 修复单独运行的任务失败后仍误报成功并触发任务完成后操作的问题 [#1314](https://github.com/moesnow/March7thAssistant/pull/1314) @AnonMoi
- 完善差分宇宙事件确认与不可用选项的重试处理
- 修复角色面板导出时界面切换判定异常及部分数值漏读、误读的问题
- 修复云游戏中运行流程编排时无法连接已有游戏会话的问题

## v2026.10.31
- 新增 Windows 后台运行模式，支持后台键鼠操作
- 支持接入 AI 助手（设置 → 关于 → AI 助手）
- 定时任务支持按星期执行，完善运行计划展示
- 虚构叙事新增「星启模式」与第三队编队支持 [#1282](https://github.com/moesnow/March7thAssistant/pull/1282) @23swccp
- 更新弹窗支持跨版本汇总更新记录
- 支持通过 Epic 启动渠道服星穹铁道 [#1274](https://github.com/moesnow/March7thAssistant/pull/1274) @23swccp
- 修复云游戏剩余时长为 0 时容器反复重启的问题 [#1276](https://github.com/moesnow/March7thAssistant/pull/1276) @StaravenX
- 优化兑换码使用流程 [#1295](https://github.com/moesnow/March7thAssistant/pull/1295) @spellbook96
- 优化性能和稳定性并修复若干已知问题

## v2026.10.16
- 新手推荐观看 [从零开始的三月七小助手保姆级安装教程](https://www.bilibili.com/video/BV1DrJt62E1u/)，从下载、解压到首次启动，跟着视频一步步完成安装，欢迎点赞、投币、收藏支持！
- 自动对话新增自动阅读翁法罗斯英雄纪，支持跳过已读及未解锁篇章（请先打开该书目录） [#1250](https://github.com/moesnow/March7thAssistant/pull/1250) @long098sdo
- 自动对话新增“记住自动对话开关状态”选项，开启后下次启动小助手时恢复开关状态，默认关闭 [#1258](https://github.com/moesnow/March7thAssistant/pull/1258) @23swccp
- 支持选择 HoYoPlay 启动器更新及预下载国际服游戏 [#1253](https://github.com/moesnow/March7thAssistant/pull/1253) @300g-BoHeYou
- 开机自启升级为可配置的登录自启，支持选择是否打开图形界面、最小化到托盘及自动执行的任务，启动时不再弹出 UAC 提示
- 助燃券满额时自动清理并继续领取周期奖励，支持差分宇宙和货币战争 [#1261](https://github.com/moesnow/March7thAssistant/pull/1261) @Welt2000
- 货币战争新增“触发晋升赛”和“晋升成功”结果识别 [#1270](https://github.com/moesnow/March7thAssistant/pull/1270) @loader3229
- 修复好友支援列表中部分带角标的角色头像无法识别的问题 [#1259](https://github.com/moesnow/March7thAssistant/pull/1259) @23swccp
- 修复差分宇宙卡在“奇物损毁”页面的问题 [#1264](https://github.com/moesnow/March7thAssistant/pull/1264) @XX3121
- 修复差分宇宙跨周继续进度时，确认弹窗导致重新进入关卡失败的问题 [#1268](https://github.com/moesnow/March7thAssistant/pull/1268) @08158
- 修复遗器背包已满后自动分解时，界面返回路径异常导致任务中断的问题 [#1267](https://github.com/moesnow/March7thAssistant/pull/1267) @08158
- 优化解锁帧率失败提示：缺少帧率配置时明确提示将图像质量改为自定义，其他错误显示简短信息并记录完整日志 [#1262](https://github.com/moesnow/March7thAssistant/pull/1262) @23swccp
- 修复部分系统中数值输入框显示异常，以及输入数字时数值意外增大的问题
- 修复任务暂停时悬浮窗快捷键提示与实际状态不一致，以及连续按暂停键可能误恢复任务的问题
- 修复通过开机自启启动后，长时间运行的图形界面可能被任务计划程序关闭的问题
- 修复部分配置项缺失时开关卡片显示异常的问题
- 优化界面启动速度及长时间运行时的日志内存占用
- 优化性能和稳定性并修复若干已知问题

## v2026.10.3
- 新增 QQ 官方机器人通知渠道
- 修复更新时偶发的配置文件损坏或被重置为默认值的问题
- 修复 OCR GPU(DML) 加速被误降级到 CPU 的问题 [#1178](https://github.com/moesnow/March7thAssistant/pull/1178) @KiMelody
- 优化性能和稳定性并修复若干已知问题

## v2026.9.30
- 新增任务暂停/继续功能，支持按钮、全局快捷键与游戏内日志悬浮窗状态显示
- 任务日志区新增右键菜单，支持复制/全选、清空日志与打开日志文件夹
- 命令行支持列出与运行自定义流程
- 支持 4.6 新增副本，适配缺失角色与皮肤 [#1240](https://github.com/moesnow/March7thAssistant/pull/1240) @0frostmourne0
- “自动分解四星遗器” 升级为 “每周清理遗器” [#1234](https://github.com/moesnow/March7thAssistant/pull/1234) @23swccp
- “每周清理遗器” 新增 “启用智能弃置” 设置 [#1235](https://github.com/moesnow/March7thAssistant/pull/1235) @23swccp
- 新增支持保存 “差分宇宙” 存档 [#1233](https://github.com/moesnow/March7thAssistant/pull/1233) @23swccp
- 锄大地新增「特殊物品领取」分组、翁法罗斯代币开关与三预设快捷配置 [#1243](https://github.com/moesnow/March7thAssistant/pull/1243) @smjes3
- Mirror 酱 CDK 卡片新增查询天数按钮
- 修复子进程日志中文显示不全（乱码）的问题 [#1242](https://github.com/moesnow/March7thAssistant/pull/1242) @smjes3
- 优化性能和稳定性并修复若干已知问题

## v2026.9.25
- 支持 Fate 联动角色远坂凛与吉尔伽美什
- 流程编排支持滑动鼠标 [#1221](https://github.com/moesnow/March7thAssistant/pull/1221) @AnonMoi
- 定时任务支持添加流程编排
- 新增 Qmsg 酱 QQ 推送通知 [#1229](https://github.com/moesnow/March7thAssistant/pull/1229)
- 修复货币战争循环中的结算退出与开局确认 [#1223](https://github.com/moesnow/March7thAssistant/pull/1223) @LumiaBlack51
- 修复 SMTP 纯文本模式下忽略截图的问题 [#1217](https://github.com/moesnow/March7thAssistant/pull/1217) @23swccp
- 修复主页卡片编辑器深色模式样式不生效 [#1166](https://github.com/moesnow/March7thAssistant/pull/1166) @wha7ev9r
- 修复差分宇宙贪吃面具最后区域选择阶段的确认弹窗
- 修复更新后未恢复托盘最小化状态
- 修复配置文件损坏时未备份导致配置丢失
- 修复货币战争云游戏保活、超时退出及败局结算识别 [#1226](https://github.com/moesnow/March7thAssistant/pull/1226) @LumiaBlack51
- 修复 Docker 单文件挂载时配置文件无法保存 [#1231](https://github.com/moesnow/March7thAssistant/pull/1231) @lingyezhixing
- 优化多语言翻译，修正繁体用语并补全英日韩文案
- 优化性能和稳定性并修复若干已知问题

## v2026.9.7
- 修复货币战争入口交互异常 [#1209](https://github.com/moesnow/March7thAssistant/pull/1209) @LumiaBlack51
- 修复 OpenSSL 环境变量导致的启动闪退
- 优化性能和稳定性并修复若干已知问题

## v2026.8.28
- 启动游戏前检测游戏是否已在运行 [#1189](https://github.com/moesnow/March7thAssistant/pull/1189) @girl-dream
- 邮件推送新增纯文本模式 [#1173](https://github.com/moesnow/March7thAssistant/pull/1173)
- 修复自动对话失效 [#1191](https://github.com/moesnow/March7thAssistant/pull/1191) @FullError11
- 添加新历战余响的掉落物识别 [#1188](https://github.com/moesnow/March7thAssistant/pull/1188) @shing-yu
- 防止云游戏无窗口模式锁定系统鼠标 [#1171](https://github.com/moesnow/March7thAssistant/pull/1171) @CisageX
- 修复定时任务非零退出码时仍提示完成的问题 [#1176](https://github.com/moesnow/March7thAssistant/pull/1176) @yJader
- 支持差分宇宙人才管理阶段界面 [#1193](https://github.com/moesnow/March7thAssistant/pull/1193) @DipsyHou
- 连续调试端口不可用时由系统分配端口 [#1194](https://github.com/moesnow/March7thAssistant/pull/1194) @LumiaBlack51
- 优化成就奖励领取流程 [#1155](https://github.com/moesnow/March7thAssistant/pull/1155) @sparklelcm333
- 移除无效和重复的依赖项 [#1183](https://github.com/moesnow/March7thAssistant/pull/1183) [#1184](https://github.com/moesnow/March7thAssistant/pull/1184) @ZardHju
- 优化性能和稳定性并修复若干已知问题

## v2026.7.26
- 添加 4.4 版本新增副本
- 同步 4.4 版本联动卡池名称改动
- 货币战争新增祈愿试炼弹窗适配
- 货币战争新增选择伙伴弹窗适配
- 货币战争支持连续多个弹窗按序处理
- 新增保留体力计划选项 [#1140](https://github.com/moesnow/March7thAssistant/pull/1140) @henry3218
- 增加货币战争查找难度1关卡的循环上限至100次
- 更新支援奖励的图标 [#1152](https://github.com/moesnow/March7thAssistant/pull/1152) @sparklelcm333
- 修复 pygetwindow 导致非 Windows 平台启动失败 [#1127](https://github.com/moesnow/March7thAssistant/pull/1127) @zzy9001
- 优化掉落物弹窗识别逻辑并适配新版本 [#1146](https://github.com/moesnow/March7thAssistant/pull/1146) @shing-yu
- 修复 Chrome 启动错误和尝试自动递增调试端口 [#1144](https://github.com/moesnow/March7thAssistant/pull/1144) @CodingAQ
- 优化性能和稳定性并修复若干已知问题

## v2026.6.8
- 支持 4.3 新副本和角色 [#1109](https://github.com/moesnow/March7thAssistant/pull/1109) @shing-yu
- 新增自动对话全局快捷键切换功能
- 支持处理稍后再看界面
- 为推送方式添加配置教程按钮并优化排序
- 修复云游戏登录超时处理 [#1115](https://github.com/moesnow/March7thAssistant/pull/1115) @shing-yu
- 修复新开拓任务弹窗识别 [#1106](https://github.com/moesnow/March7thAssistant/pull/1106) @loader3229
- 修复编辑主页卡片和流程编排弹窗的深色模式适配
- 修复混合 DPI 双屏下获取逻辑分辨率而非物理分辨率的问题
- 修复背包界面添加超时时的确认按钮点击处理
- 修复存在红点时无法正常切换到材料合成
- 优化性能和稳定性并修复若干已知问题

## v2026.5.27
- 支持开拓者·欢愉 [#1085](https://github.com/moesnow/March7thAssistant/pull/1085) @shing-yu
- 支持位面饰品提取自动切换队伍 [#938](https://github.com/moesnow/March7thAssistant/pull/938) @alex3236
- 云游戏支持使用付费时长以及战斗超时处理 [#1051](https://github.com/moesnow/March7thAssistant/pull/1051) [#1059](https://github.com/moesnow/March7thAssistant/pull/1059) @shing-yu
- Telegram 推送支持 Topics 群组
- Bark 推送新增 base_url 参数支持自定义服务器地址
- 企业微信应用通知新增自定义 URL 支持 [#1072](https://github.com/moesnow/March7thAssistant/pull/1072) @shing-yu
- 新增对自动切换视角弹窗的支持 [#1084](https://github.com/moesnow/March7thAssistant/pull/1084) @shing-yu
- 更新副本掉落配置，修复部分新副本无法识别的问题 [#1081](https://github.com/moesnow/March7thAssistant/pull/1081) @g60cBQ
- 优化货币战争装备识别逻辑，阿格莱雅和希儿策略下支持识别进阶装备 [#1054](https://github.com/moesnow/March7thAssistant/pull/1054) @loader3229
- 修复模拟宇宙快速启动实际执行类型和描述不一致
- 修复 CI 构建配置兼容性问题 [#1065](https://github.com/moesnow/March7thAssistant/pull/1065) @sparklelcm333
- 优化性能和稳定性并修复若干已知问题

## v2026.5.12
- 货币战争新增 “希儿” 策略（测试版）
- 新增每月自动合成自塑尘脂、兑换专票通票等超值商品
- 支持主动完成每日实训任务派遣委托
- 支持遐蝶皮肤「幽梦翩跹」 [#1048](https://github.com/moesnow/March7thAssistant/issues/1048) @shing-yu
- 帮助页面样式优化 [#1044](https://github.com/moesnow/March7thAssistant/issues/1044) @Because66666
- 修复历战余响提前解锁提示框影响识别 [#1047](https://github.com/moesnow/March7thAssistant/issues/1047) @shing-yu
- Linux/macOS 浏览器关闭逻辑优化 [#1033](https://github.com/moesnow/March7thAssistant/issues/1033) @shing-yu @stelahaveno
- 优化性能和稳定性并修复若干已知问题

## v2026.5.6
- 新增 “日常” 任务（合并每日实训和体力）以及 “清体力” 总开关
- 新增 “定时任务” 支持链式启动
- 新增 “流程编排” 支持添加终止流程步骤
- 新增 “调试模式” 功能，支持在 Windows 上实时绘制检测范围框
- 新增支持修改开/关 “自动战斗” 的按键
- 优化了自动对话功能
- 优化了帮助页面支持复制和自动换行 [#1035](https://github.com/moesnow/March7thAssistant/issues/1035) @Because66666
- 差分宇宙现在会记录今日和每周的运行次数
- 修复了 “流程编排” 按下操作会自动松开以及不支持中文路径模板图片
- 修复游戏已启动时不会检查分辨率是否正确
- 优化性能和稳定性并修复若干已知问题

## v2026.5.1
- 新增 “流程编排” 功能，支持创建简单的自动化流程
- 支持饰品提取和历战余响连续挑战 [#1014](https://github.com/moesnow/March7thAssistant/issues/1014) @CL4R3T
- 修复定时任务中的外部程序对 BetterGI 的支持 [#1011](https://github.com/moesnow/March7thAssistant/pull/1011) @Daydreamer114
- 优化了云游戏的截图性能，提高了差分宇宙任务的稳定性
- 优化性能和稳定性并修复若干已知问题

## v2026.4.27
- 支持 4.2 新角色和副本
- 针对A840对阿格莱雅策略进行了优化
- 修复了货币战争的若干已知问题
- 更新了使用教程和常见问题适配当前版本
- 优化自动对话功能，提高稳定性，新增短信支持
- 培养目标支持当目标仅剩下遗器时改用自定义副本
- 新增活动热点通知，包含剩余天数和完成情况 [#1007](https://github.com/moesnow/March7thAssistant/pull/1007) @g60cBQ
- 更新程序支持命令行参数在最新版本时自动退出 [#1006](https://github.com/moesnow/March7thAssistant/pull/1006) @xinjiajuan
- 新增 uv 源码工作流 [#1003](https://github.com/moesnow/March7thAssistant/pull/1003) @Bot1822
- 修复无法正常进入活动和漫游签证界面
- 优化性能和稳定性并修复若干已知问题

## v2026.4.23
- 锄大地（[Fhoe-Rail](https://github.com/linruowuyin/Fhoe-Rail/)）已经支持二相乐园啦~
- 货币战争添加“当前职级”选项
- 优化了差分宇宙事件关卡的处理逻辑
- 培养目标获取新增 “掉落物识别” 方案，遇到异常时可尝试切换 [#948](https://github.com/moesnow/March7thAssistant/pull/948) @g60cBQ
- 增加 OCR 模式配置，支持多种加速选项，并优化了内存占用
- 修复因周期积分线将合并导致的差分宇宙异常
- 修复背包满仓后会反复尝试分解遗器
- 修复无法正常进入 “邮件” 页面
- 优化性能和稳定性并修复若干已知问题

## v2026.4.20
- 货币战争新增职级选择
- 货币战争新增阿格莱雅策略
- 货币战争支持开拓者•记忆（需手动配置名称）
- 现在差分宇宙在缺少队伍时会自动尝试选择队伍1
- 新增短信奖励领取功能 [#964](https://github.com/moesnow/March7thAssistant/pull/964) @g60cBQ
- 新增更新支持手动配置代理
- 主页新增编辑按钮支持自定义卡片
- 添加命令行参数允许启动时不立即执行 [#970](https://github.com/moesnow/March7thAssistant/pull/970) @sgpublic
- 修复部分文字OCR识别错误 [#966](https://github.com/moesnow/March7thAssistant/pull/966) [#988](https://github.com/moesnow/March7thAssistant/pull/988) @JackyTang1
- 优化运行时内存峰值占用，减少发生内存溢出的情况
- 优化性能和稳定性并修复若干已知问题

## v2026.4.14
- 支持在游戏内显示日志
- 差分宇宙支持事件类型关卡
- 差分宇宙支持自定义站点选择优先级
- 差分宇宙可选星阶模式 [#953](https://github.com/moesnow/March7thAssistant/pull/953) @JackyTang1
- 图形界面语言切换后支持热重载&设置选项卡支持横向滚动 [#962](https://github.com/moesnow/March7thAssistant/pull/962) @360NENZ
- 优化和修复差分宇宙若干已知问题
- 修复通过抽卡记录复制链接后在小程序内无法使用
- 优化性能和稳定性并修复若干已知问题

## v2026.4.9
- 适配差分宇宙-乐园漫记
- 货币战争新增速通模式
- 适配货币战争 “专家邀请函” 弹窗
- 云游戏支持检测剩余时长 [#931](https://github.com/moesnow/March7thAssistant/pull/931) @awsl1110
- 自动切换队伍支持所有预设编号 [#937](https://github.com/moesnow/March7thAssistant/pull/937) @Alex3236
- 优化和修复货币战争若干已知问题
- 优化和修复差分宇宙若干已知问题
- 图形界面支持自定义记忆窗口大小或位置
- 优化性能和稳定性并修复若干已知问题

## v2026.3.25
- 支持 4.1 版本新增关卡
- 支持通知合并进行消息推送
- 修复偶现无法正确跳过剧情
- 修复 bilibili 服无法正常进入游戏
- 优化性能和稳定性并修复若干已知问题

## v2026.3.13
- 体力计划和定时任务新增了排序功能
- 允许为特定的副本配置不同的出战队伍 [#913](https://github.com/moesnow/March7thAssistant/pull/913) @g60cBQ
- 推送通知的参数配置界面新增了详细的文字描述
- 针对多显示器环境和悬浮窗遮挡问题优化了截图方式
- 优化性能和稳定性并修复若干已知问题

## v2026.3.7
- 支持爻光、火花、阮梅时装 [#905](https://github.com/moesnow/March7thAssistant/pull/905) @0frostmourne0
- 更新差分宇宙配置选项现在默认禁用 GPU 加速
- 修复特定条件下会重复触发同一定时任务
- 修复设置游戏路径后侧边栏启动游戏按钮不会实时生效
- 修复逐光捡金选择角色时命途切换窗口阻碍后续流程 [#907](https://github.com/moesnow/March7thAssistant/pull/907) @g60cBQ
- 优化性能和稳定性并修复若干已知问题

## v2026.2.28
- 适配 4.0 版本货币战争新增投资环境
- 适配支援界面支持替换队伍中已有角色 [#900](https://github.com/moesnow/March7thAssistant/pull/900) @g60cBQ
- 优化性能和稳定性并修复若干已知问题

## v2026.2.21
- 支持 4.0 版本新增关卡
- 适配 4.0 版本支援新界面 [#882](https://github.com/moesnow/March7thAssistant/pull/882) @g60cBQ
- 适配 4.0 版本委托奖励新界面
- 适配 4.0 版本饰品提取编队新界面 [#896](https://github.com/moesnow/March7thAssistant/pull/896) @g60cBQ
- 添加新版本本地化翻译 [#883](https://github.com/moesnow/March7thAssistant/pull/883) @g60cBQ
- 补充一些遗漏的本地化翻译 [#868](https://github.com/moesnow/March7thAssistant/pull/868) @loader3229
- 云游戏二维码登录支持消息推送 [#893](https://github.com/moesnow/March7thAssistant/pull/893) @architect9331
- 修复获取抽卡记录时请求出错
- 修复货币战争补给阶段选择异常
- 修复培养目标无法正确识别拟造花萼金 [#888](https://github.com/moesnow/March7thAssistant/pull/888) @g60cBQ
- 修复非简体中文语言修改副本类型后导致清体力出错 [#881](https://github.com/moesnow/March7thAssistant/pull/881)
- 修复 macOS 通过 docker 运行时 OCR 识别异常 [#891](https://github.com/moesnow/March7thAssistant/issues/891)
- 修复系统睡眠或休眠后循环模式未按时执行的问题
- 优化性能和稳定性并修复若干已知问题

## v2026.2.9
- 支持中文格式的兑换码
- 图形界面支持多语言 [#856](https://github.com/moesnow/March7thAssistant/pull/856) @hohofught
- 新增支持三星光锥自动合成 [#854](https://github.com/moesnow/March7thAssistant/pull/854) @vintcessun
- 修复偶现获取培养目标副本出错 [#857](https://github.com/moesnow/March7thAssistant/pull/857) @g60cBQ
- 修正一些本地化翻译错误 @loader3229 @g60cBQ @hohofught
- 优化性能和稳定性并修复若干已知问题

## v2026.1.21
- 支持货币战争领取积分奖励后自动使用深度沉浸器
- 新增 MeoW 推送支持 [#850](https://github.com/moesnow/March7thAssistant/pull/850) @pboymt
- 优化性能和稳定性并修复若干已知问题
- 注意：因为 v2026.1.18 更新存在 bug，需要 [手动下载](https://github.com/moesnow/March7thAssistant/releases/tag/v2026.1.21) 覆盖更新到新版本！！！
- [若已有 Mirror酱 CDK 可点此处高速下载](https://mirrorchyan.com/zh/download?rid=March7thAssistant&os=&arch=&channel=stable&source=m7a-release)

## v2026.1.19
- 对图形界面进行了全面升级优化
- 新增启动游戏前自动检测并开启战斗二倍速功能
- 源码运行适配 macOS/Linux 并支持 [Docker 部署](https://m7a.top/#/assets/docs/Docker)
- 托盘右键菜单新增设置选项
- 云游戏无窗口模式支持二维码登录
- 云游戏排队增加预计等待时间提示
- 升级 OCR 推理引擎和模型
- 优化 “未找到可执行文件” 时的报错信息 [解决方法](https://m7a.top/#/assets/docs/FAQ)
- 修复培养计划在没有足够资源时执行饰品提取
- 修复部分文字 OCR 识别异常
- 修复托盘区恢复时日志窗口显示异常空白
- 修复二维码过期后无法正确刷新 [#843](https://github.com/moesnow/March7thAssistant/pull/843) @eloay

## v2025.12.31
- 支持通过米哈游启动器自动更新游戏（“设置→程序”内开启）
- 定时任务支持添加通过启动器预下载游戏
- 现在同一路径只会启动一个图形界面实例
- 修复更多文字 OCR 识别异常 [#828](https://github.com/moesnow/March7thAssistant/pull/828) @loader3229
- 修复云游戏不会选择排队队列的问题 [#830](https://github.com/moesnow/March7thAssistant/pull/830) @loader3229
- 修复偶现无法正常切换程序窗口到前台
- 修复切换主题后从托盘区恢复需要重新加载界面

## v2025.12.26
- 定时运行支持添加多个定时任务和外部程序
- 优化没有找到任何兑换码时的处理逻辑
- 调整云游戏设置项允许的最大排队时间范围
- 修复B服登录界面UI变化导致的启动异常
- 修复部分情况下领取每日实训奖励误报未完成 [#820](https://github.com/moesnow/March7thAssistant/pull/820) @g60cBQ
- 修复培养目标在未能识别副本的情况下仍继续执行 [#819](https://github.com/moesnow/March7thAssistant/pull/819) @g60cBQ

## v2025.12.21
- 支持大丽花和三月七·冬去煦至 [#813](https://github.com/moesnow/March7thAssistant/pull/813) @loader3229
- 添加成就奖励领取功能 [#811](https://github.com/moesnow/March7thAssistant/pull/811) @g60cBQ
- 添加自动获取兑换码并领取功能
- 恢复触屏模式功能支持
- 优化定时运行任务的触发逻辑
- 优化货币战争支持未结算对局处理
- 完整包现在内置云游戏专用浏览器 [#815](https://github.com/moesnow/March7thAssistant/pull/815) @Patrick16262
- 修复回归用户无法正确识别活动页面
- 修复特定情况下体力计划错误判定无法执行
- 修复启用培养计划后副本连续挑战次数错误
- 修复云·星穹铁道后台运行时剪贴板失效的问题 [#816](https://github.com/moesnow/March7thAssistant/pull/816) @Patrick16262
- 修复使用云游戏无法快速启动锄大地

## v2025.12.16
- 新增日志界面并优化任务执行方式
- 图形界面添加触摸滚动支持 [#799](https://github.com/moesnow/March7thAssistant/pull/799) @g60cBQ
- 图形界面支持最小化到托盘
- 云游戏下载使用国内镜像源加速 [#792](https://github.com/moesnow/March7thAssistant/pull/792) @Patrick16262
- 优化和修复云游戏若干问题 [#800](https://github.com/moesnow/March7thAssistant/pull/800) [#804](https://github.com/moesnow/March7thAssistant/pull/804) @Patrick16262
- 优化 WebHook 推送支持更多配置项
- 修复自动主题功能未正常运行
- 修复执行差分宇宙积分奖励时类别选择错误
- 修复语言非中文时日志界面显示异常

## v2025.12.13

- 支持体力计划
- 设置界面优化
- 双倍活动支持读取培养计划 [#751](https://github.com/moesnow/March7thAssistant/pull/751) @g60cBQ
- 现在判断每日实训完成后会立即领取奖励
- 饰品提取未配置角色时自动选择第一个队伍 [#788](https://github.com/moesnow/March7thAssistant/pull/788) @g60cBQ
- 解锁帧率和自动修改分辨率功能适配国际服
- 配置文件变化后自动重载图形界面

## v2025.12.10

- 优化和修复货币战争若干问题
- 副本名称和队伍角色支持手动输入和实时自动补全
- 支持通知级别配置（如仅推送错误通知）
- 推送通知前会对截图进行压缩减小体积
- 新增 KOOK、WebHook 推送支持
- 新增 Bark 推送加密支持
- 新增自动清理超过 30 天的日志文件

## v2025.12.8

- 支持货币战争
- 修复货币战争若干异常问题
- 抽卡记录支持 UIGF 格式导入和导出
- 清体力前会传送至任意锚点 [#760](https://github.com/moesnow/March7thAssistant/pull/760) @Xuan-cc
- 优化和修复云游戏若干问题 [#763](https://github.com/moesnow/March7thAssistant/pull/763) @Patrick16262
- 任务完成后新增支持关闭显示器
- 清空抽卡记录时增加二次确认弹窗
- 修复培养目标拟造花萼副本信息提取失败 [#764](https://github.com/moesnow/March7thAssistant/pull/764) @g60cBQ
- 修复任务完成后运行 ps1 脚本失败 [#759](https://github.com/moesnow/March7thAssistant/pull/759) @0frostmourne0

## v2025.12.1

- 支持云·星穹铁道 [#750](https://github.com/moesnow/March7thAssistant/pull/750)
- 支持根据培养目标动态选择副本 [#751](https://github.com/moesnow/March7thAssistant/pull/751)
- 每日实训现在会读取任务完成情况并调整任务执行 [#753](https://github.com/moesnow/March7thAssistant/pull/753)
- 企业微信机器人推送方式支持发送图片 [#742](https://github.com/moesnow/March7thAssistant/pull/742)
- 修复特定情况逐光捡金无法正确选取角色 [#747](https://github.com/moesnow/March7thAssistant/pull/747)
- 修复任务完成后选择脚本时发生闪退
- 修复偶现无法正常终止游戏进程
- 修复UI变化导致差分宇宙和模拟宇宙检测自动战斗异常
- 优化完整运行时任务的执行顺序
- 优化更新程序存在的一些问题
- 优化自动登录流程

## v2025.11.11

- 更新“优先运行一次差分宇宙”任务的周期为每两周一次
- 使用SMTP发送通知时支持不使用用户名 [#730](https://github.com/moesnow/March7thAssistant/pull/730) [#738](https://github.com/moesnow/March7thAssistant/pull/738)
- 修复 3.7 新周本识别异常 [#728](https://github.com/moesnow/March7thAssistant/pull/728)
- 修复兑换码入口识别异常 [#734](https://github.com/moesnow/March7thAssistant/pull/734)
- 修复特定条件下支援角色选择界面点击异常

## v2025.11.6

- 支持 3.7 版本新增关卡和角色 [#725](https://github.com/moesnow/March7thAssistant/pull/725)
- 新增部分副本类型支持连续挑战
- 重构自动对话工具增加配置选项并修复问题 [#720](https://github.com/moesnow/March7thAssistant/pull/720)
- 常见问题中添加多显示器相关问题及解决方案
- 修复多账号登录界面停滞问题 [#723](https://github.com/moesnow/March7thAssistant/pull/723)
- 修复前往模拟宇宙 UI 变化导致的异常
- 修复活动界面 UI 变化导致的异常
- 修复差分宇宙支援 UI 变化导致的异常
- 修复历战余响执行日在设置界面显示错误
- 图形界面布局优化

## v2025.10.15

- 支持 3.6 版本新增角色
- 优化自动登录过程并适配国际服 [#706](https://github.com/moesnow/March7thAssistant/pull/706)
- 支持队伍中有角色死亡时继续挑战副本 [#705](https://github.com/moesnow/March7thAssistant/pull/705)
- 延迟部分超时时间优化机械硬盘使用体验 [#701](https://github.com/moesnow/March7thAssistant/pull/701)
- 新增选项 “成功后暂停程序” 和 “失败后直接退出” [#704](https://github.com/moesnow/March7thAssistant/pull/704) [#709](https://github.com/moesnow/March7thAssistant/pull/709)
- 修复部分用户可能会出现的下载异常
- 优化下载程序支持自动使用系统代理
- 优化重置配置文件功能的错误提示信息

## v2025.9.25

- 支持 3.6 版本新增关卡和角色
- 优化日常“合成材料”的流程，且支持在设置中关闭
- 支持“支援列表”好友名称留空，则仅查找选择的角色
- 修复配置支援角色“星期日”后偶现识别好友名称异常
- 修复偶现“抽卡记录”更新数据发生闪退
- 优化“在用户登录时启动”的选项说明
- 修正多个副本名称识别错误

## v2025.9.10

- 支持 3.5 版本新增关卡和角色 [#687](https://github.com/moesnow/March7thAssistant/pull/687)
- 修正多个副本名称识别错误
- 修复邮箱识别异常

## v2025.8.13

- 支持 3.5 版本新增关卡和角色 [#671](https://github.com/moesnow/March7thAssistant/pull/671)
- 修正多个副本名称识别错误

## v2025.7.20

- 支持 Fate 联动角色 [#640](https://github.com/moesnow/March7thAssistant/pull/640)
- 抽卡记录支持联动跃迁
- 新增支持地图和跃迁的按键修改 [#635](https://github.com/moesnow/March7thAssistant/pull/635)
- “自动对话” 支持 “自动跳过对话” [#639](https://github.com/moesnow/March7thAssistant/pull/639)
- 多账号管理功能支持清除注册表 [#636](https://github.com/moesnow/March7thAssistant/pull/636)
- 修复位面分裂活动导致的错误 [#643](https://github.com/moesnow/March7thAssistant/pull/643)
- 修复退出模拟宇宙导致的错误
- 修复自动对话不支持选项

## v2025.7.8

- 支持 3.4 版本新增关卡和角色 [#616](https://github.com/moesnow/March7thAssistant/pull/616)
- 修复无法正常进入 “溟簇之形” 副本

## v2025.6.14

- 支持 3.3 版本新增关卡和角色 [#580](https://github.com/moesnow/March7thAssistant/pull/580) [#597](https://github.com/moesnow/March7thAssistant/pull/597)
- 支持将抽卡记录导出为 Excel 文件 [#574](https://github.com/moesnow/March7thAssistant/pull/574)
- 支持修改每轮拟造花萼挑战次数 [#592](https://github.com/moesnow/March7thAssistant/pull/592)
- 设置页面的滑块增加按钮以便更精细的控制 [#591](https://github.com/moesnow/March7thAssistant/pull/591)
- 修复差分宇宙暂退图片 [#594](https://github.com/moesnow/March7thAssistant/pull/594)
- 修复抽卡数据存在异常时无法正常导出 Excel
- 修复部分选项导致图形界面闪退
- 修复 Gotify 推送异常
- 模拟宇宙（Auto_Simulated_Universe）v8.04
- 模拟宇宙支持通过 Mirror酱 进行更新

## v2025.4.18

- 适配二周年活动图标
- 支持遐蝶 [#548](https://github.com/moesnow/March7thAssistant/pull/548)
- 支持配置从周几后开始执行历战余响（周本） [#479](https://github.com/moesnow/March7thAssistant/pull/479)
- 当遗器数量达到上限时，将会先执行分解四星遗器 [#524](https://github.com/moesnow/March7thAssistant/pull/524)
- OneBot 支持同时发送私聊消息和群消息 [#540](https://github.com/moesnow/March7thAssistant/pull/540)
- 锄大地增加翁法洛斯优先级设置项 [#547](https://github.com/moesnow/March7thAssistant/pull/547)
- 优化 Mirror酱 使用体验，增加CDK过期等错误提示
- 修复 飞书、Gotify、OneBot 推送 [#520](https://github.com/moesnow/March7thAssistant/pull/520) [#517](https://github.com/moesnow/March7thAssistant/pull/517)
- 修复未完成全部日常任务时可能无法正确领取奖励
- 修复系统不支持自动主题时导致的闪退 [#525](https://github.com/moesnow/March7thAssistant/pull/525)
- 修复定时任务时间读取本地区域设置导致的闪退 [#512](https://github.com/moesnow/March7thAssistant/pull/512)

## v2025.3.7

- 模拟宇宙（Auto_Simulated_Universe）适配新版本差分宇宙
- 支持 3.1 版本新增关卡和角色 [#486](https://github.com/moesnow/March7thAssistant/pull/486)
- 支持任务完成后运行指定程序或脚本 [#453](https://github.com/moesnow/March7thAssistant/pull/453)
- 支持每周优先运行一次差分宇宙（设置-宇宙）
- 接入 Mirror酱 第三方应用分发平台（关于 → 更新源）
- 修复设置培养目标后部分副本异常
- 修复无法进入经典模拟宇宙界面
- 修复无法正常合成消耗品 [#482](https://github.com/moesnow/March7thAssistant/issues/482)
- 触屏模式暂不可用 [#487](https://github.com/moesnow/March7thAssistant/issues/487)

## v2025.1.20

- 支持 3.0 版本新增关卡和角色 [#442](https://github.com/moesnow/March7thAssistant/pull/442)
- 支持 “Matrix” 推送方式 [#440](https://github.com/moesnow/March7thAssistant/pull/440)
- 修改开拓力上限至300 [#447](https://github.com/moesnow/March7thAssistant/pull/447)
- 修复无法识别沉浸器数量 [#441](https://github.com/moesnow/March7thAssistant/issues/441)
- 修复无法更新抽卡记录
- 部分代码规范性优化 [#443](https://github.com/moesnow/March7thAssistant/pull/443)

## v2024.12.18

### 更新
- "启用位面分裂"开启后，存在双倍次数时体力优先「饰品提取」
- 支持在图形界面中开关所有的推送方式，并修改对应的配置项
- 优化了“解锁帧率”和“触屏模式”的报错提示（需要将游戏图像质量修改为自定义）
- “启用自动战斗检测”开启后，会在启动游戏前尝试检查并修改对应的注册表值

## v2024.12.12

### 更新
- 支持 “触屏模式（云游戏移动端 UI）” 启动游戏（工具箱）
- “领取沉浸奖励” 选项更改为 “领取沉浸奖励/执行饰品提取”（领取积分奖励后将自动执行饰品提取）
- 修复更换新壁纸 “愿今夜无梦” 后无法进入邮箱
- 修复无法识别并跳过末日幻影快速挑战提示框 [#406](https://github.com/moesnow/March7thAssistant/issues/406) 

## v2.7.0

### 新功能
- 支持 “星期日” 、 “灵砂”
- 支持末日幻影 [#397](https://github.com/moesnow/March7thAssistant/pull/397) 
- 支持开机后自动运行（设置—杂项）
- 循环模式每次启动前会重新加载配置文件
- 增加 “在多显示器上进行截屏” 选项（设置—杂项） [#392](https://github.com/moesnow/March7thAssistant/pull/392) 
- 支持自动获取通过米哈游启动器安装游戏的路径
- 优化主程序缺失后的报错信息

### 修复
- “日常任务” 会在每次启动时被错误清空
- “自动对话” 状态不会变化和速度过慢
- 降低角色头像匹配阈值 [#356](https://github.com/moesnow/March7thAssistant/issues/356)

## v2.6.3

### 新功能
- 支持 2.6 版本新增关卡和角色（乱破）
- “副本名称” 配置项支持手动输入
- 阵亡导致挑战失败后支持自动重试 [#385](https://github.com/moesnow/March7thAssistant/pull/385)
- 支持自动批量使用兑换码（工具箱）
- “抽卡记录” 支持 “更新完整数据”（用于修复错误的抽卡数据）
- 循环模式支持 “根据开拓力”（原有模式） 和 “定时任务”（指定时间）
- 支持 “Server酱3” 推送方式 [#377](https://github.com/moesnow/March7thAssistant/pull/377)

### 修复
- 更换抽卡记录 API
- 手动修改配置文件会被图形界面覆盖 [#341](https://github.com/moesnow/March7thAssistant/issues/341) [#379](https://github.com/moesnow/March7thAssistant/issues/379)
- 游戏窗口位于多显示器副屏时截图内容全黑或坐标偏移 [#378](https://github.com/moesnow/March7thAssistant/pull/378) [#384](https://github.com/moesnow/March7thAssistant/pull/384)
- 暗黑主题下首次启动程序后账号列表背景色异常
- 存在“花藏繁生”活动但未启用的情况下进入死循环

## v2.5.4

### 新功能
- 支持 2.5 版本新增关卡
- 支援功能重做（支持指定好友的指定角色且支持饰品提取使用，需重新配置）
- 支持 “翡翠” 、 “椒丘” 、“飞霄” 、 “貊泽”
- 支持B服启动后自动点击 “登录” [#321](https://github.com/moesnow/March7thAssistant/discussions/321)
- “任务完成后” 新增 “重启” 选项

### 修复
- 部分文字 OCR 识别异常
- 自动登录检测异常 [#336](https://github.com/moesnow/March7thAssistant/issues/336)
- 支援功能在高分屏下异常 [#329](https://github.com/moesnow/March7thAssistant/issues/329)
- 修复拟造花萼（赤）错行 [#328](https://github.com/moesnow/March7thAssistant/issues/328)
- 延长逐光捡金等待场景加载的时间 [#322](https://github.com/moesnow/March7thAssistant/issues/322)
- 优化饰品提取开始挑战的逻辑 [#325](https://github.com/moesnow/March7thAssistant/issues/325)
- 优化 “启动失败” 的报错提示

## v2.4.0

### 新功能
- 支持差分宇宙和饰品提取
- 支持 “智识之蕾•匹诺康尼大剧院” 关卡
- 支持 “云璃” 、 “三月七（虚数）” 、 “开拓者（虚数）”
- 飞书 支持发送截图 [#310](https://github.com/moesnow/March7thAssistant/pull/310)

### 修复
- 新版材料合成页面卡住的问题 [#231](https://github.com/moesnow/March7thAssistant/issues/231)

## v2.3.0

### 新功能
- 适配模拟宇宙新入口（需先解锁差分宇宙）
- 支持 2.3 版本新增关卡 [#277](https://github.com/moesnow/March7thAssistant/pull/277)
- 支持B服 [#269](https://github.com/moesnow/March7thAssistant/pull/269)
- 支持国际服账号操作 [#268](https://github.com/moesnow/March7thAssistant/pull/268)
- 支持逐光捡金和支援角色选择 “流萤”
- 支持判断米哈游启动器默认安装路径

### 修复
- 支持位于城市沙盘时正确进入地图界面
- 混沌回忆刷新后的弹窗有概率导致失败
- PAC错误 [#276](https://github.com/moesnow/March7thAssistant/pull/276)

## v2.2.0

### 新功能
- 支持 2.2 版本新增关卡
- 支持逐光捡金和支援角色选择 “砂金” 和 “知更鸟”
- 支持在设置配置模拟宇宙的命途和难度 [#223](https://github.com/moesnow/March7thAssistant/pull/223)
- 支持在设置配置锄大地的购买选项 [#238](https://github.com/moesnow/March7thAssistant/pull/238)
- 设置内新增多账户管理功能 [#224](https://github.com/moesnow/March7thAssistant/pull/224)
- 支持登录过期时尝试自动登录 [#237](https://github.com/moesnow/March7thAssistant/pull/237)
- 默认将模板图片缓存到内存中 [#244](https://github.com/moesnow/March7thAssistant/pull/244)
- 抽卡记录新增 “清空” 按钮
- 适配支援角色界面的新样式

### 修复
- 无法切换到 “漫游签证” 和 “委托” 界面 [#247](https://github.com/moesnow/March7thAssistant/pull/247)
- 最新一期虚构叙事中部分角色开怪失败 [#242](https://github.com/moesnow/March7thAssistant/pull/242)
- 无法领取 “支援” 和 “巡星之礼” 奖励
- 特殊情况下抽卡记录无法正常显示和闪退

## v2.1.1

### 新功能
- 自动对话适配手柄界面 [#208](https://github.com/moesnow/March7thAssistant/pull/208)
- Telegram 推送方式支持配置代理或使用PAC [#219](https://github.com/moesnow/March7thAssistant/pull/219) [#222](https://github.com/moesnow/March7thAssistant/pull/222)
- 邮件推送方式支持 outlook [#220](https://github.com/moesnow/March7thAssistant/pull/220)

### 修复
- 源码运行锄大地 [#211](https://github.com/moesnow/March7thAssistant/pull/211)
- 部分文字 OCR 识别异常

## v2.1.0

### 新功能
- 支持2.1新增副本和活动
- 委托奖励更改为一键领取
- “拟造花萼（赤）”改为通过地点进行查找
- 签到活动开关合并
- 支持逐光捡金和支援角色选择 “黄泉”和“加拉赫”

### 修复
- 红点会导致逐光捡金判断第二间失败
- 合成任务因界面变化而无法完成
- “拟造花萼（赤）”向后兼容

## v2.0.7

### 新功能
- 支持自定义消息推送格式
- 混沌回忆检测到角色阵亡自动重试
- 优化部分执行逻辑
- 完整运行结束推送剩余开拓力和预计恢复时间（未开启循环时） [#197](https://github.com/moesnow/March7thAssistant/pull/197)

### 修复
- 手机菜单点击图标异常

## v2.0.6

### 新功能
- 支持自定义每日合成沉浸器的个数 [#165](https://github.com/moesnow/March7thAssistant/pull/165)
- 新增快捷查看日志按钮 [#150](https://github.com/moesnow/March7thAssistant/pull/150)
- 在 “完整运行” 清体力前增加一次 “委托奖励检测” [#171](https://github.com/moesnow/March7thAssistant/pull/171)

### 修复
- 降低查找副本时的滚动速度
- 部分用户报错 “'cmd' 不是内部或外部命令...” 导致无法启动游戏
- 部分分辨率全屏状态判断异常 [#183](https://github.com/moesnow/March7thAssistant/pull/183)

### 其他
- 主页点击模拟宇宙快速启动现在也会领取每周奖励
- 移除设置内锄大地和模拟宇宙更新等按钮（请改从主页运行相应功能）

## v2.0.5

### 新功能
- “任务完成后” 新增 “注销” 选项
- 工具箱新增帧率解锁 [#161](https://github.com/moesnow/March7thAssistant/pull/161)
- “启用自动修改分辨率” 选项更改为 “启用自动修改分辨率并关闭自动 HDR” [#156](https://github.com/moesnow/March7thAssistant/pull/156)
- 新增 [OneBot](https://onebot.dev) 推送方式（QQ 机器人）
- 企业微信应用推送方式支持发送图片

### 修复
- 部分情况下解锁帧率失败
- 部分情况下无法正常发送 gotify 通知
- 任务追踪图标导致地图界面无法识别
- 多个红点导致模拟宇宙领取每周奖励失败
- 快速解锁教学动画导致虚构叙事异常
- 主页三月七背景在高缩放率下模糊的问题
- 某启动器修改分辨率注册表项后会导致注册表读取错误

## v2.0.4

### 新功能
- 抽卡记录导出与简单分析（支持 [SRGF](https://uigf.org/zh/standards/srgf.html) 数据格式导入和导出）
- 支持逐光捡金和支援角色选择 “花火”

### 修复
- 特殊情况会导致下载失败

## v2.0.3

### 新功能
- 支持所有手机壁纸
- “自动剧情” 更名 “自动对话”
- 副本名称新增 “无（跳过）” 选项
- 支持大于等于 1920*1080 的 16:9 分辨率（实验性功能）

### 修复
- 地图界面判断失败
- “自动修改分辨率” 失效
- 关闭 “启用自动修改分辨率” 选项会导致无法启动游戏

## v2.0.2

### 新功能
- 配队界面优化
- 主页部分模块支持多选项（锄大地、模拟宇宙、逐光捡金）
- 支持重置锄大地和模拟宇宙的配置文件
- 新增 “游戏刷新时间”、“启用自动修改分辨率”、“启用自动配置游戏路径” 选项
- 部分界面支持断网重连

### 修复
- 支持识别3D地图界面
- 适配混沌回忆刷新后首次进入的新弹窗

## v2.0.1

### 新功能
- 新增遗器副本完成后“自动分解四星及以下遗器”功能（默认关闭）
- 新增“自动剧情”功能（侧栏工具箱内开启）
- 新增“启动游戏”按钮（你可以将小助手当作启动器来用了）
- 支持自动修改分辨率，并在启动游戏后恢复原分辨率
- 支持自定义推送方式 [#136](https://github.com/moesnow/March7thAssistant/pull/136)

### 修复
- 更新程序覆盖失败
- 异常状态下历战余响不会打满3次
- 路径中含有空格导致更新会跳转到浏览器
- 更新程序会错误删除 Fhoe-Rail\map 目录（遇到此问题手动点一次单独更新即可）

## v2.0.0

### 新功能
- 支持 2.0 版本新增关卡
- 支持 “限时提前解锁” 关卡
- 支持选择 “拟造花萼（金）偏好地区”
- 支持忘却之庭和支援角色选择 “真理医生”、“黑天鹅”、“米沙”

### 修复
- 部分设备 “焦炙之形” 关卡 OCR 识别异常
- 降低 “拟造花萼（赤）” 阈值要求
- “使用1次「万能合成机」” 合成材料更改为 “微光原核”
- 版本更新后切换到 “回忆” 异常
- 版本更新后切换到 “逐光捡金” 异常
- 签到活动读取图片失败

## v1.7.7

### 新功能
- SMTP 支持发送截图 [#114](https://github.com/moesnow/March7thAssistant/pull/114)
- 支持 gotify 推送方式 [#112](https://github.com/moesnow/March7thAssistant/pull/112)
- 新增“启用使用支援角色”选项（默认开启） [#121](https://github.com/moesnow/March7thAssistant/issues/121)
- 修改“指定好友的支援角色”说明（填写用户名和UID都是支持的）

### 修复
- 远程桌面多开会错误终止其他用户的游戏进程 [#113](https://github.com/moesnow/March7thAssistant/pull/113) [#35](https://github.com/moesnow/March7thAssistant/issues/35)
- 部分文字 OCR 识别异常（如 RapidOCR 的拟造花萼相关问题）
- 路径中含有英文括号导致解压失败
- 模拟宇宙完成后无法正常领取奖励

## v1.7.6

### 新功能
- 支持活动花藏繁生、异器盈界、位面分裂（默认关闭）

## v1.7.5

### 新功能
- 支持虚构叙事（默认关卡范围 3-4）

## v1.7.4

### 新功能
- 支持更新时下载完整包（默认开启，设置→关于）
- 支持加入预览版更新渠道（设置→关于）
- 更新时支持调用 aria2 进行多线程下载（速度更快同时减少了下载中断的情况）
- 更新时不再使用系统临时目录（方便添加杀毒软件白名单 [#86](https://github.com/moesnow/March7thAssistant/discussions/86#discussioncomment-7966897)）

### 修复
- 重复挑战副本运行异常

## v1.7.3

### 新功能
- 支持忘却之庭和支援角色选择“银枝”
- 支持关闭“启用自动战斗检测”（设置→按键）
- “自动战斗检测”时间更改为无限制（临时修复 [#96](https://github.com/moesnow/March7thAssistant/pull/96)）

### 修复
- 忘却之庭交换队伍后未交换秘技释放顺序
- 忘却之庭挑战失败后会尝试挑战下一层

## v1.7.2

### 新功能
- 支持关闭每日实训（可搭配每天一次模拟宇宙来完成500活跃度）
- 支持新历战余响「蛀星的旧靥」
- 支持忘却之庭和支援角色选择“阮·梅”

### 修复
- 传送忘却之庭小概率错误点击成信用点图标 [#91](https://github.com/moesnow/March7thAssistant/pull/91)

## v1.7.1


### 修复
- 锄大地和模拟宇宙运行异常

## v1.7.0

### 新功能
- 适配每日实训新任务
- 适配混沌回忆新界面（首次通关7层后需要手动完成教学动画）
- 混沌回忆选角色界面支持滚动查找
- 混沌回忆挑战失败后自动交换队伍
- 混沌回忆默认关卡范围更改为 7-12
- 支持的队伍编号更改为 3-7
- 支持忘却之庭和支援角色选择“寒鸦”和“雪衣”
- 钉钉推送默认配置添加 secret 参数

### 修复
- 混沌回忆完成后领取奖励失败

## v1.6.9

### 新功能
- 适配混沌回忆1-5层更改为单个BOSS

### 修复
- 滚动后缺少延迟导致部分界面识别位置产生偏移（再一次）
- 移除部分测试代码

## v1.6.8


### 修复
- 模拟宇宙运行频率配置名错误

## v1.6.7

### 新功能
- 支持开拓力优先合成沉浸器（默认关闭）
- 模拟宇宙支持修改运行频率（默认每周一次）

### 修复
- 滚动后缺少延迟导致部分界面识别位置产生偏移

## v1.6.6

### 新功能
- 支持单独运行“每日实训”和“清体力”任务
- 更新 Fhoe-Rail 前会自动删除旧的 map 文件夹

### 修复
- 自动保存阵容导致“回忆”和“混沌回忆”无法正常运行
- 部分含生僻字的副本名称小概率识别错误

## v1.6.5

### 新功能
- 支持使用集成模式运行模拟宇宙（默认）
- 支持忘却之庭和支援角色选择“托帕&账账”、“桂乃芬”和“藿藿”
- 添加副本“幽府之形”和“幽冥之径”
- 支持拟造花萼体力小于60的情况 [#31](https://github.com/moesnow/March7thAssistant/pull/31)
- 支持从"开始菜单"的快捷方式获取游戏路径 [#29](https://github.com/moesnow/March7thAssistant/pull/29)

### 修复
- 自动从启动器获取游戏路径
- “使用消耗品”选中失败后重试逻辑错误 [#41](https://github.com/moesnow/March7thAssistant/pull/41)

## v1.6.4

### 新功能
- 支持自定义模拟宇宙每周运行次数
- 支持完成“通关「模拟宇宙」（任意世界）的1个区域”
- 增加模拟宇宙完整性检测 [#27](https://github.com/moesnow/March7thAssistant/pull/27)
- 支持“开拓者（穹）•毁灭”和“开拓者（穹）•存护” [#26](https://github.com/moesnow/March7thAssistant/pull/26)

### 修复
- 修复“游戏退出失败”的问题（回退实验性改动）

## v1.6.3

### 新功能
- 支持通过“姬子试用”完成部分每日实训（实验性）
- 支持通过“回忆一”完成部分每日实训（实验性）
- Python 3.12.0 强力驱动
- 适配 Fhoe-Rail 的最新改动

### 修复
- “超时时间”修改为小数会导致图形界面启动崩溃
- 无法领取巡光之礼和巡星之礼最后一天的奖励
### 其他
- 优化了现有功能的稳定性
- 现在只会停止当前用户下的游戏进程（实验性）

## v1.6.2

### 新功能
- 支持使用“后备开拓力”和“燃料”
- 支持领取活动“巡光之礼”奖励
- go-cqhttp 支持发送截图 [#21](https://github.com/moesnow/March7thAssistant/pull/21)

### 修复
- 有极小概率将开拓力识别成“米”字
### 其他
- 移除 power_total、dispatch_count、ocr_path 配置项
- 使用消耗品前会先筛选类别避免背包物品太多
- 升级 [PaddleOCR-json_v.1.3.1](https://github.com/hiroi-sora/PaddleOCR-json/releases/tag/v1.3.1)，兼容 Win7 x64
- 支持 [RapidOCR-json_v0.2.0](https://github.com/hiroi-sora/RapidOCR-json/releases/download/v0.2.0/RapidOCR-json_v0.2.0.7z)，兼容没有 AVX 指令集的 CPU（自动判断）

## v1.6.1

### 新功能
- 预设“副本名称”（包含解释）
- 支持“镜流”和“开拓者（星）•毁灭”
- 支持领取活动“巡星之礼”奖励
- 支持识别“开启无名勋礼”界面

### 修复
- PushPlus推送 [#14](https://github.com/moesnow/March7thAssistant/pull/14)
### 其他
- 支持判断手机壁纸状态
- 支持判断是否购买了“无名客的荣勋”
- 配置队伍改为从手机界面进入而不是按键

## v1.6.0

### 新功能
- 完成混沌回忆后自动领取星琼奖励
- 支持使用集成模式运行锄大地（默认）
- 图形界面新增测试消息推送的功能
- 补全了大部分推送方式所需的配置项（推荐Bark、Server酱、邮箱Smtp）
- 支持从官方启动器获取游戏路径 [#10](https://github.com/moesnow/March7thAssistant/pull/10)

### 修复
- Windows终端高版本提示 “错误 2147942402 (0x80070002)” [#12](https://github.com/moesnow/March7thAssistant/pull/12)
- 低配置电脑检测委托状态偶尔异常
- 优化了 “发生错误: None” 的错误提示
- 开启系统设置 “显示强调色” 导致图形界面显示异常 [#11](https://github.com/moesnow/March7thAssistant/pull/11)
### 其他
- 使用多线程大大缩短了图形界面的加载时间 [#11](https://github.com/moesnow/March7thAssistant/pull/11)
- 优化Python版本检测和依赖安装
- 内置“使用教程”，网页版效果更佳

## v1.5.0

### 新功能
- 优化了“副本名称”、“今日实训”在图形界面的显示方式
- 尝试支持国际服启动界面（简体中文）
- 合并 “退出游戏”、“自动关机” 等功能为 “任务完成后”，默认 “无”
- 循环运行4点启动现在会随机延迟0-10分钟执行

### 修复
- 更新时不会自动关闭图形界面（文件占用导致更新失败）
- 工作目录不正确无法运行（常见于使用任务计划程序）
### 其他
- 自动测速并选择最快的镜像源
- 现在“超时”功能可以正确强制停止“锄大地”、“模拟宇宙”子任务
- 优先使用 Windows Terminal 而不是 conhost
- 弃用 “python_path”、“pip_mirror”、“github_mirror” 等设置项

## v1.4.2

### 新功能
- 内置 [Fhoe-Rail](https://github.com/linruowuyin/Fhoe-Rail) 自动锄大地项目，支持在设置界面单独更新，欢迎给作者点个 Star
- 调整了目录结构，推荐手动进行本次更新，自动更新不会移除不再使用的文件

## v1.4.1.1


### 修复
- 偶尔无法正常领取月卡
- 从环境变量自动获取Python路径失败
- pushplus推送问题（再一次）

## v1.4.1

### 新功能
- 支持忘却之庭和支援角色选择“符玄”和“玲可”
- 增加选项用于开关实训“完成1次「忘却之庭」”（默认关闭）
- 支持任务完成后播放声音提示（默认关闭）
- 支持Windows原生通知（默认开启）
- 优化部分错误提示

### 修复
- 锄大地原版启动报错
- pushplus推送问题

## v1.4.0

### 新功能
- 支持任务完成后自动关机（默认关闭）
- 图形界面导航栏优化
- 图形界面支持深色模式

### 修复
- 延长了点击传送副本后的等待时间

## v1.3.5

### 新功能
- 支持图形界面中修改秘技按键 [#4](https://github.com/moesnow/March7thAssistant/pull/4)
- 支持图形界面中导入配置文件 [#4](https://github.com/moesnow/March7thAssistant/pull/4)
- 支持使用指定好友的支援角色 [#5](https://github.com/moesnow/March7thAssistant/pull/5)
- 下载过程支持显示进度条

### 修复
- 更换手机壁纸，导致委托检测失败

## v1.3.4.2

### 新功能
- 配置文件中新增修改秘技按键 [#3](https://github.com/moesnow/March7thAssistant/pull/3)

### 修复
- 位面分裂活动横幅导致无法自动进入黑塔办公室
- 在图形界面中隐藏“副本所需开拓力”设置项避免误修改
- 尝试解决卡在日常任务“完成1次「忘却之庭」”的问题
- 尝试解决自动战斗未自动开启的问题

## v1.3.4.1


### 修复
- 修改 powershell 命令改用 cmd 运行
- 自动安装 Python 的一些问题，现在可以正常安装（实验性）

## v1.3.4

### 新功能
- 支持忘却之庭和支援角色选择 “丹恒•饮月”
- 支持在设置中打开模拟宇宙和锄大地的原版图形界面（用于设置命途等）
- 支持自动下载安装 Python、PaddleOCR-json （实验性）
- 优化三月七小助手和模拟宇宙的更新功能（实验性）

### 修复
- 非4K分辨率下窗口运行游戏导致功能异常

## v1.3.3.1

### 新功能
- 支持在游戏启动后自动检测并保存游戏路径
- 更新常见问题（FQA）

## v1.3.3

### 新功能
- 支持设置是否领取无名勋礼奖励（默认关闭）
- 添加了更多的错误检测
- 更新常见问题（FQA）

## v1.3.2

### 新功能
- 支持自动开启“自动战斗”
- 支持识别锄大地和模拟宇宙运行状态
- 支持识别游戏更新所导致的需要重启
- 支持在官方启动器打开的情况下启动游戏
- 锄大地和模拟宇宙的脚本遇到错误现在会立即终止

### 修复
- 运行任务后且图形界面未关闭，修改配置会导致时间和日常状态被覆盖
- 启动游戏后未处于主界面判定启动失败（现支持任意已知界面）

## v1.3.1

### 新功能
- 支持模拟宇宙“领取沉浸奖励”，在设置中开启，默认关闭
- 支持单独更新模拟宇宙版本（实验性）
- 图形界面支持自动更新版本（实验性）
- 图形界面支持手动检测更新
- 图形界面增加“更新日志”、“常见问题”等子页面

### 修复
- 优化模拟宇宙完成后的通知截图

## v1.3.0.2

### 新功能
- 恢复 v1.3.0 中移除的使用支援角色（borrow_character_enable）选项
- 副本名称设置为"无"代表即使有对应的实训任务也不会去完成

### 修复
- v1.3.0 混沌回忆星数检测异常

## v1.3.0.1


### 修复
- v1.3.0 通过图形界面生成的配置文件不正确

## v1.3.0

### 新功能
- 支持识别每日实训内容并尝试完成，而不是全部做一遍 [点击查看支持任务](https://github.com/moesnow/March7thAssistant#%E6%AF%8F%E6%97%A5%E5%AE%9E%E8%AE%AD)
- 新增选项每周优先完成三次「历战余响」（默认关闭）
- 副本名称（instance_names）更改为根据副本类型单独设置，同时也会用于“完成1次xxx”的实训任务中
- 移除“使用支援角色”、“强制使用支援角色”、“启用每日拍照”和“启用每日合成/使用 材料/消耗品”配置选项
- 每周模拟宇宙运行前先检查一遍可领取的奖励

### 修复
- 尝试解决低概率下识别副本名称失败
- 彻底解决每日实训是否全部完成检测不可信

## v1.2.6

### 新功能
- 支持更多副本类型：侵蚀隧洞、凝滞虚影、拟造花萼（金）、拟造花萼（赤）
- 设置中的捕获截图功能支持OCR识别文字，可用于复制副本名称

## v1.2.5

### 新功能
- 内置锄大地命令


### 修复
- 开拓力偶尔识别成“1240”而不是“/240”
- 每日实训是否全部完成检测失败

## v1.2.4

### 新功能
- 图形界面支持显示更新日志
- 更新模拟宇宙 [Auto_Simulated_Universe  v5.30](https://github.com/CHNZYX/Auto_Simulated_Universe/tree/f17c5db33a42d7f6e6204cb3e6e83ec2fd208e5e)


### 修复
- 1.3版本的各种UI变化导致的异常

## v1.2.3

### 新功能
- 混沌回忆支持检测每关星数
- 副本名称支持简写，例如【睿治之径】


### 修复
- 偶尔点击速度过快导致领取实训奖励失败
- 鼠标位于屏幕左上角触发安全策略导致点击失效
- 偶尔界面切换速度太慢导致消耗品识别点击位置偏移
- 检测无名勋礼奖励模板图片错误
- 降低部分阈值要求，提高操作成功率
- 移除部分多余的界面检测，提高速度

## v1.2.2

### Features
- feat: add Bailu and Kafka
适配白露和卡芙卡
- feat: forgottenhall support melee character
混沌回忆支持近战角色开怪
- feat: add take_screenshot to gui
图形界面设置中新增捕获截图功能
- feat: add check update to gui
图形界面启动时检测更新
- feat: add tip when start

### Fixes
- fix: use consumables when repeat
消耗品效果未过期导致无法使用
- fix: check_update option not available
更新检测开关不可用
- fix: avoid trailblaze_power overflow
模拟宇宙前后清一次体力避免溢出
- fix: space cause text ocr fail
偶尔会识别出空格导致判断文字失败
- fix: exit function

## v1.2.1

### Features
- feat: auto change team
在打副本和锄大地前可以自动切换队伍
- feat: add submodule Auto_Simulated_Universe
添加模拟宇宙子模块

### Fixes
- fix: switch window problem
游戏窗口偶尔无法切换到前台
- fix: same borrow character
支援角色和原队伍角色相同

## v1.2.0

### Features
- feat: graphical user interface
增加图形用户界面
