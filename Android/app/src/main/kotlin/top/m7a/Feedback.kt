package top.m7a

import android.app.ActivityManager
import android.app.NotificationManager
import android.content.Context
import android.hardware.display.DisplayManager
import android.os.Build
import android.os.PowerManager
import android.os.StatFs
import android.provider.Settings
import android.view.Display
import androidx.core.content.FileProvider
import rikka.shizuku.Shizuku
import java.io.File
import java.io.OutputStream
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale
import java.util.TimeZone
import java.util.concurrent.TimeUnit
import java.util.zip.ZipEntry
import java.util.zip.ZipOutputStream

/*
 * 反馈文件：本轮日志、出错画面和手机信息打成一个 zip，由用户自己保存或分享出去。
 * 出错画面在 Python 端遮过 UID 才落盘，日志在这里按 utils/privacy.py 的同一套规则再查一遍。
 */

private val labeledId = Regex("(?i)(?<![a-z_])(UID|AID|通行证\\s*ID)\\s*[:：]?\\s*[0-9]{5,}")
private val phoneNumber = Regex("(?<![0-9])1[3-9][0-9]{9}(?![0-9])")
private val bareUid = Regex("(?<![0-9.])[0-9]{9}(?![0-9.])")

/** 分享反馈文件用的 FileProvider，只开放缓存里的 feedback 目录。 */
class FeedbackFileProvider : FileProvider()

/** 把 UID、通行证 ID 和手机号换成星号。 */
internal fun scrubPrivateText(text: String): String = text
    .replace(labeledId) { "${it.groupValues[1]}:***" }
    .replace(phoneNumber, "*".repeat(11))
    .replace(bareUid, "*".repeat(9))

/** 启动失败时的本地文件状态，不写入反馈文件或上报数据。 */
internal enum class FeedbackFiles { PREPARING, READY, UNAVAILABLE }

internal fun RunMode.wireName(): String = when (this) {
    RunMode.ADB -> "adb"
    RunMode.WEBVIEW_CLOUD -> "webview_cloud"
}

internal fun parseRunModeWire(value: String?): RunMode = when (value?.trim()?.lowercase()) {
    "webview_cloud" -> RunMode.WEBVIEW_CLOUD
    else -> RunMode.ADB
}

