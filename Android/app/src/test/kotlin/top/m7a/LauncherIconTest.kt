package top.m7a

import android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_DEFAULT
import android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_DISABLED
import android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_ENABLED
import androidx.activity.OnBackPressedDispatcher
import androidx.activity.addCallback
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.snapshots.Snapshot
import java.io.File
import java.time.LocalDate
import javax.xml.parsers.DocumentBuilderFactory
import kotlinx.coroutines.CoroutineStart
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.yield
import org.junit.Assert.*
import org.junit.Test
import org.w3c.dom.Element
import top.m7a.ui.Appearance
import top.m7a.ui.Christmas
import top.m7a.ui.HOLIDAY_AUTO
import top.m7a.ui.HOLIDAY_CHRISTMAS
import top.m7a.ui.HOLIDAY_OFF
import top.m7a.ui.HolidayKey
import top.m7a.ui.ThemeMode
import top.m7a.ui.activeHoliday
import top.m7a.ui.brandLogoResource
import top.m7a.ui.resolveHoliday

class LauncherIconTest {
    private val overrides = mutableMapOf<String, Int>()
    private fun changes(brand: SystemBrand) = launcherChanges(brand) { overrides[it] ?: COMPONENT_ENABLED_STATE_DEFAULT }

    private fun changes(theme: ThemeMode, holiday: HolidayKey? = null): List<Pair<String, Int>> {
        val night = theme == ThemeMode.EVERNIGHT
        return changes(SystemBrand(night, brandLogoResource(night, holiday?.artwork)))
    }

    private fun active() = listOf(".MarchLauncher", ".EvernightLauncher", ".ChristmasMarchLauncher", ".ChristmasEvernightLauncher")
        .filter { alias ->
            when (overrides[alias]) {
                COMPONENT_ENABLED_STATE_ENABLED -> true
                COMPONENT_ENABLED_STATE_DISABLED -> false
                else -> alias == ".MarchLauncher"
            }
        }

    private val manifest by lazy {
        DocumentBuilderFactory.newInstance().newDocumentBuilder().parse(File("src/main/AndroidManifest.xml"))
    }

    @Test fun rootBackPreservesLauncherBehaviorWithoutTakingOverOtherTasks() {
        fun result(sdk: Int, root: Boolean, launcher: Boolean): List<String> {
            val calls = mutableListOf<String>()
            val dispatcher = OnBackPressedDispatcher { calls.add("default") }
            dispatcher.registerLauncherBack(sdk, root, launcher) {
                calls.add("background")
                true
            }
            dispatcher.onBackPressed()
            return calls
        }
        for (sdk in 29..37) {
            assertEquals(listOf(if (sdk >= 31) "background" else "default"), result(sdk, true, true))
            assertEquals(listOf("default"), result(sdk, false, true))
            // 直接从通知等入口启动，只有 Android 12–13 会按原版主组件的启动器身份退后台。
            assertEquals(listOf(if (sdk in 31..33) "background" else "default"), result(sdk, true, false))
        }
    }

    @Test fun pageBackHasPriorityAndRejectedBackgroundFallsBackOnlyOnce() {
        val calls = mutableListOf<String>()
        val dispatcher = OnBackPressedDispatcher { calls.add("default") }
        var canMove = false
        dispatcher.registerLauncherBack(35, taskRoot = true, fromLauncher = true) {
            calls.add("background")
            canMove
        }
        val page = dispatcher.addCallback { calls.add("page") }
        dispatcher.onBackPressed()
        assertEquals(listOf("page"), calls)
        page.isEnabled = false
        dispatcher.onBackPressed()
        assertEquals(listOf("page", "background", "default"), calls)
        canMove = true
        dispatcher.onBackPressed()
        assertEquals(listOf("page", "background", "default", "background"), calls)
    }

    @Test fun disablingAnAliasCannotTargetTheMainTask() {
        val activities = manifest.getElementsByTagName("activity")
        val byName = (0 until activities.length).map { activities.item(it) as Element }
            .associateBy { it.getAttribute("android:name") }
        val launcher = byName.getValue(".LauncherActivity")
        // 显式空值表示无亲和性，省略该属性则与主任务相同。
        assertTrue(launcher.hasAttribute("android:taskAffinity"))
        assertEquals("", launcher.getAttribute("android:taskAffinity"))
        assertEquals("true", launcher.getAttribute("android:excludeFromRecents"))
        assertEquals("false", launcher.getAttribute("android:exported"))
        val main = byName.getValue(".MainActivity")
        assertFalse(main.hasAttribute("android:taskAffinity"))
        assertEquals("singleTop", main.getAttribute("android:launchMode"))
        assertEquals(0, main.getElementsByTagName("intent-filter").length)
    }

