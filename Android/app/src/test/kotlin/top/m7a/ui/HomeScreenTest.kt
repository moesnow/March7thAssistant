package top.m7a.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.m7a.CloudStage
import top.m7a.GameClient
import top.m7a.GameState
import top.m7a.R
import top.m7a.TaskConfig
import top.m7a.TaskId
import top.m7a.TaskPhase
import top.m7a.TaskState
import top.m7a.withUpdatedConfig

class HomeScreenTest {
    @Test
    fun slowStartNoticeAppearsOnlyAfterThreeMinutesInWaitingForGame() {
        val base = TaskState(
            phase = TaskPhase.WAITING_FOR_GAME,
            game = GameState.STARTING,
            waitingForGameSince = 10_000L,
        )

        assertEquals(SLOW_GAME_START_NOTICE_MS, slowGameStartRemainingMs(base, 10_000L))
        assertEquals(1L, slowGameStartRemainingMs(base, 10_000L + SLOW_GAME_START_NOTICE_MS - 1L))
        assertEquals(0L, slowGameStartRemainingMs(base, 10_000L + SLOW_GAME_START_NOTICE_MS))
        assertEquals(0L, slowGameStartRemainingMs(base, 10_000L + SLOW_GAME_START_NOTICE_MS + 60_000L))
    }

    @Test
    fun slowStartNoticeStaysHiddenOutsideWaitingOrDuringLoginAndCloudQueue() {
        val waiting = TaskState(
            phase = TaskPhase.WAITING_FOR_GAME,
            game = GameState.STARTING,
            waitingForGameSince = 10_000L,
        )
        val afterThreeMinutes = 10_000L + SLOW_GAME_START_NOTICE_MS + 5_000L

        assertNull(slowGameStartRemainingMs(waiting.copy(waitingForGameSince = null), afterThreeMinutes))
        assertNull(slowGameStartRemainingMs(waiting.copy(game = GameState.MANUAL_LOGIN), afterThreeMinutes))
        assertNull(slowGameStartRemainingMs(waiting.copy(cloudStage = CloudStage.QUEUE), afterThreeMinutes))
        assertEquals(0L, slowGameStartRemainingMs(waiting.copy(cloudStage = CloudStage.GAME), afterThreeMinutes))

        for (phase in listOf(TaskPhase.IDLE, TaskPhase.PREPARING, TaskPhase.RUNNING, TaskPhase.STOPPED, TaskPhase.FAILED)) {
            assertNull(phase.name, slowGameStartRemainingMs(waiting.copy(phase = phase), afterThreeMinutes))
        }
    }

    @Test
    fun slowStartNoticeIncludesDisplayAdviceForAllDevicesAndHonorLineOnlyOnHonor() {
        assertEquals(
            listOf(R.string.home_slow_start_notice, R.string.home_slow_start_display_notice),
            slowGameStartNoticeParts(cloud = false, honor = false),
        )
        assertEquals(
            listOf(R.string.home_slow_start_cloud_notice, R.string.home_slow_start_display_notice),
            slowGameStartNoticeParts(cloud = true, honor = false),
        )
        assertEquals(
            listOf(R.string.home_slow_start_notice, R.string.home_slow_start_display_notice, R.string.home_slow_start_honor_notice),
            slowGameStartNoticeParts(cloud = false, honor = true),
        )
        assertEquals(
            listOf(R.string.home_slow_start_cloud_notice, R.string.home_slow_start_display_notice, R.string.home_slow_start_honor_notice),
            slowGameStartNoticeParts(cloud = true, honor = true),
        )
        assertEquals(
            listOf(
                R.string.home_slow_start_notice,
                R.string.home_slow_start_display_notice,
                R.string.home_slow_start_oplus_display_notice,
                R.string.home_slow_start_oplus_notice,
            ),
            slowGameStartNoticeParts(cloud = false, honor = false, oplusShizuku = true),
        )
        assertEquals(
            listOf(
                R.string.home_slow_start_notice,
                R.string.home_slow_start_display_notice,
                R.string.home_slow_start_oplus_display_notice,
            ),
            slowGameStartNoticeParts(cloud = false, honor = false, oplusShizuku = false, oplus = true),
        )
    }