/** 一轮任务的概况：开始时写下，结束时补上结果。日志页顶部和反馈文件都读它。 */
internal data class RunRecord(
    val id: String,
    val task: TaskId,
    val privilege: Privilege,
    val client: GameClient,
    val startedAt: Long,
    val version: String,
    /** 一行手机和小助手信息，见 [environmentLine]。 */
    val environment: String,
    val finishedAt: Long? = null,
    /** success、stopped 或错误码；为空表示这一轮没有正常结束。 */
    val result: String? = null,
    val summary: String? = null,
    val steps: List<StepResult> = emptyList(),
    /** 收尾开始前最后一条错误，上报摘要优先用它，收尾时的清理异常不会把它顶掉。 */
    val failure: String? = null,
    /** 首次断连时的诊断一行：设备端进程状态和授权状态。 */
    val disconnect: String? = null,
    /** 收尾没能确认的原因，比如 Shizuku 已断开时的 DeadObjectException。 */
    val cleanup: String? = null,
    /** 这一轮是 Shizuku 服务中途停止导致的断开。 */
    val shizukuStopped: Boolean = false,
    /** 多账号轮转涉及的全部区服；顶层的 client 只代表最后一个账号，不能单独说明整轮范围。 */
    val rotationClients: List<String> = emptyList(),
    val feedbackFiles: FeedbackFiles = FeedbackFiles.READY,
    val runMode: RunMode = RunMode.ADB,
    val webViewProvider: String? = null,
    val webViewVersion: String? = null,
    val bridgeVersion: String? = null,
    val webViewCheckResult: String? = null,
    val webViewFirstConnectResult: String? = null,
    val webViewLastLaunchResult: String? = null,
    val webViewLastLaunchErrorCode: String? = null,
) {
    fun webViewDiagnostics(minVersion: Int = WebCloudHost.DEFAULT_MIN_WEBVIEW_VERSION): WebViewDiagnostics? {
        if (runMode != RunMode.WEBVIEW_CLOUD &&
            webViewProvider == null && webViewVersion == null && bridgeVersion == null &&
            webViewCheckResult == null && webViewFirstConnectResult == null &&
            webViewLastLaunchResult == null && webViewLastLaunchErrorCode == null
        ) {
            return null
        }
        return WebViewDiagnostics(
            provider = webViewProvider,
            version = webViewVersion,
            minVersion = minVersion,
            bridgeVersion = bridgeVersion,
            checkResult = webViewCheckResult,
            firstConnectResult = webViewFirstConnectResult,
            lastLaunchResult = webViewLastLaunchResult,
            lastLaunchErrorCode = webViewLastLaunchErrorCode,
        )
    }

    /** 反馈文件的 run.json 和上报的 meta.run 都是这份。 */
    fun toMap(): Map<String, Any?> = linkedMapOf<String, Any?>(
        "id" to id,
        "task" to task.name,
        "privilege" to if (runMode == RunMode.WEBVIEW_CLOUD) "NONE" else privilege.name,
        "client" to if (runMode == RunMode.WEBVIEW_CLOUD) GameClient.CLOUD.id else client.id,
        "run_mode" to runMode.wireName(),
        "started_at" to startedAt,
        "version" to version,
        "environment" to environment,
        "finished_at" to finishedAt,
        "result" to result,
        "summary" to summary,
        "steps" to steps.map { linkedMapOf("name" to it.name, "status" to it.status.name, "detail" to it.detail) },
        "failure" to failure,
        "disconnect" to disconnect,
        "cleanup" to cleanup,
        "shizuku_stopped" to shizukuStopped,
    ).apply {
        if (rotationClients.isNotEmpty()) put("rotation_clients", rotationClients)
        if (runMode == RunMode.WEBVIEW_CLOUD || webViewProvider != null) put("webview_provider", webViewProvider)
        if (runMode == RunMode.WEBVIEW_CLOUD || webViewVersion != null) put("webview_version", webViewVersion)
        if (runMode == RunMode.WEBVIEW_CLOUD || bridgeVersion != null) put("bridge_version", bridgeVersion)
        if (runMode == RunMode.WEBVIEW_CLOUD || webViewCheckResult != null) put("webview_check_result", webViewCheckResult)
        if (runMode == RunMode.WEBVIEW_CLOUD || webViewFirstConnectResult != null) put("webview_first_connect_result", webViewFirstConnectResult)
        if (runMode == RunMode.WEBVIEW_CLOUD || webViewLastLaunchResult != null) put("webview_last_launch_result", webViewLastLaunchResult)
        if (runMode == RunMode.WEBVIEW_CLOUD || webViewLastLaunchErrorCode != null) put("webview_last_launch_error_code", webViewLastLaunchErrorCode)
    }

    fun encode(): String = Json.encode(toMap())

    /** 更新共享日志前先落下本轮编号。中途退出后不能把旧附件交给新记录。 */
    fun encodeLocal(): String = if (feedbackFiles == FeedbackFiles.READY) encode()
        else Json.encode(toMap() + ("feedback_incomplete" to true))

    companion object {
        fun decode(text: String): RunRecord? = runCatching {
            val root = Json.decode(text) as Map<*, *>
            val mode = parseRunModeWire(root["run_mode"] as? String)
            val rawPriv = root["privilege"] as? String
            val privilege = Privilege.entries.firstOrNull { it.name == rawPriv }
                ?: if (mode == RunMode.WEBVIEW_CLOUD || rawPriv == "NONE") Privilege.SHIZUKU else return@runCatching null
            RunRecord(
                id = root["id"] as String,
                task = TaskId.valueOf(root["task"] as String),
                privilege = privilege,
                client = GameClient.entries.first { it.id == root["client"] },
                startedAt = root["started_at"] as Long,
                version = root["version"] as String,
                environment = root["environment"] as String,
                finishedAt = root["finished_at"] as Long?,
                result = root["result"] as String?,
                summary = root["summary"] as String?,
                steps = (root["steps"] as List<*>).map { item ->
                    val step = item as Map<*, *>
                    val name = step["name"] as String
                    StepResult(StepId.of(name), name, StepStatus.valueOf(step["status"] as String), step["detail"] as String?)
                },
                // 旧版本写的记录没有下面几项。
                rotationClients = (root["rotation_clients"] as? List<*>)?.mapNotNull { it as? String }.orEmpty(),
                failure = root["failure"] as? String,
                disconnect = root["disconnect"] as? String,
                cleanup = root["cleanup"] as? String,
                shizukuStopped = root["shizuku_stopped"] == true,
                feedbackFiles = if (root["feedback_incomplete"] == true) FeedbackFiles.UNAVAILABLE else FeedbackFiles.READY,
                runMode = mode,
                webViewProvider = root["webview_provider"] as? String,
                webViewVersion = root["webview_version"] as? String,
                bridgeVersion = root["bridge_version"] as? String,
                webViewCheckResult = root["webview_check_result"] as? String,
                webViewFirstConnectResult = root["webview_first_connect_result"] as? String,
                webViewLastLaunchResult = root["webview_last_launch_result"] as? String,
                webViewLastLaunchErrorCode = root["webview_last_launch_error_code"] as? String,
            )
        }.getOrNull()
    }
}

