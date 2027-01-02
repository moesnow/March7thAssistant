package top.m7a.ui

import android.os.SystemClock
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.tween
import androidx.compose.foundation.border
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsHoveredAsState
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.absolutePadding
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import java.time.LocalDate
import kotlinx.coroutines.delay
import kotlin.math.PI
import kotlin.math.cos
import top.m7a.CloudStage
import top.m7a.GameClient
import top.m7a.GamePreviewSource
import top.m7a.PermissionState
import top.m7a.Privilege
import top.m7a.R
import top.m7a.RunMode
import top.m7a.ServiceState
import top.m7a.StepResult
import top.m7a.StepStatus
import top.m7a.TaskConfig
import top.m7a.TaskId
import top.m7a.TaskPhase
import top.m7a.TaskState
import top.m7a.handOff
import top.m7a.homeEvent
import top.m7a.idle
import top.m7a.isSupportedIn
import top.m7a.parseGameExitDetails
import top.m7a.plannedSteps
import top.m7a.progress
import top.m7a.withGameClient

private class Headline(
    val pill: Int, val tone: Tone, val title: String, val detail: String, val art: Int, val icon: ImageVector? = null,
) {
    constructor(result: RunNotice, title: String, detail: String, art: Int) :
        this(result.pill, result.level.tone, title, detail, art, result.level.icon)
}

internal const val SLOW_GAME_START_NOTICE_MS = 180_000L

/**
 * 等待游戏就绪超过 3 分钟前返回剩余毫秒数，已超过返回 0；
 * 不在等待游戏阶段、提示手动登录或正在云游戏排队时返回 null。
 */
internal fun slowGameStartRemainingMs(state: TaskState, nowElapsedMs: Long): Long? {
    if (state.phase != TaskPhase.WAITING_FOR_GAME) return null
    if (state.gameNoticeText != null || state.cloudStage == CloudStage.QUEUE) return null
    val since = state.waitingForGameSince ?: return null
    val elapsed = (nowElapsedMs - since).coerceAtLeast(0L)
    return (SLOW_GAME_START_NOTICE_MS - elapsed).coerceAtLeast(0L)
}

/** 慢启动轻提示文案片段；所有设备都会附带显示/省电排查行，荣耀与 OPPO 系设备再追加各自专属提示。 */
internal fun slowGameStartNoticeParts(
    cloud: Boolean,
    honor: Boolean,
    oplusShizuku: Boolean = false,
    oplus: Boolean = oplusShizuku,
): List<Int> = buildList {
    add(if (cloud) R.string.home_slow_start_cloud_notice else R.string.home_slow_start_notice)
    add(R.string.home_slow_start_display_notice)
    if (honor) add(R.string.home_slow_start_honor_notice)
    if (oplus) add(R.string.home_slow_start_oplus_display_notice)
    if (oplusShizuku) add(R.string.home_slow_start_oplus_notice)
}

/** 启动期连续点按标题界面仍无响应时的即时轻提示文案片段。 */
internal fun startupInputUnresponsiveNoticeParts(
    honor: Boolean,
    oplusShizuku: Boolean,
    miuiShizuku: Boolean,
): List<Int> = buildList {
    add(R.string.home_startup_unresponsive_notice)
    when {
        oplusShizuku -> add(R.string.home_slow_start_oplus_notice)
        miuiShizuku -> add(R.string.home_startup_unresponsive_miui_notice)
        honor -> add(R.string.home_slow_start_honor_notice)
    }
}

/** 启动期检测到标题文字已出现但 1:1 模板持续失配（画面缩放或模糊）时的即时轻提示文案片段。 */
internal fun startupDisplayDegradedNoticeParts(
    honor: Boolean,
    oplus: Boolean,
    vivo: Boolean = false,
): List<Int> = buildList {
    add(R.string.home_startup_display_degraded_notice)
    when {
        oplus -> add(R.string.home_slow_start_oplus_display_notice)
        honor -> add(R.string.home_slow_start_honor_notice)
        vivo -> add(R.string.home_slow_start_vivo_display_notice)
    }
}

/** 空闲时通过公开只读接口检测到的省电/无障碍色彩前置提醒，仅提示不阻止开始。 */
internal fun preflightDisplayNoticeParts(
    powerSaveMode: Boolean?,
    colorCorrectionActive: Boolean?,
): List<Int> = buildList {
    if (powerSaveMode == true) add(R.string.home_preflight_power_save_notice)
    if (colorCorrectionActive == true) add(R.string.home_preflight_color_correction_notice)
}

/** 空闲时通过公开只读接口检测到未关闭电池优化的前置提醒，仅提示不阻止开始。 */
internal fun shouldShowBatteryOptimizationPreflight(ignoringBatteryOptimizations: Boolean?): Boolean =
    ignoringBatteryOptimizations == false

internal val TaskState.showConfigFallbackBeforeStart: Boolean
    get() = configFallback && !busy

/** 已授权待机且处于手机游戏模式时，在首页「用哪个游戏」行提醒可切换网页版，避免老用户看不到新模式。 */
internal fun shouldShowWebModeRowHint(state: TaskState): Boolean =
    state.config.runMode == RunMode.ADB &&
        !state.busy &&
        state.permission == PermissionState.READY

