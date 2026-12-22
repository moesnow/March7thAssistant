package top.m7a.ui

import android.content.pm.ActivityInfo
import android.os.SystemClock
import android.view.WindowManager
import androidx.activity.compose.BackHandler
import androidx.activity.compose.LocalActivity
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.WindowInsetsSides
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.only
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.windowInsetsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.LocalContentColor
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.input.pointer.PointerInputScope
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.core.view.WindowCompat
import androidx.core.view.WindowInsetsCompat
import androidx.core.view.WindowInsetsControllerCompat
import kotlinx.coroutines.delay
import top.m7a.CloudStage
import top.m7a.PauseReason
import top.m7a.R
import top.m7a.StepStatus
import top.m7a.TaskConfig
import top.m7a.TaskController
import top.m7a.TaskPhase
import top.m7a.TaskState
import top.m7a.progress

/** 网页版运行画面的三种显示方式：首页的大画面、其他页面顶部的小窗、横屏全屏。 */
internal enum class LiveView { LARGE, SMALL, FULL }

/** 这一轮还在跑时画面怎么显示：全屏优先；首页没缩小时是大画面，其余页面都是小窗。没在跑时不显示。 */
internal fun liveView(webRun: Boolean, fullscreen: Boolean, onHome: Boolean, shrunk: Boolean): LiveView? = when {
    !webRun -> null
    fullscreen -> LiveView.FULL
    onHome && !shrunk -> LiveView.LARGE
    else -> LiveView.SMALL
}

/** 暂停时停在哪个阶段：已经开始执行步骤算「执行任务」，否则算「进入游戏」。 */
internal val TaskState.pausedPhase: TaskPhase
    get() = if (steps.any { it.status != StepStatus.PENDING && it.status != StepStatus.DISABLED }) TaskPhase.RUNNING
        else TaskPhase.WAITING_FOR_GAME

/** 正在停止或收尾，这时不再响应停止、调暗和返回。 */
internal val TaskState.windingDown: Boolean
    get() = phase == TaskPhase.STOPPING || phase == TaskPhase.CLEANING

internal fun webPauseReason(reason: PauseReason): Int = when (reason) {
    PauseReason.SCREEN_LOCKED -> R.string.web_paused_locked
    PauseReason.BACKGROUNDED -> R.string.web_paused_background
    else -> R.string.web_paused_user
}

/** 暂停多久没继续就自动停止本轮，文案里按分钟写。 */
internal val PAUSE_AUTO_STOP_MINUTES = (TaskController.PAUSE_AUTO_STOP_MS / 60_000L).toInt()

/** 叠在游戏画面上的半透明底色，深浅主题都用它，保证白字看得清。 */
private val Scrim = Color.Black.copy(alpha = 0.62f)
private val StopTint = Color(0xE0B3261E)
/** 一键调暗时的窗口亮度，只改这一个窗口，取帧读的是网页里的画面，不受影响。 */
private const val DIM_BRIGHTNESS = 0.01f
private const val TOUCH_HINT_MS = 2_500L
private const val RESUME_SPINNER_MS = 15_000L
/** 小窗里画面的宽度，高度按 16:9 算。 */
private val SmallWidth = 112.dp
private val PanelGap = 8.dp
/** 和页面内容一样最宽 640dp，平板上画面不会拉得太宽。 */
private val PanelMaxWidth = 640.dp
/** 没全屏又横着拿手机时，大画面最多占屏幕高度的这个比例，下面的内容还看得到。 */
private const val LARGE_MAX_HEIGHT = 0.45f

/**
 * 网页版运行期间固定在各页面顶部的云游戏画面，WebView 从头到尾挂在这一个位置。
 * 切页签、缩小、全屏都只改大小，不换容器，免得网页以为切到了后台、打断串流。
 * 首页显示大画面，其他页面缩成小窗；全屏时横屏铺满，叠加步骤、排队、调暗和停止。
 */
