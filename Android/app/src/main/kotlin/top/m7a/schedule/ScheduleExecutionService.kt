package top.m7a.schedule

import android.app.KeyguardManager
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.os.IBinder
import android.os.PowerManager
import android.os.SystemClock
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import top.m7a.PermissionState
import top.m7a.R
import top.m7a.RunMode
import top.m7a.ServiceState
import top.m7a.TaskController
import top.m7a.TaskPhase
import top.m7a.isSupportedIn
import top.m7a.tr

/** 定时触发前台服务：持锁校验环境并启动任务，随后记录触发日志与结果。 */
class ScheduleExecutionService : Service() {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    private val controller by lazy { TaskController.get(this) }
    private val manager by lazy { ScheduleManager.get(this) }
    private val notifications by lazy { getSystemService(NotificationManager::class.java) }
    private val screenSaver by lazy { ScheduleScreenSaver(this) }

    private var inFlight = 0
    private var latestStartId = 0
    private var foreground = false
    private val wakeLocks = mutableSetOf<PowerManager.WakeLock>()

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        latestStartId = startId
        val strategyId = intent?.getStringExtra(ScheduleAlarmManager.EXTRA_STRATEGY_ID)
        if (intent?.action != ScheduleAlarmManager.ACTION_SCHEDULE_TRIGGER || strategyId.isNullOrEmpty()) {
            stopIfIdle()
            return START_NOT_STICKY
        }

        ensureChannel()
        startAsForeground(buildPreparingNotification())