@Composable
private fun headline(state: TaskState, web: WebSetup?, chooser: Boolean): Headline {
    val task = tr(state.runTaskTitle)
    val result = state.runNotice
    val webRun = state.config.runMode == RunMode.WEBVIEW_CLOUD
    return when {
        state.service == ServiceState.RECOVERING -> Headline(
            R.string.pill_working, state.service.noticeLevel.tone,
            tr(R.string.home_recovering), tr(R.string.home_recovering_detail), R.drawable.chibi_typing,
            icon = state.service.noticeLevel.icon,
        )
        // 网页版运行时画面就在页面上方，这里说清在做什么、要留在小助手里。
        webRun && state.phase == TaskPhase.PREPARING -> Headline(
            R.string.pill_running, Tone.ACTIVE, tr(R.string.phase_preparing),
            tr(R.string.home_web_preparing_detail) + "\n" + tr(R.string.web_run_keep), R.drawable.chibi_typing,
        )
        webRun && state.phase == TaskPhase.WAITING_FOR_GAME -> Headline(
            R.string.pill_running, Tone.ACTIVE, tr(webRunStatus(state) ?: R.string.web_run_opening),
            when (state.cloudStage) {
                CloudStage.QUEUE -> cloudDetail(state)
                CloudStage.GAME -> tr(R.string.home_web_entering_detail)
                else -> {
                    val detailRes = webLobbyDetailRes(state.config.cloudQueueMinutes)
                    if (detailRes == R.string.home_web_lobby_detail_unlimited) tr(detailRes)
                    else tr(detailRes, state.config.cloudQueueMinutes)
                }
            },
            R.drawable.chibi_typing,
        )
        webRun && state.phase == TaskPhase.RUNNING -> {
            val current = state.steps.progress()
            val keep = tr(R.string.web_run_keep)
            Headline(
                R.string.pill_running, Tone.ACTIVE, tr(R.string.home_running, task),
                if (current == null) keep
                else tr(R.string.home_running_step, stepName(current.step), current.number, current.total) + "\n" + keep,
                R.drawable.chibi_typing,
            )
        }
        state.phase == TaskPhase.PAUSED -> Headline(
            R.string.phase_paused, NoticeLevel.WARNING.tone, tr(R.string.home_web_paused),
            tr(webPauseReason(state.pauseReason)) + "\n" + tr(R.string.home_web_paused_detail, PAUSE_AUTO_STOP_MINUTES),
            R.drawable.chibi_full, icon = M7Icons.Pause,
        )
        webRun && state.phase == TaskPhase.CLEANING -> Headline(
            R.string.pill_working, Tone.ACTIVE, tr(R.string.web_run_cleaning), tr(R.string.home_web_cleaning_detail),
            R.drawable.chibi_typing,
        )
        state.phase == TaskPhase.PREPARING -> Headline(
            R.string.pill_running, Tone.ACTIVE, tr(R.string.phase_preparing), tr(R.string.home_preparing_detail), R.drawable.chibi_typing
        )
        state.switchingAccount -> Headline(
            R.string.pill_running, Tone.ACTIVE, tr(R.string.phase_switching),
            tr(R.string.home_switching_detail), R.drawable.chibi_typing,
        )
        state.phase == TaskPhase.WAITING_FOR_GAME && state.config.gameClient.cloud && state.gameNoticeText == null -> Headline(
            R.string.pill_running, Tone.ACTIVE,
            tr(if (state.cloudStage == CloudStage.QUEUE) R.string.home_cloud_queue else R.string.home_launching),
            cloudDetail(state), R.drawable.chibi_typing,
        )
        state.phase == TaskPhase.WAITING_FOR_GAME -> Headline(
            R.string.pill_running, Tone.ACTIVE, tr(R.string.home_launching),
            tr(state.gameProgressDetail), R.drawable.chibi_typing,
        )
        state.phase == TaskPhase.RUNNING -> {
            val detail = tr(state.gameProgressDetail)
            val current = state.steps.progress()
            Headline(
                R.string.pill_running, Tone.ACTIVE, tr(R.string.home_running, task),
                if (current == null) detail else tr(R.string.home_running_step, stepName(current.step), current.number, current.total) + "\n" + detail,
                R.drawable.chibi_typing,
            )
        }
        state.phase == TaskPhase.STOPPING -> Headline(
            R.string.pill_working, NoticeEvent.IN_PROGRESS.level.tone,
            tr(R.string.phase_stopping), tr(R.string.home_stopping_detail), R.drawable.chibi_typing,
        )
        state.phase == TaskPhase.CLEANING -> Headline(
            R.string.pill_working, Tone.ACTIVE, tr(R.string.phase_cleaning), tr(R.string.home_cleaning_detail), R.drawable.chibi_typing
        )
        // 网页版的 WebView 用不了时，上一轮的结果也帮不上忙，先说清要更新还是换方式。
        web == WebSetup.VERSION_LOW -> Headline(
            R.string.pill_update, NoticeLevel.WARNING.tone, tr(R.string.home_web_version_low),
            tr(R.string.home_web_version_low_detail), R.drawable.chibi_lost, icon = NoticeLevel.WARNING.icon,
        )
        web == WebSetup.UNSUPPORTED -> Headline(
            R.string.pill_unsupported, NoticeEvent.FAILED.level.tone, tr(R.string.home_web_unsupported),
            tr(R.string.home_web_unsupported_detail), R.drawable.chibi_lost, icon = NoticeEvent.FAILED.level.icon,
        )
        result == RunNotice.PARTIAL -> Headline(
            result, tr(R.string.home_partial, state.failedStepCount),
            tr(R.string.home_partial_detail), R.drawable.chibi_lost,
        )
        result == RunNotice.HANDOFF -> state.handOff!!.text.let {
            Headline(it.pill, result.level.tone, tr(it.title), tr(it.detail), it.art, result.level.icon)
        }
        result == RunNotice.FAILED -> Headline(
            result, tr(R.string.home_failed), tr(R.string.home_failed_detail), R.drawable.chibi_lost
        )
        web == WebSetup.CHECKING -> Headline(
            R.string.pill_checking, Tone.ACTIVE, tr(R.string.home_web_checking), tr(R.string.home_web_checking_detail),
            R.drawable.chibi_typing,
        )
        web == WebSetup.LOGIN -> Headline(
            R.string.pill_login, NoticeLevel.WARNING.tone, tr(R.string.home_web_login), tr(R.string.home_web_login_detail),
            R.drawable.overview_ok, icon = NoticeLevel.WARNING.icon,
        )
        web == null && state.permission == PermissionState.CHECKING -> Headline(
            R.string.pill_working, state.permissionLevel.tone, tr(R.string.permission_checking_root), "",
            R.drawable.chibi_typing, icon = state.permissionLevel.icon,
        )
        web == null && state.permissionLevel == NoticeLevel.ERROR -> Headline(
            permissionLabel(state.privilege, state.permission), state.permissionLevel.tone, tr(R.string.error_root_title),
            tr(rootPermissionHint(state.privilege, state.permission) ?: R.string.error_root_advice), R.drawable.chibi_lost,
            icon = state.permissionLevel.icon,
        )
        web == null && state.permission != PermissionState.READY -> Headline(
            R.string.pill_setup, state.permissionLevel.tone, tr(R.string.home_setup),
            tr(
                rootPermissionHint(state.privilege, state.permission)
                    ?: if (chooser) R.string.home_setup_choose_detail else R.string.home_setup_detail
            ),
            R.drawable.overview_ok,
            icon = state.permissionLevel.icon,
        )
        result == RunNotice.COMPLETED -> Headline(
            result, tr(R.string.home_done, task),
            state.summary ?: tr(R.string.home_done_detail), R.drawable.chibi_wave,
        )
        result == RunNotice.STOPPED -> Headline(
            result, tr(R.string.phase_stopped), tr(R.string.home_stopped_detail), R.drawable.chibi_full
        )
        web == WebSetup.INDETERMINATE -> Headline(
            R.string.pill_unconfirmed, NoticeLevel.WARNING.tone, tr(R.string.home_web_indeterminate),
            tr(R.string.home_web_indeterminate_detail), R.drawable.chibi_full, icon = NoticeLevel.WARNING.icon,
        )
        web != null -> Headline(
            R.string.pill_ready, Tone.SUCCESS, tr(R.string.home_ready), tr(R.string.home_web_ready_detail), R.drawable.chibi_full
        )
        else -> Headline(
            R.string.pill_ready, Tone.SUCCESS, tr(R.string.home_ready), tr(R.string.home_ready_detail), R.drawable.chibi_full
        )
    }
}

