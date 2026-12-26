# Q 版三月七

三月七小助手项目自有的 Q 版形象，由项目作者提供。请勿换用游戏官方立绘或来源不明的图片。

| 文件 | 姿势 | 使用位置 |
|---|---|---|
| chibi_full.webp | 全身站立 | 问候区就绪、已停止，首次配置向导，关于页 |
| chibi_typing.webp | 敲电脑 | 问候区运行中 |
| chibi_wave.webp | 挥手 | 问候区今日全部完成，首次配置向导，关闭程序确认 |
| chibi_lost.webp | 拿地图发懵 | 问候区运行失败 |
| chibi_ok.webp | 探头比OK | 首次配置向导，账号页和运行记录为空 |
| overview/chibi_ok.webp | 全身比OK | 默认主题问候区「还差一步就能开始」 |
| chibi_camera.webp | 举相机 | 工具箱的游戏截图卡 |
| chibi_gift.webp | 抱礼盒 | 发现新版本、圣诞期间的关于页 |
| chibi_serious.webp | 认真 | 帮助页「没找到答案？」，首次配置向导，账号密码，启用多账号，免 UAC、后台模式、临时降低画质、关闭更新检测、模拟宇宙、触屏模式的确认 |
| chibi_search.webp | 放大镜 | 抽卡记录为空，搜索无结果，首次配置向导 |
| chibi_viewfinder.webp | 取景器 | 首次配置向导识别游戏路径 |
| chibi_cloud.webp | 云端 | 首次配置向导选云·星穹铁道时 |
| chibi_dizzy.webp | 眼花 | 连点 LOGO 或总览小人的提示 |
| chibi_later.webp | 下次一定 | 赞赏 |
| chibi_stamp.webp | 盖章 | 首次配置向导完成，数据已恢复、已导入 |
| chibi_startled.webp | 吓一跳 | 抽卡记录、流程导入导出失败 |
| chibi_box.webp | 抱纸箱 | 删除账号、清除登录信息，清空和替换抽卡记录，清空兑换码，删除定时计划和流程 |

用 alpha > 8 的内容范围向外留 6 个原图像素，以 LANCZOS 将长边缩至 512 px，保存带透明通道的 WebP（quality 88，method 6）。建议逻辑高度为问候区 170～200 px、空状态 220～250 px、对话框 96～120 px、帮助小卡约 100 px。

在仓库根目录用安装了 Pillow 的 Python 执行以下命令。原图名为表中「姿势」加 `.png`，长夜月的原图前面再加 `长夜月_`。默认主题原图目录中可附加 `全身比OK.png`，用于导出总览专图。

```powershell
python assets/scripts/prepare_mascot.py --source "D:\素材\Q版"
python assets/scripts/prepare_mascot.py --source "D:\素材\长夜月" --evernight
```

## 长夜月

`evernight/` 下的插画与默认主题的文件一一对应。同一张三月七插画出现在哪里，就在相同位置显示对应的长夜月。首次配置向导全程显示三月七。缺少对应插画的场景沿用默认图。

| 使用位置 | 原图文件名 | 相对于 `evernight/` 的输出 |
|---|---|---|
| 总览就绪、已停止、读取状态失败，关于页 | 长夜月_全身站立.png | chibi_full.webp |
| 任务运行中 | 长夜月_查看终端.png | chibi_typing.webp |
| 今天的任务都做完了，关闭窗口确认 | 长夜月_单手撑黑伞.png | chibi_wave.webp |
| 任务需要处理 | 长夜月_检查任务单.png | chibi_lost.webp |
| 还差一步就能开始（默认主题为全身比 OK） | 长夜月_托起忆灵.png | overview/chibi_ok.webp |
| 账号页与运行历史为空（两种主题均为半身构图） | 长夜月_半身手持空相框.png | chibi_ok.webp |
| 帮助侧栏提示，账号密码及设置确认 | 长夜月_帮助提示.png | chibi_serious.webp |
| 帮助搜索无结果，全局搜索初始和无结果，抽卡记录为空 | 长夜月_放大镜.png | chibi_search.webp |
| 工具箱的游戏截图卡 | 长夜月_举相机取景.png | chibi_camera.webp |
| 侧栏赞赏弹窗 | 长夜月_提裙致谢.png | chibi_later.webp |
| 发现新版本的横幅、圣诞期间的关于页 | 长夜月_递出礼盒.png | chibi_gift.webp |
| 删除账号、通知渠道、计划和流程，清除登录、兑换码，清空或替换抽卡记录 | 长夜月_收纳记忆匣.png | chibi_box.webp |
| 数据恢复或导入成功 | 长夜月_封存印记.png | chibi_stamp.webp |
| 抽卡记录或流程导入、导出失败 | 长夜月_察看断片.png | chibi_startled.webp |

长夜月的原图单独放在一个目录，可以只放要更新的几张；仍可用原来的文件名导出。若同一输出同时有新旧两张原图，以上表的原图为准。

## 圣诞外观

每年按设备当地时间，12 月 24 日零点启用，12 月 28 日零点恢复。装饰素材都在本地。桌面端的 [christmas](../christmas/) 目录保存帽子、横幅、侧栏雪花、帕姆冰晶、标题栏松枝和忆灵的透明雪层。Windows 的多尺寸 [运行图标](../../../logo/README.md) 单独存放。

帽子参考[小助手头像](https://space.bilibili.com/3706960664857075)，帕姆冰晶参考三月七的存护终结技。两者都由设计稿中的矢量图导出。帕姆原图保留完整亮度，仅在设置齿轮下方做局部淡化。忆灵雪层沿用原图画布，替换原画时需要同步校准。

桌面三张 `*-banner.webp` 是透明的三倍图，按 404 × 236 逻辑像素导出。上部 138 像素的灯串与挂饰靠顶绘制，下部 98 像素的雪晶与积雪靠底绘制。标准横幅高 188 像素，两层的透明区域会重叠 48 像素，文字换行时两层可以自然分开。

桌面端在 `app/common/mascot.py` 的 `_HATS` 中记录每个姿势的帽子位置，Android 端对应 `ChristmasArtwork.kt` 的 `hatPlacement`。前三个值是相对原图宽度的左边距、上边距和帽宽，最后一个值是绕帽子中心顺时针旋转的角度。全身和半身的 OK 图分别定位。Android 使用 `drawable-nodpi/christmas_*` 素材，横幅按手机人物区单独排版。

帮助卡片、搜索空页面、工具箱和更新提示按当前日期加载人偶，已打开的对话框和向导在跨日时刷新插画。Android 的就绪向导、空日志和筛选无结果页共用半身人偶。两端只装饰应用内的 Q 版角色，编队、支援使用的游戏头像和识别原图保持原样。

Windows 通知横幅和全局测试通知按发送日期选用三月七头像。[节日通知头像](../christmas/notification.png) 取自三月七圣诞图标内的 128 像素 PNG 图层，供需要独立图片路径的通知渠道使用。系统注册信息、通知用的开始菜单快捷方式和用户自定义的通知图标不变。
