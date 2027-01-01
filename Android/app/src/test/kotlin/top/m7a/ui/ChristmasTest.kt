package top.m7a.ui

import androidx.compose.runtime.MonotonicFrameClock
import androidx.compose.ui.MotionDurationScale
import androidx.compose.ui.geometry.Offset
import kotlinx.coroutines.runBlocking
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.ZonedDateTime
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.m7a.R
import kotlin.math.abs

class ChristmasTest {
    @Test fun ornamentsStayOnTheirBranchesAtFullWidthAndOnNarrowScreens() {
        for ((brand, image, x) in listOf(
            Triple(brandColors(false, false), R.drawable.christmas_light_ornament, 34.06f),
            Triple(brandColors(true, false), R.drawable.christmas_dark_ornament, 34.06f),
            Triple(brandColors(true, true), R.drawable.christmas_evernight_ornament, 29.768f),
        )) {
            val banner = Christmas.artwork.banner(brand.mode)
            assertEquals(image, banner.ornament)
            for (scale in listOf(1f, .72f)) {
                val pivot = banner.pivot(scale)
                assertEquals(x * scale, pivot.x.value + 168f * scale, .001f)
                assertEquals(17.275f * scale, pivot.y.value, .001f)
            }
        }
    }

    private class FrameClock : MonotonicFrameClock {
        private var ms = 0L
        override suspend fun <R> withFrameNanos(onFrame: (Long) -> R): R {
            check(ms <= 1_000)
            return onFrame(ms * 1_000_000).also { ms += 10 }
        }
    }

    @Test fun swingDecaysToRestAndRepeatedTapsStartFromTheCurrentAngle() {
        fun swing(from: Float): List<Float> {
            val frames = mutableListOf<Float>()
            runBlocking(FrameClock()) { swingOrnament(from) { angle, hold ->
                assertEquals(frames.size < 30, hold)
                frames.add(angle)
            } }
            assertEquals(91, frames.size) // 从 0 到 900 ms，每 10 ms 一帧。
            assertEquals(from, frames.first(), 0f)
            assertEquals(0f, frames.last(), 0f)
            assertTrue(frames.all { abs(it) <= 14.1f })
            return frames
        }
        val frames = swing(0f)
        assertEquals(14f, frames[10], .1f)
        assertTrue(frames[33] < 0f && frames[55] > 0f && frames[78] < 0f)
        assertTrue(abs(frames[33]) > frames[55] && frames[55] > abs(frames[78]))
        assertTrue(swing(frames[10])[10] < 0f)
        assertTrue(swing(frames[33])[10] > 0f)
    }

    @Test fun highlightStartsImmediatelyAndBrightensFromTheCurrentLevelOnRetap() {
        fun fade(from: Float, lit: Boolean): List<Float> {
            val frames = mutableListOf<Float>()
            runBlocking(FrameClock()) { fadeOrnament(from, lit) { frames.add(it) } }
            return frames
        }
        assertEquals(listOf(1f), fade(0f, true))
        val dimming = fade(1f, false)
        assertEquals(61, dimming.size)
        assertEquals(.84375f, dimming[15], .0001f)
        assertEquals(.5f, dimming[30], .0001f)
        assertEquals(0f, dimming.last(), 0f)
        val rising = fade(dimming[30], true)
        assertEquals(10, rising.size)
        assertEquals(dimming[30], rising.first(), 0f)
        assertTrue(rising.zipWithNext().all { (a, b) -> a < b })
        assertEquals(1f, rising.last(), 0f)
    }

    @Test fun disabledMotionHoldsHighlightWithoutSwingOrFade() {
        val reduced = object : MotionDurationScale { override val scaleFactor = 0f }
        val frames = mutableListOf<Pair<Float, Boolean>>()
        val highlights = mutableListOf<Float>()
        runBlocking(reduced) {
            swingOrnament(8f) { angle, hold -> frames.add(angle to hold) }
            fadeOrnament(.5f, true) { highlights.add(it) }
            fadeOrnament(1f, false) { highlights.add(it) }
        }
        assertEquals(listOf(0f to true, 0f to false), frames)
        assertEquals(listOf(1f, 0f), highlights)
    }

