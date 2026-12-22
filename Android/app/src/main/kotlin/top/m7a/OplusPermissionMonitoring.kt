package top.m7a

import android.os.Build

/** OPPO / 一加 / 真我设备在等待游戏就绪阶段持续这么久仍被手动停止时，视为疑似因点击无效卡住。 */
internal const val OPLUS_PERMISSION_MONITORING_STOP_WAIT_MS = 30_000L

private val OPLUS_BRANDS = setOf("oppo", "oneplus", "realme")
private val XIAOMI_BRANDS = setOf("xiaomi", "redmi", "poco")

/** 可能由 ColorOS / OxygenOS / realme UI「禁止权限监控」拦截模拟点按引起的失败码。 */
private val OPLUS_PERMISSION_MONITORING_TRIGGER_ERRORS = setOf(
    "touch_unresponsive",
    "inject_denied",
    "inject_failed",
    "game_start_timeout",
    "cloud_app_input_unconfirmed",
    "cloud_app_start_timeout",
    "task_failed",
)

/** 识别 OPPO / 一加 / 真我（ColorOS、OxygenOS、realme UI）设备。 */
internal fun isOplusDevice(
    brand: String? = Build.BRAND,
    manufacturer: String? = Build.MANUFACTURER,
): Boolean = listOf(brand, manufacturer).any { it?.trim()?.lowercase() in OPLUS_BRANDS }

/** 识别小米 / Redmi / POCO（MIUI、HyperOS）设备。 */
internal fun isXiaomiDevice(
    brand: String? = Build.BRAND,
    manufacturer: String? = Build.MANUFACTURER,
): Boolean = listOf(brand, manufacturer).any { it?.trim()?.lowercase() in XIAOMI_BRANDS }

/**
 * 决定本轮结束后是否弹出 OPPO / 一加 / 真我「禁止权限监控」强确认弹窗。
 * 仅在 Shizuku 模式、设备属于 Oplus 系、用户尚未明确确认开启且本轮出现点按/启动相关异常或卡住后手动停止时返回 true；
 * 若已明确检出是画面缩放/模糊导致未识别到标题按钮（非点击被拦截），则不误弹此窗。
 */
internal fun shouldPromptOplusPermissionMonitoring(
    oplusDevice: Boolean,
    privilege: Privilege,
    alreadyConfirmed: Boolean,
    result: String,
    startupInputUnresponsive: Boolean = false,
    startupDisplayDegraded: Boolean = false,
    waitingForGameDurationMs: Long? = null,
    gameReadyReached: Boolean = false,
    manualLoginSeen: Boolean = false,
    inCloudQueue: Boolean = false,
): Boolean {
    if (!oplusDevice || privilege != Privilege.SHIZUKU || alreadyConfirmed) return false
    if (result == "success" || result == "display_scale_abnormal") return false
    if (startupDisplayDegraded && !startupInputUnresponsive) return false
    if (result == "stopped") {
        if (gameReadyReached || manualLoginSeen || inCloudQueue) return false
        return startupInputUnresponsive || (waitingForGameDurationMs ?: 0L) >= OPLUS_PERMISSION_MONITORING_STOP_WAIT_MS
    }
    return result in OPLUS_PERMISSION_MONITORING_TRIGGER_ERRORS
}
