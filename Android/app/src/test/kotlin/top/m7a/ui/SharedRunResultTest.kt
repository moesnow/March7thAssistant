package top.m7a.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertSame
import org.junit.Test
import top.m7a.ActiveTaskMarker
import top.m7a.GameClient
import top.m7a.Privilege
import top.m7a.RunRecord
import top.m7a.StepId
import top.m7a.StepResult
import top.m7a.StepStatus
import top.m7a.TaskCleanup
import top.m7a.TaskId
import top.m7a.TaskPhase
import top.m7a.TaskState
import top.m7a.onStepEvent
import top.m7a.withActiveMarker
import top.m7a.withRunResult

class SharedRunResultTest {
    private val icons = mapOf(
        "check" to M7Icons.CheckCircle, "triangle" to M7Icons.Warning,
        "alert" to M7Icons.Error, "info" to M7Icons.Info, "dash" to M7Icons.Remove,
    )
    private val started = RunRecord("run", TaskId.ROUTINE, Privilege.SHIZUKU, GameClient.CN, 1_000, "test", "test")

    @Test fun currentTaskAndSavedRecordMatchDesktopScenarios() {
        val rows = requireNotNull(javaClass.getResourceAsStream("/ui-run-result-cases.tsv"))
            .bufferedReader().use { it.readLines() }
        val fields = rows.first().split('\t')
        for (row in rows.drop(1)) {
            val case = fields.zip(row.split('\t')).toMap()
            val name = case.getValue("scenario")
            val (state, saved) = if (case["android"] == "restart") {
                // 进程中断时没有结束回调，磁盘只有开始记录和运行标记。
                val marker = ActiveTaskMarker.decode(ActiveTaskMarker(started.privilege, started.id).encode())
                val record = checkNotNull(RunRecord.decode(started.encode()))
                val restored = TaskState(task = TaskId.POWER).withActiveMarker(marker, record)
                assertEquals(name, "interrupted", restored.errorCode)
                assertEquals(name, started.task, restored.runTask)
                assertEquals(name, RunNotice.UNFINISHED, record.runNotice(busy = false))
                restored to record
            } else finish(case)
            val expectedSteps = case.getValue("step_icons").split(',').filter { it != "-" }
            for (notice in listOf(state.runNotice, saved.runNotice(busy = false))) {
                assertEquals(name, NoticeLevel.valueOf(case.getValue("level")), notice?.level)
                assertSame(name, icons.getValue(case.getValue("icon")), notice?.level?.icon)
            }
            assertEquals(name, expectedSteps.map(icons::getValue), state.steps.map { it.status.resultIcon })
            val levels = expectedSteps.map {
                when (it) {
                    "check" -> NoticeLevel.SUCCESS
                    "alert" -> NoticeLevel.ERROR
                    "info" -> NoticeLevel.INFO
                    "dash" -> null
                    else -> error("Unexpected step icon $it")
                }
            }
            assertEquals(name, levels, state.steps.map { it.status.resultLevel })
            assertEquals(name, state.steps, saved.steps)
        }
    }

    private fun finish(case: Map<String, String>): Pair<TaskState, RunRecord> {
        val events = case.getValue("steps").split(',').filter { it != "-" }.map(StepStatus::valueOf)
        val ids = listOf(StepId.POWER, StepId.REWARDS, StepId.DAILY)
        var steps = events.mapIndexed { index, event ->
            val id = ids[index]
            StepResult(id, id.pythonName, if (event == StepStatus.DISABLED) event else StepStatus.PENDING)
        }
        for ((index, event) in events.withIndex()) {
            if (event == StepStatus.PENDING) continue
            val name = ids[index].pythonName
            steps = steps.onStepEvent(name, "started", null)
            if (event != StepStatus.RUNNING) {
                steps = steps.onStepEvent(name, if (event == StepStatus.FAILED) "failed" else "succeeded", null)
            }
        }
        var error: String? = null
        val cleanup = TaskCleanup { error = it.message }
        val code = cleanup.finish(case.getValue("android")) {
            if (case["cleanup"] == "pending") throw IllegalStateException("device close failed")
        }
        val state = TaskState(phase = TaskPhase.CLEANING, steps = steps).withRunResult(code, !cleanup.confirmed, null)
        val record = started.copy(finishedAt = 2_000, result = code, cleanup = error, steps = state.steps)
        val saved = checkNotNull(RunRecord.decode(record.encode()))
        assertEquals(case["scenario"], state.runNotice, saved.runNotice(busy = false))
        if (error != null) assertEquals(case["scenario"], "cleanup_pending", state.noticeCode)
        assertEquals(case["scenario"], code, saved.result)
        return state to saved
    }
}
