package top.m7a

import android.app.Activity
import android.app.ActivityManager
import android.app.KeyguardManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.provider.Settings
import android.view.Display
import android.view.ViewGroup
import android.os.Handler
import android.os.Looper
import android.os.PowerManager
import android.os.Process
import android.os.SystemClock
import android.util.AtomicFile
import android.util.Log
import com.chaquo.python.PyObject
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import org.json.JSONObject
import rikka.shizuku.Shizuku
import java.io.File
import java.io.OutputStream
import java.time.LocalDate
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import java.util.zip.ZipInputStream
import top.m7a.ui.errorInfo
import top.m7a.ui.label

enum class ServiceState { IDLE, RECOVERING, STARTING, CONNECTED, CLEANING }
enum class GameState {
    OFF, STARTING, FLASHING, RETURNING, RETRYING_MOVE, MOVE_FAILED, READY, MANUAL_LOGIN, EXIT_DIALOG, MANUAL_ACTION;

    internal val needsAction: Boolean
        get() = this == MANUAL_LOGIN || this == EXIT_DIALOG || this == MANUAL_ACTION

    // 看门狗和收尾返回的通用错误码没有具体原因，不能覆盖本轮已识别的窗口。
    internal fun withManualAction(event: String): GameState = when (event) {
        "manual_login" -> MANUAL_LOGIN
        "manual_exit_dialog" -> EXIT_DIALOG
        else -> if (needsAction) this else MANUAL_ACTION
    }
}

enum class TaskPhase { IDLE, PREPARING, WAITING_FOR_GAME, RUNNING, PAUSED, STOPPING, CLEANING, SUCCEEDED, STOPPED, FAILED }
/** 云·星穹铁道启动时所在的页面，Python 的 CloudAppStartup 按大厅、排队、进入游戏报来。 */
enum class CloudStage { LOBBY, QUEUE, GAME }

data class TaskState(
    val privilege: Privilege = Privilege.SHIZUKU,
    val permission: PermissionState = PermissionState.NOT_RUNNING,
    val shizukuAndroid17Warning: Boolean = false,
    /** Android 17 上装的是官方 13.6.0 及更早的 Shizuku，授权列表会显示为空，见 [officialShizukuOnAndroid17]。 */
    val officialShizukuOnAndroid17: Boolean = false,
    /** Android 17 上装的是任务开始后会停止服务的旧版 Shizuku，见 [shizukuStopsOnAndroid17]。与此刻是否已就绪无关。 */
    val shizukuStopRisk: Boolean = false,
    /** 上一轮是 Shizuku 服务中途停止导致的断开，错误卡据此说明怎么重新启动或换装。 */
    val shizukuStopped: Boolean = false,
    /** 点「授权」以后的结果：用户点了拒绝，或者授权窗口没弹出来，见 [ShizukuPromptWatch]。 */
    val shizukuPrompt: ShizukuPrompt = ShizukuPrompt.NONE,
    /** 授权服务连着，但版本低于 Shizuku API 13，小助手用不了。 */
    val shizukuOutdated: Boolean = false,
    /** 手机上用的授权服务（Shizuku、Stellar、Sui 等），权限引导按它写按钮和步骤；已就绪时不读。 */
    val shizukuApp: ShizukuApp? = null,
    val service: ServiceState = ServiceState.IDLE,
    val displayId: Int? = null,
    val gameDisplayId: Int? = null,
    val game: GameState = GameState.OFF,
    /** 所选任务，每轮只执行一个。 */
    val task: TaskId = TaskId.ROUTINE,
    val phase: TaskPhase = TaskPhase.IDLE,
    val config: TaskConfig = TaskConfig(),
    /** 曾有保存的设置，但未能读取，仍在使用默认值。 */
    val configFallback: Boolean = false,
    val panelOff: Boolean = false,
    /** 仅供界面使用。游戏就绪后才请求关屏，收到设备回报前不能判定关屏失败。 */
    val panelStateReported: Boolean = false,
    val keepAwakeUnavailable: Boolean = false,
    val muteUnavailable: Boolean = false,
    val errorCode: String? = null,
    val summary: String? = null,
    /** 本轮各步骤的结果，开始时按设置生成，保留到下一轮开始。 */
    val steps: List<StepResult> = emptyList(),
    /** Python 记下的上次完成每日实训和历战余响的时间（毫秒），没有记录时为空。 */
    val lastDailyDone: Long? = null,
    val lastEchoDone: Long? = null,
    /** 各周期/月常/挑战任务的最近完成时间（键为 Python 时间戳名，值为毫秒时间戳）。 */
    val taskTimestamps: Map<String, Long> = emptyMap(),
    /** 专项任务最近一次的情况和「已领完」标记，没跑过也没标过的不在里面。 */
    val specials: Map<TaskId, SpecialRecord> = emptyMap(),
    /** 手机上装了的游戏客户端，回到前台和开始前刷新。 */
    val installedClients: Set<GameClient> = emptySet(),
    /** 本轮云·星穹铁道的启动阶段和最新排队进度（Python 记录的原文），不是云游戏时为空。 */
    val cloudStage: CloudStage? = null,
    val cloudProgress: String? = null,
    /** 进入「等待游戏就绪」阶段的 elapsedRealtime 毫秒时间戳，供首页 3 分钟慢启动轻提示计时。 */
    val waitingForGameSince: Long? = null,
    /** 启动阶段连续多次点按标题界面仍无响应，供首页提前显示排查提示。 */
    val startupInputUnresponsive: Boolean = false,
    val loginNetworkRetrying: Boolean = false,
    /** 启动阶段检测到标题文字可见但 1:1 模板持续失配（画面缩放或模糊），供首页提前提醒。 */
    val startupDisplayDegraded: Boolean = false,
    /** 仅荣耀设备未确认关闭「智能分辨率」且本轮触发异常时为真，界面据此弹出强确认提示。 */
    val honorSmartResolutionPrompt: Boolean = false,
    /** 仅 OPPO / 一加 / 真我设备 Shizuku 模式未确认开启「禁止权限监控」且本轮触发异常时为真。 */
    val oplusPermissionMonitoringPrompt: Boolean = false,
    /** 检测到画面缩放/模糊导致无法识别标题按钮时为真，界面据此弹出排查指引。 */
    val displayScalePrompt: Boolean = false,
    /** 本轮或最近一轮启动画面退化诊断 JSON，用于展示已检出的只读诱因线索与随报告附带。 */
    val displayScaleDetails: String? = null,
    /** 本轮或最近一轮游戏退出归因摘要 JSON，用于按真实原因展示分级提示与随报告附带。 */
    val gameExitDetails: String? = null,
    /** 步骤失败时仍保留原始错误码上报，界面另行提示收尾未确认。 */
    val cleanupUnconfirmed: Boolean = false,
    /** 结果所属的任务。结束后可以改选下一轮任务，上一轮的名称要随结果保留。 */
    val resultTask: TaskId? = null,
    /** 系统 WebView 兼容性预检结果。 */
    val webViewCheck: WebViewCheckStatus = WebViewCheckStatus.UNCHECKED,
    /** 当前系统 WebView 提供方包名（如 com.google.android.webview）。 */
    val webViewProvider: String? = null,
    /** 当前系统 WebView 版本号（如 156.0.8078.47 或荣耀 1.0.2.300）。 */
    val webViewVersion: String? = null,
    /** 解析出的系统 WebView 真实 Chromium 内核主版本号（用于校验与厂商包区分展示）。 */
    val webViewMajorVersion: Int? = null,
    /** 要求的最低 Chromium 主版本号。 */
    val webViewMinVersion: Int = WebCloudHost.DEFAULT_MIN_WEBVIEW_VERSION,
    /** 官方云游戏网页登录态。 */
    val webLogin: WebLoginState = WebLoginState.UNKNOWN,
    /** WebView 渲染进程是否存活（onRenderProcessGone 时置 false）。 */
    val webRenderAlive: Boolean = true,
    /** 多账号轮流进度；单账号运行时为空。 */
    val rotation: RotationState? = null,
    /** 多账号轮转中是否正在切换账号（启动游戏后、进入任务前的切号阶段）。 */
    val switchingAccount: Boolean = false,
    /** 本轮是否展示「切换账号」阶段；只有多账号轮转才有。 */
    val accountSwitchStage: Boolean = false,
    /** 当前暂停原因；非 PAUSED 阶段为 NONE。 */
    val pauseReason: PauseReason = PauseReason.NONE,
    /** 网页版运行时的「调暗」状态，任务结束时复位。 */
    val webStreamDimmed: Boolean = false,
) {
    val busy: Boolean
        get() = service == ServiceState.RECOVERING || phase in setOf(
            TaskPhase.PREPARING, TaskPhase.WAITING_FOR_GAME, TaskPhase.RUNNING,
            TaskPhase.PAUSED, TaskPhase.STOPPING, TaskPhase.CLEANING,
        )
}

internal fun shouldReportDeviceDiagnostic(disconnectReported: Boolean, closeFailed: Boolean, taskResult: String): Boolean =
    disconnectReported || closeFailed || taskResult == "device_asleep"

/** 使用统计里的失败原因：Shizuku 中途停止导致的断开单独记成 shizuku_stopped，和连接超时分开统计。 */
internal fun usageReason(result: String, shizukuLost: Boolean): String =
    if (result == "disconnected" && shizukuLost) "shizuku_stopped" else result

/** 授权服务已经不在了：Binder 断开，不论管理器是否还装着。 */
internal fun shizukuGone(permission: PermissionState?): Boolean =
    permission == PermissionState.NOT_RUNNING || permission == PermissionState.NOT_INSTALLED

/** 一次设备端诊断：写进日志的那一行，以及当时的授权状态，读不到时为空。 */
private class DeviceDiagnosis(val line: String, val permission: PermissionState?)

internal fun TaskState.withStoredConfig(text: String?): TaskState {
    if (text == null) return this
    val stored = decodeStoredConfig(text)
    return copy(config = stored ?: TaskConfig(), configFallback = stored == null)
}

/** 接受用户的新设置后，清除读取旧设置失败时的回退提示。 */
internal fun TaskState.withUpdatedConfig(config: TaskConfig): TaskState {
    val updated = applyClientSelection(config)
    return if (configFallback) updated.copy(configFallback = false) else updated
}

/** 更新配置时，若原先因客户端未安装失败且新选客户端已安装，清除过时的客户端错误状态。 */
private fun TaskState.applyClientSelection(config: TaskConfig): TaskState {
    val resolvedMissingClient = phase == TaskPhase.FAILED &&
        errorCode in setOf("game_not_installed", "game_client_other") &&
        config.gameClient != this.config.gameClient &&
        config.gameClient in installedClients
    val resolvedModeSwitch = config.runMode != this.config.runMode && phase == TaskPhase.FAILED && (
        (config.runMode == RunMode.WEBVIEW_CLOUD && errorCode in setOf("game_not_installed", "game_client_other", "permission_unavailable", "shizuku_unsupported")) ||
            // 停在要用户自己处理的地方也只对网页版有用；专项任务页还留着记录，换回来能接着看。
            (config.runMode == RunMode.ADB && (errorCode?.startsWith("webview_") == true || handOff != null))
        )
    val nextTask = if (task.isSupportedIn(config.runMode)) task else TaskId.ROUTINE
    return if (resolvedMissingClient || resolvedModeSwitch) {
        copy(
            task = nextTask, config = config, phase = TaskPhase.IDLE, errorCode = null,
            cleanupUnconfirmed = false, resultTask = null,
        )
    } else {
        copy(task = nextTask, config = config)
    }
}

/** 决定网页云游戏最终结果码：若存在强制中止错误码（如暂停超时、渲染进程退出），优先保留该错误码而非笼统记成 stopped。 */
internal fun resolveFinalWebCloudResult(taskResult: String, forcedErrorCode: String?, cancelled: Boolean): String =
    when {
        forcedErrorCode != null -> forcedErrorCode
        cancelled && taskResult == "runtime_error" -> "stopped"
        else -> taskResult
    }

/** 恢复检查完成时校验前台与锁屏态：任一条件不满足则返回应保持的暂停原因，否则返回 null 允许放行。 */
internal fun pendingPauseReasonOnResume(
    appVisible: Boolean,
    keyguardLocked: Boolean,
    interruptedDuringResume: Boolean,
    currentReason: PauseReason,
): PauseReason? = when {
    keyguardLocked -> PauseReason.SCREEN_LOCKED
    !appVisible -> if (currentReason == PauseReason.SCREEN_LOCKED) PauseReason.SCREEN_LOCKED else PauseReason.BACKGROUNDED
    interruptedDuringResume -> if (currentReason != PauseReason.NONE) currentReason else PauseReason.BACKGROUNDED
    else -> null
}

/** 由收尾后的最终结果一次确定本轮和正在执行的步骤。 */
internal fun TaskState.withRunResult(result: String, cleanupUnconfirmed: Boolean, summary: String?) = copy(
    phase = when (result) {
        "success" -> TaskPhase.SUCCEEDED
        "stopped" -> TaskPhase.STOPPED
        else -> TaskPhase.FAILED
    },
    errorCode = result.takeUnless { it == "success" || it == "stopped" },
    cleanupUnconfirmed = cleanupUnconfirmed,
    resultTask = task,
    summary = summary.takeIf { result == "success" },
    steps = steps.finished(result),
    pauseReason = PauseReason.NONE,
    webStreamDimmed = false,
)

internal class TaskCleanup(private val onUnconfirmed: (Throwable) -> Unit) {
    var confirmed = true
        private set

    fun unconfirmed(error: Throwable) {
        confirmed = false
        onUnconfirmed(error)
    }

    fun finish(taskResult: String, close: () -> Unit): String {
        try {
            close()
        } catch (error: Exception) {
            unconfirmed(error)
        }
        return if (!confirmed && (taskResult == "success" || taskResult == "stopped")) "cleanup_pending" else taskResult
    }
}

/** 一次多账号轮转的执行队列。单个账号失败时继续下一个，主动停止时中止后续账号。 */
private class AccountRotation(
    val entries: List<MobileAccount>,
) {
    var index: Int = 0
    var stopped: Boolean = false
    /** 已经降级为杀后台重试过的账号下标，避免同一个账号无限重试。 */
    var restartRetryIndex: Int = -1
    /** 这轮日志是否已经开始累积；降级重试同一账号时不清掉之前的失败日志。 */
    var logStarted: Boolean = false
    val results: MutableList<RotationResult> = mutableListOf()
    val current: MobileAccount get() = entries[index]
    val finished: Boolean get() = index >= entries.size
}

/**
 * 游戏内切换账号跨账号保留的设备端会话：同一个设备服务、同一条连接和虚拟屏。
 * 上一轮结束时只要不关闭它，游戏进程就留在虚拟屏主界面上，下一个账号直接在游戏内切号，不再杀后台重启。
 */
internal class CarriedDevice(val lease: DeviceLease, val token: String, val port: Int)

/** 官服「游戏内切换账号」的账号才在游戏内退出登录切号，其他服/模式照旧每轮结束会话。 */
internal fun keepsGameAlive(account: MobileAccount?, switchMode: (GameClient) -> SwitchMode): Boolean =
    account != null && account.client == GameClient.CN && switchMode(account.client) == SwitchMode.IN_GAME

