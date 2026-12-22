package top.m7a

import android.os.Build

private val VIVO_BRANDS = setOf("vivo", "iqoo")

private val VIVO_CALLER_HINTS = setOf(
    "vivo_abe",
    "vivo_pem",
    "vivo_system",
    "vivo_without_cancel_noti",
)

/** 识别 vivo / iQOO（OriginOS / Funtouch OS）设备。 */
internal fun isVivoDevice(
    brand: String? = Build.BRAND,
    manufacturer: String? = Build.MANUFACTURER,
): Boolean = listOf(brand, manufacturer).any { it?.trim()?.lowercase() in VIVO_BRANDS }

/** Python 在 game_exited / 跨屏回迁熔断时传回的结构化诊断摘要（只含只读归因字段）。 */
internal data class GameExitDetails(
    val category: String? = null,
    val basis: String? = null,
    val reason: Int? = null,
    val status: Int? = null,
    val callerHint: String? = null,
    val exitContext: String? = null,
    val pulledToPrimary: Boolean? = null,
)

internal enum class GameExitGuidance {
    NONE,
    PRIMARY_DISPLAY_PULL,
    LOW_MEMORY,
    VIVO_FORCE_STOP,
    SYSTEM_FORCE_STOP,
}

internal fun parseGameExitMap(raw: String?): Map<String, Any?>? {
    if (raw.isNullOrBlank()) return null
    val decoded = runCatching { Json.decode(raw) }.getOrNull() as? Map<*, *> ?: return null
    val result = linkedMapOf<String, Any?>()
    for ((key, value) in decoded) {
        if (key is String && value != null) {
            result[key] = value
        }
    }
    return result.takeIf { it.isNotEmpty() }
}

internal fun parseGameExitDetails(raw: String?): GameExitDetails? {
    val map = parseGameExitMap(raw) ?: return null
    fun intVal(key: String): Int? = (map[key] as? Number)?.toInt()
    fun boolVal(key: String): Boolean? = map[key] as? Boolean
    fun strVal(key: String): String? = (map[key] as? String)?.takeIf { it.isNotBlank() }
    return GameExitDetails(
        category = strVal("category"),
        basis = strVal("basis"),
        reason = intVal("reason"),
        status = intVal("status"),
        callerHint = strVal("caller_hint"),
        exitContext = strVal("exit_context"),
        pulledToPrimary = boolVal("pulled_to_primary"),
    )
}

/**
 * 按只读退出归因选择针对性的用户指引。
 * 优先级：切回主屏跨屏冲突 > 明确低内存 OOM > vivo/iQOO 厂商强停或机型默认提示 > 其他厂商系统强停 > 通用说明。
 */
internal fun classifyGameExitGuidance(
    details: GameExitDetails?,
    vivoDevice: Boolean,
): GameExitGuidance {
    if (details != null) {
        if (details.exitContext == "after_move_back"
            || details.exitContext == "pulled_to_primary_display"
            || details.pulledToPrimary == true
        ) {
            return GameExitGuidance.PRIMARY_DISPLAY_PULL
        }
        if (details.reason == 3) {
            return GameExitGuidance.LOW_MEMORY
        }
        if (details.callerHint in VIVO_CALLER_HINTS
            || (vivoDevice && (details.category == "system_force_stop" || details.callerHint == "system_uid_1000"))
        ) {
            return GameExitGuidance.VIVO_FORCE_STOP
        }
        if (details.category == "system_force_stop") {
            return GameExitGuidance.SYSTEM_FORCE_STOP
        }
    }
    if (vivoDevice) {
        return GameExitGuidance.VIVO_FORCE_STOP
    }
    return GameExitGuidance.NONE
}
