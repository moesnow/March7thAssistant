package top.m7a.ui

import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.snapshots.Snapshot
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.yield
import org.junit.Assert.*
import org.junit.Test
import top.m7a.R
import top.m7a.systemBrand

class EvernightTest {
    private var now = 0L
    private var saved = ThemeMode.SYSTEM
    private var unlocked = false
    private var used = false
    private fun restore() = Appearance(saved, unlocked, used, { theme, egg, done ->
        saved = theme
        unlocked = egg
        done(true)
    }, { used = true }, { now })
    private var appearance = restore()
    private fun taps(source: TapSource, count: Int) = repeat(count) { appearance.tap(source) }

    @Test fun recentTaskUpdatesNameAndIconEvenWhenIntroEndsInBackgroundWithoutAnotherFrame() = runBlocking {
        for (christmas in listOf(false, true)) {
            val march = R.string.app_name to if (christmas) R.drawable.christmas_brand_logo else R.drawable.brand_logo
            val night = R.string.evernight_app_name to if (christmas) R.drawable.christmas_evernight_logo else R.drawable.evernight_logo
            val seen = mutableListOf<Pair<Int, Int>>()
            val observer = launch(start = CoroutineStart.UNDISPATCHED) {
                val holiday = mutableStateOf(if (christmas) HolidayKey(HOLIDAY_CHRISTMAS) else null)
                appearance.systemBrand(holiday).collect { seen.add(it.label to it.logo) }
            }
            if (!unlocked) {
                taps(TapSource.LOGO, 10)
                Snapshot.sendApplyNotifications()
                yield()
                assertEquals(listOf(march), seen)
                appearance.visible = false
                appearance.finishIntro()
            } else {
                appearance.select(ThemeMode.EVERNIGHT)
            }
            Snapshot.sendApplyNotifications()
            yield()
            appearance.select(ThemeMode.DARK)
            Snapshot.sendApplyNotifications()
            yield()
            observer.cancelAndJoin()
            assertEquals(listOf(march, night, march), seen)
        }
    }

    @Test fun christmasArtworkFollowsTheVisibleThemeAtTheIntroMidpoint() {
        val artwork = HolidayKey("christmas").artwork
        fun decoration(dark: Boolean = true) = artwork.banner(brandColors(dark, appearance.evernightActive).mode)
        fun logo() = brandLogoResource(appearance.evernightActive, artwork)
        assertEquals(R.drawable.christmas_light, decoration(dark = false).image)
        taps(TapSource.LOGO, 10)
        assertEquals(ThemeMode.EVERNIGHT, saved)
        assertEquals(R.drawable.christmas_dark, decoration().image)
        assertEquals(R.drawable.christmas_dark_ornament, decoration().ornament)
        assertEquals(R.drawable.christmas_brand_logo, logo())
        appearance.reveal()
        assertEquals(R.drawable.christmas_evernight, decoration().image)
        assertEquals(R.drawable.christmas_evernight_ornament, decoration().ornament)
        assertEquals(R.drawable.christmas_evernight_logo, logo())
        appearance.select(ThemeMode.DARK)
        assertEquals(R.drawable.christmas_dark, decoration().image)
        assertEquals(R.drawable.christmas_dark_ornament, decoration().ornament)
        assertEquals(R.drawable.christmas_brand_logo, logo())
    }

    @Test fun onlyNeutralEvernightNoticesOverrideTheIconTint() {
        val scheme = darkColorScheme()
        assertEquals(scheme.secondary, scheme.evernightNoticeTint(true, Tone.NEUTRAL))
        for (tone in Tone.entries) {
            if (tone != Tone.NEUTRAL) assertNull(scheme.evernightNoticeTint(true, tone))
            assertNull(scheme.evernightNoticeTint(false, tone))
        }
    }

    @Test fun logoAcceptsBothFiveSecondBoundaries() {
        taps(TapSource.LOGO, 4)
        now = 5_000
        taps(TapSource.LOGO, 1)
        assertEquals(TapHint(TapSource.LOGO, 10_000), appearance.hint)
        now = 10_000
        taps(TapSource.LOGO, 5)
        assertTrue(unlocked)
        assertEquals(ThemeMode.EVERNIGHT, saved)
        assertNull(appearance.hint)
        assertFalse(appearance.evernightActive)
        assertTrue(appearance.mascotDizzy)
        appearance.reveal()
        assertFalse(appearance.mascotDizzy)
        assertTrue(appearance.evernightActive)
        appearance.finishIntro()
        assertNull(appearance.intro)
    }

    @Test fun mascotAndLogoNeverPoolTapsOrWarnings() {
        taps(TapSource.MASCOT, 9)
        taps(TapSource.LOGO, 4)
        assertNull(appearance.hint)
        now = 10_000
        taps(TapSource.MASCOT, 1)
        assertEquals(TapSource.MASCOT, appearance.hint?.source)
        taps(TapSource.LOGO, 4)
        taps(TapSource.MASCOT, 4)
        assertFalse(unlocked)
        taps(TapSource.MASCOT, 1)
        assertTrue(unlocked)
    }

