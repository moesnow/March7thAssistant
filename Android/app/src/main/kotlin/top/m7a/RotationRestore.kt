package top.m7a

import android.content.Context
import android.util.Log
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

/**
 * 多账号轮转进行中持久化权限和最后区服。
 * 小助手异常退出时设备端会话可能没能正常收尾，下次启动据此清理残留游戏进程。
 */
internal object RotationRestore {
    private const val PREF = "rotation-restore"
    private const val KEY_PRIVILEGE = "privilege"
    private const val KEY_LAST_CLIENT = "last-client"
    private val recovering = AtomicBoolean()
    /** 同一次进程生命周期内恢复成功一次即可，避免 Shizuku 绑定/授权回调重复 force-stop。 */
    @Volatile private var restored = false

    fun mark(context: Context, client: GameClient, privilege: Privilege) {
        context.getSharedPreferences(PREF, Context.MODE_PRIVATE).edit()
            .putString(KEY_PRIVILEGE, privilege.name)
            .putString(KEY_LAST_CLIENT, client.id)
            .commit()
    }

    fun markCurrent(context: Context, client: GameClient) {
        context.getSharedPreferences(PREF, Context.MODE_PRIVATE).edit()
            .putString(KEY_LAST_CLIENT, client.id)
            .apply()
    }

    fun clear(context: Context) {
        context.getSharedPreferences(PREF, Context.MODE_PRIVATE).edit().clear().commit()
    }

    /** App 重启时调用；只有成功清理后才清除标记，失败留给下次启动再试。 */
    fun recover(context: Context) {
        if (restored || !recovering.compareAndSet(false, true)) return
        try {
            val prefs = context.getSharedPreferences(PREF, Context.MODE_PRIVATE)
            val lastClient = prefs.getString(KEY_LAST_CLIENT, null)
                ?.let { id -> GameClient.entries.firstOrNull { it.id == id } }
            val privilege = prefs.getString(KEY_PRIVILEGE, null)
                ?.let { runCatching { Privilege.valueOf(it) }.getOrNull() } ?: Privilege.SHIZUKU
            if (cleanupResidualClient(lastClient, privilege, residualSession = true)) {
                clear(context)
                restored = true
            }
        } finally {
            recovering.set(false)
        }
    }
}

/**
 * 只停掉残留的最后一个区服进程，不再拉起任何区服 App，避免手机前台自动跳到游戏。
 * 设备端服务因连接 EOF 退出并释放虚拟屏，留一点收尾时间，避免 Watchdog 再把游戏拉回旧屏。
 */
internal fun initialClientRestoreCommand(
    lastClient: GameClient? = null,
    residualSession: Boolean = false,
): String? {
    val packageName = lastClient?.packageName ?: return null
    return buildString {
        append("am force-stop '$packageName'; ")
        if (residualSession) append("sleep 1; ")
    }
}

/** 以 Shell/Root 身份清理残留游戏进程，不启动任何 Activity。 */
internal fun cleanupResidualClient(
    lastClient: GameClient?,
    privilege: Privilege = Privilege.SHIZUKU,
    residualSession: Boolean = false,
): Boolean {
    val command = initialClientRestoreCommand(lastClient, residualSession) ?: return true
    return runCatching {
        val process = when (privilege) {
            Privilege.SHIZUKU -> startShizukuCommand(arrayOf("/system/bin/sh", "-c", command))
            Privilege.ROOT -> startRootCommand(command)
        }
        val finished = try {
            process.waitFor(10, TimeUnit.SECONDS)
        } finally {
            process.destroy()
        }
        if (!finished || process.exitValue() != 0) {
            Log.w("M7ATask", "清理残留游戏进程命令未完成：${lastClient?.id}")
            false
        } else {
            true
        }
    }.onFailure { error ->
        Log.w("M7ATask", "清理残留游戏进程失败：${lastClient?.id}", error)
    }.getOrDefault(false)
}
