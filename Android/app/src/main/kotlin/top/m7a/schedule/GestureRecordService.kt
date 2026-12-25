package top.m7a.schedule

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.os.IBinder
import top.m7a.R
import top.m7a.tr

/** 录制手势期间的前台服务，避免熄屏后进程被系统冻结。 */
class GestureRecordService : Service() {
    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val notifications = getSystemService(NotificationManager::class.java)
        notifications.createNotificationChannel(
            NotificationChannel(CHANNEL, tr(R.string.notification_channel_schedule), NotificationManager.IMPORTANCE_LOW)
        )
        val notification = Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_task)
            .setContentTitle(tr(R.string.schedule_unlock_gesture_title))
            .setContentText(tr(R.string.schedule_unlock_gesture_recording))
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .build()
        val started = runCatching { startForeground(NOTIFICATION_ID, notification) }.isSuccess
        if (!started) {
            stopSelf()
            return START_NOT_STICKY
        }
        return START_NOT_STICKY
    }

    companion object {
        private const val CHANNEL = "schedule_gesture_record"
        private const val NOTIFICATION_ID = 9004
    }
}
