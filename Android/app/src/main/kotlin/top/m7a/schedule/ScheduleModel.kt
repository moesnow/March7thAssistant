package top.m7a.schedule

import top.m7a.TaskId
import java.time.DayOfWeek
import java.time.LocalTime
import java.util.UUID

enum class ScheduleType {
    /** 固定星期 + 时刻 */
    FIXED_TIME,

    /** 指定开始时间 + 间隔周期 */
    INTERVAL,
}

enum class ExecutionResult {
    STARTED,
    FAILED_VALIDATION,
    FAILED_START,
    SKIPPED_BUSY,
    SKIPPED_LOCKED,
    CANCELLED,
}

data class ScheduleStrategy(
    val id: String = UUID.randomUUID().toString(),
    val name: String,
    val enabled: Boolean = true,
    val scheduleType: ScheduleType = ScheduleType.FIXED_TIME,
    /** ISO 值：1=周一 … 7=周日 */
    val daysOfWeek: Set<DayOfWeek> = emptySet(),
    /** 每日触发时刻，已排序 */
    val executionTimes: List<LocalTime> = emptyList(),
    /** [INTERVAL] 首次执行的绝对时间（epoch ms） */
    val startTimeMs: Long? = null,
    /** [INTERVAL] 执行间隔（分钟） */
    val intervalMinutes: Int? = null,
    /** 到点后执行的任务 */
    val task: TaskId = TaskId.ROUTINE,
    /** 有任务在跑时强制停再启 */
    val forceStart: Boolean = false,
    /** 解锁锁屏失败后，每隔 5 分钟重试一次的最大次数（0-10） */
    val unlockRetryCount: Int = 0,
    /** 任务执行期间显示低亮度屏保（需要悬浮窗权限） */
    val autoScreenSaver: Boolean = false,
    /** 任务结束后自动熄屏 */
    val autoSleepAfterTask: Boolean = false,
    val createdAt: Long = System.currentTimeMillis(),
    val lastExecutedAt: Long? = null,
    val lastResult: ExecutionResult? = null,
    val lastResultMessage: String? = null,
)

/** 定时任务「调度环境检查」的纯推导逻辑，列表页健康卡与编辑页保存向导共用。 */
enum class ScheduleHealthIssue {
    /** 当前启动方式（Shizuku / Root / 网页版云游戏）未就绪 */
    BACKEND,

    /** 未忽略电池优化：后台触发可能被系统延迟或拦截 */
    BATTERY,

    /** 精确闹钟未允许，授权后恢复调度 */
    EXACT_ALARM,

    /** 通知权限未授予：定时执行与失败提醒的通知不可见 */
    NOTIFICATION,

    /** 已启用的策略开启屏保，但未授予悬浮窗权限 */
    OVERLAY,

    /** 定时任务使用前台服务保活，但保活服务未运行 */
    KEEP_ALIVE,
}

data class ScheduleHealthSnapshot(
    val backendGranted: Boolean,
    val batteryWhitelist: Boolean,
    val notification: Boolean,
    val exactAlarmAllowed: Boolean,
    val keepAliveGranted: Boolean,
    /** 是否存在启用的定时策略 */
    val keepAliveNeeded: Boolean,
    /** 是否已授予悬浮窗权限 */
    val overlayAllowed: Boolean = true,
    /** 是否有启用的策略开启运行期间屏保 */
    val overlayNeeded: Boolean = false,
)

object ScheduleHealthLogic {

    fun keepAliveNeeded(strategies: List<ScheduleStrategy>): Boolean = strategies.any { it.enabled }

    fun overlayNeeded(strategies: List<ScheduleStrategy>): Boolean =
        strategies.any { it.enabled && it.autoScreenSaver }

    /** 推导未通过项；空列表 = 全部通过（健康卡应隐藏、向导无需弹出） */
    fun failingIssues(snapshot: ScheduleHealthSnapshot): List<ScheduleHealthIssue> = buildList {
        if (!snapshot.backendGranted) add(ScheduleHealthIssue.BACKEND)
        if (!snapshot.batteryWhitelist) add(ScheduleHealthIssue.BATTERY)
        if (!snapshot.exactAlarmAllowed) add(ScheduleHealthIssue.EXACT_ALARM)
        if (!snapshot.notification) add(ScheduleHealthIssue.NOTIFICATION)
        if (snapshot.overlayNeeded && !snapshot.overlayAllowed) add(ScheduleHealthIssue.OVERLAY)
        if (snapshot.keepAliveNeeded && !snapshot.keepAliveGranted) add(ScheduleHealthIssue.KEEP_ALIVE)
    }

    /** 后端授权和前台保活都不适合在保存向导里当场处理，留给列表页健康卡 */
    fun wizardItems(snapshot: ScheduleHealthSnapshot): List<ScheduleHealthIssue> =
        failingIssues(snapshot).filterNot {
            it == ScheduleHealthIssue.BACKEND || it == ScheduleHealthIssue.KEEP_ALIVE
        }
}

object ScheduleRetryLogic {
    const val MAX_UNLOCK_RETRY = 10

    /** 当前已重试 [completedRetries] 次后，是否还应再排一次解锁重试。 */
    fun shouldRetryUnlock(completedRetries: Int, maxRetries: Int): Boolean =
        completedRetries < maxRetries.coerceIn(0, MAX_UNLOCK_RETRY)
}

sealed class TriggerLogEntry {
    data class Header(
        val strategyId: String,
        val strategyName: String,
        val scheduledTimeMs: Long,
        val actualTimeMs: Long,
        val runMode: String = "",
    ) : TriggerLogEntry()

    data class Log(
        val time: Long,
        val message: String,
    ) : TriggerLogEntry()

    data class Footer(
        val time: Long,
        val result: ExecutionResult,
        val message: String? = null,
    ) : TriggerLogEntry()
}
