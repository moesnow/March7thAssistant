package top.m7a

import android.content.Context
import android.util.Log
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import java.io.ByteArrayOutputStream
import java.io.DataInputStream
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.net.HttpRetryException
import java.net.HttpURLConnection
import java.net.URI
import java.nio.ByteBuffer
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.zip.GZIPOutputStream
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec
import kotlin.math.abs

/*
 * 一键上报：把最近一轮的日志、手机信息和出错画面发给开发者，换回一个编号，用户反馈时带上它。
 * 协议见 telemetry_server 的 reports.py：先签名申请编号，再按服务端要的文件逐个上传。
 * 服务端按 run_id 认同一份报告，所以一轮的文件打好后原样留着，重试时不重新生成。
 */

internal const val REPORT_API = "https://api.m7a.top/telemetry"
internal const val REPORT_NOTE_LIMIT = 300
private const val MAX_PART_BYTES = 3L * 1024 * 1024
private const val MAX_META_BYTES = 64 * 1024
private const val MAX_LOG_TEXT_BYTES = 8L * 1024 * 1024
private const val MIN_LOG_TEXT_BYTES = 256L * 1024
private const val CLOCK_TOLERANCE_SECONDS = 600
private const val PENDING_HOURS = 20L
private const val HISTORY_SIZE = 20
private const val TRACEBACK = "Traceback (most recent call last):"
private val partNames = setOf("meta", "log", "frame-1", "frame-2", "frame-3")
private val framePart = Regex("error-([1-3])\\.png")
private val reportIdPattern = Regex("[0-9A-Z]{8}")
private val logClock = Regex("[0-9]{2}:[0-9]{2}:[0-9]{2}")
private val pngSignature = byteArrayOf(-119, 80, 78, 71, 13, 10, 26, 10)

private fun ByteArray.hex(): String = joinToString("") { "%02x".format(it) }

internal fun sha256Hex(bytes: ByteArray): String = MessageDigest.getInstance("SHA-256").digest(bytes).hex()

internal fun sha256Hex(file: File): String {
    val digest = MessageDigest.getInstance("SHA-256")
    file.inputStream().use { input ->
        val buffer = ByteArray(64 * 1024)
        while (true) {
            val count = input.read(buffer)
            if (count < 0) break
            digest.update(buffer, 0, count)
        }
    }
    return digest.digest().hex()
}

/** 申请编号的签名。密钥是 secret 字符串本身的 UTF-8 字节，签的是方法、路径、时间戳、随机数和请求体哈希。 */
internal fun reportSignature(secret: String, timestamp: String, nonce: String, body: ByteArray): String {
    val mac = Mac.getInstance("HmacSHA256")
    mac.init(SecretKeySpec(secret.encodeToByteArray(), "HmacSHA256"))
    return mac.doFinal("POST\n/telemetry/report\n$timestamp\n$nonce\n${sha256Hex(body)}".encodeToByteArray()).hex()
}

/** 申请里登记的一个文件。 */
internal class ReportFile(val name: String, val size: Long, val sha256: String)

/** 申请编号的请求体。签名对的就是这几个字节，所以只生成一次，重试时原样发送。 */
internal fun reportApplication(fields: Map<String, Any?>, files: List<ReportFile>): ByteArray = Json.encode(
    fields + ("parts" to files.map { linkedMapOf("name" to it.name, "size" to it.size, "sha256" to it.sha256) })
).encodeToByteArray()

/** 一份打好的报告：申请体和要上传的文件。 */
internal class ReportPackage(val runId: String, val application: ByteArray, val files: Map<String, File>)

private fun partFile(directory: File, part: String) = File(
    directory,
    when (part) {
        "meta" -> "meta.json"
        "log" -> "log.gz"
        else -> "$part.png"
    },
)

private fun partType(part: String) = when (part) {
    "meta" -> "application/json"
    "log" -> "application/gzip"
    else -> "image/png"
}

/** 读回之前打好的报告。文件少了或变了就返回 null，由调用方重新打包。 */
internal fun loadReportPackage(directory: File): ReportPackage? {
    return runCatching {
        val application = File(directory, "application.json").readBytes()
        val root = Json.decode(application.decodeToString()) as Map<*, *>
        val files = linkedMapOf<String, File>()
        for (item in root["parts"] as List<*>) {
            val part = item as Map<*, *>
            val name = part["name"] as String
            val file = partFile(directory, name)
            if (name !in partNames || !file.isFile || file.length() != part["size"] || sha256Hex(file) != part["sha256"]) {
                return null
            }
            files[name] = file
        }
        ReportPackage(root["run_id"] as String, application, files)
    }.getOrNull()
}

