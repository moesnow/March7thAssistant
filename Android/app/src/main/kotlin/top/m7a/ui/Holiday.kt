package top.m7a.ui

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.Handler
import android.os.Looper
import androidx.annotation.StringRes
import androidx.compose.runtime.Composable
import androidx.compose.runtime.compositionLocalOf
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.LifecycleStartEffect
import java.time.LocalDate
import java.time.ZonedDateTime

internal data class HolidayDefinition(
    val id: String,
    val priority: Int,
    val active: (LocalDate) -> Boolean,
    @param:StringRes val ornamentLabel: Int,
    val artwork: HolidayArt,
    val variant: (LocalDate) -> String? = { null },
    val variants: Map<String, HolidayArt> = emptyMap(),
) {
    // 变体在定义处用 artwork.copy(...) 只替换差异项。
    fun artworkFor(variant: String?) = variants[variant] ?: artwork
}

internal val holidays = listOf(Christmas)

internal data class HolidayKey(val id: String, val variant: String? = null) {
    val definition get() = holidays.single { it.id == id }
    val artwork get() = definition.artworkFor(variant)
}

internal val LocalHoliday = compositionLocalOf<HolidayKey?> { null }

/** 先按优先级选活动，再选变体。登记项的优先级由测试校验为唯一值。 */
internal fun holidayOn(date: LocalDate, definitions: List<HolidayDefinition> = holidays): HolidayKey? {
    val selected = definitions.filter { it.active(date) }.maxByOrNull { it.priority } ?: return null
    return HolidayKey(selected.id, selected.variant(date))
}

internal fun millisToNextMidnight(now: ZonedDateTime): Long {
    val next = now.toLocalDate().plusDays(1).atStartOfDay(now.zone)
    return (next.toInstant().toEpochMilli() - now.toInstant().toEpochMilli()).coerceAtLeast(1L)
}

/** 外观按设备的本地日历变化，独立于游戏日及任务调度。可见期间只等下一次零点。 */
@Composable
internal fun rememberHoliday(): HolidayKey? {
    val context = LocalContext.current
    var active by remember { mutableStateOf(holidayOn(LocalDate.now())) }
    val clock = remember {
        object : BroadcastReceiver(), Runnable {
            val handler = Handler(Looper.getMainLooper())

            override fun onReceive(context: Context, intent: Intent) = run()

            override fun run() {
                handler.removeCallbacks(this)
                val now = ZonedDateTime.now()
                active = holidayOn(now.toLocalDate())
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
    return active
}
