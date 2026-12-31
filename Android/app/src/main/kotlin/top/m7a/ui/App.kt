package top.m7a.ui

import android.os.SystemClock
import android.view.ViewGroup
import androidx.activity.compose.BackHandler
import androidx.compose.animation.AnimatedContent
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.animation.togetherWith
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.wrapContentWidth
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Checkbox
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.NavigationBar
import androidx.compose.material3.NavigationBarItem
import androidx.compose.material3.NavigationBarItemDefaults
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Scaffold
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.Saver
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.saveable.rememberSaveableStateHolder
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.clearAndSetSemantics
import androidx.compose.ui.unit.dp
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.window.DialogProperties
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.delay
import top.m7a.AccountStore
import top.m7a.Catalog
import top.m7a.DisplayClue
import top.m7a.FeedbackAttachments
import top.m7a.GamePreviewSource
import top.m7a.LogCategory
import top.m7a.LogEntry
import top.m7a.PendingReport
import top.m7a.Privilege
import top.m7a.R
import top.m7a.ReportEntry
import top.m7a.ReportState
import top.m7a.RunMode
import top.m7a.RunRecord
import top.m7a.TaskConfig
import top.m7a.TaskId
import top.m7a.TaskState
import top.m7a.UpdatePreferences
import top.m7a.detectedDisplayClues
import top.m7a.parseDisplayScaleDetails
import java.util.Locale

/** 界面发出的操作。任务相关的都转给契约里的 TaskController，其余是系统跳转和界面偏好。 */
internal data class AppActions(
    val start: () -> Unit,
    val stop: () -> Unit,
    /** 多账号轮转中只结束当前账号的任务，继续下一个账号。 */
    val stopCurrentAccount: () -> Unit,
    val selectTask: (TaskId) -> Unit,
    val tryUpdateConfig: (TaskConfig) -> Boolean,
    val selectPrivilege: (Privilege) -> Unit,
    val requestPermission: () -> Unit,
    /** 点了「没有弹窗？」：直接显示到授权服务里手动授权的步骤。 */
    val showManualGrant: () -> Unit,
    val openShizuku: () -> Unit,
    val installShizuku: () -> Unit,
    val downloadShizuku: () -> Unit,
    val openShizukuManual: () -> Unit,
    val openProjectPage: () -> Unit,
    val openUpdateUrl: (String) -> Unit,
    val openAppSettings: () -> Unit,
    val openNotificationSettings: () -> Unit,
    val openDisplaySettings: () -> Unit,
    val openBatterySaverSettings: () -> Unit,
    val openOplusGameAssistant: () -> Unit,
    val openDeveloperSettings: () -> Unit,
    val openLocaleSettings: () -> Unit,
    /** 关闭荣耀「智能分辨率」提示弹窗；参数为 true 表示用户明确确认已关闭，以后不再弹出。 */
    val dismissHonorSmartResolutionPrompt: (Boolean) -> Unit,
    /** 关闭 OPPO / 一加 / 真我「禁止权限监控」提示弹窗；参数为 true 表示用户明确确认已开启，以后不再弹出。 */
    val dismissOplusPermissionMonitoringPrompt: (Boolean) -> Unit,
    /** 关闭本次「画面缩放或模糊」排查指引弹窗。 */
    val dismissDisplayScalePrompt: () -> Unit,
    /** 打包反馈文件后交给系统分享或保存，区分主动不附图和截图不可用。 */
    val saveFeedback: (FeedbackFrameSelection) -> Unit,
    val shareFeedback: (FeedbackFrameSelection) -> Unit,
    val pendingReport: () -> PendingReport?,
    /** 一键上报最近一轮：是否附带出错画面和补充说明。 */
    val uploadReport: (Boolean, String) -> Unit,
    val copyReportCode: (String) -> Unit,
    val dismissReport: () -> Unit,
    val setTelemetryEnabled: (Boolean) -> Unit,
    val openShizukuSettings: () -> Unit,
    /** 切换运行方式，切到网页版时顺带检查系统 WebView。 */
    val selectRunMode: (RunMode) -> Unit,
    val recheckWebView: () -> Unit,
    val openWebViewUpdate: () -> Unit,
    /** 打开内置登录页时调用：宿主切到手机版网页并开始探测登录态；没登录就离开时调 closeWebLogin。 */
    val openWebLogin: () -> Unit,
    val closeWebLogin: () -> Unit,
    /** 清除网页版登录态（Cookie 与本地存储）；清理完成后回调 onCleared，用于退出或更换账号。 */
    val logoutWebLogin: (onCleared: () -> Unit) -> Unit,
    /** 网页版「已暂停」时点「继续任务」。 */
    val resumeTask: () -> Unit,
    /** 任务页底部的开始按钮：选中这个任务并开始，不改首页任务。 */
    val startTask: (TaskId) -> Unit,
    /** 首页大按钮固定跑的任务，存在界面自己的偏好里。 */
    val setHomeTask: (TaskId) -> Unit,
    /** 专项任务页的「标为已领完」（true）和「恢复」（false）。 */
    val setSpecialDone: (TaskId, Boolean) -> Unit,
    val setWebStreamDimmed: (Boolean) -> Unit,
    /** 运行画面、登录页把承载 WebView 的容器交给宿主，不再显示时收回。 */
    val attachWebView: (ViewGroup) -> Unit,
    val detachWebView: (ViewGroup) -> Unit,
) {
    val configSave = SettingsSaveNotice(R.string.settings_save_failed)
    val applyConfig: (TaskConfig) -> Boolean = { tryUpdateConfig(it).also(configSave::report) }
    val updateConfig: (TaskConfig) -> Unit = { applyConfig(it) }
}