/** 官服连续两个账号都选了「游戏内切换账号」：本轮结束后保留设备端会话和游戏进程给下一个账号。 */
internal fun keepsGameSession(
    account: MobileAccount?,
    next: MobileAccount?,
    switchMode: (GameClient) -> SwitchMode,
): Boolean = keepsGameAlive(account, switchMode) && keepsGameAlive(next, switchMode)

/** 把账号自己的进度合入配置；没有进度记录时沿用原配置，保证每个账号独立累计体力计划与兑换码。 */
internal fun TaskConfig.withAccountProgress(progress: TaskConfig?): TaskConfig =
    if (progress == null) this
    else copy(
        powerPlan = progress.powerPlan,
        usedCodes = progress.usedCodes,
        redemptionCodes = progress.redemptionCodes,
    )

/** 界面操作在主线程调用，任务和设备 I/O 串行执行。 */
class TaskController private constructor(private val context: Context) {
    private val main = Handler(Looper.getMainLooper())
    private val worker = Executors.newSingleThreadExecutor()
    private val controlExecutor = Executors.newSingleThreadExecutor { runnable ->
        Thread(runnable, "m7a-webcloud-ctl").apply { isDaemon = true }
    }
    private val prefs = context.getSharedPreferences("task-options", Context.MODE_PRIVATE)
    internal val accountStore: AccountStore = AccountStore(context)
    private var rotation: AccountRotation? = null
    // 游戏内切换账号时，上一个账号的收尾会把设备端会话交到这里，下一个账号继续沿用。
    private val carriedLock = Any()
    private var carriedDevice: CarriedDevice? = null

    private fun carryDevice(lease: DeviceLease, token: String, port: Int) {
        synchronized(carriedLock) {
            val previous = carriedDevice
            carriedDevice = CarriedDevice(lease, token, port)
            if (previous != null) runCatching { previous.lease.close() }
        }
    }

    private fun takeCarriedDevice(): CarriedDevice? = synchronized(carriedLock) {
        carriedDevice.also { carriedDevice = null }
    }

    /** 结束没有交给下一个账号的会话：关闭租约会让设备端服务退出、虚拟屏移除、游戏进程随之结束。 */
    private fun closeCarriedDevice(afterClose: ((Boolean) -> Unit)? = null) {
        val carried = takeCarriedDevice()
        if (carried == null) {
            afterClose?.invoke(true)
            return
        }
        // 等设备端服务退出要等进程收尾，放到后台线程关，别卡住主线程。
        Thread({
            val closed = runCatching { carried.lease.close() }.isSuccess
            afterClose?.invoke(closed)
        }, "m7a-close-carried").start()
    }

    /** 轮转结束后只清理残留游戏进程，不拉起任何区服 App；设备端会话关闭后才执行，避免与 Watchdog 抢进程。 */
    private fun cleanupAfterRotation(
        privilege: Privilege,
        lastClient: GameClient? = null,
        residualSession: Boolean = false,
    ) {
        if (cleanupResidualClient(lastClient, privilege, residualSession)) {
            RotationRestore.clear(context)
            appLog(LogLevel.INFO, "多账号轮转结束，已清理残留游戏进程")
        } else {
            appLog(LogLevel.WARNING, "清理残留游戏进程失败，请手动退出游戏")
        }
    }

    private val usage = UsageTelemetry.get(context)
    private val access = DeviceAccess(context) { detail ->
        Log.d("M7ADevice", detail)
        appLog(LogLevel.DEBUG, detail)
    }
    private val rootProbeInFlight = AtomicBoolean()
    private val marker = AtomicFile(File(context.filesDir, "active-task"))
    private val logFile = File(context.filesDir, "last-run.log")
    private val diagnostics = RunDiagnostics(context.filesDir)
    private val tracebackFallback = context.getString(R.string.logs_traceback_summary)
    private val logLock = Any()
    // 可见状态与日志共用锁，任务开始时也读取同一份状态。
    private var appVisible = false
    private var backgroundSince: Long? = null
    private var lastReturnedForegroundAt: Long? = null
    // 偏好键与早期版本不同名，旧键留在文件里也不会被读到。
    private val stateData = MutableStateFlow(
        TaskState(
            privilege = if (prefs.getBoolean("root", false)) Privilege.ROOT else Privilege.SHIZUKU,
            task = TaskId.entries.firstOrNull { it.name == prefs.getString(KEY_TASK, null) } ?: TaskId.ROUTINE,
            lastDailyDone = prefs.getLong(KEY_DAILY_DONE, 0).takeIf { it > 0 },
            lastEchoDone = prefs.getLong(KEY_ECHO_DONE, 0).takeIf { it > 0 },
            taskTimestamps = decodeTimestamps(prefs.getString(KEY_TASK_TIMESTAMPS, null)),
            specials = decodeSpecials(prefs.getString(KEY_SPECIALS, null)),
        ).withStoredConfig(prefs.getString(KEY_CONFIG, null))
    )
    private val previewData = MutableStateFlow<GamePreviewSource?>(null)
    // Python 收尾时把遮挡过 UID 的出错画面写在这里，下一轮开始时和日志一起清空。
    private val framesDir = File(context.filesDir, "run-frames")
    private val recordFile = AtomicFile(File(context.filesDir, "last-run.json"))
    private val recordData = MutableStateFlow(
        runCatching { RunRecord.decode(recordFile.readFully().decodeToString()) }.getOrNull()
    )
    private val logData = MutableStateFlow(recordData.value.restoredLogs {
        runCatching { logFile.readRunLog(LOG_LINES).map { it.forDisplay(tracebackFallback) } }.getOrDefault(emptyList())
    })
    private var active: TaskRun? = null
    private val webHostLazy = lazy(LazyThreadSafetyMode.SYNCHRONIZED) {
        WebCloudHost(
            applicationContext = context,
            onRenderProcessGone = ::onWebRenderProcessGone,
            isCancellationRequested = { active?.isCancelled() == true },
        )
    }
    internal val webHost: WebCloudHost
        get() = webHostLazy.value
    private val loginProbeInFlight = AtomicBoolean(false)
    @Volatile private var lastReportedWebViewCheckKey: String? = null
    private val loginPollRunnable = object : Runnable {
        override fun run() {
            if (state.value.webLogin != WebLoginState.LOGGING_IN) return
            if (loginProbeInFlight.compareAndSet(false, true)) {
                controlExecutor.execute {
                    try {
                        val probe = webHost.probePage(1_500)
                        if (isProbeLoggedIn(probe) == true) {
                            main.post {
                                if (state.value.webLogin == WebLoginState.LOGGING_IN) {
                                    confirmWebLogin()
                                }
                            }
                        }
                    } finally {
                        loginProbeInFlight.set(false)
                    }
                }
            }
            if (state.value.webLogin == WebLoginState.LOGGING_IN) {
                main.postDelayed(this, LOGIN_POLL_INTERVAL_MS)
            }
        }
    }
    private val promptWatch = ShizukuPromptWatch()
    private val promptMissReported = AtomicBoolean()
    // 到点看授权窗口有没有弹出来，见 ShizukuPromptWatch。
    private val promptCheck = Runnable {
        val waiting = stateData.value.let { it.privilege == Privilege.SHIZUKU && it.permission == PermissionState.NOT_AUTHORIZED }
        val miss = promptWatch.expired(SystemClock.elapsedRealtime())
        if (miss != null && waiting) {
            Log.i("M7AShizuku", "Shizuku permission window did not appear: ${miss.usage}")
            stateData.update { it.copy(shizukuPrompt = ShizukuPrompt.NOT_SHOWN) }
            reportPromptMiss(miss)
        }
    }

    val state: StateFlow<TaskState> = stateData.asStateFlow()
    val logs: StateFlow<List<LogEntry>> = logData.asStateFlow()
    /** 最近一轮的概况，没有跑过任务时为空。 */
    internal val lastRun: StateFlow<RunRecord?> = recordData.asStateFlow()
    internal val preview: StateFlow<GamePreviewSource?> = previewData.asStateFlow()

    /** 首次读取时从 project.zip 解析，和任务实际使用的数据是同一份。 */
    val catalog: Catalog by lazy {
        runCatching { loadCatalog() }.getOrElse {
            Log.w("M7ATask", "Cannot read catalog", it)
            Catalog(emptyMap(), emptyList())
        }
    }

    init {
        // 若持久化配置已是网页版但上次选中了第一版不支持的任务（如兑换码），自动切回日常。
        val initial = stateData.value
        if (!initial.task.isSupportedIn(initial.config.runMode)) {
            prefs.edit().putString(KEY_TASK, TaskId.ROUTINE.name).apply()
            stateData.update { it.copy(task = TaskId.ROUTINE) }
        }
        worker.execute(usage::recoverInterrupted)
        worker.execute { RotationRestore.recover(context) }
        refreshPermission()
        recover(onStartup = true)
        if (state.value.config.runMode == RunMode.WEBVIEW_CLOUD) {
            recheckWebView(force = false)
        }
        if (BuildConfig.DEBUG) {
            WebCloudDebugServerImpl.start(webHost, this)
        }
        // 旧版只保存了所选模式，升级后对原先选用 Root 的用户补做一次检查。
        if (state.value.privilege == Privilege.ROOT && prefs.getBoolean(KEY_ROOT_VERIFIED, true)) {
            checkRootPermission()
        }
        Shizuku.addBinderReceivedListenerSticky {
            refreshPermission()
            recover()
            worker.execute { RotationRestore.recover(context) }
        }
        Shizuku.addBinderDeadListener {
            active?.shizukuBinderDead()
            refreshPermission()
        }
        Shizuku.addRequestPermissionResultListener { code, result ->
            if (code == DeviceAccess.PERMISSION_REQUEST) {
                main.removeCallbacks(promptCheck)
                // 用户先点了「没有弹窗？」不再等时，后来的拒绝分不清窗口有没有出来过，不算作服务直接回绝。
                val waited = promptWatch.pending
                val prompt = promptWatch.result(result == PackageManager.PERMISSION_GRANTED)
                stateData.update { it.copy(shizukuPrompt = prompt) }
                refreshPermission()
                recover()
                worker.execute { RotationRestore.recover(context) }
                if (waited && prompt == ShizukuPrompt.NOT_SHOWN) reportPromptMiss(PromptMiss.SILENT_DENIAL)
            }
        }
    }

    fun refreshPermission() {
        stateData.update { checkedPermission(it) }
        stopPromptWatchIfSettled()
    }

    /** 已经授权、服务断了或改用 Root 时，不再等授权窗口。 */
    private fun stopPromptWatchIfSettled() {
        val snapshot = state.value
        if (snapshot.privilege != Privilege.SHIZUKU || snapshot.permission != PermissionState.NOT_AUTHORIZED) {
            promptWatch.clear()
            main.removeCallbacks(promptCheck)
        }
    }

    internal fun appVisibilityChanged(visible: Boolean) {
        val timeMs = System.currentTimeMillis()
        val elapsed = SystemClock.elapsedRealtime()
        synchronized(logLock) {
            if (appVisible == visible) return
            val backgroundMs = if (visible) backgroundSince?.let { (elapsed - it).coerceAtLeast(0) } else null
            appVisible = visible
            if (visible && backgroundSince != null) {
                lastReturnedForegroundAt = elapsed
            }
            backgroundSince = if (visible) null else elapsed
            // 空闲时只更新可见状态，避免把打开历史日志的动作写进上一轮报告。
            if (active?.record == null || !state.value.busy) return
            val event = if (visible) {
                "应用返回前台" + (backgroundMs?.let { "，后台停留 ${it / 1000} 秒" } ?: "")
            } else "应用进入后台"
            val snapshot = state.value
            val step = snapshot.steps.firstOrNull { it.status == StepStatus.RUNNING }?.let { "，当前步骤：${it.name}" } ?: ""
            appendLog(logEntry(
                timeMs, LogLevel.INFO, LogCategory.APP,
                "$event，任务状态：${context.getString(snapshot.phase.label)}$step",
            ))
        }
    }

    private fun checkedPermission(state: TaskState, privilege: Privilege = state.privilege): TaskState {
        val permission = permissionFor(privilege)
        // 已就绪时也要读：旧版 Shizuku 在 Android 17 上是任务开始以后才停止的。
        val manager = if (privilege == Privilege.SHIZUKU && Build.VERSION.SDK_INT >= 37) {
            context.readShizukuManager(SHIZUKU_MANAGER_PACKAGE)
        } else null
        // 第 3 步「在 Shizuku 里允许小助手」才用得到点「授权」后的结果和版本检查；第 2、3 步的按钮按用的授权服务写名字。
        val granting = privilege == Privilege.SHIZUKU && permission == PermissionState.NOT_AUTHORIZED
        val app = if (privilege == Privilege.SHIZUKU && permission != PermissionState.READY) context.shizukuApp() else null
        return state.copy(
            privilege = privilege, permission = permission,
            shizukuAndroid17Warning = needsAndroid17ShizukuWarning(Build.VERSION.SDK_INT, manager, permission),
            officialShizukuOnAndroid17 = officialShizukuOnAndroid17(Build.VERSION.SDK_INT, manager),
            shizukuStopRisk = shizukuStopsOnAndroid17(Build.VERSION.SDK_INT, manager),
            shizukuPrompt = if (granting) state.shizukuPrompt else ShizukuPrompt.NONE,
            shizukuOutdated = granting && access.isShizukuOutdated(),
            shizukuApp = app,
            installedClients = installedClients(),
        )
    }

    private fun installedClients() =
        GameClient.entries.filter { client -> client.packageName?.let(context::hasPackage) == true }.toSet()

    private fun permissionFor(privilege: Privilege) =
        if (privilege == Privilege.ROOT && rootProbeInFlight.get()) PermissionState.CHECKING else access.state(privilege)

    fun selectPrivilege(privilege: Privilege): Boolean {
        if (state.value.busy) return false
        val edit = prefs.edit().putBoolean("root", privilege == Privilege.ROOT)
        if (privilege == Privilege.ROOT && !prefs.contains(KEY_ROOT_VERIFIED)) edit.putBoolean(KEY_ROOT_VERIFIED, false)
        edit.apply()
        stateData.update { checkedPermission(it, privilege) }
        stopPromptWatchIfSettled()
        recover()
        return true
    }

    fun requestPermission() {
        if (state.value.busy) return
        if (state.value.privilege == Privilege.ROOT) {
            checkRootPermission()
            return
        }
        // 先开始等再发请求：Shizuku 直接回绝时，结果紧接着就会送到主线程。
        promptWatch.requested(SystemClock.elapsedRealtime())
        main.removeCallbacks(promptCheck)
        val requested = try {
            access.requestShizukuPermission()
        } catch (error: Exception) {
            Log.w("M7AShizuku", "Shizuku permission request failed", error)
            null
        }
        when (requested) {
            true -> main.postDelayed(promptCheck, PROMPT_TIMEOUT_MS)
            // 请求本身就失败了，授权窗口不会出来，直接换成手动授权的步骤。
            null -> {
                promptWatch.clear()
                stateData.update { it.copy(shizukuPrompt = ShizukuPrompt.NOT_SHOWN) }
                reportPromptMiss(PromptMiss.REQUEST_FAILED)
            }
            false -> promptWatch.clear()
        }
        refreshPermission()
    }

