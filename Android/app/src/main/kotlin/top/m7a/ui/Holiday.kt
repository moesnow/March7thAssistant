package top.m7a.ui

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.Handler
import android.os.Looper
import androidx.annotation.StringRes
import androidx.compose.runtime.Composable
import androidx.compose.runtime.State
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.derivedStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.LifecycleStartEffect
import java.time.LocalDate
import java.time.ZonedDateTime
import top.m7a.R

internal const val HOLIDAY_AUTO = "auto"
internal const val HOLIDAY_OFF = "off"
internal const val HOLIDAY_CHRISTMAS = "christmas"

/** 单个节日限定外观的定义。新增春节、三月七生日等节日时只需追加到 Holidays。 */
internal data class HolidayTheme(
    val id: String,
    @param:StringRes val label: Int,
    val priority: Int,
    val active: (LocalDate) -> Boolean,
)

internal data class HolidayOption(
    val id: String,
    @param:StringRes val label: Int,
)

internal val Holidays: List<HolidayTheme> = listOf(
    HolidayTheme(
        id = HOLIDAY_CHRISTMAS,
        label = R.string.holiday_christmas,
        priority = 10,
        active = ::isChristmas,
    ),
)

internal fun holidayOptions(themes: List<HolidayTheme> = Holidays): List<HolidayOption> = buildList {
    add(HolidayOption(HOLIDAY_AUTO, R.string.holiday_auto))
    add(HolidayOption(HOLIDAY_OFF, R.string.holiday_off))
    for (theme in themes) add(HolidayOption(theme.id, theme.label))
}

internal fun normalizeHolidayPreference(value: String?, themes: List<HolidayTheme> = Holidays): String {
    if (value == HOLIDAY_AUTO || value == HOLIDAY_OFF) return value
    if (value != null && themes.any { it.id == value }) return value
    return HOLIDAY_AUTO
}

@StringRes
internal fun holidayOptionLabel(preference: String?, themes: List<HolidayTheme> = Holidays): Int {
    val normalized = normalizeHolidayPreference(preference, themes)
    return holidayOptions(themes).firstOrNull { it.id == normalized }?.label ?: R.string.holiday_auto
}

/** 按本地日期选出当天应生效的节日 ID；多个命中时取 priority 最大者。 */
internal fun holidayOn(date: LocalDate, themes: List<HolidayTheme> = Holidays): String? =
    themes.filter { it.active(date) }.maxByOrNull { it.priority }?.id

/** 统一合并用户选择与日期判断，返回当前生效的节日 ID 或 null。 */
internal fun resolveHoliday(
    preference: String?,
    date: LocalDate,
    themes: List<HolidayTheme> = Holidays,
): String? = when (val pref = normalizeHolidayPreference(preference, themes)) {
    HOLIDAY_OFF -> null
    HOLIDAY_AUTO -> holidayOn(date, themes)
    else -> pref
}

internal val LocalHoliday = compositionLocalOf<String?> { null }

/** 系统入口和界面共享同一份生效值。保存后立即退到后台，也不需要等下一帧重组。 */
internal fun Appearance.activeHoliday(today: State<LocalDate>) = derivedStateOf {
    resolveHoliday(holidayTheme, today.value)
}

@Composable
internal fun rememberActiveHoliday(preference: String): String? = resolveHoliday(preference, rememberHolidayDay().value)

/** 外观按设备的本地日历与用户偏好实时更新，独立于游戏日、任务调度与深浅色主题。 */
@Composable
internal fun rememberHolidayDay(): State<LocalDate> {
    val context = LocalContext.current
    val today = remember { mutableStateOf(LocalDate.now()) }
    val clock = remember {
        object : BroadcastReceiver(), Runnable {
            val handler = Handler(Looper.getMainLooper())

            override fun onReceive(context: Context, intent: Intent) = run()

            override fun run() {
                handler.removeCallbacks(this)
                val now = ZonedDateTime.now()
                today.value = now.toLocalDate()
                handler.postDelayed(this, millisToNextMidnight(now))
            }
        }
    }
    LifecycleStartEffect(context) {
        val filter = IntentFilter().apply {
            addAction(Intent.ACTION_DATE_CHANGED)
            addAction(Intent.ACTION_TIME_CHANGED)
            addAction(Intent.ACTION_TIMEZONE_CHANGED)
        }
        ContextCompat.registerReceiver(context, clock, filter, ContextCompat.RECEIVER_NOT_EXPORTED)
        clock.run()
        onStopOrDispose {
            context.unregisterReceiver(clock)
            clock.handler.removeCallbacks(clock)
        }
    }
    // 休眠期间 Handler 不计时。包括多窗口中暂停后直接恢复的情形。
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { clock.run() }
    return today
}
