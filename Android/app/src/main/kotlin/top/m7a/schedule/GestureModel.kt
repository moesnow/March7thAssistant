package top.m7a.schedule

import android.content.Context
import top.m7a.Json
import java.io.File

data class GesturePoint(val x: Int, val y: Int, val tMs: Int)

sealed interface UnlockStep {
    val delayBeforeMs: Int

    data class Tap(val x: Int, val y: Int, override val delayBeforeMs: Int = 0) : UnlockStep

    data class LongPress(
        val x: Int,
        val y: Int,
        val holdMs: Int,
        override val delayBeforeMs: Int = 0,
    ) : UnlockStep

    data class Swipe(
        val points: List<GesturePoint>,
        override val delayBeforeMs: Int = 0,
    ) : UnlockStep
}

data class UnlockGesture(
    val version: Int = VERSION,
    val screenWidth: Int,
    val screenHeight: Int,
    val rotation: Int,
    val steps: List<UnlockStep>,
) {
    fun encode(): String = Json.encode(
        mapOf(
            "version" to version,
            "screen_width" to screenWidth,
            "screen_height" to screenHeight,
            "rotation" to rotation,
            "steps" to steps.map(::encodeStep),
        )
    )

    companion object {
        const val VERSION = 1

        fun parseOrNull(raw: String?): UnlockGesture? {
            if (raw.isNullOrBlank()) return null
            return runCatching {
                val root = Json.decode(raw) as? Map<*, *> ?: return null
                if ((root["version"] as? Number)?.toInt() != VERSION) return null
                val width = (root["screen_width"] as? Number)?.toInt() ?: return null
                val height = (root["screen_height"] as? Number)?.toInt() ?: return null
                val rotation = (root["rotation"] as? Number)?.toInt() ?: return null
                if (width <= 0 || height <= 0 || rotation !in 0..3) return null
                val steps = (root["steps"] as? List<*>).orEmpty().mapNotNull { item ->
                    (item as? Map<*, *>)?.let(::decodeStep)
                }
                if (steps.isEmpty()) return null
                UnlockGesture(VERSION, width, height, rotation, steps)
            }.getOrNull()
        }

        private fun encodeStep(step: UnlockStep): Map<String, Any?> = buildMap {
            put("delay_before_ms", step.delayBeforeMs)
            when (step) {
                is UnlockStep.Tap -> {
                    put("type", "tap")
                    put("x", step.x)
                    put("y", step.y)
                }

                is UnlockStep.LongPress -> {
                    put("type", "long_press")
                    put("x", step.x)
                    put("y", step.y)
                    put("hold_ms", step.holdMs)
                }

                is UnlockStep.Swipe -> {
                    put("type", "swipe")
                    put(
                        "points",
                        step.points.map { point ->
                            mapOf("x" to point.x, "y" to point.y, "t_ms" to point.tMs)
                        },
                    )
                }
            }
        }

        private fun decodeStep(map: Map<*, *>): UnlockStep? {
            val delay = ((map["delay_before_ms"] as? Number)?.toInt() ?: 0).coerceIn(0, 10_000)
            fun int(key: String): Int = (map[key] as? Number)?.toInt() ?: 0
            return when (map["type"] as? String) {
                "tap" -> UnlockStep.Tap(int("x"), int("y"), delay)
                "long_press" -> UnlockStep.LongPress(
                    int("x"), int("y"), int("hold_ms").coerceIn(0, 10_000), delay,
                )

                "swipe" -> {
                    val points = (map["points"] as? List<*>).orEmpty().mapNotNull { item ->
                        val point = item as? Map<*, *> ?: return@mapNotNull null
                        GesturePoint(
                            (point["x"] as? Number)?.toInt() ?: return@mapNotNull null,
                            (point["y"] as? Number)?.toInt() ?: return@mapNotNull null,
                            (point["t_ms"] as? Number)?.toInt() ?: 0,
                        )
                    }
                    if (points.isEmpty()) null else UnlockStep.Swipe(points, delay)
                }

                else -> null
            }
        }
    }
}

/** 录制的解锁手势单独存放在应用私有目录，不随配置导出。 */
class UnlockGestureStore(context: Context) {
    private val file = File(File(context.applicationContext.filesDir, DIR_NAME), FILE_NAME)

    fun read(): UnlockGesture? = runCatching {
        if (!file.isFile) null else UnlockGesture.parseOrNull(file.readText())
    }.getOrNull()

    fun save(gesture: UnlockGesture): Boolean = runCatching {
        file.parentFile?.mkdirs()
        file.writeText(gesture.encode())
        true
    }.getOrDefault(false)

    fun clear() {
        runCatching { file.delete() }
    }

    private companion object {
        const val DIR_NAME = "unlock"
        const val FILE_NAME = "gesture.json"
    }
}