/** 一张出错画面。ocr 为 false 的只按固定位置遮挡过，没能用文字识别复查。 */
internal class FeedbackFrame(
    val file: File,
    val errorTime: Long?,
    val frameTime: Long?,
    val message: String,
    val ocr: Boolean,
    val cached: Boolean = false,
)

/** frames.json 里的一条，反馈文件和上报的 meta 都用它。 */
internal fun FeedbackFrame.indexEntry(): Map<String, Any?> = linkedMapOf(
    "file" to file.name, "error_time" to errorTime, "frame_time" to frameTime, "message" to message, "ocr" to ocr,
    "cached" to cached,
)

private val frameName = Regex("error-[0-9]{1,2}\\.png")

internal enum class FeedbackFrameStatus { NONE, AVAILABLE, PARTIAL, UNAVAILABLE }

internal data class FeedbackAttachments(val frames: List<FeedbackFrame> = emptyList(), val unavailable: Boolean = false) {
    val status: FeedbackFrameStatus get() = when {
        unavailable && frames.isEmpty() -> FeedbackFrameStatus.UNAVAILABLE
        unavailable -> FeedbackFrameStatus.PARTIAL
        frames.isEmpty() -> FeedbackFrameStatus.NONE
        else -> FeedbackFrameStatus.AVAILABLE
    }
}

/** 读 Python 写下的 frames.json，只认同一目录里存在的 error-N.png。 */
internal fun readFeedbackAttachments(directory: File): FeedbackAttachments = runCatching {
    val index = File(directory, "frames.json")
    if (!index.exists()) return FeedbackAttachments()
    val rows = Json.decode(index.readText()) as List<*>
    val frames = rows.mapNotNull { item ->
        val row = item as? Map<*, *> ?: return@mapNotNull null
        val name = row["file"] as? String
        val file = name?.takeIf(frameName::matches)?.let { File(directory, it) }
        if (file == null || !file.isFile) return@mapNotNull null
        FeedbackFrame(file, row["error_time"] as? Long, row["frame_time"] as? Long, row["message"] as? String ?: "",
            row["ocr"] == true, row["cached"] == true)
    }
    FeedbackAttachments(frames, unavailable = frames.size < rows.size)
}.getOrDefault(FeedbackAttachments(unavailable = true))

internal fun readFeedbackFrames(directory: File): List<FeedbackFrame> = readFeedbackAttachments(directory).frames

/** 反馈文件的设置副本：支援好友昵称与记忆开拓者名称换成星号。 */
internal fun TaskConfig.feedbackSettings(): String = copy(
    supports = supports.map { if (it.owner.isEmpty()) it else it.copy(owner = "***") },
    currencyWarsTrailblazerName = if (currencyWarsTrailblazerName.isEmpty()) "" else "***",
).encode()

