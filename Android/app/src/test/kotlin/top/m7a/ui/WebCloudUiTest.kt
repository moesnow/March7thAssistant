package top.m7a.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.m7a.CloudStage
import top.m7a.PauseReason
import top.m7a.GameClient
import top.m7a.R
import top.m7a.RunMode
import top.m7a.TaskConfig
import top.m7a.TaskId
import top.m7a.TaskPhase
import top.m7a.TaskState
import top.m7a.WebLoginState
import top.m7a.WebViewCheckStatus
import top.m7a.onStepEvent
import top.m7a.plannedSteps

class WebCloudUiTest {
    private val web = TaskState(config = TaskConfig(runMode = RunMode.WEBVIEW_CLOUD), webViewCheck = WebViewCheckStatus.READY)

    @Test
    fun threeRunChoicesMapToRunModeAndClient() {
        assertEquals(RunChoice.CLIENT, TaskConfig().runChoice)
        assertEquals(RunChoice.CLOUD_APP, TaskConfig(gameClient = GameClient.CLOUD).runChoice)
        assertEquals(RunChoice.WEB, TaskConfig(runMode = RunMode.WEBVIEW_CLOUD, gameClient = GameClient.CLOUD).runChoice)
        val cloud = TaskConfig().withRunChoice(RunChoice.CLOUD_APP)
        assertEquals(RunMode.ADB, cloud.runMode)
        assertEquals(GameClient.CLOUD, cloud.gameClient)
        // 换到网页版不动客户端；从云·星穹铁道 App 换回手机上的游戏时改回官服。
        assertEquals(RunMode.WEBVIEW_CLOUD, cloud.withRunChoice(RunChoice.WEB).runMode)
        assertEquals(GameClient.CLOUD, cloud.withRunChoice(RunChoice.WEB).gameClient)
        assertEquals(GameClient.CN, cloud.withRunChoice(RunChoice.CLIENT).gameClient)
        for (choice in RunChoice.entries) {
            assertEquals(choice, TaskConfig().withRunChoice(choice).runChoice)
            assertTrue(choice.name, TaskConfig().withRunChoice(choice).isValid)
        }
    }

    @Test
    fun webSetupAsksForOneThingAtATime() {
        assertEquals(WebSetup.CHECKING, webSetup(web.copy(webViewCheck = WebViewCheckStatus.UNCHECKED), true))
        assertEquals(WebSetup.CHECKING, webSetup(web.copy(webViewCheck = WebViewCheckStatus.CHECKING), true))
        assertEquals(WebSetup.VERSION_LOW, webSetup(web.copy(webViewCheck = WebViewCheckStatus.VERSION_TOO_LOW), true))
        assertEquals(WebSetup.UNSUPPORTED, webSetup(web.copy(webViewCheck = WebViewCheckStatus.UNSUPPORTED), true))
        assertEquals(WebSetup.LOGIN, webSetup(web, loginRemembered = false))
        assertEquals(WebSetup.READY, webSetup(web, loginRemembered = true))
        assertEquals(WebSetup.READY, webSetup(web.copy(webLogin = WebLoginState.LOGGED_IN), loginRemembered = false))
        assertEquals(WebSetup.LOGIN, webSetup(web.copy(webLogin = WebLoginState.LOGGED_OUT), loginRemembered = true))
        assertEquals(WebSetup.LOGIN, webSetup(web.copy(webLogin = WebLoginState.LOGGING_IN), loginRemembered = true))
        assertEquals(WebSetup.INDETERMINATE, webSetup(web.copy(webViewCheck = WebViewCheckStatus.INDETERMINATE), true))
        assertEquals(WebSetup.LOGIN, webSetup(web.copy(webViewCheck = WebViewCheckStatus.INDETERMINATE), false))
    }

    @Test
    fun loginIsRememberedUntilThePageSaysOtherwise() {
        assertTrue(rememberedWebLogin(false, WebLoginState.LOGGED_IN, null))
        assertTrue(rememberedWebLogin(true, WebLoginState.UNKNOWN, null))
        assertTrue(rememberedWebLogin(true, WebLoginState.LOGGING_IN, null))
        assertFalse(rememberedWebLogin(false, WebLoginState.UNKNOWN, null))
        assertFalse(rememberedWebLogin(true, WebLoginState.LOGGED_OUT, null))
        assertFalse(rememberedWebLogin(true, WebLoginState.UNKNOWN, "webview_not_logged_in"))
        // 重新登录成功以后，上一轮留下的错误码不影响。
        assertTrue(rememberedWebLogin(false, WebLoginState.LOGGED_IN, "webview_not_logged_in"))
    }

    @Test
    fun onlyAnUnfinishedWebRunShowsTheLivePicture() {
        val active = listOf(
            TaskPhase.PREPARING, TaskPhase.WAITING_FOR_GAME, TaskPhase.RUNNING, TaskPhase.PAUSED, TaskPhase.STOPPING, TaskPhase.CLEANING,
        )
        for (phase in active) {
            assertTrue(phase.name, web.copy(phase = phase).webRunActive)
            assertFalse(phase.name, web.copy(phase = phase, config = TaskConfig()).webRunActive)
        }
        for (phase in listOf(TaskPhase.IDLE, TaskPhase.SUCCEEDED, TaskPhase.STOPPED, TaskPhase.FAILED)) {
            assertFalse(phase.name, web.copy(phase = phase).webRunActive)
        }
    }