    @Test
    fun degradedDisplayAndPreflightNoticesAdaptByBrandAndSystemState() {
        assertEquals(
            listOf(R.string.home_startup_display_degraded_notice, R.string.home_slow_start_oplus_display_notice),
            startupDisplayDegradedNoticeParts(honor = false, oplus = true),
        )
        assertEquals(
            listOf(R.string.home_startup_display_degraded_notice, R.string.home_slow_start_honor_notice),
            startupDisplayDegradedNoticeParts(honor = true, oplus = false),
        )
        assertEquals(
            listOf(R.string.home_startup_display_degraded_notice),
            startupDisplayDegradedNoticeParts(honor = false, oplus = false),
        )
        assertEquals(
            listOf(R.string.home_startup_display_degraded_notice, R.string.home_slow_start_vivo_display_notice),
            startupDisplayDegradedNoticeParts(honor = false, oplus = false, vivo = true),
        )
        assertEquals(emptyList<Int>(), preflightDisplayNoticeParts(powerSaveMode = false, colorCorrectionActive = false))
        assertEquals(
            listOf(R.string.home_preflight_power_save_notice),
            preflightDisplayNoticeParts(powerSaveMode = true, colorCorrectionActive = null),
        )
        assertEquals(
            listOf(R.string.home_preflight_power_save_notice, R.string.home_preflight_color_correction_notice),
            preflightDisplayNoticeParts(powerSaveMode = true, colorCorrectionActive = true),
        )
        assertTrue(shouldShowBatteryOptimizationPreflight(ignoringBatteryOptimizations = false))
        assertFalse(shouldShowBatteryOptimizationPreflight(ignoringBatteryOptimizations = true))
        assertFalse(shouldShowBatteryOptimizationPreflight(ignoringBatteryOptimizations = null))
    }

    @Test
    fun unresponsiveNoticeAddsBrandSpecificHintWhenApplicable() {
        assertEquals(
            listOf(R.string.home_startup_unresponsive_notice, R.string.home_slow_start_oplus_notice),
            startupInputUnresponsiveNoticeParts(honor = false, oplusShizuku = true, miuiShizuku = false),
        )
        assertEquals(
            listOf(R.string.home_startup_unresponsive_notice, R.string.home_startup_unresponsive_miui_notice),
            startupInputUnresponsiveNoticeParts(honor = false, oplusShizuku = false, miuiShizuku = true),
        )
        assertEquals(
            listOf(R.string.home_startup_unresponsive_notice, R.string.home_slow_start_honor_notice),
            startupInputUnresponsiveNoticeParts(honor = true, oplusShizuku = false, miuiShizuku = false),
        )
        assertEquals(
            listOf(R.string.home_startup_unresponsive_notice),
            startupInputUnresponsiveNoticeParts(honor = false, oplusShizuku = false, miuiShizuku = false),
        )
    }

    @Test
    fun clientSwitchAvoidsEmptyStartWhenCrossServerRedeemClearsCodes() {
        val crossRedeem = TaskState(
            task = TaskId.REDEEM,
            config = TaskConfig(gameClient = GameClient.CN, redemptionCodes = listOf("SR8888")),
            installedClients = setOf(GameClient.GLOBAL),
        )
        val crossPlan = checkNotNull(clientSwitchPlan(crossRedeem, today = 1))
        assertEquals(GameClient.GLOBAL, crossPlan.target)
        assertEquals(emptyList<String>(), crossPlan.config.redemptionCodes)
        assertFalse(crossPlan.startImmediately)

        // 同服切换（官服 -> B 服）保留兑换码，可以直接开始。
        val sameServerRedeem = crossRedeem.copy(installedClients = setOf(GameClient.BILIBILI))
        val sameServerPlan = checkNotNull(clientSwitchPlan(sameServerRedeem, today = 1))
        assertEquals(GameClient.BILIBILI, sameServerPlan.target)
        assertEquals(listOf("SR8888"), sameServerPlan.config.redemptionCodes)
        assertTrue(sameServerPlan.startImmediately)

        // 非兑换码任务跨服切换仍可直接开始。
        val routineCross = crossRedeem.copy(task = TaskId.ROUTINE)
        val routinePlan = checkNotNull(clientSwitchPlan(routineCross, today = 1))
        assertEquals(GameClient.GLOBAL, routinePlan.target)
        assertEquals(emptyList<String>(), routinePlan.config.redemptionCodes)
        assertTrue(routinePlan.startImmediately)

        assertNull(clientSwitchPlan(crossRedeem.copy(installedClients = setOf(GameClient.CN)), today = 1))
    }

    @Test
    fun updatingToAnInstalledClientClearsStaleMissingClientError() {
        val otherError = TaskState(
            phase = TaskPhase.FAILED,
            errorCode = "game_client_other",
            config = TaskConfig(gameClient = GameClient.CN),
            installedClients = setOf(GameClient.GLOBAL),
        )
        val switched = otherError.withUpdatedConfig(otherError.config.copy(gameClient = GameClient.GLOBAL))
        assertEquals(TaskPhase.IDLE, switched.phase)
        assertNull(switched.errorCode)

        // 切到仍未安装的客户端，或其他类型错误，不误清错误状态。
        val stillMissing = otherError.withUpdatedConfig(otherError.config.copy(gameClient = GameClient.BILIBILI))
        assertEquals(TaskPhase.FAILED, stillMissing.phase)
        assertEquals("game_client_other", stillMissing.errorCode)

        val unrelated = otherError.copy(errorCode = "task_failed")
        val afterUnrelated = unrelated.withUpdatedConfig(unrelated.config.copy(gameClient = GameClient.GLOBAL))
        assertEquals(TaskPhase.FAILED, afterUnrelated.phase)
        assertEquals("task_failed", afterUnrelated.errorCode)
    }
}