@Composable
internal fun WebLivePanel(
    state: TaskState,
    lastLog: String?,
    view: LiveView,
    actions: AppActions,
    demoMode: Boolean,
    onFullscreen: (Boolean) -> Unit,
    onShrink: () -> Unit,
    onExpand: () -> Unit,
) {
    FullscreenEffect(view == LiveView.FULL)
    var touchedAt by remember { mutableLongStateOf(0L) }
    var touchHint by remember { mutableStateOf(false) }
    LaunchedEffect(touchedAt) {
        if (touchedAt > 0) {
            touchHint = true
            delay(TOUCH_HINT_MS)
            touchHint = false
        }
    }
    val currentView by rememberUpdatedState(view)
    val expand by rememberUpdatedState(onExpand)
    val full = view == LiveView.FULL
    val outer = if (full) {
        Modifier.fillMaxSize().background(Color.Black)
    } else {
        Modifier.fillMaxWidth().background(MaterialTheme.colorScheme.background)
            .windowInsetsPadding(WindowInsets.safeDrawing.only(WindowInsetsSides.Top + WindowInsetsSides.Horizontal))
            .padding(bottom = PanelGap)
    }
    val screenHeight = LocalConfiguration.current.screenHeightDp.dp
    BoxWithConstraints(outer) {
        // 和页面内容对齐：左右各留 16dp，平板上居中。
        val column = minOf(maxWidth, PanelMaxWidth) - 32.dp
        val columnStart = (maxWidth - column) / 2
        val largeWidth = minOf(column, screenHeight * LARGE_MAX_HEIGHT * 16f / 9f)
        val largeHeight = largeWidth * 9f / 16f
        val largeStart = (maxWidth - largeWidth) / 2
        val smallHeight = SmallWidth * 9f / 16f
        // 画面始终是第一个子项，换显示方式只改尺寸和位置，WebView 不会被拆下来重挂。
        val picture = when (view) {
            LiveView.FULL -> Modifier.fillMaxSize()
            LiveView.LARGE -> Modifier.padding(start = largeStart, top = PanelGap).size(largeWidth, largeHeight)
                .clip(RoundedCornerShape(16.dp))
            LiveView.SMALL -> Modifier.padding(start = columnStart, top = PanelGap).size(SmallWidth, smallHeight)
                .clip(RoundedCornerShape(10.dp))
        }
        Box(picture.background(Color.Black)) {
            if (demoMode) DemoStream(Modifier.fillMaxSize())
            else WebViewSlot(actions.attachWebView, actions.detachWebView, Modifier.fillMaxSize())
            // 挡住手指对游戏画面的点按，免得误触打乱任务；小助手的操作直接发给网页，不经过这一层。
            // 小窗点一下回到首页看大画面。
            Box(
                Modifier.fillMaxSize().pointerInput(Unit) {
                    swallowTouches {
                        if (currentView == LiveView.SMALL) {
                            expand()
                        } else {
                            touchedAt = SystemClock.elapsedRealtime()
                        }
                    }
                }
            )
            PictureStatus(state, view)
            if (touchHint && view != LiveView.SMALL) {
                TouchHint(Modifier.align(Alignment.BottomCenter).padding(bottom = if (full) 40.dp else 10.dp))
            }
        }
        when (view) {
            LiveView.LARGE -> LargeControls(
                state, actions, onFullscreen, onShrink,
                Modifier.padding(start = largeStart, top = PanelGap + largeHeight + 4.dp).width(largeWidth),
            )
            LiveView.SMALL -> SmallControls(
                state, actions, onFullscreen, onExpand,
                Modifier.padding(start = columnStart + SmallWidth + 12.dp, top = PanelGap)
                    .width(column - SmallWidth - 12.dp).height(smallHeight),
            )
            LiveView.FULL -> FullControls(state, lastLog, actions, onFullscreen)
        }
    }
}

/** 全屏时横屏并隐藏系统栏，退出全屏或这一轮结束时还原。 */
@Composable
private fun FullscreenEffect(full: Boolean) {
    val activity = LocalActivity.current
    DisposableEffect(activity, full) {
        val window = activity?.window
        if (!full || activity == null || window == null) return@DisposableEffect onDispose {}
        val previous = activity.requestedOrientation
        activity.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        val bars = WindowCompat.getInsetsController(window, window.decorView)
        bars.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        bars.hide(WindowInsetsCompat.Type.systemBars())
        onDispose {
            bars.show(WindowInsetsCompat.Type.systemBars())
            activity.requestedOrientation = previous
        }
    }
}

/** 吞掉这一层收到的所有手势，按下时回调一次。 */
private suspend fun PointerInputScope.swallowTouches(onDown: () -> Unit = {}) {
    awaitEachGesture {
        awaitFirstDown(requireUnconsumed = false).consume()
        onDown()
        do {
            val event = awaitPointerEvent()
            event.changes.forEach { it.consume() }
        } while (event.changes.any { it.pressed })
    }
}