    @Test
    fun livePictureIsLargeOnlyOnTheHomeTabUnlessShrunkOrFullscreen() {
        assertNull(liveView(webRun = false, fullscreen = true, onHome = true, shrunk = false))
        assertEquals(LiveView.LARGE, liveView(webRun = true, fullscreen = false, onHome = true, shrunk = false))
        assertEquals(LiveView.SMALL, liveView(webRun = true, fullscreen = false, onHome = true, shrunk = true))
        assertEquals(LiveView.SMALL, liveView(webRun = true, fullscreen = false, onHome = false, shrunk = false))
        assertEquals(LiveView.FULL, liveView(webRun = true, fullscreen = true, onHome = false, shrunk = true))
    }

    @Test
    fun pauseStaysInThePhaseItInterrupted() {
        val planned = plannedSteps(TaskId.ROUTINE, web.config, 1)
        val paused = web.copy(phase = TaskPhase.PAUSED, steps = planned)
        assertEquals(TaskPhase.WAITING_FOR_GAME, paused.pausedPhase)
        assertEquals(TaskPhase.RUNNING, paused.copy(steps = planned.onStepEvent("清体力", "started", null)).pausedPhase)
        assertEquals(R.string.web_paused_locked, webPauseReason(PauseReason.SCREEN_LOCKED))
        assertEquals(R.string.web_paused_background, webPauseReason(PauseReason.BACKGROUNDED))
        assertEquals(3, PAUSE_AUTO_STOP_MINUTES)
    }

    @Test
    fun runPageStatusFollowsTheCloudStageAndTheStep() {
        val planned = plannedSteps(TaskId.ROUTINE, web.config, 1)
        assertEquals(R.string.phase_preparing, webRunStatus(web.copy(phase = TaskPhase.PREPARING)))
        val waiting = web.copy(phase = TaskPhase.WAITING_FOR_GAME)
        assertEquals(R.string.web_run_opening, webRunStatus(waiting))
        assertEquals(R.string.web_run_opening, webRunStatus(waiting.copy(cloudStage = CloudStage.LOBBY)))
        assertEquals(R.string.home_cloud_queue, webRunStatus(waiting.copy(cloudStage = CloudStage.QUEUE)))
        assertEquals(R.string.web_run_entering, webRunStatus(waiting.copy(cloudStage = CloudStage.GAME)))
        assertEquals(R.string.home_running, webRunStatus(web.copy(phase = TaskPhase.RUNNING, steps = planned)))
        val stepping = planned.onStepEvent("清体力", "started", null)
        assertEquals(R.string.web_run_step, webRunStatus(web.copy(phase = TaskPhase.RUNNING, steps = stepping)))
        assertEquals(R.string.phase_paused, webRunStatus(web.copy(phase = TaskPhase.PAUSED)))
        assertEquals(R.string.phase_stopping, webRunStatus(web.copy(phase = TaskPhase.STOPPING)))
        assertEquals(R.string.web_run_cleaning, webRunStatus(web.copy(phase = TaskPhase.CLEANING)))
        assertNull(webRunStatus(web))
    }

    @Test
    fun webErrorsLeadToTheMatchingFix() {
        val mode = RunMode.WEBVIEW_CLOUD
        assertEquals(ErrorFix.WEB_LOGIN, errorInfo("webview_not_logged_in", runMode = mode)!!.fix)
        assertEquals(ErrorFix.WEBVIEW_UPDATE, errorInfo("webview_version_low", runMode = mode)!!.fix)
        assertEquals(ErrorFix.RUN_MODE, errorInfo("webview_unsupported", runMode = mode)!!.fix)
        assertEquals(R.string.error_cloud_mobile_web_advice, errorInfo("cloud_mobile_data_disabled", runMode = mode)!!.advice)
        assertEquals(R.string.error_cloud_mobile_advice, errorInfo("cloud_mobile_data_disabled")!!.advice)
        assertEquals(R.string.error_locked_web_advice, errorInfo("keyguard_locked", runMode = mode)!!.advice)
        assertEquals(R.string.error_locked_advice, errorInfo("keyguard_locked")!!.advice)
        assertEquals(R.string.error_web_time_unreadable_title, errorInfo("cloud_time_unreadable", runMode = mode)!!.title)
        assertEquals(R.string.error_cloud_start_title, errorInfo("cloud_time_unreadable")!!.title)
        assertEquals(R.string.error_cloud_start_title, errorInfo("cloud_app_start_timeout", runMode = mode)!!.title)
        // 网页版常见问题里的每一条都有自己的说明，不落到「未知错误」，也不重复。
        for (code in commonWebErrors) {
            assertNotEquals(code, R.string.error_unknown_title, errorInfo(code, runMode = mode)!!.title)
        }
        assertEquals(commonWebErrors.size, commonWebErrors.map { errorInfo(it, runMode = mode)!!.title }.distinct().size)
    }

    @Test
    fun webModeHintIgnoresPermissionAndClient() {
        assertEquals(R.string.home_no_steps, web.launchHint(idle = true))
        assertNull(web.launchHint(idle = false))
        assertNull(web.copy(phase = TaskPhase.FAILED).launchHint(idle = true))
    }

    @Test
    fun knownWebViewProvidersGetAReadableName() {
        assertEquals(R.string.webview_provider_system, webViewProviderName("com.google.android.webview"))
        assertEquals(R.string.webview_provider_system, webViewProviderName("com.android.webview"))
        assertEquals(R.string.webview_provider_chrome, webViewProviderName("com.android.chrome"))
        assertNull(webViewProviderName("com.huawei.webview"))
        assertNull(webViewProviderName(null))
    }
}