private const val MB = 1024L * 1024
private val marketNameKeys = listOf(
    "ro.product.marketname", "ro.product.vendor.marketname", "ro.vendor.oplus.market.name",
    "ro.vivo.market.name", "ro.config.marketing_name", "ro.vendor.product.ztename",
)
// 各家系统的名称和版本，看出用户用的是哪家的系统、哪个版本。怎么读成一个名字见 IssueReport.kt 的 romLabel。
private val romKeys = setOf(
    "ro.build.display.id", "ro.build.version.incremental",
    // 小米、Redmi、POCO：澎湃 OS 和 MIUI
    "ro.mi.os.version.name", "ro.mi.os.version.incremental", "ro.miui.ui.version.name",
    // 华为：鸿蒙 2～4 也报 EMUI 的版本
    "ro.build.ohos.devicetype", "hw_sc.build.platform.version", "ro.huawei.build.display.id", "ro.build.version.emui",
    // 荣耀
    "ro.build.version.magic",
    // OPPO、一加、真我
    "ro.build.version.realmeui", "ro.build.version.oplusrom", "ro.build.version.opporom", "ro.oxygen.version",
    // vivo、iQOO
    "ro.vivo.os.build.display.id", "ro.vivo.product.version", "ro.vivo.os.version",
    // 三星
    "ro.build.version.oneui",
    // 联想、摩托罗拉
    "ro.com.zui.version",
    // 努比亚、红魔、中兴
    "ro.os.ota.version", "ro.build.nubia.rom.name", "ro.build.nubia.rom.code", "ro.build.MiFavor_version",
    // 刷机 ROM
    "ro.lineage.build.version", "ro.lineage.display.version", "ro.crdroid.display.version",
)
private val diagnosticPropertyKeys = setOf("persist.sys.permission.enable")
private val propertyLine = Regex("\\[([^\\]]+)]: \\[(.*)]")

/** 只留上面三组白名单里的系统属性。 */
internal fun parseSystemProperties(lines: Sequence<String>): Map<String, String> = lines
    .mapNotNull { propertyLine.matchEntire(it)?.destructured }
    .filter { (key, value) -> value.isNotBlank() && (key in romKeys || key in marketNameKeys || key in diagnosticPropertyKeys) }
    .associate { (key, value) -> key to value.take(120) }

/** 读一个 getprop 进程的输出。三秒没读完就结束进程。 */
internal fun readSystemProperties(process: Process, timeoutSeconds: Long = 3): Map<String, String> {
    val watchdog = Thread {
        try {
            if (!process.waitFor(timeoutSeconds, TimeUnit.SECONDS)) process.destroy()
        } catch (_: InterruptedException) {
            // 读完输出后由下面的 finally 结束等待。
        }
    }.apply {
        isDaemon = true
        start()
    }
    try {
        return process.inputStream.bufferedReader().useLines(::parseSystemProperties)
    } finally {
        runCatching { process.outputStream.close() }
        runCatching { process.errorStream.close() }
        process.destroy()
        watchdog.interrupt()
    }
}

private fun systemProperties(): Map<String, String> =
    runCatching { readSystemProperties(ProcessBuilder("getprop").redirectErrorStream(true).start()) }.getOrDefault(emptyMap())

/**
 * 定制系统的版本属性（比如 crDroid 的 ro.crdroid.*）普通应用没有权限读。
 * 授权就绪时经 Shizuku 或 Root 以 shell 身份再读一次，读不到就只用 App 自己读到的那份。
 */
private fun privilegedSystemProperties(privilege: Privilege, permission: PermissionState): Map<String, String> {
    if (permission != PermissionState.READY) return emptyMap()
    return runCatching {
        readSystemProperties(
            when (privilege) {
                Privilege.SHIZUKU -> startShizukuCommand(arrayOf("/system/bin/getprop"))
                Privilege.ROOT -> startRootCommand("exec /system/bin/getprop")
            }
        )
    }.getOrDefault(emptyMap())
}

private fun deviceName(properties: Map<String, String>): String =
    marketNameKeys.firstNotNullOfOrNull { properties[it] } ?: Build.MODEL

/** 日志开头和日志页顶部的一行：版本、机型、系统、权限方式和游戏客户端。version.txt 本身带 v，这里先去掉再拼。 */
internal fun environmentLine(
    version: String,
    device: String,
    release: String,
    sdk: Int,
    privilege: Privilege,
    client: String,
    runMode: RunMode = RunMode.ADB,
    webView: WebViewDiagnostics? = null,
): String {
    val head = "v${version.removePrefix("v")} · $device · Android $release（API $sdk）"
    if (runMode == RunMode.WEBVIEW_CLOUD) {
        val wvLabel = listOfNotNull(
            webView?.provider?.takeIf { it.isNotBlank() },
            webView?.version?.takeIf { it.isNotBlank() },
        ).joinToString(" ").ifEmpty { "未知" }
        val bridge = webView?.bridgeVersion?.takeIf { it.isNotBlank() } ?: "未知"
        return "$head· 网页云游戏 · WebView $wvLabel · bridge $bridge"
    }
    return "$head· ${if (privilege == Privilege.ROOT) "Root" else "Shizuku"} · $client"
}