/** 打包一份报告要用的东西。errorCode 是这一轮的错误码，正常结束或主动停止的轮次为空。 */
internal class ReportInput(
    val sources: FeedbackSources,
    val includeFrames: Boolean,
    val note: String,
    val errorCode: String?,
    val privilege: Privilege,
    val client: GameClient,
    val version: String,
    val runMode: RunMode = RunMode.ADB,
    val webView: WebViewDiagnostics? = null,
)

/** 名字和版本连写在显示版本开头的系统，比如 RedMagicOS10.0.24_NX779J、MyOS12.0.14_A2121。 */
private val displayIdSystems = listOf("RedMagicOS", "NebulaAIOS", "MyOS")

/**
 * 把各家系统的属性读成一个名字，比如 HyperOS 2.0.204.0.VGPMIXM、ColorOS 15.0.0、OriginOS 5、HarmonyOS 4.2.0。
 * 顺序有讲究：澎湃 OS 还带着 MIUI 的属性，鸿蒙 2～4 还带着 EMUI 的属性，真我 UI 同时报 ColorOS 的版本，
 * 黑鲨的 JOYUI 也带 MIUI 的属性；刷机 ROM 可能留着原厂 vendor 分区的属性，所以最先认。
 * 认不出时用 ro.build.display.id（原生系统、Pixel）。各家属性的写法参考了 fastfetch 的 Android 系统识别。
 */