    /** 授权窗口没弹出来时记一条使用统计：每次打开 App 最多一次，只报授权服务代号、它的版本和判定依据。 */
    private fun reportPromptMiss(miss: PromptMiss) {
        if (!promptMissReported.compareAndSet(false, true)) return
        val app = state.value.shizukuApp
        val manager = app?.packageName?.let { runCatching { context.readShizukuManager(it) }.getOrNull() }
        usage.shizukuPromptMissing(shizukuUsageManager(app, manager), manager?.versionName, miss.usage)
    }

    /** 界面被别的窗口盖住（暂停或失去焦点）或回到前台，用来判断 Shizuku 的授权窗口有没有弹出来。 */
    fun foregroundChanged(resumed: Boolean) {
        if (!resumed) {
            promptWatch.paused()
        } else if (promptWatch.resumed(SystemClock.elapsedRealtime())) {
            main.removeCallbacks(promptCheck)
            main.postDelayed(promptCheck, PROMPT_RESUME_GRACE_MS)
        }
    }

    /** 用户点了「没有弹窗？」：不再等授权窗口，直接显示手动授权的步骤。 */
    fun showManualGrant() {
        promptWatch.clear()
        main.removeCallbacks(promptCheck)
        stateData.update { it.copy(shizukuPrompt = ShizukuPrompt.NOT_SHOWN) }
    }

    private fun checkRootPermission() {
        if (!rootProbeInFlight.compareAndSet(false, true)) return
        refreshPermission()
        worker.execute {
            try {
                runCatching { access.probeRoot() }.onFailure { Log.w("M7ARoot", "Root check failed", it) }
                prefs.edit().putBoolean(KEY_ROOT_VERIFIED, access.state(Privilege.ROOT) == PermissionState.READY).apply()
            } finally {
                rootProbeInFlight.set(false)
                main.post {
                    refreshPermission()
                    recover()
                }
            }
        }
    }

    fun selectTask(task: TaskId): Boolean {
        if (state.value.busy) return false
        if (!task.isSupportedIn(state.value.config.runMode)) return false
        prefs.edit().putString(KEY_TASK, task.name).apply()
        stateData.update { it.copy(task = task) }
        return true
    }

    /** 专项任务页的「标为已领完」和「恢复」。 */
    fun setSpecialDone(task: TaskId, done: Boolean) {
        if (SpecialTask.of(task) == null) return
        stateData.update { it.withSpecialDone(task, if (done) System.currentTimeMillis() else null) }
        saveSpecials()
    }

    /** 记下专项任务这一轮的情况，「已领完」标记不变；其他任务不记。 */
    private fun recordSpecial(task: TaskId, ranAt: Long, result: String?, summary: String?) {
        if (SpecialTask.of(task) == null) return
        stateData.update {
            it.copy(specials = it.specials + (task to it.special(task).copy(ranAt = ranAt, result = result, summary = summary)))
        }
        saveSpecials()
    }

    private fun saveSpecials() = prefs.edit().putString(KEY_SPECIALS, encodeSpecials(state.value.specials)).apply()

    fun updateConfig(config: TaskConfig): Boolean {
        if (state.value.busy || !config.isValid) return false
        val previousTask = state.value.task
        val nextTask = if (previousTask.isSupportedIn(config.runMode)) previousTask else TaskId.ROUTINE
        val edit = prefs.edit().putString(KEY_CONFIG, config.encode())
        if (nextTask != previousTask) edit.putString(KEY_TASK, nextTask.name)
        edit.apply()
        // 用户手动改了共享计划或兑换码时，清掉各账号的旧进度，让新设置生效；单账号行为不变。
        if (accountStore.multiAccountEnabled() && (
                config.powerPlan != state.value.config.powerPlan ||
                    config.redemptionCodes != state.value.config.redemptionCodes ||
                    config.usedCodes != state.value.config.usedCodes
            )) {
            accountStore.clearAllProgress()
        }
        stateData.update { it.withUpdatedConfig(config) }
        if (config.runMode == RunMode.WEBVIEW_CLOUD && state.value.webViewCheck == WebViewCheckStatus.UNCHECKED) {
            recheckWebView(force = false)
        }
        return true
    }

    /** 切换运行方式（运行中禁用）；切到 WEBVIEW_CLOUD 时自动修正任务并触发 WebView 兼容性预检。 */
    fun selectRunMode(mode: RunMode): Boolean {
        if (state.value.busy) return false
        val current = state.value
        val nextConfig = current.config.copy(runMode = mode)
        val nextTask = if (current.task.isSupportedIn(mode)) current.task else TaskId.ROUTINE
        val edit = prefs.edit().putString(KEY_CONFIG, nextConfig.encode())
        if (nextTask != current.task) edit.putString(KEY_TASK, nextTask.name)
        edit.apply()
        stateData.update { it.withUpdatedConfig(nextConfig) }
        if (mode == RunMode.WEBVIEW_CLOUD) {
            recheckWebView(force = false)
        }
        return true
    }

    /** 检查系统 WebView 版本与本地空白页核心能力；用户点击「重新检查」时默认忽略缓存重新检测。 */
    fun recheckWebView() {
        recheckWebView(force = true)
    }

    /** 读取脱敏 WebView 诊断快照；未初始化 WebCloudHost 时走轻量只读路径，不创建 WebView。 */
    internal fun currentWebViewDiagnostics(snapshot: TaskState = state.value): WebViewDiagnostics =
        if (webHostLazy.isInitialized()) {
            webHost.diagnosticsSnapshot(snapshot)
        } else {
            WebCloudHost.readDiagnosticsLightweight(context, snapshot)
        }

    private fun reportWebViewCheckFailureIfNeeded(report: WebViewCapabilityReport) {
        val code = when (report.status) {
            WebViewCheckStatus.VERSION_TOO_LOW -> "webview_version_low"
            WebViewCheckStatus.UNSUPPORTED -> "webview_unsupported"
            else -> return
        }
        val key = "${report.provider.orEmpty()}|${report.versionName.orEmpty()}|$code"
        if (lastReportedWebViewCheckKey == key) return
        lastReportedWebViewCheckKey = key
        val diag = WebViewDiagnostics(
            provider = report.provider,
            version = report.versionName,
            minVersion = report.minVersion,
            bridgeVersion = if (webHostLazy.isInitialized()) webHost.resolvedBridgeVersion() else WebCloudHost.readBundledBridgeVersion(context),
            checkResult = report.status.name.lowercase(),
            checkReason = report.reason,
            fromCache = report.fromCache,
            firstConnectResult = report.firstConnectResult,
            lastConnectResult = report.lastConnectResult,
        )
        usage.webViewCheckError(code, diag)
    }

    /** 按需执行 WebView 预检（force=false 时优先命中 4 维键缓存，未命中再后台跑离线能力检测页）。 */
    fun recheckWebView(force: Boolean) {
        val minVersion = state.value.webViewMinVersion
        if (!force) {
            val quick = webHost.checkWebViewQuick(minVersion, force = false)
            if (quick.status != WebViewCheckStatus.UNCHECKED) {
                stateData.update {
                    it.copy(
                        webViewCheck = quick.status,
                        webViewProvider = quick.provider,
                        webViewVersion = quick.versionName,
                        webViewMajorVersion = quick.majorVersion,
                    )
                }
                reportWebViewCheckFailureIfNeeded(quick)
                return
            }
        }
        stateData.update { it.copy(webViewCheck = WebViewCheckStatus.CHECKING) }
        controlExecutor.execute {
            val check = webHost.checkWebViewCapability(minVersion, force = force)
            stateData.update {
                it.copy(
                    webViewCheck = check.status,
                    webViewProvider = check.provider,
                    webViewVersion = check.versionName,
                    webViewMajorVersion = check.majorVersion,
                )
            }
            reportWebViewCheckFailureIfNeeded(check)
        }
    }

    /** 仅 Debug 通道实机验收使用：在工作线程同步执行能力检查，可选临时调整最低版本或清空缓存。 */
    internal fun recheckWebViewSync(
        minVersionOverride: Int? = null,
        force: Boolean = true,
        clearCache: Boolean = false,
    ): WebViewCapabilityReport {
        if (clearCache) {
            webHost.clearCapabilityCache()
        }
        val effectiveMin = when {
            minVersionOverride == null -> state.value.webViewMinVersion
            minVersionOverride > 0 -> minVersionOverride
            else -> WebCloudHost.DEFAULT_MIN_WEBVIEW_VERSION
        }
        if (minVersionOverride != null) {
            stateData.update { it.copy(webViewMinVersion = effectiveMin) }
        }
        val report = webHost.checkWebViewCapability(effectiveMin, force = force)
        stateData.update {
            it.copy(
                webViewCheck = report.status,
                webViewProvider = report.provider,
                webViewVersion = report.versionName,
                webViewMajorVersion = report.majorVersion,
                webViewMinVersion = effectiveMin,
            )
        }
        return report
    }

    /** 将 WebView 宿主容器挂载到前台页面（运行页或登录页）。 */
    fun attachWebView(activity: Activity, container: ViewGroup) {
        webHost.attachTo(activity, container)
        stateData.update { it.copy(webRenderAlive = webHost.isRenderAlive) }
    }

    /** 从指定容器卸载 WebView，防止 Activity 泄漏。 */
    fun detachWebView(container: ViewGroup?) {
        if (webHostLazy.isInitialized()) {
            webHost.detachFrom(container)
        }
    }

    /** Activity 销毁时兜底解绑。 */
    fun detachWebViewActivity(activity: Activity) {
        if (webHostLazy.isInitialized()) {
            webHost.detachActivity(activity)
        }
    }

    /** 打开内置单手机登录页：切为 login_portrait（手机 UA + 竖屏），显式加载官方页并每秒轮询登录态。 */
    fun openWebLogin() {
        if (state.value.busy) return
        main.removeCallbacks(loginPollRunnable)
        stateData.update { it.copy(webLogin = WebLoginState.LOGGING_IN, webRenderAlive = true) }
        controlExecutor.execute {
            webHost.setViewportMode(WebCloudHost.MODE_LOGIN_PORTRAIT)
        }
        main.postDelayed(loginPollRunnable, LOGIN_POLL_INTERVAL_MS)
    }

    /** 用户未完成登录直接关闭登录页时停止轮询，恢复桌面模式以便后续使用。 */
    fun closeWebLogin() {
        main.removeCallbacks(loginPollRunnable)
        stateData.update {
            if (it.webLogin == WebLoginState.LOGGING_IN) it.copy(webLogin = WebLoginState.UNKNOWN) else it
        }
        if (webHostLazy.isInitialized()) {
            controlExecutor.execute {
                webHost.flushCookies()
                webHost.setViewportMode(WebCloudHost.MODE_GAME_1080)
            }
        }
    }

    /** 登录完成或探测到已登录后：持久化 Cookie、切回 game_1080（显式加载 /cloud/）并刷新登录态。 */
    fun confirmWebLogin() {
        main.removeCallbacks(loginPollRunnable)
        controlExecutor.execute {
            webHost.flushCookies()
            webHost.setViewportMode(WebCloudHost.MODE_GAME_1080)
            stateData.update {
                val clearedLoginError = it.phase == TaskPhase.FAILED && it.errorCode == "webview_not_logged_in"
                it.copy(
                    webLogin = WebLoginState.LOGGED_IN,
                    webRenderAlive = webHost.isRenderAlive,
                    phase = if (clearedLoginError) TaskPhase.IDLE else it.phase,
                    errorCode = if (clearedLoginError) null else it.errorCode,
                    resultTask = if (clearedLoginError) null else it.resultTask,
                )
            }
        }
    }

    /** 退出网页版登录：清除 Cookie、网页存储和现有 WebView 实例；完成后在主线程回调 onCleared（用于立即换号登录）。 */
    fun logoutWebLogin(onCleared: (() -> Unit)? = null) {
        if (state.value.busy) return
        main.removeCallbacks(loginPollRunnable)
        stateData.update {
            it.copy(
                webLogin = WebLoginState.LOGGED_OUT,
                webRenderAlive = true,
            )
        }
        controlExecutor.execute {
            webHost.clearLoginData()
            if (onCleared != null) {
                main.post {
                    if (!state.value.busy) onCleared()
                }
            }
        }
    }

    /** 更新网页版运行时的「调暗」状态。 */
    fun setWebStreamDimmed(dimmed: Boolean) {
        stateData.update { it.copy(webStreamDimmed = dimmed) }
    }

    /** 引导跳转系统 WebView 更新页（应用商店 → 应用详情 → Play 网页兜底）。 */
    fun openWebViewUpdate(activity: Activity? = null): Boolean {
        val pkg = state.value.webViewProvider?.takeIf { it.isNotBlank() } ?: "com.google.android.webview"
        val candidates = listOf(
            Intent(Intent.ACTION_VIEW, Uri.parse("market://details?id=$pkg")),
            Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", pkg, null)),
            Intent(Intent.ACTION_VIEW, Uri.parse("https://play.google.com/store/apps/details?id=com.google.android.webview")),
        )
        for (intent in candidates) {
            val launched = runCatching {
                if (activity != null) {
                    activity.startActivity(intent)
                } else {
                    intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    context.startActivity(intent)
                }
            }.isSuccess
            if (launched) return true
        }
        return false
    }

    /** 运行页在 PAUSED 状态下点击「继续任务」：先查渲染进程/移动数据/串流重连，再放行 pause_ctl。 */
    fun resumeTask() {
        val run = active ?: return
        if (run.runMode != RunMode.WEBVIEW_CLOUD || run.cancelled.get()) return
        if (state.value.phase != TaskPhase.PAUSED) return
        val initialBlockReason = pendingPauseReasonOnResume(
            appVisible = synchronized(logLock) { appVisible },
            keyguardLocked = isKeyguardLocked(),
            interruptedDuringResume = false,
            currentReason = run.pauseReason,
        )
        if (initialBlockReason != null) {
            keepPausedAfterResumeCheck(run, initialBlockReason)
            return
        }
        cancelPauseAutoStop(run)
        if (!webHost.isRenderAlive || !state.value.webRenderAlive) {
            abortWebRun(run, "webview_render_gone", "恢复任务时检测到 WebView 渲染进程已退出")
            return
        }
        if (!run.config.cloudMobileData && webHost.getNetworkType() == "cellular") {
            abortWebRun(run, "cloud_mobile_data_disabled", "恢复任务时检测到已切换至移动数据网络")
            return
        }
        if (!run.resuming.compareAndSet(false, true)) return
        val resumeAttempt = run.resumeEpoch.incrementAndGet()
        controlExecutor.execute {
            try {
                webHost.setPaused(false)
                val failureCode = run.verifyOrReconnectAfterResume()
                main.post {
                    run.resuming.set(false)
                    if (active !== run || run.cancelled.get()) return@post
                    val blockReason = pendingPauseReasonOnResume(
                        appVisible = synchronized(logLock) { appVisible },
                        keyguardLocked = isKeyguardLocked(),
                        interruptedDuringResume = run.resumeEpoch.get() != resumeAttempt,
                        currentReason = run.pauseReason,
                    )
                    if (blockReason != null) {
                        keepPausedAfterResumeCheck(run, blockReason)
                        return@post
                    }
                    if (failureCode != null) {
                        abortWebRun(run, failureCode, "恢复任务前检查云游戏连接失败：$failureCode")
                    } else {
                        run.paused.set(false)
                        run.pauseReason = PauseReason.NONE
                        stateData.update {
                            if (it.phase == TaskPhase.PAUSED) {
                                it.copy(phase = run.phaseBeforePause, pauseReason = PauseReason.NONE)
                            } else it
                        }
                        appLog(LogLevel.INFO, "网页云游戏任务已恢复继续执行")
                        controlExecutor.execute { run.notifyPythonResume() }
                    }
                }
            } catch (error: Throwable) {
                main.post {
                    run.resuming.set(false)
                    if (active !== run || run.cancelled.get()) return@post
                    val blockReason = pendingPauseReasonOnResume(
                        appVisible = synchronized(logLock) { appVisible },
                        keyguardLocked = isKeyguardLocked(),
                        interruptedDuringResume = run.resumeEpoch.get() != resumeAttempt,
                        currentReason = run.pauseReason,
                    )
                    if (blockReason != null) {
                        keepPausedAfterResumeCheck(run, blockReason)
                    } else {
                        abortWebRun(run, "webview_disconnected", "恢复任务时发生异常：${error.message}")
                    }
                }
            }
        }
    }

