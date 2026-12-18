package top.m7a

import android.content.Context
import android.content.SharedPreferences

/**
 * T5 系统 WebView 兼容性检测、缓存键与结果判定。
 *
 * - 缓存键严格按「提供方、版本、Android SDK 版本、检查版本」四项绑定，任意一项变动即自动失效重测；
 * - 最低版本号门槛始终实时校验，临时或升级调高最低版本时立刻走 VERSION_TOO_LOW，不复用旧缓存；
 * - 全部纯逻辑不依赖 Android Framework，供 JVM 单元测试完整覆盖。
 */
internal const val CAPABILITY_CHECK_VERSION = 1
internal const val CAPABILITY_ORIGIN = "https://appassets.androidplatform.net"
internal const val CAPABILITY_PATH_PREFIX = "/assets/webcloud/"
internal const val CAPABILITY_URL = "$CAPABILITY_ORIGIN${CAPABILITY_PATH_PREFIX}capability_check.html"
internal const val CAPABILITY_CHANNEL_NAME = "m7capChannel"

/** 属于首次正式连接兼容确认范畴的结果码（账号/时长/排队/用户停止不计入 WebView 兼容成败）。 */
internal val WEBVIEW_FIRST_CONNECT_CODES = setOf(
    "ok",
    "webview_unsupported",
    "webview_no_frame",
    "webview_frame_failed",
    "webview_input_unresponsive",
    "webview_page_not_ready",
)

internal fun isWebViewConnectCompatibilityResult(code: String?): Boolean =
    code != null && code in WEBVIEW_FIRST_CONNECT_CODES

/** 缓存绑定键：提供方、版本、Android 版本、检查版本四项缺一不可。 */
internal data class WebViewCapabilityKey(
    val provider: String,
    val versionName: String,
    val androidSdk: Int,
    val checkVersion: Int = CAPABILITY_CHECK_VERSION,
)

/** 缓存落盘的确定态预检记录（仅存匿名技术项，不含任何账号信息）。 */
internal data class CachedCapabilityEntry(
    val key: WebViewCapabilityKey,
    val status: WebViewCheckStatus,
    val reason: String?,
    val probeDetails: Map<String, Any?>,
    val checkedAtMs: Long,
)

/** 首次正式连接确认记录（同样按 4 项环境键绑定，任一项变化即失效）。 */
internal data class CachedConnectOutcome(
    val key: WebViewCapabilityKey,
    val firstResult: String,
    val lastResult: String,
    val updatedAtMs: Long,
)

/** 最近一次网页云游戏开局结果记录（供运行日志、反馈包与一键上报诊断使用，不含任何账号信息）。 */
internal data class CachedLaunchOutcome(
    val result: String,
    val errorCode: String?,
    val updatedAtMs: Long,
)

private val BRIDGE_VERSION_PATTERN = Regex("""BRIDGE_VERSION\s*=\s*['"]([0-9A-Za-z][0-9A-Za-z._+-]{0,31})['"]""")

internal fun extractBridgeVersion(script: String?): String? {
    if (script.isNullOrBlank()) return null
    return BRIDGE_VERSION_PATTERN.find(script)?.groupValues?.getOrNull(1)?.takeIf { it.isNotBlank() }
}

