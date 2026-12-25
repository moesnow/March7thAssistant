package top.m7a.ui

import androidx.compose.ui.graphics.vector.ImageVector
import top.m7a.HandOff
import top.m7a.R
import top.m7a.RunRecord
import top.m7a.ServiceState
import top.m7a.StepResult
import top.m7a.StepStatus
import top.m7a.TaskId
import top.m7a.TaskPhase
import top.m7a.TaskState

/** 本轮结果在首页、状态页、日志页和反馈记录中共用同一套含义。 */
internal enum class RunNotice(val pill: Int, event: NoticeEvent) {
    COMPLETED(R.string.pill_done, NoticeEvent.COMPLETED),
    STOPPED(R.string.pill_stopped, NoticeEvent.USER_STOPPED),
    PARTIAL(R.string.pill_partial, NoticeEvent.PARTIAL),
    /** 停在要用户自己处理的地方，不算出错，见 [HandOff]。 */
    HANDOFF(R.string.pill_handoff, NoticeEvent.PARTIAL),
    FAILED(R.string.pill_failed, NoticeEvent.FAILED),
    UNFINISHED(R.string.feedback_run_unfinished, NoticeEvent.FAILED);

    val level = event.level
}

/** TaskCleanup 会保留先发生的任务错误。收尾未确认时，界面不能只提示有步骤失败。 */
private fun noticeCode(code: String?, cleanupUnconfirmed: Boolean): String? =
    if (code == "task_failed" && cleanupUnconfirmed) "cleanup_pending" else code

internal val TaskState.noticeCode: String?
    get() = noticeCode(errorCode, cleanupUnconfirmed)

internal val RunRecord.noticeCode: String?
    get() = noticeCode(result, cleanup != null)

/** 上次运行无法与记录匹配时，不能把当前选中的任务当成上次运行的任务。 */
internal val TaskState.runTask: TaskId?
    get() = resultTask ?: task.takeUnless { errorCode == "interrupted" }

internal val TaskState.runTaskTitle: Int
    get() = runTask?.title ?: R.string.status_unknown_task

/** 恢复上一轮的音频时界面也会忙，但该轮任务已不在执行。 */
internal val TaskState.runActive: Boolean
    get() = busy && service != ServiceState.RECOVERING

/** 仅统计由步骤失败导致的未完成，断连、收尾失败等需优先显示整轮异常。 */
private fun failedStepCount(code: String?, steps: List<StepResult>): Int =
    if (code == "task_failed") steps.count { it.status == StepStatus.FAILED } else 0

internal val TaskState.failedStepCount: Int
    get() = failedStepCount(noticeCode, steps)

internal val RunRecord.failedStepCount: Int
    get() = failedStepCount(noticeCode, steps)

private fun failureNotice(code: String?, steps: List<StepResult>): RunNotice = when {
    HandOff.of(code) != null -> RunNotice.HANDOFF
    failedStepCount(code, steps) > 0 && steps.any { it.status == StepStatus.DONE } -> RunNotice.PARTIAL
    else -> RunNotice.FAILED
}

internal val TaskState.runNotice: RunNotice?
    get() = when (phase) {
        TaskPhase.SUCCEEDED -> RunNotice.COMPLETED
        TaskPhase.STOPPED -> RunNotice.STOPPED
        TaskPhase.FAILED -> failureNotice(noticeCode, steps)
        else -> null
    }

internal fun RunRecord.runNotice(busy: Boolean): RunNotice? = when (val code = noticeCode) {
    null -> if (busy) null else RunNotice.UNFINISHED
    "success" -> RunNotice.COMPLETED
    "stopped" -> RunNotice.STOPPED
    else -> failureNotice(code, steps)
}

/** 步骤按自身结果显示，不能跟着整轮的「部分完成」降为警告。 */
internal val StepStatus.resultLevel: NoticeLevel?
    get() = when (this) {
        StepStatus.DONE -> NoticeEvent.COMPLETED.level
        StepStatus.FAILED -> NoticeEvent.FAILED.level
        StepStatus.STOPPED -> NoticeEvent.USER_STOPPED.level
        StepStatus.RUNNING, StepStatus.PENDING, StepStatus.DISABLED -> null
    }

internal val StepStatus.resultIcon: ImageVector
    get() = resultLevel?.icon ?: if (this == StepStatus.RUNNING) M7Icons.Play else M7Icons.Remove
