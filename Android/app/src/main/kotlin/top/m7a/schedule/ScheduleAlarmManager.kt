package top.m7a.schedule

import android.app.AlarmManager
import android.app.PendingIntent
import android.content.Context
import android.content.Intent
import android.os.Build
import java.time.Instant
import java.time.ZoneId
import java.time.ZonedDateTime

class ScheduleAlarmManager(private val context: Context) {
    private val alarmManager = context.getSystemService(Context.ALARM_SERVICE) as AlarmManager
    private val showIntent: PendingIntent by lazy { mainActivityPendingIntent(context) }

    /** 按设定时间注册下一个闹钟，后台倒计时在触发后开始。 */
    fun scheduleNext(strategy: ScheduleStrategy, afterEpochMs: Long = 0L): Boolean {
        if (!strategy.enabled) return false
        val nextTrigger = computeNextTrigger(strategy, afterEpochMs) ?: return false
        val scheduledTimeMs = nextTrigger.toInstant().toEpochMilli()
        return register(strategy.id, scheduledTimeMs, scheduledTimeMs)
    }

    /** 解锁锁屏失败后，5 分钟后再试一次；[retryCount] 为第几次重试（1 起）。与常规触发分开，不覆盖常规闹钟。 */
    fun scheduleUnlockRetry(strategyId: String, scheduledTimeMs: Long, retryCount: Int): Boolean = register(
        strategyId,
        scheduledTimeMs,
        System.currentTimeMillis() + UNLOCK_RETRY_DELAY_MS,
        kind = KIND_UNLOCK_RETRY,
        retryCount = retryCount,
    )

    private fun register(
        strategyId: String,
        scheduledTimeMs: Long,
        triggerMs: Long,
        kind: Int = KIND_REGULAR,
        retryCount: Int = 0,
    ): Boolean {
        if (!canScheduleExact()) return false
        return try {
            // setAlarmClock 强制脱 Doze 准时投递，代价是状态栏常驻闹钟图标。
            alarmManager.setAlarmClock(
                AlarmManager.AlarmClockInfo(triggerMs, showIntent),
                buildPendingIntent(strategyId, scheduledTimeMs, kind, retryCount),
            )
            true
        } catch (_: SecurityException) {
            false
        }
    }

    fun cancel(strategyId: String) {
        for (kind in listOf(KIND_REGULAR, KIND_UNLOCK_RETRY)) {
            val pendingIntent = buildPendingIntent(strategyId, 0L, kind = kind)
            alarmManager.cancel(pendingIntent)
            pendingIntent.cancel()
        }
    }

    /** API 31 起注册精确闹钟前须检查授权。 */
    fun canScheduleExact(): Boolean {
        val granted = Build.VERSION.SDK_INT < Build.VERSION_CODES.S || alarmManager.canScheduleExactAlarms()
        return ExactAlarmSettings.isAllowed(Build.VERSION.SDK_INT, granted)
    }

    /** 先撤后立：禁用与删除都会留下孤儿闹钟，重排时必须把已启用的整批过一遍。 */
    fun rescheduleAll(strategies: List<ScheduleStrategy>) {
        strategies.forEach { strategy ->
            cancel(strategy.id)
            if (strategy.enabled) scheduleNext(strategy)
        }
    }

    fun computeNextTrigger(strategy: ScheduleStrategy, afterEpochMs: Long = 0L): ZonedDateTime? =
        when (strategy.scheduleType) {
            ScheduleType.FIXED_TIME -> computeNextFixedTime(strategy, afterEpochMs)
            ScheduleType.INTERVAL -> computeNextInterval(strategy, afterEpochMs)
        }

    /** 扫描未来 7 天，匹配 dayOfWeek + executionTimes。 */
    private fun computeNextFixedTime(strategy: ScheduleStrategy, afterEpochMs: Long): ZonedDateTime? {
        if (strategy.daysOfWeek.isEmpty() || strategy.executionTimes.isEmpty()) return null
        val zone = ZoneId.systemDefault()
        val now = ZonedDateTime.now(zone)
        val baseline = if (afterEpochMs > 0L) {
            maxOf(now, Instant.ofEpochMilli(afterEpochMs).atZone(zone))
        } else {
            now
        }
        for (dayOffset in 0..7) {
            val candidate = baseline.toLocalDate().plusDays(dayOffset.toLong())
            if (candidate.dayOfWeek !in strategy.daysOfWeek) continue
            for (time in strategy.executionTimes) {
                val trigger = ZonedDateTime.of(candidate, time, zone)
                if (trigger.isAfter(baseline)) return trigger
            }
        }
        return null
    }

    /** 从 startTimeMs 起，每隔 intervalMinutes 触发一次。 */
    private fun computeNextInterval(strategy: ScheduleStrategy, afterEpochMs: Long): ZonedDateTime? {
        val startMs = strategy.startTimeMs ?: return null
        val intervalMs = (strategy.intervalMinutes ?: return null) * 60_000L
        if (intervalMs <= 0) return null
        val now = System.currentTimeMillis()
        val baseline = maxOf(now, afterEpochMs)
        val nextMs = if (startMs > baseline) {
            startMs
        } else {
            val elapsed = baseline - startMs
            val n = elapsed / intervalMs + 1
            startMs + n * intervalMs
        }
        return Instant.ofEpochMilli(nextMs).atZone(ZoneId.systemDefault())
    }

    private fun buildPendingIntent(
        strategyId: String,
        scheduledTimeMs: Long,
        kind: Int = KIND_REGULAR,
        retryCount: Int = 0,
    ): PendingIntent {
        val intent = Intent(context, ScheduleReceiver::class.java).apply {
            action = ACTION_SCHEDULE_TRIGGER
            putExtra(EXTRA_STRATEGY_ID, strategyId)
            putExtra(EXTRA_SCHEDULED_TIME, scheduledTimeMs)
            putExtra(EXTRA_UNLOCK_RETRY_COUNT, if (kind == KIND_UNLOCK_RETRY) retryCount else 0)
        }
        return PendingIntent.getBroadcast(
            context,
            requestCode(strategyId, kind),
            intent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
    }

    private fun requestCode(strategyId: String, kind: Int): Int {
        val suffix = if (kind == KIND_UNLOCK_RETRY) ":unlock-retry" else ""
        return (strategyId + suffix).hashCode() and 0x7FFFFFFF
    }

    companion object {
        const val ACTION_SCHEDULE_TRIGGER = "top.m7a.action.SCHEDULE_TRIGGER"
        const val EXTRA_STRATEGY_ID = "strategy_id"
        const val EXTRA_SCHEDULED_TIME = "scheduled_time"
        const val EXTRA_UNLOCK_RETRY_COUNT = "unlock_retry_count"

        private const val KIND_REGULAR = 0
        private const val KIND_UNLOCK_RETRY = 1
        private const val UNLOCK_RETRY_DELAY_MS = 5 * 60_000L
    }
}
