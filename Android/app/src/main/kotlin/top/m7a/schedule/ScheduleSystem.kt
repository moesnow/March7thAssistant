package top.m7a.schedule

import android.app.PendingIntent
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.content.SharedPreferences
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.os.SystemClock
import android.provider.Settings
import top.m7a.MainActivity

/** 广播与服务分别持锁，限时覆盖冷启动和解锁。 */
internal object ScheduleWakeLock {
    fun acquire(context: Context, timeoutMs: Long): PowerManager.WakeLock {
        val powerManager = context.getSystemService(Context.POWER_SERVICE) as PowerManager
        return powerManager.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "M7A:schedule").apply {
            setReferenceCounted(false)
            acquire(timeoutMs)
        }
    }

    fun release(wakeLock: PowerManager.WakeLock) {
        if (wakeLock.isHeld) wakeLock.release()
    }
}

/** 定时通知与系统闹钟入口共用，回到主界面。 */
internal fun mainActivityPendingIntent(context: Context): PendingIntent {
    val intent = Intent(context, MainActivity::class.java).apply {
        flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP
    }
    return PendingIntent.getActivity(
        context,
        0,
        intent,
        PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
    )
}

/** 拉起系统的精确闹钟开关页。 */
object ExactAlarmSettings {
    fun open(context: Context) {
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.S) return
        val intent = Intent(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM).apply {
            data = Uri.fromParts("package", context.packageName, null)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        runCatching { context.startActivity(intent) }
    }

    /** API 31 起需要系统允许精确闹钟。 */
    fun isAllowed(sdkInt: Int, canScheduleExactAlarms: Boolean): Boolean =
        sdkInt < Build.VERSION_CODES.S || canScheduleExactAlarms
}

/** 运行期间屏保使用的悬浮窗权限。 */
object OverlaySettings {
    fun isAllowed(context: Context): Boolean = runCatching { Settings.canDrawOverlays(context) }
        .getOrDefault(false)

    fun open(context: Context) {
        val intent = Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION).apply {
            data = Uri.fromParts("package", context.packageName, null)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        runCatching { context.startActivity(intent) }
    }
}

/** 请求忽略电池优化；没有权限或页面打不开时退回系统电池优化列表。 */
object BatteryOptimization {
    fun isIgnoring(context: Context): Boolean = runCatching {
        context.getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(context.packageName)
    }.getOrDefault(false)

    fun openRequest(context: Context) {
        if (isIgnoring(context)) return
        val direct = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS).apply {
            data = Uri.fromParts("package", context.packageName, null)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        if (runCatching { context.startActivity(direct) }.isSuccess) return
        val fallback = Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        runCatching { context.startActivity(fallback) }
    }
}

/** 厂商私有省电设置的追加指引（文案在 res：schedule_oem_hint_*）。 */
enum class OemPowerHint { MIUI, HUAWEI, OPPO, VIVO, SAMSUNG, MEIZU }

object OemPowerHints {
    fun hintFor(manufacturer: String): OemPowerHint? = when (manufacturer.lowercase()) {
        "xiaomi", "redmi" -> OemPowerHint.MIUI
        "huawei", "honor" -> OemPowerHint.HUAWEI
        "oppo", "realme", "oneplus" -> OemPowerHint.OPPO
        "vivo", "iqoo" -> OemPowerHint.VIVO
        "samsung" -> OemPowerHint.SAMSUNG
        "meizu" -> OemPowerHint.MEIZU
        else -> null
    }
}

sealed interface AutoStartTarget {
    /** [id] 对应 [AutoStartHelper.OemEntry.id] */
    data class Oem(val id: String) : AutoStartTarget

    /** 兜底：任何 ROM 都能打开 */
    data object AppDetails : AutoStartTarget
}

/** 自启动引导的纯决策逻辑，与 Android Intent 解析解耦。 */
object AutoStartResolution {
    fun select(resolvableOemIds: List<String>, knownRestrictiveManufacturer: Boolean): AutoStartTarget? = when {
        resolvableOemIds.isNotEmpty() -> AutoStartTarget.Oem(resolvableOemIds.first())
        knownRestrictiveManufacturer -> AutoStartTarget.AppDetails
        else -> null
    }

    fun shouldRemindByBootId(currentBootId: String?, lastRemindedBootId: String?): Boolean =
        currentBootId != null && currentBootId != lastRemindedBootId

    fun shouldRemindByUptime(currentUptimeMs: Long, lastRemindedUptimeMs: Long?): Boolean =
        lastRemindedUptimeMs == null || currentUptimeMs < lastRemindedUptimeMs

    fun shouldRemind(
        neverRemind: Boolean,
        currentBootToken: String?,
        lastRemindedBootToken: String?,
        currentUptimeMs: Long,
        lastRemindedUptimeMs: Long?,
    ): Boolean = when {
        neverRemind -> false
        currentBootToken != null -> shouldRemindByBootId(currentBootToken, lastRemindedBootToken)
        else -> shouldRemindByUptime(currentUptimeMs, lastRemindedUptimeMs)
    }
}

