package top.m7a

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class HonorSmartResolutionTest {
    @Test
    fun detectsHonorDevicesWithoutMatchingHuaweiOrOtherVendors() {
        assertTrue(isHonorDevice(brand = "HONOR", manufacturer = "HONOR"))
        assertTrue(isHonorDevice(brand = " Honor ", manufacturer = "HUAWEI"))
        assertTrue(isHonorDevice(brand = "unknown", manufacturer = "honor"))

        assertFalse(isHonorDevice(brand = "HUAWEI", manufacturer = "HUAWEI"))
        assertFalse(isHonorDevice(brand = "Redmi", manufacturer = "Xiaomi"))
        assertFalse(isHonorDevice(brand = null, manufacturer = null))
    }

    @Test
    fun neverPromptsOnNonHonorDevicesOrAfterExplicitConfirmation() {
        val codes = listOf("game_start_timeout", "task_failed", "virtual_display_black", "runtime_error", "stopped")
        for (code in codes) {
            assertFalse(
                code,
                shouldPromptHonorSmartResolution(
                    honorDevice = false,
                    alreadyConfirmed = false,
                    result = code,
                    waitingForGameDurationMs = HONOR_SMART_RESOLUTION_STOP_WAIT_MS * 4,
                ),
            )
            assertFalse(
                code,
                shouldPromptHonorSmartResolution(
                    honorDevice = true,
                    alreadyConfirmed = true,
                    result = code,
                    waitingForGameDurationMs = HONOR_SMART_RESOLUTION_STOP_WAIT_MS * 4,
                ),
            )
        }
    }

    @Test
    fun promptsOnScreenAndRecognitionFailuresUntilConfirmed() {
        val triggerCodes = listOf(
            "game_start_timeout",
            "task_failed",
            "cloud_app_start_timeout",
            "cloud_time_unreadable",
            "cloud_app_input_unconfirmed",
            "display_failed",
            "frame_timeout",
            "virtual_display_black",
            "runtime_error",
            "unknown_future_error",
        )
        for (code in triggerCodes) {
            assertTrue(
                code,
                shouldPromptHonorSmartResolution(
                    honorDevice = true,
                    alreadyConfirmed = false,
                    result = code,
                ),
            )
        }
    }

    @Test
    fun skipsSuccessAndClearlyUnrelatedFailures() {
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
            "inject_denied",
            "game_exited",
            "disconnected",
            "template_missing",
            "game_stuck_off_display",
            "login_network_error",
            "app_clone_picker",
            "app_background_frozen",
            "game_updating",
        )
        for (code in skipCodes) {
            assertFalse(
                code,
                shouldPromptHonorSmartResolution(
                    honorDevice = true,
                    alreadyConfirmed = false,
                    result = code,
                ),
            )
        }
    }

    @Test
    fun promptsWhenStoppedAfterStallingInWaitingForGame() {
        assertTrue(
            shouldPromptHonorSmartResolution(
                honorDevice = true,
                alreadyConfirmed = false,
                result = "stopped",
                waitingForGameDurationMs = HONOR_SMART_RESOLUTION_STOP_WAIT_MS,
                gameReadyReached = false,
                manualLoginSeen = false,
                inCloudQueue = false,
            ),
        )
        // 刚点开始就手动取消，不误弹。
        assertFalse(
            shouldPromptHonorSmartResolution(
                honorDevice = true,
                alreadyConfirmed = false,
                result = "stopped",
                waitingForGameDurationMs = HONOR_SMART_RESOLUTION_STOP_WAIT_MS - 1,
            ),
        )
        assertFalse(
            shouldPromptHonorSmartResolution(
                honorDevice = true,
                alreadyConfirmed = false,
                result = "stopped",
                waitingForGameDurationMs = null,
            ),
        )
        // 已进入游戏、需要手动登录或正在云游戏排队时手动停止，不误弹。
        assertFalse(
            shouldPromptHonorSmartResolution(
                honorDevice = true,
                alreadyConfirmed = false,
                result = "stopped",
                waitingForGameDurationMs = HONOR_SMART_RESOLUTION_STOP_WAIT_MS * 3,
                gameReadyReached = true,
            ),
        )
        assertFalse(
            shouldPromptHonorSmartResolution(
                honorDevice = true,
                alreadyConfirmed = false,
                result = "stopped",
                waitingForGameDurationMs = HONOR_SMART_RESOLUTION_STOP_WAIT_MS * 3,
                manualLoginSeen = true,
            ),
        )
        assertFalse(
            shouldPromptHonorSmartResolution(
                honorDevice = true,
                alreadyConfirmed = false,
                result = "stopped",
                waitingForGameDurationMs = HONOR_SMART_RESOLUTION_STOP_WAIT_MS * 3,
                inCloudQueue = true,
            ),
        )
    }
}
