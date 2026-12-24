package top.m7a.ui

import androidx.compose.ui.geometry.Offset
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

class ChristmasTest {
    @Test fun oneContinuousWindowAcrossFiveMidnightsEveryYear() {
        for (year in 2026..2027) {
            for (month in 1..12) {
                val days = (23..28).filter { isChristmas(LocalDate.of(year, month, it)) }
                assertEquals(if (month == 12) listOf(24, 25, 26, 27) else emptyList<Int>(), days)
            }
        }
        val zone = ZoneId.of("Asia/Shanghai")
        for (day in 23..27) {
            val before = LocalDate.of(2026, 12, day).atTime(23, 59, 59).atZone(zone)
            val next = before.plusSeconds(1)
            assertEquals(1_000L, millisToNextMidnight(before))
            assertEquals(1L, millisToNextMidnight(next.minusNanos(1)))
            assertEquals(day != 23, isChristmas(before.toLocalDate()))
            assertEquals(day != 27, isChristmas(next.toLocalDate()))
        }
    }

    @Test fun resumingOrChangingZonesUsesTheCurrentLocalDateAndNextMidnight() {
        val instant = Instant.parse("2026-12-27T16:01:00Z")
        val west = instant.atZone(ZoneId.of("America/Los_Angeles"))
        val east = instant.atZone(ZoneId.of("Asia/Shanghai"))
        assertTrue(isChristmas(west.toLocalDate()))
        assertFalse(isChristmas(east.toLocalDate()))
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
            val christmas = isChristmas(LocalDate.of(2026, 12, day))
            val ordinary = brandLogoResource(evernight = false, christmas = christmas)
            val evernight = brandLogoResource(evernight = true, christmas = christmas)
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
