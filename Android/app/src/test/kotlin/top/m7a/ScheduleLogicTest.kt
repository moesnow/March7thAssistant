package top.m7a

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.m7a.schedule.ExecutionResult
import top.m7a.schedule.GesturePoint
import top.m7a.schedule.ScheduleHealthIssue
import top.m7a.schedule.ScheduleHealthLogic
import top.m7a.schedule.ScheduleHealthSnapshot
import top.m7a.schedule.ScheduleRetryLogic
import top.m7a.schedule.ScheduleStore
import top.m7a.schedule.ScheduleStrategy
import top.m7a.schedule.ScheduleType
import top.m7a.schedule.ScreenGeometry
import top.m7a.schedule.TouchCoordMapper
import top.m7a.schedule.TouchDeviceInfo
import top.m7a.schedule.TouchStreamParser
import top.m7a.schedule.UnlockGesture
import top.m7a.schedule.UnlockGestureCodec
import top.m7a.schedule.UnlockStep
import java.time.DayOfWeek
import java.time.LocalTime

class ScheduleLogicTest {
    @Test
    fun healthIssuesFollowOrderAndWizardSkipsBackendAndKeepAlive() {
        val snapshot = ScheduleHealthSnapshot(
            backendGranted = false,
            batteryWhitelist = false,
            notification = false,
            exactAlarmAllowed = false,
            keepAliveGranted = false,
            keepAliveNeeded = true,
            overlayAllowed = false,
            overlayNeeded = true,
        )
        assertEquals(
            listOf(
                ScheduleHealthIssue.BACKEND,
                ScheduleHealthIssue.BATTERY,
                ScheduleHealthIssue.EXACT_ALARM,
                ScheduleHealthIssue.NOTIFICATION,
                ScheduleHealthIssue.OVERLAY,
                ScheduleHealthIssue.KEEP_ALIVE,
            ),
            ScheduleHealthLogic.failingIssues(snapshot),
        )
        assertEquals(
            listOf(
                ScheduleHealthIssue.BATTERY,
                ScheduleHealthIssue.EXACT_ALARM,
                ScheduleHealthIssue.NOTIFICATION,
                ScheduleHealthIssue.OVERLAY,
            ),
            ScheduleHealthLogic.wizardItems(snapshot),
        )
    }

    @Test
    fun storeRoundTripsStrategyFields() {
        val strategy = ScheduleStrategy(
            id = "id-1",
            name = "日常",
            enabled = true,
            scheduleType = ScheduleType.FIXED_TIME,
            daysOfWeek = setOf(DayOfWeek.MONDAY, DayOfWeek.SUNDAY),
            executionTimes = listOf(LocalTime.of(6, 30), LocalTime.of(21, 0)),
            task = TaskId.ROUTINE,
            forceStart = true,
            unlockRetryCount = 3,
            autoScreenSaver = true,
            autoSleepAfterTask = true,
            createdAt = 123L,
            lastExecutedAt = 456L,
            lastResult = ExecutionResult.STARTED,
            lastResultMessage = "ok",
        )
        assertEquals(listOf(strategy), ScheduleStore.decode(ScheduleStore.encode(listOf(strategy))))
    }

    @Test
    fun storeRoundTripsIntervalAndSkipsBrokenEntries() {
        val strategy = ScheduleStrategy(
            id = "id-2",
            name = "间隔",
            scheduleType = ScheduleType.INTERVAL,
            startTimeMs = 1_000L,
            intervalMinutes = 120,
            task = TaskId.MAIN,
        )
        assertEquals(listOf(strategy), ScheduleStore.decode(ScheduleStore.encode(listOf(strategy))))
        assertEquals(emptyList<ScheduleStrategy>(), ScheduleStore.decode("not json"))
        assertEquals(emptyList<ScheduleStrategy>(), ScheduleStore.decode(null))
    }

    @Test
    fun gestureRoundTripsAllStepTypes() {
        val gesture = UnlockGesture(
            screenWidth = 1080,
            screenHeight = 2400,
            rotation = 0,
            steps = listOf(
                UnlockStep.Tap(100, 200, 0),
                UnlockStep.LongPress(300, 400, 600, 120),
                UnlockStep.Swipe(
                    listOf(
                        GesturePoint(10, 20, 0),
                        GesturePoint(30, 40, 16),
                        GesturePoint(50, 60, 32),
                    ),
                    delayBeforeMs = 200,
                ),
            ),
        )
        assertEquals(gesture, UnlockGesture.parseOrNull(gesture.encode()))
        assertNull(UnlockGesture.parseOrNull(""))
        assertNull(UnlockGesture.parseOrNull("{\"version\":99}"))
    }

