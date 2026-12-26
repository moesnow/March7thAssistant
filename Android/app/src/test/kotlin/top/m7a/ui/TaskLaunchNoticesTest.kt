package top.m7a.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.m7a.CloudStage
import top.m7a.GameState
import top.m7a.PermissionState
import top.m7a.Privilege
import top.m7a.R
import top.m7a.RootAccess
import top.m7a.ServiceState
import top.m7a.TaskConfig
import top.m7a.TaskPhase
import top.m7a.TaskState
import top.m7a.shizukuPermissionState
import java.io.File
import java.io.IOException

class TaskLaunchNoticesTest {
    @Test fun permissionGuidanceIsSeparateFromFailureToStart() {
        val state = TaskState(privilege = Privilege.SHIZUKU)
        for ((installed, running) in listOf(false to false, true to false, true to true)) {
            val permission = shizukuPermissionState(
                hasProvider = { installed }, pingBinder = { running }, isAuthorized = { false },
            )
            assertEquals(NoticeLevel.WARNING, state.copy(permission = permission).permissionLevel)
        }
        assertEquals(NoticeLevel.SUCCESS, state.copy(permission = PermissionState.READY).permissionLevel)
        for (code in listOf("permission_unavailable", "inject_denied", "foreground_start", "root_unavailable")) {
            assertEquals(code, NoticeLevel.ERROR, errorInfo(code)?.event?.level)
        }
    }

    @Test fun rootProbeFailureIsSeparateFromWaitingForAuthorization() {
        val root = RootAccess(File("launcher"), startProcess = { throw IOException("su") }, warn = {})
        val state = TaskState(privilege = Privilege.ROOT, permission = root.permission)
        assertEquals(NoticeLevel.INFO, state.permissionLevel)
        assertEquals(NoticeLevel.INFO, state.copy(permission = PermissionState.CHECKING).permissionLevel)
        root.probe()
        assertEquals(PermissionState.NOT_INSTALLED, root.permission)
        assertEquals(NoticeLevel.ERROR, state.copy(permission = root.permission).permissionLevel)
        assertEquals(R.string.guide_root_missing, rootPermissionHint(state.privilege, root.permission))
        assertEquals(NoticeLevel.ERROR, state.copy(permission = PermissionState.NOT_AUTHORIZED).permissionLevel)
        assertEquals(R.string.guide_root_denied, rootPermissionHint(state.privilege, PermissionState.NOT_AUTHORIZED))
        assertEquals(NoticeLevel.SUCCESS, state.copy(permission = PermissionState.READY).permissionLevel)
    }

    @Test fun normalConnectionAndDisplayTransitionsAreNotRecovery() {
        assertEquals(NoticeLevel.INFO, ServiceState.STARTING.noticeLevel)
        assertEquals(NoticeLevel.SUCCESS, ServiceState.CONNECTED.noticeLevel)
        assertEquals(NoticeLevel.WARNING, ServiceState.RECOVERING.noticeLevel)
        assertEquals(NoticeLevel.INFO, ServiceState.CLEANING.noticeLevel)
        for (state in listOf(GameState.STARTING, GameState.FLASHING, GameState.RETURNING)) {
            val waiting = TaskState(phase = TaskPhase.WAITING_FOR_GAME, game = state)
            assertEquals(NoticeLevel.INFO, waiting.gameNoticeLevel)
            assertNull(waiting.startupWarning)
        }
        assertEquals(NoticeLevel.SUCCESS, TaskState(game = GameState.READY).gameNoticeLevel)
        assertEquals(NoticeLevel.ERROR, errorInfo("disconnected")?.event?.level)
    }

    @Test fun retryAndDegradedStartupWarningsYieldToLoginAndClearOnExit() {
        val waiting = TaskState(phase = TaskPhase.WAITING_FOR_GAME, game = GameState.STARTING)
        val retrying = waiting.copy(startupInputUnresponsive = true)
        assertEquals(NoticeEvent.RETRYING, retrying.startupWarning)
        assertEquals(NoticeLevel.WARNING, retrying.gameNoticeLevel)
        val degraded = retrying.copy(startupDisplayDegraded = true)
        assertEquals(NoticeEvent.DEGRADED, degraded.startupWarning)
        assertEquals(NoticeLevel.WARNING, degraded.gameNoticeLevel)
        val login = degraded.copy(game = GameState.MANUAL_LOGIN)
        assertNull(login.startupWarning)
        assertEquals(NoticeLevel.ERROR, login.gameNoticeLevel)
        assertEquals(NoticeLevel.ERROR, login.copy(phase = TaskPhase.FAILED, errorCode = "manual_action_required").gameNoticeLevel)
        assertNull(degraded.copy(phase = TaskPhase.CLEANING).startupWarning)
        assertNull(retrying.copy(phase = TaskPhase.RUNNING).startupWarning)
    }

