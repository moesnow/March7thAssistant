package top.m7a.ui

import java.time.LocalDate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.fail
import org.junit.Test
import top.m7a.R

class HolidayTest {
    private fun assertNoPriorityTies(definitions: List<HolidayDefinition>) {
        for ((priority, group) in definitions.groupBy { it.priority }) {
            if (group.size < 2) continue
            var day = LocalDate.of(1901, 1, 1)
            while (day.year <= 2100) {
                val active = group.filter { it.active(day) }
                if (active.size > 1) fail("$day 的外观 ${active.map { it.id }} 使用了相同优先级 $priority")
                day = day.plusDays(1)
            }
        }
    }

    @Test fun registeredIdsAreUniqueIncludingAutoAndOffAndOverlappingDatesHaveNoTies() {
        val options = holidayOptions()
        assertEquals(options.size, options.distinctBy { it.id }.size)
        assertNoPriorityTies(holidays)
    }

    // 两套独立登记的测试外观。借用现有字符串和图标作为可区分的资源，不向正式注册表添加示例。
    private val spring2027 = HolidayDefinition(
        id = "spring_festival_2027",
        label = R.string.app_name,
        priority = 10,
        active = { it in LocalDate.of(2027, 1, 30)..LocalDate.of(2027, 2, 20) },
        ornamentLabel = R.string.home_christmas_ornament,
        artwork = Christmas.artwork.copy(logo = R.drawable.brand_logo),
    )
    private val spring2028 = HolidayDefinition(
        id = "spring_festival_2028",
        label = R.string.evernight_app_name,
        priority = 10,
        active = { it in LocalDate.of(2028, 1, 19)..LocalDate.of(2028, 2, 9) },
        ornamentLabel = R.string.home_christmas_ornament,
        artwork = Christmas.artwork.copy(logo = R.drawable.evernight_logo),
    )

    @Test fun autoUsesOnlyTheRegisteredYearWithinItsOwnDates() {
        val themes = listOf(Christmas, spring2027, spring2028)
        assertNoPriorityTies(themes)
        for ((date, expected) in listOf(
            "2027-01-29" to null, "2027-01-30" to spring2027.id,
            "2027-02-20" to spring2027.id, "2027-02-21" to null,
            "2028-01-18" to null, "2028-01-19" to spring2028.id,
            "2028-02-09" to spring2028.id, "2028-02-10" to null,
            "2039-01-17" to null, // 生肖相同也不复用 2027 年外观。
            "2039-12-24" to Christmas.id,
        )) {
            assertEquals(date, expected?.let { HolidayKey(it) }, resolveHoliday(HOLIDAY_AUTO, LocalDate.parse(date), themes))
        }
        assertNull(resolveHoliday(HOLIDAY_AUTO, LocalDate.of(2028, 1, 26), listOf(Christmas, spring2027)))
    }

