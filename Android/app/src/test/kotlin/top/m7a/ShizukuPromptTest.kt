package top.m7a

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class ShizukuPromptTest {
    @Test
    fun windowThatNeverCoversTheAppIsReportedAsNotShown() {
        val watch = ShizukuPromptWatch()
        watch.requested(1_000)
        assertNull(watch.expired(1_000 + PROMPT_TIMEOUT_MS - 1))
        assertEquals(PromptMiss.TIMEOUT, watch.expired(1_000 + PROMPT_TIMEOUT_MS))
        assertNull("判定过一次就结束等待", watch.expired(1_000 + PROMPT_TIMEOUT_MS * 2))
    }

    @Test
    fun denialWithoutAnyWindowMeansTheWindowDidNotAppear() {
        // 服务端已经记成拒绝、或兼容服务直接回绝时，界面不会被盖住。
        val watch = ShizukuPromptWatch()
        watch.requested(0)
        assertTrue(watch.pending)
        assertEquals(ShizukuPrompt.NOT_SHOWN, watch.result(granted = false))
        assertFalse(watch.pending)
    }

    @Test
    fun denialAfterTheWindowCoveredTheAppMeansTheUserDenied() {
        val watch = ShizukuPromptWatch()
        watch.requested(0)
        watch.paused()
        assertEquals(ShizukuPrompt.DENIED, watch.result(granted = false))
        assertNull("收到结果后不再判定没弹窗", watch.expired(PROMPT_TIMEOUT_MS * 10))
    }

    @Test
    fun grantClearsThePrompt() {
        val watch = ShizukuPromptWatch()
        watch.requested(0)
        watch.paused()
        assertEquals(ShizukuPrompt.NONE, watch.result(granted = true))
        assertFalse(watch.resumed(100))
    }

    @Test
    fun visibleWindowIsWaitedForUntilTheUserReturns() {
        val watch = ShizukuPromptWatch()
        watch.requested(0)
        watch.paused()
        assertNull("窗口还盖着，用户在选", watch.expired(PROMPT_TIMEOUT_MS * 20))
        assertTrue(watch.resumed(60_000))
        assertNull(watch.expired(60_000 + PROMPT_RESUME_GRACE_MS - 1))
        assertEquals(
            "回来以后一直没有结果：窗口没让用户选就关了",
            PromptMiss.CLOSED, watch.expired(60_000 + PROMPT_RESUME_GRACE_MS),
        )
    }

    @Test
    fun pausingBeforeTheRequestDoesNotCountAsTheWindow() {
        val watch = ShizukuPromptWatch()
        watch.paused()
        assertFalse(watch.resumed(0))
        watch.requested(10)
        assertEquals(PromptMiss.TIMEOUT, watch.expired(10 + PROMPT_TIMEOUT_MS))
    }

    @Test
    fun clearedWatchNeverReportsAMissingWindow() {
        val watch = ShizukuPromptWatch()
        watch.requested(0)
        watch.clear()
        assertFalse(watch.pending)
        assertNull(watch.expired(PROMPT_TIMEOUT_MS * 10))
        assertFalse(watch.resumed(PROMPT_TIMEOUT_MS * 10))
    }

    @Test
    fun onlyKnownVersionsBelowApi13AreOutdated() {
        assertTrue(shizukuOutdated(0))
        assertTrue(shizukuOutdated(12))
        assertFalse(shizukuOutdated(MIN_SHIZUKU_API))
        assertFalse(shizukuOutdated(14))
        assertFalse("读不到版本时不下结论", shizukuOutdated(-1))
    }
}
