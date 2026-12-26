package top.m7a.ui

import androidx.compose.ui.unit.IntRect
import androidx.compose.ui.unit.IntSize
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.m7a.CloudStage
import top.m7a.GameClient
import top.m7a.GameState
import top.m7a.PermissionState
import top.m7a.R
import top.m7a.RunMode
import top.m7a.ServiceState
import top.m7a.TaskConfig
import top.m7a.TaskId
import top.m7a.TaskPhase
import top.m7a.TaskState
import top.m7a.withUpdatedConfig

class HomeScreenTest {
    @Test
    fun hatsFitAboveTheHairWithoutMovingTheFeetOrCoveringTheUmbrella() {
        // 站姿使用现有的 420 dpi 参考尺寸。打字坐姿、人偶撑伞时各自保留原画幅。
        for ((pose, width, height) in listOf(
            Triple(R.drawable.chibi_full, 220, 343),
            Triple(R.drawable.chibi_typing, 262, 254),
            Triple(R.drawable.evernight_wave, 313, 420),
        )) {
            val hat = checkNotNull(hatPlacement(pose))
            val layout = MascotLayout(IntSize(width, height), artWidth = 388, footX = .5f)
            for (screenHeight in listOf(420, 600)) {
                val rect = layout.rect(IntSize(900, screenHeight))
                assertEquals(screenHeight, rect.bottom)
                assertTrue(rect.top >= width * hat.headroom)
            }
        }
    }

    @Test
    fun mascotKeepsOnlyTheHorizontalDropPositionAcrossDrags() {
        val layout = MascotLayout(IntSize(100, 130), artWidth = 146, footX = .55f)
        val stage = IntSize(360, 160)
        assertEquals(IntRect(232, 30, 332, 160), layout.rect(stage))
        val middle = layout.move(stage.width, null, -104f)
        assertEquals(IntRect(128, 18, 228, 148), layout.rect(stage, middle, rise = 12f))
        assertEquals(IntRect(128, 30, 228, 160), layout.rect(stage, middle))
        val left = layout.move(stage.width, middle, -900f)
        assertEquals(IntRect(0, 30, 100, 160), layout.rect(stage, left))
        val right = layout.move(stage.width, left, 900f)
        assertEquals(IntRect(260, 30, 360, 160), layout.rect(stage, right))
    }

    @Test
    fun seatedMascotLandsOnTheOriginalFloorEvenWhenDraggedDownOrTheTitleWraps() {
        val layout = MascotLayout(IntSize(100, 96), artWidth = 148, footX = .52f)
        val stage = IntSize(360, 160)
        val x = layout.move(stage.width, null, -80f)
        assertEquals(160, layout.rect(stage).bottom)
        assertEquals(160, layout.rect(stage, x, rise = -70f).bottom)
        assertEquals(96, layout.rect(stage, x, rise = 200f).bottom)
        assertEquals(160, layout.rect(stage, x).bottom)
        assertEquals(210, layout.rect(IntSize(360, 210), x).bottom)
    }

    @Test
    fun umbrellaKeepsItsFullSizeAboveTheBannerAndReturnsToTheFloor() {
        val umbrella = MascotLayout(IntSize(120, 160), artWidth = 148, footX = .41f)
        val stage = IntSize(360, 160)
        for (x in listOf(0f, .37f, 1f)) {
            val landed = umbrella.rect(stage, x)
            assertEquals(160, landed.bottom)
            for (rise in listOf(999f, 40f, 17f, 3f, 0f)) {
                val frame = umbrella.rect(stage, x, rise, headroom = 60)
                assertEquals(IntSize(120, 160), frame.size)
                assertEquals(landed.left, frame.left)
                assertEquals(-minOf(40, rise.toInt()), frame.top)
                assertTrue(frame.left >= 0 && frame.right <= stage.width)
            }
        }
    }

    @Test
    fun mascotStaysGroundedWhenTheBannerIsShorterThanTheArt() {
        val layout = MascotLayout(IntSize(120, 160), artWidth = 148, footX = .41f)
        val stage = IntSize(360, 159)
        assertEquals(stage.height, layout.rect(stage, rise = 40f).bottom)
        assertEquals(stage.height - 1, layout.rect(stage, rise = 40f, headroom = 2).bottom)
    }

    @Test
    fun mascotUsesOnlyTheVisibleSpaceAboveAScrolledBanner() {
        val layout = MascotLayout(IntSize(90, 130), artWidth = 146, footX = .55f)
        val stage = IntSize(360, 160)
        for (space in listOf(21, 7, 0)) {
            val raised = layout.rect(stage, rise = 500f, headroom = space)
            assertEquals(-space, raised.top)
            assertEquals(IntSize(90, 130), raised.size)
            assertEquals(160, layout.rect(stage, headroom = space).bottom)
        }
    }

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

    @Test
    fun webModeRowHintShowsOnlyWhenAdbPermissionIsReadyAndIdle() {
        val ready = TaskState(permission = PermissionState.READY)
        assertTrue(shouldShowWebModeRowHint(ready))
        assertTrue(shouldShowWebModeRowHint(ready.copy(phase = TaskPhase.SUCCEEDED)))
        assertTrue(shouldShowWebModeRowHint(ready.copy(phase = TaskPhase.FAILED)))

        for (permission in PermissionState.entries - PermissionState.READY) {
            assertFalse(permission.name, shouldShowWebModeRowHint(ready.copy(permission = permission)))
        }
        assertFalse(shouldShowWebModeRowHint(ready.copy(phase = TaskPhase.RUNNING)))
        assertFalse(shouldShowWebModeRowHint(ready.copy(service = ServiceState.RECOVERING)))
        assertFalse(shouldShowWebModeRowHint(ready.copy(config = TaskConfig(runMode = RunMode.WEBVIEW_CLOUD))))
    }
}
