package top.m7a.schedule

import android.app.KeyguardManager
import android.content.Context
import android.content.Intent
import android.os.PowerManager
import android.os.SystemClock
import androidx.core.content.ContextCompat
import top.m7a.PermissionState
import top.m7a.Privilege
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong
import kotlin.concurrent.thread

enum class GestureRecordFailure {
    PERMISSION,
    NO_DEVICE,
    LOCK_FAILED,
    WAKE_FAILED,
    NO_KEYGUARD,
    TIMEOUT,
    NO_TOUCH,
    SAVE_FAILED,
    UNSUPPORTED,
}

sealed interface GestureRecordResult {
    data class Done(val gesture: UnlockGesture) : GestureRecordResult
    data class Failed(val reason: GestureRecordFailure) : GestureRecordResult
    data object Cancelled : GestureRecordResult
}

/**
 * 手动录制解锁手势：锁屏 → 自动亮屏 → 通过 shell 读取触摸屏 evdev 事件 → 解锁后保存轨迹。
 * 录制期间 App 可能退到后台，调用方应在 IO 线程执行并持有唤醒锁。
 */
class GestureRecorder(private val context: Context) {
    @Volatile
    private var cancelled = false

    fun cancel() {
        cancelled = true
    }

    fun record(
        privilege: Privilege,
        permission: PermissionState,
        timeoutMs: Long = 90_000L,
    ): GestureRecordResult {
        cancelled = false
        if (permission != PermissionState.READY) return GestureRecordResult.Failed(GestureRecordFailure.PERMISSION)
        val device = GestureInputProbe.findTouchDevice(privilege, permission)
            ?: return GestureRecordResult.Failed(GestureRecordFailure.NO_DEVICE)
        val process = ScheduleShell.start(privilege, permission, listOf("/system/bin/cat", device.path))
            ?: return GestureRecordResult.Failed(GestureRecordFailure.NO_DEVICE)

        val parser = TouchStreamParser()
        val collecting = AtomicBoolean(false)
        val startedAt = AtomicLong(0)
        val reader = thread(name = "m7a-gesture-reader", isDaemon = true) {
            try {
                val input = process.inputStream
                val buffer = ByteArray(EVENT_SIZE * 16)
                var pending = 0
                while (true) {
                    val read = input.read(buffer, pending, buffer.size - pending)
                    if (read <= 0) break
                    val total = pending + read
                    val now = SystemClock.uptimeMillis()
                    var offset = 0
                    while (total - offset >= EVENT_SIZE) {
                        val type = (buffer[offset + 16].toInt() and 0xFF) or
                            ((buffer[offset + 17].toInt() and 0xFF) shl 8)
                        val code = (buffer[offset + 18].toInt() and 0xFF) or
                            ((buffer[offset + 19].toInt() and 0xFF) shl 8)
                        val value = (buffer[offset + 20].toInt() and 0xFF) or
                            ((buffer[offset + 21].toInt() and 0xFF) shl 8) or
                            ((buffer[offset + 22].toInt() and 0xFF) shl 16) or
                            ((buffer[offset + 23].toInt() and 0xFF) shl 24)
                        if (collecting.get()) {
                            val tMs = (now - startedAt.get()).toInt()
                            synchronized(parser) { parser.onEvent(type, code, value, tMs) }
                        }
                        offset += EVENT_SIZE
                    }
                    pending = total - offset
                    if (pending > 0) System.arraycopy(buffer, offset, buffer, 0, pending)
                }
            } catch (_: Exception) {
                // 进程退出或取消时流会关闭
            }
        }

        val wake = runCatching {
            context.getSystemService(PowerManager::class.java)
                .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "m7a:gesture-record")
                .apply {
                    setReferenceCounted(false)
                    acquire(timeoutMs + 15_000L)
                }
        }.getOrNull()
        val appContext = context.applicationContext
        val serviceIntent = Intent(appContext, GestureRecordService::class.java)
        runCatching { ContextCompat.startForegroundService(appContext, serviceIntent) }

        try {
            val unlocker = ScheduleUnlocker(context)
            if (!unlocker.lockScreen(privilege, permission)) {
                return GestureRecordResult.Failed(GestureRecordFailure.LOCK_FAILED)
            }
            if (cancelled) return GestureRecordResult.Cancelled
            Thread.sleep(SCREEN_OFF_SETTLE_MS)
            if (!unlocker.wakeScreen(privilege, permission)) {
                return GestureRecordResult.Failed(GestureRecordFailure.WAKE_FAILED)
            }
            if (cancelled) return GestureRecordResult.Cancelled
            val screen = GestureInputProbe.screenGeometry(context)
                ?: return GestureRecordResult.Failed(GestureRecordFailure.UNSUPPORTED)
            val keyguard = runCatching { context.getSystemService(KeyguardManager::class.java) }.getOrNull()
                ?: return GestureRecordResult.Failed(GestureRecordFailure.UNSUPPORTED)
            startedAt.set(SystemClock.uptimeMillis())
            collecting.set(true)
            Thread.sleep(KEYGUARD_SETTLE_MS)
            if (!keyguard.isKeyguardLocked) {
                return GestureRecordResult.Failed(GestureRecordFailure.NO_KEYGUARD)
            }
            val deadline = SystemClock.elapsedRealtime() + timeoutMs
            while (keyguard.isKeyguardLocked) {
                if (cancelled) return GestureRecordResult.Cancelled
                if (SystemClock.elapsedRealtime() >= deadline) {
                    return GestureRecordResult.Failed(GestureRecordFailure.TIMEOUT)
                }
                Thread.sleep(POLL_INTERVAL_MS)
            }
            Thread.sleep(TAIL_AFTER_UNLOCK_MS)
            collecting.set(false)
            val elapsed = (SystemClock.uptimeMillis() - startedAt.get()).toInt()
            val strokes = synchronized(parser) {
                parser.finish(elapsed)
                parser.strokes.toList()
            }
            val mapped = TouchCoordMapper.mapStrokes(strokes, device, screen)
            val gesture = UnlockGestureCodec.build(mapped, screen)
            if (gesture.steps.isEmpty()) return GestureRecordResult.Failed(GestureRecordFailure.NO_TOUCH)
            return if (UnlockGestureStore(context).save(gesture)) {
                GestureRecordResult.Done(gesture)
            } else {
                GestureRecordResult.Failed(GestureRecordFailure.SAVE_FAILED)
            }
        } catch (_: InterruptedException) {
            return GestureRecordResult.Cancelled
        } finally {
            collecting.set(false)
            runCatching { process.destroy() }
            reader.join(500)
            runCatching { appContext.stopService(serviceIntent) }
            runCatching { if (wake?.isHeld == true) wake.release() }
        }
    }

    private companion object {
        const val EVENT_SIZE = 24
        const val SCREEN_OFF_SETTLE_MS = 400L
        const val KEYGUARD_SETTLE_MS = 600L
        const val TAIL_AFTER_UNLOCK_MS = 200L
        const val POLL_INTERVAL_MS = 100L
    }
}
