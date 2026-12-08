package top.m7a.ui

import android.os.SystemClock
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.animate
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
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
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.AbsoluteAlignment
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.compositeOver
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.scale
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.res.imageResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import java.time.LocalDate
import kotlinx.coroutines.delay
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.math.sqrt
import top.m7a.CloudStage
import top.m7a.GameClient
import top.m7a.GamePreviewSource
import top.m7a.GameState
import top.m7a.PermissionState
import top.m7a.Privilege
import top.m7a.R
import top.m7a.ServiceState
import top.m7a.StepResult
import top.m7a.StepStatus
import top.m7a.TaskConfig
import top.m7a.TaskId
import top.m7a.TaskPhase
import top.m7a.TaskState
import top.m7a.idle
import top.m7a.parseGameExitDetails
import top.m7a.plannedSteps
import top.m7a.progress
import top.m7a.withGameClient

private class Headline(val pill: Int, val tone: Tone, val title: String, val detail: String, val art: Int)

/** 「有步骤失败」只在至少一步完成时算部分完成，全部失败沿用通用的失败标题。 */
private fun partial(state: TaskState) =
    state.errorCode == TASK_FAILED && state.steps.any { it.status == StepStatus.DONE }

private const val TASK_FAILED = "task_failed"
internal const val SLOW_GAME_START_NOTICE_MS = 180_000L

/**
 * 等待游戏就绪超过 3 分钟前返回剩余毫秒数，已超过返回 0；
 * 不在等待游戏阶段、提示手动登录或正在云游戏排队时返回 null。
 */
