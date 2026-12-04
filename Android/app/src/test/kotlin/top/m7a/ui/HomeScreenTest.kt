package top.m7a.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import top.m7a.CloudStage
import top.m7a.GameState
import top.m7a.R
import top.m7a.TaskPhase
import top.m7a.TaskState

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
            listOf(R.string.home_slow_start_notice, R.string.home_slow_start_display_notice, R.string.home_slow_start_oplus_notice),
            slowGameStartNoticeParts(cloud = false, honor = false, oplusShizuku = true),
        )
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
}