    @Test fun stayingLitIsOnlyAFallbackAfterTheDeviceReportsAnUnmetRequest() {
        val pending = TaskState(phase = TaskPhase.RUNNING, config = TaskConfig(panelOff = true))
        assertFalse(pending.panelFallback)
        val fallback = pending.copy(panelStateReported = true, panelOff = false)
        assertTrue(fallback.panelFallback)
        assertEquals(listOf(R.string.status_panel_fallback_detail), fallback.degradedNotices())
        assertTrue(fallback.degradedNotices(includePanel = false).isEmpty())
        assertFalse(fallback.copy(panelOff = true).panelFallback)
        assertFalse(fallback.copy(config = TaskConfig(panelOff = false)).panelFallback)
        assertFalse(fallback.copy(phase = TaskPhase.CLEANING).panelFallback)
        assertFalse(fallback.copy(phase = TaskPhase.STOPPING).panelFallback)
    }

    @Test fun queueTimeoutAndExhaustedRetriesAreFailuresEvenWhenManualRetryIsPossible() {
        val queue = TaskState(phase = TaskPhase.WAITING_FOR_GAME, game = GameState.STARTING, cloudStage = CloudStage.QUEUE)
        assertEquals(NoticeLevel.INFO, queue.gameNoticeLevel)
        assertEquals(NoticeEvent.FAILED, errorInfo("cloud_queue_timeout")?.event)
        for (code in listOf("login_network_error", "touch_unresponsive", "move_back_failed")) {
            val event = errorInfo(code)?.event
            assertEquals(code, NoticeEvent.RETRIES_EXHAUSTED, event)
            assertEquals(code, NoticeLevel.ERROR, event?.level)
        }
    }

    @Test fun idleHomeOnlyShowsReadyWhenTheSelectedTaskCanStart() {
        val state = TaskState(permission = PermissionState.READY)
        assertEquals(R.string.home_no_steps, state.launchHint(idle = true))
        assertEquals(R.string.home_missing_client, state.launchHint(idle = false))
        assertNull(state.copy(installedClients = setOf(state.config.gameClient)).launchHint(idle = false))
        assertNull(state.copy(permission = PermissionState.NOT_AUTHORIZED).launchHint(idle = true))
        for (phase in TaskPhase.entries.filterNot { it == TaskPhase.IDLE }) {
            assertNull(state.copy(phase = phase).launchHint(idle = true))
        }
    }

    @Test fun manualActionUsesOnlyTheRecognizedReasonAndSurvivesCleanup() {
        val code = "manual_action_required"
        val unknown = GameState.FLASHING.withManualAction(code)
        assertEquals(GameState.MANUAL_ACTION, unknown)
        val login = unknown.withManualAction("manual_login")
        val exit = unknown.withManualAction("manual_exit_dialog")
        assertEquals(GameState.MANUAL_LOGIN, login)
        assertEquals(GameState.EXIT_DIALOG, exit)
        for (game in listOf(unknown, login, exit)) {
            val state = TaskState(phase = TaskPhase.WAITING_FOR_GAME, game = game)
            assertEquals(NoticeLevel.ERROR, state.gameNoticeLevel)
            assertEquals(game, game.withManualAction(code))
            assertEquals(state.gameProgressDetail, state.copy(phase = TaskPhase.RUNNING).gameProgressDetail)
            assertNull(state.startupWarning)
            assertFalse(state.copy(phase = TaskPhase.CLEANING).showGameNotice)
        }
        assertEquals(R.string.error_login_title, errorInfo(code, game = login)?.title)
        assertEquals(R.string.error_exit_dialog_title, errorInfo(code, game = exit)?.title)
        assertEquals(R.string.error_manual_action_title, errorInfo(code)?.title)
        val waiting = TaskState(phase = TaskPhase.WAITING_FOR_GAME)
        assertEquals(R.string.error_exit_dialog_advice, waiting.copy(game = exit).gameNoticeText)
        assertEquals(R.string.error_manual_action_advice, waiting.copy(game = unknown).gameNoticeText)
        assertEquals(R.string.home_manual_login_notice, waiting.copy(game = login).gameNoticeText)
    }