/** 不来自任务契约的界面状态。 */
internal class DeviceInfo(
    val sdk: Int,
    val release: String,
    val miui: Boolean,
    val honor: Boolean = false,
    val oplus: Boolean = false,
    val vivo: Boolean = false,
    val notificationsAllowed: Boolean,
    val version: String,
    val ignoringBatteryOptimizations: Boolean? = null,
    val powerSaveMode: Boolean? = null,
    val colorCorrectionActive: Boolean? = null,
    val hasOplusGameAssistant: Boolean = false,
    /** 网页版上次确认过已登录，App 重启后登录态回到 UNKNOWN 时据此显示。 */
    val webLoginRemembered: Boolean = false,
    /** 首页大按钮固定跑的任务，见 homeTaskFor。 */
    val homeTask: TaskId = TaskId.ROUTINE,
)

internal enum class Tab(val label: Int, val icon: ImageVector) {
    HOME(R.string.tab_home, M7Icons.Home),
    TASKS(R.string.tab_tasks, M7Icons.Tasks),
    LOGS(R.string.tab_logs, M7Icons.Logs),
    SETTINGS(R.string.tab_settings, M7Icons.Settings),
}

internal enum class SubPage { GUIDE, STATUS, POWER_PLAN, TEAM_RULES, UPDATE, FEEDBACK, RUN_MODE, WEB_LOGIN, TASK, TEAM, STATIONS, ACCOUNTS }

/** 打开的二级页。TASK 的参数是任务页（见 taskPageArg），TEAM 的参数是队伍（见 TeamSlot.key）。 */
internal data class Route(val page: SubPage, val arg: String? = null) {
    /** 保存和区分页面状态用的键。 */
    val key: String
        get() = if (arg == null) page.name else "${page.name}:$arg"

    companion object {
        fun parse(key: String): Route? {
            val parts = key.split(':', limit = 2)
            val page = SubPage.entries.firstOrNull { it.name == parts[0] } ?: return null
            return Route(page, parts.getOrNull(1))
        }
    }
}

/** 二级页可以一层层打开，返回时回到上一层。旋转和重建界面后按键恢复。 */
private val RoutesSaver = Saver<List<Route>, ArrayList<String>>(
    save = { routes -> ArrayList(routes.map { it.key }) },
    restore = { keys -> keys.mapNotNull { Route.parse(it) } },
)

