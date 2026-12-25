package top.m7a.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.m7a.GameClient
import top.m7a.GameExitDetails
import top.m7a.HandOff
import top.m7a.Privilege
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
    fun disconnectAfterShizukuStoppedPointsToTheGuide() {
        val stopped = checkNotNull(errorInfo("disconnected", shizukuStopped = true))
        assertEquals(R.string.error_shizuku_stopped_title, stopped.title)
        assertEquals(R.string.error_shizuku_stopped_advice, stopped.advice)
        assertEquals(ErrorFix.GUIDE, stopped.fix)
        assertNull(stopped.additionalAdvice)
        assertEquals(
            R.string.shizuku_android17_advice,
            errorInfo("disconnected", shizukuStopped = true, shizukuAndroid17Warning = true)!!.additionalAdvice,
        )

        // Android 17 上的旧版 Shizuku 停了：重试也一样，直接说换装。
        val android17 = checkNotNull(errorInfo("disconnected", shizukuStopped = true, shizukuStopRisk = true))
        assertEquals(R.string.error_shizuku_android17_stopped_title, android17.title)
        assertEquals(R.string.error_shizuku_android17_stopped_advice, android17.advice)
        assertEquals(ErrorFix.GUIDE, android17.fix)

        // Shizuku 还在、只是连接断了的，仍按原来的断开说明。
        for (info in listOf(errorInfo("disconnected", shizukuStopRisk = true), errorInfo("disconnected"))) {
            assertEquals(R.string.error_disconnected_title, info!!.title)
            assertEquals(ErrorFix.APP_SETTINGS, info.fix)
        }
        // 只细分断开这一种错误。
        assertEquals(R.string.error_game_exited_title, errorInfo("game_exited", shizukuStopped = true)!!.title)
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

    @Test
    fun oplusShizukuStartupAndTouchFailuresIncludePermissionMonitoringAdvice() {
        for ((brand, manufacturer) in listOf("OnePlus" to "OnePlus", "OPPO" to "OPPO", "realme" to "OPPO")) {
            val touch = checkNotNull(errorInfo("touch_unresponsive", brand, manufacturer, privilege = Privilege.SHIZUKU))
            assertEquals(R.string.error_touch_unresponsive_title, touch.title)
            assertEquals(R.string.error_touch_unresponsive_advice, touch.advice)
            assertEquals(ErrorFix.DEVELOPER_SETTINGS, touch.fix)
            assertEquals(R.string.error_oplus_permission_monitoring_advice, touch.additionalAdvice)

            val timeout = checkNotNull(errorInfo("game_start_timeout", brand, manufacturer, privilege = Privilege.SHIZUKU))
            assertEquals(R.string.error_oplus_game_start_timeout_advice, timeout.additionalAdvice)

            val cloudInput = checkNotNull(errorInfo("cloud_app_input_unconfirmed", brand, manufacturer, privilege = Privilege.SHIZUKU))
            assertEquals(R.string.error_oplus_permission_monitoring_advice, cloudInput.additionalAdvice)

            val cloudStart = checkNotNull(errorInfo("cloud_app_start_timeout", brand, manufacturer, privilege = Privilege.SHIZUKU))
            assertEquals(R.string.error_oplus_permission_monitoring_advice, cloudStart.additionalAdvice)

            val cloudTime = checkNotNull(errorInfo("cloud_time_unreadable", brand, manufacturer, privilege = Privilege.SHIZUKU))
            assertNull(cloudTime.additionalAdvice)

            val inject = checkNotNull(errorInfo("inject_denied", brand, manufacturer, privilege = Privilege.SHIZUKU))
            assertEquals(ErrorFix.DEVELOPER_SETTINGS, inject.fix)
        }

        // Root 模式不给 Oplus 权限监控附加建议，但保留画面缩放/游戏助手排查建议。
        val rootTimeout = checkNotNull(errorInfo("game_start_timeout", "OnePlus", "OnePlus", privilege = Privilege.ROOT))
        assertEquals(R.string.error_oplus_display_scale_advice, rootTimeout.additionalAdvice)
        val rootTouch = checkNotNull(errorInfo("touch_unresponsive", "OnePlus", "OnePlus", privilege = Privilege.ROOT))
        assertEquals(ErrorFix.GUIDE, rootTouch.fix)
        assertEquals(R.string.error_touch_unresponsive_brands_advice, rootTouch.additionalAdvice)
    }

    @Test
    fun displayScaleAbnormalPointsToDisplaySettingsAndAdaptsByBrand() {
        assertTrue("display_scale_abnormal" in commonErrors)
        assertEquals(commonErrors.size, commonErrors.map { checkNotNull(errorInfo(it)).title }.distinct().size)

        val oplus = checkNotNull(errorInfo("display_scale_abnormal", "realme", "realme", privilege = Privilege.SHIZUKU))
        assertEquals(R.string.error_display_scale_abnormal_title, oplus.title)
        assertEquals(R.string.error_display_scale_abnormal_advice, oplus.advice)
        assertEquals(ErrorFix.DISPLAY_SETTINGS, oplus.fix)
        assertEquals(R.string.error_oplus_display_scale_advice, oplus.additionalAdvice)

        val honor = checkNotNull(errorInfo("display_scale_abnormal", "HONOR", "HONOR"))
        assertEquals(ErrorFix.DISPLAY_SETTINGS, honor.fix)
        assertEquals(R.string.error_honor_smart_resolution_advice, honor.additionalAdvice)

        val other = checkNotNull(errorInfo("display_scale_abnormal", "Redmi", "Xiaomi"))
        assertEquals(ErrorFix.DISPLAY_SETTINGS, other.fix)
        assertNull(other.additionalAdvice)
    }

    @Test
    fun touchUnresponsiveAdaptsByBrandAndAppearsInCommonErrors() {
        assertTrue("touch_unresponsive" in commonErrors)
        assertEquals(commonErrors.size, commonErrors.map { checkNotNull(errorInfo(it)).title }.distinct().size)

        val xiaomi = checkNotNull(errorInfo("touch_unresponsive", "Redmi", "Xiaomi", privilege = Privilege.SHIZUKU))
        assertEquals(ErrorFix.DEVELOPER_SETTINGS, xiaomi.fix)
        assertEquals(R.string.error_miui_security_settings_advice, xiaomi.additionalAdvice)

        val honor = checkNotNull(errorInfo("touch_unresponsive", "HONOR", "HONOR", privilege = Privilege.SHIZUKU))
        assertEquals(ErrorFix.GUIDE, honor.fix)
        assertEquals(R.string.error_honor_smart_resolution_advice, honor.additionalAdvice)

        val other = checkNotNull(errorInfo("touch_unresponsive", "vivo", "vivo", privilege = Privilege.SHIZUKU))
        assertEquals(ErrorFix.GUIDE, other.fix)
        assertEquals(R.string.error_touch_unresponsive_brands_advice, other.additionalAdvice)
    }

    @Test
    fun gameExitedAdaptsGuidanceByDiagnosisAndVivoDevice() {
        val vivoDefault = checkNotNull(errorInfo("game_exited", "iQOO", "vivo"))
        assertEquals(R.string.error_game_exited_advice, vivoDefault.advice)
        assertEquals(R.string.error_vivo_background_power_advice, vivoDefault.additionalAdvice)

        val oomOnVivo = checkNotNull(
            errorInfo("game_exited", "iQOO", "vivo", gameExitDetails = GameExitDetails(category = "system_kill", reason = 3)),
        )
        assertEquals(R.string.error_game_exited_low_memory_advice, oomOnVivo.advice)
        assertNull(oomOnVivo.additionalAdvice)

        val primaryPull = checkNotNull(
            errorInfo("game_exited", "vivo", "vivo", gameExitDetails = GameExitDetails(exitContext = "after_move_back", pulledToPrimary = true)),
        )
        assertEquals(R.string.error_game_exited_primary_pull_advice, primaryPull.advice)
        assertNull(primaryPull.additionalAdvice)

        val miuiKill = checkNotNull(
            errorInfo(
                "game_exited",
                "Redmi",
                "Xiaomi",
                gameExitDetails = GameExitDetails(category = "system_force_stop", callerHint = "miui_memory_service"),
            ),
        )
        assertEquals(R.string.error_game_exited_system_force_stop_advice, miuiKill.advice)
        assertNull(miuiKill.additionalAdvice)
    }

    @Test
    fun startupRecoveryErrorsExposeClearTitlesAndActions() {
        val stuck = checkNotNull(errorInfo("game_stuck_off_display"))
        assertEquals(R.string.error_game_stuck_off_display_title, stuck.title)
        assertEquals(R.string.error_game_stuck_off_display_advice, stuck.advice)
        assertEquals(ErrorFix.LOGS, stuck.fix)

        val net = checkNotNull(errorInfo("login_network_error"))
        assertEquals(R.string.error_login_network_title, net.title)
        assertEquals(R.string.error_login_network_advice, net.advice)
        assertEquals(ErrorFix.LOGS, net.fix)

        val clone = checkNotNull(errorInfo("app_clone_picker"))
        assertEquals(R.string.error_app_clone_picker_title, clone.title)
        assertEquals(R.string.error_app_clone_picker_advice, clone.advice)
        assertEquals(ErrorFix.NONE, clone.fix)

        val frozen = checkNotNull(errorInfo("app_background_frozen"))
        assertEquals(R.string.error_app_background_frozen_title, frozen.title)
        assertEquals(R.string.error_app_background_frozen_advice, frozen.advice)
        assertEquals(ErrorFix.APP_SETTINGS, frozen.fix)

        val updating = checkNotNull(errorInfo("game_updating"))
        assertEquals(R.string.error_game_updating_title, updating.title)
        assertEquals(R.string.error_game_updating_advice, updating.advice)
        assertEquals(ErrorFix.NONE, updating.fix)

        val vivoScale = checkNotNull(errorInfo("display_scale_abnormal", "iQOO", "vivo"))
        assertEquals(R.string.error_vivo_display_scale_advice, vivoScale.additionalAdvice)
    }

    @Test
    fun handOffsExplainTheNextStepAsAWarning() {
        val fallback = checkNotNull(errorInfo("unknown")).title
        val titles = HandOff.entries.map { handOff ->
            val info = checkNotNull(errorInfo(handOff.code))
            assertEquals(handOff.name, NoticeLevel.WARNING, info.event.level)
            assertEquals(handOff.name, ErrorFix.NONE, info.fix)
            info.title
        }
        assertEquals(titles.size, (titles + fallback).toSet().size - 1)
    }

    @Test
    fun apkCorruptedErrorPointsToOfficialDownload() {
        val info = checkNotNull(errorInfo("apk_corrupted"))
        assertEquals(R.string.error_apk_corrupted_title, info.title)
        assertEquals(R.string.error_apk_corrupted_advice, info.advice)
        assertEquals(ErrorFix.OFFICIAL_DOWNLOAD, info.fix)
        assertNull(info.additionalAdvice)
    }
}
