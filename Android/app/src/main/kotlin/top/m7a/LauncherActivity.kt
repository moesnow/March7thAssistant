package top.m7a

import android.app.Activity
import android.content.ComponentName
import android.content.Intent
import android.os.Bundle

/** 桌面别名可能随时被禁用。以固定组件打开或复用主任务，避免最近任务依赖旧别名。 */
class LauncherActivity : Activity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        val main = Intent.makeMainActivity(ComponentName(this, MainActivity::class.java))
        startActivity(main.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        finish()
    }
}
