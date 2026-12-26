package top.m7a.schedule

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.os.IBinder
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import top.m7a.R
import top.m7a.tr
import java.time.ZoneId
import java.time.format.DateTimeFormatter

/**
 * 定时任务的常驻前台服务保活。
 *
 * 取代原项目的无障碍保活：只要还有启用的定时策略就保持一个低优先级常驻通知，
 * 让进程在后台不容易被系统回收，到点由精确闹钟拉起执行服务。
 */
class ScheduleKeepAliveService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val notifications by lazy { getSystemService(NotificationManager::class.java) }
    private var started = false

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        ensureChannel()
        val notification = buildNotification(emptyList())
        val foreground = runCatching { startForeground(NOTIFICATION_ID, notification) }.isSuccess
        if (!foreground) {
            stopSelf()
            return START_NOT_STICKY
        }
        ScheduleKeeper.markRunning(true)
        if (started) return START_STICKY
        started = true
        val manager = ScheduleManager.get(this)
        scope.launch {
            manager.strategies.collect { strategies ->
                val enabled = strategies.filter { it.enabled }
                if (enabled.isEmpty()) {
                    stopSelf()
                    return@collect
                }
                notifications.notify(NOTIFICATION_ID, buildNotification(enabled))
            }
        }
        return START_STICKY
    }

    override fun onDestroy() {
        ScheduleKeeper.markRunning(false)
        scope.cancel()
        super.onDestroy()
    }

    private fun ensureChannel() {
        notifications.createNotificationChannel(
            NotificationChannel(CHANNEL, tr(R.string.notification_channel_schedule), NotificationManager.IMPORTANCE_LOW)
        )
    }

    private fun buildNotification(enabled: List<ScheduleStrategy>): Notification {
        val text = if (enabled.isEmpty()) {
            tr(R.string.notification_schedule_keepalive_title)
        } else {
            val next = enabled.mapNotNull { strategy ->
                ScheduleManager.get(this).computeNextTrigger(strategy)?.toInstant()?.toEpochMilli()
            }.minOrNull()
            val lines = buildList {
                add(tr(R.string.notification_schedule_keepalive_text, enabled.size))
                if (next != null) {
                    val formatted = java.time.Instant.ofEpochMilli(next)
                        .atZone(ZoneId.systemDefault())
                        .format(NEXT_FORMAT)
                    add(tr(R.string.notification_schedule_keepalive_next, formatted))
                }
            }
            lines.joinToString("\n")
        }
        return Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_task)
            .setContentTitle(tr(R.string.notification_schedule_keepalive_title))
            .setContentText(text.lineSequence().firstOrNull() ?: "")
            .setStyle(Notification.BigTextStyle().bigText(text))
            .setContentIntent(mainActivityPendingIntent(this))
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .build()
    }

    companion object {
        private const val CHANNEL = "schedule_keepalive"
        private const val NOTIFICATION_ID = 9003
        private val NEXT_FORMAT: DateTimeFormatter = DateTimeFormatter.ofPattern("MM-dd HH:mm")
    }
}

/** 保活服务的开关与运行状态。 */
object ScheduleKeeper {
    private val _running = MutableStateFlow(false)
    val running: StateFlow<Boolean> = _running.asStateFlow()

    internal fun markRunning(value: Boolean) {
        _running.value = value
    }

    fun sync(context: Context) {
        val manager = ScheduleManager.get(context)
        val hasEnabled = manager.strategies.value.any { it.enabled }
        val intent = Intent(context, ScheduleKeepAliveService::class.java)
        if (hasEnabled) {
            runCatching { ContextCompat.startForegroundService(context, intent) }
        } else {
            runCatching { context.stopService(intent) }
            _running.value = false
        }
    }
}
