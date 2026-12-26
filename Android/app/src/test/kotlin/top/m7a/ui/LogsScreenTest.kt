package top.m7a.ui

import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test
import top.m7a.GameClient
import top.m7a.Privilege
import top.m7a.RunRecord
import top.m7a.ServiceState
import top.m7a.TaskId
import top.m7a.TaskPhase
import top.m7a.TaskState

class LogsScreenTest {
    private fun record(result: String? = "task_failed") = RunRecord(
        "run-1", TaskId.ROUTINE, Privilege.SHIZUKU, GameClient.CN, 1_000, "v2026.12.2",
        "v2026.12.2 · Redmi Note 7 · Android 17（API 37）· Shizuku · 官服",
        finishedAt = if (result == null) null else 2_000,
        result = result,
    )

    @Test
    fun runEnvironmentShowsOnlyWhenFailedAndHidesWhenANewTaskStarts() {
        assertFalse(shouldShowRunEnvironment(TaskState(), null))
        assertFalse(shouldShowRunEnvironment(TaskState(phase = TaskPhase.SUCCEEDED), record("success")))
        assertFalse(shouldShowRunEnvironment(TaskState(phase = TaskPhase.STOPPED), record("stopped")))
        // 任务刚成功或刚停止、RunRecord 还没落盘更新前，也不要闪一下环境信息。
        assertFalse(shouldShowRunEnvironment(TaskState(phase = TaskPhase.SUCCEEDED), record(null)))
        assertFalse(shouldShowRunEnvironment(TaskState(phase = TaskPhase.STOPPED), record(null)))

        val failed = record("task_failed")
        assertTrue(shouldShowRunEnvironment(TaskState(phase = TaskPhase.FAILED, errorCode = "task_failed"), failed))
        // 出错后重启 App，未开始新任务前仍展示上一轮失败的日志与环境信息。
        assertTrue(shouldShowRunEnvironment(TaskState(phase = TaskPhase.IDLE), failed))
        assertTrue(shouldShowRunEnvironment(TaskState(phase = TaskPhase.IDLE), record(null)))
        assertFalse(shouldShowRunEnvironment(TaskState(phase = TaskPhase.IDLE), record("success")))
        assertFalse(shouldShowRunEnvironment(TaskState(phase = TaskPhase.IDLE), record("stopped")))

        // 停下来等用户处理不是出错，不用截图反馈。
        val waiting = "dreamland_epilogue_walk"
        assertFalse(shouldShowRunEnvironment(TaskState(phase = TaskPhase.FAILED, errorCode = waiting), record(waiting)))
        assertFalse(shouldShowRunEnvironment(TaskState(phase = TaskPhase.IDLE), record(waiting)))

        // 用户重新启动新任务（或正在恢复中）立刻隐藏，哪怕上一轮失败的记录还没被覆盖。
        for (phase in listOf(
            TaskPhase.PREPARING, TaskPhase.WAITING_FOR_GAME, TaskPhase.RUNNING, TaskPhase.STOPPING, TaskPhase.CLEANING,
        )) {
            assertFalse(phase.name, shouldShowRunEnvironment(TaskState(phase = phase), failed))
        }
        assertFalse(
            shouldShowRunEnvironment(
                TaskState(service = ServiceState.RECOVERING, phase = TaskPhase.FAILED, errorCode = "interrupted"),
                record(null),
            )
        )
    }
}
