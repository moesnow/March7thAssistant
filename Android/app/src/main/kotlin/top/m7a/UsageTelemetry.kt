package top.m7a

import android.content.Context
import android.content.SharedPreferences
import android.os.Build
import android.os.SystemClock
import android.util.Log
import java.net.URI
import java.time.Instant
import java.time.ZoneOffset
import java.util.UUID
import java.util.concurrent.Executors
import java.util.concurrent.ScheduledFuture
import java.util.concurrent.TimeUnit
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import javax.net.ssl.HttpsURLConnection

internal enum class UsageStage { PREFLIGHT, PREPARING, OCR, DEVICE_SERVICE, GAME_START, TASK, CLEANUP }

internal enum class UsageOutcome { SUCCESS, PARTIAL, FAILED, STOPPED, INTERRUPTED }

private const val TELEMETRY_URL = "https://api.m7a.top/telemetry"
private const val FLUSH_DELAY = 30L
private const val MAX_QUEUE = 200
private const val BATCH_SIZE = 50
private const val MAX_EVENT_AGE_SECONDS = 55 * 60L

/** 单独统计的错误码，其余记成 other。首页有专门错误卡的都要在这里，服务端 policy.py 的 ANDROID_ERROR_CODES 同步。 */
internal val reportedErrors = setOf(
    "permission_unavailable", "game_not_installed", "keyguard_locked", "foreground_start",
    "service_busy", "service_start", "shizuku_unsupported", "root_unavailable", "protocol_mismatch", "service_version",
    "shell_context_init_failed", "display_failed", "display_exists", "no_display", "launch_failed", "game_start_timeout", "game_exited",
    "manual_action_required", "move_back_failed", "device_asleep", "inject_denied", "inject_failed", "touch_unresponsive",
    "display_scale_abnormal",
    "disconnected", "timeout", "invalid_response", "frame_clock_unavailable", "frame_timeout", "virtual_display_black", "game_not_on_display",
    "template_missing", "apk_corrupted", "task_failed", "runtime_error", "cleanup_pending", "interrupted",
    "game_client_other", "cloud_time_exhausted", "cloud_paid_time_disabled", "cloud_time_unreadable", "cloud_queue_timeout",
    "cloud_app_start_timeout", "cloud_app_input_unconfirmed", "cloud_mobile_data_disabled", "cloud_floating_ball",
    "game_stuck_off_display", "login_network_error", "app_clone_picker", "app_background_frozen", "game_updating",
    "shizuku_stopped", "shizuku_prompt_missing",
    "webview_version_low", "webview_unsupported", "webview_not_logged_in",
    "webview_page_not_ready", "webview_no_frame", "webview_frame_failed",
    "webview_input_unresponsive", "webview_disconnected", "webview_compatible_mode_required", "webview_render_failed",
    "webview_render_gone",
    "webview_bridge_mismatch", "webview_pause_timeout",
    "account_verification", "account_record_missing", "account_no_login_record", "account_record_ambiguous",
    "account_login_expired", "account_mismatch", "account_server_mismatch", "account_unsupported",
    "account_switch_failed", "account_switch_timeout", "account_page_unknown",
)
private val reportedTimings = setOf("ocr_init_seconds", "device_service_seconds", "game_ready_seconds")

private fun randomId(): String = UUID.randomUUID().toString().replace("-", "")

/** 服务端 sanitize_version 收的格式：32 位以内的字母、数字和 ._+-。 */
private val usageVersion = Regex("^[0-9A-Za-z][0-9A-Za-z._+-]{0,31}$")
private val usageWebViewProvider = Regex("^[A-Za-z0-9._-]{1,64}$")
private val usageWebViewCheckResults = WebViewCheckStatus.entries.map { it.name.lowercase() }.toSet()

