package top.m7a

import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.update
import java.io.File
import java.util.UUID

/** 组装反馈时仍须是用户点选的那轮。旧版本只有日志，没有记录，仍可本地导出。 */
internal fun RunRecord?.forFeedback(expectedId: String?): RunRecord? {
    check(this?.id == expectedId && (this == null || feedbackFiles == FeedbackFiles.READY))
    return this
}

/** 如果上次在换轮时退出，日志文件可能还属于上一轮。 */
internal fun RunRecord?.restoredLogs(readLogs: () -> List<LogEntry>): List<LogEntry> {
    if (this == null || feedbackFiles == FeedbackFiles.READY) return readLogs()
    return listOfNotNull(failure?.let { logEntry(startedAt, LogLevel.ERROR, LogCategory.APP, it) })
}

/** 启动失败时先发布本轮错误。读取机型、清理旧附件和写文件都留在后台。 */
internal class FailedStart(
    snapshot: TaskState,
    code: String,
    message: String,
    version: String,
    webView: WebViewDiagnostics? = null,
) {
    private val now = System.currentTimeMillis()
    private val error = logEntry(now, LogLevel.ERROR, LogCategory.APP, message)
    private val isWebCloud = snapshot.config.runMode == RunMode.WEBVIEW_CLOUD
    val record = RunRecord(
        id = UUID.randomUUID().toString(),
        task = snapshot.task,
        privilege = snapshot.privilege,
        client = if (isWebCloud) GameClient.CLOUD else snapshot.config.gameClient,
        startedAt = now,
        version = version,
        environment = "",
        finishedAt = now,
        result = code,
        failure = message,
        feedbackFiles = FeedbackFiles.PREPARING,
        runMode = snapshot.config.runMode,
        webViewProvider = if (isWebCloud) (webView?.provider ?: snapshot.webViewProvider) else null,
        webViewVersion = if (isWebCloud) (webView?.version ?: snapshot.webViewVersion) else null,
        bridgeVersion = if (isWebCloud) webView?.bridgeVersion else null,
        webViewCheckResult = if (isWebCloud) (webView?.checkResult ?: snapshot.webViewCheck.name.lowercase()) else null,
        webViewFirstConnectResult = if (isWebCloud) webView?.firstConnectResult else null,
        webViewLastLaunchResult = if (isWebCloud) (webView?.lastLaunchResult ?: code) else null,
        webViewLastLaunchErrorCode = if (isWebCloud) (webView?.lastLaunchErrorCode ?: code) else null,
    )

    fun publish(
        state: MutableStateFlow<TaskState>, records: MutableStateFlow<RunRecord?>, logs: MutableStateFlow<List<LogEntry>>,
    ) {
        records.value = record
        logs.value = listOf(error)
        state.update {
            it.copy(
                phase = TaskPhase.FAILED, errorCode = record.result, summary = null, steps = emptyList(),
                cleanupUnconfirmed = false, resultTask = record.task,
                waitingForGameSince = null, startupInputUnresponsive = false, startupDisplayDegraded = false,
                honorSmartResolutionPrompt = false, oplusPermissionMonitoringPrompt = false,
                displayScalePrompt = false, displayScaleDetails = null, gameExitDetails = null,
                shizukuStopped = false,
            )
        }
    }

    private val diagnosticLine: LogEntry? = if (isWebCloud && webView != null) {
        val release = runCatching { android.os.Build.VERSION.RELEASE }.getOrNull().orEmpty().ifBlank { "unknown" }
        val sdk = runCatching { android.os.Build.VERSION.SDK_INT }.getOrDefault(0)
        logEntry(now, LogLevel.INFO, LogCategory.APP, webView.toLogSummary(release, sdk))
    } else null

    private fun entries(environment: String) = listOfNotNull(
        logEntry(now, LogLevel.INFO, LogCategory.APP, environment),
        diagnosticLine,
        error,
    )

    /** 与正常任务共用日志目录。任何一步失败都不能把上一轮的文件交给本轮。 */
    fun writeFiles(
        environment: String, log: File, diagnostics: RunDiagnostics, frames: File, save: (RunRecord) -> Unit,
    ): RunRecord {
        save(record)
        log.writeText(entries(environment).joinToString("") { it.toLogText() })
        diagnostics.clear()
        check(frames.deleteRecursively()) { "Cannot clear previous run frames" }
        return record.copy(environment = environment, feedbackFiles = FeedbackFiles.READY).also(save)
    }

    /** 和 publish 一样在主线程调用。较早失败的写盘回调可能晚于下一次点击。 */
    fun finish(records: MutableStateFlow<RunRecord?>, logs: MutableStateFlow<List<LogEntry>>, saved: RunRecord?) {
        if (records.value?.id != record.id) return
        if (saved != null) logs.value = entries(saved.environment)
        records.value = saved ?: record.copy(feedbackFiles = FeedbackFiles.UNAVAILABLE)
    }
}
