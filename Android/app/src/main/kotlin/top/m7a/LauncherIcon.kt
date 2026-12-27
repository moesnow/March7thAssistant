package top.m7a

import android.content.ComponentName
import android.content.Context
import android.content.pm.PackageManager
import android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_DEFAULT
import android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_DISABLED
import android.content.pm.PackageManager.COMPONENT_ENABLED_STATE_ENABLED
import android.content.pm.PackageManager.DONT_KILL_APP
import android.os.Build
import android.util.Log
import androidx.annotation.DrawableRes

private const val MARCH = ".MarchLauncher"
// 新增节日头像时，将其对应的清单别名登记在这里。入口本身不再判断日期或用户偏好。
private val launcherByLogo = mapOf(
    R.drawable.brand_logo to MARCH,
    R.drawable.evernight_logo to ".EvernightLauncher",
    R.drawable.christmas_brand_logo to ".ChristmasMarchLauncher",
    R.drawable.christmas_evernight_logo to ".ChristmasEvernightLauncher",
)

/** 清单只默认启用日常三月七。旧版 Android 逐项生效，始终先打开新入口再关闭旧入口。 */
internal fun launcherChanges(@DrawableRes logo: Int, current: (String) -> Int): List<Pair<String, Int>> {
    val target = launcherByLogo.getValue(logo)
    val states = buildList {
        if (target != MARCH) add(target to COMPONENT_ENABLED_STATE_ENABLED)
        add(MARCH to if (target == MARCH) COMPONENT_ENABLED_STATE_DEFAULT else COMPONENT_ENABLED_STATE_DISABLED)
        for (alias in launcherByLogo.values) {
            if (alias != target && alias != MARCH) add(alias to COMPONENT_ENABLED_STATE_DEFAULT)
        }
    }
    return states.filter { (alias, state) -> current(alias) != state }
}

internal fun syncLauncherIcon(context: Context, @DrawableRes logo: Int) {
    fun component(alias: String) = ComponentName.createRelative(context, alias)
    try {
        val pm = context.packageManager
        val changes = launcherChanges(logo) { pm.getComponentEnabledSetting(component(it)) }
        if (changes.isEmpty()) return
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            pm.setComponentEnabledSettings(changes.map { (alias, state) ->
                PackageManager.ComponentEnabledSetting(component(alias), state, DONT_KILL_APP)
            })
        } else {
            for ((alias, state) in changes) {
                pm.setComponentEnabledSetting(component(alias), state, DONT_KILL_APP)
            }
        }
    } catch (error: RuntimeException) {
        // 桌面入口更新失败不影响已保存的主题，下次启动再同步。
        Log.w("M7ALauncher", "Cannot update launcher icon for $logo", error)
    }
}
