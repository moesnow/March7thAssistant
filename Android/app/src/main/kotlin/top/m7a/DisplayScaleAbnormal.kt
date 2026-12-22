package top.m7a

/** OPPO / 一加 / 真我设备常见的系统游戏助手 / 游戏空间包名（只读检测与跳转，不修改任何系统设置）。 */
internal val OPLUS_GAME_ASSISTANT_PACKAGES = listOf(
    "com.oplus.games",
    "com.coloros.gamespace",
    "com.heytap.gamespace",
)

/** Python 在启动期检测到标题文字可见但 1:1 模板持续失配时传回的结构化诊断摘要。 */
internal data class DisplayScaleDetails(
    val template: String? = null,
    val score: Double? = null,
    val bestScale: Double? = null,
    val bestScore: Double? = null,
    val cropSharpness: Double? = null,
    val fullSharpness: Double? = null,
    val bufferSize: String? = null,
    val downscaleFactor: Double? = null,
    val powerSaveMode: Boolean? = null,
    val eyeProtect: Boolean? = null,
    val lowResolutionSwitch: Boolean? = null,
    val smallWindowBounds: String? = null,
)

/** 本机只读检测到的明确画面/省电诱因线索；未读到时绝不臆测。 */
internal sealed class DisplayClue {
    data object PowerSaveMode : DisplayClue()
    data class DownscaleFactor(val factor: Double) : DisplayClue()
    data class BufferSize(val size: String) : DisplayClue()
    data object EyeProtect : DisplayClue()
    data object LowResolutionSwitch : DisplayClue()
    data object ColorCorrection : DisplayClue()
}

internal fun parseDisplayScaleMap(raw: String?): Map<String, Any?>? {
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

internal fun parseDisplayScaleDetails(raw: String?): DisplayScaleDetails? {
    val map = parseDisplayScaleMap(raw) ?: return null
    fun num(key: String): Double? = (map[key] as? Number)?.toDouble()
    fun bool(key: String): Boolean? = map[key] as? Boolean
    fun str(key: String): String? = (map[key] as? String)?.takeIf { it.isNotBlank() }
    return DisplayScaleDetails(
        template = str("template"),
        score = num("score"),
        bestScale = num("best_scale"),
        bestScore = num("best_score"),
        cropSharpness = num("crop_sharpness"),
        fullSharpness = num("full_sharpness"),
        bufferSize = str("buffer_size"),
        downscaleFactor = num("downscale_factor"),
        powerSaveMode = bool("power_save_mode"),
        eyeProtect = bool("eye_protect"),
        lowResolutionSwitch = bool("low_resolution_switch"),
        smallWindowBounds = str("small_window_bounds"),
    )
}

internal fun detectedDisplayClues(
    details: DisplayScaleDetails?,
    powerSaveMode: Boolean? = null,
    colorCorrectionActive: Boolean? = null,
): List<DisplayClue> = buildList {
    if (powerSaveMode == true || details?.powerSaveMode == true) {
        add(DisplayClue.PowerSaveMode)
    }
    val factor = details?.downscaleFactor
    if (factor != null && factor in 0.1..0.989) {
        add(DisplayClue.DownscaleFactor(factor))
    }
    details?.bufferSize?.takeIf { it.isNotBlank() }?.let {
        add(DisplayClue.BufferSize(it))
    }
    if (details?.eyeProtect == true) {
        add(DisplayClue.EyeProtect)
    }
    if (details?.lowResolutionSwitch == true) {
        add(DisplayClue.LowResolutionSwitch)
    }
    if (colorCorrectionActive == true) {
        add(DisplayClue.ColorCorrection)
    }
}

/**
 * 决定本轮结束后是否弹出「检测到游戏画面缩放或模糊」排查指引弹窗。
 * 荣耀设备尚未确认关闭智能分辨率时先让荣耀专属弹窗展示，避免连续双弹窗；
 * 一旦本次实测命中画面退化，仍会在本轮结束后提醒，不做永久静默。
 */
internal fun shouldPromptDisplayScaleAbnormal(
    result: String,
    startupDisplayDegraded: Boolean = false,
    honorPromptShown: Boolean = false,
    gameReadyReached: Boolean = false,
    manualLoginSeen: Boolean = false,
    inCloudQueue: Boolean = false,
): Boolean {
    if (honorPromptShown) return false
    if (result == "success") return false
    if (result == "display_scale_abnormal") return true
    if (!startupDisplayDegraded) return false
    if (result == "stopped") {
        return !gameReadyReached && !manualLoginSeen && !inCloudQueue
    }
    return result == "game_start_timeout"
}
