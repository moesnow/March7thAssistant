package top.m7a.schedule

import android.content.Context
import kotlinx.coroutines.flow.StateFlow

/** 定时任务统一入口：策略读写、闹钟注册、保活同步。 */
class ScheduleManager private constructor(context: Context) {
    private val appContext = context.applicationContext
    val store = ScheduleStore.get(appContext)
    val alarm = ScheduleAlarmManager(appContext)
    val logger = ScheduleTriggerLogger(appContext)

    val strategies: StateFlow<List<ScheduleStrategy>> = store.strategies

    fun add(strategy: ScheduleStrategy) {
        store.add(strategy)
        alarm.cancel(strategy.id)
        if (strategy.enabled) alarm.scheduleNext(strategy)
        syncKeepAlive()
    }

    fun update(strategy: ScheduleStrategy) {
        store.update(strategy)
        alarm.cancel(strategy.id)
        if (strategy.enabled) alarm.scheduleNext(strategy)
        syncKeepAlive()
    }

    fun remove(strategyId: String) {
        alarm.cancel(strategyId)
        store.remove(strategyId)
        syncKeepAlive()
    }

    fun setEnabled(strategyId: String, enabled: Boolean) {
        store.setEnabled(strategyId, enabled)
        val strategy = store.get(strategyId)
        if (strategy != null) {
            if (enabled) alarm.scheduleNext(strategy) else alarm.cancel(strategyId)
        }
        syncKeepAlive()
    }

    fun recordExecution(
        strategyId: String,
        result: ExecutionResult,
        message: String? = null,
        executedAt: Long = System.currentTimeMillis(),
    ) {
        store.recordResult(strategyId, result, message, executedAt)
    }

    fun rescheduleAll() {
        alarm.rescheduleAll(store.all())
    }

    fun syncKeepAlive() {
        ScheduleKeeper.sync(appContext)
    }

    /** 回到前台或系统设置返回后：重排闹钟并同步保活服务。 */
    fun syncAll() {
        rescheduleAll()
        syncKeepAlive()
    }

    fun computeNextTrigger(strategy: ScheduleStrategy) = alarm.computeNextTrigger(strategy)

    fun canScheduleExact(): Boolean = alarm.canScheduleExact()

    companion object {
        @Volatile
        private var instance: ScheduleManager? = null

        fun get(context: Context): ScheduleManager = instance ?: synchronized(this) {
            instance ?: ScheduleManager(context).also { instance = it }
        }
    }
}
