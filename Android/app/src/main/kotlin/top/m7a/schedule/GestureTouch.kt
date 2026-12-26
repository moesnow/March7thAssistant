package top.m7a.schedule

import kotlin.math.min
import kotlin.math.roundToInt

internal data class TouchPoint(val x: Int, val y: Int, val tMs: Int)

internal data class TouchStroke(val points: List<TouchPoint>, val endTMs: Int)

/** evdev 事件流 → 单指轨迹。兼容 MT 协议 B、协议 A 与老式单点。 */
internal class TouchStreamParser {
    private val _strokes = mutableListOf<TouchStroke>()
    val strokes: List<TouchStroke> get() = _strokes

    private var slot = 0
    private var primarySlot = NO_SLOT
    private var usesTrackingId = false
    private var btnTouch = false
    private var usesBtnTouch = false
    private var usesMt = false
    private var curX = -1
    private var curY = -1
    private var frameHasCoords = false
    private var mtFrameIndex = 0
    private var current: MutableList<TouchPoint>? = null

    fun onEvent(type: Int, code: Int, value: Int, tMs: Int) {
        when (type) {
            EV_ABS -> onAbs(code, value)
            EV_KEY -> if (code == BTN_TOUCH) {
                usesBtnTouch = true
                btnTouch = value != 0
            }

            EV_SYN -> when (code) {
                SYN_MT_REPORT -> mtFrameIndex++
                SYN_REPORT -> {
                    commitFrame(tMs)
                    frameHasCoords = false
                    mtFrameIndex = 0
                }
            }
        }
    }

    fun finish(tMs: Int) = closeStroke(tMs)

    private fun onAbs(code: Int, value: Int) {
        when (code) {
            ABS_MT_SLOT -> slot = value
            ABS_MT_TRACKING_ID -> {
                usesTrackingId = true
                if (value >= 0) {
                    if (primarySlot == NO_SLOT) primarySlot = slot
                } else if (slot == primarySlot) {
                    primarySlot = NO_SLOT
                }
            }

            ABS_MT_POSITION_X -> {
                usesMt = true
                if (isPrimaryContact()) {
                    curX = value
                    frameHasCoords = true
                }
            }

            ABS_MT_POSITION_Y -> {
                usesMt = true
                if (isPrimaryContact()) {
                    curY = value
                    frameHasCoords = true
                }
            }

            ABS_X -> if (!usesMt) {
                curX = value
                frameHasCoords = true
            }

            ABS_Y -> if (!usesMt) {
                curY = value
                frameHasCoords = true
            }
        }
    }

    private fun isPrimaryContact() = mtFrameIndex == 0 &&
        if (usesTrackingId) slot == primarySlot else slot == 0

    private fun commitFrame(tMs: Int) {
        val down = when {
            usesTrackingId -> primarySlot != NO_SLOT
            usesBtnTouch -> btnTouch
            else -> frameHasCoords
        }
        if (down && curX >= 0 && curY >= 0) appendPoint(tMs) else closeStroke(tMs)
    }

    private fun appendPoint(tMs: Int) {
        val points = current ?: mutableListOf<TouchPoint>().also { current = it }
        if (points.size >= MAX_POINTS_PER_STROKE) return
        val last = points.lastOrNull()
        if (last != null && last.x == curX && last.y == curY) return
        points.add(TouchPoint(curX, curY, tMs))
    }

    private fun closeStroke(tMs: Int) {
        val points = current
        current = null
        curX = -1
        curY = -1
        if (points.isNullOrEmpty()) return
        if (_strokes.size >= MAX_STROKES) return
        _strokes.add(TouchStroke(points, tMs.coerceAtLeast(points.last().tMs)))
    }

    companion object {
        const val EV_SYN = 0x00
        const val EV_KEY = 0x01
        const val EV_ABS = 0x03
        const val SYN_REPORT = 0x00
        const val SYN_MT_REPORT = 0x02
        const val BTN_TOUCH = 0x14a
        const val ABS_X = 0x00
        const val ABS_Y = 0x01
        const val ABS_MT_SLOT = 0x2f
        const val ABS_MT_POSITION_X = 0x35
        const val ABS_MT_POSITION_Y = 0x36
        const val ABS_MT_TRACKING_ID = 0x39
        const val MAX_POINTS_PER_STROKE = 4000
        const val MAX_STROKES = 128
        private const val NO_SLOT = -1
    }
}

internal data class TouchDeviceInfo(
    val path: String,
    val name: String,
    val absXMin: Int,
    val absXMax: Int,
    val absYMin: Int,
    val absYMax: Int,
) {
    val rangeX: Int get() = absXMax - absXMin + 1
    val rangeY: Int get() = absYMax - absYMin + 1
    val usable: Boolean get() = rangeX > 1 && rangeY > 1
}

internal data class ScreenGeometry(val width: Int, val height: Int, val rotation: Int)