        val scheduledTime = intent.getLongExtra(ScheduleAlarmManager.EXTRA_SCHEDULED_TIME, 0L)
        val retryCount = intent.getIntExtra(ScheduleAlarmManager.EXTRA_UNLOCK_RETRY_COUNT, 0)
        // 在主线程初始化 TaskController，避免后台线程里首次注册 Shizuku 监听。
        controller.state.value.config.runMode
        val wakeLock = ScheduleWakeLock.acquire(this, STARTUP_WAKE_TIMEOUT_MS)
        wakeLocks.add(wakeLock)
        inFlight++
        scope.launch {
            try {
                withContext(Dispatchers.IO) { handle(strategyId, scheduledTime, retryCount) }
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                val message = "定时触发异常：${e.message ?: e.javaClass.simpleName}"
                manager.logger.writeClosed(
                    strategyId, strategyId, scheduledTime, ExecutionResult.FAILED_START, message, runMode(),
                )
                manager.recordExecution(strategyId, ExecutionResult.FAILED_START, message)
                notifyResult(strategyId, message)
            } finally {
                wakeLocks.remove(wakeLock)
                ScheduleWakeLock.release(wakeLock)
                inFlight--
                stopIfIdle()
            }
        }
        return START_NOT_STICKY
    }

    private suspend fun handle(
        strategyId: String,
        scheduledTimeMs: Long,
        retryCount: Int,
    ) {
        val strategy = manager.store.get(strategyId)
        if (strategy == null) {
            val message = getString(R.string.schedule_log_strategy_missing)
            manager.logger.writeClosed(
                strategyId, strategyId, scheduledTimeMs, ExecutionResult.FAILED_VALIDATION, message, runMode(),
            )
            return
        }
        if (!strategy.enabled) return

        // 先排下一次，避免本轮启动失败导致后续不再触发。
        // 解锁重试只补这一次触发，不动已经排好的常规闹钟。
        if (retryCount == 0) manager.alarm.scheduleNext(strategy, scheduledTimeMs)

        val session = manager.logger.open(strategyId, strategy.name, scheduledTimeMs, runMode())
        session.append(getString(R.string.schedule_log_received, strategy.name))
        var result = ExecutionResult.FAILED_START
        var message: String? = null
        var saverEngaged = false
        try {
            // 上次运行被中断时，TaskController 初始化会先做音频恢复；等它收尾再判断是否占用。
            if (controller.state.value.service == ServiceState.RECOVERING) {
                waitUntil(RECOVER_WAIT_TIMEOUT_MS) { controller.state.value.service != ServiceState.RECOVERING }
            }
            val snapshot = controller.state.value
            if (!strategy.task.isSupportedIn(snapshot.config.runMode)) {
                result = ExecutionResult.FAILED_VALIDATION
                message = getString(R.string.schedule_log_task_unsupported, strategy.task.name)
                session.append(message)
            } else if (snapshot.busy) {
                if (strategy.forceStart) {
                    session.append(getString(R.string.schedule_log_force_stop_running))
                    withContext(Dispatchers.Main.immediate) { controller.stop() }
                    if (!waitUntil(FORCE_STOP_TIMEOUT_MS) { !controller.state.value.busy }) {
                        result = ExecutionResult.FAILED_START
                        message = getString(R.string.schedule_log_wait_timeout)
                        session.append(message)
                    }
                } else {
                    result = ExecutionResult.SKIPPED_BUSY
                    message = getString(R.string.schedule_log_task_running_busy)
                    session.append(message)
                }
            }

            val power = runCatching { getSystemService(PowerManager::class.java) }.getOrNull()
            val locked = runCatching {
                getSystemService(KeyguardManager::class.java).isKeyguardLocked
            }.getOrDefault(false)
            // 触发前设备处于熄屏或锁屏，视为无人使用；屏保只在这种状态下启用。
            val tookOverIdleDevice = power?.isInteractive == false || locked
            if (message == null && locked) {
                if (controller.state.value.permission != PermissionState.READY) {
                    waitUntil(UNLOCK_AUTH_WAIT_MS) { controller.state.value.permission == PermissionState.READY }
                }
                val current = controller.state.value
                val unlockResult = ScheduleUnlocker(this@ScheduleExecutionService)
                    .unlock(current.privilege, current.permission)
                when (unlockResult) {
                    UnlockResult.UNLOCKED,
                    UnlockResult.ALREADY_UNLOCKED -> {
                        session.append(getString(R.string.schedule_log_unlock_ok))
                    }

                    else -> {
                        val reason = unlockFailureReason(unlockResult)
                        val maxRetries = strategy.unlockRetryCount.coerceIn(0, ScheduleRetryLogic.MAX_UNLOCK_RETRY)
                        if (ScheduleRetryLogic.shouldRetryUnlock(retryCount, maxRetries)) {
                            val nextRetry = retryCount + 1
                            manager.alarm.scheduleUnlockRetry(strategyId, scheduledTimeMs, nextRetry)
                            message = getString(
                                R.string.schedule_log_unlock_failed_retry, reason, nextRetry, maxRetries,
                            )
                        } else {
                            message = getString(R.string.schedule_log_unlock_failed, reason)
                        }
                        result = ExecutionResult.SKIPPED_LOCKED
                        session.append(message)
                    }
                }
            }

            if (message == null && controller.state.value.config.runMode == RunMode.ADB) {
                if (!waitUntil(AUTH_WAIT_TIMEOUT_MS) { controller.state.value.permission == PermissionState.READY }) {
                    val current = controller.state.value
                    val reason = when {
                        current.shizukuOutdated -> "Shizuku 版本过低"
                        current.permission == PermissionState.NOT_RUNNING -> "授权服务未运行"
                        current.permission == PermissionState.NOT_AUTHORIZED -> "尚未授权"
                        else -> "授权未就绪"
                    }
                    result = ExecutionResult.FAILED_START
                    message = getString(R.string.schedule_log_auth_failed, reason)
                    session.append(message)
                }
            }

            if (message == null && strategy.autoScreenSaver && tookOverIdleDevice) {
                saverEngaged = withContext(Dispatchers.Main.immediate) { screenSaver.show() }
                session.append(
                    getString(
                        if (saverEngaged) R.string.schedule_log_screen_saver_on
                        else R.string.schedule_log_screen_saver_failed
                    )
                )
            }

            if (message == null) {
                val selected = withContext(Dispatchers.Main.immediate) { controller.selectTask(strategy.task) }
                if (!selected) {
                    result = ExecutionResult.FAILED_VALIDATION
                    message = getString(R.string.schedule_log_task_select_failed, strategy.task.name)
                    session.append(message)
                } else {
                    val started = withContext(Dispatchers.Main.immediate) { controller.start() }
                    if (started) {
                        result = ExecutionResult.STARTED
                        message = null
                        session.append(getString(R.string.schedule_log_starting_task, strategy.task.name))
                        if (strategy.autoSleepAfterTask || saverEngaged) {
                            withContext(Dispatchers.Main.immediate) {
                                inFlight++
                                scope.launch {
                                    try {
                                        watchTaskEnd(strategy, saverEngaged)
                                    } finally {
                                        inFlight--
                                        stopIfIdle()
                                    }
                                }
                            }
                        }
                    } else {
                        result = ExecutionResult.FAILED_START
                        val code = controller.state.value.errorCode
                        message = getString(R.string.schedule_log_start_failed, code ?: "unknown")
                        session.append(message)
                    }
                }
            }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            result = ExecutionResult.FAILED_START
            message = getString(R.string.schedule_log_exception, e.message ?: e.javaClass.simpleName)
            session.append(message)
        } finally {
            if (saverEngaged && result != ExecutionResult.STARTED) {
                runCatching { withContext(Dispatchers.Main.immediate) { screenSaver.hide() } }
            }
            session.end(result, message)
            manager.recordExecution(strategyId, result, message)
            if (result != ExecutionResult.STARTED && result != ExecutionResult.CANCELLED) {
                notifyResult(strategy.name, message)
            }
        }
    }

    /** 启动成功后等待任务进入终态，再关闭屏保并按需自动熄屏。 */
    private suspend fun watchTaskEnd(strategy: ScheduleStrategy, saverEngaged: Boolean) {
        try {
            runCatching { notifications.notify(NOTIFICATION_ID, buildRunningNotification()) }
            val ended = withTimeoutOrNull(TASK_END_TIMEOUT_MS) {
                controller.state.first { it.phase in TASK_END_PHASES && !it.busy }
            } != null
            if (!ended) return
            val finalState = controller.state.value
            // 新任务已开始时不收尾，避免关掉新任务的屏保或把正在使用的屏幕熄掉。
            if (finalState.busy) return
            if (saverEngaged) screenSaver.hide()
            if (strategy.autoSleepAfterTask) {
                withContext(Dispatchers.IO) {
                    ScheduleUnlocker(this@ScheduleExecutionService)
                        .lockScreen(finalState.privilege, finalState.permission)
                }
            }
        } finally {
            runCatching { screenSaver.hide() }
        }
    }

    private suspend fun waitUntil(timeoutMs: Long, condition: () -> Boolean): Boolean {
        val deadline = SystemClock.elapsedRealtime() + timeoutMs
        while (true) {
            if (condition()) return true
            if (SystemClock.elapsedRealtime() >= deadline) return false
            delay(POLL_INTERVAL_MS)
        }
    }

    private fun unlockFailureReason(result: UnlockResult): String = when (result) {
        UnlockResult.CREDENTIAL_REQUIRED -> getString(R.string.schedule_unlock_reason_credential)
        UnlockResult.GESTURE_EMPTY -> getString(R.string.schedule_unlock_reason_gesture_empty)
        UnlockResult.GESTURE_MISMATCH -> getString(R.string.schedule_unlock_reason_gesture_mismatch)
        UnlockResult.PERMISSION_UNAVAILABLE -> getString(R.string.schedule_unlock_reason_permission)
        UnlockResult.WAKE_FAILED -> getString(R.string.schedule_unlock_reason_wake)
        else -> getString(R.string.schedule_unlock_reason_failed)
    }

    private fun runMode(): String = controller.state.value.config.runMode.name

    /** 有在途触发就不摘 FGS、不停服务，否则会连带取消其他触发。 */
    private fun stopIfIdle() {
        if (inFlight > 0) return
        if (stopSelfResult(latestStartId)) {
            if (foreground) {
                stopForeground(STOP_FOREGROUND_REMOVE)
                foreground = false
            }
        }
    }

    private fun ensureChannel() {
        notifications.createNotificationChannel(
            NotificationChannel(CHANNEL, tr(R.string.notification_channel_schedule), NotificationManager.IMPORTANCE_LOW)
        )
        notifications.createNotificationChannel(
            NotificationChannel(RESULT_CHANNEL, tr(R.string.notification_channel_schedule), NotificationManager.IMPORTANCE_DEFAULT)
        )
    }

    private fun startAsForeground(notification: Notification) {
        try {
            startForeground(NOTIFICATION_ID, notification)
            foreground = true
        } catch (_: SecurityException) {
            // specialUse 被系统拒绝：尽力继续触发，uid 转空闲后服务可能被系统停掉。
        }
    }

    private fun buildPreparingNotification(): Notification =
        Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_task)
            .setContentTitle(tr(R.string.notification_schedule_title))
            .setContentText(tr(R.string.notification_schedule_preparing))
            .setContentIntent(mainActivityPendingIntent(this))
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .build()

    private fun buildRunningNotification(): Notification =
        Notification.Builder(this, CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_task)
            .setContentTitle(tr(R.string.notification_schedule_title))
            .setContentText(tr(R.string.notification_schedule_task_running))
            .setContentIntent(mainActivityPendingIntent(this))
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .build()

    private fun notifyResult(strategyName: String, message: String?) {
        if (message.isNullOrBlank()) return
        val notification = Notification.Builder(this, RESULT_CHANNEL)
            .setSmallIcon(R.drawable.ic_stat_task)
            .setContentTitle(tr(R.string.notification_schedule_title))
            .setContentText(tr(R.string.notification_schedule_detail, strategyName, message))
            .setContentIntent(mainActivityPendingIntent(this))
            .setAutoCancel(true)
            .build()
        runCatching { notifications.notify(RESULT_NOTIFICATION_ID, notification) }
    }

    override fun onDestroy() {
        runCatching { screenSaver.hide() }
        wakeLocks.forEach(ScheduleWakeLock::release)
        wakeLocks.clear()
        scope.cancel()
        super.onDestroy()
    }

    companion object {
        private const val CHANNEL = "schedule_execution"
        private const val RESULT_CHANNEL = "schedule_result"
        private const val NOTIFICATION_ID = 9001
        private const val RESULT_NOTIFICATION_ID = 9002
        private const val STARTUP_WAKE_TIMEOUT_MS = 5 * 60_000L
        private const val FORCE_STOP_TIMEOUT_MS = 90_000L
        private const val RECOVER_WAIT_TIMEOUT_MS = 15_000L
        private const val AUTH_WAIT_TIMEOUT_MS = 30_000L
        private const val UNLOCK_AUTH_WAIT_MS = 10_000L
        private const val POLL_INTERVAL_MS = 500L
        private const val TASK_END_TIMEOUT_MS = 6 * 60 * 60 * 1000L
        private val TASK_END_PHASES = setOf(
            TaskPhase.SUCCEEDED, TaskPhase.STOPPED, TaskPhase.FAILED, TaskPhase.IDLE,
        )
    }
}
