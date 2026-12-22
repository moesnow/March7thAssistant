package top.m7a.ui

import org.junit.Assert.*
import org.junit.Test
import top.m7a.GameClient
import top.m7a.PermissionState
import top.m7a.R
import top.m7a.TaskConfig
import top.m7a.TaskPhase
import top.m7a.TaskState
import top.m7a.withStoredConfig
import top.m7a.withUpdatedConfig

class SettingsNoticeTest {
    @Test fun fallbackIsLimitedToUnreadableStoredConfigAndClearsOnEdit() {
        val initial = TaskState()
        assertFalse(initial.withStoredConfig(null).configFallback)
        assertFalse(initial.withStoredConfig("{}").configFallback)
        val legacy = initial.withStoredConfig("""{"panelOff":true}""")
        assertFalse(legacy.configFallback)
        assertTrue(legacy.config.panelOff)
        for (text in listOf("{", "[]", "null")) {
            val fallback = legacy.withStoredConfig(text)
            assertTrue(fallback.configFallback)
            assertEquals(TaskConfig(), fallback.config)
            val changed = fallback.withUpdatedConfig(legacy.config)
            assertFalse(changed.configFallback)
            assertEquals(legacy.config, changed.config)
        }
    }

    @Test fun homeWarnsBeforeDirectStartUntilSettingsAreAccepted() {
        val home = TaskState(permission = PermissionState.READY)
        assertFalse(home.withStoredConfig(null).showConfigFallbackBeforeStart)
        assertFalse(home.withStoredConfig("{}").showConfigFallbackBeforeStart)

        val fallback = home.withStoredConfig("{")
        assertTrue(fallback.showConfigFallbackBeforeStart)
        val running = fallback.copy(phase = TaskPhase.RUNNING)
        assertFalse(running.showConfigFallbackBeforeStart)
        val finished = running.copy(phase = TaskPhase.SUCCEEDED)
        assertTrue(finished.showConfigFallbackBeforeStart)
        assertFalse(finished.withUpdatedConfig(finished.config.copy(panelOff = true)).showConfigFallbackBeforeStart)
    }

    @Test fun changingToAnInstalledClientClearsBothFallbackAndMissingClient() {
        val fallback = TaskState(
            phase = TaskPhase.FAILED,
            errorCode = "game_not_installed",
            installedClients = setOf(GameClient.GLOBAL),
        ).withStoredConfig("{")
        val config = fallback.config.copy(gameClient = GameClient.GLOBAL)
        val updated = fallback.withUpdatedConfig(config)
        assertFalse(updated.configFallback)
        assertEquals(config, updated.config)
        assertEquals(TaskPhase.IDLE, updated.phase)
        assertNull(updated.errorCode)
    }

    @Test fun aNewSaveFailureGetsItsOwnTimeoutAndSuccessClearsIt() {
        val notice = SettingsSaveNotice(R.string.settings_save_failed)
        assertNull(notice.failure)
        notice.report(false)
        val shown = requireNotNull(notice.failure)
        notice.report(false)
        notice.dismiss(shown)
        assertNotNull(notice.failure)
        notice.dismiss(requireNotNull(notice.failure))
        assertNull(notice.failure)
        notice.report(false)
        notice.report(true)
        assertNull(notice.failure)
    }
    @Test fun pushSummaryReflectsSwitchAndRequiredFields() {
        val ready = TaskConfig(
            qqbotEnable = true, qqbotAppId = "102000001", qqbotAppSecret = "secret-value", qqbotOpenId = "user-openid",
        )
        assertEquals(R.string.settings_push_summary_ready, pushSummaryRes(ready))
        assertEquals(R.string.settings_push_summary_ready, pushSummaryRes(ready.copy(qqbotOpenId = "", qqbotGroupOpenId = "g")))
        assertEquals(R.string.settings_push_summary_off, pushSummaryRes(ready.copy(notificationEnable = false)))
        assertEquals(R.string.settings_push_summary_no_channel, pushSummaryRes(ready.copy(qqbotEnable = false)))
        assertEquals(R.string.settings_push_summary_incomplete, pushSummaryRes(ready.copy(qqbotAppSecret = "")))
        assertEquals(R.string.settings_push_summary_incomplete, pushSummaryRes(ready.copy(qqbotOpenId = "")))
    }

}
