package top.m7a.schedule

import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.graphics.PixelFormat
import android.graphics.Rect
import android.os.BatteryManager
import android.os.Build
import android.view.Gravity
import android.view.WindowManager
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.Spring
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.foundation.background
import androidx.compose.foundation.gestures.Orientation
import androidx.compose.foundation.gestures.draggable
import androidx.compose.foundation.gestures.rememberDraggableState
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.offset
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.ComposeView
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleOwner
import androidx.lifecycle.LifecycleRegistry
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.setViewTreeLifecycleOwner
import androidx.savedstate.SavedStateRegistry
import androidx.savedstate.SavedStateRegistryController
import androidx.savedstate.SavedStateRegistryOwner
import androidx.savedstate.setViewTreeSavedStateRegistryOwner
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import top.m7a.R
import top.m7a.TaskController
import top.m7a.TaskPhase
import top.m7a.TaskState
import top.m7a.ui.M7Icons
import top.m7a.ui.title
import java.time.LocalTime
import java.time.format.DateTimeFormatter

/**
 * 定时任务运行期间的屏保覆盖层。
 *
 * 使用系统悬浮窗盖住任务画面并把亮度压到最低，同时用 FLAG_KEEP_SCREEN_ON 保持亮屏。
 * 需要悬浮窗权限；无权限时 [show] 返回 false，由调用方记录并继续执行任务。
 */
internal class ScheduleScreenSaver(context: Context) : LifecycleOwner, SavedStateRegistryOwner {
    private val appContext = context.applicationContext
    private val windowManager = appContext.getSystemService(Context.WINDOW_SERVICE) as WindowManager
    private var composeView: ComposeView? = null

    private val lifecycleRegistry = LifecycleRegistry(this)
    private val savedStateRegistryController = SavedStateRegistryController.create(this)
    private var lifecycleReady = false

    override val lifecycle: Lifecycle get() = lifecycleRegistry
    override val savedStateRegistry: SavedStateRegistry get() = savedStateRegistryController.savedStateRegistry

    fun isShowing(): Boolean = composeView != null

    /** 在主线程调用。 */
    fun show(): Boolean {
        if (composeView != null) return true
        if (!OverlaySettings.isAllowed(appContext)) return false
        ensureLifecycleReady()
        val view = ComposeView(appContext).apply {
            setViewTreeLifecycleOwner(this@ScheduleScreenSaver)
            setViewTreeSavedStateRegistryOwner(this@ScheduleScreenSaver)
            setContent {
                ScheduleScreenSaverContent(onUnlock = { hide() })
            }
        }
        return try {
            windowManager.addView(view, createLayoutParams())
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                view.addOnLayoutChangeListener { v, _, _, _, _, _, _, _, _ ->
                    val barHeightPx = (v.resources.displayMetrics.density * 120).toInt()
                    v.systemGestureExclusionRects = listOf(Rect(0, v.height - barHeightPx, v.width, v.height))
                }
            }
            lifecycleRegistry.currentState = Lifecycle.State.STARTED
            lifecycleRegistry.currentState = Lifecycle.State.RESUMED
            composeView = view
            true
        } catch (_: Exception) {
            runCatching { windowManager.removeView(view) }
            false
        }
    }

    /** 在主线程调用。 */
    fun hide() {
        val view = composeView ?: return
        composeView = null
        runCatching {
            lifecycleRegistry.currentState = Lifecycle.State.STARTED
            lifecycleRegistry.currentState = Lifecycle.State.CREATED
            windowManager.removeView(view)
        }
    }

    private fun ensureLifecycleReady() {
        if (lifecycleReady) return
        savedStateRegistryController.performRestore(null)
        lifecycleRegistry.currentState = Lifecycle.State.CREATED
        lifecycleReady = true
    }

    private fun createLayoutParams(): WindowManager.LayoutParams {
        @Suppress("DEPRECATION")
        val flags = WindowManager.LayoutParams.FLAG_LAYOUT_IN_SCREEN or
            WindowManager.LayoutParams.FLAG_LAYOUT_NO_LIMITS or
            WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON or
            WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE or
            WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED
        return WindowManager.LayoutParams(
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.MATCH_PARENT,
            WindowManager.LayoutParams.TYPE_APPLICATION_OVERLAY,
            flags,
            PixelFormat.TRANSLUCENT,
        ).apply {
            gravity = Gravity.CENTER
            screenBrightness = 0.01f
            layoutInDisplayCutoutMode =
                WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_SHORT_EDGES
        }
    }
}