    private fun isKeyguardLocked(): Boolean = runCatching {
        context.getSystemService(KeyguardManager::class.java).isKeyguardLocked
    }.getOrDefault(false)

    private fun armPauseAutoStop(run: TaskRun) {
        main.removeCallbacks(run.pauseAutoStop)
        run.pauseTimerArmed = true
        main.postDelayed(run.pauseAutoStop, PAUSE_AUTO_STOP_MS)
    }

    private fun cancelPauseAutoStop(run: TaskRun) {
        run.pauseTimerArmed = false
        main.removeCallbacks(run.pauseAutoStop)
    }

    private fun keepPausedAfterResumeCheck(run: TaskRun, reason: PauseReason) {
        run.paused.set(true)
        run.pauseReason = reason
        webHost.setPaused(true)
        stateData.update { it.copy(phase = TaskPhase.PAUSED, pauseReason = reason) }
        appLog(LogLevel.WARNING, "恢复检查完成时应用已不在前台或已锁屏（${reason.name}），继续保持暂停")
        armPauseAutoStop(run)
    }

    internal fun onScreenOff() {
        pauseWebTask(PauseReason.SCREEN_LOCKED)
    }

    internal fun onActivityBackgrounded() {
        pauseWebTask(if (isKeyguardLocked()) PauseReason.SCREEN_LOCKED else PauseReason.BACKGROUNDED)
    }

    internal fun onActivityForegroundResumed(keyguardLocked: Boolean) {
        if (!keyguardLocked) {
            active?.let(::cancelPauseAutoStop)
        }
    }

    internal fun onActivityDestroyed(activity: Activity, isChangingConfigurations: Boolean, isFinishing: Boolean) {
        detachWebViewActivity(activity)
        if (!isChangingConfigurations) {
            val run = active
            if (run != null && run.runMode == RunMode.WEBVIEW_CLOUD && !run.cancelled.get()) {
                if (isFinishing) {
                    stop()
                } else {
                    pauseWebTask(PauseReason.BACKGROUNDED)
                }
            }
        }
    }

    private fun pauseWebTask(reason: PauseReason) {
        val run = active ?: return
        if (run.runMode != RunMode.WEBVIEW_CLOUD || run.cancelled.get()) return
        val phase = state.value.phase
        if (phase == TaskPhase.PAUSED) {
            val nextReason = if (reason == PauseReason.SCREEN_LOCKED || state.value.pauseReason == PauseReason.SCREEN_LOCKED) {
                PauseReason.SCREEN_LOCKED
            } else {
                reason
            }
            if (run.pauseReason != nextReason || state.value.pauseReason != nextReason) {
                run.pauseReason = nextReason
                stateData.update { it.copy(pauseReason = nextReason) }
            }
            if (run.resuming.get()) {
                // 正在恢复检查中途再次切后台/锁屏：递增恢复代际并立即重新暂停与重启自动收尾定时器。
                run.resumeEpoch.incrementAndGet()
                webHost.setPaused(true)
                appLog(LogLevel.WARNING, "恢复检查中途再次离开前台或锁屏（${nextReason.name}），已重新暂停并释放输入")
                armPauseAutoStop(run)
            } else if (!run.pauseTimerArmed) {
                armPauseAutoStop(run)
            }
            return
        }
        if (phase !in setOf(TaskPhase.WAITING_FOR_GAME, TaskPhase.RUNNING)) return
        run.resumeEpoch.incrementAndGet()
        run.phaseBeforePause = phase
        run.paused.set(true)
        run.pauseReason = reason
        // 主线程立即释放所有原生/DOM 键鼠输入，递增代际号取消未派发输入。
        webHost.setPaused(true)
        stateData.update { it.copy(phase = TaskPhase.PAUSED, pauseReason = reason) }
        appLog(LogLevel.WARNING, "网页云游戏任务已暂停（${reason.name}），所有键鼠输入已立即释放")
        controlExecutor.execute { run.notifyPythonPause() }
        armPauseAutoStop(run)
    }

    private fun onPauseAutoStopTimeout(run: TaskRun) {
        run.pauseTimerArmed = false
        if (active !== run || !run.paused.get() || run.cancelled.get()) return
        abortWebRun(run, "webview_pause_timeout", "离开前台超过 3 分钟，已自动结束任务并退出云游戏")
    }

    private fun onWebRenderProcessGone(didCrash: Boolean) {
        stateData.update { it.copy(webRenderAlive = false) }
        appLog(LogLevel.ERROR, "WebView 渲染进程已退出（didCrash=$didCrash）")
        val run = active
        if (run != null && run.runMode == RunMode.WEBVIEW_CLOUD && !run.cancelled.get()) {
            abortWebRun(run, "webview_render_gone", "WebView 渲染进程意外退出（didCrash=$didCrash）")
        }
    }

    private fun abortWebRun(run: TaskRun, errorCode: String, logMessage: String) {
        run.forcedErrorCode = errorCode
        run.noteForcedFailure(logMessage)
        appLog(LogLevel.ERROR, logMessage)
        stop()
    }

    fun start(): Boolean {
        val current = state.value
        if (current.config.runMode == RunMode.WEBVIEW_CLOUD) {
            return startWebCloud()
        }
        refreshPermission()
        val snapshot = state.value
        if (snapshot.busy || snapshot.permission == PermissionState.CHECKING) return false
        if (snapshot.permission != PermissionState.READY) {
            // 授权服务版本低于 API 13 时小助手用不了，和没授权、没启动分开统计。
            val code = if (snapshot.shizukuOutdated) "shizuku_unsupported" else "permission_unavailable"
            usage.preflightError(snapshot.task, snapshot.privilege, code)
            return false
        }
        val steps = plannedSteps(snapshot.task, snapshot.config, LocalDate.now().dayOfWeek.value)
        if (steps.idle) return false
        val installed = installedClients()
        stateData.update { it.copy(installedClients = installed) }
        if (context.getSystemService(KeyguardManager::class.java).isKeyguardLocked) {
            return failToStart("keyguard_locked")
        }
        // 多账号总开关开启后按「官服 → B 服 → 云游戏 App → 国际服」依次运行用户已填账号，
        // 首页当前客户端插队优先；没填账号的服自动跳过。只处理手机上安装的本地客户端（ADB）。
        val rotationEntries = if (snapshot.config.runMode == RunMode.ADB && accountStore.multiAccountEnabled()) {
            AccountStore.rotationEntries(accountStore.load(), installed, snapshot.config.gameClient)
        } else emptyList()
        if (rotationEntries.isNotEmpty()) {
            if (rotationEntries.any { !supportsAccountSwitch(it.client, snapshot.config.runMode) }) {
                return failToStart("account_unsupported")
            }
            rotation = AccountRotation(rotationEntries)
            RotationRestore.mark(context, snapshot.config.gameClient, snapshot.privilege)
            return startRotationRun()
        }
        val client = snapshot.config.gameClient
        if (client !in installed) {
            // 装的是另一个客户端时，首页错误卡提供「改用」按钮。
            return failToStart(if (installed.any { it != client }) "game_client_other" else "game_not_installed")
        }
        rotation = null
        active = TaskRun(snapshot)
        // 这一轮已接管日志目录，较早的启动失败回调不再更新界面。
        recordData.value = null
        logData.value = emptyList()
        stateData.update {
            it.copy(
                // 界面显示的配置跟随真实运行的客户端；单账号回到全局设置里的区服。
                config = decodeTaskConfig(prefs.getString(KEY_CONFIG, null)),
                accountSwitchStage = false, switchingAccount = false,
                phase = TaskPhase.PREPARING, game = GameState.OFF, errorCode = null, summary = null, steps = steps,
                cleanupUnconfirmed = false, resultTask = null,
                cloudStage = null, cloudProgress = null, waitingForGameSince = null,
                panelStateReported = false, keepAwakeUnavailable = false, muteUnavailable = false,
                startupInputUnresponsive = false, startupDisplayDegraded = false, loginNetworkRetrying = false,
                honorSmartResolutionPrompt = false, oplusPermissionMonitoringPrompt = false,
                displayScalePrompt = false, displayScaleDetails = null, gameExitDetails = null,
                shizukuStopped = false, pauseReason = PauseReason.NONE, webStreamDimmed = false,
            )
        }
        return try {
            context.startForegroundService(Intent(context, TaskRunnerService::class.java))
            true
        } catch (_: RuntimeException) {
            active = null
            failToStart("foreground_start")
        }
    }

    /** 启动轮转里的下一个账号，沿用前台服务与已有的权限、客户端、锁屏校验结果。 */
    private fun startRotationRun(): Boolean {
        val current = rotation ?: return false
        val account = current.current
        val base = state.value
        // 每个账号都从用户保存的共享配置或自己的独立配置出发，再套用该账号自己的进度，互不串号。
        val shared = decodeTaskConfig(prefs.getString(KEY_CONFIG, null))
        val config = accountStore.configFor(account, shared)
            .withAccountProgress(accountStore.progressFor(account.id))
            .copy(gameClient = account.client)
        RotationRestore.markCurrent(context, config.gameClient)
        val progress = RotationState(
            current = current.index + 1,
            total = current.entries.size,
            name = account.name,
            results = current.results.toList(),
            // 完整轮转名单供运行状态页展示，还没执行到的账号也保留占位。
            planned = current.entries.map { RotationResult(it.id, it.name, "not_run", it.client) },
        )
        // 勾选「游戏内切换账号」的账号任务出错后，降级为杀后台重启重新切号重试一次。
        val forceRestartSwitch = current.restartRetryIndex == current.index
        // 官服游戏内切换：本轮成功后保留设备端会话与虚拟屏给下一个账号，游戏不杀后台。
        val next = current.entries.getOrNull(current.index + 1)
        // 降级重试轮强制重启切号，Python 侧按 restart 处理，不会保留会话；这里必须同步为 false，
        // 否则下一轮会沿用已 shutdown 的设备端服务和虚拟屏。
        val keepDeviceForNext = !forceRestartSwitch && keepsGameSession(account, next, accountStore::switchMode)
        val carried = takeCarriedDevice()
        val resumed = carried?.takeIf { keepsGameAlive(account, accountStore::switchMode) }
        if (carried != null && resumed == null) runCatching { carried.lease.close() }
        active = TaskRun(base.copy(config = config, rotation = progress), account, forceRestartSwitch,
            resumedDevice = resumed, keepDeviceForNext = keepDeviceForNext)
        recordData.value = null
        stateData.update {
            it.copy(
                rotation = progress,
                // 首页「用哪个游戏」、云游戏文案与阶段展示都跟随当前真实运行的账号区服，而不是首页选中的区服。
                config = config,
                accountSwitchStage = true, switchingAccount = false,
                phase = TaskPhase.PREPARING, game = GameState.OFF, errorCode = null, summary = null,
                steps = plannedSteps(base.task, config, LocalDate.now().dayOfWeek.value),
                cleanupUnconfirmed = false, resultTask = null,
                // 上一轮结束时的整体收尾在轮转里被跳过，这里把上一轮占用的虚拟屏和连接状态清掉。
                service = ServiceState.IDLE, displayId = null, gameDisplayId = null, panelOff = false,
                cloudStage = null, cloudProgress = null, waitingForGameSince = null,
                panelStateReported = false, keepAwakeUnavailable = false, muteUnavailable = false,
                startupInputUnresponsive = false, startupDisplayDegraded = false, loginNetworkRetrying = false,
                honorSmartResolutionPrompt = false, oplusPermissionMonitoringPrompt = false,
                displayScalePrompt = false, displayScaleDetails = null, gameExitDetails = null,
                shizukuStopped = false, pauseReason = PauseReason.NONE, webStreamDimmed = false,
            )
        }
        return try {
            context.startForegroundService(Intent(context, TaskRunnerService::class.java))
            true
        } catch (_: RuntimeException) {
            rotation = null
            active = null
            // 这一轮没跑起来：交到手里的设备端会话也要关掉，避免占着虚拟屏和游戏进程。
            resumed?.let { runCatching { it.lease.close() } }
            failToStart("foreground_start")
        }
    }

    /** 网页云游戏启动流：跳过 Shizuku/Root 与客户端安装检查，校验任务白名单、WebView 版本、锁屏与移动数据策略。 */
    private fun startWebCloud(): Boolean {
        val initial = state.value
        if (initial.busy) return false
        if (accountStore.multiAccountEnabled() &&
            AccountStore.rotationEntries(accountStore.load(), installedClients()).isNotEmpty()
        ) {
            return failToStart("account_unsupported")
        }
        if (!initial.task.isSupportedIn(RunMode.WEBVIEW_CLOUD)) return false
        val steps = plannedSteps(initial.task, initial.config, LocalDate.now().dayOfWeek.value)
        if (steps.idle) return false
        val quick = webHost.checkWebViewQuick(initial.webViewMinVersion, force = false)
        stateData.update {
            val samePkg = quick.provider == it.webViewProvider && quick.versionName == it.webViewVersion
            it.copy(
                webViewCheck = if (quick.status == WebViewCheckStatus.UNCHECKED) it.webViewCheck else quick.status,
                webViewProvider = quick.provider,
                webViewVersion = quick.versionName,
                webViewMajorVersion = quick.majorVersion ?: if (samePkg) it.webViewMajorVersion else null,
            )
        }
        if (quick.status == WebViewCheckStatus.VERSION_TOO_LOW) {
            return failToStart("webview_version_low")
        }
        if (quick.status == WebViewCheckStatus.UNSUPPORTED) {
            return failToStart("webview_unsupported")
        }
        if (context.getSystemService(KeyguardManager::class.java).isKeyguardLocked) {
            return failToStart("keyguard_locked")
        }
        if (!initial.config.cloudMobileData && webHost.getNetworkType() == "cellular") {
            return failToStart("cloud_mobile_data_disabled")
        }
        main.removeCallbacks(loginPollRunnable)
        webHost.setPaused(false)
        val snapshot = state.value
        active = TaskRun(snapshot)
        recordData.value = null
        logData.value = emptyList()
        stateData.update {
            it.copy(
                phase = TaskPhase.PREPARING, game = GameState.OFF, errorCode = null, summary = null, steps = steps,
                cleanupUnconfirmed = false, resultTask = null,
                cloudStage = null, cloudProgress = null, waitingForGameSince = null,
                panelStateReported = false, keepAwakeUnavailable = false, muteUnavailable = false,
                startupInputUnresponsive = false, startupDisplayDegraded = false, loginNetworkRetrying = false,
                honorSmartResolutionPrompt = false, oplusPermissionMonitoringPrompt = false,
                displayScalePrompt = false, displayScaleDetails = null, gameExitDetails = null,
                shizukuStopped = false, pauseReason = PauseReason.NONE, webStreamDimmed = false,
                webRenderAlive = true,
            )
        }
        return try {
            context.startForegroundService(Intent(context, TaskRunnerService::class.java))
            true
        } catch (_: RuntimeException) {
            active = null
            failToStart("foreground_start")
        }
    }

