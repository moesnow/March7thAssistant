package top.m7a.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import top.m7a.GameClient
import top.m7a.HandOff
import top.m7a.Privilege
import top.m7a.RunRecord
import top.m7a.StepId
import top.m7a.StepResult
import top.m7a.StepStatus
import top.m7a.TaskCleanup
import top.m7a.TaskId
import top.m7a.TaskPhase
import top.m7a.TaskState

class RunNoticeTest {
    private val done = StepResult(StepId.POWER, StepId.POWER.pythonName, StepStatus.DONE)
    private val failed = StepResult(StepId.REWARDS, StepId.REWARDS.pythonName, StepStatus.FAILED)
    private val record = RunRecord("run", TaskId.ROUTINE, Privilege.SHIZUKU, GameClient.CN, 1_000, "test", "test")

    @Test fun completedAndStoppedMatchTheRecordedResult() {
        assertEquals(RunNotice.COMPLETED, TaskState(phase = TaskPhase.SUCCEEDED).runNotice)
        assertEquals(RunNotice.COMPLETED, record.copy(result = "success").runNotice(busy = false))
        assertEquals(NoticeLevel.SUCCESS, RunNotice.COMPLETED.level)
        assertEquals(NoticeLevel.SUCCESS, StepStatus.DONE.resultLevel)

        val steps = listOf(done, failed.copy(status = StepStatus.STOPPED))
        assertEquals(RunNotice.STOPPED, TaskState(phase = TaskPhase.STOPPED, steps = steps).runNotice)
        assertEquals(RunNotice.STOPPED, record.copy(result = "stopped", steps = steps).runNotice(busy = false))
        assertEquals(NoticeLevel.INFO, RunNotice.STOPPED.level)
        assertEquals(NoticeLevel.INFO, StepStatus.STOPPED.resultLevel)
    }

    @Test fun partialRunStillShowsTheFailedStepAsAnError() {
        val steps = listOf(done, failed)
        val state = TaskState(phase = TaskPhase.FAILED, errorCode = "task_failed", steps = steps)
        val saved = record.copy(result = "task_failed", steps = steps)
        assertEquals(RunNotice.PARTIAL, state.runNotice)
        assertEquals(state.runNotice, saved.runNotice(busy = false))
        assertEquals(1, state.failedStepCount)
        assertEquals(1, saved.failedStepCount)
        assertEquals(NoticeLevel.WARNING, state.runNotice?.level)
        assertEquals(NoticeLevel.ERROR, failed.status.resultLevel)
    }

    @Test fun waitingForTheUserIsAWarningNotAFailure() {
        val steps = listOf(failed.copy(status = StepStatus.STOPPED))
        for (handOff in HandOff.entries) {
            val state = TaskState(phase = TaskPhase.FAILED, errorCode = handOff.code, steps = steps)
            assertEquals(handOff.name, RunNotice.HANDOFF, state.runNotice)
            // 收尾没确认时仍说清要做什么，清理异常留在日志里。
            assertEquals(handOff.name, RunNotice.HANDOFF, state.copy(cleanupUnconfirmed = true).runNotice)
            assertEquals(handOff.name, RunNotice.HANDOFF, record.copy(result = handOff.code, steps = steps).runNotice(busy = false))
            assertEquals(handOff.name, 0, state.failedStepCount)
        }
        assertEquals(NoticeLevel.WARNING, RunNotice.HANDOFF.level)
    }

    @Test fun seriousFailureOverridesEarlierStepResults() {
        val steps = listOf(done, failed)
        for (code in listOf("disconnected", "runtime_error", "cleanup_pending", "interrupted", "unknown")) {
            val state = TaskState(phase = TaskPhase.FAILED, errorCode = code, steps = steps)
            assertEquals(code, RunNotice.FAILED, state.runNotice)
            assertEquals(code, state.runNotice, record.copy(result = code, steps = steps).runNotice(busy = false))
            assertEquals(code, 0, state.failedStepCount)
        }
        assertEquals(NoticeLevel.ERROR, RunNotice.FAILED.level)
    }

    @Test fun unconfirmedCleanupOverridesPartialNoticeButPreservesOriginalFailure() {
        var cleanupError: String? = null
        val cleanup = TaskCleanup { cleanupError = it.toString() }
        val result = cleanup.finish("task_failed") { error("device close failed") }
        val steps = listOf(done, failed)
        val state = TaskState(
            phase = TaskPhase.FAILED, errorCode = result, steps = steps, cleanupUnconfirmed = cleanupError != null,
        )
        val saved = record.copy(result = result, steps = steps, cleanup = cleanupError)
        val restored = checkNotNull(RunRecord.decode(saved.encode()))
        assertEquals("task_failed", state.errorCode)
        assertEquals("task_failed", restored.result)
        assertEquals("cleanup_pending", state.noticeCode)
        assertEquals("cleanup_pending", restored.noticeCode)
        assertEquals(RunNotice.FAILED, state.runNotice)
        assertEquals(RunNotice.FAILED, restored.runNotice(busy = false))
        assertEquals(0, state.failedStepCount)
        assertEquals(0, restored.failedStepCount)
        assertEquals("disconnected", state.copy(errorCode = "disconnected").noticeCode)
    }

    @Test fun missingStepsAndSkippedStepsDoNotCountAsPartialCompletion() {
        for (steps in listOf(
            emptyList(), listOf(done), listOf(failed),
            listOf(failed, done.copy(status = StepStatus.DISABLED), done.copy(status = StepStatus.PENDING)),
        )) {
            val state = TaskState(phase = TaskPhase.FAILED, errorCode = "task_failed", steps = steps)
            assertEquals(RunNotice.FAILED, state.runNotice)
            assertEquals(state.runNotice, record.copy(result = "task_failed", steps = steps).runNotice(busy = false))
        }
    }

    @Test fun inProgressIsDistinctFromAnInterruptedRecord() {
        for (phase in listOf(TaskPhase.IDLE, TaskPhase.RUNNING, TaskPhase.STOPPING, TaskPhase.CLEANING)) {
            assertNull(TaskState(phase = phase, steps = listOf(done, failed)).runNotice)
        }
        for (status in listOf(StepStatus.PENDING, StepStatus.DISABLED, StepStatus.RUNNING)) {
            assertNull(status.resultLevel)
        }
        assertNull(record.runNotice(busy = true))
        assertEquals(RunNotice.UNFINISHED, record.runNotice(busy = false))
        assertEquals(NoticeLevel.ERROR, RunNotice.UNFINISHED.level)
    }
}