@Composable
private fun ScheduleScreenSaverContent(onUnlock: () -> Unit) {
    val context = LocalContext.current
    val controller = remember { TaskController.get(context) }
    val taskState by controller.state.collectAsStateWithLifecycle()
    val battery = rememberBatteryState()

    var currentTime by remember { mutableStateOf(LocalTime.now()) }
    val timeFormatter = remember { DateTimeFormatter.ofPattern("HH:mm") }

    val configuration = LocalConfiguration.current
    val density = LocalDensity.current
    val maxOffsetXPx = with(density) { (configuration.screenWidthDp / 8).dp.roundToPx() }
    val maxOffsetYPx = with(density) { (configuration.screenHeightDp / 4).dp.roundToPx() }
    var burnInOffsetX by remember { mutableIntStateOf(0) }
    var burnInOffsetY by remember { mutableIntStateOf(0) }

    LaunchedEffect(Unit) {
        while (true) {
            currentTime = LocalTime.now()
            delay(30_000L)
            burnInOffsetX = if (maxOffsetXPx > 0) (-maxOffsetXPx..maxOffsetXPx).random() else 0
            burnInOffsetY = if (maxOffsetYPx > 0) (-maxOffsetYPx..maxOffsetYPx).random() else 0
        }
    }

    Box(Modifier.fillMaxSize().background(Color.Black)) {
        Column(
            modifier = Modifier
                .align(Alignment.Center)
                .offset { IntOffset(burnInOffsetX, burnInOffsetY) },
            horizontalAlignment = Alignment.CenterHorizontally,
            verticalArrangement = Arrangement.spacedBy(16.dp),
        ) {
            Text(
                text = currentTime.format(timeFormatter),
                style = MaterialTheme.typography.displayLarge.copy(fontSize = 96.sp, fontWeight = FontWeight.Light),
                color = Color.White.copy(alpha = 0.5f),
                maxLines = 1,
            )
            Text(
                text = "${if (battery.isCharging) "⚡" else "🔋"} ${battery.level}%",
                style = MaterialTheme.typography.titleMedium,
                color = Color.White.copy(alpha = 0.4f),
            )
            Text(
                text = taskStatusText(taskState),
                style = MaterialTheme.typography.bodyMedium,
                color = Color(0xFFB388FF).copy(alpha = 0.6f),
                maxLines = 1,
                overflow = TextOverflow.Ellipsis,
                modifier = Modifier.padding(horizontal = 32.dp),
            )
        }

        SlideToUnlockBar(
            modifier = Modifier
                .align(Alignment.BottomCenter)
                .padding(bottom = 56.dp)
                .padding(horizontal = 32.dp)
                .fillMaxWidth(),
            onUnlock = onUnlock,
        )
    }
}

@Composable
private fun taskStatusText(state: TaskState): String = when (state.phase) {
    TaskPhase.IDLE, TaskPhase.CLEANING, TaskPhase.STOPPING ->
        stringResource(R.string.schedule_screensaver_waiting)

    TaskPhase.PREPARING, TaskPhase.WAITING_FOR_GAME, TaskPhase.RUNNING, TaskPhase.PAUSED ->
        stringResource(R.string.schedule_screensaver_running, stringResource(state.task.title))

    TaskPhase.SUCCEEDED -> stringResource(R.string.schedule_screensaver_done)
    TaskPhase.STOPPED -> stringResource(R.string.schedule_screensaver_stopped)
    TaskPhase.FAILED -> stringResource(R.string.schedule_screensaver_failed)
}