    fun stop() {
        val run = active ?: return
        if (!run.cancelled.compareAndSet(false, true)) return
        rotation?.stopped = true
        // 停止时不留跨账号的设备端会话：虚拟屏和游戏进程随租约一起结束。
        closeCarriedDevice()
        run.stoppedAt = SystemClock.elapsedRealtime()
        cancelPauseAutoStop(run)
        if (run.runMode == RunMode.WEBVIEW_CLOUD) {
            run.paused.set(false)
            run.pauseReason = PauseReason.NONE
            if (webHostLazy.isInitialized()) {
                webHost.setPaused(false)
                webHost.releaseAllInputs()
            }
            controlExecutor.execute { run.notifyPythonStop() }
        }
        if (state.value.phase != TaskPhase.CLEANING) {
            stateData.update { it.copy(phase = TaskPhase.STOPPING, pauseReason = PauseReason.NONE) }
        }
        // Python 和 native OCR 无法安全地从别的线程终止。超时结束整个宿主，租约随宿主一起关闭。
        main.postDelayed(run.stopTimeout, 60_000)
    }

    /** 多账号轮转中主动停止：只结束当前账号的任务，继续跑下一个账号。 */
    fun stopCurrentAccount() {
        val run = active ?: return
        if (!run.cancelled.compareAndSet(false, true)) return
        run.stopCurrentAccountOnly = true
        run.stoppedAt = SystemClock.elapsedRealtime()
        cancelPauseAutoStop(run)
        if (state.value.phase != TaskPhase.CLEANING) {
            stateData.update { it.copy(phase = TaskPhase.STOPPING, pauseReason = PauseReason.NONE) }
        }
        main.postDelayed(run.stopTimeout, 60_000)
    }

    /** 关闭本次荣耀「智能分辨率」提示弹窗；仅用户明确确认已关闭时持久化，以后不再弹出。 */
    fun dismissHonorSmartResolutionPrompt(confirmedClosed: Boolean) {
        if (confirmedClosed && isHonorDevice()) {
            prefs.edit().putBoolean(KEY_HONOR_SMART_RESOLUTION_CONFIRMED, true).apply()
        }
        stateData.update { it.copy(honorSmartResolutionPrompt = false) }
    }

    private fun honorSmartResolutionConfirmedOrNull(): Boolean? =
        if (isHonorDevice()) prefs.getBoolean(KEY_HONOR_SMART_RESOLUTION_CONFIRMED, false) else null

    /** 关闭本次 OPPO / 一加 / 真我「禁止权限监控」提示弹窗；仅用户明确确认已开启时持久化，以后不再弹出。 */
    fun dismissOplusPermissionMonitoringPrompt(confirmedEnabled: Boolean) {
        if (confirmedEnabled && isOplusDevice()) {
            prefs.edit().putBoolean(KEY_OPLUS_PERMISSION_MONITORING_CONFIRMED, true).apply()
        }
        stateData.update { it.copy(oplusPermissionMonitoringPrompt = false) }
    }

    private fun oplusPermissionMonitoringConfirmedOrNull(): Boolean? =
        if (isOplusDevice()) prefs.getBoolean(KEY_OPLUS_PERMISSION_MONITORING_CONFIRMED, false) else null

    /** 关闭本次「画面缩放或模糊」排查指引弹窗。 */
    fun dismissDisplayScalePrompt() {
        stateData.update { it.copy(displayScalePrompt = false) }
    }

    /** 在 I/O 线程调用，把最近一轮的日志、出错画面和手机信息打成反馈 zip，返回本次打包所用的截图状态。流由调用者关闭。 */
    internal fun writeFeedback(output: OutputStream, includeFrames: Boolean): FeedbackFrameStatus {
        val initialRecord = recordData.value
        val expectedId = initialRecord?.id
        val snapshot = state.value
        val effectiveClient = initialRecord?.takeIf { it.id == expectedId }?.client ?: snapshot.config.gameClient
        val effectiveMode = initialRecord?.runMode ?: snapshot.config.runMode
        val webViewDiag = if (effectiveMode == RunMode.WEBVIEW_CLOUD) {
            val current = currentWebViewDiagnostics(snapshot)
            initialRecord?.webViewDiagnostics(snapshot.webViewMinVersion)?.fallbackTo(current) ?: current
        } else null
        val environment = context.environmentSnapshot(
            snapshot.privilege, snapshot.permission,
            effectiveClient,
            honorSmartResolutionConfirmed = if (effectiveMode == RunMode.WEBVIEW_CLOUD) null else honorSmartResolutionConfirmedOrNull(),
            oplusPermissionMonitoringConfirmed = if (effectiveMode == RunMode.WEBVIEW_CLOUD) null else oplusPermissionMonitoringConfirmedOrNull(),
            displayScaleDiagnosis = if (effectiveMode == RunMode.WEBVIEW_CLOUD) null else parseDisplayScaleMap(snapshot.displayScaleDetails),
            gameExitDiagnosis = if (effectiveMode == RunMode.WEBVIEW_CLOUD) null else parseGameExitMap(snapshot.gameExitDetails),
            runMode = effectiveMode,
            webView = webViewDiag,
        )
        synchronized(logLock) {
            check(!state.value.busy)
            val record = recordData.value.forFeedback(expectedId)
            val attachments = readFeedbackAttachments(framesDir)
            val sources = FeedbackSources(
                record, logFile, diagnostics.files(), attachments.frames,
                environment, snapshot.config.copy(gameClient = effectiveClient).feedbackSettings(),
            )
            writeFeedbackZip(output, sources, includeFrames)
            return attachments.status
        }
    }

    /** 在 I/O 线程调用，读最近一轮保存的出错画面。 */
    internal fun feedbackFrames(): FeedbackAttachments {
        val record = recordData.value
        if (state.value.busy || (record != null && record.feedbackFiles != FeedbackFiles.READY)) return FeedbackAttachments()
        return readFeedbackAttachments(framesDir)
    }

    /** 在后台线程调用，把最近一轮打成待上传的报告写进 directory。内容和反馈文件是同一份。 */
    internal fun prepareReport(directory: File, runId: String, expectedId: String, includeFrames: Boolean, note: String): ReportPackage {
        val initialRecord = recordData.value
        val snapshot = state.value
        val effectiveClient = initialRecord?.takeIf { it.id == expectedId }?.client ?: snapshot.config.gameClient
        val effectiveMode = initialRecord?.takeIf { it.id == expectedId }?.runMode ?: snapshot.config.runMode
        val webViewDiag = if (effectiveMode == RunMode.WEBVIEW_CLOUD) {
            val current = currentWebViewDiagnostics(snapshot)
            initialRecord?.takeIf { it.id == expectedId }?.webViewDiagnostics(snapshot.webViewMinVersion)?.fallbackTo(current) ?: current
        } else null
        val environment = context.environmentSnapshot(
            snapshot.privilege, snapshot.permission,
            effectiveClient,
            honorSmartResolutionConfirmed = if (effectiveMode == RunMode.WEBVIEW_CLOUD) null else honorSmartResolutionConfirmedOrNull(),
            oplusPermissionMonitoringConfirmed = if (effectiveMode == RunMode.WEBVIEW_CLOUD) null else oplusPermissionMonitoringConfirmedOrNull(),
            displayScaleDiagnosis = if (effectiveMode == RunMode.WEBVIEW_CLOUD) null else parseDisplayScaleMap(snapshot.displayScaleDetails),
            gameExitDiagnosis = if (effectiveMode == RunMode.WEBVIEW_CLOUD) null else parseGameExitMap(snapshot.gameExitDetails),
            runMode = effectiveMode,
            webView = webViewDiag,
        )
        synchronized(logLock) {
            check(!state.value.busy)
            val record = recordData.value.forFeedback(expectedId)
            val sources = FeedbackSources(
                record, logFile, diagnostics.files(), readFeedbackFrames(framesDir),
                environment, snapshot.config.copy(gameClient = effectiveClient).feedbackSettings(),
            )
            // 没有正常结束的一轮记录里没有结果，错误码看界面上的（比如 interrupted）。
            val code = record?.result?.takeUnless { it == "success" || it == "stopped" }
                ?: snapshot.errorCode.takeIf { record?.result == null }
            val input = ReportInput(
                sources, includeFrames, note, code, record?.privilege ?: snapshot.privilege,
                if (effectiveMode == RunMode.WEBVIEW_CLOUD) GameClient.CLOUD else (record?.client ?: snapshot.config.gameClient),
                BuildConfig.VERSION_NAME,
                runMode = effectiveMode,
                webView = webViewDiag,
            )
            return writeReportPackage(directory, runId, input)
        }
    }

    private fun writeRecord(record: RunRecord) {
        runCatching { saveRecord(record) }.onFailure { Log.w("M7ATask", "Cannot save run record", it) }
    }

    private fun saveRecord(record: RunRecord, verify: Boolean = false) {
        val bytes = record.encodeLocal().encodeToByteArray()
        val stream = recordFile.startWrite()
        try {
            stream.write(bytes)
            recordFile.finishWrite(stream)
        } catch (error: Exception) {
            recordFile.failWrite(stream)
            throw error
        }
        // AtomicFile 在部分系统上替换失败只写日志。换轮时核对实际可读的内容。
        if (verify) check(recordFile.readFully().contentEquals(bytes))
    }

    internal fun begin(onFinished: () -> Unit): Boolean {
        val run = active ?: return false
        if (run.started) return true
        run.started = true
        worker.execute {
            val result = run.execute()
            main.post {
                main.removeCallbacks(run.stopTimeout)
                cancelPauseAutoStop(run)
                active = null
                val pendingRotation = rotation
                if (pendingRotation != null) {
                    // 只有任务执行阶段出错才降级；切号阶段失败直接不执行、不重做。
                    // 例外：切号画面长时间无法识别（偶发异常页面挡住）时，杀后台重启切号重试一次。
                    val canDowngrade = shouldDowngradeToRestart(
                        result,
                        accountStore.switchMode(pendingRotation.current.client),
                        pendingRotation.stopped,
                        pendingRotation.restartRetryIndex == pendingRotation.index,
                        failedDuringAccountSwitch = run.failedDuringAccountSwitch,
                    ) || shouldRetryAccountPageError(
                        result,
                        accountStore.switchMode(pendingRotation.current.client),
                        pendingRotation.stopped,
                        pendingRotation.restartRetryIndex == pendingRotation.index,
                    )
                    if (canDowngrade) {
                        pendingRotation.restartRetryIndex = pendingRotation.index
                        Log.i("M7ATask", "多账号轮转：${pendingRotation.current.name} 任务出错（$result），降级为杀后台重新切号重试")
                        startRotationRun()
                        return@post
                    }
                    val finishedAccount = pendingRotation.current
                    pendingRotation.results.add(
                        RotationResult(finishedAccount.id, finishedAccount.name, result, finishedAccount.client)
                    )
                    val stopRotation = (result == "stopped" && !run.stopCurrentAccountOnly) || pendingRotation.stopped
                    if (!stopRotation) {
                        pendingRotation.index += 1
                        if (!pendingRotation.finished) {
                            Log.i("M7ATask", "多账号轮转：已完成 ${finishedAccount.name}（$result），自动继续下一个账号")
                            startRotationRun()
                            return@post
                        }
                    }
                    rotation = null
                    // 轮转结束（全部跑完或全部停止）：关掉没被接手的会话后，清理可能残留的游戏进程。
                    // 不主动拉起任何区服 App，避免手机前台自动跳转到游戏。
                    closeCarriedDevice { closed ->
                        cleanupAfterRotation(
                            run.privilege,
                            lastClient = finishedAccount.client.takeUnless { closed },
                            residualSession = !closed,
                        )
                    }
                }
                val rotationResult = pendingRotation?.let { rotationSummary(it.results, it.stopped) } ?: result
                // 「本轮结果」展示多账号页所有已勾选账号，未执行到的保留「没有执行」占位。
                val visibleResults = pendingRotation?.let {
                    rotationDisplayResults(it.entries, it.results)
                }
                val rotationSteps = visibleResults?.let(::rotationResultSteps)
                val rotationSummaryText = visibleResults?.joinToString("；") { row ->
                    val label = when (row.result) {
                        "success" -> "完成"
                        "not_run" -> context.getString(R.string.step_pending)
                        else -> row.result
                    }
                    "${row.name}：$label"
                }
                val isWebCloud = run.runMode == RunMode.WEBVIEW_CLOUD
                val honorConfirmed = if (isWebCloud) null else honorSmartResolutionConfirmedOrNull()
                val oplusConfirmed = if (isWebCloud) null else oplusPermissionMonitoringConfirmedOrNull()
                val waitingDurationMs = run.waitingForGameStartedAt?.let { start ->
                    ((run.stoppedAt ?: SystemClock.elapsedRealtime()) - start).coerceAtLeast(0L)
                }
                val promptHonor = honorConfirmed != null && shouldPromptHonorSmartResolution(
                    honorDevice = true,
                    alreadyConfirmed = honorConfirmed,
                    result = result,
                    waitingForGameDurationMs = waitingDurationMs,
                    gameReadyReached = run.gameReadyReached,
                    manualLoginSeen = run.manualLoginSeen,
                    inCloudQueue = run.inCloudQueue,
                )
                val promptDisplayScale = !isWebCloud && shouldPromptDisplayScaleAbnormal(
                    result = result,
                    startupDisplayDegraded = run.startupDisplayDegraded,
                    honorPromptShown = promptHonor,
                    gameReadyReached = run.gameReadyReached,
                    manualLoginSeen = run.manualLoginSeen,
                    inCloudQueue = run.inCloudQueue,
                )
                val promptOplus = !isWebCloud && !promptDisplayScale && oplusConfirmed != null && shouldPromptOplusPermissionMonitoring(
                    oplusDevice = true,
                    privilege = run.privilege,
                    alreadyConfirmed = oplusConfirmed,
                    result = result,
                    startupInputUnresponsive = run.startupInputUnresponsive,
                    startupDisplayDegraded = run.startupDisplayDegraded,
                    waitingForGameDurationMs = waitingDurationMs,
                    gameReadyReached = run.gameReadyReached,
                    manualLoginSeen = run.manualLoginSeen,
                    inCloudQueue = run.inCloudQueue,
                )
                // 首次断连时授权服务已经不在，才算 Shizuku 中途停止；连接超时而 Shizuku 还在的不算。
                val shizukuStopped = !isWebCloud && run.shizukuLost && result == "disconnected"
                stateData.update {
                    checkedPermission(it).copy(
                        // 轮转结束回到首页选中的全局区服，避免停留在最后一个账号的客户端。
                        config = if (pendingRotation != null) decodeTaskConfig(prefs.getString(KEY_CONFIG, null)) else it.config,
                        accountSwitchStage = false, switchingAccount = false,
                        service = ServiceState.IDLE,
                        displayId = null,
                        gameDisplayId = null,
                        panelOff = false, panelStateReported = false, keepAwakeUnavailable = false, muteUnavailable = false,
                        game = if (result == "manual_action_required") it.game.withManualAction(result) else GameState.OFF,
                        waitingForGameSince = null,
                        startupInputUnresponsive = false, loginNetworkRetrying = false,
                        startupDisplayDegraded = false,
                        honorSmartResolutionPrompt = promptHonor,
                        oplusPermissionMonitoringPrompt = promptOplus,
                        displayScalePrompt = promptDisplayScale,
                        displayScaleDetails = run.displayScaleDetails,
                        gameExitDetails = run.gameExitDetails.takeIf { result == "game_exited" },
                        shizukuStopped = shizukuStopped,
                        webRenderAlive = if (webHostLazy.isInitialized()) webHost.isRenderAlive else it.webRenderAlive,
                        rotation = null,
                    ).withRunResult(rotationResult, run.cleanupError != null, rotationSummaryText ?: run.summary).let { updated ->
                        if (rotationSteps != null) updated.copy(steps = rotationSteps) else updated
                    }
                }
                run.record?.let { started ->
                    val finalWv = run.finalWebViewDiagnostics
                    val finished = started.copy(
                        finishedAt = System.currentTimeMillis(), result = rotationResult,
                        summary = rotationSummaryText ?: run.summary, steps = rotationSteps ?: state.value.steps,
                        rotationClients = pendingRotation?.entries?.map { it.client.id }?.distinct().orEmpty(),
                        // 记录会原样进反馈文件和上报的 meta，只留去标识后的一行。
                        failure = run.failure?.let { scrubPrivateText(errorLine(it)).take(FAILURE_LIMIT) },
                        disconnect = run.firstDisconnect?.let(::scrubPrivateText),
                        cleanup = run.cleanupError,
                        shizukuStopped = shizukuStopped,
                        webViewProvider = finalWv?.provider ?: started.webViewProvider,
                        webViewVersion = finalWv?.version ?: started.webViewVersion,
                        bridgeVersion = finalWv?.bridgeVersion ?: started.bridgeVersion,
                        webViewCheckResult = finalWv?.checkResult ?: started.webViewCheckResult,
                        webViewFirstConnectResult = finalWv?.firstConnectResult ?: started.webViewFirstConnectResult,
                        webViewLastLaunchResult = finalWv?.lastLaunchResult ?: started.webViewLastLaunchResult,
                        webViewLastLaunchErrorCode = finalWv?.lastLaunchErrorCode ?: started.webViewLastLaunchErrorCode,
                    )
                    // 在本次主线程回调中同步反馈页，避免等待落盘时把刚结束的任务显示成「没有正常结束」。
                    recordData.value = finished
                    recordSpecial(finished.task, finished.startedAt, result, finished.summary)
                    worker.execute { writeRecord(finished) }
                }
                onFinished()
            }
        }
        return true
    }