/** 画面上的状态：准备时转圈，暂停时压暗并显示暂停图标。全屏时的暂停说明由 PausedOverlay 显示。 */
@Composable
private fun BoxScope.PictureStatus(state: TaskState, view: LiveView) {
    when (state.phase) {
        TaskPhase.PREPARING -> when (view) {
            LiveView.FULL -> Column(
                Modifier.align(Alignment.Center).padding(24.dp).widthIn(max = 420.dp).clip(RoundedCornerShape(20.dp))
                    .background(Scrim).padding(horizontal = 24.dp, vertical = 18.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                CircularProgressIndicator(Modifier.size(28.dp), color = Color.White, strokeWidth = 3.dp)
                Spacer(Modifier.height(12.dp))
                Text(tr(R.string.phase_preparing), style = MaterialTheme.typography.titleMedium, color = Color.White)
                Spacer(Modifier.height(6.dp))
                Text(
                    tr(R.string.web_run_keep), style = MaterialTheme.typography.bodySmall,
                    color = Color.White.copy(alpha = 0.8f), textAlign = TextAlign.Center,
                )
            }
            // 画面下面和首页已经写了在准备，画面上只转圈。
            LiveView.LARGE, LiveView.SMALL -> CircularProgressIndicator(
                Modifier.align(Alignment.Center).size(if (view == LiveView.LARGE) 28.dp else 18.dp),
                color = Color.White, strokeWidth = if (view == LiveView.LARGE) 3.dp else 2.dp,
            )
        }
        TaskPhase.PAUSED -> if (view != LiveView.FULL) {
            Column(
                Modifier.fillMaxSize().background(Color.Black.copy(alpha = 0.55f)),
                verticalArrangement = Arrangement.Center,
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Icon(M7Icons.Pause, null, Modifier.size(if (view == LiveView.LARGE) 32.dp else 20.dp), tint = Color.White)
                if (view == LiveView.LARGE) {
                    Spacer(Modifier.height(6.dp))
                    Text(tr(R.string.phase_paused), style = MaterialTheme.typography.titleSmall, color = Color.White)
                }
            }
        }
        else -> Unit
    }
}

@Composable
private fun TouchHint(modifier: Modifier) {
    Text(
        tr(R.string.web_run_touch_blocked),
        modifier.padding(horizontal = 12.dp).clip(RoundedCornerShape(16.dp)).background(Scrim)
            .padding(horizontal = 16.dp, vertical = 8.dp),
        style = MaterialTheme.typography.bodySmall, color = Color.White, textAlign = TextAlign.Center,
    )
}

/** 首页大画面下面一行：状态，以及调暗、全屏、缩小。 */
@Composable
private fun LargeControls(
    state: TaskState,
    actions: AppActions,
    onFullscreen: (Boolean) -> Unit,
    onShrink: () -> Unit,
    modifier: Modifier,
) {
    Row(modifier.heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
        RunStatusLine(state, Modifier.weight(1f).padding(start = 4.dp))
        // 「调暗」带文字，只有图标容易当成亮度设置。
        TextButton(
            { actions.setWebStreamDimmed(true) },
            enabled = state.phase != TaskPhase.PAUSED && !state.windingDown,
            contentPadding = PaddingValues(horizontal = 10.dp),
        ) {
            Icon(M7Icons.Brightness, null, Modifier.size(18.dp))
            Spacer(Modifier.width(6.dp))
            Text(tr(R.string.web_run_dim))
        }
        IconButton({ onFullscreen(true) }) { Icon(M7Icons.Fullscreen, tr(R.string.web_run_fullscreen)) }
        IconButton(onShrink) { Icon(M7Icons.ExpandLess, tr(R.string.web_run_shrink)) }
    }
}

/** 小窗右边：状态，暂停时给「继续」，否则给「全屏」，最后是展开回首页大画面。 */
@Composable
private fun SmallControls(
    state: TaskState,
    actions: AppActions,
    onFullscreen: (Boolean) -> Unit,
    onExpand: () -> Unit,
    modifier: Modifier,
) {
    Row(modifier, verticalAlignment = Alignment.CenterVertically) {
        RunStatusLine(state, Modifier.weight(1f))
        if (state.phase == TaskPhase.PAUSED) {
            val (resuming, resume) = rememberResume(state, actions)
            TextButton(resume, enabled = !resuming, contentPadding = PaddingValues(horizontal = 10.dp)) {
                if (resuming) {
                    CircularProgressIndicator(Modifier.size(16.dp), color = LocalContentColor.current, strokeWidth = 2.dp)
                } else {
                    Text(tr(R.string.web_resume))
                }
            }
        } else {
            IconButton({ onFullscreen(true) }) { Icon(M7Icons.Fullscreen, tr(R.string.web_run_fullscreen)) }
        }
        IconButton(onExpand) { Icon(M7Icons.ExpandMore, tr(R.string.web_run_expand)) }
    }
}

/** 画面旁的状态：当前阶段或步骤，排队时另起一行写预计等待和最长排队时间。 */
@Composable
private fun RunStatusLine(state: TaskState, modifier: Modifier = Modifier) {
    val title = webRunTitle(state) ?: return
    val detail = webQueueDetail(state)
    Row(modifier, verticalAlignment = Alignment.CenterVertically) {
        StatusGlyph(state, MaterialTheme.colorScheme.primary)
        Spacer(Modifier.width(8.dp))
        Column(Modifier.weight(1f)) {
            Text(title, style = MaterialTheme.typography.titleSmall, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (detail != null) {
                Text(
                    detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                    maxLines = 2, overflow = TextOverflow.Ellipsis,
                )
            }
        }
    }
}

@Composable
private fun webRunTitle(state: TaskState): String? {
    val res = webRunStatus(state) ?: return null
    val progress = state.steps.progress()
    return when {
        res == R.string.web_run_step && progress != null -> tr(res, stepName(progress.step), progress.number, progress.total)
        res == R.string.home_running -> tr(res, tr(state.runTaskTitle))
        else -> tr(res)
    }
}

internal fun webRunQueueLimitRes(minutes: Int): Int =
    if (minutes == TaskConfig.UNLIMITED_QUEUE_MINUTES) R.string.web_run_queue_unlimited
    else R.string.web_run_queue_limit

/** 排队时的预计等待原文和最长排队时间，其他时候没有。 */
@Composable
private fun webQueueDetail(state: TaskState): String? {
    if (state.phase != TaskPhase.WAITING_FOR_GAME || state.cloudStage != CloudStage.QUEUE) return null
    val limitRes = webRunQueueLimitRes(state.config.cloudQueueMinutes)
    val limitText = if (limitRes == R.string.web_run_queue_unlimited) tr(limitRes)
    else tr(limitRes, state.config.cloudQueueMinutes)
    return (state.cloudProgress ?: tr(R.string.home_cloud_queue_waiting)) + "\n" + limitText
}

/** 进行中的阶段转圈，执行中和暂停用图标。 */
@Composable
private fun StatusGlyph(state: TaskState, tint: Color) {
    if (state.phase != TaskPhase.RUNNING && state.phase != TaskPhase.PAUSED) {
        CircularProgressIndicator(Modifier.size(16.dp), color = tint, strokeWidth = 2.dp)
    } else {
        Icon(if (state.phase == TaskPhase.PAUSED) M7Icons.Pause else M7Icons.Play, null, Modifier.size(18.dp), tint = tint)
    }
}

/** 全屏时叠在画面上：左上角状态，右上角调暗、退出全屏、停止，左下角最新一条日志。 */
@Composable
private fun FullControls(state: TaskState, lastLog: String?, actions: AppActions, onFullscreen: (Boolean) -> Unit) {
    val paused = state.phase == TaskPhase.PAUSED
    val winding = state.windingDown
    Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing).padding(12.dp)) {
        Row(Modifier.fillMaxWidth().align(Alignment.TopCenter), verticalAlignment = Alignment.Top) {
            // 准备阶段由画面中间的卡片说明，不重复显示状态。
            Box(Modifier.weight(1f)) { if (state.phase != TaskPhase.PREPARING) RunStatusChip(state) }
            Spacer(Modifier.width(8.dp))
            OverlayButton(M7Icons.Brightness, tr(R.string.web_run_dim), { actions.setWebStreamDimmed(true) }, enabled = !winding && !paused)
            Spacer(Modifier.width(8.dp))
            OverlayButton(M7Icons.FullscreenExit, tr(R.string.web_run_exit_fullscreen), { onFullscreen(false) })
            Spacer(Modifier.width(8.dp))
            OverlayButton(
                M7Icons.Stop, tr(R.string.stop), actions.stop,
                enabled = !winding, loading = winding, background = StopTint,
            )
        }
        if (lastLog != null) {
            Text(
                lastLog,
                Modifier.align(Alignment.BottomStart).widthIn(max = 560.dp).clip(RoundedCornerShape(10.dp)).background(Scrim)
                    .padding(horizontal = 12.dp, vertical = 6.dp),
                style = MaterialTheme.typography.bodySmall, color = Color.White.copy(alpha = 0.85f),
                maxLines = 1, overflow = TextOverflow.Ellipsis,
            )
        }
    }
    if (paused) PausedOverlay(state, actions)
}