    @Test
    fun parserAndCodecBuildSwipeFromProtocolBEvents() {
        val parser = TouchStreamParser()
        fun frame(t: Int, x: Int, y: Int) {
            parser.onEvent(TouchStreamParser.EV_ABS, TouchStreamParser.ABS_MT_SLOT, 0, t)
            parser.onEvent(TouchStreamParser.EV_ABS, TouchStreamParser.ABS_MT_TRACKING_ID, 1, t)
            parser.onEvent(TouchStreamParser.EV_ABS, TouchStreamParser.ABS_MT_POSITION_X, x, t)
            parser.onEvent(TouchStreamParser.EV_ABS, TouchStreamParser.ABS_MT_POSITION_Y, y, t)
            parser.onEvent(TouchStreamParser.EV_SYN, TouchStreamParser.SYN_REPORT, 0, t)
        }
        frame(0, 100, 200)
        frame(10, 300, 200)
        frame(20, 500, 300)
        parser.onEvent(TouchStreamParser.EV_ABS, TouchStreamParser.ABS_MT_SLOT, 0, 30)
        parser.onEvent(TouchStreamParser.EV_ABS, TouchStreamParser.ABS_MT_TRACKING_ID, -1, 30)
        parser.onEvent(TouchStreamParser.EV_SYN, TouchStreamParser.SYN_REPORT, 0, 30)
        parser.finish(30)

        val device = TouchDeviceInfo("/dev/input/event1", "touch", 0, 999, 0, 1999)
        val screen = ScreenGeometry(1000, 2000, 0)
        val mapped = TouchCoordMapper.mapStrokes(parser.strokes, device, screen)
        val gesture = UnlockGestureCodec.build(mapped, screen)

        assertEquals(1, gesture.steps.size)
        val swipe = gesture.steps.single() as UnlockStep.Swipe
        assertTrue(swipe.points.size >= 2)
        assertEquals(100, swipe.points.first().x)
        assertEquals(200, swipe.points.first().y)
    }

    @Test
    fun mapperRotatesLandscapeCoordinates() {
        val device = TouchDeviceInfo("/dev/input/event1", "touch", 0, 999, 0, 1999)
        val screen = ScreenGeometry(2000, 1000, 1)
        assertEquals(0 to 999, TouchCoordMapper.mapPoint(0, 0, device, screen))
    }

    @Test
    fun unlockRetryCountIsClampedAndLegacyBooleanIsMigrated() {
        assertEquals(0, ScheduleStore.decode("""[{"name":"旧","unlockRetry":false}]""").single().unlockRetryCount)
        assertEquals(1, ScheduleStore.decode("""[{"name":"旧","unlockRetry":true}]""").single().unlockRetryCount)
        assertEquals(10, ScheduleStore.decode("""[{"name":"超限","unlockRetryCount":99}]""").single().unlockRetryCount)
        assertEquals(0, ScheduleStore.decode("""[{"name":"负数","unlockRetryCount":-2}]""").single().unlockRetryCount)
    }

    @Test
    fun retryLogicStopsAtConfiguredCountAndOverlayNeedsEnabledScreenSaver() {
        assertTrue(ScheduleRetryLogic.shouldRetryUnlock(0, 1))
        assertEquals(false, ScheduleRetryLogic.shouldRetryUnlock(1, 1))
        assertEquals(false, ScheduleRetryLogic.shouldRetryUnlock(0, 0))
        assertTrue(ScheduleRetryLogic.shouldRetryUnlock(9, 10))
        assertEquals(false, ScheduleRetryLogic.shouldRetryUnlock(10, 10))
        assertTrue(ScheduleRetryLogic.shouldRetryUnlock(0, 99))
        assertEquals(false, ScheduleRetryLogic.shouldRetryUnlock(10, 99))

        val saver = ScheduleStrategy(name = "屏保", autoScreenSaver = true)
        val disabledSaver = ScheduleStrategy(name = "停用", enabled = false, autoScreenSaver = true)
        assertTrue(ScheduleHealthLogic.overlayNeeded(listOf(saver)))
        assertEquals(false, ScheduleHealthLogic.overlayNeeded(listOf(disabledSaver)))
    }
}