/** 网页云游戏匿名诊断快照，统一供运行日志、反馈包、一键上报与使用统计复用。 */
internal data class WebViewDiagnostics(
    val provider: String? = null,
    val version: String? = null,
    val minVersion: Int = WebCloudHost.DEFAULT_MIN_WEBVIEW_VERSION,
    val bridgeVersion: String? = null,
    val checkResult: String? = null,
    val checkReason: String? = null,
    val fromCache: Boolean? = null,
    val firstConnectResult: String? = null,
    val lastConnectResult: String? = null,
    val lastLaunchResult: String? = null,
    val lastLaunchErrorCode: String? = null,
) {
    fun toMap(): Map<String, Any?> = linkedMapOf(
        "provider" to provider,
        "version" to version,
        "min_version" to minVersion,
        "bridge_version" to bridgeVersion,
        "check_result" to checkResult,
        "check_reason" to checkReason,
        "from_cache" to fromCache,
        "first_connect_result" to firstConnectResult,
        "last_connect_result" to lastConnectResult,
        "last_launch_result" to lastLaunchResult,
        "last_launch_error_code" to lastLaunchErrorCode,
    )

    fun toLogSummary(androidRelease: String, androidSdk: Int): String = buildString {
        append("网页云游戏诊断：run_mode=webview_cloud")
        append(", android=Android ").append(androidRelease).append(" (API ").append(androidSdk).append(")")
        append(", webview_provider=").append(provider ?: "未知")
        append(", webview_version=").append(version ?: "未知")
        append(", bridge_version=").append(bridgeVersion ?: "未知")
        append(", check_result=").append(checkResult ?: "unchecked")
        checkReason?.takeIf { it.isNotBlank() }?.let { append(", check_reason=").append(it) }
        firstConnectResult?.takeIf { it.isNotBlank() }?.let { append(", first_connect_result=").append(it) }
        lastLaunchResult?.takeIf { it.isNotBlank() }?.let { append(", last_launch_result=").append(it) }
        lastLaunchErrorCode?.takeIf { it.isNotBlank() }?.let { append(", last_launch_error_code=").append(it) }
    }

    /** 优先保留主快照（如历史 RunRecord 当时留存的字段），缺省项用当前快照补齐。 */
    fun fallbackTo(other: WebViewDiagnostics?): WebViewDiagnostics {
        if (other == null) return this
        return WebViewDiagnostics(
            provider = provider ?: other.provider,
            version = version ?: other.version,
            minVersion = if (minVersion > 0) minVersion else other.minVersion,
            bridgeVersion = bridgeVersion ?: other.bridgeVersion,
            checkResult = checkResult ?: other.checkResult,
            checkReason = checkReason ?: other.checkReason,
            fromCache = fromCache ?: other.fromCache,
            firstConnectResult = firstConnectResult ?: other.firstConnectResult,
            lastConnectResult = lastConnectResult ?: other.lastConnectResult,
            lastLaunchResult = lastLaunchResult ?: other.lastLaunchResult,
            lastLaunchErrorCode = lastLaunchErrorCode ?: other.lastLaunchErrorCode,
        )
    }
}

/** 完整的 WebView 兼容性检查报告，供 TaskController、Debug 通道与 T6 诊断上报复用。 */
internal data class WebViewCapabilityReport(
    val status: WebViewCheckStatus,
    val provider: String?,
    val versionName: String?,
    val majorVersion: Int?,
    val minVersion: Int,
    val androidSdk: Int,
    val checkVersion: Int = CAPABILITY_CHECK_VERSION,
    val fromCache: Boolean = false,
    val reason: String? = null,
    val probeDetails: Map<String, Any?> = emptyMap(),
    val firstConnectResult: String? = null,
    val lastConnectResult: String? = null,
) {
    fun toDiagnosticMap(): Map<String, Any?> = linkedMapOf(
        "status" to status.name,
        "provider" to provider,
        "versionName" to versionName,
        "majorVersion" to majorVersion,
        "minVersion" to minVersion,
        "androidSdk" to androidSdk,
        "checkVersion" to checkVersion,
        "fromCache" to fromCache,
        "reason" to reason,
        "probeDetails" to probeDetails,
        "firstConnectResult" to firstConnectResult,
        "lastConnectResult" to lastConnectResult,
    )
}

/** 本地空白检测页 JSON 回执的纯判定逻辑（对齐方案 §8.1 / §8.2）。 */
internal fun evaluateCapabilityProbeResult(
    probe: Map<*, *>?,
    webMessageSupported: Boolean,
): Pair<WebViewCheckStatus, String?> {
    if (!webMessageSupported) {
        return WebViewCheckStatus.UNSUPPORTED to "web_message_listener_unsupported"
    }
    if (probe == null || probe.isEmpty()) {
        return WebViewCheckStatus.INDETERMINATE to "invalid_probe_payload"
    }
    if (probe["ok"] == false) {
        val err = (probe["reason"] as? String)?.takeIf { it.isNotBlank() } ?: "probe_failed"
        return WebViewCheckStatus.INDETERMINATE to err
    }

    val requiredFlags = listOf(
        "proxy" to "missing_proxy",
        "webSocket" to "missing_websocket",
        "rtcPeerConnection" to "missing_rtc_peer_connection",
        "rtcDataChannel" to "missing_rtc_data_channel",
        "mediaStreamTrack" to "missing_media_stream_track",
        "addTransceiver" to "missing_add_transceiver",
        "h264Sdp" to "missing_h264_sdp",
        "canvas2d" to "canvas2d_failed",
    )
    for ((field, reason) in requiredFlags) {
        if (probe[field] != true) {
            return WebViewCheckStatus.UNSUPPORTED to reason
        }
    }

    return when (probe["dataChannelLoopback"] as? String) {
        "ok" -> WebViewCheckStatus.READY to null
        "timeout" -> WebViewCheckStatus.INDETERMINATE to "data_channel_loopback_timeout"
        else -> WebViewCheckStatus.UNSUPPORTED to "data_channel_loopback_failed"
    }
}