    private fun failToStart(code: String): Boolean {
        val current = state.value
        val mode = current.config.runMode
        val isWebCloud = mode == RunMode.WEBVIEW_CLOUD
        val webViewDiag = if (isWebCloud) {
            if (webHostLazy.isInitialized()) {
                webHost.recordLaunchOutcome(code, code)
            }
            currentWebViewDiagnostics(current).copy(lastLaunchResult = code, lastLaunchErrorCode = code)
        } else null
        usage.preflightError(current.task, current.privilege, code, runMode = mode, webView = webViewDiag)
        val client = if (isWebCloud) GameClient.CLOUD else current.config.gameClient
        val title = errorInfo(code, client = client)?.let { context.getString(it.title) } ?: code
        val failed = FailedStart(
            current, code, context.getString(R.string.log_task_not_started, title, code), BuildConfig.VERSION_NAME,
            webView = webViewDiag,
        )
        failed.publish(stateData, recordData, logData)
        worker.execute {
            if (recordData.value?.id != failed.record.id) return@execute
            val saved = runCatching {
                val environment = context.environmentLine(current.privilege, context.getString(client.label), runMode = mode, webView = webViewDiag)
                synchronized(logLock) {
                    failed.writeFiles(environment, logFile, diagnostics, framesDir) { saveRecord(it, verify = true) }
                }
            }.onFailure { Log.w("M7ATask", "Cannot prepare failed start feedback", it) }.getOrNull()
            main.post { failed.finish(recordData, logData, saved) }
        }
        return false
    }

    internal fun recover(onStartup: Boolean = false) {
        if (!marker.baseFile.exists() || state.value.busy) return
        val saved = runCatching { ActiveTaskMarker.decode(marker.readFully().decodeToString()) }.getOrNull()
        if (onStartup) stateData.update { it.withActiveMarker(saved, recordData.value) }
        val privilege = listOfNotNull(saved?.privilege, state.value.privilege)
            .firstOrNull { access.state(it) == PermissionState.READY } ?: return
        stateData.update { it.copy(service = ServiceState.RECOVERING) }
        worker.execute {
            try {
                access.recoverAudio(privilege)
                marker.delete()
                appLog(LogLevel.INFO, "已完成上次运行的音频恢复检查")
            } catch (error: Exception) {
                appLog(LogLevel.WARNING, "上次运行的音频恢复仍待确认：${error.message}")
            } finally {
                stateData.update { it.copy(service = ServiceState.IDLE) }
            }
        }
    }

    private fun appLog(
        level: LogLevel,
        message: String,
        heading: Boolean = false,
        clientTag: Boolean = true,
    ) = appendLog(logEntry(System.currentTimeMillis(), level, LogCategory.APP, message, heading), clientTag)

    private fun appendLog(entry: LogEntry, clientTag: Boolean = true) {
        // 跨服轮转时每条日志都标明当前区服；环境信息本身已含区服，由调用方显式跳过。
        val logClient = if (active?.runMode == RunMode.WEBVIEW_CLOUD) GameClient.CLOUD
        else active?.account?.client ?: state.value.config.gameClient
        val tagged = if (!clientTag || entry.level == LogLevel.DEBUG) entry
        else entry.copy(message = "[${context.getString(logClient.label)}] ${entry.message}")
        synchronized(logLock) {
            runCatching {
                if (tagged.level == LogLevel.DEBUG) diagnostics.append(tagged)
                else logFile.appendText(tagged.toLogText(), Charsets.UTF_8)
            }.onFailure {
                Log.w("M7ATask", "Cannot write task log", it)
            }
            if (tagged.level != LogLevel.DEBUG) {
                logData.update { (it + tagged.forDisplay(tracebackFallback)).takeLast(LOG_LINES) }
            }
        }
    }

    inner class TaskRun internal constructor(
        private val snapshot: TaskState,
        internal val account: MobileAccount? = null,
        /** 任务出错后强制改用杀后台重启切号，覆盖该服的「游戏内切换账号」设置。 */
        internal val forceRestartSwitch: Boolean = false,
        /** 沿用上一个账号保留的设备端会话和虚拟屏：同一个设备服务、游戏进程不重启，直接在游戏内切号。 */
        private val resumedDevice: CarriedDevice? = null,
        /** 本轮成功后把设备端会话和虚拟屏留给下一个账号，不关闭游戏进程。 */
        private val keepDeviceForNext: Boolean = false,
    ) {
        internal val privilege: Privilege get() = snapshot.privilege
        internal val runMode: RunMode get() = snapshot.config.runMode
        internal val config: TaskConfig get() = snapshot.config
        internal var started = false
        internal val cancelled = AtomicBoolean()
        internal val paused = AtomicBoolean()
        internal val resuming = AtomicBoolean()
        internal val resumeEpoch = AtomicInteger(0)
        @Volatile internal var pauseTimerArmed = false
        @Volatile internal var pauseReason: PauseReason = PauseReason.NONE
        @Volatile internal var phaseBeforePause: TaskPhase = TaskPhase.RUNNING
        @Volatile internal var forcedErrorCode: String? = null
        @Volatile internal var webExitConfirmed = false
        @Volatile internal var finalWebViewDiagnostics: WebViewDiagnostics? = null
        @Volatile private var pythonPauseController: PyObject? = null
        @Volatile private var pythonResumeVerifier: PyObject? = null
        @Volatile internal var stoppedAt: Long? = null
        @Volatile internal var waitingForGameStartedAt: Long? = null
        @Volatile internal var startupInputUnresponsive = false
        @Volatile internal var startupDisplayDegraded = false
        /** 切号阶段失败标记：只要是在切号过程中报错，就不降级为杀后台重做任务。 */
        @Volatile internal var failedDuringAccountSwitch = false
        /** 主动停止时只结束当前账号的任务，轮转继续下一个账号。 */
        @Volatile internal var stopCurrentAccountOnly = false
        @Volatile internal var displayScaleDetails: String? = null
        @Volatile internal var gameExitDetails: String? = null
        @Volatile internal var manualLoginSeen = false
        @Volatile internal var gameReadyReached = false
        @Volatile internal var inCloudQueue = false
        /** 运行中 Shizuku 服务停止了：首次断连时授权服务已不在，或收尾开始前收到了 Binder 断开。 */
        @Volatile internal var shizukuLost = false
        /** 收尾开始前最后一条错误。上报摘要用它，收尾时的清理异常不会把它顶掉。 */
        @Volatile internal var failure: String? = null
            private set
        /** 首次断连时的诊断：设备端进程状态和授权状态。 */
        @Volatile internal var firstDisconnect: String? = null
            private set
        /** 收尾没能确认的原因，比如 Shizuku 已断开时的 DeadObjectException。 */
        @Volatile internal var cleanupError: String? = null
            private set
        @Volatile private var cleaningStarted = false
        @Volatile private var binderDeathLogged = false
        internal val stopTimeout = Runnable { if (active === this) Process.killProcess(Process.myPid()) }
        internal val pauseAutoStop = Runnable { onPauseAutoStopTimeout(this) }
        private var device: DeviceLease? = resumedDevice?.lease
        private var devicePort: Int? = resumedDevice?.port
        private var deviceError: String? = null
        private var disconnectReported = false
        private val cleanup = TaskCleanup { error ->
            cleanupError = error.toString()
            appLog(LogLevel.ERROR, "$CLEANUP_UNCONFIRMED_LOG$error")
        }
        private var audioPending = if (snapshot.config.runMode == RunMode.WEBVIEW_CLOUD) false else marker.baseFile.exists()
        private var movingBack = false
        private var usageRun: UsageTelemetry.Run? = null
        private var usageStage = UsageStage.PREPARING
        private val timings = mutableMapOf<String, Long>()
        internal var summary: String? = null
            private set
        internal var record: RunRecord? = null
            private set
        // 沿用上一轮会话时设备端服务还是用同一个令牌起的，这里必须继续用同一个令牌连接。
        private val token = resumedDevice?.token ?: newToken()

        internal fun execute(): String {
            val wake = context.getSystemService(PowerManager::class.java)
                .newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "${context.packageName}:task")
                .apply { setReferenceCounted(false) }
            val renewal = WakeLockRenewal(
                acquire = wake::acquire,
                release = { if (wake.isHeld) wake.release() },
                now = SystemClock::uptimeMillis,
                postAtTime = { task, time -> main.postAtTime(task, time) },
                removeCallbacks = main::removeCallbacks,
                onRenewalError = { error ->
                    appLog(LogLevel.WARNING, context.getString(
                        R.string.log_wake_lock_renewal_failed, error.message ?: error.javaClass.simpleName,
                    ))
                },
            )
            var result = "runtime_error"
            try {
                val isWebCloud = runMode == RunMode.WEBVIEW_CLOUD
                val initialWebView = if (isWebCloud) currentWebViewDiagnostics(snapshot) else null
                usageRun = usage.startTask(
                    snapshot.task, snapshot.privilege, snapshot.config.panelOff, snapshot.config.gameClient,
                    runMode = runMode, webView = initialWebView,
                )
                // 多账号轮转时保留前面账号的运行日志，避免每切一个账号就把运行日志清掉；
                // 同一账号降级重试时也不清日志，保留触发重试的失败现场。
                val keepRotationLogs = account != null && rotation?.logStarted == true
                synchronized(logLock) {
                    if (!keepRotationLogs) {
                        logFile.writeText("")
                        logData.value = emptyList()
                        framesDir.deleteRecursively()
                        if (account != null) rotation?.logStarted = true
                    }
                    diagnostics.clear()
                }
                val client = if (isWebCloud) GameClient.CLOUD else snapshot.config.gameClient
                val runId = UUID.randomUUID().toString()
                record = RunRecord(
                    id = runId,
                    task = snapshot.task,
                    privilege = snapshot.privilege,
                    client = client,
                    startedAt = System.currentTimeMillis(),
                    version = BuildConfig.VERSION_NAME,
                    environment = context.environmentLine(snapshot.privilege, context.getString(client.label), runMode = runMode, webView = initialWebView),
                    runMode = runMode,
                    webViewProvider = initialWebView?.provider,
                    webViewVersion = initialWebView?.version,
                    bridgeVersion = initialWebView?.bridgeVersion,
                    webViewCheckResult = initialWebView?.checkResult,
                    webViewFirstConnectResult = initialWebView?.firstConnectResult,
                    webViewLastLaunchResult = initialWebView?.lastLaunchResult,
                    webViewLastLaunchErrorCode = initialWebView?.lastLaunchErrorCode,
                ).also {
                    writeRecord(it)
                    recordData.value = it
                    // 先记下开始时间，中途被系统结束时也知道上次没跑完。
                    recordSpecial(it.task, it.startedAt, result = null, summary = null)
                    // 日志开头写一行手机和版本，只截日志页的反馈也带着它。
                    appLog(LogLevel.INFO, it.environment, clientTag = false)
                    account?.let { acc ->
                        // 区服由 appendLog 统一加在行首；多账号轮转时用分节标题隔开每个账号的日志。
                        appLog(LogLevel.INFO, "当前账号：${acc.name}（${acc.loginHint}）", heading = true)
                    }
                }
                val appSignature = context.checkAppSignature()
                if (appSignature.status == AppSignatureStatus.UNOFFICIAL) {
                    val details = listOfNotNull(
                        appSignature.signerPrefix?.let { "签名 $it" },
                        appSignature.apkSizeBytes?.let { "大小 $it 字节" },
                    ).joinToString("，")
                    val suffix = if (details.isEmpty()) "" else "（$details）"
                    appLog(LogLevel.WARNING, "检测到非官方签名安装包$suffix；安装包可能因下载损坏后重新签名或被二次打包")
                } else if (appSignature.status == AppSignatureStatus.READ_FAILED) {
                    appLog(LogLevel.DEBUG, "未能读取当前安装包签名证书")
                }
                if (initialWebView != null) {
                    appLog(LogLevel.INFO, initialWebView.toLogSummary(Build.VERSION.RELEASE, Build.VERSION.SDK_INT))
                }
                synchronized(logLock) {
                    appLog(LogLevel.INFO, "任务开始时应用在${if (appVisible) "前台" else "后台"}")
                }
                val power = runCatching { context.getSystemService(PowerManager::class.java) }.getOrNull()
                val activities = runCatching { context.getSystemService(ActivityManager::class.java) }.getOrNull()
                val ignoringBattery = runCatching { power?.isIgnoringBatteryOptimizations(context.packageName) }.getOrNull()
                val backgroundRestricted = runCatching { activities?.isBackgroundRestricted }.getOrNull()
                val powerSave = runCatching { power?.isPowerSaveMode }.getOrNull()
                appLog(
                    LogLevel.DEBUG,
                    "启动电池与后台环境：ignore_battery_optimizations=$ignoringBattery, background_restricted=$backgroundRestricted, power_save_mode=$powerSave",
                )
                appLog(LogLevel.DEBUG, context.lastProcessExitDescription())
                val markerStream = marker.startWrite()
                try {
                    markerStream.write(ActiveTaskMarker(snapshot.privilege, runId).encode().encodeToByteArray())
                    marker.finishWrite(markerStream)
                } catch (error: Exception) {
                    marker.failWrite(markerStream)
                    throw error
                }
                renewal.start()
                result = if (isCancelled()) {
                    "stopped"
                } else {
                    val webCheckFailure = if (runMode == RunMode.WEBVIEW_CLOUD) {
                        ensureWebViewCapabilityBeforeRun()
                    } else null
                    webCheckFailure ?: if (isCancelled()) "stopped" else runPython()
                }
            } catch (error: Exception) {
                val message = "任务执行失败：${error.message}"
                noteFailure(message)
                appLog(LogLevel.ERROR, message)
                result = when {
                    isCancelled() -> "stopped"
                    isApkCorruptedThrowable(error) -> "apk_corrupted"
                    else -> "runtime_error"
                }
            } finally {
                if (runMode == RunMode.WEBVIEW_CLOUD) {
                    result = resolveFinalWebCloudResult(result, forcedErrorCode, isCancelled())
                    if (!gameReadyReached) {
                        if (isWebViewConnectCompatibilityResult(result)) {
                            webHost.recordConnectOutcome(result)
                        }
                        val launchErr = result.takeUnless { it == "success" || it == "stopped" }
                        webHost.recordLaunchOutcome(result, launchErr)
                    }
                }
                val taskResult = result
                try {
                    result = cleanup.finish(taskResult) {
                        renewal.use {
                            cleaning()
                            if (runMode == RunMode.WEBVIEW_CLOUD) {
                                cancelPauseAutoStop(this@TaskRun)
                                if (webHostLazy.isInitialized()) {
                                    webHost.setPaused(false)
                                    webHost.releaseAllInputs()
                                    try {
                                        if (!webExitConfirmed) {
                                            val exitResp = webHost.exitCloudGame(8_000)
                                            val exitMap = runCatching { Json.decode(exitResp) as? Map<*, *> }.getOrNull()
                                            if (exitMap?.get("ok") != true) {
                                                val code = exitMap?.get("code") as? String ?: "cleanup_pending"
                                                val msg = exitMap?.get("message") as? String ?: "WebView exit unconfirmed"
                                                throw IllegalStateException("$code: $msg")
                                            }
                                        }
                                    } finally {
                                        webHost.resetSessionState()
                                    }
                                }
                            } else {
                                var closeFailed = false
                                // 官服游戏内切换：本轮成功后把设备端会话和虚拟屏交给下一个账号，
                                // 不再关闭租约，游戏进程留在后台虚拟屏上不杀后台。
                                val keep = keepDeviceForNext && taskResult == "success" && !isCancelled()
                                    && !disconnectReported && device != null && devicePort != null
                                if (keep) {
                                    carryDevice(device!!, token, devicePort!!)
                                    device = null
                                }
                                try {
                                    device?.close()
                                } catch (error: Exception) {
                                    closeFailed = true
                                    throw error
                                } finally {
                                    if (shouldReportDeviceDiagnostic(disconnectReported, closeFailed, taskResult)) {
                                        reportDeviceDiagnostic("收尾后的状态", LogLevel.DEBUG)
                                    }
                                }
                                if (keep) appLog(LogLevel.INFO, "游戏内切换账号：保留设备端会话和游戏进程，下一个账号直接在游戏内切号")
                            }
                        }
                    }
                } finally {
                    pythonPauseController = null
                    pythonResumeVerifier = null
                    val steps = state.value.steps
                    val outcome = when {
                        result == "success" -> UsageOutcome.SUCCESS
                        result == "stopped" || HandOff.of(result) != null -> UsageOutcome.STOPPED
                        result == "task_failed" && steps.any { it.status == StepStatus.DONE } -> UsageOutcome.PARTIAL
                        else -> UsageOutcome.FAILED
                    }
                    val finalWv = if (runMode == RunMode.WEBVIEW_CLOUD) {
                        currentWebViewDiagnostics(state.value).also { finalWebViewDiagnostics = it }
                    } else null
                    usage.finishTask(
                        usageRun, outcome, if (result == taskResult) usageStage else UsageStage.CLEANUP,
                        usageReason(result, shizukuLost), steps.firstOrNull { it.status == StepStatus.FAILED }?.step, timings,
                        extraProperties = webviewTelemetryFields(finalWv),
                    )
                    if (finalWv != null) {
                        appLog(LogLevel.INFO, finalWv.toLogSummary(Build.VERSION.RELEASE, Build.VERSION.SDK_INT))
                    }
                    if (cleanup.confirmed && !audioPending) marker.delete()
                }
                val level = when {
                    result == "success" || result == "stopped" -> LogLevel.INFO
                    HandOff.of(result) != null -> LogLevel.WARNING
                    else -> LogLevel.ERROR
                }
                appLog(level, "$RUN_END_LOG$result")
            }
            return result
        }