@Composable
private fun SlideToUnlockBar(modifier: Modifier = Modifier, onUnlock: () -> Unit) {
    val density = LocalDensity.current
    val thumbDiameter = 48.dp
    val trackHeight = 60.dp
    val trackPadding = 6.dp
    val thumbDiameterPx = with(density) { thumbDiameter.toPx() }
    val trackPaddingPx = with(density) { trackPadding.toPx() }

    var trackWidthPx by remember { mutableFloatStateOf(0f) }
    val maxOffset = (trackWidthPx - thumbDiameterPx - trackPaddingPx * 2).coerceAtLeast(0f)

    var dragOffset by remember { mutableFloatStateOf(0f) }
    val springAnim = remember { Animatable(0f) }
    var isAnimating by remember { mutableStateOf(false) }
    val scope = rememberCoroutineScope()

    val displayOffset = if (isAnimating) springAnim.value else dragOffset
    val progress = if (maxOffset > 0f) (displayOffset / maxOffset).coerceIn(0f, 1f) else 0f

    Box(
        modifier = modifier
            .height(trackHeight)
            .onSizeChanged { trackWidthPx = it.width.toFloat() }
            .clip(CircleShape)
            .background(Color.White.copy(alpha = 0.13f))
            .draggable(
                orientation = Orientation.Horizontal,
                state = rememberDraggableState { delta ->
                    if (!isAnimating && maxOffset > 0f) {
                        dragOffset = (dragOffset + delta).coerceIn(0f, maxOffset)
                    }
                },
                onDragStopped = { velocity ->
                    if (!isAnimating && maxOffset > 0f) {
                        if (dragOffset >= maxOffset * 0.75f || velocity > 1000f) {
                            scope.launch {
                                isAnimating = true
                                springAnim.snapTo(dragOffset)
                                springAnim.animateTo(maxOffset, tween(120))
                                springAnim.snapTo(0f)
                                dragOffset = 0f
                                isAnimating = false
                                onUnlock()
                            }
                        } else {
                            scope.launch {
                                isAnimating = true
                                springAnim.snapTo(dragOffset)
                                dragOffset = 0f
                                springAnim.animateTo(
                                    0f,
                                    spring(
                                        dampingRatio = Spring.DampingRatioMediumBouncy,
                                        stiffness = Spring.StiffnessMedium,
                                    ),
                                )
                                isAnimating = false
                            }
                        }
                    }
                },
            ),
    ) {
        Text(
            text = stringResource(R.string.schedule_screensaver_swipe),
            style = MaterialTheme.typography.bodyLarge.copy(letterSpacing = 3.sp),
            color = Color.White.copy(alpha = 0.6f),
            modifier = Modifier
                .align(Alignment.Center)
                .alpha((1f - progress * 2f).coerceIn(0f, 1f)),
        )

        Box(
            modifier = Modifier
                .padding(trackPadding)
                .size(thumbDiameter)
                .offset { IntOffset(displayOffset.toInt(), 0) }
                .clip(CircleShape)
                .background(Color.White.copy(alpha = 0.50f)),
            contentAlignment = Alignment.Center,
        ) {
            Icon(
                imageVector = M7Icons.ChevronRight,
                contentDescription = null,
                tint = Color(0xFF1A1A1A),
                modifier = Modifier.size(22.dp),
            )
        }
    }
}

private data class BatteryState(val level: Int = 100, val isCharging: Boolean = false)

@Composable
private fun rememberBatteryState(): BatteryState {
    val context = LocalContext.current
    var state by remember { mutableStateOf(BatteryState()) }
    LaunchedEffect(Unit) {
        while (true) {
            context.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))?.let { intent ->
                val level = intent.getIntExtra(BatteryManager.EXTRA_LEVEL, -1)
                val scale = intent.getIntExtra(BatteryManager.EXTRA_SCALE, -1)
                val status = intent.getIntExtra(BatteryManager.EXTRA_STATUS, -1)
                if (scale > 0 && level >= 0) {
                    state = BatteryState(
                        level = level * 100 / scale,
                        isCharging = status == BatteryManager.BATTERY_STATUS_CHARGING ||
                            status == BatteryManager.BATTERY_STATUS_FULL,
                    )
                }
            }
            delay(30_000L)
        }
    }
    return state
}