/** 规范化检测页返回的诊断字段（白名单提取，防止非预期类型或脏字段进入缓存与上报）。 */
internal fun sanitizeProbeDetails(
    probe: Map<*, *>?,
    webMessageSupported: Boolean,
    docStartScriptSupported: Boolean,
    arrayBufferSupported: Boolean,
): Map<String, Any?> {
    val out = LinkedHashMap<String, Any?>()
    out["webMessageListener"] = webMessageSupported
    out["documentStartScript"] = docStartScriptSupported
    out["webMessageArrayBuffer"] = arrayBufferSupported
    if (probe != null) {
        val boolKeys = listOf(
            "proxy", "webSocket", "rtcPeerConnection", "rtcDataChannel",
            "mediaStreamTrack", "addTransceiver", "h264Sdp", "h265Sdp",
            "canvas2d", "videoDecoder", "encodedStreams",
        )
        for (key in boolKeys) {
            (probe[key] as? Boolean)?.let { out[key] = it }
        }
        val strKeys = listOf("dataChannelLoopback", "h264Error", "dataChannelError", "canvasError")
        for (key in strKeys) {
            (probe[key] as? String)?.takeIf { it.isNotBlank() }?.let { out[key] = it.take(120) }
        }
        (probe["elapsedMs"] as? Number)?.let { out["elapsedMs"] = it.toLong() }
    }
    return out
}

/** 轻量键值存储抽象，便于 SharedPreferences 生产实现与内存单元测试共享同一缓存逻辑。 */
internal interface WebViewCapabilityStore {
    fun getString(key: String): String?
    fun putString(key: String, value: String?)
    fun clear()
}

internal class SharedPreferencesCapabilityStore(
    private val prefs: SharedPreferences,
) : WebViewCapabilityStore {
    override fun getString(key: String): String? = prefs.getString(key, null)

    override fun putString(key: String, value: String?) {
        val editor = prefs.edit()
        if (value == null) editor.remove(key) else editor.putString(key, value)
        editor.apply()
    }

    override fun clear() {
        prefs.edit().clear().apply()
    }

    companion object {
        private const val PREFS_NAME = "webview-capability-cache"

        fun create(context: Context): SharedPreferencesCapabilityStore =
            SharedPreferencesCapabilityStore(context.getSharedPreferences(PREFS_NAME, Context.MODE_PRIVATE))
    }
}

/**
 * 按 (provider, versionName, androidSdk, checkVersion) 缓存预检与首次连接确认结果。
 */
