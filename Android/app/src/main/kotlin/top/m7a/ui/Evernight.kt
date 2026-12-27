package top.m7a.ui

import android.os.SystemClock
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import top.m7a.R

internal enum class TapSource(val count: Int, val windowMs: Long) {
    LOGO(5, 5_000), MASCOT(10, 10_000),
}

internal data class TapHint(val source: TapSource, val until: Long)
internal enum class IntroPhase { BEFORE_SWITCH, AFTER_SWITCH }

internal val LocalAppearance = staticCompositionLocalOf<Appearance> { error("Appearance is missing") }

private enum class TapResult { HINT, UNLOCK }

internal const val INTRO_MS = 5_200L
internal const val HINT_MS = 5_000L
private const val UNLOCK_TAPS = 5

/** 每个入口独立维护滑动窗口。提示出现后，只数同一入口接下来的五次点击。 */
private class TapSequence(private val source: TapSource) {
    private val taps = ArrayDeque<Long>()
    private var hintUntil: Long? = null

    fun record(now: Long): TapResult? {
        val until = hintUntil
        if (until != null) {
            if (now <= until) {
                taps.addLast(now)
                return if (taps.size == UNLOCK_TAPS) TapResult.UNLOCK else null
            }
            taps.clear()
            hintUntil = null
        }
        while (taps.isNotEmpty() && now - taps.first() > source.windowMs) taps.removeFirst()
        taps.addLast(now)
        if (taps.size < source.count) return null
        taps.clear()
        hintUntil = now + HINT_MS
        return TapResult.HINT
    }
}

/** 只有主题、节日外观、解锁和首页捷径的使用记录持久化；提示与首次动画只属于当前界面。 */
internal class Appearance(
    savedTheme: ThemeMode,
    unlocked: Boolean,
    shortcutUsed: Boolean,
    private val saveTheme: (ThemeMode, Boolean, (Boolean) -> Unit) -> Unit,
    private val saveShortcutUsed: () -> Unit,
    private val now: () -> Long = SystemClock::elapsedRealtime,
    savedHoliday: String? = HOLIDAY_AUTO,
    private val saveHoliday: (String, (Boolean) -> Unit) -> Unit = { _, done -> done(true) },
) {
    var unlocked by mutableStateOf(unlocked)
        private set
    var mode by mutableStateOf(if (savedTheme == ThemeMode.EVERNIGHT && !unlocked) ThemeMode.SYSTEM else savedTheme)
        private set
    var holidayTheme by mutableStateOf(normalizeHolidayPreference(savedHoliday))
        private set
    var shortcutUsed by mutableStateOf(shortcutUsed)
        private set
    var hint by mutableStateOf<TapHint?>(null)
        private set
    var intro by mutableStateOf<IntroPhase?>(null)
        private set
    var introStartedAt = 0L
        private set
    val mascotDizzy get() = hint != null || intro == IntroPhase.BEFORE_SWITCH
    val evernightActive get() = mode == ThemeMode.EVERNIGHT && intro != IntroPhase.BEFORE_SWITCH

    private var sequences = TapSource.entries.associateWith(::TapSequence)

    private var savingUnlock = false
    private var requestedMode: ThemeMode? = null
    private var requestId = 0L
    private var requestedHoliday: String? = null
    private var holidayRequestId = 0L
    val themeSave = SettingsSaveNotice(R.string.theme_save_failed)
    var visible = true

    fun tap(source: TapSource) {
        if (unlocked || savingUnlock) return
        val time = now()
        when (sequences.getValue(source).record(time)) {
            null -> Unit
            TapResult.HINT -> hint = TapHint(source, time + HINT_MS)
            TapResult.UNLOCK -> {
                savingUnlock = true
                changeTheme(ThemeMode.EVERNIGHT, firstUnlock = true)
            }
        }
    }

    fun select(theme: ThemeMode) {
        if (savingUnlock || theme == (requestedMode ?: mode) || (theme == ThemeMode.EVERNIGHT && !unlocked)) return
        changeTheme(theme, firstUnlock = false)
    }

    fun selectHoliday(preference: String) {
        val target = normalizeHolidayPreference(preference)
        if (target == (requestedHoliday ?: holidayTheme)) return
        val request = ++holidayRequestId
        requestedHoliday = target
        saveHoliday(target) { saved ->
            if (request == holidayRequestId) {
                requestedHoliday = null
                themeSave.report(saved)
            }
            if (saved) holidayTheme = target
        }
    }

    private fun changeTheme(theme: ThemeMode, firstUnlock: Boolean) {
        val request = ++requestId
        requestedMode = theme
        saveTheme(theme, firstUnlock || unlocked) { saved ->
            if (request == requestId) {
                requestedMode = null
                themeSave.report(saved)
            }
            if (firstUnlock) {
                savingUnlock = false
                hint = null
                sequences = TapSource.entries.associateWith(::TapSequence)
                if (saved) unlocked = true
            }
            if (saved) {
                mode = theme
                introStartedAt = now()
                intro = if (firstUnlock && visible) IntroPhase.BEFORE_SWITCH else null
            }
        }
    }

    fun dismissHint(shown: TapHint) {
        if (hint == shown) hint = null
    }

    fun reveal() {
        if (intro == IntroPhase.BEFORE_SWITCH) intro = IntroPhase.AFTER_SWITCH
    }

    fun finishIntro() {
        intro = null
    }

    fun useShortcut() {
        shortcutUsed = true
        saveShortcutUsed()
    }
}