internal fun Context.environmentLine(
    privilege: Privilege,
    client: String,
    runMode: RunMode = RunMode.ADB,
    webView: WebViewDiagnostics? = null,
): String = environmentLine(
    BuildConfig.VERSION_NAME,
    deviceName(systemProperties()),
    Build.VERSION.RELEASE,
    Build.VERSION.SDK_INT,
    privilege,
    client,
    runMode,
    webView,
)

private fun Context.packageVersion(name: String): String? = runCatching {
    val info = packageManager.getPackageInfo(name, 0)
    "${info.versionName} (${info.longVersionCode})"
}.getOrNull()

private fun Context.shizukuSnapshot(): Map<String, Any?> {
    val alive = runCatching { Shizuku.pingBinder() }.getOrDefault(false)
    return linkedMapOf(
        "managers" to DeviceAccess.SHIZUKU_MANAGER_PACKAGES.mapNotNull { readShizukuManager(it)?.logDescription() },
        "running" to alive,
        "api" to if (alive) runCatching { Shizuku.getVersion() }.getOrNull() else null,
        "patch" to if (alive) runCatching { Shizuku.getServerPatchVersion() }.getOrNull() else null,
    )
}

/** 反馈文件里的手机和小助手信息。只取排查要用的，不读序列号、IMEI、账号这类标识。 */
internal fun Context.environmentSnapshot(
    privilege: Privilege,
    permission: PermissionState,
    client: GameClient,
    honorSmartResolutionConfirmed: Boolean? = null,
    oplusPermissionMonitoringConfirmed: Boolean? = null,
    displayScaleDiagnosis: Map<String, Any?>? = null,
    gameExitDiagnosis: Map<String, Any?>? = null,
    runMode: RunMode = RunMode.ADB,
    webView: WebViewDiagnostics? = null,
): Map<String, Any?> {
    val isWebCloud = runMode == RunMode.WEBVIEW_CLOUD
    val properties = systemProperties() + if (isWebCloud) emptyMap() else privilegedSystemProperties(privilege, permission)
    val activities = getSystemService(ActivityManager::class.java)
    val power = runCatching { getSystemService(PowerManager::class.java) }.getOrNull()
    val memory = runCatching { ActivityManager.MemoryInfo().also(activities::getMemoryInfo) }.getOrNull()
    val storage = runCatching { StatFs(filesDir.path) }.getOrNull()
    val display = runCatching { getSystemService(DisplayManager::class.java).getDisplay(Display.DEFAULT_DISPLAY) }.getOrNull()
    val colorInversion = runCatching {
        Settings.Secure.getInt(contentResolver, "accessibility_display_inversion_enabled", 0) == 1
    }.getOrNull()
    val colorCorrection = runCatching {
        Settings.Secure.getInt(contentResolver, "accessibility_display_daltonizer_enabled", 0) == 1
    }.getOrNull()
    val signature = checkAppSignature()
    return linkedMapOf(
        "app" to linkedMapOf<String, Any?>(
            "version" to BuildConfig.VERSION_NAME, "version_code" to BuildConfig.VERSION_CODE,
            "build_type" to BuildConfig.BUILD_TYPE, "package" to packageName,
        ).apply {
            putAll(signature.reportFields())
        },
        "run_mode" to runMode.wireName(),
        "device" to linkedMapOf(
            "manufacturer" to Build.MANUFACTURER, "brand" to Build.BRAND, "model" to Build.MODEL,
            "market_name" to marketNameKeys.firstNotNullOfOrNull { properties[it] },
            "device" to Build.DEVICE, "product" to Build.PRODUCT, "hardware" to Build.HARDWARE,
            "soc" to if (Build.VERSION.SDK_INT >= 31) "${Build.SOC_MANUFACTURER} ${Build.SOC_MODEL}" else null,
            "abis" to Build.SUPPORTED_ABIS.toList(),
        ),
        "system" to linkedMapOf(
            "release" to Build.VERSION.RELEASE, "sdk" to Build.VERSION.SDK_INT,
            "security_patch" to Build.VERSION.SECURITY_PATCH, "incremental" to Build.VERSION.INCREMENTAL,
            "display" to Build.DISPLAY, "fingerprint" to Build.FINGERPRINT,
            "rom" to properties.filterKeys { it in romKeys },
        ),
        "memory" to linkedMapOf(
            "total_mb" to memory?.totalMem?.div(MB), "available_mb" to memory?.availMem?.div(MB),
            "low_memory" to memory?.lowMemory, "low_ram_device" to runCatching { activities.isLowRamDevice }.getOrNull(),
        ),
        "storage" to linkedMapOf("free_mb" to storage?.availableBytes?.div(MB), "total_mb" to storage?.totalBytes?.div(MB)),
        "screen" to linkedMapOf<String, Any?>(
            "width" to display?.mode?.physicalWidth, "height" to display?.mode?.physicalHeight,
            "density_dpi" to resources.displayMetrics.densityDpi, "refresh_rate" to display?.refreshRate?.toDouble(),
            "power_save_mode" to runCatching { power?.isPowerSaveMode }.getOrNull(),
            "color_inversion" to colorInversion,
            "color_correction" to colorCorrection,
        ),
        "locale" to resources.configuration.locales[0].toLanguageTag(),
        "time_zone" to TimeZone.getDefault().id,
        "permission" to linkedMapOf<String, Any?>(
            "privilege" to if (isWebCloud) "none" else privilege.name.lowercase(),
            "state" to if (isWebCloud) "not_required" else permission.name.lowercase(),
            "notifications" to runCatching { getSystemService(NotificationManager::class.java).areNotificationsEnabled() }.getOrNull(),
            "ignore_battery_optimizations" to runCatching {
                power?.isIgnoringBatteryOptimizations(packageName)
            }.getOrNull(),
            "background_restricted" to runCatching { activities.isBackgroundRestricted }.getOrNull(),
        ).apply {
            properties["persist.sys.permission.enable"]?.let { put("oplus_permission_monitoring_prop", it) }
        },
        "shizuku" to shizukuSnapshot(),
        "game" to linkedMapOf(
            "client" to if (isWebCloud) GameClient.CLOUD.id else client.id,
            "installed" to GameClient.entries.mapNotNull { it.packageName }.associateWith { packageVersion(it) },
        ),
        "last_exit" to lastProcessExitDescription(),
    ).apply {
        if (webView != null) {
            put("webview", webView.toMap())
        }
        if (honorSmartResolutionConfirmed != null) {
            put("honor_smart_resolution_confirmed", honorSmartResolutionConfirmed)
        }
        if (oplusPermissionMonitoringConfirmed != null) {
            put("oplus_permission_monitoring_confirmed", oplusPermissionMonitoringConfirmed)
        }
        if (!displayScaleDiagnosis.isNullOrEmpty()) {
            put("display_scale_diagnosis", displayScaleDiagnosis)
        }
        if (!gameExitDiagnosis.isNullOrEmpty()) {
            put("game_exit_diagnosis", gameExitDiagnosis)
        }
    }
}