internal class WebViewCapabilityCache(
    private val store: WebViewCapabilityStore,
    private val nowMs: () -> Long = { System.currentTimeMillis() },
) {
    private val lock = Any()

    fun readCheck(key: WebViewCapabilityKey): CachedCapabilityEntry? = synchronized(lock) {
        val raw = store.getString(KEY_CHECK) ?: return null
        val map = runCatching { Json.decode(raw) as? Map<*, *> }.getOrNull() ?: return null
        val savedKey = decodeKey(map) ?: return null
        if (savedKey != key) return null
        val statusName = map["status"] as? String ?: return null
        val status = WebViewCheckStatus.entries.firstOrNull { it.name == statusName } ?: return null
        // 仅复用确定态（READY / UNSUPPORTED）；INDETERMINATE 每次允许重新检测。
        if (status != WebViewCheckStatus.READY && status != WebViewCheckStatus.UNSUPPORTED) return null
        val details = decodeDetails(map["probeDetails"])
        val reason = (map["reason"] as? String)?.takeIf { it.isNotBlank() }
        val checkedAt = (map["checkedAtMs"] as? Number)?.toLong() ?: 0L
        CachedCapabilityEntry(savedKey, status, reason, details, checkedAt)
    }

    fun writeCheck(
        key: WebViewCapabilityKey,
        status: WebViewCheckStatus,
        reason: String?,
        probeDetails: Map<String, Any?>,
    ) = synchronized(lock) {
        if (status != WebViewCheckStatus.READY && status != WebViewCheckStatus.UNSUPPORTED) return
        val payload = linkedMapOf<String, Any?>(
            "provider" to key.provider,
            "versionName" to key.versionName,
            "androidSdk" to key.androidSdk,
            "checkVersion" to key.checkVersion,
            "status" to status.name,
            "reason" to reason,
            "probeDetails" to probeDetails,
            "checkedAtMs" to nowMs(),
        )
        store.putString(KEY_CHECK, Json.encode(payload))
    }

    fun readConnectOutcome(key: WebViewCapabilityKey): CachedConnectOutcome? = synchronized(lock) {
        val raw = store.getString(KEY_CONNECT) ?: return null
        val map = runCatching { Json.decode(raw) as? Map<*, *> }.getOrNull() ?: return null
        val savedKey = decodeKey(map) ?: return null
        if (savedKey != key) return null
        val firstResult = (map["firstResult"] as? String)?.takeIf { it.isNotBlank() } ?: return null
        val lastResult = (map["lastResult"] as? String)?.takeIf { it.isNotBlank() } ?: firstResult
        val updatedAt = (map["updatedAtMs"] as? Number)?.toLong() ?: 0L
        CachedConnectOutcome(savedKey, firstResult, lastResult, updatedAt)
    }

    /**
     * 记录当前 WebView 环境的开局/首连确认结果：
     * - 仅记录兼容/开局类结果码（ok / webview_unsupported / webview_no_frame / webview_frame_failed / webview_input_unresponsive / webview_page_not_ready）；
     * - 一旦该环境已验证过 "ok"，不因后续偶发网络超时覆盖掉已确认的 firstResult="ok"，但 lastResult 仍更新为最近一次结果。
     */
    fun recordConnectOutcome(key: WebViewCapabilityKey, resultCode: String): CachedConnectOutcome? = synchronized(lock) {
        if (!isWebViewConnectCompatibilityResult(resultCode)) return null
        val existing = readConnectOutcome(key)
        val nextFirst = when {
            existing == null -> resultCode
            existing.firstResult == "ok" -> "ok"
            resultCode == "ok" -> "ok"
            else -> resultCode
        }
        val ts = nowMs()
        val payload = linkedMapOf<String, Any?>(
            "provider" to key.provider,
            "versionName" to key.versionName,
            "androidSdk" to key.androidSdk,
            "checkVersion" to key.checkVersion,
            "firstResult" to nextFirst,
            "lastResult" to resultCode,
            "updatedAtMs" to ts,
        )
        store.putString(KEY_CONNECT, Json.encode(payload))
        CachedConnectOutcome(key, nextFirst, resultCode, ts)
    }

    fun readLaunchOutcome(): CachedLaunchOutcome? = synchronized(lock) {
        val raw = store.getString(KEY_LAST_LAUNCH) ?: return null
        val map = runCatching { Json.decode(raw) as? Map<*, *> }.getOrNull() ?: return null
        val result = (map["result"] as? String)?.trim()?.takeIf { it.isNotEmpty() } ?: return null
        val errorCode = (map["errorCode"] as? String)?.trim()?.takeIf { it.isNotEmpty() }
        val updatedAt = (map["updatedAtMs"] as? Number)?.toLong() ?: 0L
        CachedLaunchOutcome(result, errorCode, updatedAt)
    }

    fun recordLaunchOutcome(result: String, errorCode: String?): CachedLaunchOutcome? = synchronized(lock) {
        val normalizedResult = result.trim().take(64)
        if (normalizedResult.isEmpty()) return null
        val normalizedError = errorCode?.trim()?.take(64)?.takeIf { it.isNotEmpty() }
        val ts = nowMs()
        val payload = linkedMapOf<String, Any?>(
            "result" to normalizedResult,
            "errorCode" to normalizedError,
            "updatedAtMs" to ts,
        )
        store.putString(KEY_LAST_LAUNCH, Json.encode(payload))
        CachedLaunchOutcome(normalizedResult, normalizedError, ts)
    }

    fun clear() = synchronized(lock) {
        store.clear()
    }

    private fun decodeKey(map: Map<*, *>): WebViewCapabilityKey? {
        val provider = map["provider"] as? String ?: return null
        val versionName = map["versionName"] as? String ?: return null
        val androidSdk = (map["androidSdk"] as? Number)?.toInt() ?: return null
        val checkVersion = (map["checkVersion"] as? Number)?.toInt() ?: return null
        return WebViewCapabilityKey(provider, versionName, androidSdk, checkVersion)
    }

    private fun decodeDetails(raw: Any?): Map<String, Any?> {
        val map = raw as? Map<*, *> ?: return emptyMap()
        val out = LinkedHashMap<String, Any?>()
        for ((k, v) in map) {
            if (k is String) out[k] = v
        }
        return out
    }

    companion object {
        private const val KEY_CHECK = "cached_check_v1"
        private const val KEY_CONNECT = "first_connect_v1"
        private const val KEY_LAST_LAUNCH = "last_launch_v1"
    }
}