    @Test fun stoppingAndCleaningReplaceGameInstructionsEvenBeforeTheDisplayIsReleased() {
        val running = TaskState(phase = TaskPhase.RUNNING, displayId = 7, gameDisplayId = 0)
        assertEquals(R.string.game_flashing_detail, whereCaption(running.copy(game = GameState.FLASHING)))
        assertEquals(R.string.home_returning_detail, whereCaption(running.copy(game = GameState.RETURNING)))
        assertEquals(R.string.game_move_retrying_detail, running.copy(game = GameState.RETRYING_MOVE).gameNoticeText)
        for (game in GameState.entries) {
            val stopping = running.copy(phase = TaskPhase.STOPPING, game = game)
            val cleaning = stopping.copy(phase = TaskPhase.CLEANING)
            assertNull(stopping.gameNoticeText)
            assertEquals(R.string.home_stopping_detail, whereCaption(stopping))
            assertNull(cleaning.gameNoticeText)
            assertEquals(R.string.home_cleaning_detail, whereCaption(cleaning))
            assertNull(cleaning.copy(phase = TaskPhase.FAILED).gameNoticeText)
        }
    }

    @Test fun logHelpUsesOnlyTheCurrentManualReason() {
        val code = "manual_action_required"
        val exit = TaskState(phase = TaskPhase.FAILED, game = GameState.EXIT_DIALOG, errorCode = code)
        assertEquals(R.string.error_exit_dialog_title, exit.logErrorInfo()?.title)
        assertEquals(R.string.error_exit_dialog_advice, exit.logErrorInfo(code)?.advice)
        assertEquals(R.string.error_login_advice, exit.copy(game = GameState.MANUAL_LOGIN).logErrorInfo()?.advice)
        assertEquals(R.string.error_manual_action_advice, exit.copy(game = GameState.MANUAL_ACTION).logErrorInfo()?.advice)
        assertEquals(R.string.error_manual_action_advice, exit.copy(errorCode = "disconnected").logErrorInfo(code)?.advice)
    }

    @Test fun networkRetryIsLimitedToStartupAndNeverMasksTheFinalFailure() {
        val waiting = TaskState(phase = TaskPhase.WAITING_FOR_GAME, game = GameState.STARTING, waitingForGameSince = 0L)
        val retry = waiting.copy(loginNetworkRetrying = true)
        assertNull(waiting.gameNoticeText)
        assertEquals(0L, slowGameStartRemainingMs(waiting, 300000L))
        assertEquals(R.string.game_login_retrying, retry.gameNoticeText)
        assertEquals(NoticeLevel.WARNING, retry.gameNoticeLevel)
        assertNull(slowGameStartRemainingMs(retry, 300000L))
        assertEquals(R.string.error_exit_dialog_advice, retry.copy(game = GameState.EXIT_DIALOG).gameNoticeText)
        assertEquals(NoticeLevel.ERROR, retry.copy(game = GameState.MOVE_FAILED).gameNoticeLevel)
        assertEquals(NoticeEvent.DEGRADED, retry.copy(startupDisplayDegraded = true).startupWarning)
        for (phase in listOf(TaskPhase.RUNNING, TaskPhase.STOPPING, TaskPhase.CLEANING, TaskPhase.FAILED)) {
            assertNull(retry.copy(phase = phase).gameNoticeText)
        }
        assertEquals(NoticeLevel.ERROR, errorInfo("login_network_error")?.event?.level)
    }

    @Test fun movingBackNormallyDiffersFromRetryAndExhaustion() {
        val state = TaskState(phase = TaskPhase.WAITING_FOR_GAME, game = GameState.RETURNING, waitingForGameSince = 0L)
        assertEquals(NoticeLevel.INFO, state.gameNoticeLevel)
        val retry = state.copy(game = GameState.RETRYING_MOVE, startupInputUnresponsive = true)
        assertNull(retry.startupWarning)
        assertNull(slowGameStartRemainingMs(retry, 300000L))
        assertEquals(NoticeLevel.WARNING, retry.gameNoticeLevel)
        assertEquals(R.string.game_move_retrying_detail, retry.gameNoticeText)
        val failed = retry.copy(game = GameState.MOVE_FAILED)
        assertEquals(NoticeLevel.ERROR, failed.gameNoticeLevel)
        assertEquals(errorInfo("move_back_failed")?.advice, failed.gameNoticeText)
        assertNull(failed.copy(game = GameState.READY).gameNoticeText)
    }

    @Test fun optionalDeviceFeaturesOnlyWarnDuringTheAffectedRun() {
        val waiting = TaskState(phase = TaskPhase.WAITING_FOR_GAME)
        assertTrue(waiting.degradedNotices().isEmpty())
        val degraded = waiting.copy(keepAwakeUnavailable = true, muteUnavailable = true)
        assertEquals(listOf(R.string.home_keep_awake_unavailable, R.string.home_mute_unavailable), degraded.degradedNotices())
        assertEquals(degraded.degradedNotices(), degraded.copy(phase = TaskPhase.RUNNING).degradedNotices())
        for (phase in listOf(TaskPhase.STOPPING, TaskPhase.CLEANING, TaskPhase.SUCCEEDED, TaskPhase.FAILED)) {
            assertTrue(degraded.copy(phase = phase).degradedNotices().isEmpty())
        }
    }
}