internal fun romLabel(rom: Map<*, *>, brand: String? = null): String? {
    fun property(key: String) = (rom[key] as? String)?.trim()?.takeIf { it.isNotEmpty() }
    fun String.withoutV() = removePrefix("V")
    val maker = brand?.trim()?.lowercase().orEmpty()
    val display = property("ro.build.display.id")
    val incremental = property("ro.build.version.incremental")

    fun customRom() = property("ro.crdroid.display.version")?.let { "crDroid $it" }
        ?: (property("ro.lineage.build.version") ?: property("ro.lineage.display.version"))?.let { "LineageOS $it" }

    // vivo 的 os.name 在 OriginOS 上仍报 Funtouch，以显示版本为准，后面接固件版本。
    fun vivo() = property("ro.vivo.os.build.display.id")?.let { name ->
        listOfNotNull(name.replace('_', ' '), property("ro.vivo.product.version")).joinToString(" ")
    }

    fun harmonyOs(): String? {
        if (property("ro.build.ohos.devicetype") == null && property("hw_sc.build.platform.version") == null) return null
        // 少数版本只在 ro.huawei.build.display.id 里写版本：JKM-AL00 2.0.0.263(C00E260R4P3)
        val version = property("hw_sc.build.platform.version")
            ?: property("ro.huawei.build.display.id")?.substringAfter(' ', "")?.substringBefore('(')?.trim()?.takeIf { it.isNotEmpty() }
        return listOfNotNull("HarmonyOS", version).joinToString(" ")
    }

    // MagicUI 3.x 只写版本号，没有前缀。
    fun magicOs() = property("ro.build.version.magic")?.replace('_', ' ')?.let { if (it.startsWith("Magic")) it else "MagicUI $it" }

    fun emui() = property("ro.build.version.emui")?.let {
        if (it.startsWith("EmotionUI_")) "EMUI " + it.removePrefix("EmotionUI_") else it.replace('_', ' ')
    }

    // ro.mi.os.version.incremental 是 OS2.0.204.0.VGPMIXM；早期测试版是日期，这时只写大版本。
    fun hyperOs() = property("ro.mi.os.version.name")?.let { name ->
        property("ro.mi.os.version.incremental")?.takeIf { it.startsWith("OS") }?.let { "HyperOS " + it.removePrefix("OS") }
            ?: "HyperOS " + name.removePrefix("OS")
    }

    // 黑鲨的 incremental 是 V11.0.4.0.JOYUI。
    fun joyUi() = if (maker == "blackshark") (incremental?.let { "JOYUI " + it.withoutV().removeSuffix(".JOYUI") } ?: "JOYUI") else null

    // 稳定版的 incremental 是 V14.0.1.0.TJJCNXM，开发版是日期。
    fun miui() = property("ro.miui.ui.version.name")?.let { name -> incremental?.let { "MIUI " + it.withoutV() } ?: "MIUI $name" }

    fun realmeUi() = property("ro.build.version.realmeui")?.let { "realme UI " + it.withoutV() }

    // ColorOS 12 起是 oplusrom，更早是 opporom；一加、真我国行也是 ColorOS。
    fun colorOs() = (property("ro.build.version.oplusrom") ?: property("ro.build.version.opporom"))?.let { "ColorOS " + it.withoutV() }

    fun oxygenOs() = property("ro.oxygen.version")?.let { "OxygenOS $it" }

    // 三星把版本编成一个整数：60101 是 6.1.1。
    fun oneUi() = property("ro.build.version.oneui")?.let { raw ->
        val code = raw.toIntOrNull()?.takeIf { it >= 10000 } ?: return@let "One UI $raw"
        val patch = code % 100
        "One UI ${code / 10000}.${code / 100 % 100}" + if (patch > 0) ".$patch" else ""
    }

    fun flyme() = if (maker == "meizu") (display?.takeIf { it.startsWith("Flyme") } ?: "Flyme") else null

    // 联想把对外的名字和版本写在显示版本里：TB321FU_CN_OPEN_USER_Q00011.0_V_ZUXOS_1.1.10.138_ST_250626。
    fun zui() = property("ro.com.zui.version")?.let { version ->
        listOf("ZUXOS", "ZUI").firstNotNullOfOrNull { name ->
            display?.substringAfter("_${name}_", "")?.substringBefore('_')?.takeIf { it.isNotEmpty() }?.let { "$name $it" }
        } ?: "ZUI $version"
    }

    fun nubia(): String? {
        if (maker != "nubia" && maker != "zte") return null
        property("ro.os.ota.version")?.let { return "ObricUI " + it.substringBefore('-') }
        display?.let { id ->
            displayIdSystems.firstOrNull { id.startsWith(it, ignoreCase = true) }?.let { name ->
                val version = id.substring(name.length).substringBefore('_')
                return if (version.isEmpty()) name else "$name $version"
            }
        }
        property("ro.build.nubia.rom.name")?.let { name ->
            return listOfNotNull(name, property("ro.build.nubia.rom.code")?.withoutV()).joinToString(" ")
        }
        return property("ro.build.MiFavor_version")?.let { "MiFavor $it" }
    }

    val label = customRom() ?: vivo() ?: harmonyOs() ?: magicOs() ?: emui() ?: hyperOs() ?: joyUi() ?: miui()
        ?: realmeUi() ?: colorOs() ?: oxygenOs() ?: oneUi() ?: flyme() ?: zui() ?: nubia() ?: display
    return label?.take(80)
}

/** 申请里的机型字段，取自反馈文件同一份手机信息。空的不发。 */
internal fun reportDevice(environment: Map<String, Any?>): Map<String, Any?> {
    val device = environment["device"] as? Map<*, *> ?: emptyMap<String, Any?>()
    val system = environment["system"] as? Map<*, *> ?: emptyMap<String, Any?>()
    val fields = linkedMapOf<String, Any?>()
    fun text(key: String, value: Any?) {
        (value as? String)?.trim()?.takeIf { it.isNotEmpty() }?.let { fields[key] = it.take(80) }
    }
    text("manufacturer", device["manufacturer"])
    text("brand", device["brand"])
    text("model", device["model"])
    text("market_name", device["market_name"])
    text("android_release", system["release"])
    (system["sdk"] as? Number)?.toInt()?.takeIf { it in 0..1000 }?.let { fields["sdk"] = it }
    text("rom", romLabel(system["rom"] as? Map<*, *> ?: emptyMap<String, Any?>(), device["brand"] as? String))
    return fields
}

/** Traceback 只留最后的异常那一行。 */
internal fun errorLine(message: String): String {
    if (!message.startsWith(TRACEBACK)) return message
    return message.lineSequence().drop(1).lastOrNull { it.isNotBlank() && !it.first().isWhitespace() } ?: message
}

/**
 * 这一轮出错的原因：失败步骤的说明；没有的话用收尾开始前记下的最后一条错误。旧版本的记录没有这一项，
 * 就翻日志里最后一条错误，跳过收尾时的「本轮结束」和清理没能确认，它们是结果不是原因。
 * Shizuku 服务中途停止的，前面注明，看板上和连接超时分得开。
 */
