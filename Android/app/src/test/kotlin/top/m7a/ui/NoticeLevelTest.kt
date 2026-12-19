package top.m7a.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertSame
import org.junit.Test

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
