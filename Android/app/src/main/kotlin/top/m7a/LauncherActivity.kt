package top.m7a

import android.app.Activity
import android.content.ComponentName
import android.content.Intent
import android.os.Build
import android.os.Bundle
import androidx.activity.OnBackPressedDispatcher
import androidx.activity.addCallback

internal const val EXTRA_FROM_LAUNCHER = "top.m7a.extra.FROM_LAUNCHER"

/** 桌面别名可能随时被禁用。以固定组件打开或复用主任务，避免最近任务依赖旧别名。 */
class LauncherActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val main = Intent.makeMainActivity(ComponentName(this, MainActivity::class.java))
        main.putExtra(EXTRA_FROM_LAUNCHER, true)
        startActivity(main.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        finish()
    }
}

/** 恢复桌面入口直接指向 MainActivity 时，系统在任务根按返回键的行为。 */
internal fun OnBackPressedDispatcher.registerLauncherBack(
    sdk: Int,
    taskRoot: Boolean,
    fromLauncher: Boolean,
    moveToBack: () -> Boolean,
) {
    if (!taskRoot || sdk < Build.VERSION_CODES.S) return
    // Android 12–13 还会查主组件是否有桌面入口，14 起仅对从桌面启动的任务退后台。
    if (!fromLauncher && sdk >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) return
    addCallback {
        if (!moveToBack()) {
            // 系统拒绝移动任务时，将这次返回交还默认处理，避免再次调用自身。
            isEnabled = false
            try {
                onBackPressed()
            } finally {
                isEnabled = true
            }
        }
    }
}
