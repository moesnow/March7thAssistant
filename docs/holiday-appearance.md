# 限定外观开发规范

先写[活动规则](#活动规则)，再为每个入口标明「本次接入」「沿用日常」或「后续接入」。

| 入口 | 采用日期 | 开发步骤 |
| --- | --- | --- |
| 桌面端 | 设备当地 | [素材](#客户端素材) · [登记](#客户端登记) |
| Android | 设备当地 | [登记](#客户端登记) · [交互](#刷新与交互) |
| 官网 | 访客当地 | [布局与交互](#官网外观) |
| 在线文档 | 访客当地 | [导航与阅读](#在线文档) |
| README | 上海（拟） | [五语换图](#readme-头像) |

[客户端测试](#客户端验证) · [联调](#跨入口验收) · [交付](#交付清单) · [维护规范](#如何更新规范)

> **先看目标分支。** 客户端登记示例需要 `HolidayDefinition`，网页示例需要 `website/holiday.js`。若目标分支尚未包含相应实现，先核对配套改动，再运行该节的示例和测试。客户端随版本发布，网页随站点部署。README 自动换图仍是候选方案。生日、春节和羊年变体仅用于演示接入方法。

## 活动规则

以下用圣诞外观示范。新活动以同一组标识、日期边界和预期结果为准，各入口按自己的时区取得日历日期。

| 要说明的内容 | 示例 |
| --- | --- |
| 稳定标识与变体 | `christmas`，无年度变体。文件名与查找逻辑不依赖译文 |
| 开始与结束 | 每年当地 12 月 24 日 00:00 启用，12 月 28 日 00:00 恢复。已解锁的官网车票保留到刷新 |
| 实际显示模式 | 浅色、深色各用三月七，长夜使用长夜月。跟随系统时按实际显示模式取图 |
| 展示位置 | 客户端总览、关于页、人偶和运行图标等。网页示例涉及官网、文档导航和错误页。单独确认 README 是否换图 |
| 验收日期 | 12 月 23 日至 28 日，检查进入、节期内跨日和退出 |

日期判断应能直接传入日期测试。用日常、零点前后和连续两天的结果写出期望值，避免修改系统时间。限定外观不改变游戏日、定时任务、编队头像、识别素材或 OCR。

- **变体先选节日，再选年份。** 例如春节从腊月廿三到正月十五，腊月廿三就应选即将迎来的生肖。用有出处的历表确定起止日期，覆盖大小月和闰年。双端逐年校验相同数据，超出支持年份时仅跳过该规则。
- **同一天只选一套外观。** 在该入口已启用的活动中按优先级选出一项，数值越大越优先。标识和优先级各自唯一。用相同的重叠、退出和恢复日期验证各入口，改变登记顺序不应改变结果。变体沿用所属活动的优先级。
- **比较完整的节日和变体标识。** 从一项活动切换到另一项时，两天都属于节日，单个布尔值无法表达变化。可用两项连续活动验证，也要覆盖休眠后直接跨节。

## 客户端素材

分别列出浅色、深色和长夜模式下每个位置使用的图。变体只覆盖有差异的部分。例如羊年可以替换帽子和挂饰，沿用通用春节横幅。任何模式下，隐藏横幅时都要同时撤掉挂饰和点击区域。

下表是现有模板的**源文件像素尺寸**。沿用同一绘制方式时可直接套用。更换画布比例时，一起校准挂点、裁切、点击范围和测试。

| 素材 | 桌面 Qt | Android Compose |
| --- | --- | --- |
| 浅色、深色、长夜横幅 | 各 1212 × 708 | 各 504 × 480 |
| 对应的独立挂饰，含吊线 | 各 180 × 234 | 各 120 × 132 |
| 人偶头饰 | 280 × 184 | 280 × 184 |
| 忆灵透明叠层 | folded 520 × 260、upright 248 × 248、wide 520 × 222 | folded 520 × 260、wide 520 × 222 |
| 侧栏、标题栏、设置齿轮装饰 | 96 × 96、552 × 152、176 × 176 | 无对应的独立装饰字段 |
| 普通及长夜头像 | 两枚多尺寸 ICO，通知另用 128 × 128 PNG | 两张 256 × 256 PNG，界面绘制圆角 |

**资源放置。** 桌面插图沿用 [圣诞目录](https://github.com/moesnow/March7thAssistant/tree/main/assets/app/images/christmas) 的结构，使用 `assets/app/images/<id>/`。图标沿用 [运行图标说明](../assets/logo/README.md)。Android 使用 [drawable-nodpi](https://github.com/moesnow/March7thAssistant/tree/main/Android/app/src/main/res/drawable-nodpi) 下带活动前缀的资源，通过 `R.drawable` 静态引用。透明装饰保留 alpha 通道，活动头像使用完整原画，避免给已带帽的头像再次叠图。

桌面端按下表命名。将 `<mode>` 替换为 `light`、`dark` 或 `evernight`，只准备界面实际读取的组合。以圣诞为例，长夜标题和齿轮处显示忆灵，无需再提供长夜版的皇冠和绒球。

| 用途 | 文件名或相对路径 |
| --- | --- |
| 横幅、挂饰 | `<mode>-banner.webp`、`<mode>-ornament.webp` |
| 侧栏、标题、齿轮 | `<mode>-<后缀>.webp`，后缀分别取定义的 `sidebar`、`title`、`gear`。例如圣诞的浅色侧栏为 `light-flake.webp` |
| 头饰、忆灵 | 通用头饰用 `hat.webp`。长夜专用头饰由 `evernight_hat` 指定。忆灵按姿势使用 `folded.webp`、`upright.webp`、`wide.webp` |
| 通知、运行图标 | 通知用活动目录内的 `notification.png`。运行图标用 `assets/logo/<id>.ico` 和 `assets/logo/evernight/<id>.ico` |

**桌面制图。** [星轨横幅](https://github.com/moesnow/March7thAssistant/blob/main/app/overview/star_track.py) 按 404 × 236 逻辑像素的三倍图绘制，在源图第 414 像素处分层。实际显示尺寸为 404 × 188 时两层重叠 48，给中间预留透明带。每个活动的三个模式共用一组 `pivot`，默认从横幅左上角起算为 (129.28, 32.55)。[挂饰](https://github.com/moesnow/March7thAssistant/blob/main/app/overview/ornament.py) 从吊点左 30、上 1 开始绘制，逻辑尺寸 60 × 78。缩窄窗口和文字换行时检查吊线是否仍连着横幅。

**Android 制图。** 横幅画布为 168 × 160 dp，左侧含 20 dp 渐隐。在 y = 99 dp 留一条可纵向拉伸的纯底色带。挂饰为 40 × 44 dp，自身吊点位于 (20, 1)。每档 `HolidayBanner` 可单独给出 `pivotX`，纵坐标由 `HolidayArtwork.kt` 统一设为 17.275 dp。圣诞浅色和深色用 34.06 dp，长夜用 29.768 dp。核对窄屏和多行标题时，以吊线是否接上横幅为准。

**人偶对位。** 先确定实际显示的姿势，再为它选头饰。例如长夜缺少某个动作，画面回退到普通三月七时，生日皇冠也应回到普通配色。按[人偶说明](../assets/app/images/mascot/README.md)记录相对原图宽度的左边距、上边距和头饰宽度，以及绕中心顺时针旋转的角度。半身和全身分别校准。

## 客户端登记

以下步骤适用于已接入 `HolidayDefinition` 的版本。每个活动在两端各登记一次。可对照主分支的圣诞 [Python 模块](https://github.com/moesnow/March7thAssistant/blob/main/utils/christmas.py)和 [Android 模块](https://github.com/moesnow/March7thAssistant/blob/main/Android/app/src/main/kotlin/top/m7a/ui/Christmas.kt)。沿用既有布局时，只需增加活动定义、素材、文案、登记项和专项测试。日期监听、挂饰动画与人偶姿势定位由各端共用。

| 操作 | Python | Android，位于 `top/m7a/ui/` |
| --- | --- | --- |
| 创建新活动 | 在独立模块中从 `utils.holiday_types` 导入 `HolidayDefinition` | 在同包的独立 Kotlin 文件中声明 `HolidayDefinition` 和 `HolidayArt` |
| 登记活动 | 在 `utils/holiday.py` 导入定义，追加到 `DEFINITIONS` 元组，`HOLIDAYS` 会自动按 ID 建立索引 | 在 `Holiday.kt` 的 `holidays` 中加入定义 |
| 提供挂饰动作名称 | 在活动模块声明 `ORNAMENT_LABEL`，在 [提取配置](https://github.com/moesnow/March7thAssistant/blob/main/tools/i18n/__init__.py) 的 `TABLE_SOURCES` 登记该常量 | 在 `res/values/strings.xml` 增加动作名称并赋给 `ornamentLabel` |
| 读取当前活动 | `holiday_on(day)` 返回 `HolidayKey` 或 `None`。Qt 页面读 `current_holiday()` | `holidayOn(date)` 返回 `HolidayKey?`。Compose 读 `LocalHoliday.current` |

例如，生日的三个颜色值按浅色、深色和长夜分别填写。侧栏、标题与设置齿轮的字段指向各自素材的文件名后缀。新定义沿用公共挂点时可以省略 `pivot`。

```python
from utils.holiday_types import HolidayDefinition

ORNAMENT_LABEL = "摇一摇生日挂饰"
BIRTHDAY = HolidayDefinition(
    id="birthday", priority=30,
    active=lambda day: (day.month, day.day) == (3, 7),
    ornament_label=ORNAMENT_LABEL,
    tints={"light": "#fee0ed", "dark": "#323469", "evernight": "#601e46"},
    sidebar="clasp", title="ribbon", gear="gift", evernight_hat="evernight-hat.webp",
)
```

如果把这段定义放在 `utils/birthday.py`，在 `utils/holiday.py` 导入 `BIRTHDAY` 并追加到 `DEFINITIONS`，保留已有活动。向 `TABLE_SOURCES` 追加下面一项，让提取工具找到动态读取的挂饰名称。

```python
("utils/birthday.py", (("ORNAMENT_LABEL", None),)),
```

Android 先准备同名资源和 `home_birthday_ornament` 文案，再按下例定义 `Birthday` 并追加到 `holidays`。普通皇冠赋给 `hat`，长夜皇冠赋给 `evernightHat`。

```kotlin
package top.m7a.ui

import androidx.compose.ui.unit.dp
import top.m7a.R

internal val Birthday = HolidayDefinition(
    id = "birthday",
    priority = 30,
    active = { it.monthValue == 3 && it.dayOfMonth == 7 },
    ornamentLabel = R.string.home_birthday_ornament,
    artwork = HolidayArt(
        logo = R.drawable.birthday_brand_logo,
        evernightLogo = R.drawable.birthday_evernight_logo,
        hat = R.drawable.birthday_hat,
        evernightHat = R.drawable.birthday_evernight_hat,
        folded = R.drawable.birthday_folded,
        wide = R.drawable.birthday_wide,
        light = HolidayBanner(R.drawable.birthday_light, R.drawable.birthday_light_ornament),
        dark = HolidayBanner(R.drawable.birthday_dark, R.drawable.birthday_dark_ornament),
        evernight = HolidayBanner(R.drawable.birthday_evernight, R.drawable.birthday_evernight_ornament, 29.768.dp),
    ),
)
```

### 变体和缺图怎么处理

- **Python** 的 `variant(day)` 返回稳定的变体名或 `None`。`key.candidates` 按用途列出候选。羊年先查 `spring_festival/sheep/`，再查 `spring_festival/` 下的同名图。ICO 先查 `spring_festival_sheep.ico`，再查 `spring_festival.ico`。
- **Qt** 会逐个尝试解码装饰图，都失败时保留原图或隐藏装饰。指定了 `evernight_hat` 就按这个文件名回退，需要共用普通头饰时省略该字段。通知选图只查文件是否存在，交付前要实际解码 PNG。
- **Android** 的 `logo`、`evernightLogo`、`hat` 和三档 `HolidayBanner` 必填。整档不展示横幅时写 `HolidayBanner(image = null)`，仅展示背景时省略 `ornament`。忆灵的 `folded`、`wide` 可省略。所有引用的 `R.drawable` 都必须存在。
- **Android 变体** 由 `variant` 返回名称，`variants` 提供对应的 `HolidayArt`，未匹配时使用基础外观。用 `base.copy(...)` 创建羊年版本时，两个角色都换羊帽就同时设置 `hat` 和 `evernightHat`。只改 `hat` 会保留原来的长夜头饰。只换浅色挂饰时，复制 `base.light` 并更新 `ornament`，保留横幅和挂点。

## 刷新与交互

| 入口 | 需要保留的行为 |
| --- | --- |
| 无界面日期与通知 `utils/holiday.py` | 无需加载 Qt 即可判断日期。发送时由 `notification_logo()` 选择通知图片，保留用户指定的远程图标与系统注册信息 |
| 桌面时钟 `app/common/holiday.py` | 多窗口共用同一时钟。计算下一个本地零点，唤醒、改时和恢复可见时重新判断。隐藏到托盘后仍可换装 |
| [桌面运行图标](https://github.com/moesnow/March7thAssistant/blob/main/app/common/window_icon.py) | Windows 窗口、任务栏和托盘按既有范围切换。保留固定快捷方式和其他平台原生图标策略 |
| Android 日期监听 `Holiday.kt` | 在可见期间处理本地零点、日期、时间及时区变化，恢复时重新判断，停止时注销监听并移除回调 |
| [Android 外观入口](https://github.com/moesnow/March7thAssistant/blob/main/Android/app/src/main/kotlin/top/m7a/ui/Theme.kt) | 沿用基础配色和长夜入场时机，在同一层向下提供当前活动的绘制资源 |

页面按用途取图，避免在每个页面重复判断活动名称。缓存键包含会影响该图的活动、变体、显示模式、实际姿势和缩放信息。换装时保留窗口、输入、滚动位置和任务进度。节期内切换基础主题时，装饰随之变化。节期结束后保留用户最后的主题选择。

- 总览设置了自定义背景时继续优先显示用户背景，隐藏横幅和挂饰，关于页仍按自己的背景绘制。
- 长夜模式下，Android 的 [`evernightBackground`](https://github.com/moesnow/March7thAssistant/blob/main/Android/app/src/main/kotlin/top/m7a/ui/EvernightArtwork.kt) 在公共入口读取当前的忆灵叠层。首页、任务、日志、设置和共用标题都要随日期换装。先将叠层与原图合成，再整体应用首页的 0.82 或其他标题的默认 0.38 透明度。缺图时保留原忆灵。
- 复用平台公共挂饰控件。按住时在原图轮廓内叠加 24% 白色高光。正常动画速度下，松手后摆动 900 毫秒，前 300 毫秒保亮，后 600 毫秒渐隐。连点从当前角度向另一侧摆动，淡出中再按用 90 毫秒回升。关闭动画时只保亮 300 毫秒。
- 桌面挂饰的点击范围随图旋转。测试按住挂饰边缘不动，等挂饰摆离指针后原地松手，确认高光清除且没有误触发。Android 只旋转图像，点击范围固定。隐藏或换图时清除上一套装饰的按压、摆角、高光及计时器，保留键盘焦点提示、滚动和拖拽。
- 为可点击挂饰提供可翻译的动作名称。桌面按 [I18N.md](../I18N.md) 提取并在显示时翻译，切换语言后检查读屏名称。Android 使用[字符串资源](https://github.com/moesnow/March7thAssistant/blob/main/Android/app/src/main/res/values/strings.xml)，核对默认文案及已有译本。

## 客户端验证

先测日期判断，再测画面更新。登记上面的生日示例后，给 Python 的 `holiday_on` 和 Kotlin 的 `holidayOn` 分别传入 2027 年 3 月 7 日，都应返回 `HolidayKey("birthday")`。再测前后各一天，确认切到届时应显示的活动或日常。

Qt 的 `tests/test_app/conftest.py` 用 `holiday_day` 固定测试日期。给它传入新的 `date` 会触发已有时钟刷新。若新活动覆盖原测试所用的普通日，另选一个确实无活动的日期。Android 测试若临时传入定义列表，直接用该定义的 `artworkFor` 核对变体，`key.artwork` 查的是应用注册表。

在装有开发依赖的仓库根目录运行相关检查。新增桌面文案时先提取，补齐五种语言的译文，预览前重新编译。桌面完整窗口测试和其他测试分开执行。

```powershell
# 仅在新增或调整文案时提取，再编辑译文
uv run python -m tools.i18n extract
# 补齐译文后再继续
uv run python -m tools.i18n check
uv run python -m tools.i18n compile
```

```powershell
uv run pytest tests/test_app tests/test_utils -m "not full_window"
uv run pytest tests/test_app -m full_window
uv run pytest tests/test_module/test_settings_document_paths.py
```

在已配置构建环境的 `Android/` 目录运行以下命令。macOS 和 Linux 使用 `./gradlew`。

```powershell
.\gradlew.bat :app:testDebugUnitTest --tests 'top.m7a.ui.*'
.\gradlew.bat :app:assembleDebug
```

实测日常与节期的浅色、深色和长夜。切换自定义背景、窗口缩放及人偶姿势，检查长按、连点、移出取消、关闭动画、读屏名称和隐藏后的点击区。另查打包资源、托盘及无界面通知，确认换装前后输入和运行中的任务都保留。

## 官网外观

### 官网与文档站共用日期规则

`index.html`、`404.html` 和 `docs/index.html` 应按相同规则选出活动与变体，各页只加载自己需要的内容。

1. **用访客当地日期。** 首次加载、当地零点、重新聚焦、恢复可见和从历史记录返回时重新判断。按下一个本地零点计算等待时间，前台定期复核改时和时区变化。
2. **只替换受影响的部分。** 比较活动、变体和实际配色。换装时清理旧挂饰、监听和计时器，保留页面位置与已明确要延续的交互结果。节期内经过零点，未变化的控件保持原状。
3. **保留日常显示。** 头像加载成功再替换，旧请求返回时核对活动和请求身份。节日截图加载失败时移除相应的 `<source>`，让 `<picture>` 继续选择原有响应式图片。缺少装饰或脚本时，用户仍能导航和下载。

**优先加载正文和首屏立绘。** 日常页面只保留简短的本地日期判断与跨日校正，检查非节期没有额外的节日请求。进入节期后按需加载专属 CSS、JS 和 SVG。装饰图推迟到首屏立绘加载完成或失败后再请求，能指定优先级时设为低。浏览器可能调整优先级，要检查实际的请求时序。仅用样式隐藏内嵌的节日内容，仍会增加日常页面的传输量。

### 保留布局与操作

- **先对照日常版。** 固定窗口、缩放和动画时刻，记录人偶、底框、通知和任务卡的边界。装饰跟随原部件定位和运动。按相邻内容的实际间距、素材比例与透明留白调整尺寸，换行和缩放后重算。空间不足时可以收起纯装饰。如果挂饰是唯一操作入口，改用可聚焦的紧凑按钮，保持原有操作名称、点击进度和反馈。
- **按实际配色选图。** 沿用客户端正式设计，核对浅色、深色和切换过程。原图尺寸或体积偏大时，按网页显示尺寸与像素密度缩放、压缩，确认画质合格且能减少传输量后，将网页专用图放到 `website/img/`。不要改动客户端或游戏识别原图。
- **展示真实界面。** 功能展示区选用相应版本的截图，核对文字、比例和主题，使用示例数据避开个人信息。
- **区分装饰和控件。** 纯装饰不拦截点击或键盘焦点。可交互挂饰使用有名称的按钮，支持鼠标、触屏和键盘。快速连点时，每一次都应有反馈。
- **保留可读的交互结果。** 示意内容与用户解锁的信息分开标记。仅在纯装饰和示意内容上使用 `aria-hidden="true"`，避免把按钮、状态提示或结果一并隐藏。用状态区简短提示操作结果，让用户可以继续阅读详情，避免同一段文字重复播报。
- **分开定义触发和保留条件。** 写清计数何时重置、动效能否重播、结果何时消失。开启减少动态效果时直接呈现结果。播放中切换该偏好时也要能到达静态终态。

### 圣诞示例

以下规则只用于本次圣诞外观。其他活动另行确定素材、交互次数、演出方式和保留期限。

- **加载。** 三个入口内的 `isChristmas(date)` 保持一致，最多间隔一分钟校正一次。进入节期才导入 `website/holiday.js`。只有首页再加载 `website/christmas.css` 和 `website/christmas.js`，车票 SVG 在首次解锁时插入。

- **视觉。** 首屏和人偶底框沿用客户端的深浅色渐变，下载按钮挂帕姆冰晶。首屏、安卓版、AI 助手和下载区的人偶在原图上叠加圣诞帽，帽子跟随人偶移动。「上手」区从 `website/img/` 选取对应配色的客户端总览截图。本例用示例数据离屏渲染 Qt 主窗口。网页深色与客户端长夜主题分别处理。
- **解锁前。** 12 月 24 日至 27 日，浅色用铃铛，深色用星星。每次点击都从当前角度向另一侧摆动。前四次显示短暂祝福，祝福消失不清零。同一页面、同一配色累计五次解锁，解锁前换配色或刷新会重新计数。
- **解锁时。** 第二道白光达到峰值后，纪念车票与描边随白光淡出而渐显。蓝色相机在前，列车从相机后方向右上方驶出一次。浅色用烫金纹理，深色用烫银纹理。减少动态效果时跳过飘雪、摆动、闪光和列车动画，直接展示静态车票。
- **解锁后。** 车票、合影提示和首次留影的当地日期保留到刷新。继续点击仍有挂饰反馈，切换配色时列车随之换色。再次点击、换色和跨日都不会收票、改写日期或重播演出。28 日零点撤下其他节日装饰，已解锁的结果继续保留。刷新后恢复任务卡，仍在节期才可重新解锁。

## 在线文档

文档站由 `docs/index.html` 加载 Docsify。限定外观作用于导航和页面装饰，教程正文、文章插图和五语 README 内容沿用原文。客户端内置帮助和 Android 原生引导独立发布。

| 操作 | 预期效果 |
| --- | --- |
| 首次打开或切换文章 | Docsify 替换 `#app` 后仍能换装。状态保存在根元素，样式仅选中目标部件 |
| 阅读中换装 | 保留侧栏底色、选中样式、开合状态和正文布局。URL、章节锚点与滚动位置不变 |
| 资源迟到或失败 | 头像保留日常图，缺失的装饰不占操作区域。退出后旧请求不能覆盖日常图 |
| 禁用脚本 | 显示教程原文和返回官网的链接，隐藏加载提示。完整阅读界面仍需 JavaScript |

**圣诞示例。** 将客户端 `notification.png` 转为 `website/img/christmas-avatar.webp`。网页图加载成功后再替换加载占位、侧栏头像和站点图标。核对实际尺寸下的清晰度和边缘。冰枝放在右上角导航旁，窄屏使用菜单上方留白。文末反馈区与未找到页面的插画可加装饰，保留原有链接与跳转。

**阅读验证。** 从 `/docs/#/assets/docs/Tutorial` 打开带 `?id=` 的章节，滚到正文中段后模拟跨日。再检查旧链接、移动侧栏、五语 README 和不存在的路由。站内链接实际点开验证，源码与素材目录链接直达仓库，避免被 Docsify 当成 Markdown 请求。

**窄屏排版。** 让常用跳转在窄屏下也能直接看到。长命令放在独立代码块中。允许宽表和代码块在内部横向滚动，同时检查正文和导航是否完整可见。

## README 头像

> **自动换图尚未上线。** 未启用时，五份 README 继续使用原相对路径。`assets/screenshot` 下的 `March7th.png` 也用于日常通知、Windows 图标注册和 Bark 默认地址。不要覆盖它来换装。以下步骤只适用于采用该方案的版本。

五份入口是 `README.md`、`README_TW.md`、`README_EN.md`、`README_JA.md` 和 `README_KR.md`。候选方案让它们共用一个固定的绝对图片地址，保留 200 像素显示宽度和原有语言导航，补充替代文字。所有读者共用同一张源图，按 `Asia/Shanghai` 选图。定时任务、缓存和页面刷新会影响可见时间，不能保证零点立即切换。

### 首次启用

1. 维护者确认写权限后，在独立分支 `assets/readme-avatar` 的根目录只放 `current.png`。从已审核的日常或活动源图中，选择上海当天应显示的那张。先匿名读取固定的 Raw 地址，检查返回类型、尺寸和文件内容。
2. 验证工作流。检查作业只读，只有目标图片变化时才允许更新作业写入资源分支。写入前重新核对主线版本、日期和旧图。验证同图不写、换图后可恢复、重复执行不产生额外提交。
3. 实际读写和恢复都通过后，再同时切换五份 README 的图片引用。检查 GitHub 页面和 `/docs/#/README` 等五个文档站路由。绝对地址依赖网络，离线阅读时要能看到替代文字。若地址或权限未验证，保留原相对路径。

### 已启用后新增活动

共用地址保持不变。以下三处要一起检查，避免活动开始能换图，结束时却因脚本不认识当前图片而无法恢复。

| 候选实现 | 新活动要改什么 |
| --- | --- |
| `.github/scripts/readme-avatar.mjs` | 登记已审核的 PNG 及 SHA-256，更新 `avatarAt`、允许作为旧图的文件清单和提交说明。有生肖或农历规则时使用上海日期的年份及同一份历表 |
| `.github/workflows/17.readme_avatar.yml` | 在 `check` 和 `update` 两个作业的 `sparse-checkout` 中包含所需图片和数据文件。保留上游默认分支限制、只读检查、按需写入和串行执行 |
| `.github/scripts/readme-avatar.test.mjs` | 更新图片对象 ID、字节数及逐日期望。覆盖进入、活动切换、恢复、漏跑重试、写入时跨日、权限失败和未知图片 |

在含有候选脚本的仓库根目录运行下列测试。本地测试使用模拟响应。上线前还要验证真实写权限、匿名读取和缓存更新。

```powershell
node --test .github/scripts/readme-avatar.test.mjs
```

**异常与回滚。** 遇到未知图片、缺分支或权限错误时停止覆盖并检查实际内容。漏跑后按当前日期直接校正。停用时先暂停流程，确认没有写入任务，再恢复日常图。若固定地址失效，先把五份 README 改回原相对路径，复查 GitHub 与文档站。

## 跨入口验收

先给同一活动写一份日期样例，记录输入时刻、时区、预期活动、变体和回退结果。按各入口的实际接入范围复用这些样例。用测试时钟或注入日期复现，不需要改设备时间。

| 场景 | 输入示例 | 应看到的结果 |
| --- | --- | --- |
| 起止边界 | 当地 12 月 23 日深夜、24 日零点、27 日深夜、28 日零点 | 日常、圣诞、圣诞、日常。节期内跨日不重复创建控件。另核对已解锁车票的保留规则 |
| 生肖提前进入 | 春节示例的 2027 年 1 月 29 日、30 日和 2 月 20 日、21 日 | 日常、羊年、羊年、日常。除夕前已选即将迎来的生肖 |
| 两项活动相邻 | 同时登记春节和生日后，模拟 1985 年 3 月 6、7、8 日 | 春节直接切换为生日，再恢复日常。旧装饰、颜色和点击区不残留 |
| 同一时刻跨时区 | 2026 年 12 月 23 日 16:01 UTC，访客位于洛杉矶 | 访客当地仍是 23 日，客户端和两站显示日常。上海已是 24 日，README 候选应选圣诞源图 |
| 缺图或请求乱序 | 变体只换头饰，或切换深浅色后才收到旧图 | 未替换的用途沿用基础图。旧请求不覆盖新图，原有操作仍可用 |

**网页联调。** 在布局断点两侧（如 599/600 和 959/960 像素）复测深浅色。依次模拟资源失败、旧图迟到、脚本未加载和禁用 JavaScript，验证导航、下载入口、文档路由或备用链接。分别从未解锁和已解锁状态出发，切换配色、减少动态效果、跨过零点再刷新，核对计数、画面和重播次数。

**弱网对照。** 日常和节期各测一组。组内固定日期、配色、浏览器、视口、缓存状态、带宽和延迟，对比改动前后的首次内容绘制（FCP）、最大内容绘制（LCP）及对应元素、首屏立绘显示时间、请求数、HTML 和整页传输量。使用本地限速时注明模拟条件，与线上实测分开报告。

**键盘与读屏。** 用 Tab 定位控件，以 Enter 和空格激活。对照操作前、操作后、换色和刷新后的浏览器无障碍树，检查按钮名称、状态提示与可见结果是否一致。比如车票解锁后可读取首次留影日期和祝福，刷新后不残留票面文字。把无障碍树检查和实际读屏软件的播报测试分开记录。

**对照画面。** 固定日期、主题、窗口宽度、缩放、页面内容和动画时刻，分别从基线与新版本渲染同一区域。调整外观时指出变化和应保持不动的位置。只做重构时可以用相同条件下的像素对照验证外观保持一致。仅供验收的截图、录屏和临时报告保存在仓库外。正式展示图入库前核对实际引用、体积和重复情况。

## 交付清单

- [ ] **设计**　写明展示范围、活动 ID、起止日期、优先级、变体和退出后的画面。确认不参与的入口仍显示原内容。
- [ ] **制图**　按实际显示尺寸检查主体、边缘、留白和对位。记录来源、用途和复用关系，排除重复资源及无关的游戏识别素材。
- [ ] **接入**　按入口登记规则和资源。核对客户端打包与译文、官网和文档站共用脚本、README 当前是否具备换图条件。
- [ ] **验证**　按影响范围测试日常、节期、退出与失败恢复。区分日期模拟、桌面运行、浏览器、模拟器和真机，注明人工介入与未测项。
- [ ] **提交**　按[贡献指南](../CONTRIBUTING.md)检查本次差异，说明各项依赖。能单独交付的客户端、网站和自动化分别送审，先让被引用的资源可用。
- [ ] **发布与恢复**　客户端检查实际安装包。网站检查部署结果和资源版本。README 检查真实源图和页面显示。节期结束后核对各入口恢复到当时应有的状态。

**网站发布注意事项。** [Pages 部署流程](https://github.com/moesnow/March7thAssistant/blob/main/.github/workflows/14.deploy_pages.yml)打包仓库根目录，但推送到 `main` 时只按列出的路径触发。三个 HTML 入口和 `website/img/**` 在触发范围内。仅修改本规范（`docs/holiday-appearance.md`）、`website/` 下的脚本和样式或复用的客户端节日图时，当前流程不会自动运行。如需立即同步线上内容，有权限的维护者可在改动合入后，进入 GitHub Actions，选择 `Deploy GitHub Pages`，点击 `Run workflow`，从 `main` 手动部署。

新增按需加载的文件时，核对部署触发路径和三个入口的资源地址。脚本、样式、SVG 或图片同名更新时，同步调整引用处的版本参数。发布后检查实际响应与新版本是否一致。若需回退，恢复各入口匹配的脚本及资源版本并重新部署。

### 如何更新规范

调整某个主题后，先找出其他主题也可能遇到的条件，再写清要保留的行为和能复现的验收步骤。只对某张图成立的偏移、配色、文案或宽度放回该活动的定义或素材说明。已有规则改变时直接更新对应章节和用例，避免留下两套互相矛盾的要求。

| 一次具体调整 | 可复用的规则 | 怎样验证 |
| --- | --- | --- |
| 某个宽度下铃铛靠近任务卡 | 按可用空间调整装饰，保留唯一的操作入口 | 在窄屏和断点两侧分别首次打开，用触屏和键盘完成操作。再在操作中途缩放，确认进度保留 |
| 快速连点时挂饰先跳回竖直位置 | 每次输入从当前显示状态提供反馈，解锁演出单独控制播放次数 | 交替快慢点击，比较点击前后的角度并统计演出次数 |
| 切换配色时已解锁的车票消失 | 分开管理临时装饰和需保留的交互结果 | 解锁前后分别换色、跨日、刷新，核对计数、日期和结果 |
| 长夜人偶回退时皇冠选错颜色 | 头饰跟随最终显示的角色和姿势 | 在同一主题内切换有专属图和无专属图的动作，检查头饰是否随之变化 |
| 手机上要横滑才能看到开发入口 | 将常用操作放进首屏可见区域，长示例移到下文 | 在窄屏下逐项跳转，检查正文没有横向溢出 |
| 开发规范中的源码链接打开了 404 页 | 根据链接目标区分站内文档与仓库文件 | 分别从仓库和文档站打开规范，点开正文中的文档、源码和素材目录 |
