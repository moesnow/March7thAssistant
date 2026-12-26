package top.m7a.ui

import java.time.LocalDate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Test
import top.m7a.R

class HolidayTest {
    @Test fun registeredDefinitionsHaveUniqueIdsAndExplicitPriorities() {
        assertEquals(holidays.size, holidays.distinctBy { it.id }.size)
        assertEquals(holidays.size, holidays.distinctBy { it.priority }.size)
    }

    @Test fun variantAndHolidayCanChangeOnConsecutiveDaysWithoutAnInactiveDay() {
        val start = LocalDate.of(2026, 12, 21)
        val base = Christmas.artwork
        val variation = base.copy(light = base.light.copy(ornament = R.drawable.christmas_dark_ornament))
        val long = Christmas.copy(
            id = "long", priority = 1, active = { it.dayOfMonth in 21..24 },
            variant = { if (it == start) "special" else null }, variants = mapOf("special" to variation),
        )
        val short = Christmas.copy(id = "short", priority = 2, active = { it.dayOfMonth in 23..24 })
        val expected = listOf(HolidayKey("long", "special"), HolidayKey("long"), HolidayKey("short"), HolidayKey("short"), null)
        for (definitions in listOf(listOf(long, short), listOf(short, long))) {
            assertEquals(expected, (0L..4L).map { holidayOn(start.plusDays(it), definitions) })
        }
        assertSame(variation, long.artworkFor("special"))
        assertSame(base, long.artworkFor(null))
        assertSame(base, long.artworkFor("unknown"))
        assertEquals(base.light.image, variation.light.image)
        assertSame(base.evernight, variation.evernight)
        assertEquals(base.folded, variation.folded)
    }

    @Test fun foldedAndWideOverlaysFollowTheDateAndDisappearOutsideEvernight() {
        val base = EveyArtwork(R.drawable.evey_folded, null)
        val wide = EveyArtwork(R.drawable.evey_wide, null)
        for (day in 23..28) {
            val active = holidayOn(LocalDate.of(2026, 12, day))?.artwork
            val decorated = day in 24..27
            assertEquals(if (decorated) base.copy(overlay = R.drawable.christmas_folded) else base,
                eveyArtwork(evernight = true, active))
            assertEquals(if (decorated) wide.copy(overlay = R.drawable.christmas_wide) else wide,
                eveyArtwork(evernight = true, active, wide = true))
            assertNull(eveyArtwork(evernight = false, active))
            assertNull(eveyArtwork(evernight = false, active, wide = true))
        }
        val noLayers = Christmas.artwork.copy(folded = null, wide = null)
        assertEquals(base, eveyArtwork(true, noLayers))
        assertEquals(wide, eveyArtwork(true, noLayers, wide = true))
    }

    @Test fun headwearFollowsTheResolvedCharacterIncludingTheOrdinaryDizzyFallback() {
        val distinct = Christmas.artwork.copy(evernightHat = R.drawable.evey_folded)
        for ((ordinary, evernight) in evernightPoses) {
            assertEquals(R.drawable.christmas_hat, Christmas.artwork.hatFor(evernight))
            assertEquals(distinct.hat, distinct.hatFor(ordinary))
            assertEquals(distinct.evernightHat, distinct.hatFor(evernight))
        }
        assertFalse(R.drawable.chibi_dizzy in evernightPoses)
        assertEquals(distinct.hat, distinct.hatFor(R.drawable.chibi_dizzy))
    }
}