/** 网页云游戏匿名诊断字段，和服务端 policy.py 白名单一致；不合格式或空值不发，绝不含账号信息。 */
internal fun webviewTelemetryFields(webView: WebViewDiagnostics?): Map<String, Any?> {
    if (webView == null) return emptyMap()
    return buildMap {
        webView.provider?.trim()?.takeIf(usageWebViewProvider::matches)?.let { put("webview_provider", it) }
        webView.version?.trim()?.takeIf(usageVersion::matches)?.let { put("webview_version", it) }
        webView.bridgeVersion?.trim()?.takeIf(usageVersion::matches)?.let { put("bridge_version", it) }
        webView.checkResult?.trim()?.lowercase()?.takeIf { it in usageWebViewCheckResults }
            ?.let { put("webview_check_result", it) }
        webView.firstConnectResult?.trim()?.lowercase()?.takeIf { it in WEBVIEW_FIRST_CONNECT_CODES }
            ?.let { put("webview_first_connect_result", it) }
    }
}

/** 网页云游戏预检失败事件字段（版本过低或接口不支持），留作评估备用内核的匿名统计依据。 */
internal fun webViewCheckErrorFields(code: String, webView: WebViewDiagnostics?): Map<String, Any?> = buildMap {
    put("privilege", "none")
    put("game_runtime", "webview_cloud")
    put("game_client", GameClient.CLOUD.id)
    put("stage", "preflight")
    put("error_type", code.takeIf { it in reportedErrors } ?: "other")
    putAll(webviewTelemetryFields(webView))
}

/** 「授权窗口没弹出」这条错误的字段，和服务端 policy.py 里安卓 error 事件的白名单一致；版本不合格式就不报。 */
internal fun shizukuPromptFields(manager: String, managerVersion: String?, result: String): Map<String, Any?> = buildMap {
    put("privilege", "shizuku")
    put("stage", "preflight")
    put("error_type", "shizuku_prompt_missing")
    put("shizuku_manager", manager)
    managerVersion?.trim()?.takeIf(usageVersion::matches)?.let { put("shizuku_version", it) }
    put("prompt_result", result)
}

/** 与桌面端一致，服务端用 events、batch_id 的紧凑 UTF-8 JSON 验签。 */
internal fun signedUsageBatch(events: List<Map<String, Any?>>, batchId: String, secret: String): ByteArray {
    val payload = linkedMapOf<String, Any?>("events" to events, "batch_id" to batchId)
    val mac = Mac.getInstance("HmacSHA256")
    mac.init(SecretKeySpec(secret.encodeToByteArray(), "HmacSHA256"))
    val signature = mac.doFinal(Json.encode(payload).encodeToByteArray()).joinToString("") { "%02x".format(it) }
    return Json.encode(payload + ("signature" to signature)).encodeToByteArray()
}

/** 仅保留安装随机标识、固定字段和少量待发事件。任务线程不执行网络请求。 */
internal class UsageTelemetry private constructor(context: Context) {
    private val prefs = context.getSharedPreferences("anonymous-usage", Context.MODE_PRIVATE)
    private val lock = Any()
    private val worker = Executors.newSingleThreadScheduledExecutor()
    private var scheduled: ScheduledFuture<*>? = null
    private var connection: HttpsURLConnection? = null
    private var generation = 0
    private var retrySeconds = FLUSH_DELAY
    private var registered = false

    val enabled: Boolean get() = prefs.getBoolean("enabled", true)

    class Run internal constructor(val id: String, val startedMs: Long, val properties: Map<String, Any?>)

    private val environment = mapOf(
        "client_platform" to "android",
        "os_version" to "Android ${Build.VERSION.RELEASE}".take(32),
        "android_sdk" to Build.VERSION.SDK_INT,
        "manufacturer" to Build.MANUFACTURER.trim().take(40),
        "device_model" to Build.MODEL.trim().take(64),
        "cpu_arch" to Build.SUPPORTED_ABIS.firstOrNull().orEmpty().take(16),
    ).filterValues { it != "" }

    /** 安装标识和签名密钥。一键上报也用它签名，所以关了使用统计也照样生成。 */
    fun identity(): Pair<String, String> {
        synchronized(lock) {
            val id = prefs.getString("install-id", null)
            val secret = prefs.getString("secret", null)
            if (id != null && secret != null) return id to secret
            val created = randomId() to randomId() + randomId()
            check(prefs.edit().putString("install-id", created.first).putString("secret", created.second).commit())
            return created
        }
    }

