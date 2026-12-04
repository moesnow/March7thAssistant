package top.m7a.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.m7a.GameClient
import top.m7a.R

class ErrorInfoTest {
    @Test
    fun android17AdviceIsLimitedToShizukuConnectionFailures() {
        for (code in listOf("service_start", "permission_unavailable", "shizuku_unsupported")) {
            assertEquals(R.string.shizuku_android17_advice, errorInfo(code, shizukuAndroid17Warning = true)!!.additionalAdvice)
            assertNull(errorInfo(code, shizukuAndroid17Warning = false)!!.additionalAdvice)
        }
        assertNull(errorInfo("root_unavailable", shizukuAndroid17Warning = true)!!.additionalAdvice)
    }

    @Test
    fun cloudErrorsPointToSettingsOrTheLog() {
        for (code in listOf("cloud_time_exhausted", "cloud_paid_time_disabled", "cloud_queue_timeout", "cloud_mobile_data_disabled")) {
            assertEquals(code, ErrorFix.SETTINGS, errorInfo(code)!!.fix)
        }
        val floatingBall = checkNotNull(errorInfo("cloud_floating_ball"))
        assertEquals(R.string.error_cloud_floating_ball_title, floatingBall.title)
        assertEquals(R.string.error_cloud_floating_ball_advice, floatingBall.advice)
        assertEquals(ErrorFix.NONE, floatingBall.fix)
        for (code in listOf("cloud_app_start_timeout", "cloud_time_unreadable", "cloud_app_input_unconfirmed")) {
            val info = errorInfo(code)!!
            assertEquals(code, R.string.error_cloud_start_title, info.title)
            assertEquals(code, ErrorFix.LOGS, info.fix)
        }
    }

    @Test
    fun missingGameAdviceFollowsTheSelectedClient() {
        assertEquals(R.string.error_game_advice, errorInfo("game_not_installed")!!.advice)
        assertEquals(R.string.error_game_cloud_advice, errorInfo("game_not_installed", client = GameClient.CLOUD)!!.advice)
        assertEquals(ErrorFix.SETTINGS, errorInfo("game_not_installed")!!.fix)
        assertEquals(ErrorFix.SWITCH_CLIENT, errorInfo("game_client_other")!!.fix)
    }

    @Test
    fun displayFailuresExplainWhichStageFailedAndOpenTheLog() {
        for ((code, title, advice) in listOf(
            Triple("display_failed", R.string.error_display_failed_title, R.string.error_display_failed_advice),
            Triple("frame_timeout", R.string.error_frame_timeout_title, R.string.error_frame_timeout_advice),
            Triple("virtual_display_black", R.string.error_virtual_display_black_title, R.string.error_virtual_display_black_advice),
        )) {
            val info = checkNotNull(errorInfo(code, "HONOR", "HUAWEI"))
            assertEquals(title, info.title)
            assertEquals(advice, info.advice)
            assertEquals(ErrorFix.LOGS, info.fix)
            assertNull(info.additionalAdvice)
        }
    }

    @Test
    fun honorStartupTimeoutAddsSmartResolutionAdviceAndKeepsExistingAdvice() {
        val cases = listOf(" Honor " to "HUAWEI", "unknown" to "HONOR")
        for ((brand, manufacturer) in cases) {
            val info = checkNotNull(errorInfo("game_start_timeout", brand, manufacturer))
            assertEquals(R.string.error_game_start_timeout_title, info.title)
            assertEquals(R.string.error_game_start_timeout_advice, info.advice)
            assertEquals(ErrorFix.LOGS, info.fix)
            assertEquals(R.string.error_honor_smart_resolution_advice, info.additionalAdvice)
        }
    }

    @Test
    fun nonHonorAndUnknownDevicesKeepTheRegularStartupAdvice() {
        val cases = listOf("Redmi" to "Xiaomi", "HUAWEI" to "HUAWEI", null to null)
        for ((brand, manufacturer) in cases) {
            val info = checkNotNull(errorInfo("game_start_timeout", brand, manufacturer))
            assertEquals(R.string.error_game_start_timeout_advice, info.advice)
            assertNull(info.additionalAdvice)
        }
    }

    @Test
    fun gameExitedShowsGuidanceAndAppearsInCommonErrors() {
        val info = checkNotNull(errorInfo("game_exited"))
        assertEquals(R.string.error_game_exited_title, info.title)
        assertEquals(R.string.error_game_exited_advice, info.advice)
        assertEquals(ErrorFix.LOGS, info.fix)
        assertNull(info.additionalAdvice)
        assertTrue("game_exited" in commonErrors)
        assertEquals(commonErrors.size, commonErrors.map { checkNotNull(errorInfo(it)).title }.distinct().size)
    }

    @Test
    fun disconnectedErrorPointsToAppSettingsAndAppearsInCommonErrors() {
        val info = checkNotNull(errorInfo("disconnected"))
        assertEquals(R.string.error_disconnected_title, info.title)
        assertEquals(R.string.error_disconnected_advice, info.advice)
        assertEquals(ErrorFix.APP_SETTINGS, info.fix)
        assertNull(info.additionalAdvice)
        assertTrue("disconnected" in commonErrors)
    }

    @Test
    fun knownDifferentErrorsDoNotShowSmartResolutionAdviceOnHonor() {
        val codes = listOf(
            "manual_action_required", "game_exited", "disconnected", "timeout",
            "template_missing", "frame_clock_unavailable", "cleanup_pending", "task_failed",
        )
        for (code in codes) {
            val info = checkNotNull(errorInfo(code, "HONOR", "HONOR"))
            assertNull(code, info.additionalAdvice)
        }
    }
}