internal fun reportLastError(sources: FeedbackSources): String? {
    val record = sources.record
    val text = record?.steps?.firstOrNull { it.status == StepStatus.FAILED }?.detail
        ?: record?.failure?.let(::errorLine)
        ?: runCatching { sources.runLog.readRunLog(500) }.getOrDefault(emptyList())
            .lastOrNull {
                it.level == LogLevel.ERROR && !it.message.startsWith(RUN_END_LOG) && !it.message.startsWith(CLEANUP_UNCONFIRMED_LOG)
            }
            ?.let { errorLine(it.message) }
    val cause = if (record?.shizukuStopped == true) SHIZUKU_STOPPED_CAUSE else ""
    return text?.let { scrubPrivateText((cause + it).replace('\n', ' ')).trim().take(REPORT_NOTE_LIMIT) }?.takeIf { it.isNotEmpty() }
}

/** Shizuku 中途停止的一轮，上报摘要以它开头。 */
internal const val SHIZUKU_STOPPED_CAUSE = "Shizuku 服务中途停止："

/** 申请编号时附带的字段，不含文件清单。可选字段为空时不发。 */
internal fun reportFields(runId: String, input: ReportInput): Map<String, Any?> {
    val sources = input.sources
    val fields = linkedMapOf<String, Any?>(
        "platform" to "android", "app_version" to input.version.removePrefix("v"), "run_id" to runId,
    )
    input.errorCode?.takeIf { it.isNotBlank() }?.let { fields["error_code"] = it.take(64) }
    sources.record?.steps?.firstOrNull { it.status == StepStatus.FAILED }?.step?.let { fields["step_id"] = it.name.lowercase() }
    reportLastError(sources)?.let { fields["last_error"] = it }
    scrubPrivateText(input.note.trim()).take(REPORT_NOTE_LIMIT).takeIf { it.isNotEmpty() }?.let { fields["note"] = it }
    if (input.runMode == RunMode.WEBVIEW_CLOUD) {
        fields["privilege"] = "none"
        fields["run_mode"] = input.runMode.wireName()
        fields["game_client"] = GameClient.CLOUD.id
        val wv = input.webView ?: sources.record?.webViewDiagnostics()
        fun putClean(key: String, raw: String?, limit: Int) {
            raw?.trim()?.takeIf { it.isNotEmpty() }?.let { fields[key] = scrubPrivateText(it).take(limit) }
        }
        putClean("webview_provider", wv?.provider, 64)
        putClean("webview_version", wv?.version, 32)
        putClean("bridge_version", wv?.bridgeVersion, 32)
        putClean("webview_check_result", wv?.checkResult?.lowercase(), 32)
        putClean("webview_first_connect_result", wv?.firstConnectResult?.lowercase(), 64)
        putClean("webview_last_launch_result", wv?.lastLaunchResult?.lowercase(), 64)
        putClean("webview_last_launch_error_code", wv?.lastLaunchErrorCode?.lowercase(), 64)
    } else {
        fields["privilege"] = input.privilege.name.lowercase()
        fields["game_client"] = input.client.id
    }
    fields["device"] = reportDevice(sources.environment)
    return fields
}

/** 服务端安卓 ADB 模式只收 1280×720 PNG，网页云游戏模式同时允许 1920×1080 PNG。只看文件头，不解码整张图。 */
internal fun isUploadableFrame(file: File, maxBytes: Long = MAX_PART_BYTES, allow1080p: Boolean = false): Boolean {
    if (!file.isFile || file.length() > maxBytes) return false
    return runCatching {
        val header = ByteArray(24)
        DataInputStream(file.inputStream()).use { it.readFully(header) }
        val size = ByteBuffer.wrap(header, 16, 8)
        val width = size.int
        val height = size.int
        val validDimensions = (width == 1280 && height == 720) || (allow1080p && width == 1920 && height == 1080)
        header.copyOf(8).contentEquals(pngSignature) && header.decodeToString(12, 16) == "IHDR" && validDimensions
    }.getOrDefault(false)
}