    @Test fun allLaunchersForwardWithTheirOwnNameAndIcon() {
        val aliases = manifest.getElementsByTagName("activity-alias")
        val byName = (0 until aliases.length).map { aliases.item(it) as Element }
            .associateBy { it.getAttribute("android:name") }
        fun checkAlias(name: String, enabled: Boolean, label: String, icon: String) {
            val alias = byName.getValue(name)
            assertEquals(".LauncherActivity", alias.getAttribute("android:targetActivity"))
            assertEquals("true", alias.getAttribute("android:exported"))
            assertEquals(enabled.toString(), alias.getAttribute("android:enabled"))
            assertEquals(label, alias.getAttribute("android:label"))
            assertEquals(icon, alias.getAttribute("android:icon"))
            assertEquals(icon, alias.getAttribute("android:roundIcon"))
            val filter = alias.getElementsByTagName("intent-filter").item(0) as Element
            fun intent(tag: String) = (filter.getElementsByTagName(tag).item(0) as Element).getAttribute("android:name")
            assertEquals("android.intent.action.MAIN", intent("action"))
            assertEquals("android.intent.category.LAUNCHER", intent("category"))
        }
        checkAlias(".MarchLauncher", true, "@string/app_name", "@mipmap/ic_launcher")
        checkAlias(".EvernightLauncher", false, "@string/evernight_app_name", "@mipmap/ic_launcher_evernight")
        checkAlias(".ChristmasMarchLauncher", false, "@string/app_name", "@mipmap/ic_launcher_christmas")
        checkAlias(".ChristmasEvernightLauncher", false, "@string/evernight_app_name", "@mipmap/ic_launcher_christmas_evernight")
    }

    @Test fun launcherNamesStayInSimplifiedChineseAcrossLocalesAndBuildTypes() {
        val expected = mapOf("app_name" to "三月七小助手", "evernight_app_name" to "长夜月小助手")
        val defaults = mutableSetOf<String>()
        val parser = DocumentBuilderFactory.newInstance().newDocumentBuilder()
        val files = File("src").walkTopDown().maxDepth(4).filter {
            val dir = it.parentFile ?: return@filter false
            it.extension == "xml" && dir.name.startsWith("values") && dir.parentFile?.name == "res"
        }
        for (file in files) {
            val resources = parser.parse(file).documentElement.childNodes
            for (index in 0 until resources.length) {
                val entry = resources.item(index) as? Element ?: continue
                if (entry.tagName != "string" && !(entry.tagName == "item" && entry.getAttribute("type") == "string")) continue
                val name = entry.getAttribute("name")
                val label = expected[name] ?: continue
                assertEquals("$file: $name", label, entry.textContent)
                if (file.parentFile == File("src/main/res/values")) defaults += name
            }
        }
        assertEquals(expected.keys, defaults)
    }

    @Test fun allStandardThemesRestoreTheDefaultLauncherAndRepeatedSyncDoesNothing() {
        for (theme in ThemeMode.entries - ThemeMode.EVERNIGHT) {
            assertTrue(changes(theme).isEmpty())
            val enable = changes(ThemeMode.EVERNIGHT)
            assertEquals(listOf(
                ".EvernightLauncher" to COMPONENT_ENABLED_STATE_ENABLED,
                ".MarchLauncher" to COMPONENT_ENABLED_STATE_DISABLED,
            ), enable)
            overrides.putAll(enable)
            assertTrue(changes(ThemeMode.EVERNIGHT).isEmpty())
            val restore = changes(theme)
            assertEquals(listOf(
                ".MarchLauncher" to COMPONENT_ENABLED_STATE_DEFAULT,
                ".EvernightLauncher" to COMPONENT_ENABLED_STATE_DEFAULT,
            ), restore)
            overrides.putAll(restore)
            assertTrue(changes(theme).isEmpty())
        }
    }

