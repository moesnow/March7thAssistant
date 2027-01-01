package top.m7a.schedule

import android.app.KeyguardManager
import android.content.Context
import android.os.PowerManager
import android.os.SystemClock
import android.view.KeyEvent
import org.json.JSONObject
import top.m7a.PermissionState
import top.m7a.Privilege
import kotlin.math.roundToInt

enum class UnlockType(val value: String) {
    /** 无凭证锁屏，靠系统 dismissKeyguard 滑开 */
    SWIPE("swipe"),

    /** 手动录制的手势（滑动、图案、点击序列） */
    GESTURE("gesture"),

    /** 锁屏密码为纯数字 PIN */
    PIN("pin"),
}

data class UnlockSettings(
    val type: UnlockType = UnlockType.SWIPE,
    val pin: String = "",
) {
    val isReady: Boolean
        get() = type != UnlockType.PIN || (pin.isNotBlank() && pin.all(Char::isDigit))
}

/** 定时任务解锁凭证，保存在独立的 SharedPreferences。 */
class ScheduleUnlockSettings(private val context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)

    fun get(): UnlockSettings {
        val type = UnlockType.entries.firstOrNull { it.value == prefs.getString(KEY_TYPE, null) } ?: UnlockType.SWIPE
        return UnlockSettings(type, prefs.getString(KEY_PIN, "").orEmpty())
    }

    fun save(settings: UnlockSettings) {
        prefs.edit()
            .putString(KEY_TYPE, settings.type.value)
            .putString(KEY_PIN, settings.pin.filter(Char::isDigit))
            .apply()
    }

    companion object {
        private const val PREFS = "schedule-unlock"
        private const val KEY_TYPE = "type"
        private const val KEY_PIN = "pin"

        fun isDeviceSecure(context: Context): Boolean = runCatching {
            context.getSystemService(KeyguardManager::class.java).isDeviceSecure
        }.getOrDefault(false)
    }
}

enum class UnlockResult {
    UNLOCKED,
    ALREADY_UNLOCKED,
    CREDENTIAL_REQUIRED,
    GESTURE_EMPTY,
    GESTURE_MISMATCH,
    FAILED,
    WAKE_FAILED,
    PERMISSION_UNAVAILABLE,
}

/**
 * 定时触发前点亮屏幕并解除锁屏。
 *
 * - 滑动解锁：`wm dismiss-keyguard`
 * - PIN 解锁：先通过设备端服务注入数字键和回车，失败时回退到 `input keyevent`
 * - 手动录制：按录制的手势轨迹通过设备端服务注入主屏触摸事件
 */
class ScheduleUnlocker(private val context: Context) {

    /** 熄屏并上锁；返回是否成功进入息屏状态。 */
    fun lockScreen(privilege: Privilege, permission: PermissionState): Boolean {
        val power = runCatching { context.getSystemService(PowerManager::class.java) }.getOrNull()
            ?: return false
        if (!power.isInteractive) return true
        if (!ScheduleShell.run(privilege, permission, SLEEP_COMMAND) ||
            !waitUntil(SLEEP_TIMEOUT_MS) { !power.isInteractive }
        ) {
            // KEYCODE_SLEEP 未生效时退回电源键。
            ScheduleShell.run(privilege, permission, POWER_COMMAND)
            if (!waitUntil(SLEEP_TIMEOUT_MS) { !power.isInteractive }) return false
        }
        return true
    }

    /** 点亮屏幕；返回屏幕是否已处于唤醒状态。 */
    fun wakeScreen(privilege: Privilege, permission: PermissionState): Boolean {
        val power = runCatching { context.getSystemService(PowerManager::class.java) }.getOrNull()
            ?: return false
        if (power.isInteractive) return true
        if (!ScheduleShell.run(privilege, permission, WAKE_COMMAND)) return false
        return waitUntil(SCREEN_ON_TIMEOUT_MS) { power.isInteractive }
    }

    fun unlock(
        privilege: Privilege,
        permission: PermissionState,
        settings: UnlockSettings = ScheduleUnlockSettings(context).get(),
    ): UnlockResult {
        if (permission != PermissionState.READY) return UnlockResult.PERMISSION_UNAVAILABLE
        val keyguard = runCatching { context.getSystemService(KeyguardManager::class.java) }.getOrNull()
            ?: return UnlockResult.FAILED
        if (!wakeScreen(privilege, permission)) return UnlockResult.WAKE_FAILED
        if (!keyguard.isKeyguardLocked) return UnlockResult.ALREADY_UNLOCKED
        return when (settings.type) {
            UnlockType.SWIPE, UnlockType.PIN -> unlockWithDismiss(privilege, permission, keyguard, settings)
            UnlockType.GESTURE -> unlockWithGesture(privilege, permission, keyguard)
        }
    }