        /** 进入官方网页和 Python 之前完成 WebView 版本与本地空白页能力检测，不登录也不耗云游戏时长。 */
        private fun ensureWebViewCapabilityBeforeRun(): String? {
            val check = webHost.checkWebViewCapability(snapshot.webViewMinVersion, force = false)
            stateData.update {
                it.copy(
                    webViewCheck = check.status,
                    webViewProvider = check.provider,
                    webViewVersion = check.versionName,
                    webViewMajorVersion = check.majorVersion,
                )
            }
            val summaryLine = "WebView 兼容性预检：status=${check.status.name}, provider=${check.provider ?: "未知"}, " +
                "version=${check.versionName ?: "未知"}, major=${check.majorVersion ?: "未知"}, min=${check.minVersion}, fromCache=${check.fromCache}" +
                (check.reason?.let { ", reason=$it" } ?: "")
            when (check.status) {
                WebViewCheckStatus.READY -> {
                    appLog(LogLevel.INFO, summaryLine)
                    return null
                }
                WebViewCheckStatus.VERSION_TOO_LOW -> {
                    val versionDesc = if (check.majorVersion != null && parseWebViewMajorVersion(check.versionName) != check.majorVersion) {
                        "当前内核 Chromium ${check.majorVersion}，组件 ${check.versionName ?: "未知"}"
                    } else {
                        "当前 ${check.versionName ?: "未知"}"
                    }
                    val msg = "系统 WebView 版本过低（$versionDesc，最低要求 Chromium ${check.minVersion}），请先更新系统 WebView"
                    noteFailure(msg)
                    appLog(LogLevel.ERROR, "$summaryLine；$msg")
                    return "webview_version_low"
                }
                WebViewCheckStatus.UNSUPPORTED -> {
                    val msg = "当前系统 WebView 缺少云游戏所需接口能力（${check.reason ?: "unknown"}），已中止启动"
                    noteFailure(msg)
                    appLog(LogLevel.ERROR, "$summaryLine；$msg")
                    return "webview_unsupported"
                }
                else -> {
                    appLog(LogLevel.WARNING, "$summaryLine；预检结果暂不确定，将通过首次正式连接最终确认")
                    return null
                }
            }
        }

        private fun runPython(): String {
            val boot = SystemClock.elapsedRealtime()
            val workspace = prepareRuntime()
            val module = Python.getInstance().getModule("android_task")
            appLog(LogLevel.INFO, "Python 启动与资源准备耗时 ${SystemClock.elapsedRealtime() - boot} ms")
            val locale = context.resources.configuration.locales[0]
            val language = when (locale.language) {
                "zh" -> if (locale.country in listOf("TW", "HK", "MO") || locale.script == "Hant") "zh_TW" else "zh_CN"
                "ja" -> "ja_JP"
                "ko" -> "ko_KR"
                else -> "en_US"
            }
            val config = snapshot.config
            val settings = Json.encode(config.toSettings(catalog))
            val result = if (config.runMode == RunMode.WEBVIEW_CLOUD) {
                module.callAttr(
                    "run", workspace.path, token, Build.VERSION.SDK_INT, Build.VERSION.RELEASE, Build.MODEL,
                    "x86_64" in Build.SUPPORTED_ABIS, snapshot.task.name, settings, config.panelOff, config.muteGame,
                    language, this, framesDir.path, config.runMode.name, webHost,
                ).toString()
            } else {
                val args = mutableListOf<Any?>(
                    workspace.path, token, Build.VERSION.SDK_INT, Build.VERSION.RELEASE, Build.MODEL,
                    "x86_64" in Build.SUPPORTED_ABIS, snapshot.task.name, settings, config.panelOff, config.muteGame,
                    language, this, framesDir.path,
                )
                if (account != null) {
                    // run() 的后面四个参数依次是 run_mode、web_host、account、append_frames；轮转时要一起传，避免落到 run_mode 上。
                    val mode = accountStore.switchMode(account.client)
                    args.add(config.runMode.name)
                    args.add(null)
                    args.add(Json.encode(mapOf(
                        "login_hint" to account.loginHint,
                        "uid" to account.uid,
                        // 单账号「直接进入游戏」在降级重试时仍保持 direct，不回退到切号流程。
                        "switch_mode" to if (mode == SwitchMode.DIRECT) SwitchMode.DIRECT.wire
                        else if (forceRestartSwitch) SwitchMode.RESTART.wire else mode.wire,
                        // 游戏内切换账号跨账号沿用设备端会话：本轮沿用上一轮的连接，成功后也留给下一个账号。
                        "resume_session" to (resumedDevice != null),
                        "keep_session" to keepDeviceForNext,
                    )))
                    // 多账号轮转时每个账号各自保留最多 3 张出错画面，不互相覆盖；单账号模式仍沿用覆盖语义。
                    args.add(true)
                }
                module.callAttr("run", *args.toTypedArray()).toString()
            }
            return if (result == "runtime_error") deviceError ?: result else result
        }

        internal fun noteForcedFailure(message: String) = noteFailure(message)

        internal fun notifyPythonPause() {
            runCatching { pythonPauseController?.callAttr("request_pause") }
                .onFailure { Log.w("M7ATask", "Failed to signal Python pause", it) }
        }

        internal fun notifyPythonResume() {
            runCatching { pythonPauseController?.callAttr("request_resume") }
                .onFailure { Log.w("M7ATask", "Failed to signal Python resume", it) }
        }

        internal fun notifyPythonStop() {
            runCatching { pythonPauseController?.callAttr("request_stop") }
                .onFailure { Log.w("M7ATask", "Failed to signal Python stop", it) }
        }

        internal fun verifyOrReconnectAfterResume(): String? {
            val verifier = pythonResumeVerifier ?: return null
            return try {
                val res = verifier.call() ?: return null
                val asBool = runCatching { res.toJava(Boolean::class.javaObjectType) }.getOrNull()
                when {
                    asBool == true -> null
                    asBool == false -> "webview_disconnected"
                    else -> {
                        val text = runCatching { res.toString() }.getOrDefault("").trim()
                        if (text.isEmpty() || text.equals("ok", ignoreCase = true) || text.equals("true", ignoreCase = true) || text == "None") {
                            null
                        } else {
                            text
                        }
                    }
                }
            } catch (error: Throwable) {
                Log.w("M7ATask", "Resume verification failed", error)
                val msg = error.message.orEmpty()
                when {
                    "cloud_time_exhausted" in msg -> "cloud_time_exhausted"
                    "webview_not_logged_in" in msg -> "webview_not_logged_in"
                    "webview_render_gone" in msg -> "webview_render_gone"
                    "cloud_mobile_data_disabled" in msg -> "cloud_mobile_data_disabled"
                    else -> "webview_disconnected"
                }
            }
        }

        // 以下方法由同一工作线程上的 Python 调用。
        fun isCancelled(): Boolean = cancelled.get()

        fun isPaused(): Boolean = paused.get()

        /** Python 注册同进程内存版 pause_ctl 及可选的恢复前重连钩子。 */
        @JvmOverloads
        fun registerPauseController(controller: PyObject?, resumeVerifier: PyObject? = null) {
            pythonPauseController = controller
            pythonResumeVerifier = resumeVerifier
        }

        /** Python pause_ctl 状态回执（pausing / paused / running / stopping）。 */
        fun onPauseStateChanged(stateName: String) {
            appLog(LogLevel.DEBUG, "Python 暂停状态变更：$stateName")
        }

        /** 网页版页面加载完成准备进入游戏阶段（替代 ADB 的 displayReady）。 */
        fun webPageReady() {
            observeStage(UsageStage.GAME_START)
            val cancelledNow = isCancelled()
            val waitStart = if (!cancelledNow) {
                waitingForGameStartedAt ?: SystemClock.elapsedRealtime().also { waitingForGameStartedAt = it }
            } else waitingForGameStartedAt
            stateData.update {
                it.copy(
                    game = GameState.STARTING,
                    phase = if (cancelledNow || it.phase == TaskPhase.PAUSED) it.phase else TaskPhase.WAITING_FOR_GAME,
                    waitingForGameSince = if (cancelledNow) it.waitingForGameSince else waitStart,
                )
            }
        }

        /** Python 探测到网页登录态变化时同步到界面状态。 */
        fun webLoginChanged(stateName: String) {
            val next = WebLoginState.entries.firstOrNull { it.name.equals(stateName, ignoreCase = true) } ?: return
            stateData.update { it.copy(webLogin = next) }
        }

        /** Python 收尾已确认退出云游戏串流时标记，避免宿主重复轮询。 */
        fun webExitConfirmed() {
            webExitConfirmed = true
        }

        /** 当前在后台，或刚在 10 秒内从后台返回前台时返回 true，用于识别解冻瞬间的后台冻结事件。 */
        fun wasInBackgroundRecently(): Boolean = synchronized(logLock) {
            if (!appVisible) return@synchronized true
            val returned = lastReturnedForegroundAt ?: return@synchronized false
            (SystemClock.elapsedRealtime() - returned) in 0L..10_000L
        }

        private fun observeStage(stage: UsageStage) {
            usageStage = stage
            usage.taskStage(usageRun, stage, timings)
        }

        fun ocrStarting() = observeStage(UsageStage.OCR)

        fun ocrReady(elapsedMs: Long) {
            timings["ocr_init_seconds"] = elapsedMs
            usage.taskStage(usageRun, usageStage, timings)
        }

        fun log(timeMs: Long, level: String, category: String, message: String, heading: Boolean) {
            // 区服前缀统一在 appendLog 里加，避免和它重复。
            val entry = logEntry(timeMs, LogLevel.valueOf(level), LogCategory.valueOf(category), message, heading)
            if (entry.level == LogLevel.ERROR) noteFailure(message)
            appendLog(entry)
        }

        /** 收尾开始前的错误才是这一轮出错的原因，之后的清理异常不算。 */
        private fun noteFailure(message: String) {
            if (!cleaningStarted) failure = message
        }

        fun reportSummary(text: String) {
            summary = text
        }