/**
 * 同步快速预检决策（不启动检测 WebView）：
 * 1. 先实时校验 WebView 包版本与 minVersion（低于下限直接返回 VERSION_TOO_LOW，绝不误用旧缓存）；
 * 2. 再校验 WEB_MESSAGE_LISTENER 宿主特性；
 * 3. 再查询 4 维键缓存（force=true 时跳过缓存）；
 * 4. 未命中缓存返回 UNCHECKED，提示工作线程运行本地空白能力检测页。
 */
internal fun evaluateQuickWebViewCheck(
    pkg: WebViewPackageInfo,
    minVersion: Int,
    androidSdk: Int,
    webMessageSupported: Boolean,
    cache: WebViewCapabilityCache,
    force: Boolean = false,
    checkVersion: Int = CAPABILITY_CHECK_VERSION,
): WebViewCapabilityReport {
    val major = pkg.majorVersion
    val key = if (!pkg.versionName.isNullOrBlank()) {
        WebViewCapabilityKey(pkg.provider.orEmpty(), pkg.versionName, androidSdk, checkVersion)
    } else null
    val connect = key?.let { cache.readConnectOutcome(it) }

    if (major == null) {
        return WebViewCapabilityReport(
            status = WebViewCheckStatus.INDETERMINATE,
            provider = pkg.provider,
            versionName = pkg.versionName,
            majorVersion = null,
            minVersion = minVersion,
            androidSdk = androidSdk,
            checkVersion = checkVersion,
            fromCache = false,
            reason = "webview_package_unavailable",
            firstConnectResult = connect?.firstResult,
            lastConnectResult = connect?.lastResult,
        )
    }
    if (major < minVersion) {
        return WebViewCapabilityReport(
            status = WebViewCheckStatus.VERSION_TOO_LOW,
            provider = pkg.provider,
            versionName = pkg.versionName,
            majorVersion = major,
            minVersion = minVersion,
            androidSdk = androidSdk,
            checkVersion = checkVersion,
            fromCache = false,
            reason = "version_too_low",
            firstConnectResult = connect?.firstResult,
            lastConnectResult = connect?.lastResult,
        )
    }
    if (!webMessageSupported) {
        return WebViewCapabilityReport(
            status = WebViewCheckStatus.UNSUPPORTED,
            provider = pkg.provider,
            versionName = pkg.versionName,
            majorVersion = major,
            minVersion = minVersion,
            androidSdk = androidSdk,
            checkVersion = checkVersion,
            fromCache = false,
            reason = "web_message_listener_unsupported",
            probeDetails = mapOf("webMessageListener" to false),
            firstConnectResult = connect?.firstResult,
            lastConnectResult = connect?.lastResult,
        )
    }
    if (!force && key != null) {
        val cached = cache.readCheck(key)
        if (cached != null) {
            return WebViewCapabilityReport(
                status = cached.status,
                provider = pkg.provider,
                versionName = pkg.versionName,
                majorVersion = major,
                minVersion = minVersion,
                androidSdk = androidSdk,
                checkVersion = checkVersion,
                fromCache = true,
                reason = cached.reason,
                probeDetails = cached.probeDetails,
                firstConnectResult = connect?.firstResult,
                lastConnectResult = connect?.lastResult,
            )
        }
    }
    return WebViewCapabilityReport(
        status = WebViewCheckStatus.UNCHECKED,
        provider = pkg.provider,
        versionName = pkg.versionName,
        majorVersion = major,
        minVersion = minVersion,
        androidSdk = androidSdk,
        checkVersion = checkVersion,
        fromCache = false,
        reason = null,
        firstConnectResult = connect?.firstResult,
        lastConnectResult = connect?.lastResult,
    )
}