internal fun slowGameStartRemainingMs(state: TaskState, nowElapsedMs: Long): Long? {
    if (state.phase != TaskPhase.WAITING_FOR_GAME) return null
    if (state.game == GameState.MANUAL_LOGIN || state.cloudStage == CloudStage.QUEUE) return null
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

@Composable
private fun headline(state: TaskState): Headline {
    val task = tr(state.task.title)
    val error = errorInfo(state.errorCode, shizukuStopped = state.shizukuStopped, shizukuStopRisk = state.shizukuStopRisk)
    return when {
        state.service == ServiceState.RECOVERING -> Headline(
            R.string.pill_working, Tone.ACTIVE, tr(R.string.home_recovering), tr(R.string.home_recovering_detail), R.drawable.chibi_typing
        )
        state.phase == TaskPhase.PREPARING -> Headline(
            R.string.pill_running, Tone.ACTIVE, tr(R.string.phase_preparing), tr(R.string.home_preparing_detail), R.drawable.chibi_typing
        )
        state.phase == TaskPhase.WAITING_FOR_GAME && state.config.gameClient.cloud && state.game != GameState.MANUAL_LOGIN -> Headline(
            R.string.pill_running, Tone.ACTIVE,
            tr(if (state.cloudStage == CloudStage.QUEUE) R.string.home_cloud_queue else R.string.home_launching),
            cloudDetail(state), R.drawable.chibi_typing,
        )
        state.phase == TaskPhase.WAITING_FOR_GAME -> Headline(
            R.string.pill_running, Tone.ACTIVE, tr(R.string.home_launching),
            tr(
                when (state.game) {
                    GameState.FLASHING -> R.string.game_flashing_detail
                    GameState.RETURNING -> R.string.home_returning_detail
                    GameState.MANUAL_LOGIN -> R.string.home_manual_login_detail
                    else -> R.string.home_launching_detail
                }
            ),
            R.drawable.chibi_typing,
        )
        state.phase == TaskPhase.RUNNING -> {
            val detail = tr(if (state.game == GameState.FLASHING) R.string.game_flashing_detail else R.string.home_running_detail)
            val current = state.steps.progress()
            Headline(
                R.string.pill_running, Tone.ACTIVE, tr(R.string.home_running, task),
                if (current == null) detail else tr(R.string.home_running_step, stepName(current.step), current.number, current.total) + "\n" + detail,
                R.drawable.chibi_typing,
            )
        }
        state.phase == TaskPhase.STOPPING -> Headline(
            R.string.pill_working, Tone.WARNING, tr(R.string.phase_stopping), tr(R.string.home_stopping_detail), R.drawable.chibi_typing
        )
        state.phase == TaskPhase.CLEANING -> Headline(
            R.string.pill_working, Tone.ACTIVE, tr(R.string.phase_cleaning), tr(R.string.home_cleaning_detail), R.drawable.chibi_typing
        )
        partial(state) -> Headline(
            R.string.pill_partial, Tone.ERROR,
            tr(R.string.home_partial, state.steps.count { it.status == StepStatus.FAILED }),
            tr(R.string.home_partial_detail), R.drawable.chibi_lost,
        )
        error != null -> Headline(
            R.string.pill_failed, Tone.ERROR, tr(R.string.home_failed), tr(R.string.home_failed_detail), R.drawable.chibi_lost
        )
        state.permission == PermissionState.CHECKING -> Headline(
            R.string.pill_working, Tone.ACTIVE, tr(R.string.permission_checking_root), "", R.drawable.chibi_typing
        )
        state.permission != PermissionState.READY -> Headline(
            R.string.pill_setup, Tone.WARNING, tr(R.string.home_setup),
            tr(rootPermissionHint(state.privilege, state.permission) ?: R.string.home_setup_detail), R.drawable.overview_ok,
        )
        state.phase == TaskPhase.SUCCEEDED -> Headline(
            R.string.pill_done, Tone.SUCCESS, tr(R.string.home_done, task),
            state.summary ?: tr(R.string.home_done_detail), R.drawable.chibi_wave,
        )
        state.phase == TaskPhase.STOPPED -> Headline(
            R.string.pill_stopped, Tone.NEUTRAL, tr(R.string.phase_stopped), tr(R.string.home_stopped_detail), R.drawable.chibi_full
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
    val finished = !state.busy && state.phase in setOf(TaskPhase.SUCCEEDED, TaskPhase.FAILED, TaskPhase.STOPPED)
    val started = state.steps.any { it.status in setOf(StepStatus.DONE, StepStatus.FAILED, StepStatus.STOPPED) }
    // 有步骤失败时结果卡已经说清了情况，不再显示通用的错误卡。
    val stepFailure = state.errorCode == TASK_FAILED && state.steps.isNotEmpty()
    val error = errorInfo(
        state.errorCode,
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
    ).takeUnless { state.busy || stepFailure }
    val showResult = finished && state.steps.isNotEmpty() && (state.phase == TaskPhase.SUCCEEDED || stepFailure || started)
    val idle = plannedSteps(state.task, state.config, LocalDate.now().dayOfWeek.value).idle
    var slowStartup by remember(state.waitingForGameSince, state.phase, state.game, state.cloudStage) {
        mutableStateOf(slowGameStartRemainingMs(state, SystemClock.elapsedRealtime()) == 0L)
    }
    LaunchedEffect(state.waitingForGameSince, state.phase, state.game, state.cloudStage) {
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
            Hero(state, appearance, openTheme)
            if (state.busy && state.game == GameState.MANUAL_LOGIN) {
                Notice(tr(R.string.home_manual_login_notice), tone = Tone.WARNING, icon = M7Icons.Warning)
            }
            val previewDisplay = state.displayId
            if (gamePreview != null && previewDisplay != null && state.service == ServiceState.CONNECTED &&
                (state.phase == TaskPhase.WAITING_FOR_GAME || state.phase == TaskPhase.RUNNING)
            ) {
                GamePreviewCard(gamePreview, previewDisplay, gameOnVirtualScreen = state.gameDisplayId == previewDisplay)
            }
            val oplusShizuku = device.oplus && state.privilege == Privilege.SHIZUKU
            val miuiShizuku = device.miui && state.privilege == Privilege.SHIZUKU
            val showDisplayDegraded = state.phase == TaskPhase.WAITING_FOR_GAME &&
                state.startupDisplayDegraded && state.game != GameState.MANUAL_LOGIN
            val showInputUnresponsive = state.phase == TaskPhase.WAITING_FOR_GAME &&
                state.startupInputUnresponsive && state.game != GameState.MANUAL_LOGIN
            if (showDisplayDegraded) {
                val degradedNotice = startupDisplayDegradedNoticeParts(device.honor, device.oplus, vivo = device.vivo)
                    .map { tr(it) }
                    .joinToString("\n")
                Notice(degradedNotice, tone = Tone.WARNING, icon = M7Icons.Warning)
            } else if (showInputUnresponsive) {
                val unresponsiveNotice = startupInputUnresponsiveNoticeParts(device.honor, oplusShizuku, miuiShizuku)
                    .map { tr(it) }
                    .joinToString("\n")
                Notice(unresponsiveNotice, tone = Tone.WARNING, icon = M7Icons.Warning)
            } else if (slowStartup) {
                val slowNotice = slowGameStartNoticeParts(
                    state.config.gameClient.cloud, device.honor, oplusShizuku, oplus = device.oplus,
                )
                    .map { tr(it) }
                    .joinToString("\n")
                Notice(slowNotice, tone = Tone.WARNING, icon = M7Icons.Hourglass)
            }
            if (!state.busy) {
                // Android 17 上的旧版 Shizuku 打开游戏后不久就会停止，开始前先提醒换装；错误卡已经在说这件事时不重复。
                val android17StopCard = error != null && state.errorCode == "disconnected" && state.shizukuStopped
                if (state.shizukuStopRisk && !android17StopCard) {
                    Notice(
                        tr(R.string.home_shizuku_android17_notice),
                        tone = Tone.WARNING,
                        icon = M7Icons.Warning,
                        actionLabel = tr(R.string.home_shizuku_android17_action),
                        onAction = { navigator.open(SubPage.GUIDE) },
                    )
                }
                val preflightNotices = preflightDisplayNoticeParts(device.powerSaveMode, device.colorCorrectionActive)
                if (preflightNotices.isNotEmpty()) {
                    Notice(
                        preflightNotices.map { tr(it) }.joinToString("\n"),
                        tone = Tone.WARNING,
                        icon = M7Icons.Warning,
                    )
                }
                if (shouldShowBatteryOptimizationPreflight(device.ignoringBatteryOptimizations)) {
                    Notice(
                        tr(R.string.home_preflight_battery_optimization_notice),
                        tone = Tone.WARNING,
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
                ResultCard(state.steps, navigator, reportable = stepFailure)
                if (stepFailure) {
                    Notice(tr(R.string.result_retry))
                }
            }
            Row(Modifier.height(IntrinsicSize.Min), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                val ready = state.permission == PermissionState.READY
                Tile(
                    Modifier.weight(1f).fillMaxHeight(),
                    icon = M7Icons.Shield,
                    tone = if (ready) Tone.SUCCESS else Tone.WARNING,
                    label = tr(R.string.home_permission),
                    value = tr(state.privilege.title),
                    status = tr(permissionLabel(state.privilege, state.permission)),
                    onClick = { navigator.open(SubPage.GUIDE) },
                )
                Tile(
                    Modifier.weight(1f).fillMaxHeight(),
                    icon = state.task.icon,
                    tone = Tone.ACTIVE,
                    label = tr(R.string.home_task),
                    value = tr(state.task.title),
                    status = tr(if (state.busy) R.string.home_task_locked else R.string.home_task_change),
                    onClick = { navigator.openTab(Tab.TASKS) },
                )
            }
            PanelCard(padding = PaddingValues(0.dp)) {
                SettingRow(
                    tr(R.string.status_title),
                    icon = M7Icons.Display,
                    iconTone = if (state.displayId != null) Tone.ACTIVE else Tone.NEUTRAL,
                    summary = runSummary(state),
                    onClick = { navigator.open(SubPage.STATUS) },
                )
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
                Notice(tr(if (state.config.gameClient.cloud) R.string.home_tip_cloud else R.string.home_tip_cold_start))
                Notice(tr(R.string.home_tip_mobile_stability))
            }
        }
        Box(Modifier.padding(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 12.dp)) {
            val winding = state.service == ServiceState.RECOVERING ||
                state.phase == TaskPhase.STOPPING || state.phase == TaskPhase.CLEANING
            when {
                state.busy -> BigActionButton(
                    tr(
                        when {
                            state.service == ServiceState.RECOVERING -> R.string.service_recovering
                            winding -> state.phase.stopLabel
                            else -> R.string.stop
                        }
                    ),
                    actions.stop, icon = M7Icons.Stop, style = ActionStyle.STOP, enabled = !winding, loading = winding,
                )
                state.permission == PermissionState.CHECKING -> BigActionButton(
                    tr(R.string.start_task, tr(state.task.title)), actions.start, icon = M7Icons.Play,
                    enabled = false, loading = true,
                )
                state.permission != PermissionState.READY -> BigActionButton(
                    tr(R.string.go_authorize), { navigator.open(SubPage.GUIDE) }, icon = M7Icons.Shield, style = ActionStyle.PLAIN,
                )
                idle -> BigActionButton(
                    tr(R.string.go_enable), { navigator.openTab(Tab.TASKS) }, icon = M7Icons.Tasks, style = ActionStyle.PLAIN,
                )
                else -> BigActionButton(tr(R.string.start_task, tr(state.task.title)), actions.start, icon = M7Icons.Play)
            }
        }
    }
}

private val TaskPhase.stopLabel: Int
    get() = if (this == TaskPhase.CLEANING) R.string.phase_cleaning else R.string.phase_stopping

@Composable
internal fun runSummary(state: TaskState): String {
    val display = state.displayId ?: return tr(
        if (state.busy) R.string.status_summary_starting else R.string.status_summary_idle
    )
    return tr(R.string.status_summary_running, display, tr(state.game.label))
}

@Composable
private fun Hero(state: TaskState, appearance: Appearance, openTheme: () -> Unit) {
    val brand = LocalBrand.current
    val head = headline(state)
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
        val artWidth = minOf(148.dp, maxWidth * 0.42f)
        // 背景和星轨保留圆角，前景人偶可以弹到横幅上方。
        Box(Modifier.matchParentSize().clip(shape).background(Brush.linearGradient(listOf(brand.heroStart, brand.heroEnd)))) {
            if (appearance.intro != null) EvernightSky(false, artWidth / 2, Modifier.matchParentSize())
            if (active) {
                EvernightSky(true, artWidth / 2, Modifier.matchParentSize().graphicsLayer { alpha = if (revealing) fade.value else 1f })
            }
        }
        Column(Modifier.fillMaxWidth()) {
            Box(Modifier.fillMaxWidth().heightIn(min = HeroArtHeight)) {
                Column(Modifier.fillMaxWidth().absolutePadding(left = 20.dp, right = artWidth, top = 12.dp, bottom = 12.dp)) {
                    HeroStatus(head, active && !appearance.shortcutUsed, openTheme)
                    Spacer(Modifier.height(8.dp))
                    Text(head.title, style = MaterialTheme.typography.headlineSmall)
                    if (head.detail.isNotEmpty()) {
                        Spacer(Modifier.height(4.dp))
                        Text(head.detail, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                    }
                }
                val art = if (appearance.mascotDizzy) R.drawable.chibi_dizzy else themeArt(head.art)
                HeroArt(art, revealing, Modifier.align(AbsoluteAlignment.BottomRight).size(artWidth, HeroArtHeight)) {
                    appearance.tap(TapSource.MASCOT)
                }
            }
            if (state.busy && state.service != ServiceState.RECOVERING) {
                PhaseBar(state.phase, Modifier.padding(start = 20.dp, end = 20.dp, bottom = 18.dp))
            }
        }
        appearance.hint?.let { FloatingTapHint(it, Modifier.matchParentSize().clip(shape)) }
    }
}

@Composable
private fun HeroStatus(head: Headline, showShortcut: Boolean, openTheme: () -> Unit) {
    val container = if (LocalEvernight.current) Color.Black.copy(alpha = 72 / 255f) else LocalBrand.current.card.copy(alpha = 0.72f)
    val status = tr(head.pill)
    Layout(modifier = Modifier.fillMaxWidth(), content = {
        StatusPill(status, head.tone, container = container)
        if (showShortcut) {
            ThemeShortcut(openTheme)
            val label = tr(R.string.evernight_theme_shortcut)
            StatusPill(status, head.tone,
                Modifier.clickable(role = Role.Button, onClickLabel = label, onClick = openTheme)
                    .semantics { contentDescription = label },
                container = container, indicator = M7Icons.Palette)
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

internal val HeroArtHeight = 160.dp

/** 原图的发顶行、鞋底行和双脚中心占图宽的比例。 */
private data class FigureBounds(val crown: Int, val sole: Int, val footX: Float)

private fun figureBounds(art: Int, bitmap: ImageBitmap) = when (art) {
    R.drawable.chibi_full -> FigureBounds(0, 478, .55f)
    R.drawable.overview_ok -> FigureBounds(3, 508, .49f)
    R.drawable.chibi_lost -> FigureBounds(0, 479, .47f)
    R.drawable.chibi_wave -> FigureBounds(0, 479, .56f)
    R.drawable.chibi_dizzy -> FigureBounds(47, 509, .48f)
    R.drawable.chibi_typing -> FigureBounds(0, 466, .52f)
    R.drawable.evernight_full -> FigureBounds(9, 509, .54f)
    R.drawable.evernight_overview_ok -> FigureBounds(19, 506, .45f)
    R.drawable.evernight_lost -> FigureBounds(19, 506, .48f)
    R.drawable.evernight_wave -> FigureBounds(91, 508, .41f)
    R.drawable.evernight_typing -> FigureBounds(20, 503, .59f)
    else -> FigureBounds(0, bitmap.height - 1, .5f)
}

private fun DrawScope.drawGroundedMascot(bitmap: ImageBitmap, bounds: FigureBounds, seated: Boolean, squash: Float) {
    // 在 420 dpi 的参考设备上，站姿高 342 px，打字坐姿高 254 px。
    val figureHeight = (if (seated) 254.dp else 342.dp) / 2.625f
    val source = IntSize(bitmap.width, bounds.sole + 1)
    val anchor = Offset(size.width / 2, size.height)
    val widerSide = source.width * maxOf(bounds.footX, 1f - bounds.footX)
    val fit = minOf(figureHeight.toPx() / (bounds.sole - bounds.crown),
        anchor.x / widerSide, size.height / source.height)
    val drawn = IntSize((source.width * fit).roundToInt(), (source.height * fit).roundToInt())
    val topLeft = IntOffset((anchor.x - drawn.width * bounds.footX).roundToInt(), size.height.roundToInt() - drawn.height)
    scale(1f + 0.14f * squash, 1f - 0.22f * squash, pivot = anchor) {
        drawImage(bitmap, srcSize = source, dstOffset = topLeft, dstSize = drawn)
    }
}

@Composable
private fun HeroArt(art: Int, revealing: Boolean, modifier: Modifier, onClick: () -> Unit) {
    val bitmap = ImageBitmap.imageResource(art)
    val seated = art == R.drawable.chibi_typing || art == R.drawable.evernight_typing
    val bounds = remember(art, bitmap) { figureBounds(art, bitmap) }
    val squashValue = remember { mutableFloatStateOf(0f) }
    var clicks by remember { mutableIntStateOf(0) }
    val alreadyRevealed = remember { revealing }
    LaunchedEffect(revealing) { if (revealing && !alreadyRevealed) clicks++ }
    LaunchedEffect(clicks) {
        if (clicks == 0) return@LaunchedEffect
        val start = squashValue.floatValue
        // 桌面弹簧在 70 ms 时压到底，660 ms 时回到原位。
        val decay = 0.30 * sqrt(700.0)
        val speed = sqrt(700.0 * (1.0 - 0.30 * 0.30))
        animate(0f, 660f, animationSpec = tween(660, easing = LinearEasing)) { ms, _ ->
            val seconds = (ms - 70) / 1000.0
            val amount = when {
                ms < 70 -> start + (1 - start) * FastOutSlowInEasing.transform(ms / 70f)
                ms >= 660 -> 0f
                else -> (exp(-decay * seconds) * (cos(speed * seconds) + decay / speed * sin(speed * seconds))).toFloat()
            }
            squashValue.floatValue = amount
        }
    }
    val description = tr(if (LocalEvernight.current) R.string.evernight_mascot else R.string.home_march7th)
    val interaction = Modifier.clickable(interactionSource = null, indication = null, role = Role.Button) {
        onClick()
        clicks++
    }
    Canvas(modifier.then(interaction), contentDescription = description) {
        drawGroundedMascot(bitmap, bounds, seated, squashValue.floatValue)
    }
}

/** 一轮任务的四个阶段。停止请求可能发生在任何阶段，统一算作收尾。 */
@Composable
internal fun PhaseBar(phase: TaskPhase, modifier: Modifier = Modifier) {
    val current = when (phase) {
        TaskPhase.PREPARING -> 0
        TaskPhase.WAITING_FOR_GAME -> 1
        TaskPhase.RUNNING -> 2
        TaskPhase.STOPPING, TaskPhase.CLEANING -> 3
        else -> -1
    }
    val steps = listOf(R.string.step_prepare, R.string.step_game, R.string.step_task, R.string.step_cleanup)
    val scheme = MaterialTheme.colorScheme
    Row(modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        steps.forEachIndexed { index, label ->
            Column(Modifier.weight(1f)) {
                val bar = Modifier.fillMaxWidth().height(6.dp).clip(CircleShape)
                when {
                    index < current -> Box(bar.background(scheme.primary))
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
private fun ResultCard(steps: List<StepResult>, navigator: Navigator, reportable: Boolean) {
    PanelCard(padding = PaddingValues(start = 16.dp, end = 16.dp, top = 16.dp, bottom = 6.dp)) {
        Text(tr(R.string.result_title), style = MaterialTheme.typography.titleMedium)
        Spacer(Modifier.height(6.dp))
        for (step in steps.sortedBy { it.status == StepStatus.DISABLED }) {
            StepResultRow(step)
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
            if (reportable) TextButton({ navigator.open(SubPage.FEEDBACK) }) { Text(tr(R.string.report_problem)) }
            TextButton({ navigator.openTab(Tab.LOGS) }) { Text(tr(R.string.view_logs)) }
        }
    }
}

/** 云·星穹铁道启动时的说明：排队时显示 Python 读到的进度原文和最长等待时间。 */
@Composable
private fun cloudDetail(state: TaskState): String = when (state.cloudStage) {
    CloudStage.QUEUE -> (state.cloudProgress ?: tr(R.string.home_cloud_queue_waiting)) + "\n" +
        tr(R.string.home_cloud_queue_limit, state.config.cloudQueueMinutes)
    CloudStage.GAME -> tr(R.string.home_cloud_entering)
    else -> tr(R.string.home_cloud_launching_detail, state.config.cloudQueueMinutes)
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
    val code = state.errorCode.orEmpty()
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
            Icon(M7Icons.Error, null, Modifier.size(22.dp), tint = scheme.error)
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