    private fun unlockWithDismiss(
        privilege: Privilege,
        permission: PermissionState,
        keyguard: KeyguardManager,
        settings: UnlockSettings,
    ): UnlockResult {
        ScheduleShell.run(privilege, permission, DISMISS_COMMAND)
        if (waitUntil(DISMISS_TIMEOUT_MS) { !keyguard.isKeyguardLocked }) return UnlockResult.UNLOCKED
        if (!keyguard.isDeviceSecure) {
            return if (waitUntil(DISMISS_TIMEOUT_MS) { !keyguard.isKeyguardLocked }) {
                UnlockResult.UNLOCKED
            } else {
                UnlockResult.FAILED
            }
        }
        if (settings.type != UnlockType.PIN) return UnlockResult.CREDENTIAL_REQUIRED
        val pin = settings.pin.filter(Char::isDigit)
        if (pin.isEmpty()) return UnlockResult.CREDENTIAL_REQUIRED

        // 等 bouncer 输入界面稳定，再逐位输入 PIN 并补 ENTER。
        Thread.sleep(BOUNCER_SETTLE_MS)
        if (!keyguard.isKeyguardLocked) return UnlockResult.UNLOCKED
        val keyCodes = pin.map { KeyEvent.KEYCODE_0 + it.digitToInt() } + KeyEvent.KEYCODE_ENTER
        if (replayKeysWithService(privilege, keyCodes, keyguard) != true) {
            for (digit in pin) {
                if (!keyguard.isKeyguardLocked) return UnlockResult.UNLOCKED
                ScheduleShell.run(
                    privilege, permission, listOf("/system/bin/input", "keyevent", "KEYCODE_$digit"),
                )
                Thread.sleep(KEY_GAP_MS)
            }
            if (keyguard.isKeyguardLocked) {
                ScheduleShell.run(privilege, permission, listOf("/system/bin/input", "keyevent", "KEYCODE_ENTER"))
            }
        }
        return if (waitUntil(UNLOCK_TIMEOUT_MS) { !keyguard.isKeyguardLocked }) {
            UnlockResult.UNLOCKED
        } else {
            UnlockResult.FAILED
        }
    }

    private fun replayKeysWithService(
        privilege: Privilege,
        keyCodes: List<Int>,
        keyguard: KeyguardManager,
    ): Boolean? {
        val client = DeviceServiceClient.open(context, privilege) ?: return null
        return runCatching {
            var allDelivered = true
            for (code in keyCodes) {
                // 已提前解锁时停止注入，避免数字键和回车落到桌面或其他界面。
                if (!keyguard.isKeyguardLocked) return@runCatching true
                val response = client.request("unlock_key", JSONObject().put("keycode", code))
                allDelivered = allDelivered && response.optBoolean("delivered", false)
                Thread.sleep(KEY_GAP_MS)
            }
            allDelivered
        }.getOrElse { null }.also { client.close() }
    }