    @Test fun launcherAndRecentsObserveSavedHolidayAndRoleEvenWithoutAnotherFrame() = runBlocking {
        val day = mutableStateOf(LocalDate.of(2026, 6, 1))
        var canSave = true
        val appearance = Appearance(
            savedTheme = ThemeMode.EVERNIGHT, unlocked = true, shortcutUsed = false,
            savedHoliday = HOLIDAY_CHRISTMAS, saveHoliday = { _, done -> done(canSave) },
            saveTheme = { _, _, done -> done(canSave) }, saveShortcutUsed = {}, now = { 0L },
        )
        val holiday = appearance.activeHoliday(day)
        val seen = mutableListOf<SystemBrand>()
        val observer = launch(start = CoroutineStart.UNDISPATCHED) {
            appearance.systemBrand(holiday).collect { brand ->
                seen.add(brand)
                overrides.putAll(changes(brand))
            }
        }
        suspend fun checkBrand(label: Int, logo: Int, alias: String) {
            Snapshot.sendApplyNotifications()
            yield()
            val brand = seen.last()
            assertEquals(label to logo, brand.label to brand.logo)
            assertTrue(changes(brand).isEmpty())
            assertEquals(listOf(alias), active())
        }
        checkBrand(R.string.evernight_app_name, R.drawable.christmas_evernight_logo, ".ChristmasEvernightLauncher")
        appearance.select(ThemeMode.DARK)
        checkBrand(R.string.app_name, R.drawable.christmas_brand_logo, ".ChristmasMarchLauncher")
        day.value = LocalDate.of(2026, 12, 25)
        canSave = false
        appearance.selectHoliday(HOLIDAY_OFF)
        checkBrand(R.string.app_name, R.drawable.christmas_brand_logo, ".ChristmasMarchLauncher")
        canSave = true
        appearance.selectHoliday(HOLIDAY_OFF)
        checkBrand(R.string.app_name, R.drawable.brand_logo, ".MarchLauncher")
        appearance.select(ThemeMode.EVERNIGHT)
        checkBrand(R.string.evernight_app_name, R.drawable.evernight_logo, ".EvernightLauncher")
        appearance.selectHoliday(HOLIDAY_AUTO)
        checkBrand(R.string.evernight_app_name, R.drawable.christmas_evernight_logo, ".ChristmasEvernightLauncher")
        day.value = LocalDate.of(2026, 12, 28)
        checkBrand(R.string.evernight_app_name, R.drawable.evernight_logo, ".EvernightLauncher")
        observer.cancelAndJoin()
        assertEquals(6, seen.size)
    }

    @Test fun annualArtworkWithoutAliasesKeepsTheSameCharacterAndAlwaysLeavesALauncher() {
        // 测试注册表用可区分的资源模拟新头像，不向正式清单加入年度款。
        val spring = Christmas.copy(
            id = "spring_festival_2027",
            active = { it in LocalDate.of(2027, 1, 30)..LocalDate.of(2027, 2, 20) },
            artwork = Christmas.artwork.copy(logo = R.drawable.chibi_full, evernightLogo = R.drawable.evernight_full),
        )
        val themes = listOf(Christmas, spring)
        for (night in listOf(false, true)) {
            val theme = if (night) ThemeMode.EVERNIGHT else ThemeMode.DARK
            val festive = if (night) ".ChristmasEvernightLauncher" else ".ChristmasMarchLauncher"
            val ordinary = if (night) ".EvernightLauncher" else ".MarchLauncher"
            for ((preference, day) in listOf(HOLIDAY_AUTO to "2027-01-30", spring.id to "2028-01-26")) {
                overrides.putAll(changes(theme, HolidayKey(HOLIDAY_CHRISTMAS)))
                assertEquals(listOf(festive), active())
                val key = checkNotNull(resolveHoliday(preference, LocalDate.parse(day), themes))
                assertEquals(HolidayKey(spring.id), key)
                val logo = brandLogoResource(night, spring.artworkFor(key.variant))
                assertEquals(if (night) R.drawable.evernight_full else R.drawable.chibi_full, logo)
                val brand = SystemBrand(night, logo)
                val steps = changes(brand)
                assertEquals(listOf(ordinary, festive), steps.map { it.first })
                overrides += steps.first()
                assertEquals(setOf(ordinary, festive), active().toSet())
                overrides.putAll(changes(brand))
                assertEquals(listOf(ordinary), active())
                assertTrue(changes(brand).isEmpty())
            }
        }
    }

    @Test fun changingRoleOrCrossingChristmasAlwaysEnablesTheNewEntryFirstAndResumesAfterInterruption() {
        val cases = mapOf(
            (ThemeMode.SYSTEM to null) to ".MarchLauncher",
            (ThemeMode.EVERNIGHT to null) to ".EvernightLauncher",
            (ThemeMode.DARK to HolidayKey(HOLIDAY_CHRISTMAS)) to ".ChristmasMarchLauncher",
            (ThemeMode.EVERNIGHT to HolidayKey(HOLIDAY_CHRISTMAS)) to ".ChristmasEvernightLauncher",
        )
        for ((from, old) in cases) for ((to, next) in cases) {
            overrides.clear()
            overrides.putAll(changes(from.first, from.second))
            assertEquals(listOf(old), active())
            val steps = changes(to.first, to.second)
            if (old == next) {
                assertTrue(steps.isEmpty())
                continue
            }
            assertEquals(2, steps.size)
            overrides += steps.first()
            assertEquals(setOf(old, next), active().toSet())
            assertEquals(steps.drop(1), changes(to.first, to.second))
            assertEquals(listOf(next), changes(from.first, from.second).map { it.first })
            overrides += steps.last()
            assertEquals(listOf(next), active())
            assertTrue(changes(to.first, to.second).isEmpty())
        }
    }
}