@Composable
internal fun HomeScreen(
    state: TaskState,
    lastLog: String?,
    actions: AppActions,
    navigator: Navigator,
    appearance: Appearance,
    openTheme: () -> Unit,
    updateVersion: String?,
    gamePreview: GamePreviewSource?,
    device: DeviceInfo,
) {
    val web = if (state.config.runMode == RunMode.WEBVIEW_CLOUD) webSetup(state, device.webLoginRemembered) else null
    // 还没授权时把「用哪个游戏」摆在首页，新用户一眼就能看到免授权的网页版。
    val chooser = web == null && !state.busy &&
        state.permission != PermissionState.READY && state.permission != PermissionState.CHECKING
    val finished = !state.busy && state.runNotice != null
    val started = state.steps.any { it.status in setOf(StepStatus.DONE, StepStatus.FAILED, StepStatus.STOPPED) }
    // 有步骤失败时结果卡已经说清了情况，不再显示通用的错误卡。
    val stepFailure = state.failedStepCount > 0
    // 停在要用户自己处理的地方时，说明卡写清接下来做什么，代替错误卡和结果卡。
    val handOff = state.handOff.takeUnless { state.busy }
    val webReady = web == WebSetup.READY || web == WebSetup.INDETERMINATE
    val error = errorInfo(
        state.noticeCode,
        shizukuAndroid17Warning = state.shizukuAndroid17Warning,
        client = state.config.gameClient,
        privilege = state.privilege,
        honor = device.honor,
        oplus = device.oplus,
        miui = device.miui,
        vivo = device.vivo,
        gameExitDetails = parseGameExitDetails(state.gameExitDetails),
        shizukuStopped = state.shizukuStopped,
        shizukuStopRisk = state.shizukuStopRisk,
        game = state.game,
        runMode = state.config.runMode,
    ).takeUnless {
        // 版本过低由下面的更新说明代替错误卡。
        state.busy || stepFailure || handOff != null ||
            (web == WebSetup.VERSION_LOW && state.noticeCode == "webview_version_low")
    }
    val showResult = finished && handOff == null && state.steps.isNotEmpty() &&
        (state.phase == TaskPhase.SUCCEEDED || stepFailure || started)
    // 首页大按钮只跑首页任务；从任务页单独开始的任务不改它。
    val homeTask = homeTaskFor(device.homeTask, state.config.runMode)
    var pickingHomeTask by rememberSaveable { mutableStateOf(false) }
    var showStopChoice by rememberSaveable { mutableStateOf(false) }
    val idle = plannedSteps(homeTask, state.config, LocalDate.now().dayOfWeek.value).idle
    val openHomeTask = { navigator.openRoute(Route(SubPage.TASK, taskPageArg(homeTask.page))) }
    // 登录网络重试时游戏窗口可以不变，计时器也要随具体提示的出现和撤下重新判断。
    val gameNotice = state.gameNoticeText
    var slowStartup by remember(state.waitingForGameSince, state.phase, gameNotice, state.cloudStage) {
        mutableStateOf(slowGameStartRemainingMs(state, SystemClock.elapsedRealtime()) == 0L)
    }
    LaunchedEffect(state.waitingForGameSince, state.phase, gameNotice, state.cloudStage) {
        val remaining = slowGameStartRemainingMs(state, SystemClock.elapsedRealtime())
        when {
            remaining == null -> slowStartup = false
            remaining == 0L -> slowStartup = true
            else -> {
                slowStartup = false
                delay(remaining)
                slowStartup = true
            }
        }
    }
    Column(Modifier.fillMaxSize()) {
        Column(
            Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            FlowRow(
                Modifier.fillMaxWidth().evernightBackground(alpha = 0.82f).padding(horizontal = 4.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                Row(
                    Modifier.align(Alignment.CenterVertically),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    BrandLogo()
                    Spacer(Modifier.width(10.dp))
                    Text(assistantName(), style = MaterialTheme.typography.titleLarge)
                }
                if (updateVersion != null) {
                    val description = tr(R.string.update_home_description, updateVersion)
                    Box(
                        Modifier.align(Alignment.CenterVertically).clip(CircleShape)
                            .clickable(role = Role.Button) { navigator.open(SubPage.UPDATE) }
                            .semantics { contentDescription = description }
                            .heightIn(min = 48.dp),
                        contentAlignment = Alignment.Center,
                    ) {
                        val colors = Tone.ACTIVE.colors()
                        val night = LocalEvernight.current
                        val foreground = if (night) colors.accent else colors.content
                        val background = if (night) {
                            // 遮住标题栏的忆灵装饰，避免图案透过更新入口的文字。
                            colors.accent.copy(alpha = 0.10f).compositeOver(MaterialTheme.colorScheme.background)
                        } else colors.container
                        Row(
                            Modifier.clip(CircleShape).background(background).padding(start = 12.dp, end = 8.dp, top = 6.dp, bottom = 6.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(tr(R.string.update_home_indicator), style = MaterialTheme.typography.labelLarge, color = foreground)
                            Icon(M7Icons.ChevronRight, null, Modifier.size(18.dp), tint = foreground)
                        }
                    }
                }
            }
            Hero(state, appearance, openTheme, idle, web, chooser)
            if (chooser) {
                SectionLabel(tr(R.string.game_choice))
                GameChoiceOptions(state, actions, compact = true)
            }
            if (web == WebSetup.VERSION_LOW && !state.busy) {
                WebViewUpdateCard(state, actions, showUpdate = false)
            }
            gameNotice?.let { Notice(state.gameNoticeLevel, tr(it)) }
            val degraded = state.degradedNotices()
            if (degraded.isNotEmpty()) {
                Notice(NoticeEvent.DEGRADED.level, degraded.map { tr(it) }.joinToString("\n"))
            }
            val previewDisplay = state.displayId
            if (gamePreview != null && previewDisplay != null && state.service == ServiceState.CONNECTED &&
                (state.phase == TaskPhase.WAITING_FOR_GAME || state.phase == TaskPhase.RUNNING)
            ) {
                GamePreviewCard(gamePreview, previewDisplay, gameOnVirtualScreen = state.gameDisplayId == previewDisplay)
            }
            val oplusShizuku = device.oplus && state.privilege == Privilege.SHIZUKU
            val miuiShizuku = device.miui && state.privilege == Privilege.SHIZUKU
            val warning = state.startupWarning
            if (warning != null) {
                val parts = if (warning == NoticeEvent.DEGRADED) {
                    startupDisplayDegradedNoticeParts(device.honor, device.oplus, vivo = device.vivo)
                } else {
                    startupInputUnresponsiveNoticeParts(device.honor, oplusShizuku, miuiShizuku)
                }
                Notice(warning.level, parts.map { tr(it) }.joinToString("\n"))
            } else if (slowStartup) {
                val slowNotice = slowGameStartNoticeParts(
                    state.config.gameClient.cloud, device.honor, oplusShizuku, oplus = device.oplus,
                )
                    .map { tr(it) }
                    .joinToString("\n")
                Notice(slowNotice, tone = NoticeEvent.IN_PROGRESS.level.tone, icon = M7Icons.Hourglass)
            }
            if (!state.busy && web == null) {
                // Android 17 上的旧版 Shizuku 打开游戏后不久就会停止，开始前先提醒换装；错误卡已经在说这件事时不重复。
                val android17StopCard = error != null && state.errorCode == "disconnected" && state.shizukuStopped
                if (state.shizukuStopRisk && !android17StopCard) {
                    Notice(
                        NoticeLevel.WARNING, tr(R.string.home_shizuku_android17_notice),
                        actionLabel = tr(R.string.home_shizuku_android17_action),
                        onAction = { navigator.open(SubPage.GUIDE) },
                    )
                }
                val preflightNotices = preflightDisplayNoticeParts(device.powerSaveMode, device.colorCorrectionActive)
                if (preflightNotices.isNotEmpty()) {
                    Notice(NoticeLevel.WARNING, preflightNotices.map { tr(it) }.joinToString("\n"))
                }
                if (shouldShowBatteryOptimizationPreflight(device.ignoringBatteryOptimizations)) {
                    Notice(
                        tr(R.string.home_preflight_battery_optimization_notice),
                        tone = NoticeLevel.WARNING.tone,
                        icon = M7Icons.Battery,
                        actionLabel = tr(R.string.home_preflight_battery_optimization_action),
                        onAction = actions.openAppSettings,
                    )
                }
            }
            if (error != null) {
                ErrorCard(error, state, actions, navigator)
            }
            if (showResult) {
                ResultCard(tr(state.runTaskTitle), state.steps, navigator, reportable = stepFailure)
                if (stepFailure) {
                    Notice(tr(R.string.result_retry))
                }
            }
            if (handOff != null) {
                HomeHandOffCard(handOff, ready = webReady, actions, navigator)
            } else if (webReady && !state.busy) {
                state.homeEvent()?.let { HomeEventCard(it, state, navigator) }
            }
            Row(Modifier.height(IntrinsicSize.Min), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                if (web != null) {
                    Tile(
                        Modifier.weight(1f).fillMaxHeight(),
                        icon = M7Icons.Web,
                        // 运行中和「当前任务」一样提示不能换，不再显示「可以开始」。
                        tone = if (state.busy) Tone.ACTIVE else web.tone,
                        label = tr(R.string.game_choice),
                        value = tr(R.string.run_mode_web),
                        status = tr(if (state.busy) R.string.home_task_locked else web.status),
                        onClick = { navigator.open(SubPage.RUN_MODE) },
                    )
                } else {
                    Tile(
                        Modifier.weight(1f).fillMaxHeight(),
                        icon = M7Icons.Shield,
                        tone = state.permissionLevel.tone,
                        label = tr(R.string.home_permission),
                        value = tr(state.privilege.title),
                        status = tr(permissionLabel(state.privilege, state.permission)),
                        onClick = { navigator.open(SubPage.GUIDE) },
                    )
                }
                Tile(
                    Modifier.weight(1f).fillMaxHeight(),
                    icon = homeTask.icon,
                    tone = Tone.ACTIVE,
                    label = tr(R.string.home_task),
                    value = tr(homeTask.title),
                    status = tr(R.string.home_task_change),
                    onClick = { pickingHomeTask = true },
                )
            }
            PanelCard(padding = PaddingValues(0.dp)) {
                if (web != null) {
                    WebAccountRow(state, device.webLoginRemembered, actions, navigator)
                } else {
                    val webHint = shouldShowWebModeRowHint(state)
                    SettingRow(
                        tr(R.string.game_choice),
                        icon = state.config.gameChoice.icon,
                        iconTone = Tone.ACTIVE,
                        value = if (webHint) gameChoiceWithPrivilege(state) else null,
                        summary = if (webHint) tr(R.string.home_game_choice_web_hint) else gameChoiceWithPrivilege(state),
                        titleBadge = if (webHint) {
                            { ModeTag(tr(R.string.home_game_choice_web_tag), highlight = true) }
                        } else null,
                        enabled = !state.busy,
                        onClick = { navigator.open(SubPage.RUN_MODE) },
                    )
                    RowDivider()
                    SettingRow(
                        tr(R.string.status_title),
                        icon = M7Icons.Display,
                        iconTone = if (state.displayId != null) Tone.ACTIVE else Tone.NEUTRAL,
                        summary = runSummary(state),
                        onClick = { navigator.open(SubPage.STATUS) },
                    )
                }
                if (state.busy && lastLog != null) {
                    RowDivider()
                    SettingRow(
                        tr(R.string.home_latest_log),
                        icon = M7Icons.Logs,
                        iconTone = Tone.NEUTRAL,
                        summary = lastLog,
                        summaryMaxLines = 2,
                        onClick = { navigator.openTab(Tab.LOGS) },
                    )
                }
            }
            if (!state.busy) {
                val tip = when {
                    web != null -> R.string.home_tip_web
                    state.config.gameClient.cloud -> R.string.home_tip_cloud
                    else -> R.string.home_tip_cold_start
                }
                Notice(NoticeLevel.INFO, tr(tip))
                Notice(NoticeLevel.INFO, tr(R.string.home_tip_mobile_stability))
            }
        }
        // 与开始按钮一起固定在滚动区域外，直接从首页运行也能看到回退提醒。
        if (state.showConfigFallbackBeforeStart) {
            ConfigFallbackNotice(Modifier.padding(horizontal = 16.dp))
        }
        Box(Modifier.padding(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 12.dp)) {
            val winding = state.service == ServiceState.RECOVERING ||
                state.phase == TaskPhase.STOPPING || state.phase == TaskPhase.CLEANING
            when {
                // 网页版暂停后由用户决定继续还是停止。
                state.phase == TaskPhase.PAUSED -> Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    val (resuming, resume) = rememberResume(state, actions)
                    BigActionButton(
                        tr(R.string.web_stop_task), actions.stop, Modifier.weight(1f), icon = M7Icons.Stop, style = ActionStyle.STOP,
                    )
                    BigActionButton(
                        tr(if (resuming) R.string.web_resuming else R.string.web_resume), resume, Modifier.weight(1f),
                        icon = M7Icons.Play, enabled = !resuming, loading = resuming,
                    )
                }
                state.busy -> BigActionButton(
                    tr(
                        when {
                            state.service == ServiceState.RECOVERING -> R.string.service_recovering
                            web != null && state.phase == TaskPhase.CLEANING -> R.string.web_run_cleaning
                            winding -> state.phase.stopLabel
                            else -> R.string.stop
                        }
                    ),
                    {
                        if (state.rotation != null && !winding) showStopChoice = true else actions.stop()
                    },
                    icon = M7Icons.Stop, style = ActionStyle.STOP, enabled = !winding, loading = winding,
                )
                web == WebSetup.CHECKING -> BigActionButton(
                    tr(R.string.home_web_checking_action), {}, icon = M7Icons.Web, enabled = false, loading = true,
                )
                web == WebSetup.VERSION_LOW -> BigActionButton(tr(R.string.web_update), actions.openWebViewUpdate, icon = M7Icons.Download)
                web == WebSetup.UNSUPPORTED -> BigActionButton(
                    tr(R.string.web_switch_mode), { navigator.open(SubPage.RUN_MODE) }, icon = M7Icons.Swap, style = ActionStyle.PLAIN,
                )
                web == WebSetup.LOGIN -> BigActionButton(
                    tr(R.string.home_web_login_action), { navigator.open(SubPage.WEB_LOGIN) }, icon = M7Icons.Login,
                )
                web != null && idle -> BigActionButton(
                    tr(R.string.go_enable), openHomeTask, icon = M7Icons.Tasks, style = ActionStyle.PLAIN,
                )
                web != null -> BigActionButton(
                    tr(R.string.start_task, tr(homeTask.title)), { actions.startTask(homeTask) }, icon = M7Icons.Play,
                )
                state.permission == PermissionState.CHECKING -> BigActionButton(
                    tr(R.string.start_task, tr(homeTask.title)), {}, icon = M7Icons.Play,
                    enabled = false, loading = true,
                )
                state.permission != PermissionState.READY -> BigActionButton(
                    tr(R.string.go_authorize), { navigator.open(SubPage.GUIDE) }, icon = M7Icons.Shield, style = ActionStyle.PLAIN,
                )
                idle -> BigActionButton(
                    tr(R.string.go_enable), openHomeTask, icon = M7Icons.Tasks, style = ActionStyle.PLAIN,
                )
                else -> BigActionButton(
                    tr(R.string.start_task, tr(homeTask.title)), { actions.startTask(homeTask) }, icon = M7Icons.Play,
                )
            }
        }
    }
    if (pickingHomeTask) {
        HomeTaskDialog(
            homeTask, state.config.runMode,
            onSelect = {
                actions.setHomeTask(it)
                pickingHomeTask = false
            },
            onOpenSettings = {
                pickingHomeTask = false
                openHomeTask()
            },
            onDismiss = { pickingHomeTask = false },
        )
    }
    if (showStopChoice) {
        AlertDialog(
            onDismissRequest = { showStopChoice = false },
            title = { Text(tr(R.string.accounts_stop_title)) },
            text = {
                Column {
                    Text(
                        tr(R.string.accounts_stop_body),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    Spacer(Modifier.height(8.dp))
                    TextButton({
                        showStopChoice = false
                        actions.stopCurrentAccount()
                    }) { Text(tr(R.string.accounts_stop_current)) }
                    TextButton({
                        showStopChoice = false
                        actions.stop()
                    }) { Text(tr(R.string.accounts_stop_all)) }
                }
            },
            confirmButton = { TextButton({ showStopChoice = false }) { Text(tr(R.string.cancel)) } },
        )
    }
}

/** 选首页任务：首页大按钮每次跑的那一项。周常和专项在任务页里单独开始。 */
@Composable
private fun HomeTaskDialog(
    current: TaskId,
    mode: RunMode,
    onSelect: (TaskId) -> Unit,
    onOpenSettings: () -> Unit,
    onDismiss: () -> Unit,
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        confirmButton = { TextButton(onClick = onDismiss) { Text(tr(R.string.cancel)) } },
        dismissButton = { TextButton(onClick = onOpenSettings) { Text(tr(R.string.home_task_settings)) } },
        title = { Text(tr(R.string.home_task_dialog_title)) },
        text = {
            Column(Modifier.selectableGroup()) {
                Text(
                    tr(R.string.home_task_dialog_body), Modifier.padding(bottom = 8.dp),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                for (task in HOME_TASKS.filter { it.isSupportedIn(mode) }) {
                    Row(
                        Modifier
                            .fillMaxWidth()
                            .clip(MaterialTheme.shapes.small)
                            .selectable(selected = task == current, role = Role.RadioButton) { onSelect(task) }
                            .heightIn(min = 56.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        RadioButton(task == current, null, Modifier.padding(end = 16.dp))
                        Column(Modifier.padding(vertical = 8.dp)) {
                            Text(tr(task.title), style = MaterialTheme.typography.bodyLarge)
                            Text(
                                tr(homeTaskDetail(task)), style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }
                }
            }
        },
    )
}

private fun homeTaskDetail(task: TaskId): Int = when (task) {
    TaskId.MAIN -> R.string.home_task_main_detail
    TaskId.DAILY -> R.string.home_task_daily_detail
    TaskId.POWER -> R.string.home_task_power_detail
    else -> R.string.home_task_routine_detail
}

private val TaskPhase.stopLabel: Int
    get() = if (this == TaskPhase.CLEANING) R.string.phase_cleaning else R.string.phase_stopping

@Composable
internal fun runSummary(state: TaskState): String {
    if (state.service == ServiceState.RECOVERING) return tr(R.string.service_recovering)
    val display = state.displayId ?: return tr(
        if (state.busy) R.string.status_summary_starting else R.string.status_summary_idle
    )
    return tr(R.string.status_summary_running, display, tr(state.game.label))
}

@Composable
private fun Hero(
    state: TaskState, appearance: Appearance, openTheme: () -> Unit, idle: Boolean, web: WebSetup?, chooser: Boolean,
) {
    val brand = LocalBrand.current
    // 网页版先把 WebView 和登录弄好，再提示任务没有可做的内容。
    val hint = if (web == null || web == WebSetup.READY || web == WebSetup.INDETERMINATE) state.launchHint(idle) else null
    val head = if (hint != null) {
        Headline(
            R.string.pill_configure, NoticeLevel.WARNING.tone, tr(R.string.home_configure), tr(hint),
            R.drawable.overview_ok, icon = NoticeLevel.WARNING.icon,
        )
    } else headline(state, web, chooser)
    val active = LocalEvernight.current
    val revealing = appearance.intro == IntroPhase.AFTER_SWITCH
    // 只有中点时已经可见的卡片才渐变，稍后切回首页直接显示当前主题。
    val fade = remember { Animatable(if (active) 1f else 0f) }
    LaunchedEffect(active, revealing) {
        if (active && revealing) fade.animateTo(1f, tween(600, easing = { ((1 - cos(PI * it)) / 2).toFloat() }))
        else fade.snapTo(if (active) 1f else 0f)
    }
    val shape = MaterialTheme.shapes.extraLarge
    BoxWithConstraints(Modifier.fillMaxWidth().heightIn(min = HeroArtHeight)) {
        // 各姿势共享画幅，窄屏上给文字保留空间。
        val artWidth = minOf(HeroArtWidth, maxWidth * 0.42f)
        // 背景和星轨保留圆角，前景人偶可以弹到横幅上方。
        Box(Modifier.matchParentSize().clip(shape).background(Brush.linearGradient(listOf(brand.heroStart, brand.heroEnd)))) {
            if (appearance.intro != null) EvernightSky(false, artWidth / 2, Modifier.matchParentSize())
            if (active) {
                EvernightSky(true, artWidth / 2, Modifier.matchParentSize().graphicsLayer { alpha = if (revealing) fade.value else 1f })
            }
        }
        Column(Modifier.fillMaxWidth()) {
            val art = if (appearance.mascotDizzy) R.drawable.chibi_dizzy else themeArt(head.art)
            HeroArt(art, revealing, artWidth, onClick = { appearance.tap(TapSource.MASCOT) }) {
                Column(Modifier.fillMaxWidth().absolutePadding(left = 20.dp, right = artWidth, top = 12.dp, bottom = 12.dp)) {
                    HeroStatus(head, active && !appearance.shortcutUsed, openTheme)
                    Spacer(Modifier.height(8.dp))
                    Text(head.title, style = MaterialTheme.typography.headlineSmall)
                    if (head.detail.isNotEmpty()) {
                        Spacer(Modifier.height(4.dp))
                        Text(head.detail, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
            }
            if (state.busy && state.service != ServiceState.RECOVERING) {
                val paused = state.phase == TaskPhase.PAUSED
                PhaseBar(
                    if (paused) state.pausedPhase else state.phase,
                    Modifier.padding(start = 20.dp, end = 20.dp, bottom = 18.dp), paused = paused,
                    switchStage = state.accountSwitchStage, switching = state.switchingAccount,
                )
            }
        }
        appearance.hint?.let { FloatingTapHint(it, Modifier.matchParentSize().clip(shape)) }
    }
}

/** 窄屏下主题捷径合入状态胶囊时，优先保留本轮结果图标。 */
internal fun collapsedHeroIcon(statusIcon: ImageVector?): ImageVector = statusIcon ?: M7Icons.Palette

@Composable
private fun HeroStatus(head: Headline, showShortcut: Boolean, openTheme: () -> Unit) {
    val container = if (LocalEvernight.current) Color.Black.copy(alpha = 72 / 255f) else LocalBrand.current.card.copy(alpha = 0.72f)
    val status = tr(head.pill)
    Layout(modifier = Modifier.fillMaxWidth(), content = {
        StatusPill(status, head.tone, container = container, indicator = head.icon)
        if (showShortcut) {
            ThemeShortcut(openTheme)
            val label = tr(R.string.evernight_theme_shortcut)
            StatusPill(status, head.tone,
                Modifier.clickable(role = Role.Button, onClickLabel = label, onClick = openTheme)
                    .semantics { contentDescription = label },
                container = container, indicator = collapsedHeroIcon(head.icon))
        }
    }) { children, constraints ->
        val loose = constraints.copy(minWidth = 0)
        val pill = children.first().measure(loose)
        val width = if (constraints.hasBoundedWidth) constraints.maxWidth else pill.width
        val available = width - pill.width - 8.dp.roundToPx()
        // 状态胶囊决定这一行的高度。捷径在剩余宽度内择一显示，不占下一行。
        val shortcut = children.getOrNull(1)?.measure(Constraints(maxHeight = pill.height))
        val usePill = shortcut != null && shortcut.width > available
        val visiblePill = if (usePill) children[2].measure(loose) else pill
        layout(width, pill.height) {
            visiblePill.placeRelative(0, 0)
            if (!usePill) shortcut?.placeRelative(width - shortcut.width, (pill.height - shortcut.height) / 2)
        }
    }
}

@Composable
private fun ThemeShortcut(onClick: () -> Unit) {
    val interactions = remember { MutableInteractionSource() }
    val pressed by interactions.collectIsPressedAsState()
    val hovered by interactions.collectIsHoveredAsState()
    val opacity = if (pressed) 0.94f else if (hovered) 0.86f else 0.74f
    val accent = MaterialTheme.colorScheme.primary
    // 外观与状态胶囊等高。clickable 的最小触摸范围独立于布局高度。
    Row(
        Modifier.clip(CircleShape).background(Color(0xFF18161E).copy(alpha = opacity))
            .border(1.dp, accent.copy(alpha = 0.45f), CircleShape)
            .clickable(interactionSource = interactions, indication = null, role = Role.Button, onClick = onClick)
            .heightIn(min = 24.dp).padding(start = 10.dp, end = 12.dp),
        verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(4.dp),
    ) {
        val label = tr(R.string.evernight_theme_shortcut)
        Icon(M7Icons.Palette, null, Modifier.size(14.dp), tint = accent)
        Text(label, style = MaterialTheme.typography.labelLarge.copy(fontSize = 12.sp), color = accent)
    }
}

/** 一轮任务的阶段。多账号轮转切号时插入「切换账号」；停止请求统一算作收尾，网页版暂停时停在暂停前的阶段。 */
@Composable
internal fun PhaseBar(
    phase: TaskPhase,
    modifier: Modifier = Modifier,
    paused: Boolean = false,
    switchStage: Boolean = false,
    switching: Boolean = false,
) {
    val offset = if (switchStage) 1 else 0
    val current = when (phase) {
        TaskPhase.PREPARING -> 0
        TaskPhase.WAITING_FOR_GAME -> if (switching && switchStage) 2 else 1
        TaskPhase.RUNNING -> 2 + offset
        TaskPhase.STOPPING, TaskPhase.CLEANING -> 3 + offset
        else -> -1
    }
    val steps = buildList {
        add(R.string.step_prepare)
        add(R.string.step_game)
        if (switchStage) add(R.string.step_switch)
        add(R.string.step_task)
        add(R.string.step_cleanup)
    }
    val scheme = MaterialTheme.colorScheme
    Row(modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        steps.forEachIndexed { index, label ->
            Column(Modifier.weight(1f)) {
                val bar = Modifier.fillMaxWidth().height(6.dp).clip(CircleShape)
                when {
                    index < current -> Box(bar.background(scheme.primary))
                    index == current && paused -> Box(bar.background(scheme.primary.copy(alpha = 0.45f)))
                    index == current -> LinearProgressIndicator(
                        bar, color = scheme.primary, trackColor = scheme.primary.copy(alpha = 0.25f)
                    )
                    else -> Box(bar.background(scheme.onSurface.copy(alpha = 0.12f)))
                }
                Spacer(Modifier.height(6.dp))
                Text(
                    tr(label),
                    style = MaterialTheme.typography.labelMedium,
                    color = if (index <= current) scheme.onSurface else scheme.onSurfaceVariant,
                    maxLines = 1,
                )
            }
        }
    }
}

@Composable
private fun Tile(
    modifier: Modifier,
    icon: ImageVector,
    tone: Tone,
    label: String,
    value: String,
    status: String,
    onClick: () -> Unit,
) {
    PanelCard(modifier, onClick, PaddingValues(14.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            IconBadge(icon, tone)
            Spacer(Modifier.weight(1f))
            Icon(M7Icons.ChevronRight, null, tint = MaterialTheme.colorScheme.outline)
        }
        Spacer(Modifier.height(10.dp))
        Text(label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(value, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
        Text(
            status,
            style = MaterialTheme.typography.bodySmall,
            color = if (tone == Tone.ACTIVE) MaterialTheme.colorScheme.onSurfaceVariant else tone.colors().accent,
        )
    }
}

/** 一轮结束后各步骤的结果，未启用的步骤排在最后。有步骤失败时这里代替错误卡，也给「上报问题」。 */
@Composable
private fun ResultCard(task: String, steps: List<StepResult>, navigator: Navigator, reportable: Boolean) {
    PanelCard(padding = PaddingValues(start = 16.dp, end = 16.dp, top = 16.dp, bottom = 6.dp)) {
        Text(tr(R.string.result_title, task), style = MaterialTheme.typography.titleMedium)
        Spacer(Modifier.height(6.dp))
        StepList(steps)
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
            if (reportable) TextButton({ navigator.open(SubPage.FEEDBACK) }) { Text(tr(R.string.report_problem)) }
            TextButton({ navigator.openTab(Tab.LOGS) }) { Text(tr(R.string.view_logs)) }
        }
    }
}

internal fun webLobbyDetailRes(minutes: Int): Int =
    if (minutes == TaskConfig.UNLIMITED_QUEUE_MINUTES) R.string.home_web_lobby_detail_unlimited
    else R.string.home_web_lobby_detail

internal fun cloudQueueLimitRes(minutes: Int): Int =
    if (minutes == TaskConfig.UNLIMITED_QUEUE_MINUTES) R.string.home_cloud_queue_unlimited
    else R.string.home_cloud_queue_limit

internal fun cloudLaunchingDetailRes(minutes: Int): Int =
    if (minutes == TaskConfig.UNLIMITED_QUEUE_MINUTES) R.string.home_cloud_launching_detail_unlimited
    else R.string.home_cloud_launching_detail

/** 云·星穹铁道启动时的说明：排队时显示 Python 读到的进度原文和最长等待时间。 */
@Composable
private fun cloudDetail(state: TaskState): String = when (state.cloudStage) {
    CloudStage.QUEUE -> {
        val limitRes = cloudQueueLimitRes(state.config.cloudQueueMinutes)
        val limitText = if (limitRes == R.string.home_cloud_queue_unlimited) tr(limitRes)
        else tr(limitRes, state.config.cloudQueueMinutes)
        (state.cloudProgress ?: tr(R.string.home_cloud_queue_waiting)) + "\n" + limitText
    }
    CloudStage.GAME -> tr(R.string.home_cloud_entering)
    else -> {
        val detailRes = cloudLaunchingDetailRes(state.config.cloudQueueMinutes)
        if (detailRes == R.string.home_cloud_launching_detail_unlimited) tr(detailRes)
        else tr(detailRes, state.config.cloudQueueMinutes)
    }
}

/** 手机装了另一个客户端时的快捷切换方案。跨服切换兑换码任务会清空旧列表，改去任务页填码而非空启动。 */
internal data class ClientSwitchPlan(val target: GameClient, val config: TaskConfig, val startImmediately: Boolean)

internal fun clientSwitchPlan(state: TaskState, today: Int): ClientSwitchPlan? {
    val other = state.installedClients.firstOrNull { it != state.config.gameClient && it.available } ?: return null
    val nextConfig = state.config.withGameClient(other)
    val canStart = !plannedSteps(state.task, nextConfig, today).idle
    return ClientSwitchPlan(other, nextConfig, startImmediately = canStart)
}

@Composable
private fun ErrorCard(error: ErrorInfo, state: TaskState, actions: AppActions, navigator: Navigator) {
    val scheme = MaterialTheme.colorScheme
    val code = state.noticeCode.orEmpty()
    val switchPlan = if (error.fix == ErrorFix.SWITCH_CLIENT) {
        clientSwitchPlan(state, LocalDate.now().dayOfWeek.value)
    } else null
    val advice = if (switchPlan != null && !switchPlan.startImmediately && state.task == TaskId.REDEEM) {
        tr(R.string.error_game_client_redeem_advice)
    } else {
        error.adviceText()
    }
    PanelCard(padding = PaddingValues(start = 16.dp, end = 16.dp, top = 16.dp, bottom = 6.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            val level = error.event.level
            Icon(level.icon, null, Modifier.size(22.dp), tint = level.tone.colors().accent)
            Spacer(Modifier.width(8.dp))
            Text(tr(error.title), Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
        }
        Spacer(Modifier.height(8.dp))
        Text(advice, style = MaterialTheme.typography.bodyMedium)
        Spacer(Modifier.height(6.dp))
        Text(tr(R.string.error_code, code), style = MaterialTheme.typography.labelSmall, color = scheme.onSurfaceVariant)
        // 处理按钮长短不一，三个放不下时换行。出错后一步就能进反馈页上报。
        FlowRow(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
            when (error.fix) {
                ErrorFix.GUIDE -> TextButton({ navigator.open(SubPage.GUIDE) }) { Text(tr(R.string.open_guide)) }
                ErrorFix.DEVELOPER_SETTINGS -> TextButton(actions.openDeveloperSettings) {
                    Text(tr(R.string.oplus_permission_monitoring_open_dev_settings))
                }
                ErrorFix.DISPLAY_SETTINGS -> TextButton(actions.openDisplaySettings) {
                    Text(tr(R.string.honor_smart_resolution_open_settings))
                }
                ErrorFix.APP_SETTINGS -> TextButton(actions.openAppSettings) { Text(tr(R.string.open_app_settings)) }
                ErrorFix.SETTINGS -> TextButton({ navigator.openTab(Tab.SETTINGS) }) { Text(tr(R.string.open_game_settings)) }
                ErrorFix.WEB_LOGIN -> TextButton({ navigator.open(SubPage.WEB_LOGIN) }) { Text(tr(R.string.web_login_action)) }
                ErrorFix.WEBVIEW_UPDATE -> {
                    TextButton(actions.recheckWebView) { Text(tr(R.string.web_recheck)) }
                    TextButton(actions.openWebViewUpdate) { Text(tr(R.string.web_update)) }
                }
                ErrorFix.RUN_MODE -> TextButton({ navigator.open(SubPage.RUN_MODE) }) { Text(tr(R.string.web_switch_mode)) }
                ErrorFix.ENABLE_COMPATIBLE_MODE -> if (!state.config.cloudCompatibleMode) {
                    val nextConfig = state.config.copy(cloudCompatibleMode = true)
                    val canStart = !plannedSteps(state.task, nextConfig, LocalDate.now().dayOfWeek.value).idle
                    TextButton({
                        actions.updateConfig(nextConfig)
                        if (canStart) actions.start()
                    }) { Text(tr(if (canStart) R.string.enable_compatible_mode_start else R.string.enable_compatible_mode)) }
                } else {
                    TextButton({ navigator.openTab(Tab.SETTINGS) }) { Text(tr(R.string.open_game_settings)) }
                }
                ErrorFix.OFFICIAL_DOWNLOAD -> TextButton({ actions.openUpdateUrl(UpdateSource.GITHUB.pageUrl) }) {
                    Text(tr(R.string.open_official_download))
                }
                ErrorFix.SWITCH_CLIENT -> switchPlan?.let { plan ->
                    if (plan.startImmediately) {
                        TextButton({
                            actions.updateConfig(plan.config)
                            actions.start()
                        }) { Text(tr(R.string.switch_client_start, tr(plan.target.label))) }
                    } else {
                        TextButton({
                            actions.updateConfig(plan.config)
                            navigator.openTab(Tab.TASKS)
                        }) { Text(tr(R.string.switch_client_tasks, tr(plan.target.label))) }
                    }
                }
                else -> Unit
            }
            TextButton({ navigator.open(SubPage.FEEDBACK) }) { Text(tr(R.string.report_problem)) }
            TextButton({ navigator.openTab(Tab.LOGS) }) { Text(tr(R.string.view_logs)) }
        }
    }
}