internal class FeedbackSources(
    val record: RunRecord?,
    val runLog: File,
    val diagnostics: List<File>,
    val frames: List<FeedbackFrame>,
    val environment: Map<String, Any?>,
    val settings: String,
)

private const val MAX_TEXT_BYTES = 8L * MB
private val fileTime = DateTimeFormatter.ofPattern("yyyyMMdd-HHmmss", Locale.ROOT)
private val readableTime = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss", Locale.ROOT)

internal fun feedbackFileName(now: Long, zone: ZoneId = ZoneId.systemDefault()): String =
    "march7th-android-feedback-${Instant.ofEpochMilli(now).atZone(zone).format(fileTime)}.zip"

/** 写出反馈 zip。流由调用者关闭；includeFrames 为 false 时不放出错画面。 */
internal fun writeFeedbackZip(
    output: OutputStream,
    sources: FeedbackSources,
    includeFrames: Boolean,
    now: Long = System.currentTimeMillis(),
    zone: ZoneId = ZoneId.systemDefault(),
    maxTextBytes: Long = MAX_TEXT_BYTES,
) {
    val frames = if (includeFrames) sources.frames else emptyList()
    val zip = ZipOutputStream(output)
    zip.putBytes("summary.txt", feedbackSummary(sources, frames, now, zone).toByteArray())
    zip.putBytes("environment.json", Json.encode(sources.environment).toByteArray())
    sources.record?.let { zip.putBytes("run.json", it.encode().toByteArray()) }
    zip.putBytes("settings.json", sources.settings.toByteArray())
    zip.putScrubbedText("run.log", listOf(sources.runLog), maxTextBytes)
    zip.putScrubbedText("diagnostics.log", sources.diagnostics, maxTextBytes)
    if (frames.isNotEmpty()) {
        zip.putBytes("frames/frames.json", Json.encode(frames.map { it.indexEntry() }).toByteArray())
        for (frame in frames) {
            zip.putNextEntry(ZipEntry("frames/${frame.file.name}"))
            frame.file.inputStream().use { it.copyTo(zip) }
            zip.closeEntry()
        }
    }
    zip.finish()
    zip.flush()
}