/** 调试构建用模拟数据预览界面时的输入，见 debug 源集的 demoFrom。 */
internal class Demo(
    val state: TaskState,
    val logs: List<LogEntry>,
    val tab: Tab,
    val page: SubPage?,
    val theme: ThemeMode?,
    val installedVersion: String?,
    val sdk: Int? = null,
    val release: String? = null,
    val honor: Boolean? = null,
    val oplus: Boolean? = null,
    val miui: Boolean? = null,
    val vivo: Boolean? = null,
    val powerSaveMode: Boolean? = null,
    val record: RunRecord? = null,
    val report: ReportState? = null,
    val reportHistory: List<ReportEntry> = emptyList(),
    val webLoginRemembered: Boolean = false,
    /** 网页版运行时一开始就全屏或缩小。 */
    val live: LiveView? = null,
    /** 二级页的参数，例如 --es page TASK --es page_arg CURRENCY_WARS。 */
    val pageArg: String? = null,
    /** 首页任务，--es home MAIN。 */
    val homeTask: TaskId? = null,
    /** 预览非官方签名安装包启动警告弹窗。 */
    val unofficialSignaturePrompt: Boolean = false,
    /** 节日限定外观偏好，--es holiday auto / off / christmas。 */
    val holiday: String? = null,
)

internal class Navigator(
    val openTab: (Tab) -> Unit,
    val open: (SubPage) -> Unit,
    val back: () -> Unit,
    val openRoute: (Route) -> Unit = { open(it.page) },
)

