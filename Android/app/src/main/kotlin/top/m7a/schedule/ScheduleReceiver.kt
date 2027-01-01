package top.m7a.schedule

import android.app.AlarmManager
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch

/** 接收定时触发并启动 ScheduleExecutionService。 */
class ScheduleReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != ScheduleAlarmManager.ACTION_SCHEDULE_TRIGGER) return

        val strategyId = intent.getStringExtra(ScheduleAlarmManager.EXTRA_STRATEGY_ID) ?: return
        val scheduledTime = intent.getLongExtra(ScheduleAlarmManager.EXTRA_SCHEDULED_TIME, 0L)

        val serviceIntent = Intent(context, ScheduleExecutionService::class.java).apply {
            action = ScheduleAlarmManager.ACTION_SCHEDULE_TRIGGER
            putExtra(ScheduleAlarmManager.EXTRA_STRATEGY_ID, strategyId)
            putExtra(ScheduleAlarmManager.EXTRA_SCHEDULED_TIME, scheduledTime)
            putExtra(
                ScheduleAlarmManager.EXTRA_UNLOCK_RETRY_COUNT,
                intent.getIntExtra(ScheduleAlarmManager.EXTRA_UNLOCK_RETRY_COUNT, 0),
            )
        }

        // onStartCommand 与 onReceive 同在主线程，返回前 Service 拿不到自己的锁，
        // 故接力锁不在成功路径释放，只靠 10 秒超时兜底。
        val handoffWakeLock = ScheduleWakeLock.acquire(context, 10_000L)
        try {
            ContextCompat.startForegroundService(context, serviceIntent)
        } catch (e: Exception) {
            // 服务未启动也要续排，包含系统拒绝启动与权限异常。
            val pendingResult = goAsync()
            CoroutineScope(SupervisorJob() + Dispatchers.IO).launch {
                try {
                    val manager = ScheduleManager.get(context)
                    val strategy = manager.store.get(strategyId)
                    if (strategy != null && strategy.enabled) {
                        manager.alarm.scheduleNext(strategy, scheduledTime)
                        val message = "前台服务启动失败：${e.message ?: e.javaClass.simpleName}"
                        manager.logger.writeClosed(
                            strategyId, strategy.name, scheduledTime,
                            ExecutionResult.FAILED_START, message, "",
                        )
                        manager.recordExecution(strategyId, ExecutionResult.FAILED_START, message)
                    }
                } finally {
                    ScheduleWakeLock.release(handoffWakeLock)
                    pendingResult.finish()
                }
            }
        }
    }
}

/** 设备重启或应用更新后恢复所有定时任务闹钟与保活服务。 */
class BootReceiver : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        if (intent.action != Intent.ACTION_BOOT_COMPLETED
            && intent.action != Intent.ACTION_MY_PACKAGE_REPLACED
            && intent.action != AlarmManager.ACTION_SCHEDULE_EXACT_ALARM_PERMISSION_STATE_CHANGED
        ) return
        val pendingResult = goAsync()
        CoroutineScope(SupervisorJob() + Dispatchers.IO).launch {
            try {
                val manager = ScheduleManager.get(context)
                manager.rescheduleAll()
                manager.syncKeepAlive()
            } finally {
                pendingResult.finish()
            }
        }
    }
}