private fun ZipOutputStream.putBytes(name: String, bytes: ByteArray) {
    putNextEntry(ZipEntry(name))
    write(bytes)
    closeEntry()
}

/** 逐行去标识后写入；单个文件太大时只留最后 maxBytes。反馈文件和上报的日志都走这里。 */
internal fun writeScrubbedText(output: OutputStream, files: List<File>, maxBytes: Long) {
    for (file in files.filter { it.isFile && it.length() > 0 }) {
        file.inputStream().use { input ->
            val skipped = (file.length() - maxBytes).coerceAtLeast(0)
            input.skip(skipped)
            val reader = input.bufferedReader()
            if (skipped > 0) {
                reader.readLine()
                output.write("（前面 ${skipped / 1024} KB 省略）\n".toByteArray())
            }
            while (true) {
                val line = reader.readLine() ?: break
                output.write((scrubPrivateText(line) + "\n").toByteArray())
            }
        }
    }
}

private fun ZipOutputStream.putScrubbedText(name: String, files: List<File>, maxBytes: Long) {
    if (files.none { it.isFile && it.length() > 0 }) return
    putNextEntry(ZipEntry(name))
    writeScrubbedText(this, files, maxBytes)
    closeEntry()
}

private fun Map<*, *>.child(key: String): Map<*, *> = this[key] as? Map<*, *> ?: emptyMap<String, Any?>()

/** 反馈摘要里的区服名，与 strings.xml 的 client_* 文案一致，不依赖 Context。 */
private fun rotationClientName(id: String): String = when (id) {
    "cn" -> "官服"
    "bilibili" -> "B 服"
    "cloud" -> "云·星穹铁道"
    "global" -> "国际服"
    else -> id
}