@Composable
internal fun App(
    state: TaskState,
    logs: List<LogEntry>,
    catalog: () -> Catalog,
    device: DeviceInfo,
    appearance: Appearance,
    actions: AppActions,
    updatePreferences: UpdatePreferences,
    initialTab: Tab = Tab.HOME,
    initialPage: SubPage? = null,
    initialPageArg: String? = null,
    initialLive: LiveView? = null,
    updater: AppUpdater,
    gamePreview: GamePreviewSource? = null,
    telemetryEnabled: Boolean,
    lastRun: RunRecord? = null,
    feedbackFrames: () -> FeedbackAttachments = { FeedbackAttachments() },
    packingFeedback: Boolean = false,
    report: ReportState = ReportState.Idle,
    reportHistory: List<ReportEntry> = emptyList(),
    demoMode: Boolean = false,
    unofficialSignaturePrompt: Boolean = false,
    onDismissUnofficialSignaturePrompt: () -> Unit = {},
    accounts: AccountStore,
) {
    var tab by rememberSaveable { mutableStateOf(initialTab) }
    var routes by rememberSaveable(stateSaver = RoutesSaver) {
        mutableStateOf(listOfNotNull(initialPage?.let { Route(it, initialPageArg) }))
    }
    val page = routes.lastOrNull()
    var focusTheme by rememberSaveable { mutableStateOf(false) }
    /** 正在弹窗编辑任务配置的账号 id；账号页点「账号独立配置」时打开。 */
    var accountConfigEditing by rememberSaveable { mutableStateOf<String?>(null) }
    /** 单账号任务配置保存后递增，用来刷新账号页的「独立配置」标记。 */
    var accountConfigVersion by remember { mutableStateOf(0) }
    LaunchedEffect(state.busy) {
        // 弹窗打开期间若从外部启动了任务，先收起弹窗，避免任务结束后又凭空弹出。
        if (state.busy) accountConfigEditing = null
    }
    val hint = appearance.hint
    LaunchedEffect(hint) {
        if (hint != null) {
            delay((hint.until - SystemClock.elapsedRealtime()).coerceAtLeast(0))
            appearance.dismissHint(hint)
        }
    }
    val update by updater.snapshot.collectAsStateWithLifecycle()
    // 每个页面的折叠状态和滚动位置单独保存，进出子页面后保持原样。
    val pages = rememberSaveableStateHolder()
    val latestTaskLog = logs.lastOrNull { it.category == LogCategory.TASK }?.message
    fun push(route: Route) {
        if (routes.lastOrNull() != route) routes = routes + route
        if (route.page == SubPage.UPDATE && update.state == UpdateState.Idle && update.detectedVersion != null) updater.check()
    }
    val navigator = Navigator(
        openTab = {
            routes = emptyList()
            tab = it
        },
        open = { push(Route(it)) },
        back = { routes = routes.dropLast(1) },
        openRoute = ::push,
    )
    // 网页版运行期间，云游戏画面固定在各页面顶部：首页是大画面，可以缩小；其他页面是小窗；也可以全屏横屏看。
    val webRun = state.webRunActive
    var fullscreen by rememberSaveable { mutableStateOf(initialLive == LiveView.FULL) }
    var shrunk by rememberSaveable { mutableStateOf(initialLive == LiveView.SMALL) }
    var confirmBack by rememberSaveable { mutableStateOf(false) }
    LaunchedEffect(webRun) {
        if (!webRun) {
            fullscreen = false
            confirmBack = false
        }
    }
    val onHome = page == null && tab == Tab.HOME
    val live = liveView(webRun, fullscreen, onHome, shrunk)
    BackHandler(page != null) { routes = routes.dropLast(1) }
    BackHandler(page == null && tab != Tab.HOME) { tab = Tab.HOME }
    // 网页版运行时在首页按返回会离开小助手、任务跟着暂停，先确认要不要停止；收尾期间不响应，等它自己结束。
    BackHandler(webRun && onHome) { if (!state.windingDown) confirmBack = true }
    // 全屏时返回键先退出全屏。随全屏重新登记，排在各页面自己的返回处理前面。
    key(live == LiveView.FULL) { BackHandler(live == LiveView.FULL) { fullscreen = false } }

    Box(Modifier.fillMaxSize()) {
        Scaffold(
            containerColor = MaterialTheme.colorScheme.background,
            snackbarHost = {
                if (live != LiveView.FULL) {
                    Column(Modifier.widthIn(max = 640.dp)) {
                        SaveFailureNotice(appearance.themeSave)
                        SaveFailureNotice(actions.configSave)
                    }
                }
            },
            topBar = {
                if (live != null) {
                    WebLivePanel(
                        state, latestTaskLog, live, actions, demoMode,
                        onFullscreen = { fullscreen = it },
                        onShrink = { shrunk = true },
                        onExpand = {
                            shrunk = false
                            navigator.openTab(Tab.HOME)
                        },
                    )
                }
            },
            bottomBar = {
                if (page == null && live != LiveView.FULL) {
                    NavigationBar(containerColor = MaterialTheme.colorScheme.surfaceContainerLow) {
                        for (item in Tab.entries) {
                            NavigationBarItem(
                                selected = tab == item,
                                onClick = { tab = item },
                                icon = { Icon(item.icon, null) },
                                label = { Text(tr(item.label)) },
                                colors = NavigationBarItemDefaults.colors(
                                    selectedIconColor = if (LocalEvernight.current) MaterialTheme.colorScheme.primary
                                        else MaterialTheme.colorScheme.onPrimaryContainer,
                                    selectedTextColor = MaterialTheme.colorScheme.primary,
                                    indicatorColor = MaterialTheme.colorScheme.primaryContainer,
                                ),
                            )
                        }
                    }
                }
            },
        ) { padding ->
            AnimatedContent(
                targetState = page to tab,
                // 全屏时画面盖住整页，下面的页面不让读屏软件读到。
                modifier = Modifier.fillMaxSize().padding(padding)
                    .then(if (live == LiveView.FULL) Modifier.clearAndSetSemantics {} else Modifier),
                transitionSpec = { fadeIn() togetherWith fadeOut() },
                label = "screen",
            ) { (currentPage, currentTab) ->
                Box(Modifier.fillMaxSize().wrapContentWidth().widthIn(max = 640.dp)) {
                    pages.SaveableStateProvider(currentPage?.key ?: currentTab.name) {
                        when (currentPage?.page) {
                            SubPage.GUIDE -> GuideScreen(state, device, actions, navigator)
                            SubPage.STATUS -> StatusScreen(state, latestTaskLog, navigator)
                            SubPage.POWER_PLAN -> PowerPlanScreen(state, catalog, actions, navigator)
                            SubPage.TEAM_RULES -> TeamRulesScreen(state, catalog, actions, navigator)
                            SubPage.UPDATE -> UpdateScreen(
                                device.version, state.busy, update, updater, updatePreferences,
                                actions.openUpdateUrl, navigator.back,
                            )
                            SubPage.FEEDBACK -> FeedbackScreen(
                                state, lastRun, logs.isNotEmpty(), feedbackFrames, packingFeedback, report, reportHistory,
                                actions, navigator,
                            )
                            SubPage.RUN_MODE -> GameChoiceScreen(state, device, actions, navigator)
                            SubPage.WEB_LOGIN -> WebLoginScreen(state, actions, navigator, demoMode)
                            SubPage.TASK -> TaskPageScreen(currentPage?.arg, state, catalog, device, actions, navigator)
                            SubPage.TEAM -> TeamScreen(currentPage?.arg, state, catalog, actions, navigator)
                            SubPage.STATIONS -> StationsScreen(state, actions, navigator)
                            SubPage.ACCOUNTS -> AccountsScreen(
                                state, accounts, navigator,
                                onEditAccountConfig = { accountConfigEditing = it.id },
                                configVersion = accountConfigVersion,
                            )
                            null -> when (currentTab) {
                                Tab.HOME -> HomeScreen(
                                    state, latestTaskLog, actions, navigator, appearance,
                                    openTheme = {
                                        appearance.useShortcut()
                                        focusTheme = true
                                        navigator.openTab(Tab.SETTINGS)
                                    },
                                    updateVersion = update.detectedVersion,
                                    gamePreview = gamePreview.takeIf { page == null && tab == Tab.HOME },
                                    device = device,
                                )
                                Tab.TASKS -> TasksScreen(state, catalog, device, actions, navigator)
                                Tab.LOGS -> LogsScreen(state, logs, lastRun, device, navigator)
                                Tab.SETTINGS -> SettingsScreen(
                                    state, device, appearance, actions, navigator, telemetryEnabled, focusTheme,
                                    onThemeFocused = { focusTheme = false },
                                )
                            }
                        }
                    }
                }
            }
        }
        if (webRun) WebDimLayer(state, actions)
    }
    val editingAccount = accountConfigEditing?.let { id -> accounts.load().firstOrNull { it.id == id } }
    if (editingAccount != null && !state.busy) {
        AccountConfigDialog(
            account = editingAccount,
            state = state,
            catalog = catalog,
            accounts = accounts,
            device = device,
            actions = actions,
            navigator = navigator,
            onDismiss = { accountConfigEditing = null },
            onSaved = { accountConfigVersion++ },
        )
    }
    if (confirmBack && webRun && !state.windingDown) {
        WebBackDialog(
            onStay = { confirmBack = false },
            onStop = {
                confirmBack = false
                actions.stop()
            },
        )
    }
    if (unofficialSignaturePrompt) {
        UnofficialSignatureDialog(
            onOpenGitHub = { actions.openUpdateUrl(UpdateSource.GITHUB.pageUrl) },
            onOpenMirror = { actions.openUpdateUrl(UpdateSource.MIRROR.pageUrl) },
            onDismiss = onDismissUnofficialSignaturePrompt,
        )
    } else if (device.honor && state.honorSmartResolutionPrompt) {
        HonorSmartResolutionDialog(
            onOpenDisplaySettings = actions.openDisplaySettings,
            onDismissTemporarily = { actions.dismissHonorSmartResolutionPrompt(false) },
            onConfirmClosed = { actions.dismissHonorSmartResolutionPrompt(true) },
        )
    } else if (state.displayScalePrompt) {
        val clues = detectedDisplayClues(
            parseDisplayScaleDetails(state.displayScaleDetails),
            powerSaveMode = device.powerSaveMode,
            colorCorrectionActive = device.colorCorrectionActive,
        )
        DisplayScaleAbnormalDialog(
            oplus = device.oplus,
            hasOplusGameAssistant = device.hasOplusGameAssistant,
            clues = clues,
            onOpenOplusGameAssistant = actions.openOplusGameAssistant,
            onOpenDisplaySettings = actions.openDisplaySettings,
            onOpenBatterySaverSettings = actions.openBatterySaverSettings,
            onDismiss = actions.dismissDisplayScalePrompt,
        )
    } else if (device.oplus && state.oplusPermissionMonitoringPrompt) {
        OplusPermissionMonitoringDialog(
            onOpenDeveloperSettings = actions.openDeveloperSettings,
            onOpenLocaleSettings = actions.openLocaleSettings,
            onOpenShizukuManual = actions.openShizukuManual,
            onDismissTemporarily = { actions.dismissOplusPermissionMonitoringPrompt(false) },
            onConfirmEnabled = { actions.dismissOplusPermissionMonitoringPrompt(true) },
        )
    }
}