/** 预览和打包使用同一份截图筛选规则。读取文件头，须在 I/O 线程调用。 */
internal fun reportFrameParts(
    frames: List<FeedbackFrame>,
    maxPartBytes: Long = MAX_PART_BYTES,
    allow1080p: Boolean = false,
) =
    frames.mapNotNull { frame ->
        val number = framePart.matchEntire(frame.file.name)?.groupValues?.get(1)
        if (number != null && isUploadableFrame(frame.file, maxPartBytes, allow1080p = allow1080p)) "frame-$number" to frame else null
    }.distinctBy { it.first }

private fun reportMeta(sources: FeedbackSources, frames: List<FeedbackFrame>): ByteArray {
    val settings = runCatching { Json.decode(sources.settings) as? Map<*, *> }.getOrNull() ?: emptyMap<String, Any?>()
    val meta = linkedMapOf<String, Any?>("environment" to sources.environment)
    sources.record?.let { meta["run"] = it.toMap() }
    meta["settings"] = settings
    meta["frames"] = frames.map { it.indexEntry() }
    val bytes = Json.encode(meta).encodeToByteArray()
    if (bytes.size <= MAX_META_BYTES) return bytes
    // 设置最占地方，超出服务端上限时不带它。
    meta["settings"] = emptyMap<String, Any?>()
    return Json.encode(meta).encodeToByteArray()
}

/** 诊断详情接在运行日志后面，先写一行分节标题，看板会把它显示成分隔。 */
private fun diagnosticsHeading(files: List<File>): String {
    val first = runCatching { files.first().bufferedReader().use { it.readLine() } }.getOrNull()
    val time = first?.takeIf { it.startsWith("[") && it.length > 9 }?.substring(1, 9)?.takeIf(logClock::matches) ?: "00:00:00"
    return "[$time INFO APP H] 诊断详情：调试记录，时间从本轮开始重新排起\n"
}

/** 日志去标识后压成 gzip。压缩后超出上传上限时只留更靠后的部分。 */
private fun writeReportLog(target: File, sources: FeedbackSources, maxPartBytes: Long) {
    val diagnostics = sources.diagnostics.filter { it.isFile && it.length() > 0 }
    var limit = MAX_LOG_TEXT_BYTES
    while (true) {
        GZIPOutputStream(target.outputStream()).use { gzip ->
            writeScrubbedText(gzip, listOf(sources.runLog), limit)
            if (diagnostics.isNotEmpty()) {
                gzip.write(diagnosticsHeading(diagnostics).encodeToByteArray())
                writeScrubbedText(gzip, diagnostics, limit)
            }
        }
        if (target.length() <= maxPartBytes || limit <= MIN_LOG_TEXT_BYTES) return
        limit /= 4
    }
}

/** 把这一轮打成报告写进 directory（先清空）。maxPartBytes 只在测试里调小。 */
internal fun writeReportPackage(
    directory: File,
    runId: String,
    input: ReportInput,
    maxPartBytes: Long = MAX_PART_BYTES,
): ReportPackage {
    directory.deleteRecursively()
    check(directory.mkdirs()) { "无法创建 $directory" }
    val sources = input.sources
    // 截图沿用 error-N.png 的序号上传成 frame-N，看板按序号对上 frames.json 里的说明。
    val frames = if (input.includeFrames) {
        reportFrameParts(sources.frames, maxPartBytes, allow1080p = input.runMode == RunMode.WEBVIEW_CLOUD)
    } else {
        emptyList()
    }
    val files = linkedMapOf<String, File>()
    files["meta"] = partFile(directory, "meta").apply { writeBytes(reportMeta(sources, frames.map { it.second })) }
    files["log"] = partFile(directory, "log").apply { writeReportLog(this, sources, maxPartBytes) }
    for ((part, frame) in frames) files[part] = frame.file.copyTo(partFile(directory, part), overwrite = true)
    val manifest = files.map { (name, file) -> ReportFile(name, file.length(), sha256Hex(file)) }
    val application = reportApplication(reportFields(runId, input), manifest)
    File(directory, "application.json").writeBytes(application)
    return ReportPackage(runId, application, files)
}

/** 上报失败时用户能做的事：查网络、校时间、等一会儿、过一阵再来，或者先分享文件。 */
internal enum class ReportProblem { NETWORK, CLOCK, BUSY, LIMIT, CLOSED, OTHER }

internal sealed interface ReportOutcome {
    class Sent(val code: String, val framesSkipped: Boolean) : ReportOutcome
    class Failed(val problem: ReportProblem, val retryAfterSeconds: Long? = null, val detail: String? = null) : ReportOutcome
}