    @Test fun oneContinuousWindowAcrossFiveMidnightsEveryYear() {
        for (year in 2026..2027) {
            for (month in 1..12) {
                val days = (23..28).filter { holidayOn(LocalDate.of(year, month, it))?.id == "christmas" }
                assertEquals(if (month == 12) listOf(24, 25, 26, 27) else emptyList<Int>(), days)
            }
        }
        val zone = ZoneId.of("Asia/Shanghai")
        for (day in 23..27) {
            val before = LocalDate.of(2026, 12, day).atTime(23, 59, 59).atZone(zone)
            val next = before.plusSeconds(1)
            assertEquals(1_000L, millisToNextMidnight(before))
            assertEquals(1L, millisToNextMidnight(next.minusNanos(1)))
            assertEquals(if (day == 23) null else HolidayKey("christmas"), holidayOn(before.toLocalDate()))
            assertEquals(if (day == 27) null else HolidayKey("christmas"), holidayOn(next.toLocalDate()))
        }
    }

    @Test fun resumingOrChangingZonesUsesTheCurrentLocalDateAndNextMidnight() {
        val instant = Instant.parse("2026-12-27T16:01:00Z")
        val west = instant.atZone(ZoneId.of("America/Los_Angeles"))
        val east = instant.atZone(ZoneId.of("Asia/Shanghai"))
        assertEquals(HolidayKey("christmas"), holidayOn(west.toLocalDate()))
        assertNull(holidayOn(east.toLocalDate()))
        assertEquals(959 * 60_000L, millisToNextMidnight(west))
        assertEquals(1439 * 60_000L, millisToNextMidnight(east))
        val dst = ZonedDateTime.parse("2026-03-08T00:00:00-08:00[America/Los_Angeles]")
        assertEquals(23 * 3_600_000L, millisToNextMidnight(dst))
    }

    @Test fun everyBundledMascotHasAHatIncludingNewPoses() {
        // 从编译后的资源表取人偶，新增姿势时不依赖手工维护第二份文件名清单。
        val figures = R.drawable::class.java.fields.filter {
            it.name.startsWith("chibi_") || it.name == "overview_ok" ||
                (it.name.startsWith("evernight_") && it.name != "evernight_logo")
        }
        assertTrue(figures.isNotEmpty())
        for (figure in figures) {
            val hat = checkNotNull(hatPlacement(figure.getInt(null))) { "缺少圣诞帽定位：${figure.name}" }
            assertTrue(figure.name, hat.left >= 0 && hat.width > 0 && hat.left + hat.width <= 1)
        }
        for (pose in listOf(R.drawable.chibi_dizzy, R.drawable.evernight_wave)) {
            assertEquals(0f, checkNotNull(hatPlacement(pose)).headroom, 0f)
        }
        assertNull(hatPlacement(R.drawable.evey_floating))
    }

    @Test fun seasonalLogosAreCompleteImagesAndRestoreTheOriginalsAtMidnight() {
        for (day in 23..28) {
            val holiday = resolveHoliday(HOLIDAY_AUTO, LocalDate.of(2026, 12, day))?.artwork
            val ordinary = brandLogoResource(evernight = false, holiday = holiday)
            val evernight = brandLogoResource(evernight = true, holiday = holiday)
            assertEquals(if (day in 24..27) R.drawable.christmas_brand_logo else R.drawable.brand_logo, ordinary)
            assertEquals(if (day in 24..27) R.drawable.christmas_evernight_logo else R.drawable.evernight_logo, evernight)
            assertNull(hatPlacement(ordinary))
            assertNull(hatPlacement(evernight))
        }
    }

    @Test fun halfBodyHatsFitInsideTheGuideAndEmptyOrFilteredLogCards() {
        for ((half, full) in listOf(
            R.drawable.chibi_ok to R.drawable.overview_ok,
            R.drawable.evernight_ok to R.drawable.evernight_overview_ok,
        )) {
            val hat = checkNotNull(hatPlacement(half))
            assertFalse(hat == hatPlacement(full))
            // 按整幅宽度计算帽尖的最大外扩量，Fit 留白只会进一步缩小它。
            assertTrue(hat.headroom * 112f < 16f) // GuideScreen 的 PanelCard
            assertTrue(hat.headroom * 150f < 24f) // LogsScreen 的空列表和无匹配提示
        }
    }

    @Test fun draggingTheHatUsesItsRotatedCoordinatesAboveTheOriginalHead() {
        val placement = HatPlacement(.1f, -.2f, .6f, 90f)
        val center = Offset(.4f, -.05f)
        val point = placement.toHat(center + Offset(.075f, .15f), aspect = .5f)
        assertEquals(.75f, point.x, .0001f)
        assertEquals(.25f, point.y, .0001f)
        assertTrue(placement.toHat(Offset(.1f, .2f), aspect = .5f).y > 1f)
    }
}