    private fun unlockWithGesture(
        privilege: Privilege,
        permission: PermissionState,
        keyguard: KeyguardManager,
    ): UnlockResult {
        val gesture = UnlockGestureStore(context).read() ?: return UnlockResult.GESTURE_EMPTY
        if (gesture.steps.isEmpty()) return UnlockResult.GESTURE_EMPTY
        val screen = GestureInputProbe.screenGeometry(context) ?: return UnlockResult.FAILED
        if (screen.rotation != gesture.rotation) return UnlockResult.GESTURE_MISMATCH
        Thread.sleep(GESTURE_SETTLE_MS)
        // 等待期间可能已被系统或人脸等方式解锁，此时不能再回放手势，否则会落到桌面。
        if (!keyguard.isKeyguardLocked) return UnlockResult.ALREADY_UNLOCKED
        val client = DeviceServiceClient.open(context, privilege) ?: return UnlockResult.FAILED
        try {
            val scaleX = screen.width.toDouble() / gesture.screenWidth
            val scaleY = screen.height.toDouble() / gesture.screenHeight
            fun mapX(x: Int) = (x * scaleX).roundToInt().coerceIn(0, screen.width - 1)
            fun mapY(y: Int) = (y * scaleY).roundToInt().coerceIn(0, screen.height - 1)
            fun touch(action: String, x: Int, y: Int) {
                client.request("unlock_touch", JSONObject().apply {
                    put("action", action)
                    put("x", mapX(x))
                    put("y", mapY(y))
                    put("pointer_id", 0)
                })
            }

            for (step in gesture.steps) {
                // 多步手势一旦解锁成功就停止后续步骤，避免把剩余点击/滑动注入到桌面误开游戏。
                if (!keyguard.isKeyguardLocked) return UnlockResult.UNLOCKED
                if (step.delayBeforeMs > 0) {
                    Thread.sleep(step.delayBeforeMs.coerceAtMost(MAX_STEP_DELAY_MS).toLong())
                }
                if (!keyguard.isKeyguardLocked) return UnlockResult.UNLOCKED
                when (step) {
                    is UnlockStep.Tap -> {
                        touch("down", step.x, step.y)
                        Thread.sleep(TAP_HOLD_MS)
                        touch("up", step.x, step.y)
                    }

                    is UnlockStep.LongPress -> {
                        touch("down", step.x, step.y)
                        Thread.sleep(step.holdMs.coerceIn(0, MAX_HOLD_MS).toLong())
                        touch("up", step.x, step.y)
                    }

                    is UnlockStep.Swipe -> {
                        val points = step.points
                        if (points.isEmpty()) continue
                        touch("down", points[0].x, points[0].y)
                        for (index in 1 until points.size) {
                            val dt = (points[index].tMs - points[index - 1].tMs).coerceAtLeast(0)
                            if (dt > 0) Thread.sleep(dt.coerceAtMost(MAX_POINT_DELAY_MS).toLong())
                            val action = if (index == points.lastIndex) "up" else "move"
                            touch(action, points[index].x, points[index].y)
                        }
                        if (points.size == 1) touch("up", points[0].x, points[0].y)
                    }
                }
            }
        } catch (_: Exception) {
            return UnlockResult.FAILED
        } finally {
            client.close()
        }
        return if (waitUntil(UNLOCK_TIMEOUT_MS) { !keyguard.isKeyguardLocked }) {
            UnlockResult.UNLOCKED
        } else {
            UnlockResult.FAILED
        }
    }

    /** 自测：先熄屏上锁，再按当前凭证解锁。 */
    fun testUnlock(
        privilege: Privilege,
        permission: PermissionState,
        settings: UnlockSettings = ScheduleUnlockSettings(context).get(),
    ): UnlockResult {
        if (permission != PermissionState.READY) return UnlockResult.PERMISSION_UNAVAILABLE
        if (!lockScreen(privilege, permission)) return UnlockResult.FAILED
        Thread.sleep(if (settings.type == UnlockType.GESTURE) GESTURE_TEST_SETTLE_MS else LOCK_SETTLE_MS)
        return unlock(privilege, permission, settings)
    }

    private fun waitUntil(timeoutMs: Long, condition: () -> Boolean): Boolean {
        val deadline = SystemClock.elapsedRealtime() + timeoutMs
        while (true) {
            if (condition()) return true
            if (SystemClock.elapsedRealtime() >= deadline) return false
            Thread.sleep(POLL_INTERVAL_MS)
        }
    }

    private companion object {
        val WAKE_COMMAND = listOf("/system/bin/input", "keyevent", "KEYCODE_WAKEUP")
        val SLEEP_COMMAND = listOf("/system/bin/input", "keyevent", "KEYCODE_SLEEP")
        val POWER_COMMAND = listOf("/system/bin/input", "keyevent", "KEYCODE_POWER")
        val DISMISS_COMMAND = listOf("/system/bin/wm", "dismiss-keyguard")
        const val SCREEN_ON_TIMEOUT_MS = 5_000L
        const val SLEEP_TIMEOUT_MS = 3_000L
        const val LOCK_SETTLE_MS = 600L
        const val GESTURE_TEST_SETTLE_MS = 1_000L
        const val DISMISS_TIMEOUT_MS = 2_000L
        const val BOUNCER_SETTLE_MS = 1_200L
        const val GESTURE_SETTLE_MS = 800L
        const val UNLOCK_TIMEOUT_MS = 5_000L
        const val POLL_INTERVAL_MS = 200L
        const val KEY_GAP_MS = 50L
        const val TAP_HOLD_MS = 60L
        const val MAX_HOLD_MS = 10_000
        const val MAX_STEP_DELAY_MS = 10_000
        const val MAX_POINT_DELAY_MS = 2_000
    }
}