    @Test fun expiredWindowsRestartWithTheCurrentTap() {
        taps(TapSource.LOGO, 4)
        now = 5_001
        taps(TapSource.LOGO, 1)
        assertNull(appearance.hint)
        taps(TapSource.LOGO, 4)
        val firstHint = appearance.hint!!
        now = firstHint.until + 1
        taps(TapSource.LOGO, 5)
        assertFalse(unlocked)
        val secondHint = appearance.hint!!
        appearance.dismissHint(firstHint)
        assertEquals(secondHint, appearance.hint)
        appearance.dismissHint(secondHint)
        assertNull(appearance.hint)
        taps(TapSource.LOGO, 5)
        assertTrue(unlocked)
    }

    @Test fun onlyFirstUnlockPlaysAnIntroAndSelectionSurvivesRestart() {
        appearance.select(ThemeMode.EVERNIGHT)
        assertEquals(ThemeMode.SYSTEM, saved)
        taps(TapSource.LOGO, 10)
        appearance.finishIntro()
        assertTrue(appearance.evernightActive)
        appearance = restore()
        assertTrue(appearance.evernightActive)
        assertNull(appearance.intro)
        appearance.useShortcut()
        appearance.select(ThemeMode.LIGHT)
        appearance = restore()
        assertTrue(appearance.shortcutUsed)
        assertTrue(appearance.unlocked)
        taps(TapSource.MASCOT, 20)
        assertNull(appearance.hint)
        assertEquals(ThemeMode.LIGHT, appearance.mode)
        appearance.select(ThemeMode.EVERNIGHT)
        assertTrue(appearance.evernightActive)
        assertNull(appearance.intro)
    }

    @Test fun switchingAwayDuringIntroCancelsPendingReveal() {
        taps(TapSource.MASCOT, 15)
        appearance.select(ThemeMode.DARK)
        appearance.reveal()
        assertNull(appearance.intro)
        assertFalse(appearance.evernightActive)
        assertEquals(ThemeMode.DARK, saved)
        assertTrue(unlocked)
    }

    @Test fun failedSaveDoesNotUnlockAndNextSequenceCanRetry() {
        var result: ((Boolean) -> Unit)? = null
        appearance = Appearance(ThemeMode.LIGHT, false, false, { _, _, done -> result = done }, {}, { now })
        taps(TapSource.LOGO, 10)
        assertFalse(appearance.unlocked)
        result!!(false)
        assertEquals(ThemeMode.LIGHT, appearance.mode)
        assertNotNull(appearance.themeSave.failure)
        assertFalse(appearance.mascotDizzy)
        taps(TapSource.MASCOT, 15)
        now = 700
        result!!(true)
        assertNull(appearance.themeSave.failure)
        assertTrue(appearance.unlocked)
        assertEquals(700L, appearance.introStartedAt)
        appearance.select(ThemeMode.DARK)
        result!!(false)
        assertEquals(ThemeMode.EVERNIGHT, appearance.mode)
        assertNotNull(appearance.themeSave.failure)
    }

    @Test fun obsoleteSaveDoesNotReportFailureForANewerSelection() {
        val pending = mutableListOf<(Boolean) -> Unit>()
        appearance = Appearance(ThemeMode.LIGHT, false, false, { _, _, done -> pending.add(done) }, {}, { now })
        appearance.select(ThemeMode.DARK)
        appearance.select(ThemeMode.SYSTEM)
        pending.first()(false)
        assertNull(appearance.themeSave.failure)
        pending.last()(true)
        assertEquals(ThemeMode.SYSTEM, appearance.mode)
        assertNull(appearance.themeSave.failure)
    }

    @Test fun latestSaveFailureKeepsLastCommittedThemeAndReportsTheFailedAttempt() {
        val pending = mutableListOf<(Boolean) -> Unit>()
        appearance = Appearance(ThemeMode.LIGHT, false, false, { _, _, done -> pending.add(done) }, {}, { now })
        appearance.select(ThemeMode.DARK)
        appearance.select(ThemeMode.SYSTEM)
        pending.first()(true)
        pending.last()(false)
        assertEquals(ThemeMode.DARK, appearance.mode)
        assertNotNull(appearance.themeSave.failure)

        appearance.select(ThemeMode.SYSTEM)
        assertEquals(3, pending.size)
        pending.last()(true)
        assertEquals(ThemeMode.SYSTEM, appearance.mode)
        assertNull(appearance.themeSave.failure)
    }

    @Test fun hidingBeforeSaveCompletesSkipsIntro() {
        var result: ((Boolean) -> Unit)? = null
        appearance = Appearance(ThemeMode.LIGHT, false, false, { _, _, done -> result = done }, {}, { now })
        taps(TapSource.LOGO, 10)
        appearance.visible = false
        result!!(true)
        assertTrue(appearance.evernightActive)
        assertNull(appearance.intro)
        assertFalse(appearance.mascotDizzy)
    }

    @Test fun staleSelectionCannotRevealLockedTheme() {
        saved = ThemeMode.EVERNIGHT
        appearance = restore()
        assertFalse(appearance.unlocked)
        assertEquals(ThemeMode.SYSTEM, appearance.mode)
    }
}
