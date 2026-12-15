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
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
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
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableLongStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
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
import top.m7a.TaskPhase
import top.m7a.TaskState
import top.m7a.progress

/** 叠在游戏画面上的半透明底色，深浅主题都用它，保证白字看得清。 */
private val Scrim = Color.Black.copy(alpha = 0.62f)
private val StopTint = Color(0xE0B3261E)
/** 一键调暗时的窗口亮度，只改这一个窗口，取帧读的是网页里的画面，不受影响。 */
private const val DIM_BRIGHTNESS = 0.01f
private const val TOUCH_HINT_MS = 2_500L
private const val RESUME_SPINNER_MS = 15_000L

/**
 * 网页版运行页：横屏全屏显示云游戏，叠加当前步骤、排队进度、调暗和停止。
 * 运行期间整屏只有这一页，WebView 一直挂着；切走或锁屏由控制器暂停，回来显示「已暂停」，由用户决定继续还是停止。
 */
@Composable
internal fun WebRunScreen(state: TaskState, lastLog: String?, actions: AppActions, demoMode: Boolean) {
    val activity = LocalActivity.current
    DisposableEffect(activity) {
        val window = activity?.window
        val previous = activity?.requestedOrientation
        activity?.requestedOrientation = ActivityInfo.SCREEN_ORIENTATION_SENSOR_LANDSCAPE
        val bars = window?.let { WindowCompat.getInsetsController(it, it.decorView) }
        bars?.systemBarsBehavior = WindowInsetsControllerCompat.BEHAVIOR_SHOW_TRANSIENT_BARS_BY_SWIPE
        bars?.hide(WindowInsetsCompat.Type.systemBars())
        onDispose {
            bars?.show(WindowInsetsCompat.Type.systemBars())
            if (activity != null && previous != null) activity.requestedOrientation = previous
        }
    }
    val paused = state.phase == TaskPhase.PAUSED
    val dimmed = state.webStreamDimmed && !paused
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
    val winding = state.phase == TaskPhase.STOPPING || state.phase == TaskPhase.CLEANING
    var confirmBack by rememberSaveable { mutableStateOf(false) }
    // 返回键要再确认一次；收尾期间不响应，等它自己结束。
    BackHandler { if (!winding) confirmBack = true }
    var touchedAt by remember { mutableLongStateOf(0L) }
    var touchHint by remember { mutableStateOf(false) }
    LaunchedEffect(touchedAt) {
        if (touchedAt > 0) {
            touchHint = true
            delay(TOUCH_HINT_MS)
            touchHint = false
        }
    }

    Box(Modifier.fillMaxSize().background(Color.Black)) {
        if (demoMode) DemoStream(Modifier.fillMaxSize())
        else WebViewSlot(actions.attachWebView, actions.detachWebView, Modifier.fillMaxSize())
        // 挡住手指对游戏画面的点按，免得误触打乱任务。小助手的操作直接发给网页，不经过这一层。
        Box(Modifier.fillMaxSize().pointerInput(Unit) { swallowTouches { touchedAt = SystemClock.elapsedRealtime() } })
        Box(Modifier.fillMaxSize().windowInsetsPadding(WindowInsets.safeDrawing).padding(12.dp)) {
            Row(Modifier.fillMaxWidth().align(Alignment.TopCenter), verticalAlignment = Alignment.Top) {
                // 准备阶段由中间的卡片说明，不重复显示状态。
                Box(Modifier.weight(1f)) { if (state.phase != TaskPhase.PREPARING) RunStatusChip(state) }
                Spacer(Modifier.width(8.dp))
                OverlayButton(M7Icons.Brightness, tr(R.string.web_run_dim), { actions.setWebStreamDimmed(true) }, enabled = !winding && !paused)
                Spacer(Modifier.width(8.dp))
                OverlayButton(
                    M7Icons.Stop, tr(R.string.stop), actions.stop,
                    enabled = !winding, loading = winding, background = StopTint,
                )
            }
            if (state.phase == TaskPhase.PREPARING) {
                Column(
                    Modifier.align(Alignment.Center).widthIn(max = 420.dp).clip(RoundedCornerShape(20.dp)).background(Scrim)
                        .padding(horizontal = 24.dp, vertical = 18.dp),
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
            }
            if (touchHint) {
                Text(
                    tr(R.string.web_run_touch_blocked),
                    Modifier.align(Alignment.BottomCenter).padding(bottom = 40.dp).clip(CircleShape).background(Scrim)
                        .padding(horizontal = 16.dp, vertical = 8.dp),
                    style = MaterialTheme.typography.bodySmall, color = Color.White,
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
        if (dimmed) {
            Box(
                Modifier.fillMaxSize().background(Color.Black.copy(alpha = 0.9f))
                    .clickable(interactionSource = null, indication = null, role = Role.Button) { actions.setWebStreamDimmed(false) },
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    tr(R.string.web_run_undim), Modifier.padding(24.dp),
                    style = MaterialTheme.typography.bodyMedium, color = Color.White.copy(alpha = 0.6f), textAlign = TextAlign.Center,
                )
            }
        }
    }
    if (confirmBack && !winding) {
        AlertDialog(
            onDismissRequest = { confirmBack = false },
            icon = { Icon(M7Icons.Warning, null, tint = LocalBrand.current.warning) },
            title = { Text(tr(R.string.web_back_title)) },
            text = { Text(tr(R.string.web_back_body)) },
            confirmButton = {
                TextButton({
                    confirmBack = false
                    actions.stop()
                }) { Text(tr(R.string.web_stop_task)) }
            },
            dismissButton = { TextButton({ confirmBack = false }) { Text(tr(R.string.web_back_stay)) } },
        )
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

/** 左上角的状态：当前阶段或步骤，排队时另起一行写预计等待和最长排队时间。 */
@Composable
private fun RunStatusChip(state: TaskState) {
    val res = webRunStatus(state) ?: return
    val progress = state.steps.progress()
    val text = when {
        res == R.string.web_run_step && progress != null -> tr(res, stepName(progress.step), progress.number, progress.total)
        res == R.string.home_running -> tr(res, tr(state.runTaskTitle))
        else -> tr(res)
    }
    val queue = state.phase == TaskPhase.WAITING_FOR_GAME && state.cloudStage == CloudStage.QUEUE
    val detail = if (queue) {
        (state.cloudProgress ?: tr(R.string.home_cloud_queue_waiting)) + "\n" + tr(R.string.web_run_queue_limit, state.config.cloudQueueMinutes)
    } else null
    val working = state.phase != TaskPhase.RUNNING && state.phase != TaskPhase.PAUSED
    Row(
        Modifier.clip(RoundedCornerShape(16.dp)).background(Scrim).padding(horizontal = 14.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        if (working) {
            CircularProgressIndicator(Modifier.size(16.dp), color = Color.White, strokeWidth = 2.dp)
        } else {
            Icon(if (state.phase == TaskPhase.PAUSED) M7Icons.Pause else M7Icons.Play, null, Modifier.size(18.dp), tint = Color.White)
        }
        Spacer(Modifier.width(10.dp))
        Column {
            Text(text, style = MaterialTheme.typography.titleSmall, color = Color.White, maxLines = 1, overflow = TextOverflow.Ellipsis)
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

/** 切走或锁屏后回来：说明为什么停了，确认画面正常再继续。暂停期间不会自己继续。 */
@Composable
private fun PausedOverlay(state: TaskState, actions: AppActions) {
    var resuming by remember { mutableStateOf(false) }
    // 恢复检查没放行（例如又锁屏了）时状态仍是已暂停，转圈一段时间后让按钮重新可点。
    LaunchedEffect(resuming) {
        if (resuming) {
            delay(RESUME_SPINNER_MS)
            resuming = false
        }
    }
    val reason = when (state.pauseReason) {
        PauseReason.SCREEN_LOCKED -> R.string.web_paused_locked
        PauseReason.BACKGROUNDED -> R.string.web_paused_background
        else -> R.string.web_paused_user
    }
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
                Icon(M7Icons.Pause, null, Modifier.size(36.dp), tint = MaterialTheme.colorScheme.primary)
                Spacer(Modifier.height(8.dp))
                Text(tr(R.string.phase_paused), style = MaterialTheme.typography.headlineSmall)
                Spacer(Modifier.height(8.dp))
                Text(tr(reason), style = MaterialTheme.typography.bodyMedium, textAlign = TextAlign.Center)
                Spacer(Modifier.height(4.dp))
                Text(
                    tr(R.string.web_paused_hint), style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant, textAlign = TextAlign.Center,
                )
                Spacer(Modifier.height(20.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                    OutlinedButton(actions.stop, Modifier.heightIn(min = 48.dp)) { Text(tr(R.string.web_stop_task)) }
                    Button(
                        {
                            resuming = true
                            actions.resumeTask()
                        },
                        Modifier.heightIn(min = 48.dp),
                        enabled = !resuming,
                    ) {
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

/** 演示模式不挂 WebView，用一块 16:9 的底色代替游戏画面，方便看叠加层的位置和对比度。 */
@Composable
private fun DemoStream(modifier: Modifier) {
    BoxWithConstraints(modifier, contentAlignment = Alignment.Center) {
        val width = minOf(maxWidth, maxHeight * 16f / 9f)
        Box(
            Modifier.size(width, width * 9f / 16f)
                .background(Brush.linearGradient(listOf(Color(0xFF26406B), Color(0xFF5B3A73), Color(0xFF14203A)))),
            contentAlignment = Alignment.Center,
        ) {
            Text(tr(R.string.web_run_demo), style = MaterialTheme.typography.titleMedium, color = Color.White.copy(alpha = 0.55f))
        }
    }
}
