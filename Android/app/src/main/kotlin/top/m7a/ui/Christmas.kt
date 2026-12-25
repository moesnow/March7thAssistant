package top.m7a.ui

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.Handler
import android.os.Looper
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

internal val LocalChristmas = compositionLocalOf { false }

internal fun isChristmas(date: LocalDate) = date.monthValue == 12 && date.dayOfMonth in 24..27

internal fun millisToNextMidnight(now: ZonedDateTime): Long {
    val next = now.toLocalDate().plusDays(1).atStartOfDay(now.zone)
    return (next.toInstant().toEpochMilli() - now.toInstant().toEpochMilli()).coerceAtLeast(1L)
}

/** 外观按设备的本地日历变化，独立于游戏日及任务调度。可见期间只等下一次零点。 */
@Composable
internal fun rememberChristmas(): Boolean {
    val context = LocalContext.current
    var active by remember { mutableStateOf(isChristmas(LocalDate.now())) }
    val clock = remember {
        object : BroadcastReceiver(), Runnable {
            val handler = Handler(Looper.getMainLooper())

            override fun onReceive(context: Context, intent: Intent) = run()

            override fun run() {
                handler.removeCallbacks(this)
                val now = ZonedDateTime.now()
                active = isChristmas(now.toLocalDate())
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