/** summary.txt：开发者打开压缩包先看的一页。 */
internal fun feedbackSummary(sources: FeedbackSources, frames: List<FeedbackFrame>, now: Long, zone: ZoneId): String {
    fun time(ms: Long?) = ms?.let { Instant.ofEpochMilli(it).atZone(zone).format(readableTime) } ?: "未知"
    val env = sources.environment
    val device = env.child("device")
    val system = env.child("system")
    val memory = env.child("memory")
    val permission = env.child("permission")
    val game = env.child("game")
    return buildString {
        appendLine("三月七小助手安卓版 · 反馈文件")
        appendLine("生成时间：${time(now)}（${zone.id}）")
        appendLine()
        val record = sources.record
        if (record == null) {
            appendLine("本轮：没有找到任务记录")
        } else {
            appendLine("本轮：${record.task.name} · 开始 ${time(record.startedAt)} · 结束 ${time(record.finishedAt)}")
            appendLine("结果：${record.result ?: "没有正常结束（进程被关闭或系统回收）"}")
            record.summary?.let { appendLine("摘要：$it") }
            for (step in record.steps) {
                appendLine("  [${step.status.name}] ${step.name}${step.detail?.let { "：$it" }.orEmpty()}")
            }
            if (record.rotationClients.isNotEmpty()) {
                appendLine("本轮区服：${record.rotationClients.joinToString("、") { rotationClientName(it) }}")
            }
            appendLine("概况：${record.environment}")
        }
        appendLine()
        appendLine("手机：${device["manufacturer"]} ${device["model"]}（${device["device"]}）${device["market_name"]?.let { " · $it" }.orEmpty()}")
        formatAppSignatureSummary(env.child("app"))?.let { signatureSummary ->
            appendLine("安装包签名：$signatureSummary")
        }
        appendLine("系统：Android ${system["release"]}（API ${system["sdk"]}），安全补丁 ${system["security_patch"]}")
        (system["rom"] as? Map<*, *>)?.takeIf { it.isNotEmpty() }?.let { rom ->
            appendLine("系统版本：" + rom.entries.joinToString("；") { "${it.key}=${it.value}" })
        }
        appendLine("内存：${memory["total_mb"]} MB，可用 ${memory["available_mb"]} MB；存储剩余 ${env.child("storage")["free_mb"]} MB")
        (env["run_mode"] as? String)?.takeIf { it.isNotBlank() }?.let { mode ->
            val modeLabel = if (mode == "webview_cloud") "网页云游戏（webview_cloud）" else "ADB 触屏（$mode）"
            appendLine("运行方式：$modeLabel")
        }
        appendLine("权限：${permission["privilege"]}（${permission["state"]}）；通知 ${permission["notifications"]}；" +
            "忽略电池优化 ${permission["ignore_battery_optimizations"]}；后台受限 ${permission["background_restricted"]}")
        appendLine("游戏：${game["client"]} · ${game["installed"]}")
        (env["webview"] as? Map<*, *>)?.takeIf { it.isNotEmpty() }?.let { wv ->
            val parts = buildList {
                add("提供方=${wv["provider"] ?: "未知"}")
                add("版本=${wv["version"] ?: "未知"}")
                add("bridge=${wv["bridge_version"] ?: "未知"}")
                wv["check_result"]?.let { add("预检=$it") }
                wv["first_connect_result"]?.let { add("首连=$it") }
                wv["last_launch_result"]?.let { add("最近开局=$it") }
                wv["last_launch_error_code"]?.let { add("开局错误码=$it") }
            }
            appendLine("WebView：${parts.joinToString("，")}")
        }
        (env["honor_smart_resolution_confirmed"] as? Boolean)?.let { confirmed ->
            appendLine("荣耀智能分辨率：${if (confirmed) "已确认关闭" else "尚未确认关闭"}")
        }
        (env["oplus_permission_monitoring_confirmed"] as? Boolean)?.let { confirmed ->
            appendLine("OPPO/一加/真我禁止权限监控：${if (confirmed) "已确认开启" else "尚未确认开启"}")
        }
        (permission["oplus_permission_monitoring_prop"] as? String)?.let { value ->
            appendLine("persist.sys.permission.enable：$value")
        }
        val screen = env.child("screen")
        if (screen["power_save_mode"] == true) {
            appendLine("系统省电模式：已开启")
        }
        if (screen["color_inversion"] == true || screen["color_correction"] == true) {
            appendLine("无障碍色彩调整：色彩反转=${screen["color_inversion"]}，色彩校正=${screen["color_correction"]}")
        }
        (env["display_scale_diagnosis"] as? Map<*, *>)?.takeIf { it.isNotEmpty() }?.let { diag ->
            appendLine("启动画面缩放/清晰度诊断：$diag")
        }
        appendLine("Shizuku：${env["shizuku"]}")
        appendLine("${env["last_exit"]}")
        appendLine()
        if (frames.isEmpty()) {
            appendLine("出错画面：没有附带")
        } else {
            appendLine("出错画面：${frames.size} 张，UID 已遮挡")
            for (frame in frames) {
                val check = if (frame.ocr) "" else "（只遮了固定位置）"
                val source = if (frame.cached) "缓存画面" else "画面"
                appendLine("  ${frame.file.name} · $source ${time(frame.frameTime)} · 出错 ${time(frame.errorTime)} · ${frame.message}$check")
            }
        }
        appendLine()
        appendLine("文件：run.log 本轮运行日志；diagnostics.log 诊断详情；environment.json、run.json、settings.json 结构化信息；frames 出错画面。")
    }
}