    fun setEnabled(value: Boolean) {
        synchronized(lock) {
            if (enabled == value) return
            generation++
            val edit = prefs.edit().putBoolean("enabled", value)
            if (!value) {
                scheduled?.cancel(false)
                scheduled = null
                runCatching { connection?.disconnect() }
                connection = null
                retrySeconds = FLUSH_DELAY
                edit.remove("queue").remove("active-run").remove("batch")
            }
            edit.apply()
        }
        if (value) appOpened()
    }

    fun appOpened(webView: WebViewDiagnostics? = null) {
        if (!collecting()) return
        val extra = webviewTelemetryFields(webView)
        worker.execute {
            record {
                val day = Instant.now().atOffset(ZoneOffset.ofHours(8)).toLocalDate().toString()
                if (prefs.getString("active-day", null) == day) {
                    schedule()
                    return@record
                }
                enqueue(listOf(event("app_startup", extra)), prefs.edit().putString("active-day", day))
            }
        }
    }

    fun startTask(
        task: TaskId,
        privilege: Privilege,
        panelOff: Boolean,
        gameClient: GameClient,
        runMode: RunMode = RunMode.ADB,
        webView: WebViewDiagnostics? = null,
    ): Run? = record {
        val id = randomId()
        val isWebCloud = runMode == RunMode.WEBVIEW_CLOUD
        val base = buildMap<String, Any?> {
            putAll(environment)
            put("run_id", id)
            put("task_id", task.name.lowercase())
            put("privilege", if (isWebCloud) "none" else privilege.name.lowercase())
            put("panel_off", panelOff)
            put("game_runtime", if (isWebCloud) "webview_cloud" else "adb_game")
            put("game_client", if (isWebCloud) GameClient.CLOUD.id else gameClient.id)
            if (isWebCloud) putAll(webviewTelemetryFields(webView))
        }
        val run = Run(id, SystemClock.elapsedRealtime(), base)
        val active = activePayload(run, UsageStage.PREPARING, emptyMap())
        enqueue(listOf(event("task_start", base)), prefs.edit().putString("active-run", active))
        run
    }

    fun taskStage(run: Run?, stage: UsageStage, timings: Map<String, Long>) {
        if (run == null) return
        record {
            if (activeRun()?.get("run_id") == run.id) {
                check(prefs.edit().putString("active-run", activePayload(run, stage, timings)).commit())
            }
        }
    }

    fun finishTask(
        run: Run?,
        outcome: UsageOutcome,
        stage: UsageStage,
        reason: String,
        step: StepId?,
        timings: Map<String, Long>,
        extraProperties: Map<String, Any?> = emptyMap(),
    ) {
        if (run == null) return
        record {
            if (activeRun()?.get("run_id") != run.id) return@record
            val elapsed = SystemClock.elapsedRealtime() - run.startedMs
            complete(
                run.properties + extraProperties, outcome,
                stage.name.lowercase(), reason, step,
                seconds(timings + ("duration_seconds" to elapsed)),
            )
        }
    }

    fun preflightError(
        task: TaskId,
        privilege: Privilege,
        code: String,
        runMode: RunMode = RunMode.ADB,
        webView: WebViewDiagnostics? = null,
    ) {
        record {
            val isWebCloud = runMode == RunMode.WEBVIEW_CLOUD
            val fields = buildMap<String, Any?> {
                put("task_id", task.name.lowercase())
                put("privilege", if (isWebCloud) "none" else privilege.name.lowercase())
                if (isWebCloud) {
                    put("game_runtime", "webview_cloud")
                    put("game_client", GameClient.CLOUD.id)
                    putAll(webviewTelemetryFields(webView))
                }
            }
            enqueue(listOf(event("error", fields + errorFields("preflight", code, null))))
        }
    }

    /** 网页云游戏预检失败（版本过低或缺少必要能力），与授权提示缺失沿用同一匿名错误上报链路。 */
    fun webViewCheckError(code: String, webView: WebViewDiagnostics?) {
        if (!collecting()) return
        val fields = webViewCheckErrorFields(code, webView)
        worker.execute {
            record { enqueue(listOf(event("error", fields))) }
        }
    }

