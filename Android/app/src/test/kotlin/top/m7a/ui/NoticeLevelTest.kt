package top.m7a.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertSame
import org.junit.Test
import top.m7a.R
import top.m7a.SystemNotice

class NoticeLevelTest {
    @Test fun sharedCasesCoverEveryEvent() {
        val stream = requireNotNull(javaClass.getResourceAsStream("/ui-notice-cases.tsv"))
        val rows = stream.bufferedReader(Charsets.UTF_8).use { it.readLines() }.drop(1)
        val tested = mutableSetOf<NoticeEvent>()
        for (row in rows) {
            val (eventName, expected, scenario) = row.split('\t')
            val event = NoticeEvent.valueOf(eventName)
            assertEquals(scenario, NoticeLevel.valueOf(expected), event.level)
            tested.add(event)
        }
        assertEquals(NoticeEvent.entries.toSet(), tested)
        assertEquals(NoticeLevel.entries.toSet(), tested.map { it.level }.toSet())
    }

    @Test fun systemPromptsDistinguishPermissionFromLaunchAndPreparationFailures() {
        val expected = mapOf(
            SystemNotice.INSTALL_PERMISSION to (NoticeLevel.WARNING to R.string.update_install_permission),
            SystemNotice.INSTALLER_FAILED to (NoticeLevel.ERROR to R.string.update_install_failed),
            SystemNotice.SHIZUKU_FAILED to (NoticeLevel.ERROR to R.string.shizuku_install_failed),
            SystemNotice.OPEN_FAILED to (NoticeLevel.ERROR to R.string.no_app_to_open),
        )
        assertEquals(SystemNotice.entries.toSet(), expected.keys)
        for ((notice, outcome) in expected) {
            assertEquals(outcome, notice.level to notice.text)
            val label = if (outcome.first == NoticeLevel.WARNING) R.string.logs_filter_warning else R.string.logs_filter_error
            assertEquals(label, notice.label)
        }
    }

    @Test fun eachLevelProvidesTheDefaultToneAndIcon() {
        val styles = mapOf(
            NoticeLevel.INFO to (Tone.NEUTRAL to M7Icons.Info),
            NoticeLevel.SUCCESS to (Tone.SUCCESS to M7Icons.CheckCircle),
            NoticeLevel.WARNING to (Tone.WARNING to M7Icons.Warning),
            NoticeLevel.ERROR to (Tone.ERROR to M7Icons.Error),
        )
        assertEquals(NoticeLevel.entries.toSet(), styles.keys)
        for ((level, style) in styles) {
            assertEquals(style.first, level.tone)
            assertSame(style.second, level.icon)
            assertSame(style.second, style.first.defaultNoticeIcon)
        }
        assertSame(M7Icons.Info, Tone.ACTIVE.defaultNoticeIcon)
    }
}
