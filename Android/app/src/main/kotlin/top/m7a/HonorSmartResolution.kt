package top.m7a

import android.os.Build

/** 荣耀设备在等待游戏就绪阶段持续这么久仍被手动停止时，视为疑似卡在启动界面。 */
internal const val HONOR_SMART_RESOLUTION_STOP_WAIT_MS = 30_000L

/** 与荣耀「智能分辨率」无关的前置、权限、连接、锁屏或云游戏策略类错误。 */
private val HONOR_SMART_RESOLUTION_UNRELATED_ERRORS = setOf(
    "service_busy",
    "cleanup_pending",
    "service_start",
    "permission_unavailable",
    "shizuku_unsupported",
    "root_unavailable",
    "foreground_start",
    "interrupted",
    "protocol_mismatch",
    "service_version",
    "shell_context_init_failed",
    "game_not_installed",
    "game_client_other",
    "manual_action_required",
    "cloud_time_exhausted",
    "cloud_paid_time_disabled",
    "cloud_queue_timeout",
    "cloud_mobile_data_disabled",
    "cloud_floating_ball",
    "keyguard_locked",
    "device_asleep",
    "inject_denied",
    "inject_failed",
    "game_exited",
    "disconnected",
    "invalid_response",
    "template_missing",
    "frame_clock_unavailable",
    "launch_failed",
    "move_back_failed",
    "game_not_on_display",
    "game_stuck_off_display",
    "login_network_error",
    "app_clone_picker",
    "app_background_frozen",
    "game_updating",
    "display_exists",
    "no_display",
)

/**
 * 识别荣耀设备。独立前部分机型 manufacturer 仍为 HUAWEI、brand 为 HONOR；
 * 华为自身设备两者均为 HUAWEI，不会误判。
 */
internal fun isHonorDevice(
    brand: String? = Build.BRAND,
    manufacturer: String? = Build.MANUFACTURER,
): Boolean = brand?.trim().equals("HONOR", ignoreCase = true) ||
    manufacturer?.trim().equals("HONOR", ignoreCase = true)

/**
 * 决定本轮结束后是否弹出荣耀「智能分辨率」确认弹窗。
 * 非荣耀设备或用户已明确确认关闭后始终返回 false。
 */
internal fun shouldPromptHonorSmartResolution(
    honorDevice: Boolean,
    alreadyConfirmed: Boolean,
    result: String,
    waitingForGameDurationMs: Long? = null,
    gameReadyReached: Boolean = false,
    manualLoginSeen: Boolean = false,
    inCloudQueue: Boolean = false,
): Boolean {
    if (!honorDevice || alreadyConfirmed) return false
    if (result == "success") return false
    if (result == "stopped") {
        if (gameReadyReached || manualLoginSeen || inCloudQueue) return false
        return (waitingForGameDurationMs ?: 0L) >= HONOR_SMART_RESOLUTION_STOP_WAIT_MS
    }
    return result !in HONOR_SMART_RESOLUTION_UNRELATED_ERRORS
}