    /** 权限引导里点「授权」后授权窗口没弹出来，字段见 [shizukuPromptFields]。 */
    fun shizukuPromptMissing(manager: String, managerVersion: String?, result: String) {
        if (!collecting()) return
        worker.execute {
            record { enqueue(listOf(event("error", shizukuPromptFields(manager, managerVersion, result)))) }
        }
    }

    /** 已经落盘的任务开始事件在同一进程里只有一个终态。重开进程时补齐明确中断的一轮。 */
    fun recoverInterrupted() {
        record {
            val active = activeRun() ?: return@record
            val timings = (active["timings"] as? Map<*, *>).orEmpty()
            complete(
                active - setOf("stage", "version", "timings"), UsageOutcome.INTERRUPTED,
                active["stage"] as? String ?: "preparing", "interrupted", null,
                seconds(reportedTimings.mapNotNull { name -> (timings[name] as? Long)?.let { name to it } }.toMap()),
                active["version"] as? String ?: BuildConfig.VERSION_NAME,
            )
        }
    }

    private fun complete(
        properties: Map<String, Any?>,
        outcome: UsageOutcome,
        stage: String,
        reason: String,
        step: StepId?,
        timings: Map<String, Double>,
        version: String = BuildConfig.VERSION_NAME,
    ) {
        val success = outcome == UsageOutcome.SUCCESS
        val events = mutableListOf(event("task_complete", properties + timings + mapOf(
            "outcome" to outcome.name.lowercase(), "success" to success,
        ), version))
        if (!success && outcome != UsageOutcome.STOPPED) {
            events += event("error", properties + errorFields(stage, reason, step), version)
        }
        enqueue(events, prefs.edit().remove("active-run"))
    }

    private fun errorFields(stage: String, code: String, step: StepId?) = buildMap {
        put("stage", stage)
        put("error_type", code.takeIf { it in reportedErrors } ?: "other")
        if (step != null) put("step_id", step.name.lowercase())
    }

    private fun collecting() = enabled && !BuildConfig.DEBUG

    private fun seconds(timings: Map<String, Long>) = timings.mapValues { Math.round(it.value / 100.0) / 10.0 }

    private fun activePayload(run: Run, stage: UsageStage, timings: Map<String, Long>) = Json.encode(
        run.properties + mapOf("stage" to stage.name.lowercase(), "version" to BuildConfig.VERSION_NAME, "timings" to timings),
    )

    private inline fun <T> record(action: () -> T): T? = runCatching {
        synchronized(lock) { if (collecting()) action() else null }
    }.onFailure {
        Log.w("M7AUsage", "Cannot store anonymous usage statistics")
    }.getOrNull()

    @Suppress("UNCHECKED_CAST")
    private fun activeRun() = prefs.getString("active-run", null)?.let { Json.decode(it) as? Map<String, Any?> }

    @Suppress("UNCHECKED_CAST")
    private fun readQueue(): List<Map<String, Any?>> {
        val saved = prefs.getString("queue", null) ?: return emptyList()
        val events = runCatching { Json.decode(saved) as? List<Map<String, Any?>> }.getOrNull().orEmpty()
        val cutoff = Instant.now().minusSeconds(MAX_EVENT_AGE_SECONDS)
        return events.filter { event ->
            runCatching { Instant.parse(event["timestamp"] as String) >= cutoff }.getOrDefault(false)
        }
    }

    private fun event(
        name: String, properties: Map<String, Any?> = emptyMap(), version: String = BuildConfig.VERSION_NAME,
    ): Map<String, Any?> {
        return mapOf(
            "event" to name, "uuid" to identity().first, "event_id" to randomId(),
            "timestamp" to Instant.now().toString(), "version" to version,
            "properties" to environment + properties,
        )
    }

    private fun enqueue(events: List<Map<String, Any?>>, edit: SharedPreferences.Editor = prefs.edit()) {
        val updated = (readQueue() + events).takeLast(MAX_QUEUE)
        check(edit.putString("queue", Json.encode(updated)).commit())
        schedule()
    }