/** 全屏左上角的状态，排队时另起一行写预计等待和最长排队时间。 */
@Composable
private fun RunStatusChip(state: TaskState) {
    val title = webRunTitle(state) ?: return
    val detail = webQueueDetail(state)
    Row(
        Modifier.clip(RoundedCornerShape(16.dp)).background(Scrim).padding(horizontal = 14.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        StatusGlyph(state, Color.White)
        Spacer(Modifier.width(10.dp))
        Column {
            Text(title, style = MaterialTheme.typography.titleSmall, color = Color.White, maxLines = 1, overflow = TextOverflow.Ellipsis)
            if (detail != null) {
                Text(detail, style = MaterialTheme.typography.bodySmall, color = Color.White.copy(alpha = 0.82f))
            }
        }
    }
}

@Composable
private fun OverlayButton(
    icon: ImageVector,
    text: String,
    onClick: () -> Unit,
    enabled: Boolean = true,
    loading: Boolean = false,
    background: Color = Scrim,
) {
    Row(
        Modifier.clip(CircleShape).background(background).clickable(enabled = enabled, role = Role.Button, onClick = onClick)
            .heightIn(min = 44.dp).padding(horizontal = 16.dp).alpha(if (enabled || loading) 1f else 0.5f),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (loading) {
            CircularProgressIndicator(Modifier.size(16.dp), color = Color.White, strokeWidth = 2.dp)
        } else {
            Icon(icon, null, Modifier.size(18.dp), tint = Color.White)
        }
        Spacer(Modifier.width(6.dp))
        Text(text, style = MaterialTheme.typography.labelLarge, color = Color.White)
    }
}

/**
 * 「继续任务」：点了以后转圈，直到离开「已暂停」。
 * 恢复检查没放行（例如又锁屏了）时状态仍是已暂停，转一段时间后让按钮重新可点。
 */
@Composable
internal fun rememberResume(state: TaskState, actions: AppActions): Pair<Boolean, () -> Unit> {
    val paused = state.phase == TaskPhase.PAUSED
    var resuming by remember { mutableStateOf(false) }
    LaunchedEffect(resuming, paused) {
        if (!paused) {
            resuming = false
        } else if (resuming) {
            delay(RESUME_SPINNER_MS)
            resuming = false
        }
    }
    return resuming to {
        resuming = true
        actions.resumeTask()
    }
}

/** 全屏时切走或锁屏后回来：说明为什么停了，确认画面正常再继续。暂停期间不会自己继续。 */
@Composable
private fun PausedOverlay(state: TaskState, actions: AppActions) {
    val (resuming, resume) = rememberResume(state, actions)
    Box(
        Modifier.fillMaxSize().background(Color.Black.copy(alpha = 0.72f)).pointerInput(Unit) { swallowTouches() },
        contentAlignment = Alignment.Center,
    ) {
        Surface(
            Modifier.padding(24.dp).widthIn(max = 440.dp),
            shape = MaterialTheme.shapes.extraLarge,
            color = MaterialTheme.colorScheme.surface,
        ) {
            Column(
                Modifier.verticalScroll(rememberScrollState()).padding(24.dp),
                horizontalAlignment = Alignment.CenterHorizontally,
            ) {
                Icon(M7Icons.Pause, null, Modifier.size(36.dp), tint = NoticeLevel.WARNING.tone.colors().accent)
                Spacer(Modifier.height(8.dp))
                Text(tr(R.string.phase_paused), style = MaterialTheme.typography.headlineSmall)
                Spacer(Modifier.height(8.dp))
                Text(tr(webPauseReason(state.pauseReason)), style = MaterialTheme.typography.bodyMedium, textAlign = TextAlign.Center)
                Spacer(Modifier.height(4.dp))
                Text(
                    tr(R.string.web_paused_hint, PAUSE_AUTO_STOP_MINUTES), style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, textAlign = TextAlign.Center,
                )
                Spacer(Modifier.height(20.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    OutlinedButton(actions.stop, Modifier.heightIn(min = 48.dp)) { Text(tr(R.string.web_stop_task)) }
                    Button(resume, Modifier.heightIn(min = 48.dp), enabled = !resuming) {
                        if (resuming) {
                            CircularProgressIndicator(
                                Modifier.size(16.dp), color = MaterialTheme.colorScheme.onSurface, strokeWidth = 2.dp,
                            )
                            Spacer(Modifier.width(8.dp))
                            Text(tr(R.string.web_resuming))
                        } else {
                            Icon(M7Icons.Play, null, Modifier.size(18.dp))
                            Spacer(Modifier.width(6.dp))
                            Text(tr(R.string.web_resume))
                        }
                    }
                }
            }
        }
    }
}

/**
 * 一键调暗：整个窗口压暗、亮度降到最低，点按任意位置或按返回键恢复。暂停时不压暗，方便看清提示。
 * 只盖住小助手自己的界面，取帧读的是网页里的画面，不受影响。
 */
@Composable
internal fun WebDimLayer(state: TaskState, actions: AppActions) {
    val dimmed = state.webStreamDimmed && state.phase != TaskPhase.PAUSED
    val activity = LocalActivity.current
    DisposableEffect(activity, dimmed) {
        val window = activity?.window
        fun brightness(value: Float) {
            if (window == null) return
            val attributes = window.attributes
            attributes.screenBrightness = value
            window.attributes = attributes
        }
        brightness(if (dimmed) DIM_BRIGHTNESS else WindowManager.LayoutParams.BRIGHTNESS_OVERRIDE_NONE)
        onDispose { brightness(WindowManager.LayoutParams.BRIGHTNESS_OVERRIDE_NONE) }
    }
    // 随调暗重新登记，排在各页面自己的返回处理前面。
    key(dimmed) { BackHandler(dimmed) { actions.setWebStreamDimmed(false) } }
    if (dimmed) {
        Box(
            Modifier.fillMaxSize().background(Color.Black.copy(alpha = 0.9f))
                .clickable(interactionSource = null, indication = null, role = Role.Button) { actions.setWebStreamDimmed(false) },
            contentAlignment = Alignment.Center,
        ) {
            // 衬一块纯黑底，压暗后透出来的页面文字不会和提示叠在一起。
            Text(
                tr(R.string.web_run_undim),
                Modifier.padding(24.dp).clip(RoundedCornerShape(16.dp)).background(Color.Black).padding(horizontal = 16.dp, vertical = 10.dp),
                style = MaterialTheme.typography.bodyMedium, color = Color.White.copy(alpha = 0.6f), textAlign = TextAlign.Center,
            )
        }
    }
}

/** 网页版运行时在首页按返回：离开小助手会暂停任务，先问要不要停止。 */
@Composable
internal fun WebBackDialog(onStay: () -> Unit, onStop: () -> Unit) {
    AlertDialog(
        onDismissRequest = onStay,
        icon = { Icon(M7Icons.Warning, null, tint = LocalBrand.current.warning) },
        title = { Text(tr(R.string.web_back_title)) },
        text = { Text(tr(R.string.web_back_body)) },
        confirmButton = { TextButton(onStop) { Text(tr(R.string.web_stop_task)) } },
        dismissButton = { TextButton(onStay) { Text(tr(R.string.web_back_stay)) } },
    )
}

/** 演示模式不挂 WebView，用一块 16:9 的底色代替游戏画面，方便看叠加层的位置和对比度。 */
@Composable
private fun DemoStream(modifier: Modifier) {
    BoxWithConstraints(modifier, contentAlignment = Alignment.Center) {
        val width = minOf(maxWidth, maxHeight * 16f / 9f)
        Box(
            Modifier.size(width, width * 9f / 16f)
                .background(Brush.linearGradient(listOf(Color(0xFF26406B), Color(0xFF5B3A73), Color(0xFF14203A)))),
        ) {
            if (width >= 200.dp) {
                Text(
                    tr(R.string.web_run_demo), Modifier.align(Alignment.BottomEnd).padding(10.dp),
                    style = MaterialTheme.typography.labelMedium, color = Color.White.copy(alpha = 0.55f),
                )
            }
        }
    }
}
