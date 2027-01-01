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

/** 每套可手选的年度外观独立登记 id、名称和节期。variant 只区分同一套外观内的变化。 */
internal data class HolidayDefinition(
    val id: String,
    @param:StringRes val label: Int,
    val priority: Int,
    val active: (LocalDate) -> Boolean,
    @param:StringRes val ornamentLabel: Int,
    val artwork: HolidayArt,
    val variant: (LocalDate) -> String? = { null },
    val variants: Map<String, HolidayArt> = emptyMap(),
) {
    fun keyOn(date: LocalDate) = HolidayKey(id, variant(date))

    // 变体在定义处用 artwork.copy(...) 只替换差异项。
    fun artworkFor(variant: String?) = variants[variant] ?: artwork
}

internal val holidays = listOf(Christmas)

internal data class HolidayKey(val id: String, val variant: String? = null) {
    val definition get() = holidays.single { it.id == id }
    val artwork get() = definition.artworkFor(variant)
}

internal data class HolidayOption(
    val id: String,
    @param:StringRes val label: Int,
)

internal fun holidayOptions(themes: List<HolidayDefinition> = holidays): List<HolidayOption> = buildList {
    add(HolidayOption(HOLIDAY_AUTO, R.string.holiday_auto))
    add(HolidayOption(HOLIDAY_OFF, R.string.holiday_off))
    for (theme in themes) add(HolidayOption(theme.id, theme.label))
}

internal fun normalizeHolidayPreference(value: String?, themes: List<HolidayDefinition> = holidays): String {
    if (value == HOLIDAY_AUTO || value == HOLIDAY_OFF) return value
    if (value != null && themes.any { it.id == value }) return value
    return HOLIDAY_AUTO
}

@StringRes
internal fun holidayOptionLabel(preference: String?, themes: List<HolidayDefinition> = holidays): Int {
    val normalized = normalizeHolidayPreference(preference, themes)
    return holidayOptions(themes).firstOrNull { it.id == normalized }?.label ?: R.string.holiday_auto
}

/** 优先级只在节期重叠时比较。互斥的年度外观可使用相同优先级。 */
internal fun holidayOn(date: LocalDate, definitions: List<HolidayDefinition> = holidays): HolidayKey? {
    return definitions.filter { it.active(date) }.maxByOrNull { it.priority }?.keyOn(date)
}

/** 手选后保留指定的外观 id，跨年也只在这套外观内选择当天的变体。 */
internal fun resolveHoliday(
    preference: String?,
    date: LocalDate,
    themes: List<HolidayDefinition> = holidays,
): HolidayKey? = when (val pref = normalizeHolidayPreference(preference, themes)) {
    HOLIDAY_OFF -> null
    HOLIDAY_AUTO -> holidayOn(date, themes)
    else -> themes.single { it.id == pref }.keyOn(date)
}

internal val LocalHoliday = compositionLocalOf<HolidayKey?> { null }

internal fun millisToNextMidnight(now: ZonedDateTime): Long {
    val next = now.toLocalDate().plusDays(1).atStartOfDay(now.zone)
    return (next.toInstant().toEpochMilli() - now.toInstant().toEpochMilli()).coerceAtLeast(1L)
}

/** 系统入口和界面共享同一份生效值。保存后立即退到后台，也不需要等下一帧重组。 */
internal fun Appearance.activeHoliday(today: State<LocalDate>) = derivedStateOf {
    resolveHoliday(holidayTheme, today.value)
}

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
