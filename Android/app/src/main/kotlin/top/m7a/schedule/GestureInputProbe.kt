package top.m7a.schedule

import android.content.Context
import android.graphics.Point
import android.hardware.display.DisplayManager
import android.view.Display
import top.m7a.PermissionState
import top.m7a.Privilege

/** 用 getevent -p 找触摸屏并拿到 ABS 量程，按结构特征打分。 */
internal object GestureInputProbe {
    private val DEVICE_LINE = Regex("""^add device \d+:\s*(\S+)""")
    private val NAME_LINE = Regex("""^\s*name:\s*"(.*)"\s*$""")
    private val SECTION_LINE = Regex("""^\s*([A-Z]{2,3})\s*\(\d{4}\):(.*)$""")
    private val ABS_LINE = Regex("""([0-9a-fA-F]{4})\s*:\s*value\s+-?\d+,\s*min\s+(-?\d+),\s*max\s+(-?\d+)""")
    private val HEX_TOKEN = Regex("""\b[0-9a-fA-F]{4}\b""")

    fun findTouchDevice(privilege: Privilege, permission: PermissionState): TouchDeviceInfo? {
        val output = ScheduleShell.captureText(
            privilege, permission, listOf("/system/bin/getevent", "-p"), timeoutMs = 5_000L,
        ) ?: return null
        return parse(output).firstOrNull()
    }

    fun parse(output: String): List<TouchDeviceInfo> {
        val candidates = mutableListOf<Pair<TouchDeviceInfo, Long>>()
        var path: String? = null
        var name = ""
        var direct = false
        val abs = mutableMapOf<Int, IntArray>()
        val keys = mutableSetOf<Int>()
        var section: String? = null

        fun flush() {
            val devPath = path ?: return
            val mtX = abs[TouchStreamParser.ABS_MT_POSITION_X]
            val mtY = abs[TouchStreamParser.ABS_MT_POSITION_Y]
            val multiTouch = mtX != null && mtY != null
            val x = mtX ?: abs[TouchStreamParser.ABS_X]
            val y = mtY ?: abs[TouchStreamParser.ABS_Y]
            if (x == null || y == null || BTN_TOOL_PEN in keys) return
            val info = TouchDeviceInfo(devPath, name, x[0], x[1], y[0], y[1])
            if (!info.usable) return
            var score = info.rangeX.toLong() * info.rangeY
            if (multiTouch && TouchStreamParser.ABS_MT_TRACKING_ID in abs) score += 100_000_000_000L
            if (direct) score += 8_000_000_000L
            if (TouchStreamParser.BTN_TOUCH in keys) score += 4_000_000_000L
            if (TouchStreamParser.ABS_MT_SLOT in abs) score += 1_000_000_000L
            if (multiTouch) score += 500_000_000L
            if (name.contains("touch", ignoreCase = true)) score += 100_000_000L
            candidates += info to score
        }

        for (line in output.lineSequence()) {
            val trimmed = line.trim()
            val header = DEVICE_LINE.find(trimmed)
            if (header != null) {
                flush()
                path = header.groupValues[1]
                name = ""
                direct = false
                abs.clear()
                keys.clear()
                section = null
                continue
            }
            if (path == null) continue
            val nameMatch = NAME_LINE.find(line)
            if (nameMatch != null) {
                name = nameMatch.groupValues[1]
                section = null
                continue
            }
            if (trimmed.startsWith("events:")) {
                section = null
                continue
            }
            if (trimmed.startsWith("input props:")) {
                section = "PROPS"
                continue
            }
            val sectionMatch = SECTION_LINE.find(line)
            val content = if (sectionMatch != null) {
                section = sectionMatch.groupValues[1]
                sectionMatch.groupValues[2]
            } else {
                line
            }
            when (section) {
                "ABS" -> ABS_LINE.find(content)?.let {
                    abs[it.groupValues[1].toInt(16)] = intArrayOf(it.groupValues[2].toInt(), it.groupValues[3].toInt())
                }

                "KEY" -> HEX_TOKEN.findAll(content).forEach { keys += it.value.toInt(16) }
                "PROPS" -> if (content.contains("INPUT_PROP_DIRECT")) direct = true
            }
        }
        flush()
        return candidates.sortedByDescending { it.second }.map { it.first }
    }

    fun screenGeometry(context: Context): ScreenGeometry? = runCatching {
        val display = context.getSystemService(DisplayManager::class.java)?.getDisplay(Display.DEFAULT_DISPLAY)
            ?: return null
        val point = Point()
        @Suppress("DEPRECATION")
        display.getRealSize(point)
        if (point.x <= 0 || point.y <= 0) return null
        ScreenGeometry(point.x, point.y, display.rotation)
    }.getOrNull()

    private const val BTN_TOOL_PEN = 0x140
}