internal object TouchCoordMapper {
    fun mapStrokes(
        strokes: List<TouchStroke>,
        device: TouchDeviceInfo,
        screen: ScreenGeometry,
    ): List<TouchStroke> = strokes.map { stroke ->
        TouchStroke(
            points = stroke.points.map { point ->
                val (x, y) = mapPoint(point.x, point.y, device, screen)
                TouchPoint(x, y, point.tMs)
            },
            endTMs = stroke.endTMs,
        )
    }

    fun mapPoint(
        rawX: Int,
        rawY: Int,
        device: TouchDeviceInfo,
        screen: ScreenGeometry,
    ): Pair<Int, Int> {
        val naturalWidth = if (screen.rotation % 2 == 0) screen.width else screen.height
        val naturalHeight = if (screen.rotation % 2 == 0) screen.height else screen.width
        val nx = ((rawX - device.absXMin).toLong() * naturalWidth / device.rangeX)
            .toInt().coerceIn(0, naturalWidth - 1)
        val ny = ((rawY - device.absYMin).toLong() * naturalHeight / device.rangeY)
            .toInt().coerceIn(0, naturalHeight - 1)
        return naturalToLogical(nx, ny, naturalWidth, naturalHeight, screen.rotation)
    }

    fun naturalToLogical(
        nx: Int,
        ny: Int,
        naturalWidth: Int,
        naturalHeight: Int,
        rotation: Int,
    ): Pair<Int, Int> = when (rotation) {
        1 -> ny to (naturalWidth - 1 - nx)
        2 -> (naturalWidth - 1 - nx) to (naturalHeight - 1 - ny)
        3 -> (naturalHeight - 1 - ny) to nx
        else -> nx to ny
    }
}

/** 原始轨迹 → 可回放的步骤序列。 */
internal object UnlockGestureCodec {
    const val TAP_MOVE_TOLERANCE_PX = 20
    const val LONG_PRESS_MIN_MS = 500
    const val MAX_GAP_MS = 1500
    const val MIN_POINT_INTERVAL_MS = 8
    const val SHARP_MOVE_PX = 16
    const val MAX_POINTS_PER_SWIPE = 400
    const val MAX_STEPS = 64

    fun build(strokes: List<TouchStroke>, screen: ScreenGeometry): UnlockGesture = UnlockGesture(
        screenWidth = screen.width,
        screenHeight = screen.height,
        rotation = screen.rotation,
        steps = toSteps(strokes),
    )

    fun toSteps(strokes: List<TouchStroke>): List<UnlockStep> {
        val steps = mutableListOf<UnlockStep>()
        var prevEnd: Int? = null
        for (stroke in strokes) {
            if (steps.size >= MAX_STEPS) break
            if (stroke.points.isEmpty()) continue
            val start = stroke.points.first().tMs
            val delay = prevEnd?.let { (start - it).coerceIn(0, MAX_GAP_MS) } ?: 0
            steps += classify(stroke, delay)
            prevEnd = stroke.endTMs
        }
        return steps
    }

    private fun classify(stroke: TouchStroke, delayBeforeMs: Int): UnlockStep {
        val points = stroke.points
        val first = points.first()
        val duration = (stroke.endTMs - first.tMs).coerceAtLeast(0)
        val moved = points.any { farther(it.x - first.x, it.y - first.y, TAP_MOVE_TOLERANCE_PX) }
        val trace = if (moved) decimate(points) else emptyList()
        return when {
            moved && trace.size >= 2 -> UnlockStep.Swipe(trace, delayBeforeMs)
            duration >= LONG_PRESS_MIN_MS -> UnlockStep.LongPress(first.x, first.y, duration, delayBeforeMs)
            else -> UnlockStep.Tap(first.x, first.y, delayBeforeMs)
        }
    }

    private fun decimate(points: List<TouchPoint>): List<GesturePoint> {
        val kept = mutableListOf<TouchPoint>()
        for ((i, point) in points.withIndex()) {
            val last = kept.lastOrNull()
            val keep = last == null ||
                i == points.lastIndex ||
                point.tMs - last.tMs >= MIN_POINT_INTERVAL_MS ||
                farther(point.x - last.x, point.y - last.y, SHARP_MOVE_PX - 1)
            if (keep) kept += point
        }
        val sampled = if (kept.size > MAX_POINTS_PER_SWIPE) resample(kept) else kept
        val t0 = sampled.first().tMs
        return sampled.map { GesturePoint(it.x, it.y, it.tMs - t0) }
    }

    private fun resample(points: List<TouchPoint>): List<TouchPoint> {
        val out = ArrayList<TouchPoint>(MAX_POINTS_PER_SWIPE)
        val step = (points.size - 1).toDouble() / (MAX_POINTS_PER_SWIPE - 1)
        for (i in 0 until MAX_POINTS_PER_SWIPE - 1) {
            out += points[min((i * step).roundToInt(), points.lastIndex)]
        }
        out += points.last()
        return out
    }

    private fun farther(dx: Int, dy: Int, thresholdPx: Int): Boolean =
        dx.toLong() * dx + dy.toLong() * dy > thresholdPx.toLong() * thresholdPx
}
