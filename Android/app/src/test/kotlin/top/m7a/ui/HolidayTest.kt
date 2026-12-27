package top.m7a.ui

import java.time.LocalDate
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.m7a.R

class HolidayTest {
    @Test fun autoModeFollowsCalendarAndRecoversAfterHolidayEnds() {
        assertNull(resolveHoliday(HOLIDAY_AUTO, LocalDate.of(2026, 12, 23)))
        for (day in 24..27) {
            assertEquals(HOLIDAY_CHRISTMAS, resolveHoliday(HOLIDAY_AUTO, LocalDate.of(2026, 12, day)))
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
            assertEquals(HOLIDAY_CHRISTMAS, resolveHoliday(HOLIDAY_CHRISTMAS, date))
            assertNull(resolveHoliday(HOLIDAY_OFF, date))
        }
    }

    @Test fun legacyMissingOrUnknownPreferenceFallsBackToAuto() {
        for (legacy in listOf(null, "", "unknown_future_holiday", "AUTO")) {
            assertEquals(HOLIDAY_AUTO, normalizeHolidayPreference(legacy))
            assertEquals(R.string.holiday_auto, holidayOptionLabel(legacy))
            assertNull(resolveHoliday(legacy, LocalDate.of(2026, 12, 23)))
            assertEquals(HOLIDAY_CHRISTMAS, resolveHoliday(legacy, LocalDate.of(2026, 12, 24)))
        }
    }

    @Test fun holidayOptionsAndFutureRegistrySupportPriorityAndManualSelection() {
        assertEquals(
            listOf(
                HolidayOption(HOLIDAY_AUTO, R.string.holiday_auto),
                HolidayOption(HOLIDAY_OFF, R.string.holiday_off),
                HolidayOption(HOLIDAY_CHRISTMAS, R.string.holiday_christmas),
            ),
            holidayOptions(),
        )
        val spring = HolidayTheme(
            id = "spring_festival",
            label = R.string.holiday_christmas,
            priority = 20,
            active = { !it.isBefore(LocalDate.of(2027, 2, 1)) && !it.isAfter(LocalDate.of(2027, 3, 7)) },
        )
        val birthday = HolidayTheme(
            id = "birthday",
            label = R.string.holiday_christmas,
            priority = 30,
            active = { it.monthValue == 3 && it.dayOfMonth == 7 },
        )
        val themes = Holidays + listOf(spring, birthday)
        assertEquals(
            listOf(HOLIDAY_AUTO, HOLIDAY_OFF, HOLIDAY_CHRISTMAS, "spring_festival", "birthday"),
            holidayOptions(themes).map { it.id },
        )
        assertEquals("spring_festival", resolveHoliday(HOLIDAY_AUTO, LocalDate.of(2027, 3, 6), themes))
        assertEquals("birthday", resolveHoliday(HOLIDAY_AUTO, LocalDate.of(2027, 3, 7), themes))
        assertNull(resolveHoliday(HOLIDAY_AUTO, LocalDate.of(2027, 3, 8), themes))
        assertEquals("birthday", resolveHoliday("birthday", LocalDate.of(2027, 6, 1), themes))
        assertEquals("spring_festival", resolveHoliday("spring_festival", LocalDate.of(2027, 3, 7), themes))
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
        assertEquals(R.drawable.christmas_light, brandColors(dark = false, evernight = false).christmasHero)

        // 切换深色、长夜、跟随系统，节日外观配置不受影响
        for (mode in listOf(ThemeMode.DARK, ThemeMode.EVERNIGHT, ThemeMode.SYSTEM, ThemeMode.LIGHT)) {
            appearance.select(mode)
            assertEquals(mode, appearance.mode)
            assertEquals(HOLIDAY_CHRISTMAS, appearance.holidayTheme)
            val christmas = resolveHoliday(appearance.holidayTheme, LocalDate.of(2026, 6, 1)) == HOLIDAY_CHRISTMAS
            assertTrue(christmas)
            val expectedLogo = if (mode == ThemeMode.EVERNIGHT) {
                R.drawable.christmas_evernight_logo
            } else {
                R.drawable.christmas_brand_logo
            }
            assertEquals(expectedLogo, brandLogoResource(mode == ThemeMode.EVERNIGHT, christmas))
        }

        // 强制关闭在圣诞节当天也恢复日常图标
        appearance.selectHoliday(HOLIDAY_OFF)
        assertEquals(HOLIDAY_OFF, appearance.holidayTheme)
        assertEquals(ThemeMode.LIGHT, appearance.mode)
        val christmasOff = resolveHoliday(appearance.holidayTheme, LocalDate.of(2026, 12, 25)) == HOLIDAY_CHRISTMAS
        assertFalse(christmasOff)
        assertEquals(R.drawable.brand_logo, brandLogoResource(evernight = false, christmas = christmasOff))
        assertEquals(R.drawable.evernight_logo, brandLogoResource(evernight = true, christmas = christmasOff))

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
