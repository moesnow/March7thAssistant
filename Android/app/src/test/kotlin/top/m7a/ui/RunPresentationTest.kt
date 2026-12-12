package top.m7a.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Test
import top.m7a.GameClient
import top.m7a.Privilege
import top.m7a.RunRecord
import top.m7a.ServiceState
import top.m7a.StepId
import top.m7a.TaskConfig
import top.m7a.TaskId
import top.m7a.TaskPhase
import top.m7a.TaskState
import top.m7a.finished
import top.m7a.onStepEvent
import top.m7a.plannedSteps
import top.m7a.withUpdatedConfig

class RunPresentationTest {
    private val record = RunRecord("run", TaskId.ROUTINE, Privilege.SHIZUKU, GameClient.CN, 1_000, "test", "test")

    @Test fun collapsedThemeShortcutPreservesTheRunResultIcon() {
        for (result in RunNotice.entries) {
            assertSame(result.name, result.level.icon, collapsedHeroIcon(result.level.icon))
        }
        assertSame(M7Icons.Palette, collapsedHeroIcon(null))
    }

    @Test fun selectingTheNextTaskDoesNotRenameTheLastResult() {
        val state = TaskState(phase = TaskPhase.SUCCEEDED, resultTask = TaskId.ROUTINE).copy(task = TaskId.POWER)
        assertEquals(TaskId.POWER, state.task)
        assertEquals(TaskId.ROUTINE, state.runTask)
        assertEquals(RunNotice.COMPLETED, state.runNotice)
    }

    @Test fun resolvingAStartupFailureReleasesTheOldTaskName() {
        val state = TaskState(
            task = TaskId.DAILY, resultTask = TaskId.ROUTINE, phase = TaskPhase.FAILED,
            errorCode = "game_client_other", installedClients = setOf(GameClient.GLOBAL),
        )
        assertEquals(RunNotice.FAILED, state.runNotice)
        assertEquals(TaskId.ROUTINE, state.runTask)
        val resolved = state.withUpdatedConfig(state.config.copy(gameClient = GameClient.GLOBAL))
        assertNull(resolved.runNotice)
        assertEquals(TaskId.DAILY, resolved.runTask)
    }

    @Test fun recoveryAfterProcessExitDoesNotShowTheIncompleteRecordAsRunning() {
        val state = TaskState(phase = TaskPhase.FAILED, errorCode = "interrupted", service = ServiceState.RECOVERING)
        val saved = checkNotNull(RunRecord.decode(record.encode()))
        assertFalse(state.runActive)
        assertEquals(RunNotice.UNFINISHED, saved.runNotice(state.runActive))
        assertNull(saved.runNotice(TaskState(phase = TaskPhase.RUNNING).runActive))
    }

    @Test fun skippedAndUnstartedStepsDoNotCountAsSuccessfulOrFailed() {
        val steps = plannedSteps(TaskId.ROUTINE, TaskConfig(buildTarget = false), today = 1)
            .onStepEvent(StepId.BUILD_TARGET.pythonName, "started", null)
            .onStepEvent(StepId.BUILD_TARGET.pythonName, "succeeded", null)
            .onStepEvent(StepId.REWARDS.pythonName, "started", null)
            .onStepEvent(StepId.REWARDS.pythonName, "failed", null)
        val failed = record.copy(result = "task_failed", steps = steps.finished("task_failed"))
        assertEquals(RunNotice.FAILED, failed.runNotice(busy = false))
        assertEquals(1, failed.failedStepCount)

        val mixed = steps.onStepEvent(StepId.DAILY.pythonName, "started", null)
            .onStepEvent(StepId.DAILY.pythonName, "succeeded", null)
        val partial = failed.copy(steps = mixed.finished("task_failed"))
        assertEquals(RunNotice.PARTIAL, partial.runNotice(busy = false))
        assertEquals(1, partial.failedStepCount)
    }
}