/**
 * 检测到游戏已到达标题界面但画面存在缩放或模糊时的排查指引弹窗。
 * 仅作只读检测与手动设置指引，不代替用户修改任何系统或游戏助手开关。
 */
@Composable
private fun DisplayScaleAbnormalDialog(
    oplus: Boolean,
    hasOplusGameAssistant: Boolean,
    clues: List<DisplayClue>,
    onOpenOplusGameAssistant: () -> Unit,
    onOpenDisplaySettings: () -> Unit,
    onOpenBatterySaverSettings: () -> Unit,
    onDismiss: () -> Unit,
) {
    val showBatterySaver = clues.any { it is DisplayClue.PowerSaveMode }
    AlertDialog(
        onDismissRequest = onDismiss,
        icon = { Icon(M7Icons.Warning, null, tint = LocalBrand.current.warning) },
        title = { Text(tr(R.string.display_scale_dialog_title)) },
        text = {
            Column(
                Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text(tr(R.string.display_scale_dialog_intro), style = MaterialTheme.typography.bodyMedium)
                if (clues.isNotEmpty()) {
                    val clueLines = buildList {
                        for (clue in clues) {
                            add(
                                when (clue) {
                                    DisplayClue.PowerSaveMode -> tr(R.string.display_clue_power_save)
                                    is DisplayClue.DownscaleFactor -> tr(
                                        R.string.display_clue_downscale,
                                        String.format(Locale.ROOT, "%.2f", clue.factor),
                                    )
                                    is DisplayClue.BufferSize -> tr(R.string.display_clue_buffer_size, clue.size)
                                    DisplayClue.EyeProtect -> tr(R.string.display_clue_eye_protect)
                                    DisplayClue.LowResolutionSwitch -> tr(R.string.display_clue_low_resolution)
                                    DisplayClue.ColorCorrection -> tr(R.string.display_clue_color_correction)
                                }
                            )
                        }
                    }.joinToString("\n")
                    Notice(
                        "${tr(R.string.display_scale_dialog_clues_heading)}\n$clueLines",
                        tone = Tone.WARNING,
                        icon = M7Icons.Warning,
                    )
                }
                Text(
                    tr(if (oplus) R.string.display_scale_dialog_body_oplus else R.string.display_scale_dialog_body_generic),
                    style = MaterialTheme.typography.bodyMedium,
                )
                if (oplus && hasOplusGameAssistant) {
                    OutlinedButton(
                        onOpenOplusGameAssistant,
                        Modifier.fillMaxWidth().heightIn(min = 44.dp),
                    ) {
                        Text(tr(R.string.display_scale_open_game_assistant))
                        Spacer(Modifier.width(6.dp))
                        Icon(M7Icons.OpenInNew, null, Modifier.size(16.dp))
                    }
                }
                OutlinedButton(
                    onOpenDisplaySettings,
                    Modifier.fillMaxWidth().heightIn(min = 44.dp),
                ) {
                    Text(tr(R.string.honor_smart_resolution_open_settings))
                    Spacer(Modifier.width(6.dp))
                    Icon(M7Icons.OpenInNew, null, Modifier.size(16.dp))
                }
                if (showBatterySaver) {
                    OutlinedButton(
                        onOpenBatterySaverSettings,
                        Modifier.fillMaxWidth().heightIn(min = 44.dp),
                    ) {
                        Text(tr(R.string.display_scale_open_battery_saver))
                        Spacer(Modifier.width(6.dp))
                        Icon(M7Icons.OpenInNew, null, Modifier.size(16.dp))
                    }
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onDismiss) {
                Text(tr(R.string.display_scale_dialog_ok))
            }
        },
    )
}

/**
 * 荣耀设备出错时的「智能分辨率」强确认弹窗。
 * 禁止误点外部或返回键跳过；只有勾选确认已关闭后才允许点「已关闭，不再提示」写入持久状态。
 */
@Composable
private fun HonorSmartResolutionDialog(
    onOpenDisplaySettings: () -> Unit,
    onDismissTemporarily: () -> Unit,
    onConfirmClosed: () -> Unit,
) {
    var confirmed by rememberSaveable { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = {},
        properties = DialogProperties(dismissOnBackPress = false, dismissOnClickOutside = false),
        icon = { Icon(M7Icons.Warning, null, tint = LocalBrand.current.warning) },
        title = { Text(tr(R.string.honor_smart_resolution_dialog_title)) },
        text = {
            Column(
                Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text(tr(R.string.honor_smart_resolution_dialog_body), style = MaterialTheme.typography.bodyMedium)
                OutlinedButton(
                    onOpenDisplaySettings,
                    Modifier.fillMaxWidth().heightIn(min = 44.dp),
                ) {
                    Text(tr(R.string.honor_smart_resolution_open_settings))
                    Spacer(Modifier.width(6.dp))
                    Icon(M7Icons.OpenInNew, null, Modifier.size(16.dp))
                }
                Row(
                    Modifier
                        .fillMaxWidth()
                        .clip(MaterialTheme.shapes.small)
                        .toggleable(value = confirmed, role = Role.Checkbox) { confirmed = it }
                        .heightIn(min = 48.dp)
                        .padding(vertical = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Checkbox(checked = confirmed, onCheckedChange = null)
                    Spacer(Modifier.width(10.dp))
                    Text(
                        tr(R.string.honor_smart_resolution_confirm_checkbox),
                        style = MaterialTheme.typography.bodyMedium,
                    )
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onConfirmClosed, enabled = confirmed) {
                Text(tr(R.string.honor_smart_resolution_confirm_button))
            }
        },
        dismissButton = {
            TextButton(onClick = onDismissTemporarily) {
                Text(tr(R.string.honor_smart_resolution_later_button))
            }
        },
    )
}

/**
 * OPPO / 一加 / 真我设备在 Shizuku 模式下点按/启动异常时的「禁止权限监控」强确认弹窗。
 * 常规步骤默认展示，ColorOS 16.0.7+ 切英文步骤折叠在下方按需展开；只有勾选确认后才持久化不再弹出。
 */
@Composable
private fun OplusPermissionMonitoringDialog(
    onOpenDeveloperSettings: () -> Unit,
    onOpenLocaleSettings: () -> Unit,
    onOpenShizukuManual: () -> Unit,
    onDismissTemporarily: () -> Unit,
    onConfirmEnabled: () -> Unit,
) {
    var confirmed by rememberSaveable { mutableStateOf(false) }
    var showColorOs16Steps by rememberSaveable { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = {},
        properties = DialogProperties(dismissOnBackPress = false, dismissOnClickOutside = false),
        icon = { Icon(M7Icons.Warning, null, tint = LocalBrand.current.warning) },
        title = { Text(tr(R.string.oplus_permission_monitoring_dialog_title)) },
        text = {
            Column(
                Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text(tr(R.string.oplus_permission_monitoring_dialog_body), style = MaterialTheme.typography.bodyMedium)
                OutlinedButton(
                    onOpenDeveloperSettings,
                    Modifier.fillMaxWidth().heightIn(min = 44.dp),
                ) {
                    Text(tr(R.string.oplus_permission_monitoring_open_dev_settings))
                    Spacer(Modifier.width(6.dp))
                    Icon(M7Icons.OpenInNew, null, Modifier.size(16.dp))
                }
                Column {
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .clip(MaterialTheme.shapes.small)
                            .clickable(role = Role.Button) { showColorOs16Steps = !showColorOs16Steps }
                            .heightIn(min = 44.dp)
                            .padding(vertical = 4.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            tr(R.string.oplus_permission_monitoring_coloros16_toggle),
                            Modifier.weight(1f),
                            style = MaterialTheme.typography.labelLarge,
                            color = MaterialTheme.colorScheme.primary,
                        )
                        Icon(
                            M7Icons.ExpandMore, null,
                            Modifier.rotate(if (showColorOs16Steps) 180f else 0f),
                            tint = MaterialTheme.colorScheme.primary,
                        )
                    }
                    AnimatedVisibility(showColorOs16Steps) {
                        Column(
                            Modifier.padding(top = 6.dp),
                            verticalArrangement = Arrangement.spacedBy(8.dp),
                        ) {
                            Text(
                                tr(R.string.oplus_permission_monitoring_coloros16_body),
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                            OutlinedButton(
                                onOpenLocaleSettings,
                                Modifier.fillMaxWidth().heightIn(min = 44.dp),
                            ) {
                                Text(tr(R.string.oplus_permission_monitoring_open_locale_settings))
                                Spacer(Modifier.width(6.dp))
                                Icon(M7Icons.OpenInNew, null, Modifier.size(16.dp))
                            }
                            TextButton(
                                onOpenShizukuManual,
                                Modifier.align(Alignment.End),
                            ) {
                                Text(tr(R.string.shizuku_manual))
                                Spacer(Modifier.width(6.dp))
                                Icon(M7Icons.OpenInNew, null, Modifier.size(16.dp))
                            }
                        }
                    }
                }
                Row(
                    Modifier
                        .fillMaxWidth()
                        .clip(MaterialTheme.shapes.small)
                        .toggleable(value = confirmed, role = Role.Checkbox) { confirmed = it }
                        .heightIn(min = 48.dp)
                        .padding(vertical = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Checkbox(checked = confirmed, onCheckedChange = null)
                    Spacer(Modifier.width(10.dp))
                    Text(
                        tr(R.string.oplus_permission_monitoring_confirm_checkbox),
                        style = MaterialTheme.typography.bodyMedium,
                    )
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onConfirmEnabled, enabled = confirmed) {
                Text(tr(R.string.oplus_permission_monitoring_confirm_button))
            }
        },
        dismissButton = {
            TextButton(onClick = onDismissTemporarily) {
                Text(tr(R.string.oplus_permission_monitoring_later_button))
            }
        },
    )
}

/**
 * 正式构建中检测到安装包签名与官方发布证书不一致时的启动警告弹窗。
 * 每次打开软件都会提示，不阻断继续使用，引导卸载后从官方渠道重新下载完整包。
 */
@Composable
private fun UnofficialSignatureDialog(
    onOpenGitHub: () -> Unit,
    onOpenMirror: () -> Unit,
    onDismiss: () -> Unit,
) {
    AlertDialog(
        onDismissRequest = {},
        properties = DialogProperties(dismissOnBackPress = false, dismissOnClickOutside = false),
        icon = { Icon(M7Icons.Warning, null, tint = LocalBrand.current.warning) },
        title = { Text(tr(R.string.unofficial_signature_dialog_title)) },
        text = {
            Column(
                Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(12.dp),
            ) {
                Text(tr(R.string.unofficial_signature_dialog_body), style = MaterialTheme.typography.bodyMedium)
                OutlinedButton(
                    onOpenGitHub,
                    Modifier.fillMaxWidth().heightIn(min = 44.dp),
                ) {
                    Text(tr(R.string.update_open_github))
                    Spacer(Modifier.width(6.dp))
                    Icon(M7Icons.OpenInNew, null, Modifier.size(16.dp))
                }
                OutlinedButton(
                    onOpenMirror,
                    Modifier.fillMaxWidth().heightIn(min = 44.dp),
                ) {
                    Text(tr(R.string.update_open_mirror))
                    Spacer(Modifier.width(6.dp))
                    Icon(M7Icons.OpenInNew, null, Modifier.size(16.dp))
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onDismiss) {
                Text(tr(R.string.unofficial_signature_dialog_continue))
            }
        },
    )
}