/** 服务端拒收时按用户能做的事归类。skewSeconds 是手机和服务端的时间差。 */
internal fun reportFailure(status: Int, error: String?, retryAfterSeconds: Long?, skewSeconds: Long?): ReportOutcome.Failed =
    when {
        status == 429 && error == "quota" -> ReportOutcome.Failed(ReportProblem.LIMIT, retryAfterSeconds)
        status == 429 -> ReportOutcome.Failed(ReportProblem.BUSY, retryAfterSeconds)
        status == 503 -> ReportOutcome.Failed(ReportProblem.CLOSED, retryAfterSeconds)
        status == 401 && error == "invalid_signature" && skewSeconds != null && skewSeconds > CLOCK_TOLERANCE_SECONDS ->
            ReportOutcome.Failed(ReportProblem.CLOCK)
        else -> ReportOutcome.Failed(ReportProblem.OTHER, retryAfterSeconds, error ?: "HTTP $status")
    }

private fun InputStream.readUpTo(limit: Int): String {
    val output = ByteArrayOutputStream()
    val buffer = ByteArray(8192)
    while (output.size() < limit) {
        val count = read(buffer)
        if (count < 0) break
        output.write(buffer, 0, count)
    }
    return output.toByteArray().decodeToString()
}

/** 申请编号，再把服务端要的文件逐个传上去。只在后台线程调用。 */
internal class ReportClient(
    private val base: String = REPORT_API,
    private val clock: () -> Long = System::currentTimeMillis,
) {
    private val random = SecureRandom()

    private class Reply(val status: Int, val json: Map<*, *>?, val retryAfter: Long?, val skewSeconds: Long?) {
        val error: String? get() = json?.get("error") as? String
        fun failure() = reportFailure(status, error, retryAfter, skewSeconds)
    }

    /** progress 报告已传完几个、一共几个文件。 */
    fun send(pkg: ReportPackage, install: String, secret: String, progress: (Int, Int) -> Unit = { _, _ -> }): ReportOutcome {
        try {
            var reply = apply(pkg, install, secret)
            if (reply.status == 401 && reply.error == "unknown_installation") {
                // 关了使用统计、或者还没发过统计的安装，服务端不认识，先注册一次。
                val registered = register(install, secret)
                if (registered.status != 200 && registered.status != 201) return registered.failure()
                reply = apply(pkg, install, secret)
            }
            if (reply.status != 200 && reply.status != 201) return reply.failure()
            val body = reply.json ?: return ReportOutcome.Failed(ReportProblem.OTHER, detail = "bad_response")
            val reportId = (body["report_id"] as? String)?.takeIf(reportIdPattern::matches)
            val code = body["code"] as? String
            if (reportId == null || code == null) return ReportOutcome.Failed(ReportProblem.OTHER, detail = "bad_response")
            // 同一轮再申请时服务端只要还没收到的文件；都收到了 accept 就是空的。
            val accept = (body["accept"] as? List<*>).orEmpty().filterIsInstance<String>()
            val token = body["upload_token"] as? String
            for ((index, part) in accept.withIndex()) {
                progress(index, accept.size)
                val file = pkg.files[part]
                if (file == null || token == null) return ReportOutcome.Failed(ReportProblem.OTHER, detail = "bad_response")
                val uploaded = upload(reportId, part, file, token)
                if (uploaded.status != 204) return uploaded.failure()
            }
            return ReportOutcome.Sent(code, body["frames_skipped"] == true)
        } catch (_: IOException) {
            return ReportOutcome.Failed(ReportProblem.NETWORK)
        }
    }

    private fun apply(pkg: ReportPackage, install: String, secret: String): Reply {
        val timestamp = (clock() / 1000).toString()
        val nonce = ByteArray(16).also(random::nextBytes).hex()
        return exchange(
            "POST", "/report", pkg.application, null,
            mapOf(
                "Content-Type" to "application/json",
                "X-M7A-Install" to install,
                "X-M7A-Timestamp" to timestamp,
                "X-M7A-Nonce" to nonce,
                "X-M7A-Signature" to reportSignature(secret, timestamp, nonce, pkg.application),
            ),
        )
    }

    private fun register(install: String, secret: String): Reply {
        val body = Json.encode(linkedMapOf("uuid" to install, "secret" to secret, "client_platform" to "android"))
        return exchange("POST", "/register", body.encodeToByteArray(), null, mapOf("Content-Type" to "application/json"))
    }

    private fun upload(reportId: String, part: String, file: File, token: String): Reply = exchange(
        "PUT", "/report/$reportId/$part", null, file,
        mapOf("Authorization" to "Bearer $token", "Content-Type" to partType(part)),
    )

    private fun exchange(method: String, path: String, body: ByteArray?, file: File?, headers: Map<String, String>): Reply {
        val connection = URI.create(base + path).toURL().openConnection() as HttpURLConnection
        try {
            connection.requestMethod = method
            connection.instanceFollowRedirects = false
            connection.connectTimeout = 15_000
            connection.readTimeout = 60_000
            connection.doOutput = true
            for ((name, value) in headers) connection.setRequestProperty(name, value)
            // 申请只有几 KB，整块发送，401 时才读得到服务端说的原因；只有上传文件按定长流式发送。
            if (file != null) connection.setFixedLengthStreamingMode(file.length())
            connection.outputStream.use { output ->
                if (body != null) output.write(body) else checkNotNull(file).inputStream().use { it.copyTo(output) }
            }
            val status = try {
                connection.responseCode
            } catch (error: HttpRetryException) {
                // 流式上传遇到 401（令牌失效）时 JDK 不给响应体，只留状态码。
                return Reply(error.responseCode(), null, null, null)
            }
            val text = (if (status >= 400) connection.errorStream else connection.inputStream)?.use { it.readUpTo(64 * 1024) }.orEmpty()
            val date = connection.getHeaderFieldDate("Date", 0L)
            return Reply(
                status,
                runCatching { Json.decode(text) as? Map<*, *> }.getOrNull(),
                connection.getHeaderField("Retry-After")?.trim()?.toLongOrNull(),
                if (date > 0) abs(clock() - date) / 1000 else null,
            )
        } finally {
            connection.disconnect()
        }
    }
}

