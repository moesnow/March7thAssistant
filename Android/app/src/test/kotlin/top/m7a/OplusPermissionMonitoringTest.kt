package top.m7a

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class OplusPermissionMonitoringTest {
    @Test
    fun detectsOplusAndXiaomiDevicesWithoutFalsePositives() {
        assertTrue(isOplusDevice(brand = "OPPO", manufacturer = "OPPO"))
        assertTrue(isOplusDevice(brand = "OnePlus", manufacturer = "OnePlus"))
        assertTrue(isOplusDevice(brand = " realme ", manufacturer = "OPPO"))
        assertTrue(isOplusDevice(brand = "unknown", manufacturer = "oneplus"))

        assertFalse(isOplusDevice(brand = "HONOR", manufacturer = "HONOR"))
        assertFalse(isOplusDevice(brand = "Redmi", manufacturer = "Xiaomi"))
        assertFalse(isOplusDevice(brand = "vivo", manufacturer = "vivo"))
        assertFalse(isOplusDevice(brand = null, manufacturer = null))

        assertTrue(isXiaomiDevice(brand = "Xiaomi", manufacturer = "Xiaomi"))
        assertTrue(isXiaomiDevice(brand = " Redmi ", manufacturer = "Xiaomi"))
        assertTrue(isXiaomiDevice(brand = "POCO", manufacturer = "Xiaomi"))
        assertFalse(isXiaomiDevice(brand = "OnePlus", manufacturer = "OnePlus"))
        assertFalse(isXiaomiDevice(brand = null, manufacturer = null))
    }

    @Test
    fun neverPromptsOnNonOplusDevicesRootOrAfterConfirmation() {
        val codes = listOf("touch_unresponsive", "inject_denied", "game_start_timeout", "task_failed", "stopped")
        for (code in codes) {
            assertFalse(
                "non-oplus $code",
                shouldPromptOplusPermissionMonitoring(
                    oplusDevice = false,
                    privilege = Privilege.SHIZUKU,
                    alreadyConfirmed = false,
                    result = code,
                    startupInputUnresponsive = true,
                    waitingForGameDurationMs = OPLUS_PERMISSION_MONITORING_STOP_WAIT_MS * 4,
                ),
            )
            assertFalse(
                "root $code",
                shouldPromptOplusPermissionMonitoring(
                    oplusDevice = true,
                    privilege = Privilege.ROOT,
                    alreadyConfirmed = false,
                    result = code,
                    startupInputUnresponsive = true,
                    waitingForGameDurationMs = OPLUS_PERMISSION_MONITORING_STOP_WAIT_MS * 4,
                ),
            )
            assertFalse(
                "confirmed $code",
                shouldPromptOplusPermissionMonitoring(
                    oplusDevice = true,
                    privilege = Privilege.SHIZUKU,
                    alreadyConfirmed = true,
                    result = code,
                    startupInputUnresponsive = true,
                    waitingForGameDurationMs = OPLUS_PERMISSION_MONITORING_STOP_WAIT_MS * 4,
                ),
            )
        }
    }

    @Test
    fun promptsOnTouchAndStartupFailuresUntilConfirmed() {
        val triggerCodes = listOf(
            "touch_unresponsive",
            "inject_denied",
            "inject_failed",
            "game_start_timeout",
            "cloud_app_input_unconfirmed",
            "cloud_app_start_timeout",
            "task_failed",
        )
        for (code in triggerCodes) {
            assertTrue(
                code,
                shouldPromptOplusPermissionMonitoring(
                    oplusDevice = true,
                    privilege = Privilege.SHIZUKU,
                    alreadyConfirmed = false,
                    result = code,
                ),
            )
        }
    }

    @Test
    fun skipsSuccessAndUnrelatedFailures() {
        val skipCodes = listOf(
            "success",
            "service_busy",
            "cleanup_pending",
            "service_start",
            "permission_unavailable",
            "shizuku_unsupported",
            "root_unavailable",
            "foreground_start",
            "interrupted",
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
            "game_exited",
            "disconnected",
            "display_failed",
            "frame_timeout",
            "virtual_display_black",
            "runtime_error",
        )
        for (code in skipCodes) {
            assertFalse(
                code,
                shouldPromptOplusPermissionMonitoring(
                    oplusDevice = true,
                    privilege = Privilege.SHIZUKU,
                    alreadyConfirmed = false,
                    result = code,
                ),
            )
        }
    }

    @Test
    fun promptsWhenStoppedAfterUnresponsiveTapsOrStallingInWaitingForGame() {
        // 已收到标题连续点按无响应信号时，即使未满 30 秒手动停止也提示。
        assertTrue(
            shouldPromptOplusPermissionMonitoring(
                oplusDevice = true,
                privilege = Privilege.SHIZUKU,
                alreadyConfirmed = false,
                result = "stopped",
                startupInputUnresponsive = true,
                waitingForGameDurationMs = 10_000L,
            ),
        )
        // 在等待游戏就绪阶段停留满 30 秒后手动停止也会提示。
        assertTrue(
            shouldPromptOplusPermissionMonitoring(
                oplusDevice = true,
                privilege = Privilege.SHIZUKU,
                alreadyConfirmed = false,
                result = "stopped",
                waitingForGameDurationMs = OPLUS_PERMISSION_MONITORING_STOP_WAIT_MS,
            ),
        )
        // 刚点开始就取消，不误弹。
        assertFalse(
            shouldPromptOplusPermissionMonitoring(
                oplusDevice = true,
                privilege = Privilege.SHIZUKU,
                alreadyConfirmed = false,
                result = "stopped",
                waitingForGameDurationMs = OPLUS_PERMISSION_MONITORING_STOP_WAIT_MS - 1,
            ),
        )
        // 已进入游戏、需要手动登录或正在云游戏排队时手动停止，不误弹。
        assertFalse(
            shouldPromptOplusPermissionMonitoring(
                oplusDevice = true,
                privilege = Privilege.SHIZUKU,
                alreadyConfirmed = false,
                result = "stopped",
                startupInputUnresponsive = true,
                waitingForGameDurationMs = OPLUS_PERMISSION_MONITORING_STOP_WAIT_MS * 3,
                gameReadyReached = true,
            ),
        )
        assertFalse(
            shouldPromptOplusPermissionMonitoring(
                oplusDevice = true,
                privilege = Privilege.SHIZUKU,
                alreadyConfirmed = false,
                result = "stopped",
                waitingForGameDurationMs = OPLUS_PERMISSION_MONITORING_STOP_WAIT_MS * 3,
                manualLoginSeen = true,
            ),
        )
        assertFalse(
            shouldPromptOplusPermissionMonitoring(
                oplusDevice = true,
                privilege = Privilege.SHIZUKU,
                alreadyConfirmed = false,
                result = "stopped",
                waitingForGameDurationMs = OPLUS_PERMISSION_MONITORING_STOP_WAIT_MS * 3,
                inCloudQueue = true,
            ),
        )
    }

    @Test
    fun doesNotMisdirectDegradedDisplayFailuresToPermissionMonitoring() {
        assertFalse(
            shouldPromptOplusPermissionMonitoring(
                oplusDevice = true,
                privilege = Privilege.SHIZUKU,
                alreadyConfirmed = false,
                result = "display_scale_abnormal",
            ),
        )
        assertFalse(
            shouldPromptOplusPermissionMonitoring(
                oplusDevice = true,
                privilege = Privilege.SHIZUKU,
                alreadyConfirmed = false,
                result = "game_start_timeout",
                startupDisplayDegraded = true,
            ),
        )
        assertFalse(
            shouldPromptOplusPermissionMonitoring(
                oplusDevice = true,
                privilege = Privilege.SHIZUKU,
                alreadyConfirmed = false,
                result = "stopped",
                startupDisplayDegraded = true,
                waitingForGameDurationMs = OPLUS_PERMISSION_MONITORING_STOP_WAIT_MS * 2,
            ),
        )
        // 如果同时确实发过点击且连续无响应，仍保留权限监控提醒。
        assertTrue(
            shouldPromptOplusPermissionMonitoring(
                oplusDevice = true,
                privilege = Privilege.SHIZUKU,
                alreadyConfirmed = false,
                result = "touch_unresponsive",
                startupInputUnresponsive = true,
                startupDisplayDegraded = true,
            ),
        )
    }
}
