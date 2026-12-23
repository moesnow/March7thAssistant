package top.m7a

/** 点「授权」以后，权限引导第 3 步怎么显示。 */
enum class ShizukuPrompt {
    /** 还没点，或者正在等授权窗口。 */
    NONE,
    /** 授权窗口弹出来了，用户点了「拒绝」。 */
    DENIED,
    /** 授权窗口没弹出来，或者用户说没看到：改为到授权服务里手动打开开关。 */
    NOT_SHOWN,
}

/** 判定授权窗口没弹出来的依据，随使用统计上报，和服务端 policy.py 的 SHIZUKU_PROMPT_RESULTS 一致。 */
internal enum class PromptMiss(val usage: String) {
    /** 点了以后界面一直没被盖住。 */
    TIMEOUT("timeout"),
    /** 界面被盖住过，回到小助手以后一直没有结果。 */
    CLOSED("closed"),
    /** 界面没被盖住就收到拒绝：服务直接回绝了。 */
    SILENT_DENIAL("silent_denial"),
    /** 请求本身就出错了。 */
    REQUEST_FAILED("request_failed"),
}

/** 点「授权」后等这么久，小助手的界面一直没被盖住，就算授权窗口没弹出来。 */
internal const val PROMPT_TIMEOUT_MS = 3_000L

/** 授权窗口盖住小助手以后又关了，回到小助手再等这么久还没有结果，就算窗口没让用户选就关了。 */
internal const val PROMPT_RESUME_GRACE_MS = 1_500L

/**
 * 判断点「授权」以后，Shizuku 的授权窗口有没有真的弹出来。
 *
 * 授权窗口是 Shizuku 管理应用里的一个浮动 Activity，弹出来时小助手的界面会暂停（onPause）；
 * 用悬浮窗弹窗的兼容服务至少会让界面失去焦点。下面把这两种都叫「盖住」。
 * 点了以后界面一直没被盖住、没被盖住就收到拒绝、或者盖住后回来一直没有结果，都说明用户没看到窗口：
 * 系统拦下了窗口、兼容服务不弹窗、服务端已经记成拒绝都是这样。只看界面有没有被盖住，不分具体原因，
 * 这时都改为告诉用户到 Shizuku 里手动打开开关。
 */
internal class ShizukuPromptWatch {
    private var requestedAt: Long? = null
    private var covered = false
    private var paused = false
    private var resumedAt: Long? = null

    /** 正在等这次请求的结果。 */
    @get:Synchronized
    val pending: Boolean get() = requestedAt != null

    /** 发出了授权请求，从现在开始等窗口。 */
    @Synchronized
    fun requested(now: Long) {
        requestedAt = now
        covered = false
        resumedAt = null
    }

    @Synchronized
    fun paused() {
        paused = true
        if (requestedAt != null) {
            covered = true
            resumedAt = null
        }
    }

    /** 回到小助手。返回 true 表示窗口盖过界面、还没收到结果，过 [PROMPT_RESUME_GRACE_MS] 要再检查一次。 */
    @Synchronized
    fun resumed(now: Long): Boolean {
        paused = false
        if (requestedAt == null || !covered) return false
        resumedAt = now
        return true
    }

    /** 收到 Shizuku 送回的结果，结束这次等待。 */
    @Synchronized
    fun result(granted: Boolean): ShizukuPrompt {
        val shown = covered
        clear()
        return when {
            granted -> ShizukuPrompt.NONE
            shown -> ShizukuPrompt.DENIED
            else -> ShizukuPrompt.NOT_SHOWN
        }
    }

    /** 到点检查：判定窗口没弹出来时返回依据，并结束这次等待；时间没到或窗口还盖着（用户在选）时返回 null。 */
    @Synchronized
    fun expired(now: Long): PromptMiss? {
        val start = requestedAt ?: return null
        val miss = if (!covered) {
            PromptMiss.TIMEOUT.takeIf { now - start >= PROMPT_TIMEOUT_MS }
        } else {
            val back = resumedAt
            PromptMiss.CLOSED.takeIf { !paused && back != null && now - back >= PROMPT_RESUME_GRACE_MS }
        }
        if (miss != null) clear()
        return miss
    }

    @Synchronized
    fun clear() {
        requestedAt = null
        covered = false
        resumedAt = null
    }
}