/** 上报进行到哪了。record 是 RunRecord.id，界面只显示当前这一轮的状态。 */
internal sealed interface ReportState {
    data object Idle : ReportState
    data class Sending(val record: String, val done: Int, val total: Int) : ReportState
    data class Sent(val record: String, val code: String, val framesSkipped: Boolean) : ReportState
    data class Failed(val record: String, val problem: ReportProblem, val retryAfterSeconds: Long?, val detail: String?) : ReportState
}

/** 上报记录的一条：编号、对应的那一轮、任务和上报时间。 */
internal data class ReportEntry(val code: String, val record: String, val task: TaskId?, val time: Long)

internal fun encodeReportHistory(entries: List<ReportEntry>): String = Json.encode(
    entries.map { linkedMapOf("code" to it.code, "record" to it.record, "task" to it.task?.name, "time" to it.time) }
)

internal fun decodeReportHistory(text: String?): List<ReportEntry> {
    if (text == null) return emptyList()
    return runCatching {
        (Json.decode(text) as List<*>).mapNotNull { item ->
            val row = item as? Map<*, *> ?: return@mapNotNull null
            ReportEntry(
                row["code"] as? String ?: return@mapNotNull null,
                row["record"] as? String ?: return@mapNotNull null,
                TaskId.entries.firstOrNull { it.name == row["task"] },
                row["time"] as? Long ?: 0L,
            )
        }
    }.getOrDefault(emptyList())
}

/** 打好还没传完的那一份：对应哪一轮、第几次打包、当时的选项。 */
internal class PendingReport(val record: String, val attempt: Int, val frames: Boolean, val note: String, val created: Long) {
    // 预览只核对选项和时效。文件完整性仍在发送前由 loadReportPackage 校验。
    fun matches(record: String, frames: Boolean, note: String, now: Long) =
        this.record == record && this.frames == frames && this.note == note &&
            now - created < TimeUnit.HOURS.toMillis(PENDING_HOURS)
}

private fun encodePending(pending: PendingReport) = Json.encode(
    linkedMapOf(
        "record" to pending.record, "attempt" to pending.attempt, "frames" to pending.frames,
        "note" to pending.note, "created" to pending.created,
    )
)

private fun decodePending(text: String?): PendingReport? {
    if (text == null) return null
    return runCatching {
        val row = Json.decode(text) as Map<*, *>
        PendingReport(
            row["record"] as String, (row["attempt"] as Long).toInt(), row["frames"] as Boolean,
            row["note"] as String, row["created"] as Long,
        )
    }.getOrNull()
}