        /** state 是 started、succeeded 或 failed。detail 是成功时的摘要或失败的原因，可能为空。 */
        fun reportStep(name: String, state: String, detail: String?) {
            stateData.update { it.copy(steps = it.steps.onStepEvent(name, state, detail)) }
        }

        /** 体力计划的剩余次数、完成时间和已使用的兑换码。不回写的话，已经打掉的次数下一轮会被恢复。 */
        fun reportProgress(json: String) {
            val progress = parseProgress(json)
            if (progress == null) {
                appLog(LogLevel.WARNING, "任务进度无法解析，体力计划保持不变")
                return
            }
            stateData.update {
                it.copy(
                    config = it.config.withProgress(progress),
                    lastDailyDone = progress.lastDailyDone,
                    lastEchoDone = progress.lastEchoDone,
                    taskTimestamps = it.taskTimestamps + progress.timestamps,
                )
            }
            val saved = state.value
            val runningAccount = rotation?.current
            // 任务线程同步保存，确保已回报的进度在强杀后仍可读取。
            // 多账号轮转时进度按账号单独保存，不覆盖首页共享配置和其他账号的进度。
            val edit = prefs.edit()
                .putLong(KEY_DAILY_DONE, saved.lastDailyDone ?: 0)
                .putLong(KEY_ECHO_DONE, saved.lastEchoDone ?: 0)
                .putString(KEY_TASK_TIMESTAMPS, Json.encode(saved.taskTimestamps))
            if (runningAccount != null) {
                edit.putString(AccountStore.progressKey(runningAccount.id), saved.config.encode())
            } else {
                edit.putString(KEY_CONFIG, saved.config.encode())
            }
            val persisted = edit.commit()
            if (!persisted) {
                appLog(LogLevel.WARNING, context.getString(R.string.log_task_progress_write_failed))
            }
        }

        fun openDevice(): Int {
            observeStage(UsageStage.DEVICE_SERVICE)
            stateData.update { it.copy(service = ServiceState.STARTING) }
            resumedDevice?.let { carried ->
                // 游戏内切换账号：沿用上一轮保留的设备端会话，同一个服务、同一个虚拟屏，游戏进程没有关闭。
                device = carried.lease
                devicePort = carried.port
                appLog(LogLevel.INFO, "沿用设备端会话，游戏保持运行，不关闭游戏进程")
                return carried.port
            }
            try {
                val boot = SystemClock.elapsedRealtime()
                val opened = access.open(snapshot.privilege, token, ::isCancelled)
                device = opened
                devicePort = opened.port
                val elapsed = SystemClock.elapsedRealtime() - boot
                timings["device_service_seconds"] = elapsed
                appLog(LogLevel.INFO, "设备端服务启动耗时 ${elapsed} ms")
                return opened.port
            } catch (error: DeviceFailure) {
                deviceError = error.code
                val message = "启动设备端服务：${error.message}"
                noteFailure(message)
                appLog(LogLevel.ERROR, message)
                error.suppressed.forEach(cleanup::unconfirmed)
                throw error
            }
        }

        fun deviceDisconnected(detail: String) {
            if (disconnectReported) return
            disconnectReported = true
            appLog(LogLevel.DEBUG, "首次断连请求：$detail")
            val diagnosis = reportDeviceDiagnostic("首次断连", LogLevel.WARNING)
            firstDisconnect = diagnosis?.line
            // 断开时授权服务已经不在，是 Shizuku 自己停了，不是小助手和设备端之间的连接超时。
            if (snapshot.privilege == Privilege.SHIZUKU && shizukuGone(diagnosis?.permission)) shizukuLost = true
        }

        /** 主线程调用：Shizuku 的 Binder 断开了。收尾开始前收到才算任务中途停止，日志里记下这一刻。 */
        internal fun shizukuBinderDead() {
            if (snapshot.privilege != Privilege.SHIZUKU || cleaningStarted || binderDeathLogged) return
            binderDeathLogged = true
            shizukuLost = true
            appLog(LogLevel.WARNING, "Shizuku 服务停止了（Binder 已断开）")
        }

        private fun reportDeviceDiagnostic(reason: String, level: LogLevel): DeviceDiagnosis? =
            // 诊断失败不能覆盖原始断连或清理结果，尤其是 Shizuku Binder 已死亡时。
            runCatching {
                val diagnostic = device?.diagnostic(reason) ?: "设备服务 $reason，未取得进程租约"
                val state = runCatching { access.state(snapshot.privilege) }
                val permission = state.map { it.name }.getOrElse { "未知（${it.javaClass.simpleName}）" }
                val line = "${diagnostic.substringBefore('\n')}，授权状态=$permission"
                appLog(level, line)
                diagnostic.substringAfter('\n', "").takeIf { it.isNotEmpty() }?.let {
                    appLog(LogLevel.DEBUG, it)
                }
                DeviceDiagnosis(line, state.getOrNull())
            }.onFailure {
                appLog(LogLevel.DEBUG, "设备服务 $reason 诊断未完成：${it.javaClass.simpleName}: ${it.message}")
            }.getOrNull()

        fun audioRecoveryPending(pending: Boolean) {
            audioPending = pending
        }

        fun previewReady(port: Int) {
            previewData.value = GamePreviewSource(port, token)
        }

        fun displayReady(id: Int) {
            observeStage(UsageStage.GAME_START)
            val cancelledNow = isCancelled()
            val waitStart = if (!cancelledNow) {
                waitingForGameStartedAt ?: SystemClock.elapsedRealtime().also { waitingForGameStartedAt = it }
            } else waitingForGameStartedAt
            stateData.update {
                it.copy(
                    service = ServiceState.CONNECTED, displayId = id, game = GameState.STARTING,
                    phase = if (cancelledNow) it.phase else TaskPhase.WAITING_FOR_GAME,
                    waitingForGameSince = if (cancelledNow) it.waitingForGameSince else waitStart,
                )
            }
        }

        fun gameEvent(event: String, display: Int) {
            when (event) {
                "move_back_started" -> movingBack = true
                "move_back_succeeded", "move_back_failed", "move_back_retrying", "game_exited" -> movingBack = false
                "manual_action_required" -> manualLoginSeen = true
                "account_switch_start" -> failedDuringAccountSwitch = true
                "account_switch_done" -> failedDuringAccountSwitch = false
            }
            val location = display.takeIf { it >= 0 }
            stateData.update {
                when (event) {
                    "watchdog_started", "sdk_window_shown" -> if (location != null) it.withGameDisplay(location) else it
                    "task_display_changed" -> it.withGameDisplay(location)
                    // 切号阶段从 start 起保持高亮到 gameReady，避免 done 到 gameReady 之间进度条回退。
                    "account_switch_start" -> it.copy(switchingAccount = true)
                    "keep_awake_unavailable" -> it.copy(keepAwakeUnavailable = true)
                    "mute_unavailable" -> it.copy(muteUnavailable = true)
                    "login_network_retrying" -> it.copy(loginNetworkRetrying = true)
                    "move_back_retrying" -> it.copy(game = GameState.RETRYING_MOVE)
                    "move_back_failed" -> it.copy(game = GameState.MOVE_FAILED)
                    "move_back_succeeded" -> it.copy(
                        game = if (it.phase == TaskPhase.RUNNING) GameState.READY else GameState.STARTING,
                        gameDisplayId = it.displayId
                    )
                    "manual_action_required", "manual_login", "manual_exit_dialog" -> it.copy(
                        game = it.game.withManualAction(event), gameDisplayId = location ?: it.gameDisplayId,
                    )
                    "game_exited" -> it.copy(game = GameState.OFF, gameDisplayId = null)
                    else -> it
                }
            }
        }

        private fun TaskState.withGameDisplay(location: Int?) = copy(
            gameDisplayId = location,
            game = when {
                game.needsAction -> game
                location == null -> GameState.OFF
                location == Display.DEFAULT_DISPLAY && displayId != null && location != displayId -> GameState.FLASHING
                location != displayId || movingBack -> GameState.RETURNING
                phase == TaskPhase.RUNNING -> GameState.READY
                else -> GameState.STARTING
            },
        )

        /** stage 是 lobby、queue 或 game。progress 是排队进度原文，只在排队时有，可能为空。 */
        fun cloudState(stage: String, progress: String?) {
            val value = CloudStage.entries.firstOrNull { it.name.equals(stage, ignoreCase = true) } ?: return
            val wasQueued = inCloudQueue
            inCloudQueue = value == CloudStage.QUEUE
            val restarted = if (wasQueued && value == CloudStage.GAME) {
                // 排完队才真正开始等待进入游戏，重置计时避免把排队时长算作启动卡死。
                SystemClock.elapsedRealtime().also { waitingForGameStartedAt = it }
            } else null
            stateData.update {
                it.copy(
                    cloudStage = value,
                    cloudProgress = if (value == CloudStage.QUEUE) progress ?: it.cloudProgress else null,
                    waitingForGameSince = restarted ?: it.waitingForGameSince,
                )
            }
        }

        /** 启动期连续点按标题界面仍无响应时由 Python 通知，供首页提前显示排查提示。 */
        fun startupInputUnresponsive() {
            startupInputUnresponsive = true
            stateData.update {
                if (it.phase == TaskPhase.WAITING_FOR_GAME) it.copy(startupInputUnresponsive = true) else it
            }
        }

        /** 启动期检测到标题文字可见但 1:1 模板持续失配（画面缩放或模糊）时由 Python 通知。 */
        fun startupDisplayDegraded(detailsJson: String?) {
            startupDisplayDegraded = true
            val details = detailsJson?.takeIf { it.isNotBlank() }
            if (details != null) displayScaleDetails = details
            stateData.update {
                if (it.phase == TaskPhase.WAITING_FOR_GAME) {
                    it.copy(
                        startupDisplayDegraded = true,
                        displayScaleDetails = details ?: it.displayScaleDetails,
                    )
                } else it
            }
        }

        /** 游戏退出或回迁熔断时由 Python 传入只读归因摘要，供首页展示针对性排查建议。 */
        fun gameExitDetails(detailsJson: String?) {
            val details = detailsJson?.takeIf { it.isNotBlank() } ?: return
            gameExitDetails = details
        }

        fun gameReady(elapsedMs: Long) {
            gameReadyReached = true
            inCloudQueue = false
            if (runMode == RunMode.WEBVIEW_CLOUD) {
                webHost.recordConnectOutcome("ok")
                webHost.recordLaunchOutcome("ok", null)
            }
            timings["game_ready_seconds"] = elapsedMs
            observeStage(UsageStage.TASK)
            phaseBeforePause = TaskPhase.RUNNING
            stateData.update {
                it.copy(
                    game = GameState.READY, gameDisplayId = it.displayId, switchingAccount = false,
                    phase = if (isCancelled() || it.phase == TaskPhase.PAUSED) it.phase else TaskPhase.RUNNING,
                    waitingForGameSince = null,
                    startupInputUnresponsive = false, loginNetworkRetrying = false,
                    startupDisplayDegraded = false,
                )
            }
        }

        fun panelChanged(off: Boolean) {
            stateData.update { it.copy(panelOff = off, panelStateReported = true) }
        }

        fun cleaning() {
            cleaningStarted = true
            // 保留任务产生错误时的阶段，并为清理期间的进程中断记录实际阶段。
            if (state.value.service != ServiceState.CLEANING) usage.taskStage(usageRun, UsageStage.CLEANUP, timings)
            previewData.value = null
            stateData.update {
                it.copy(
                    service = ServiceState.CLEANING, phase = TaskPhase.CLEANING, pauseReason = PauseReason.NONE,
                    waitingForGameSince = null, startupInputUnresponsive = false, startupDisplayDegraded = false,
                    loginNetworkRetrying = false,
                )
            }
        }
    }

    private fun loadCatalog(): Catalog {
        val files = HashMap<String, JSONObject>()
        ZipInputStream(context.assets.open("project.zip").buffered()).use { zip ->
            while (files.size < 2) {
                val entry = zip.nextEntry ?: break
                if (entry.name == INSTANCE_NAMES || entry.name == CHARACTER_NAMES) {
                    files[entry.name] = JSONObject(zip.readBytes().decodeToString())
                }
            }
        }
        val instances = files.getValue(INSTANCE_NAMES)
        val characters = files.getValue(CHARACTER_NAMES)
        return Catalog(
            InstanceType.entries.associateWith { type ->
                val names = instances.getJSONObject(type.typeName)
                names.keys().asSequence().filter { it != "无" }.map { CatalogItem(it, it, names.getString(it)) }.toList()
            },
            characters.keys().asSequence().map { CatalogItem(it, characters.getString(it)) }.toList(),
        )
    }

    private fun prepareRuntime(): File {
        val workspace = File(context.filesDir, "project").apply { mkdirs() }
        if (!Python.isStarted()) {
            // 配置和日志在同一私有目录，升级时只刷新 APK 提供的目录。
            for (directory in listOf("assets", "module", "tasks", "tools", "utils")) {
                check(File(workspace, directory).deleteRecursively())
            }
            ZipInputStream(context.assets.open("project.zip").buffered()).use { zip ->
                while (true) {
                    val entry = zip.nextEntry ?: break
                    val target = File(workspace, entry.name).canonicalFile
                    check(target.toPath().startsWith(workspace.canonicalFile.toPath()))
                    if (entry.isDirectory) {
                        target.mkdirs()
                    } else {
                        target.parentFile?.mkdirs()
                        target.outputStream().use { zip.copyTo(it) }
                    }
                }
            }
            Python.start(AndroidPlatform(context))
        }
        return workspace
    }

    companion object {
        // 更早的版本用过 task 和 tasks，这里换一个没用过的名字。
        private const val KEY_TASK = "selected-task"
        private const val KEY_CONFIG = "task-config"
        private const val KEY_ROOT_VERIFIED = "root-probe-verified"
        private const val KEY_DAILY_DONE = "last-daily-done"
        private const val KEY_ECHO_DONE = "last-echo-done"
        private const val KEY_TASK_TIMESTAMPS = "task-timestamps"
        private const val KEY_SPECIALS = "special-tasks"
        private const val KEY_HONOR_SMART_RESOLUTION_CONFIRMED = "honor-smart-resolution-confirmed"
        private const val KEY_OPLUS_PERMISSION_MONITORING_CONFIRMED = "oplus-permission-monitoring-confirmed"
        private const val LOG_LINES = 200
        private const val FAILURE_LIMIT = 1000
        private const val INSTANCE_NAMES = "assets/config/instance_names.json"
        private const val CHARACTER_NAMES = "assets/config/character_names.json"
        const val PAUSE_AUTO_STOP_MS = 180_000L
        private const val LOGIN_POLL_INTERVAL_MS = 1_000L
        @Volatile private var instance: TaskController? = null

        fun get(context: Context): TaskController = instance ?: synchronized(this) {
            instance ?: TaskController(context.applicationContext).also { instance = it }
        }

        internal fun decodeTimestamps(text: String?): Map<String, Long> {
            val root = text?.let { runCatching { Json.decode(it) }.getOrNull() } as? Map<*, *> ?: return emptyMap()
            return buildMap {
                for ((key, value) in root) {
                    val name = key as? String ?: continue
                    val millis = (value as? Number)?.toLong()?.takeIf { it > 0 } ?: continue
                    if (name in PROGRESS_TIMESTAMP_KEYS) put(name, millis)
                }
            }
        }
    }
}