    @Test fun annualOptionsKeepTheirLabelsAndManualChoiceAcrossYears() {
        val themes = listOf(Christmas, spring2027, spring2028)
        assertEquals(
            listOf(
                HolidayOption("spring_festival_2027", R.string.app_name),
                HolidayOption("spring_festival_2028", R.string.evernight_app_name),
            ),
            holidayOptions(themes).takeLast(2),
        )
        val saved = normalizeHolidayPreference(spring2027.id, themes)
        assertEquals(spring2027.label, holidayOptionLabel(saved, themes))
        for (date in listOf("2027-12-25", "2027-12-31", "2028-01-01", "2028-01-26", "2039-01-17")) {
            val key = checkNotNull(resolveHoliday(saved, LocalDate.parse(date), themes))
            assertEquals(date, HolidayKey(spring2027.id), key)
            assertSame(spring2027.artwork, themes.single { it.id == key.id }.artworkFor(key.variant))
        }
        assertEquals(HolidayKey(spring2028.id), resolveHoliday(spring2028.id, LocalDate.of(2027, 2, 6), themes))
        assertNull(resolveHoliday(HOLIDAY_OFF, LocalDate.of(2028, 1, 26), themes))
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

    @Test fun manualSelectionStillUpdatesVariantsOutsideTheCalendarWindow() {
        val day = LocalDate.of(2027, 1, 1)
        val forced = Christmas.copy(
            id = "manual",
            variant = { if (it == day) "special" else null },
            variants = mapOf("special" to Christmas.artwork.copy(hat = R.drawable.evey_folded)),
        )
        val definitions = listOf(forced)
        assertNull(resolveHoliday(HOLIDAY_AUTO, day, definitions))
        val special = checkNotNull(resolveHoliday(forced.id, day, definitions))
        assertEquals(HolidayKey(forced.id, "special"), special)
        assertEquals(R.drawable.evey_folded, forced.artworkFor(special.variant).hat)
        val ordinary = checkNotNull(resolveHoliday(forced.id, day.plusDays(1), definitions))
        assertEquals(HolidayKey(forced.id), ordinary)
        assertSame(forced.artwork, forced.artworkFor(ordinary.variant))
    }

    @Test fun autoModeFollowsCalendarAndRecoversAfterHolidayEnds() {
        assertNull(resolveHoliday(HOLIDAY_AUTO, LocalDate.of(2026, 12, 23)))
        for (day in 24..27) {
            assertEquals(HolidayKey(HOLIDAY_CHRISTMAS), resolveHoliday(HOLIDAY_AUTO, LocalDate.of(2026, 12, day)))
        }
        assertNull(resolveHoliday(HOLIDAY_AUTO, LocalDate.of(2026, 12, 28)))
    }

    @Test fun manualAndOffModesOverrideCalendarAcrossMidnights() {
        val dates = listOf(
            LocalDate.of(2026, 6, 1),
            LocalDate.of(2026, 12, 23),
            LocalDate.of(2026, 12, 24),
            LocalDate.of(2026, 12, 27),
            LocalDate.of(2026, 12, 28),
        )
        for (date in dates) {
            assertEquals(HolidayKey(HOLIDAY_CHRISTMAS), resolveHoliday(HOLIDAY_CHRISTMAS, date))
            assertNull(resolveHoliday(HOLIDAY_OFF, date))
        }
    }

    @Test fun legacyMissingOrUnknownPreferenceFallsBackToAuto() {
        for (legacy in listOf(null, "", "unknown_future_holiday", "AUTO")) {
            assertEquals(HOLIDAY_AUTO, normalizeHolidayPreference(legacy))
            assertEquals(R.string.holiday_auto, holidayOptionLabel(legacy))
            assertNull(resolveHoliday(legacy, LocalDate.of(2026, 12, 23)))
            assertEquals(HolidayKey(HOLIDAY_CHRISTMAS), resolveHoliday(legacy, LocalDate.of(2026, 12, 24)))
        }
    }

    @Test fun holidayOptionsAndFutureRegistrySupportPriorityAndManualSelection() {
        assertEquals(
            listOf(
                HolidayOption(HOLIDAY_AUTO, R.string.holiday_auto),
                HolidayOption(HOLIDAY_OFF, R.string.holiday_off),
                HolidayOption(HOLIDAY_CHRISTMAS, R.string.holiday_christmas),
            ),
            holidayOptions(listOf(Christmas)),
        )
        val event = Christmas.copy(
            id = "event",
            priority = 10,
            active = { !it.isBefore(LocalDate.of(2027, 2, 1)) && !it.isAfter(LocalDate.of(2027, 3, 7)) },
        )
        val birthday = Christmas.copy(
            id = "birthday",
            priority = 30,
            active = { it.monthValue == 3 && it.dayOfMonth == 7 },
        )
        val themes = listOf(Christmas, event, birthday)
        assertEquals(
            listOf(HOLIDAY_AUTO, HOLIDAY_OFF, HOLIDAY_CHRISTMAS, "event", "birthday"),
            holidayOptions(themes).map { it.id },
        )
        assertEquals(HolidayKey("event"), resolveHoliday(HOLIDAY_AUTO, LocalDate.of(2027, 3, 6), themes))
        assertEquals(HolidayKey("birthday"), resolveHoliday(HOLIDAY_AUTO, LocalDate.of(2027, 3, 7), themes))
        assertNull(resolveHoliday(HOLIDAY_AUTO, LocalDate.of(2027, 3, 8), themes))
        assertEquals(HolidayKey("birthday"), resolveHoliday("birthday", LocalDate.of(2027, 6, 1), themes))
        assertEquals(HolidayKey("event"), resolveHoliday("event", LocalDate.of(2027, 3, 7), themes))
        assertNull(resolveHoliday(HOLIDAY_OFF, LocalDate.of(2027, 3, 7), themes))
    }

    @Test fun holidaySelectionIsIndependentOfThemeModeAndSurvivesRestart() {
        var savedTheme = ThemeMode.LIGHT
        var savedHoliday = HOLIDAY_AUTO
        var unlocked = true
        fun restore() = Appearance(
            savedTheme = savedTheme,
            unlocked = unlocked,
            shortcutUsed = false,
            saveTheme = { theme, egg, done ->
                savedTheme = theme
                unlocked = egg
                done(true)
            },
            saveShortcutUsed = {},
            now = { 0L },
            savedHoliday = savedHoliday,
            saveHoliday = { holiday, done ->
                savedHoliday = holiday
                done(true)
            },
        )

        var appearance = restore()
        assertEquals(ThemeMode.LIGHT, appearance.mode)
        assertEquals(HOLIDAY_AUTO, appearance.holidayTheme)

        appearance.selectHoliday(HOLIDAY_CHRISTMAS)
        assertEquals(HOLIDAY_CHRISTMAS, appearance.holidayTheme)
        assertEquals(ThemeMode.LIGHT, appearance.mode)
        val ordinaryDay = LocalDate.of(2026, 6, 1)
        val holiday = resolveHoliday(appearance.holidayTheme, ordinaryDay)
        assertEquals(R.drawable.christmas_light, holiday?.artwork?.banner(brandColors(false, false).mode)?.image)

        // 切换深色、长夜、跟随系统，节日外观配置不受影响
        for (mode in listOf(ThemeMode.DARK, ThemeMode.EVERNIGHT, ThemeMode.SYSTEM, ThemeMode.LIGHT)) {
            appearance.select(mode)
            assertEquals(mode, appearance.mode)
            assertEquals(HOLIDAY_CHRISTMAS, appearance.holidayTheme)
            val active = resolveHoliday(appearance.holidayTheme, ordinaryDay)
            assertEquals(HolidayKey(HOLIDAY_CHRISTMAS), active)
            val expectedLogo = if (mode == ThemeMode.EVERNIGHT) {
                R.drawable.christmas_evernight_logo
            } else {
                R.drawable.christmas_brand_logo
            }
            assertEquals(expectedLogo, brandLogoResource(appearance.evernightActive, active?.artwork))
        }

        // 强制关闭在圣诞节当天也恢复日常图标
        appearance.selectHoliday(HOLIDAY_OFF)
        assertEquals(HOLIDAY_OFF, appearance.holidayTheme)
        assertEquals(ThemeMode.LIGHT, appearance.mode)
        val inactive = resolveHoliday(appearance.holidayTheme, LocalDate.of(2026, 12, 25))
        assertNull(inactive)
        assertEquals(R.drawable.brand_logo, brandLogoResource(evernight = false, holiday = inactive?.artwork))
        assertEquals(R.drawable.evernight_logo, brandLogoResource(evernight = true, holiday = inactive?.artwork))

        // 重启后保留各自的主题与节日外观设置
        appearance = restore()
        assertEquals(ThemeMode.LIGHT, appearance.mode)
        assertEquals(HOLIDAY_OFF, appearance.holidayTheme)
    }

    @Test fun failedAndOutOfOrderHolidaySavesPreserveCommittedPreference() {
        val pending = mutableListOf<(Boolean) -> Unit>()
        val appearance = Appearance(
            savedTheme = ThemeMode.DARK,
            unlocked = false,
            shortcutUsed = false,
            saveTheme = { _, _, done -> done(true) },
            saveShortcutUsed = {},
            now = { 0L },
            savedHoliday = null,
            saveHoliday = { _, done -> pending.add(done) },
        )
        assertEquals(HOLIDAY_AUTO, appearance.holidayTheme)

        appearance.selectHoliday(HOLIDAY_CHRISTMAS)
        appearance.selectHoliday(HOLIDAY_OFF)
        pending.first()(false)
        assertNull(appearance.themeSave.failure)
        pending.last()(true)
        assertEquals(HOLIDAY_OFF, appearance.holidayTheme)
        assertNull(appearance.themeSave.failure)

        appearance.selectHoliday(HOLIDAY_CHRISTMAS)
        pending.last()(false)
        assertEquals(HOLIDAY_OFF, appearance.holidayTheme)
        assertNotNull(appearance.themeSave.failure)

        appearance.selectHoliday(HOLIDAY_CHRISTMAS)
        pending.last()(true)
        assertEquals(HOLIDAY_CHRISTMAS, appearance.holidayTheme)
        assertNull(appearance.themeSave.failure)
    }
}
