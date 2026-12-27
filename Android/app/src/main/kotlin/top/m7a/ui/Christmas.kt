package top.m7a.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.compositionLocalOf
import java.time.LocalDate
import java.time.ZonedDateTime

internal val LocalChristmas = compositionLocalOf { false }

internal fun isChristmas(date: LocalDate) = date.monthValue == 12 && date.dayOfMonth in 24..27

internal fun millisToNextMidnight(now: ZonedDateTime): Long {
    val next = now.toLocalDate().plusDays(1).atStartOfDay(now.zone)
    return (next.toInstant().toEpochMilli() - now.toInstant().toEpochMilli()).coerceAtLeast(1L)
}

@Composable
internal fun rememberChristmas(): Boolean = rememberActiveHoliday(HOLIDAY_AUTO) == HOLIDAY_CHRISTMAS