    private fun schedule(delay: Long = FLUSH_DELAY) {
        if (scheduled != null) return
        val expected = generation
        scheduled = worker.schedule({ flush(expected) }, delay, TimeUnit.SECONDS)
    }

    private fun flush(expectedGeneration: Int) {
        val batch = record {
            if (generation != expectedGeneration) return@record null
            val events = readQueue()
            if (events.isEmpty()) {
                prefs.edit().remove("queue").remove("batch").apply()
                return@record null
            }
            val id = checkNotNull(prefs.getString("install-id", null))
            val secret = checkNotNull(prefs.getString("secret", null))
            val queuedBatch = prefs.getString("batch", null)?.let {
                runCatching { Json.decode(it) as? Map<*, *> }.getOrNull()
            }
            val previousId = queuedBatch?.get("id") as? String
            @Suppress("UNCHECKED_CAST")
            val previousEvents = queuedBatch?.get("events") as? List<Map<String, Any?>>
            if (!previousId.isNullOrEmpty() && !previousEvents.isNullOrEmpty()) {
                Batch(generation, id, secret, previousId, previousEvents, registered)
            } else {
                val batchId = randomId()
                val batchEvents = events.take(BATCH_SIZE)
                check(prefs.edit().putString("batch", Json.encode(mapOf("id" to batchId, "events" to batchEvents))).commit())
                Batch(generation, id, secret, batchId, batchEvents, registered)
            }
        } ?: run {
            synchronized(lock) {
                if (generation == expectedGeneration) {
                    scheduled = null
                    if (collecting() && readQueue().isNotEmpty()) schedule()
                }
            }
            return
        }
        val status = runCatching {
            if (!batch.registered) {
                val registration = Json.encode(mapOf(
                    "uuid" to batch.id, "secret" to batch.secret, "client_platform" to "android",
                )).encodeToByteArray()
                val response = post("/register", registration, batch.generation)
                if (response != 200 && response != 201) return@runCatching response
                synchronized(lock) { if (generation == batch.generation) registered = true }
            }
            post("", signedUsageBatch(batch.events, batch.batchId, batch.secret), batch.generation)
        }.getOrDefault(0)
        synchronized(lock) {
            if (!collecting() || generation != batch.generation) return
            scheduled = null
            val permanent = status in 400..499 && status != 408 && status != 429
            if (status == 204 || permanent) {
                val sent = batch.events.mapTo(hashSetOf()) { it["event_id"] }
                prefs.edit().remove("batch").putString("queue", Json.encode(readQueue().filterNot { it["event_id"] in sent })).apply()
                retrySeconds = FLUSH_DELAY
            } else {
                retrySeconds = (retrySeconds * 2).coerceAtMost(300L)
            }
            if (readQueue().isNotEmpty()) schedule(retrySeconds)
        }
    }

    private data class Batch(
        val generation: Int, val id: String, val secret: String, val batchId: String,
        val events: List<Map<String, Any?>>, val registered: Boolean,
    )

    private fun post(path: String, body: ByteArray, expectedGeneration: Int): Int {
        val request = (URI.create(TELEMETRY_URL + path).toURL().openConnection() as HttpsURLConnection).apply {
            requestMethod = "POST"
            doOutput = true
            instanceFollowRedirects = false
            connectTimeout = 5000
            readTimeout = 5000
            setRequestProperty("Content-Type", "application/json")
            setFixedLengthStreamingMode(body.size)
        }
        try {
            synchronized(lock) {
                if (!collecting() || generation != expectedGeneration) return 0
                connection = request
            }
            request.outputStream.use {
                if (synchronized(lock) { !collecting() || generation != expectedGeneration }) return 0
                it.write(body)
            }
            return request.responseCode
        } finally {
            synchronized(lock) { if (connection === request) connection = null }
            request.disconnect()
        }
    }

    companion object {
        @Volatile private var instance: UsageTelemetry? = null

        fun get(context: Context): UsageTelemetry = instance ?: synchronized(this) {
            instance ?: UsageTelemetry(context.applicationContext).also { instance = it }
        }
    }
}
