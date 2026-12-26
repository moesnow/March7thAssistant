package top.m7a

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.time.Instant

class SpecialTasksTest {
    private val during = Instant.parse("2026-12-25T04:00:00Z")
    private val over = Instant.parse("2027-02-01T00:00:00Z")

    private fun state(vararg records: Pair<TaskId, SpecialRecord>) = TaskState(specials = mapOf(*records))

    @Test
    fun daysLeftFollowTheServerDate() {
        val event = SpecialTask.DREAMLAND
        assertEquals(38, event.daysLeft(during))
        // 北京时间 1 月 31 日 23:59 还剩 1 天，过了 0 点就是今天结束。
        assertEquals(1, event.daysLeft(Instant.parse("2027-01-31T15:59:00Z")))
        assertEquals(0, event.daysLeft(Instant.parse("2027-01-31T16:00:00Z")))
        assertFalse(event.ended(Instant.parse("2027-01-31T19:59:00Z")))
        assertTrue(event.ended(Instant.parse("2027-01-31T19:59:01Z")))
        // 常驻玩法没有结束时间。
        assertNull(SpecialTask.UNKNOWABLE.daysLeft(during))
        assertFalse(SpecialTask.UNKNOWABLE.ended(over))
    }

    @Test
    fun everySpecialTaskAndHandOffIsWebOnly() {
        for (task in SpecialTask.entries.map { it.task }) {
            assertTrue(task.isSupportedIn(RunMode.WEBVIEW_CLOUD))
            assertFalse(task.isSupportedIn(RunMode.ADB))
        }
        assertTrue(HandOff.entries.all { SpecialTask.of(it.task) != null })
        assertNull(SpecialTask.of(TaskId.ROUTINE))
        assertNull(HandOff.of("task_failed"))
        assertNull(HandOff.of(null))
    }

    @Test
    fun recordsSurviveARestart() {
        val records = mapOf(
            TaskId.DREAMLAND to SpecialRecord(1_000, "dreamland_epilogue_walk"),
            TaskId.UNKNOWABLE to SpecialRecord(2_000, "success", "通关 1 次", doneAt = 3_000),
        )
        assertEquals(records, decodeSpecials(encodeSpecials(records)))
        assertEquals(HandOff.EPILOGUE_WALK, decodeSpecials(encodeSpecials(records))[TaskId.DREAMLAND]?.handOff)
        for (text in listOf(null, "", "broken", "[]")) assertTrue(decodeSpecials(text).isEmpty())
        // 不认识的任务跳过，字段坏了当作没有。
        assertEquals(
            mapOf(TaskId.UNKNOWABLE to SpecialRecord()),
            decodeSpecials("""{"GONE":{"ran_at":1},"DREAMLAND":3,"UNKNOWABLE":{"ran_at":"x","result":5,"done_at":0}}"""),
        )
    }

    @Test
    fun theHomeCardStaysUntilTheEventIsFinished() {
        val task = TaskId.DREAMLAND
        assertEquals(SpecialTask.DREAMLAND, TaskState().homeEvent(during))
        assertTrue(TaskState().hasNewEvent(during))
        for (result in listOf(null, "stopped", "task_failed", "dreamland_epilogue_walk")) {
            val ran = state(task to SpecialRecord(1_000, result))
            assertEquals(result, SpecialTask.DREAMLAND, ran.homeEvent(during))
            assertFalse(ran.hasNewEvent(during))
        }
        assertNull(state(task to SpecialRecord(1_000, "success")).homeEvent(during))
        // 没跑过也可以直接标为已领完；活动结束后都不再提。
        val done = state(task to SpecialRecord(doneAt = 1_000))
        assertNull(done.homeEvent(during))
        assertFalse(done.hasNewEvent(during))
        assertNull(TaskState().homeEvent(over))
        assertFalse(TaskState().hasNewEvent(over))
    }

    @Test
    fun handOffsWaitOnTheTaskPageUntilTheNextRun() {
        val walk = SpecialRecord(1_000, "dreamland_epilogue_walk")
        assertEquals(HandOff.EPILOGUE_WALK, state(TaskId.DREAMLAND to walk).pendingHandOff(SpecialTask.DREAMLAND, during))
        assertNull(state(TaskId.DREAMLAND to walk).pendingHandOff(SpecialTask.DREAMLAND, over))
        assertNull(state(TaskId.DREAMLAND to walk.copy(doneAt = 2_000)).pendingHandOff(SpecialTask.DREAMLAND, during))
        // 再开始时结果先清空。
        assertNull(state(TaskId.DREAMLAND to walk.copy(result = null)).pendingHandOff(SpecialTask.DREAMLAND, during))
        assertNull(TaskState().pendingHandOff(SpecialTask.UNKNOWABLE, during))
    }

    @Test
    fun markingATaskDoneClearsItsHandOffFromTheHomePage() {
        val stopped = TaskState(
            task = TaskId.DREAMLAND, phase = TaskPhase.RUNNING,
            steps = plannedSteps(TaskId.DREAMLAND, TaskConfig(runMode = RunMode.WEBVIEW_CLOUD), 1).onStepEvent("二相乐园游梦记", "started", null),
        ).withRunResult("dreamland_epilogue_walk", cleanupUnconfirmed = false, summary = null)
        assertEquals(HandOff.EPILOGUE_WALK, stopped.handOff)
        assertEquals(listOf(StepStatus.STOPPED), stopped.steps.map { it.status })

        val done = stopped.withSpecialDone(TaskId.DREAMLAND, 5_000)
        assertNull(done.handOff)
        assertEquals(TaskPhase.IDLE, done.phase)
        assertNull(done.resultTask)
        assertEquals(5_000L, done.special(TaskId.DREAMLAND).doneAt)
        assertNull(done.withSpecialDone(TaskId.DREAMLAND, null).special(TaskId.DREAMLAND).doneAt)

        // 标的是另一项，或者只是恢复，都不动这一轮的结果。
        assertEquals(HandOff.EPILOGUE_WALK, stopped.withSpecialDone(TaskId.UNKNOWABLE, 5_000).handOff)
        assertEquals(HandOff.EPILOGUE_WALK, stopped.withSpecialDone(TaskId.DREAMLAND, null).handOff)
    }

    @Test
    fun switchingToAnInstalledGameHidesTheHandOffButKeepsTheRecord() {
        val web = TaskConfig(runMode = RunMode.WEBVIEW_CLOUD)
        val stopped = TaskState(
            task = TaskId.DREAMLAND, phase = TaskPhase.FAILED, errorCode = "dreamland_epilogue_walk", config = web,
            specials = mapOf(TaskId.DREAMLAND to SpecialRecord(1_000, "dreamland_epilogue_walk")),
        )
        val adb = stopped.withUpdatedConfig(web.copy(runMode = RunMode.ADB))
        assertEquals(TaskPhase.IDLE, adb.phase)
        assertNull(adb.handOff)
        assertEquals(TaskId.ROUTINE, adb.task)
        assertEquals(HandOff.EPILOGUE_WALK, adb.withUpdatedConfig(web).pendingHandOff(SpecialTask.DREAMLAND, during))
        // 只改别的设置时，说明卡还在。
        assertEquals(HandOff.EPILOGUE_WALK, stopped.withUpdatedConfig(web.copy(unknowableCount = 2)).handOff)
    }
}