private fun runId(record: String, attempt: Int) = if (attempt <= 1) record else "$record-$attempt"

/** 一键上报的后台工作和上报记录。上传在自己的线程里做，不占任务线程。 */
internal class IssueReporter private constructor(context: Context) {
    private val prefs = context.getSharedPreferences("issue-reports", Context.MODE_PRIVATE)
    private val directory = File(context.filesDir, "issue-report")
    private val worker = Executors.newSingleThreadExecutor()
    private val stateData = MutableStateFlow<ReportState>(ReportState.Idle)
    private val historyData = MutableStateFlow(decodeReportHistory(prefs.getString(KEY_HISTORY, null)))

    val state: StateFlow<ReportState> = stateData.asStateFlow()
    val history: StateFlow<List<ReportEntry>> = historyData.asStateFlow()

    /** 调试构建联调本机服务端时改这里，正式版始终是 api.m7a.top。 */
    @Volatile
    var server: String = REPORT_API

    /**
     * 上传 record 这一轮，同一轮只报一次。prepare 在后台线程按给定的 run_id 把报告写进目录。
     * 选项没变时沿用上次打好的文件，服务端按 run_id 接着收；选项变了就换一个 run_id 重新打包。
     */
    fun send(
        record: String,
        task: TaskId?,
        includeFrames: Boolean,
        note: String,
        identity: () -> Pair<String, String>,
        prepare: (File, String) -> ReportPackage,
    ) {
        if (stateData.value is ReportState.Sending || historyData.value.any { it.record == record }) return
        stateData.value = ReportState.Sending(record, 0, 0)
        val base = server
        worker.execute {
            val outcome = runCatching {
                val pkg = pendingPackage(record, includeFrames, note.trim(), prepare)
                val (install, secret) = identity()
                ReportClient(base).send(pkg, install, secret) { done, total ->
                    stateData.value = ReportState.Sending(record, done, total)
                }
            }.getOrElse {
                Log.w("M7AReport", "Cannot prepare issue report", it)
                ReportOutcome.Failed(ReportProblem.OTHER, detail = "prepare")
            }
            stateData.value = when (outcome) {
                is ReportOutcome.Sent -> {
                    remember(ReportEntry(outcome.code, record, task, System.currentTimeMillis()))
                    ReportState.Sent(record, outcome.code, outcome.framesSkipped)
                }
                is ReportOutcome.Failed -> ReportState.Failed(record, outcome.problem, outcome.retryAfterSeconds, outcome.detail)
            }
        }
    }

    /** 关掉结果弹窗后回到空闲；正在上传时不动。 */
    fun dismiss() {
        stateData.update { if (it is ReportState.Sending) it else ReportState.Idle }
    }

    fun pendingReport() = decodePending(prefs.getString(KEY_PENDING, null))

    private fun pendingPackage(
        record: String,
        frames: Boolean,
        note: String,
        prepare: (File, String) -> ReportPackage,
    ): ReportPackage {
        val folder = File(directory, "pending")
        val pending = pendingReport()
        val now = System.currentTimeMillis()
        if (pending != null && pending.matches(record, frames, note, now)) {
            loadReportPackage(folder)?.takeIf { it.runId == runId(record, pending.attempt) }?.let { return it }
        }
        val attempt = if (pending != null && pending.record == record) pending.attempt + 1 else 1
        val pkg = prepare(folder, runId(record, attempt))
        check(prefs.edit().putString(KEY_PENDING, encodePending(PendingReport(record, attempt, frames, note, now))).commit())
        return pkg
    }

    private fun remember(entry: ReportEntry) {
        val updated = (listOf(entry) + historyData.value.filter { it.record != entry.record }).take(HISTORY_SIZE)
        prefs.edit().putString(KEY_HISTORY, encodeReportHistory(updated)).remove(KEY_PENDING).apply()
        historyData.value = updated
        File(directory, "pending").deleteRecursively()
    }

    companion object {
        private const val KEY_HISTORY = "history"
        private const val KEY_PENDING = "pending"

        @Volatile private var instance: IssueReporter? = null

        fun get(context: Context): IssueReporter = instance ?: synchronized(this) {
            instance ?: IssueReporter(context.applicationContext).also { instance = it }
        }
    }
}