/**
 * 国产 ROM 自启动设置页面引导。
 *
 * 各厂商有私有的后台自启动管理，无标准 API，只能尝试打开对应的设置 Activity。
 */
object AutoStartHelper {
    data class OemEntry(val id: String, val intent: Intent)

    private val AUTOSTART_INTENTS = listOf(
        OemEntry(
            "xiaomi",
            Intent().setComponent(
                ComponentName("com.miui.securitycenter", "com.miui.permcenter.autostart.AutoStartManagementActivity")
            ),
        ),
        OemEntry(
            "coloros",
            Intent().setComponent(
                ComponentName("com.coloros.safecenter", "com.coloros.safecenter.startupapp.StartupAppListActivity")
            ),
        ),
        OemEntry(
            "oppo",
            Intent().setComponent(
                ComponentName("com.oppo.safe", "com.oppo.safe.permission.startup.StartupAppListActivity")
            ),
        ),
        OemEntry(
            "vivo",
            Intent().setComponent(
                ComponentName("com.vivo.permissionmanager", "com.vivo.permissionmanager.activity.BgStartUpManagerActivity")
            ),
        ),
        OemEntry(
            "huawei",
            Intent().setComponent(
                ComponentName("com.huawei.systemmanager", "com.huawei.systemmanager.startupmgr.ui.StartupNormalAppListActivity")
            ),
        ),
        OemEntry(
            "honor",
            Intent().setComponent(
                ComponentName("com.hihonor.systemmanager", "com.hihonor.systemmanager.startupmgr.ui.StartupNormalAppListActivity")
            ),
        ),
        OemEntry(
            "samsung",
            Intent().setComponent(
                ComponentName("com.samsung.android.lool", "com.samsung.android.lool.activity.applist.AppListActivity")
            ),
        ),
        OemEntry(
            "meizu",
            Intent().setComponent(
                ComponentName("com.meizu.safe", "com.meizu.safe.permission.SmartBGActivity")
            ),
        ),
        OemEntry(
            "zte",
            Intent().setComponent(
                ComponentName("com.zte.heartyservice", "com.zte.heartyservice.autostart.HeartifyAutoStartActivity")
            ),
        ),
    )

    private val RESTRICTIVE_MANUFACTURERS = setOf(
        "xiaomi", "redmi", "oppo", "realme", "oneplus",
        "vivo", "iqoo", "huawei", "honor", "samsung",
        "meizu", "smartisan", "letv", "zte", "nubia",
    )

    private fun isKnownRestrictiveManufacturer(): Boolean =
        Build.MANUFACTURER.lowercase() in RESTRICTIVE_MANUFACTURERS

    private fun resolvableOemIds(context: Context): List<String> = listOfNotNull(
        AUTOSTART_INTENTS.firstOrNull { context.packageManager.resolveActivity(it.intent, 0) != null }?.id
    )

    /** null = 无需引导 */
    fun resolveTarget(context: Context): AutoStartTarget? =
        AutoStartResolution.select(resolvableOemIds(context), isKnownRestrictiveManufacturer())

    fun intentFor(context: Context, target: AutoStartTarget): Intent? = when (target) {
        is AutoStartTarget.Oem -> AUTOSTART_INTENTS.firstOrNull { it.id == target.id }?.intent
        AutoStartTarget.AppDetails -> Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS).apply {
            data = Uri.fromParts("package", context.packageName, null)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
    }

    private const val PREFS_REMINDED_BOOT_TOKEN = "autostart_reminded_boot_token"
    private const val PREFS_REMINDED_UPTIME = "autostart_reminded_uptime"
    private const val PREFS_NEVER_REMIND = "autostart_never_remind"

    private fun currentBootToken(context: Context): String? = runCatching {
        val count = Settings.Global.getLong(context.contentResolver, Settings.Global.BOOT_COUNT, -1L)
        if (count >= 0) count.toString() else null
    }.getOrNull()

    /** 本启动周期是否应当提醒 */
    fun shouldRemindThisBoot(context: Context, prefs: SharedPreferences): Boolean =
        AutoStartResolution.shouldRemind(
            neverRemind = prefs.getBoolean(PREFS_NEVER_REMIND, false),
            currentBootToken = currentBootToken(context),
            lastRemindedBootToken = prefs.getString(PREFS_REMINDED_BOOT_TOKEN, null),
            currentUptimeMs = SystemClock.elapsedRealtime(),
            lastRemindedUptimeMs = prefs.getLong(PREFS_REMINDED_UPTIME, -1L).takeIf { it >= 0 },
        )

    fun markRemindedThisBoot(context: Context, prefs: SharedPreferences) {
        val token = currentBootToken(context)
        prefs.edit().apply {
            if (token != null) putString(PREFS_REMINDED_BOOT_TOKEN, token)
            else putLong(PREFS_REMINDED_UPTIME, SystemClock.elapsedRealtime())
        }.apply()
    }

    fun markNeverRemind(prefs: SharedPreferences) {
        prefs.edit().putBoolean(PREFS_NEVER_REMIND, true).apply()
    }
}
