package top.m7a

import android.app.Activity
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.MutableContextWrapper
import android.graphics.Bitmap
import android.graphics.Color
import android.graphics.Rect
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.Looper
import android.os.Message
import android.os.SystemClock
import android.util.Log
import android.view.InputDevice
import android.view.KeyEvent
import android.view.MotionEvent
import android.view.PixelCopy
import android.view.View
import android.view.ViewGroup
import android.webkit.ConsoleMessage
import android.webkit.CookieManager
import android.webkit.RenderProcessGoneDetail
import android.webkit.WebChromeClient
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebResourceResponse
import android.webkit.WebSettings
import android.webkit.WebStorage
import android.webkit.WebView
import android.webkit.WebViewClient
import android.webkit.WebViewDatabase
import android.widget.Button
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.TextView
import androidx.webkit.WebMessageCompat
import androidx.webkit.WebViewAssetLoader
import androidx.webkit.WebViewCompat
import androidx.webkit.WebViewFeature
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.lang.ref.WeakReference
import java.net.URI
import java.nio.ByteBuffer
import java.util.ArrayDeque
import java.util.Base64
import java.util.Locale
import java.util.concurrent.CompletableFuture
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.Executors
import java.util.concurrent.TimeUnit
import java.util.concurrent.TimeoutException
import java.util.concurrent.atomic.AtomicInteger
import java.util.concurrent.atomic.AtomicLong
import kotlin.math.abs
import kotlin.math.floor
import kotlin.math.roundToInt

/**
 * 网页云游戏单帧抓取结果，供 Python 经 Chaquopy 直接读取二进制字节（零 Base64 往返）。
 */
data class WebFrameResult(
    @JvmField val ok: Boolean,
    @JvmField val bytes: ByteArray?,
    @JvmField val format: String,
    @JvmField val width: Int,
    @JvmField val height: Int,
    @JvmField val sourceWidth: Int,
    @JvmField val sourceHeight: Int,
    @JvmField val frameSeq: Long,
    @JvmField val elapsedMs: Long,
    @JvmField val errorCode: String?,
    @JvmField val errorMessage: String?,
) {
    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is WebFrameResult) return false
        return ok == other.ok &&
            bytes.contentEquals(other.bytes) &&
            format == other.format &&
            width == other.width &&
            height == other.height &&
            sourceWidth == other.sourceWidth &&
            sourceHeight == other.sourceHeight &&
            frameSeq == other.frameSeq &&
            elapsedMs == other.elapsedMs &&
            errorCode == other.errorCode &&
            errorMessage == other.errorMessage
    }

    override fun hashCode(): Int {
        var result = ok.hashCode()
        result = 31 * result + (bytes?.contentHashCode() ?: 0)
        result = 31 * result + format.hashCode()
        result = 31 * result + width
        result = 31 * result + height
        result = 31 * result + sourceWidth
        result = 31 * result + sourceHeight
        result = 31 * result + frameSeq.hashCode()
        result = 31 * result + elapsedMs.hashCode()
        result = 31 * result + (errorCode?.hashCode() ?: 0)
        result = 31 * result + (errorMessage?.hashCode() ?: 0)
        return result
    }

    companion object {
        fun error(code: String, message: String, elapsedMs: Long = 0L): WebFrameResult = WebFrameResult(
            ok = false,
            bytes = null,
            format = "",
            width = 0,
            height = 0,
            sourceWidth = 0,
            sourceHeight = 0,
            frameSeq = 0L,
            elapsedMs = elapsedMs,
            errorCode = code,
            errorMessage = message,
        )
    }
}

internal enum class NavigationPolicy { ALLOW_IN_WEBVIEW, OPEN_EXTERNAL_BROWSER, BLOCK }

internal data class WebViewPackageInfo(
    val provider: String?,
    val versionName: String?,
    val majorVersion: Int?,
)

internal data class WebViewVersionCheckResult(
    val status: WebViewCheckStatus,
    val provider: String?,
    val versionName: String?,
    val majorVersion: Int?,
)

private val ALLOWED_IN_APP_DOMAINS = setOf(
    "mihoyo.com",
    "miyoushe.com",
    "mihoyogift.com",
    "mihoyocdn.com",
    "bhsr.com",
    "geetest.com",
    "gtimg.com",
    "captcha.qq.com",
    "captcha.qcloud.com",
)

internal fun classifyNavigationUrl(url: String?): NavigationPolicy {
    val trimmed = url?.trim() ?: return NavigationPolicy.BLOCK
    if (trimmed.isEmpty()) return NavigationPolicy.BLOCK
    if (trimmed.equals("about:blank", ignoreCase = true)) return NavigationPolicy.ALLOW_IN_WEBVIEW
    val parsed = runCatching { URI(trimmed) }.getOrNull() ?: return NavigationPolicy.BLOCK
    val scheme = parsed.scheme?.lowercase() ?: return NavigationPolicy.BLOCK
    if (scheme != "http" && scheme != "https") return NavigationPolicy.BLOCK
    val host = parsed.host?.lowercase()?.trimEnd('.') ?: return NavigationPolicy.BLOCK
    if (host.isEmpty()) return NavigationPolicy.BLOCK
    val allowed = ALLOWED_IN_APP_DOMAINS.any { domain -> host == domain || host.endsWith(".$domain") }
    return if (allowed) NavigationPolicy.ALLOW_IN_WEBVIEW else NavigationPolicy.OPEN_EXTERNAL_BROWSER
}

internal fun isOfficialCloudHost(url: String?): Boolean {
    val trimmed = url?.trim() ?: return false
    val parsed = runCatching { URI(trimmed) }.getOrNull() ?: return false
    val scheme = parsed.scheme?.lowercase() ?: return false
    val host = parsed.host?.lowercase()?.trimEnd('.') ?: return false
    return scheme == "https" && host == "sr.mihoyo.com"
}

/**
 * 仅当真实 DOM location.href 属于官方云游戏域名且当前主帧未处于加载失败状态时，才允许判定页面就绪或注入 bridge。
 * Android WebView 在离线/DNS 失败时 WebView.getUrl() 仍保留原 https://sr.mihoyo.com/...，
 * 但 DOM location.href 会变成 chrome-error://chromewebdata/，必须据此识破错误页并触发重载。
 */
internal fun isOfficialDomHrefReady(href: String?, mainFrameLoadFailed: Boolean): Boolean =
    !mainFrameLoadFailed && isOfficialCloudHost(href)

internal fun isChromeErrorHref(href: String?): Boolean =
    href?.trim()?.startsWith("chrome-error://", ignoreCase = true) == true

/** 仅标准 Google/AOSP/Chrome 发行包的 versionName 首段对应 Chromium 主版本号；厂商定制包常使用独立外壳版本号（如荣耀 1.0.2.300、华为 14.0.0.331）。 */
private val STANDARD_CHROMIUM_WEBVIEW_PACKAGES = setOf(
    "com.google.android.webview",
    "com.google.android.webview.beta",
    "com.google.android.webview.dev",
    "com.google.android.webview.canary",
    "com.google.android.webview.debug",
    "com.android.webview",
    "com.android.chrome",
    "com.chrome.beta",
    "com.chrome.dev",
    "com.chrome.canary",
)

/** Android Chromium WebView 历史最低主版本号，用于排除被 ROM 改写成系统号（如 14.0、1.0）的误判。 */
internal const val MIN_PLAUSIBLE_CHROMIUM_MAJOR = 37

private val CHROME_UA_MAJOR_PATTERN = Regex("""(?:^|[\s(])Chrome/(\d+)(?:\.\d+)*""", RegexOption.IGNORE_CASE)

internal fun isStandardChromiumWebViewPackage(provider: String?): Boolean {
    val normalized = provider?.trim()?.lowercase(Locale.ROOT) ?: return false
    return normalized in STANDARD_CHROMIUM_WEBVIEW_PACKAGES
}

internal fun parseWebViewMajorVersion(versionName: String?): Int? {
    val head = versionName?.trim()?.substringBefore('.') ?: return null
    return head.toIntOrNull()?.takeIf { it > 0 }
}

internal fun parseChromeMajorFromUserAgent(userAgent: String?): Int? {
    if (userAgent.isNullOrBlank()) return null
    val major = CHROME_UA_MAJOR_PATTERN.find(userAgent)?.groupValues?.getOrNull(1)?.toIntOrNull() ?: return null
    return major.takeIf { it >= MIN_PLAUSIBLE_CHROMIUM_MAJOR }
}

/**
 * 解析系统 WebView 真实的 Chromium 内核主版本号：
 * 1. 优先取默认 User-Agent 中的 Chrome/<major>（荣耀、华为等厂商定制 WebView 的真实内核版本只能从这里拿到）；
 * 2. 拿不到 UA 时，仅对标准 Google/AOSP/Chrome 包（或未传包名的兼容路径）且首段 >= 37 时回退取 versionName 首段；
 * 3. 非标准厂商包的壳版本号（如荣耀 1.0.2.300、华为 14.0.0.331）绝不当作 Chromium 主版本号。
 */
internal fun resolveWebViewMajorVersion(
    provider: String?,
    versionName: String?,
    userAgent: String? = null,
): Int? {
    parseChromeMajorFromUserAgent(userAgent)?.let { return it }
    if (!provider.isNullOrBlank() && !isStandardChromiumWebViewPackage(provider)) {
        return null
    }
    return parseWebViewMajorVersion(versionName)?.takeIf { it >= MIN_PLAUSIBLE_CHROMIUM_MAJOR }
}

internal fun evaluateWebViewCompatibility(
    versionName: String?,
    minVersion: Int,
    webMessageSupported: Boolean,
    provider: String? = null,
    userAgent: String? = null,
): WebViewCheckStatus {
    val major = resolveWebViewMajorVersion(provider, versionName, userAgent) ?: return WebViewCheckStatus.INDETERMINATE
    if (major < minVersion) return WebViewCheckStatus.VERSION_TOO_LOW
    if (!webMessageSupported) return WebViewCheckStatus.UNSUPPORTED
    return WebViewCheckStatus.READY
}

internal fun uaForViewportMode(mode: String, chromeMajor: Int?): String {
    val major = (chromeMajor ?: 131).coerceAtLeast(WebCloudHost.DEFAULT_MIN_WEBVIEW_VERSION)
    return if (mode == WebCloudHost.MODE_LOGIN_PORTRAIT) {
        "Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/$major.0.0.0 Mobile Safari/537.36"
    } else {
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/$major.0.0.0 Safari/537.36"
    }
}

internal fun defaultUrlForViewportMode(mode: String): String =
    if (mode == WebCloudHost.MODE_LOGIN_PORTRAIT) {
        WebCloudHost.OFFICIAL_MOBILE_URL
    } else {
        WebCloudHost.OFFICIAL_URL
    }

/** WebView 的排版尺寸和显示时的缩放比例。 */
internal data class GameViewSize(val width: Int, val height: Int, val scale: Float)

/**
 * 运行画面里 WebView 怎么摆：游戏模式按 16:9 放进承载区域。
 * 网页最小只能缩到 0.1 倍，1920 宽的整页要放得下，WebView 至少得有 192dp 宽；
 * 承载区域比 minWidthPx 还窄时（运行画面的小窗），按 minWidthPx 排版、再整体缩小显示，看到的仍是一整页。
 */
internal fun gameViewSize(availWidth: Int, availHeight: Int, minWidthPx: Int, aspect16x9: Boolean): GameViewSize {
    if (!aspect16x9) return GameViewSize(availWidth.coerceAtLeast(1), availHeight.coerceAtLeast(1), 1f)
    val width = minOf(availWidth, (availHeight * 16.0 / 9.0).roundToInt()).coerceAtLeast(1)
    val height = (width * 9.0 / 16.0).roundToInt().coerceAtLeast(1)
    if (width >= minWidthPx) return GameViewSize(width, height, 1f)
    return GameViewSize(minWidthPx, (minWidthPx * 9.0 / 16.0).roundToInt(), width.toFloat() / minWidthPx)
}

/**
 * 游戏模式的 viewport：按 1920×1080 排版，初始、最小、最大缩放都定成刚好铺满 WebView 宽度的值。
 * 只写 width 时最小只缩到 0.25 倍，竖屏首页的运行画面只能显示左上角一块。还不知道宽度时只写排版尺寸。
 */
internal fun gameViewportContent(widthPx: Int, density: Float): String {
    if (widthPx <= 0 || density <= 0f) return "width=1920,height=1080"
    val fit = String.format(Locale.ROOT, "%.6f", widthPx / density / 1920.0)
    return "width=1920,height=1080,initial-scale=$fit,minimum-scale=$fit,maximum-scale=$fit"
}

internal fun normalizeCrop(left: Double, top: Double, width: Double, height: Double): DoubleArray? {
    if (!left.isFinite() || !top.isFinite() || !width.isFinite() || !height.isFinite()) return null
    val l = left.coerceIn(0.0, 1.0)
    val t = top.coerceIn(0.0, 1.0)
    val w = width.coerceIn(0.0, 1.0 - l)
    val h = height.coerceIn(0.0, 1.0 - t)
    if (w <= 0.0 || h <= 0.0) return null
    return doubleArrayOf(l, t, w, h)
}

internal fun keyCodeForName(key: String): Int? {
    val normalized = key.trim().lowercase()
    if (normalized.isEmpty()) return null
    return when (normalized) {
        "esc", "escape" -> KeyEvent.KEYCODE_ESCAPE
        "space", " " -> KeyEvent.KEYCODE_SPACE
        "enter", "return" -> KeyEvent.KEYCODE_ENTER
        "tab" -> KeyEvent.KEYCODE_TAB
        "backspace" -> KeyEvent.KEYCODE_DEL
        "delete", "del" -> KeyEvent.KEYCODE_FORWARD_DEL
        "shift", "lshift", "shiftleft" -> KeyEvent.KEYCODE_SHIFT_LEFT
        "rshift", "shiftright" -> KeyEvent.KEYCODE_SHIFT_RIGHT
        "ctrl", "control", "lctrl", "controlleft" -> KeyEvent.KEYCODE_CTRL_LEFT
        "rctrl", "controlright" -> KeyEvent.KEYCODE_CTRL_RIGHT
        "alt", "lalt", "altleft" -> KeyEvent.KEYCODE_ALT_LEFT
        "ralt", "altright" -> KeyEvent.KEYCODE_ALT_RIGHT
        "up", "arrowup" -> KeyEvent.KEYCODE_DPAD_UP
        "down", "arrowdown" -> KeyEvent.KEYCODE_DPAD_DOWN
        "left", "arrowleft" -> KeyEvent.KEYCODE_DPAD_LEFT
        "right", "arrowright" -> KeyEvent.KEYCODE_DPAD_RIGHT
        "`", "~", "grave" -> KeyEvent.KEYCODE_GRAVE
        "-", "minus" -> KeyEvent.KEYCODE_MINUS
        "=", "equals" -> KeyEvent.KEYCODE_EQUALS
        "[", "bracketleft" -> KeyEvent.KEYCODE_LEFT_BRACKET
        "]", "bracketright" -> KeyEvent.KEYCODE_RIGHT_BRACKET
        ",", "comma" -> KeyEvent.KEYCODE_COMMA
        ".", "period" -> KeyEvent.KEYCODE_PERIOD
        "/", "slash" -> KeyEvent.KEYCODE_SLASH
        else -> when {
            normalized.length == 1 && normalized[0] in 'a'..'z' -> KeyEvent.KEYCODE_A + (normalized[0] - 'a')
            normalized.length == 1 && normalized[0] in '0'..'9' -> KeyEvent.KEYCODE_0 + (normalized[0] - '0')
            normalized.startsWith("f") && normalized.length in 2..3 -> {
                val n = normalized.substring(1).toIntOrNull()
                if (n != null && n in 1..12) KeyEvent.KEYCODE_F1 + (n - 1) else null
            }
            else -> null
        }
    }
}

/** 将 Android KeyEvent.KEYCODE_* 映射到 Linux evdev 扫描码，使 Chromium WebView 正确生成 KeyboardEvent.code 与 location。 */
internal fun scanCodeForKeyCode(keyCode: Int): Int = when (keyCode) {
    KeyEvent.KEYCODE_ESCAPE -> 1
    KeyEvent.KEYCODE_1 -> 2
    KeyEvent.KEYCODE_2 -> 3
    KeyEvent.KEYCODE_3 -> 4
    KeyEvent.KEYCODE_4 -> 5
    KeyEvent.KEYCODE_5 -> 6
    KeyEvent.KEYCODE_6 -> 7
    KeyEvent.KEYCODE_7 -> 8
    KeyEvent.KEYCODE_8 -> 9
    KeyEvent.KEYCODE_9 -> 10
    KeyEvent.KEYCODE_0 -> 11
    KeyEvent.KEYCODE_MINUS -> 12
    KeyEvent.KEYCODE_EQUALS -> 13
    KeyEvent.KEYCODE_DEL -> 14
    KeyEvent.KEYCODE_TAB -> 15
    KeyEvent.KEYCODE_Q -> 16
    KeyEvent.KEYCODE_W -> 17
    KeyEvent.KEYCODE_E -> 18
    KeyEvent.KEYCODE_R -> 19
    KeyEvent.KEYCODE_T -> 20
    KeyEvent.KEYCODE_Y -> 21
    KeyEvent.KEYCODE_U -> 22
    KeyEvent.KEYCODE_I -> 23
    KeyEvent.KEYCODE_O -> 24
    KeyEvent.KEYCODE_P -> 25
    KeyEvent.KEYCODE_LEFT_BRACKET -> 26
    KeyEvent.KEYCODE_RIGHT_BRACKET -> 27
    KeyEvent.KEYCODE_ENTER -> 28
    KeyEvent.KEYCODE_CTRL_LEFT -> 29
    KeyEvent.KEYCODE_A -> 30
    KeyEvent.KEYCODE_S -> 31
    KeyEvent.KEYCODE_D -> 32
    KeyEvent.KEYCODE_F -> 33
    KeyEvent.KEYCODE_G -> 34
    KeyEvent.KEYCODE_H -> 35
    KeyEvent.KEYCODE_J -> 36
    KeyEvent.KEYCODE_K -> 37
    KeyEvent.KEYCODE_L -> 38
    KeyEvent.KEYCODE_GRAVE -> 41
    KeyEvent.KEYCODE_SHIFT_LEFT -> 42
    KeyEvent.KEYCODE_Z -> 44
    KeyEvent.KEYCODE_X -> 45
    KeyEvent.KEYCODE_C -> 46
    KeyEvent.KEYCODE_V -> 47
    KeyEvent.KEYCODE_B -> 48
    KeyEvent.KEYCODE_N -> 49
    KeyEvent.KEYCODE_M -> 50
    KeyEvent.KEYCODE_COMMA -> 51
    KeyEvent.KEYCODE_PERIOD -> 52
    KeyEvent.KEYCODE_SLASH -> 53
    KeyEvent.KEYCODE_SHIFT_RIGHT -> 54
    KeyEvent.KEYCODE_ALT_LEFT -> 56
    KeyEvent.KEYCODE_SPACE -> 57
    KeyEvent.KEYCODE_F1 -> 59
    KeyEvent.KEYCODE_F2 -> 60
    KeyEvent.KEYCODE_F3 -> 61
    KeyEvent.KEYCODE_F4 -> 62
    KeyEvent.KEYCODE_F5 -> 63
    KeyEvent.KEYCODE_F6 -> 64
    KeyEvent.KEYCODE_F7 -> 65
    KeyEvent.KEYCODE_F8 -> 66
    KeyEvent.KEYCODE_F9 -> 67
    KeyEvent.KEYCODE_F10 -> 68
    KeyEvent.KEYCODE_F11 -> 87
    KeyEvent.KEYCODE_F12 -> 88
    KeyEvent.KEYCODE_CTRL_RIGHT -> 97
    KeyEvent.KEYCODE_ALT_RIGHT -> 100
    KeyEvent.KEYCODE_DPAD_UP -> 103
    KeyEvent.KEYCODE_DPAD_LEFT -> 105
    KeyEvent.KEYCODE_DPAD_RIGHT -> 106
    KeyEvent.KEYCODE_DPAD_DOWN -> 108
    KeyEvent.KEYCODE_FORWARD_DEL -> 111
    else -> 0
}

/** 由当前按住的原生按键集合计算 Android KeyEvent.metaState。 */
internal fun metaStateForHeldKeys(heldKeys: Set<Int>): Int {
    var meta = 0
    if (KeyEvent.KEYCODE_SHIFT_LEFT in heldKeys) meta = meta or KeyEvent.META_SHIFT_ON or KeyEvent.META_SHIFT_LEFT_ON
    if (KeyEvent.KEYCODE_SHIFT_RIGHT in heldKeys) meta = meta or KeyEvent.META_SHIFT_ON or KeyEvent.META_SHIFT_RIGHT_ON
    if (KeyEvent.KEYCODE_CTRL_LEFT in heldKeys) meta = meta or KeyEvent.META_CTRL_ON or KeyEvent.META_CTRL_LEFT_ON
    if (KeyEvent.KEYCODE_CTRL_RIGHT in heldKeys) meta = meta or KeyEvent.META_CTRL_ON or KeyEvent.META_CTRL_RIGHT_ON
    if (KeyEvent.KEYCODE_ALT_LEFT in heldKeys) meta = meta or KeyEvent.META_ALT_ON or KeyEvent.META_ALT_LEFT_ON
    if (KeyEvent.KEYCODE_ALT_RIGHT in heldKeys) meta = meta or KeyEvent.META_ALT_ON or KeyEvent.META_ALT_RIGHT_ON
    return meta
}

internal fun decodeDataUrlBytes(dataUrl: String): Pair<String, ByteArray>? {
    val comma = dataUrl.indexOf(',')
    if (comma < 0) return null
    val header = dataUrl.substring(0, comma).lowercase()
    val format = when {
        "image/jpeg" in header || "image/jpg" in header -> "jpeg"
        "image/png" in header -> "png"
        "image/webp" in header -> "webp"
        else -> ""
    }
    val payload = dataUrl.substring(comma + 1).replace("\r", "").replace("\n", "").trim()
    if (payload.isEmpty()) return null
    val decoded = runCatching { Base64.getDecoder().decode(payload) }.getOrNull() ?: return null
    if (decoded.isEmpty()) return null
    return format to decoded
}

/** 兼容 API 29+ 的流全量读取，不使用 API 33 专属的 readAllBytes/readNBytes。 */
internal fun readStreamBytesCompat(input: InputStream, maxBytes: Int = Int.MAX_VALUE): ByteArray {
    val out = ByteArrayOutputStream()
    val buf = ByteArray(8192)
    var total = 0
    while (true) {
        val n = input.read(buf)
        if (n < 0) break
        total += n
        if (total > maxBytes) throw IOException("stream exceeded limit $maxBytes")
        out.write(buf, 0, n)
    }
    return out.toByteArray()
}

internal fun sanitizeEvalExpression(expression: String): String =
    expression.trim().trimEnd(';').trim()

internal fun isProbeQueuing(probeJson: String): Boolean {
    val root = runCatching { Json.decode(probeJson) as? Map<*, *> }.getOrNull() ?: return false
    if (root["ok"] != true) return false
    if (root["entryState"] as? String == "in_queue") return true
    val queue = root["queue"] as? Map<*, *>
    return queue?.get("queuing") == true
}

internal fun isProbeDisconnected(probeJson: String): Boolean {
    val root = runCatching { Json.decode(probeJson) as? Map<*, *> }.getOrNull() ?: return false
    if (root["ok"] != true) return false
    val entryState = root["entryState"] as? String
    if (entryState == "game_running" || entryState == "game_loading" || entryState == "in_queue") return false
    val queue = root["queue"] as? Map<*, *>
    if (queue?.get("queuing") == true) return false
    val player = root["player"] as? Map<*, *>
    if (player != null) {
        val connected = player["connected"] as? Boolean
        val started = player["started"] as? Boolean
        val eventLayer = player["pcEventLayer"] as? Boolean
        return connected != true && started != true && eventLayer != true
    }
    val topConnected = root["connected"] as? Boolean
    val topStarted = root["started"] as? Boolean
    return topConnected != true && topStarted != true
}

internal fun isProbeLoggedIn(probeJson: String): Boolean? {
    val root = runCatching { Json.decode(probeJson) as? Map<*, *> }.getOrNull() ?: return null
    if (root["ok"] != true) return null
    val loggedIn = root["loggedIn"] as? Boolean
    if (loggedIn != null) return loggedIn
    return when (root["entryState"] as? String) {
        "signed_in_lobby", "select_queue", "in_queue", "game_loading", "game_running" -> true
        "login", "lobby" -> false
        else -> null
    }
}

/**
 * 协调 `m7frameChannel`（WebMessageListener）的字符串帧、错误回执与两段式 RGBA ArrayBuffer 帧匹配。
 * 与 Android WebView API 解耦，便于纯 JVM 单元测试覆盖超时、代际清理与协议边界。
 */
internal class FrameChannelCoordinator {
    internal data class FrameMeta(
        val reqId: Long,
        val format: String,
        val width: Int,
        val height: Int,
        val sourceWidth: Int,
        val sourceHeight: Int,
        val frameSeq: Long,
    )

    internal class PendingFrame(
        val reqId: Long,
        val startedNs: Long,
        val generation: Int,
        val future: CompletableFuture<WebFrameResult>,
        @Volatile var meta: FrameMeta? = null,
    )

    private val pending = ConcurrentHashMap<Long, PendingFrame>()
    private val lock = Any()
    private val binaryQueue = ArrayDeque<Long>()

    val pendingCount: Int
        get() = pending.size

    fun register(reqId: Long, startedNs: Long, generation: Int, future: CompletableFuture<WebFrameResult>) {
        pending[reqId] = PendingFrame(reqId, startedNs, generation, future)
    }

    fun unregister(reqId: Long) {
        // 仅移出 pending；若该 reqId 已进入 binaryQueue，保留占位供迟到的 ArrayBuffer 出队丢弃，避免错配给下一帧。
        pending.remove(reqId)
    }

    fun failAll(errorCode: String, errorMessage: String) {
        synchronized(lock) { binaryQueue.clear() }
        val entries = pending.entries.toList()
        pending.clear()
        for ((_, item) in entries) {
            item.future.complete(WebFrameResult.error(errorCode, errorMessage))
        }
    }

    fun completeWithSyncEval(reqId: Long, value: Map<*, *>, nowNs: Long) {
        val ok = value["ok"] as? Boolean ?: false
        if (!ok) {
            val item = removePending(reqId) ?: return
            val elapsedMs = ((nowNs - item.startedNs) / 1_000_000L).coerceAtLeast(0L)
            val code = (value["errorCode"] as? String)?.takeIf { it.isNotBlank() }
                ?: (value["code"] as? String)?.takeIf { it.isNotBlank() }
                ?: "webview_frame_failed"
            val msg = (value["error"] as? String) ?: (value["message"] as? String) ?: "captureFrame failed"
            item.future.complete(WebFrameResult.error(code, msg, elapsedMs))
            return
        }
        val dataUrl = value["dataUrl"] as? String
        if (!dataUrl.isNullOrEmpty()) {
            val item = removePending(reqId) ?: return
            completeFromDataUrl(item, value, dataUrl, nowNs)
        }
    }

    fun onStringMessage(raw: String, nowNs: Long) {
        val map = runCatching { Json.decode(raw) as? Map<*, *> }.getOrNull() ?: return
        val reqId = (map["reqId"] as? Number)?.toLong() ?: return
        val ok = map["ok"] as? Boolean ?: (map["error"] == null && map["errorCode"] == null)
        if (!ok) {
            val item = removePending(reqId) ?: return
            val elapsedMs = ((nowNs - item.startedNs) / 1_000_000L).coerceAtLeast(0L)
            val code = (map["errorCode"] as? String)?.takeIf { it.isNotBlank() }
                ?: (map["code"] as? String)?.takeIf { it.isNotBlank() }
                ?: "webview_frame_failed"
            val msg = (map["error"] as? String) ?: (map["message"] as? String) ?: "captureFrame failed"
            item.future.complete(WebFrameResult.error(code, msg, elapsedMs))
            return
        }
        val dataUrl = map["dataUrl"] as? String
        if (!dataUrl.isNullOrEmpty()) {
            val item = removePending(reqId) ?: return
            completeFromDataUrl(item, map, dataUrl, nowNs)
            return
        }
        val item = pending[reqId]
        if (item != null) {
            val format = (map["format"] as? String)?.lowercase().orEmpty().ifEmpty { "rgba" }
            val width = (map["width"] as? Number)?.toInt() ?: 0
            val height = (map["height"] as? Number)?.toInt() ?: 0
            val sourceWidth = (map["sourceWidth"] as? Number)?.toInt() ?: width
            val sourceHeight = (map["sourceHeight"] as? Number)?.toInt() ?: height
            val frameSeq = (map["frameSeq"] as? Number)?.toLong() ?: (map["frameNumber"] as? Number)?.toLong() ?: 0L
            item.meta = FrameMeta(reqId, format, width, height, sourceWidth, sourceHeight, frameSeq)
        }
        // 即使 reqId 已超时出表，页面端紧随其后的 ArrayBuffer 仍会按 FIFO 到达，入队占位确保陈旧帧被精准丢弃。
        synchronized(lock) {
            if (binaryQueue.size >= MAX_BINARY_QUEUE) binaryQueue.removeFirst()
            binaryQueue.addLast(reqId)
        }
    }

    fun onArrayBufferMessage(bytes: ByteArray, nowNs: Long) {
        val reqId = synchronized(lock) {
            if (binaryQueue.isEmpty()) null else binaryQueue.removeFirst()
        } ?: return
        val item = pending.remove(reqId) ?: return
        val meta = item.meta
        val elapsedMs = ((nowNs - item.startedNs) / 1_000_000L).coerceAtLeast(0L)
        if (meta == null) {
            item.future.complete(WebFrameResult.error("webview_frame_failed", "missing frame metadata", elapsedMs))
            return
        }
        if (bytes.isEmpty()) {
            item.future.complete(WebFrameResult.error("webview_frame_failed", "empty arrayBuffer frame", elapsedMs))
            return
        }
        if (meta.format == "rgba" && meta.width > 0 && meta.height > 0) {
            val expectedBytes = meta.width.toLong() * meta.height.toLong() * 4L
            if (bytes.size.toLong() != expectedBytes) {
                item.future.complete(
                    WebFrameResult.error(
                        "webview_frame_failed",
                        "rgba byte length mismatch: got ${bytes.size}, expected $expectedBytes",
                        elapsedMs,
                    )
                )
                return
            }
        }
        item.future.complete(
            WebFrameResult(
                ok = true,
                bytes = bytes,
                format = meta.format,
                width = meta.width,
                height = meta.height,
                sourceWidth = meta.sourceWidth,
                sourceHeight = meta.sourceHeight,
                frameSeq = meta.frameSeq,
                elapsedMs = elapsedMs,
                errorCode = null,
                errorMessage = null,
            )
        )
    }

    private fun removePending(reqId: Long): PendingFrame? = pending.remove(reqId)

    companion object {
        private const val MAX_BINARY_QUEUE = 64
    }

    private fun completeFromDataUrl(item: PendingFrame, meta: Map<*, *>, dataUrl: String, nowNs: Long) {
        val elapsedMs = ((nowNs - item.startedNs) / 1_000_000L).coerceAtLeast(0L)
        val decoded = decodeDataUrlBytes(dataUrl)
        if (decoded == null) {
            item.future.complete(WebFrameResult.error("webview_frame_failed", "invalid frame dataUrl", elapsedMs))
            return
        }
        val (inferredFormat, bytes) = decoded
        val format = (meta["format"] as? String)?.lowercase()?.takeIf { it.isNotBlank() } ?: inferredFormat
        val width = (meta["width"] as? Number)?.toInt() ?: 0
        val height = (meta["height"] as? Number)?.toInt() ?: 0
        val sourceWidth = (meta["sourceWidth"] as? Number)?.toInt() ?: width
        val sourceHeight = (meta["sourceHeight"] as? Number)?.toInt() ?: height
        val frameSeq = (meta["frameSeq"] as? Number)?.toLong() ?: (meta["frameNumber"] as? Number)?.toLong() ?: 0L
        item.future.complete(
            WebFrameResult(
                ok = true,
                bytes = bytes,
                format = format,
                width = width,
                height = height,
                sourceWidth = sourceWidth,
                sourceHeight = sourceHeight,
                frameSeq = frameSeq,
                elapsedMs = elapsedMs,
                errorCode = null,
                errorMessage = null,
            )
        )
    }
}

/**
 * 安卓系统 WebView 云游戏宿主：不绑定具体 Compose 界面，由 [TaskController] 单例持有并懒创建 WebView。
 *
 * 所有 WebView 操作严格投递至主线程执行；Python 侧可同步调用并受代际号与硬超时保护。
 */
class WebCloudHost(
    applicationContext: Context,
    private val onRenderProcessGone: ((didCrash: Boolean) -> Unit)? = null,
    private val isCancellationRequested: (() -> Boolean)? = null,
) {
    internal val appContext: Context = applicationContext.applicationContext
    private val main = Handler(Looper.getMainLooper())
    private val encodeExecutor = Executors.newSingleThreadExecutor { r ->
        Thread(r, "m7a-webcloud-encode").apply { isDaemon = true }
    }
    private val generation = AtomicInteger(0)
    private val frameReqSeq = AtomicLong(0L)
    private val pixelCopySeq = AtomicLong(0L)
    private val frameChannel = FrameChannelCoordinator()

    private val eventLock = Any()
    private val events = ArrayDeque<String>(MAX_EVENTS)

    // 以下字段仅在主线程读写（或由 @Volatile 跨线程只读快照）。
    private var contextWrapper: MutableContextWrapper? = null
    private var hostWrapperLayout: AspectFrameLayout? = null
    private var popupLayer: FrameLayout? = null
    /** 上次按哪个排版宽度写的 viewport，宽度变了要重写。 */
    private var fittedViewportWidth = 0
    private var webView: WebView? = null
    private var popupWebView: WebView? = null
    private var attachedActivity: WeakReference<Activity>? = null
    private var attachedContainer: WeakReference<ViewGroup>? = null

    private val heldNativeKeys = HashSet<Int>()
    private val nativeKeyTimers = HashMap<Int, Runnable>()
    private val heldDomKeys = HashSet<String>()
    private var touchHeld = false
    private var touchDownTime = 0L
    private var lastTouchX = 0f
    private var lastTouchY = 0f

    private var bridgeScriptLoaded = false
    private var bridgeScript: String? = null
    @Volatile private var webMessageSupported = false
    @Volatile private var arrayBufferSupported = false
    @Volatile private var docStartScriptSupported = false
    private var aspect16x9 = true
    private var forceGameViewport = true
    private var cachedChromeMajor: Int? = null

    @Volatile private var attachedFlag = false
    @Volatile private var visibleFlag = false
    @Volatile private var currentUrl = ""
    @Volatile private var renderAliveFlag = true
    @Volatile private var bridgeReadyFlag = false
    @Volatile private var mainFrameLoadFailed = false
    @Volatile private var bridgeVersionValue: String? = null
    @Volatile private var viewportModeValue = MODE_GAME_1080
    @Volatile private var pausedFlag = false

    val isRenderAlive: Boolean
        get() = renderAliveFlag

    val viewportMode: String
        get() = viewportModeValue

    internal fun recordEvent(event: String, detail: String) {
        val line = Json.encode(
            linkedMapOf(
                "time" to System.currentTimeMillis(),
                "event" to event,
                "detail" to detail.take(240),
            )
        )
        synchronized(eventLock) {
            if (events.size >= MAX_EVENTS) events.removeFirst()
            events.addLast(line)
        }
    }

    internal fun getEventsSnapshot(limit: Int = MAX_EVENTS): List<String> = synchronized(eventLock) {
        val count = limit.coerceIn(1, MAX_EVENTS)
        val all = events.toList()
        if (all.size <= count) all else all.takeLast(count)
    }

    private val capabilityCache = WebViewCapabilityCache(SharedPreferencesCapabilityStore.create(appContext))
    @Volatile private var lastCapabilityReportValue: WebViewCapabilityReport? = null
    @Volatile private var cachedDefaultUaKey: String? = null
    @Volatile private var cachedDefaultUaValue: String? = null

    internal val lastCapabilityReport: WebViewCapabilityReport?
        get() = lastCapabilityReportValue

    internal fun clearCapabilityCache() {
        capabilityCache.clear()
        lastCapabilityReportValue = null
        cachedDefaultUaKey = null
        cachedDefaultUaValue = null
    }

    private fun cachedDefaultUserAgentFor(provider: String?, versionName: String?): String? {
        val key = "${provider.orEmpty()}|${versionName.orEmpty()}"
        return if (cachedDefaultUaKey == key) cachedDefaultUaValue else null
    }

    private fun rememberDefaultUserAgent(provider: String?, versionName: String?, userAgent: String?) {
        val cleaned = userAgent?.trim()?.takeIf { it.isNotEmpty() } ?: return
        cachedDefaultUaKey = "${provider.orEmpty()}|${versionName.orEmpty()}"
        cachedDefaultUaValue = cleaned
    }

    private fun resolveDefaultUserAgentOnWorker(
        provider: String?,
        versionName: String?,
        forceRefresh: Boolean = false,
    ): String? {
        if (!forceRefresh) {
            cachedDefaultUserAgentFor(provider, versionName)?.let { return it }
        }
        val ua = runCatching { WebSettings.getDefaultUserAgent(appContext) }.getOrNull()
        rememberDefaultUserAgent(provider, versionName, ua)
        return ua
    }

    internal fun currentCapabilityKey(): WebViewCapabilityKey? {
        val pkg = readWebViewPackageInfo()
        val version = pkg.versionName?.takeIf { it.isNotBlank() } ?: return null
        return WebViewCapabilityKey(
            provider = pkg.provider.orEmpty(),
            versionName = version,
            androidSdk = Build.VERSION.SDK_INT,
            checkVersion = CAPABILITY_CHECK_VERSION,
        )
    }

    internal fun readConnectOutcome(): CachedConnectOutcome? =
        currentCapabilityKey()?.let { capabilityCache.readConnectOutcome(it) }

    internal fun recordConnectOutcome(resultCode: String) {
        if (!isWebViewConnectCompatibilityResult(resultCode)) return
        val key = currentCapabilityKey() ?: return
        val outcome = capabilityCache.recordConnectOutcome(key, resultCode) ?: return
        lastCapabilityReportValue = lastCapabilityReportValue?.copy(
            firstConnectResult = outcome.firstResult,
            lastConnectResult = outcome.lastResult,
        )
        recordEvent("webview_connect_outcome", "first=${outcome.firstResult},last=${outcome.lastResult}")
    }

    internal fun readLaunchOutcome(): CachedLaunchOutcome? = capabilityCache.readLaunchOutcome()

    internal fun recordLaunchOutcome(result: String, errorCode: String?) {
        val outcome = capabilityCache.recordLaunchOutcome(result, errorCode) ?: return
        recordEvent("webview_launch_outcome", "result=${outcome.result},error=${outcome.errorCode ?: "none"}")
    }

    internal fun resolvedBridgeVersion(): String? =
        bridgeVersionValue?.takeIf { it.isNotBlank() } ?: extractBridgeVersion(loadBridgeScript())

    internal fun diagnosticsSnapshot(
        state: TaskState? = null,
        minVersion: Int = state?.webViewMinVersion ?: DEFAULT_MIN_WEBVIEW_VERSION,
    ): WebViewDiagnostics {
        val pkg = readWebViewPackageInfo()
        val key = currentCapabilityKey()
        val report = lastCapabilityReportValue
        val cachedCheck = key?.let { capabilityCache.readCheck(it) }
        val connect = key?.let { capabilityCache.readConnectOutcome(it) }
        val launch = capabilityCache.readLaunchOutcome()
        val status = report?.status
            ?: cachedCheck?.status
            ?: state?.webViewCheck?.takeUnless { it == WebViewCheckStatus.CHECKING }
            ?: WebViewCheckStatus.UNCHECKED
        return WebViewDiagnostics(
            provider = pkg.provider ?: report?.provider ?: state?.webViewProvider,
            version = pkg.versionName ?: report?.versionName ?: state?.webViewVersion,
            minVersion = minVersion,
            bridgeVersion = resolvedBridgeVersion(),
            checkResult = status.name.lowercase(),
            checkReason = report?.reason ?: cachedCheck?.reason,
            fromCache = report?.fromCache ?: (cachedCheck != null),
            firstConnectResult = connect?.firstResult ?: report?.firstConnectResult,
            lastConnectResult = connect?.lastResult ?: report?.lastConnectResult,
            lastLaunchResult = launch?.result,
            lastLaunchErrorCode = launch?.errorCode,
        )
    }

    internal fun readWebViewPackageInfo(userAgent: String? = null): WebViewPackageInfo {
        val pkg = runCatching { WebViewCompat.getCurrentWebViewPackage(appContext) }.getOrNull()
        val provider = pkg?.packageName
        val version = pkg?.versionName
        val effectiveUa = userAgent ?: cachedDefaultUserAgentFor(provider, version)
        return WebViewPackageInfo(provider, version, resolveWebViewMajorVersion(provider, version, effectiveUa))
    }

    internal fun checkWebViewVersion(minVersion: Int = DEFAULT_MIN_WEBVIEW_VERSION): WebViewVersionCheckResult {
        val pkg = readWebViewPackageInfo()
        val msgSupported = runCatching {
            WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)
        }.getOrDefault(false)
        val effectiveUa = cachedDefaultUserAgentFor(pkg.provider, pkg.versionName)
        val status = evaluateWebViewCompatibility(pkg.versionName, minVersion, msgSupported, pkg.provider, effectiveUa)
        return WebViewVersionCheckResult(status, pkg.provider, pkg.versionName, pkg.majorVersion)
    }

    /**
     * 同步快速预检（不创建检测 WebView，也不在主线程触发 getDefaultUserAgent，可在主线程安全调用）：
     * 先实时比对已知真实内核版本号与 WEB_MESSAGE_LISTENER，再查 4 维键缓存；未命中缓存返回 UNCHECKED。
     */
    internal fun checkWebViewQuick(
        minVersion: Int = DEFAULT_MIN_WEBVIEW_VERSION,
        force: Boolean = false,
        userAgent: String? = null,
    ): WebViewCapabilityReport {
        val pkg = readWebViewPackageInfo(userAgent)
        val msgSupported = runCatching {
            WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER)
        }.getOrDefault(false)
        val report = evaluateQuickWebViewCheck(
            pkg = pkg,
            minVersion = minVersion,
            androidSdk = Build.VERSION.SDK_INT,
            webMessageSupported = msgSupported,
            cache = capabilityCache,
            force = force,
            checkVersion = CAPABILITY_CHECK_VERSION,
        )
        if (report.status != WebViewCheckStatus.UNCHECKED) {
            lastCapabilityReportValue = report
        }
        return report
    }

    /**
     * 完整 WebView 兼容性检测（必须在工作线程调用）：
     * 对非标准厂商包或尚未拿到内核主版本的设备，先在工作线程读取默认 UA 解析真实 Chromium 主版本；
     * 版本不达标立刻返回 VERSION_TOO_LOW；命中缓存且 !force 直接返回；否则使用独立临时 WebView + WebViewAssetLoader
     * 加载离线空白检测页（不登录、不联网、不耗云游戏时长），冷启动超时最多有限重试 1 次。
     */
    internal fun checkWebViewCapability(
        minVersion: Int = DEFAULT_MIN_WEBVIEW_VERSION,
        force: Boolean = false,
    ): WebViewCapabilityReport {
        val initialQuick = checkWebViewQuick(minVersion, force)
        if (initialQuick.status != WebViewCheckStatus.UNCHECKED) {
            recordEvent(
                "webview_check",
                "status=${initialQuick.status.name},reason=${initialQuick.reason},cache=${initialQuick.fromCache},ver=${initialQuick.versionName},major=${initialQuick.majorVersion},min=$minVersion",
            )
            return initialQuick
        }
        if (Looper.myLooper() == Looper.getMainLooper()) {
            return initialQuick.copy(status = WebViewCheckStatus.INDETERMINATE, reason = "called_on_main_thread")
        }

        val needsUaResolution = initialQuick.majorVersion == null || !isStandardChromiumWebViewPackage(initialQuick.provider)
        val defaultUa = if (needsUaResolution) {
            resolveDefaultUserAgentOnWorker(initialQuick.provider, initialQuick.versionName, forceRefresh = force)
        } else null
        val quick = if (defaultUa != null) {
            checkWebViewQuick(minVersion, force, userAgent = defaultUa)
        } else initialQuick
        if (quick.status != WebViewCheckStatus.UNCHECKED) {
            recordEvent(
                "webview_check",
                "status=${quick.status.name},reason=${quick.reason},cache=${quick.fromCache},ver=${quick.versionName},major=${quick.majorVersion},min=$minVersion",
            )
            return quick
        }

        val docStartSupported = runCatching {
            WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT)
        }.getOrDefault(false)
        val abSupported = runCatching {
            WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_ARRAY_BUFFER)
        }.getOrDefault(false)

        var probeMap: Map<*, *>? = null
        var resolvedMajor = quick.majorVersion
        var evaluated: Pair<WebViewCheckStatus, String?> = WebViewCheckStatus.INDETERMINATE to "probe_timeout"
        // 冷启动偶发超时仅有限重试 1 次（总上限 2 次），避免误判或无限循环。
        for (attempt in 0 until 2) {
            probeMap = runLocalCapabilityProbe(CAPABILITY_PROBE_TIMEOUT_MS)
            val probedUa = (probeMap["userAgent"] as? String)?.takeIf { it.isNotBlank() }
            if (probedUa != null) {
                rememberDefaultUserAgent(quick.provider, quick.versionName, probedUa)
                if (resolvedMajor == null) {
                    resolvedMajor = parseChromeMajorFromUserAgent(probedUa)
                }
            }
            evaluated = finalizeCapabilityProbeResult(
                resolvedMajor = resolvedMajor,
                minVersion = minVersion,
                probe = probeMap,
                webMessageSupported = true,
            )
            if (evaluated.first != WebViewCheckStatus.INDETERMINATE) break
            if (evaluated.second == "probe_create_failed" || evaluated.second == "probe_render_gone") break
        }

        val (status, reason) = evaluated
        val details = sanitizeProbeDetails(
            probe = probeMap,
            webMessageSupported = true,
            docStartScriptSupported = docStartSupported,
            arrayBufferSupported = abSupported,
            chromeMajor = resolvedMajor,
            chromeMajorProbed = true,
        )
        val key = quick.versionName?.takeIf { it.isNotBlank() }?.let {
            WebViewCapabilityKey(quick.provider.orEmpty(), it, Build.VERSION.SDK_INT, CAPABILITY_CHECK_VERSION)
        }
        if (key != null && (status == WebViewCheckStatus.READY || status == WebViewCheckStatus.UNSUPPORTED)) {
            capabilityCache.writeCheck(key, status, reason, details, chromeMajor = resolvedMajor)
        }
        val connect = key?.let { capabilityCache.readConnectOutcome(it) }
        val report = WebViewCapabilityReport(
            status = status,
            provider = quick.provider,
            versionName = quick.versionName,
            majorVersion = resolvedMajor,
            minVersion = minVersion,
            androidSdk = Build.VERSION.SDK_INT,
            checkVersion = CAPABILITY_CHECK_VERSION,
            fromCache = false,
            reason = reason,
            probeDetails = details,
            firstConnectResult = connect?.firstResult,
            lastConnectResult = connect?.lastResult,
        )
        lastCapabilityReportValue = report
        recordEvent(
            "webview_check",
            "status=${status.name},reason=$reason,cache=false,ver=${report.versionName},major=$resolvedMajor,min=$minVersion,h264=${details["h264Sdp"]},dc=${details["dataChannelLoopback"]}",
        )
        return report
    }

    /**
     * 创建独立的离线临时 WebView，经 WebViewAssetLoader 加载本地 capability_check.html 检测接口能力，结束后立刻销毁。
     */
    private fun runLocalCapabilityProbe(timeoutMs: Int): Map<*, *> {
        val future = CompletableFuture<Map<*, *>>()
        val viewRef = arrayOfNulls<WebView>(1)
        val assetLoader = WebViewAssetLoader.Builder()
            .addPathHandler("/assets/", WebViewAssetLoader.AssetsPathHandler(appContext))
            .build()

        main.post {
            if (future.isDone) return@post
            try {
                val probeView = WebView(MutableContextWrapper(appContext))
                viewRef[0] = probeView
                probeView.settings.apply {
                    javaScriptEnabled = true
                    domStorageEnabled = false
                    allowFileAccess = false
                    allowContentAccess = false
                    mediaPlaybackRequiresUserGesture = false
                    cacheMode = WebSettings.LOAD_NO_CACHE
                }
                WebViewCompat.addWebMessageListener(
                    probeView,
                    CAPABILITY_CHANNEL_NAME,
                    setOf(CAPABILITY_ORIGIN),
                ) { _, message, _, isMainFrame, _ ->
                    if (!isMainFrame || future.isDone) return@addWebMessageListener
                    if (message.type == WebMessageCompat.TYPE_STRING) {
                        val parsed = message.data?.let { raw ->
                            runCatching { Json.decode(raw) as? Map<*, *> }.getOrNull()
                        }
                        if (parsed != null) {
                            future.complete(parsed)
                        } else {
                            future.complete(mapOf("ok" to false, "reason" to "invalid_probe_json"))
                        }
                    }
                }
                probeView.webViewClient = object : WebViewClient() {
                    override fun shouldInterceptRequest(
                        view: WebView,
                        request: WebResourceRequest,
                    ): WebResourceResponse? {
                        val uri = request.url
                        val isLocalAsset = uri != null &&
                            "https".equals(uri.scheme, ignoreCase = true) &&
                            "appassets.androidplatform.net".equals(uri.host, ignoreCase = true) &&
                            (uri.path ?: "").startsWith(CAPABILITY_PATH_PREFIX)
                        if (isLocalAsset) {
                            return assetLoader.shouldInterceptRequest(uri)
                        }
                        // 硬隔离：拒绝检测页发起任何外网或非本目录请求，保证零流量、零云游戏时长消耗。
                        return WebResourceResponse(
                            "text/plain",
                            "utf-8",
                            403,
                            "Forbidden",
                            emptyMap(),
                            ByteArrayInputStream(ByteArray(0)),
                        )
                    }

                    override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean = true

                    override fun onReceivedError(
                        view: WebView,
                        request: WebResourceRequest,
                        error: WebResourceError,
                    ) {
                        if (request.isForMainFrame && !future.isDone) {
                            future.complete(mapOf("ok" to false, "reason" to "probe_load_error_${error.errorCode}"))
                        }
                    }

                    override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
                        if (!future.isDone) {
                            future.complete(mapOf("ok" to false, "reason" to "probe_render_gone"))
                        }
                        return true
                    }
                }
                probeView.loadUrl(CAPABILITY_URL)
            } catch (error: Throwable) {
                Log.w(TAG, "Failed to create capability probe WebView", error)
                future.complete(mapOf("ok" to false, "reason" to "probe_create_failed"))
            }
        }

        return try {
            try {
                future.get(timeoutMs.toLong(), TimeUnit.MILLISECONDS)
            } catch (_: TimeoutException) {
                // 兜底：若 postMessage 未及时送达但页面已写入 window.__m7capResult，抢救读取一次。
                val fallback = CompletableFuture<Map<*, *>?>()
                main.post {
                    val v = viewRef[0]
                    if (v == null) {
                        fallback.complete(null)
                        return@post
                    }
                    runCatching {
                        v.evaluateJavascript("window.__m7capResult||null") { raw ->
                            val parsed = runCatching { Json.decode(raw) as? Map<*, *> }.getOrNull()
                            fallback.complete(parsed)
                        }
                    }.onFailure { fallback.complete(null) }
                }
                val rescued = runCatching { fallback.get(500L, TimeUnit.MILLISECONDS) }.getOrNull()
                rescued ?: mapOf("ok" to false, "reason" to "probe_timeout")
            } catch (_: InterruptedException) {
                Thread.currentThread().interrupt()
                mapOf("ok" to false, "reason" to "probe_interrupted")
            } catch (error: Throwable) {
                Log.w(TAG, "Local capability probe failed", error)
                mapOf("ok" to false, "reason" to "probe_exception")
            }
        } finally {
            main.post {
                val probeView = viewRef[0]
                viewRef[0] = null
                if (probeView != null) {
                    runCatching {
                        probeView.stopLoading()
                        probeView.loadUrl("about:blank")
                        probeView.destroy()
                    }
                }
            }
        }
    }

    fun getNetworkType(): String = runCatching {
        val cm = appContext.getSystemService(ConnectivityManager::class.java) ?: return "other"
        val network = cm.activeNetwork ?: return "none"
        val caps = cm.getNetworkCapabilities(network) ?: return "none"
        if (!caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET)) return "none"
        when {
            caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> "wifi"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) -> "ethernet"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> "cellular"
            else -> "other"
        }
    }.getOrDefault("other")

    fun setPaused(paused: Boolean) {
        pausedFlag = paused
        if (paused) {
            frameChannel.failAll("webview_call_cancelled", "Paused")
            releaseAllInputs()
        }
    }

    /** 将 WebView 容器挂载到前台 Activity 的承载布局，跨页面与配置变化复用同一实例。 */
    fun attachTo(activity: Activity, container: ViewGroup) {
        runOnMain {
            val wrapper = ensureWebViewOnMain()
            contextWrapper?.baseContext = activity
            attachedActivity = WeakReference(activity)
            attachedContainer = WeakReference(container)
            val oldParent = wrapper.parent as? ViewGroup
            if (oldParent != null && oldParent !== container) {
                oldParent.removeView(wrapper)
            }
            if (wrapper.parent !== container) {
                container.addView(
                    wrapper,
                    ViewGroup.LayoutParams(
                        ViewGroup.LayoutParams.MATCH_PARENT,
                        ViewGroup.LayoutParams.MATCH_PARENT,
                    ),
                )
            }
            attachedFlag = true
            visibleFlag = wrapper.isShown
            wrapper.post {
                if (attachedFlag) {
                    visibleFlag = wrapper.isShown
                }
            }
            webView?.onResume()
            wrapper.requestLayout()
            recordEvent("attached", "mode=$viewportModeValue")
        }
    }

    /** 从指定容器卸载 WebView 并还原为 applicationContext，避免泄漏 Activity。 */
    fun detachFrom(container: ViewGroup?) {
        runOnMain {
            val currentContainer = attachedContainer?.get()
            if (container != null && currentContainer != null && currentContainer !== container) {
                return@runOnMain
            }
            detachInternalOnMain()
        }
    }

    /** Activity 销毁时兜底解绑，防止内存泄漏。 */
    fun detachActivity(activity: Activity) {
        runOnMain {
            if (attachedActivity?.get() === activity) {
                detachInternalOnMain()
            }
        }
    }

    private fun detachInternalOnMain() {
        val wrapper = hostWrapperLayout
        val parent = wrapper?.parent as? ViewGroup
        parent?.removeView(wrapper)
        contextWrapper?.baseContext = appContext
        attachedActivity = null
        attachedContainer = null
        attachedFlag = false
        visibleFlag = false
        recordEvent("detached", "ok")
    }

    /** 仅 Debug 通道 T8 使用：触发系统 WebView 渲染进程终止以验收崩溃恢复。 */
    internal fun terminateRenderer(): Boolean {
        val future = CompletableFuture<Boolean>()
        runOnMain {
            val view = webView
            if (view == null || Build.VERSION.SDK_INT < Build.VERSION_CODES.Q) {
                future.complete(false)
                return@runOnMain
            }
            val terminated = runCatching { view.webViewRenderProcess?.terminate() == true }.getOrDefault(false)
            recordEvent("terminate_renderer", "terminated=$terminated")
            future.complete(terminated)
        }
        return runCatching { future.get(3, TimeUnit.SECONDS) }.getOrDefault(false)
    }

    internal fun writePrivateFile(filename: String, data: ByteArray): String {
        val file = File(appContext.filesDir, filename)
        file.outputStream().use { it.write(data) }
        return "files/$filename"
    }

    // ==================== 方案 §2.1：供 Python 调用的 13 个宿主接口 ====================

    /** 1. 读取宿主侧同步状态（不执行 JS）。 */
    fun getHostState(): String {
        val pkg = readWebViewPackageInfo()
        if (Looper.myLooper() == Looper.getMainLooper()) {
            webView?.let { v ->
                currentUrl = v.url.orEmpty()
                visibleFlag = attachedFlag && v.isShown
            }
        }
        return Json.encode(
            linkedMapOf<String, Any?>(
                "attached" to (attachedFlag && webView != null),
                "visible" to (attachedFlag && visibleFlag && webView != null),
                "url" to currentUrl,
                "renderAlive" to renderAliveFlag,
                "bridgeReady" to bridgeReadyFlag,
                "bridgeVersion" to bridgeVersionValue,
                "webviewProvider" to pkg.provider,
                "webviewVersion" to pkg.versionName,
                "networkType" to getNetworkType(),
                "viewportMode" to viewportModeValue,
                "paused" to pausedFlag,
            )
        )
    }

    /** 2. 确认 WebView 已按对应模式加载官方页并完成 bridge.js 注入。 */
    @JvmOverloads
    fun ensurePageReady(
        url: String = "",
        viewportMode: String = MODE_GAME_1080,
        timeoutMs: Int = 30_000,
    ): String {
        val targetMode = viewportMode.trim().ifEmpty { MODE_GAME_1080 }
        if (targetMode != MODE_GAME_1080 && targetMode != MODE_LOGIN_PORTRAIT) {
            return errorJson("invalid_argument", "Unsupported viewportMode: $targetMode")
        }
        val targetUrl = url.trim().ifEmpty { defaultUrlForViewportMode(targetMode) }
        if (classifyNavigationUrl(targetUrl) != NavigationPolicy.ALLOW_IN_WEBVIEW) {
            return errorJson("invalid_argument", "URL is outside official allowlist")
        }
        val effectiveTimeout = timeoutMs.coerceAtLeast(1_000)
        val deadline = SystemClock.elapsedRealtime() + effectiveTimeout

        val initError = executeOnMain(minOf(effectiveTimeout, 5_000), respectCancel = true) { out ->
            ensureWebViewOnMain()
            val view = webView
            if (view == null || !renderAliveFlag) {
                out.complete(errorJson("webview_render_gone", "WebView render process unavailable"))
                return@executeOnMain
            }
            val modeChanged = viewportModeValue != targetMode
            val current = view.url.orEmpty()
            val needsLoad = modeChanged ||
                mainFrameLoadFailed ||
                currentUrl.equals("about:blank", ignoreCase = true) ||
                current.isBlank() ||
                current.equals("about:blank", ignoreCase = true) ||
                !isOfficialCloudHost(current) ||
                (targetMode == MODE_GAME_1080 && current.contains("/cloud/m/")) ||
                (targetMode == MODE_LOGIN_PORTRAIT && !current.contains("/cloud/m/"))
            if (modeChanged) {
                mainFrameLoadFailed = false
                applyViewportModeOnMain(targetMode, loadOfficial = true, targetUrl = targetUrl)
            } else if (needsLoad) {
                mainFrameLoadFailed = false
                bridgeReadyFlag = false
                CookieManager.getInstance().flush()
                view.evaluateJavascript("try{window.__m7NavPending=true;}catch(e){}", null)
                view.loadUrl(targetUrl)
                currentUrl = targetUrl
            }
            out.complete(null)
        }
        if (initError != null) return initError

        var manualInjectAttempts = 0
        var errorReloadAttempts = 0
        while (true) {
            if (isCancellationRequested?.invoke() == true) {
                return errorJson("webview_call_cancelled", "ensurePageReady cancelled")
            }
            if (!renderAliveFlag) {
                return errorJson("webview_render_gone", "WebView render process gone")
            }
            val remaining = (deadline - SystemClock.elapsedRealtime()).toInt()
            if (remaining <= 0) {
                return errorJson("webview_page_not_ready", "Timed out waiting for official page and bridge")
            }
            val probeRes = executeOnMain(minOf(remaining, 2_000), respectCancel = true) { out ->
                val view = webView
                if (view == null || !renderAliveFlag) {
                    out.complete(errorJson("webview_render_gone", "WebView render process gone"))
                    return@executeOnMain
                }
                val loadedUrl = view.url.orEmpty()
                if (loadedUrl.isNotEmpty()) currentUrl = loadedUrl
                if (!isOfficialCloudHost(loadedUrl)) {
                    out.complete(null)
                    return@executeOnMain
                }
                if (forceGameViewport) {
                    injectGameViewportOnMain(view)
                }
                val script = loadBridgeScript()
                view.evaluateJavascript(
                    "(()=>{return {readyState:document.readyState,href:location.href," +
                        "navPending:window.__m7NavPending===true," +
                        "hasBridge:!!(window.m7cloud&&typeof window.m7cloud.probe==='function')," +
                        "version:(window.m7cloud&&window.m7cloud.version)?String(window.m7cloud.version):null}})()"
                ) { raw ->
                    val parsed = runCatching { Json.decode(raw) as? Map<*, *> }.getOrNull()
                    if (parsed == null) {
                        out.complete(null)
                        return@evaluateJavascript
                    }
                    val readyState = parsed["readyState"] as? String
                    val href = (parsed["href"] as? String).orEmpty().ifEmpty { loadedUrl }
                    val navPending = parsed["navPending"] == true
                    val hasBridge = parsed["hasBridge"] == true
                    val version = parsed["version"] as? String
                    if (navPending && !mainFrameLoadFailed && !isChromeErrorHref(href)) {
                        // 等待新发起的 loadUrl 真正提交，避免误把即将卸载的旧文档当成已就绪。
                        out.complete(null)
                    } else if (isChromeErrorHref(href) || mainFrameLoadFailed) {
                        bridgeReadyFlag = false
                        currentUrl = href
                        if (errorReloadAttempts < 2 && getNetworkType() != "none") {
                            errorReloadAttempts++
                            mainFrameLoadFailed = false
                            recordEvent("ensure_reload_error_page", "attempt=$errorReloadAttempts")
                            CookieManager.getInstance().flush()
                            view.evaluateJavascript("try{window.__m7NavPending=true;}catch(e){}", null)
                            view.loadUrl(targetUrl)
                            currentUrl = targetUrl
                        }
                        out.complete(null)
                    } else if (!isOfficialDomHrefReady(href, mainFrameLoadFailed)) {
                        out.complete(null)
                    } else if (hasBridge && (readyState == "interactive" || readyState == "complete")) {
                        bridgeReadyFlag = true
                        bridgeVersionValue = version
                        currentUrl = href
                        out.complete(
                            Json.encode(
                                linkedMapOf<String, Any?>(
                                    "ok" to true,
                                    "url" to href,
                                    "bridgeVersion" to version,
                                )
                            )
                        )
                    } else if (!hasBridge && (readyState == "interactive" || readyState == "complete")) {
                        if (script == null) {
                            out.complete(errorJson("webview_bridge_mismatch", "assets/webcloud/bridge.js is missing"))
                        } else if (manualInjectAttempts < 2) {
                            manualInjectAttempts++
                            view.evaluateJavascript(script, null)
                            out.complete(null)
                        } else {
                            out.complete(null)
                        }
                    } else {
                        out.complete(null)
                    }
                }
            }
            if (probeRes != null) return probeRes
            try {
                Thread.sleep(minOf(150L, (deadline - SystemClock.elapsedRealtime()).coerceAtLeast(1L)))
            } catch (_: InterruptedException) {
                Thread.currentThread().interrupt()
                return errorJson("webview_call_cancelled", "ensurePageReady interrupted")
            }
        }
    }

    /** 3. 切换视口与 UA 模式；切模式前先 flushCookies() 再显式加载对应入口（登录直达 /cloud/m/，游戏直达 /cloud/）。 */
    fun setViewportMode(mode: String): String {
        val targetMode = mode.trim()
        if (targetMode != MODE_GAME_1080 && targetMode != MODE_LOGIN_PORTRAIT) {
            return errorJson("invalid_argument", "Unsupported viewportMode: $targetMode")
        }
        val targetUrl = defaultUrlForViewportMode(targetMode)
        if (Looper.myLooper() == Looper.getMainLooper()) {
            ensureWebViewOnMain()
            if (webView == null || !renderAliveFlag) {
                return errorJson("webview_render_gone", "WebView render process unavailable")
            }
            applyViewportModeOnMain(targetMode, loadOfficial = true, targetUrl = targetUrl)
            return okJson()
        }
        return executeOnMain(5_000, respectCancel = false) { out ->
            ensureWebViewOnMain()
            if (webView == null || !renderAliveFlag) {
                out.complete(errorJson("webview_render_gone", "WebView render process unavailable"))
                return@executeOnMain
            }
            applyViewportModeOnMain(targetMode, loadOfficial = true, targetUrl = targetUrl)
            out.complete(okJson())
        } ?: errorJson("webview_timeout", "setViewportMode timed out")
    }

    /** 4. 调用页面 window.m7cloud.probe() 获取完整结构化页面状态。 */
    @JvmOverloads
    fun probePage(timeoutMs: Int = 4_000): String {
        val effectiveTimeout = timeoutMs.coerceAtLeast(500)
        val callGen = generation.get()
        return executeOnMain(effectiveTimeout, respectCancel = true) { out ->
            val view = webView
            if (view == null || !renderAliveFlag) {
                out.complete(errorJson("webview_render_gone", "WebView render process unavailable"))
                return@executeOnMain
            }
            if (generation.get() != callGen) {
                out.complete(errorJson("webview_call_cancelled", "Generation changed before probe"))
                return@executeOnMain
            }
            if (mainFrameLoadFailed || !isOfficialCloudHost(view.url)) {
                out.complete(errorJson("webview_page_not_ready", "Current page is not official cloud host"))
                return@executeOnMain
            }
            val js = "(()=>{var h=String(location.href||'');" +
                "if(h.indexOf('chrome-error://')===0||h.indexOf('https://sr.mihoyo.com/cloud')!==0){" +
                "return {ok:false,code:'webview_page_not_ready',message:'official page not loaded: '+h};}" +
                "if(!window.m7cloud||typeof window.m7cloud.probe!=='function'){" +
                "return {ok:false,code:'webview_bridge_mismatch',message:'window.m7cloud.probe unavailable'};}" +
                "try{return window.m7cloud.probe()}catch(e){return {ok:false,code:'webview_bridge_mismatch',message:String(e&&e.message?e.message:e)}}})()"
            view.evaluateJavascript(js) { raw ->
                val map = runCatching { Json.decode(raw) as? Map<*, *> }.getOrNull()
                if (map == null) {
                    out.complete(errorJson("webview_bridge_mismatch", "probe() returned non-object"))
                    return@evaluateJavascript
                }
                if (map["ok"] == true) {
                    bridgeReadyFlag = true
                    (map["bridgeVersion"] as? String)?.let { bridgeVersionValue = it }
                }
                out.complete(Json.encode(map))
            }
        } ?: errorJson("webview_timeout", "probePage timed out")
    }

    /** 5. 在官方页主文档执行同步 JS 表达式。 */
    @JvmOverloads
    fun evalScript(expression: String, timeoutMs: Int = 5_000): String {
        val cleaned = sanitizeEvalExpression(expression)
        if (cleaned.isEmpty()) {
            return errorJson("invalid_argument", "evalScript expression is empty")
        }
        val effectiveTimeout = timeoutMs.coerceAtLeast(500)
        val callGen = generation.get()
        return executeOnMain(effectiveTimeout, respectCancel = true) { out ->
            val view = webView
            if (view == null || !renderAliveFlag) {
                out.complete(errorJson("webview_render_gone", "WebView render process unavailable"))
                return@executeOnMain
            }
            if (generation.get() != callGen) {
                out.complete(errorJson("webview_call_cancelled", "Generation changed before evalScript"))
                return@executeOnMain
            }
            if (!isOfficialCloudHost(view.url)) {
                out.complete(errorJson("webview_page_not_ready", "evalScript is restricted to official cloud host"))
                return@executeOnMain
            }
            val wrapped = "(()=>{try{var __r=($cleaned);return {ok:true,value:__r===undefined?null:__r}}" +
                "catch(e){return {ok:false,code:'webview_eval_error',message:String(e&&e.message?e.message:e)}}})()"
            view.evaluateJavascript(wrapped) { raw ->
                val map = runCatching { Json.decode(raw) as? Map<*, *> }.getOrNull()
                if (map == null) {
                    out.complete(errorJson("webview_eval_error", "Failed to parse evalScript response"))
                } else {
                    out.complete(Json.encode(map))
                }
            }
        } ?: errorJson("webview_timeout", "evalScript timed out")
    }

    /** 6. 抓取一帧画面（默认源帧 Canvas RGBA ArrayBuffer 或 JPEG 降级；preferSource=false 时走窗口 PixelCopy）。 */
    @JvmOverloads
    fun captureFrame(
        format: String = "auto",
        quality: Int = 92,
        cropLeft: Double = 0.0,
        cropTop: Double = 0.0,
        cropWidth: Double = 1.0,
        cropHeight: Double = 1.0,
        preferSource: Boolean = true,
        timeoutMs: Int = 4_000,
    ): WebFrameResult {
        val startedNs = SystemClock.elapsedRealtimeNanos()
        if (Looper.myLooper() == Looper.getMainLooper()) {
            return WebFrameResult.error("invalid_thread", "captureFrame must not block main thread")
        }
        val crop = normalizeCrop(cropLeft, cropTop, cropWidth, cropHeight)
            ?: return WebFrameResult.error("invalid_argument", "Invalid crop rectangle")
        val reqFormat = format.trim().lowercase().ifEmpty { "auto" }
        if (reqFormat !in setOf("auto", "rgba", "jpeg", "webp", "png")) {
            return WebFrameResult.error("invalid_argument", "Unsupported frame format: $reqFormat")
        }
        val clampedQuality = quality.coerceIn(1, 100)
        val effectiveTimeout = timeoutMs.coerceAtLeast(500)

        if (!preferSource) {
            return capturePixelCopyFrame(reqFormat, clampedQuality, crop, effectiveTimeout, startedNs)
        }

        val effectiveFormat: String
        val useArrayBuffer: Boolean
        when (reqFormat) {
            "auto" -> {
                if (webMessageSupported && arrayBufferSupported) {
                    effectiveFormat = "rgba"
                    useArrayBuffer = true
                } else {
                    effectiveFormat = "jpeg"
                    useArrayBuffer = false
                }
            }
            "rgba" -> {
                if (!(webMessageSupported && arrayBufferSupported)) {
                    return WebFrameResult.error(
                        "webview_frame_failed",
                        "RGBA ArrayBuffer frame transport is not supported by this WebView",
                    )
                }
                effectiveFormat = "rgba"
                useArrayBuffer = true
            }
            else -> {
                effectiveFormat = reqFormat
                useArrayBuffer = false
            }
        }

        val first = captureSourceFrameOnce(
            effectiveFormat, clampedQuality, crop, useArrayBuffer, effectiveTimeout, startedNs,
        )
        // 方案 §3.4：format=="auto" 且 RGBA ArrayBuffer 通道单次异常时，降级 JPEG q=92 重试一次。
        if (!first.ok && reqFormat == "auto" && useArrayBuffer && first.errorCode == "webview_frame_failed") {
            val elapsed = ((SystemClock.elapsedRealtimeNanos() - startedNs) / 1_000_000L).coerceAtLeast(0L)
            val remaining = effectiveTimeout - elapsed.toInt()
            if (remaining >= 800 && isCancellationRequested?.invoke() != true && renderAliveFlag) {
                recordEvent("frame_fallback", "rgba_ab -> jpeg_dataurl: ${first.errorMessage}")
                return captureSourceFrameOnce(
                    "jpeg", clampedQuality, crop, false, remaining, SystemClock.elapsedRealtimeNanos(),
                )
            }
        }
        return first
    }

    private fun captureSourceFrameOnce(
        format: String,
        quality: Int,
        crop: DoubleArray,
        useArrayBuffer: Boolean,
        timeoutMs: Int,
        startedNs: Long,
    ): WebFrameResult {
        val reqId = frameReqSeq.incrementAndGet()
        val callGen = generation.get()
        val future = CompletableFuture<WebFrameResult>()
        frameChannel.register(reqId, startedNs, callGen, future)
        val deadline = SystemClock.elapsedRealtime() + timeoutMs
        main.post {
            if (future.isDone) return@post
            if (SystemClock.elapsedRealtime() >= deadline) {
                frameChannel.unregister(reqId)
                future.complete(WebFrameResult.error("webview_timeout", "captureFrame expired in main queue"))
                return@post
            }
            if (generation.get() != callGen) {
                frameChannel.unregister(reqId)
                future.complete(WebFrameResult.error("webview_call_cancelled", "captureFrame cancelled by generation change"))
                return@post
            }
            val view = webView
            if (view == null || !renderAliveFlag) {
                frameChannel.unregister(reqId)
                future.complete(WebFrameResult.error("webview_render_gone", "WebView render process unavailable"))
                return@post
            }
            if (!isOfficialCloudHost(view.url)) {
                frameChannel.unregister(reqId)
                future.complete(WebFrameResult.error("webview_page_not_ready", "Current page is not official cloud host"))
                return@post
            }
            val cropJs = "[${crop[0]},${crop[1]},${crop[2]},${crop[3]}]"
            val js = "(()=>{if(!window.m7cloud||typeof window.m7cloud.captureFrame!=='function'){" +
                "return {ok:false,errorCode:'webview_bridge_mismatch',error:'window.m7cloud.captureFrame unavailable'};}" +
                "try{return window.m7cloud.captureFrame($reqId,${Json.encode(format)},$quality,$cropJs,$useArrayBuffer)}" +
                "catch(e){return {ok:false,errorCode:'webview_frame_failed',error:String(e&&e.message?e.message:e)}}})()"
            view.evaluateJavascript(js) { raw ->
                if (future.isDone) return@evaluateJavascript
                val parsed = runCatching { Json.decode(raw) as? Map<*, *> }.getOrNull()
                if (parsed != null) {
                    frameChannel.completeWithSyncEval(reqId, parsed, SystemClock.elapsedRealtimeNanos())
                }
            }
        }
        return try {
            awaitFuture(
                future = future,
                timeoutMs = timeoutMs,
                respectCancel = true,
                onTimeout = {
                    val elapsed = ((SystemClock.elapsedRealtimeNanos() - startedNs) / 1_000_000L).coerceAtLeast(0L)
                    WebFrameResult.error("webview_timeout", "captureFrame timed out", elapsed)
                },
                onCancelled = {
                    val elapsed = ((SystemClock.elapsedRealtimeNanos() - startedNs) / 1_000_000L).coerceAtLeast(0L)
                    WebFrameResult.error("webview_call_cancelled", "captureFrame cancelled", elapsed)
                },
            )
        } finally {
            frameChannel.unregister(reqId)
        }
    }

    private fun capturePixelCopyFrame(
        reqFormat: String,
        quality: Int,
        crop: DoubleArray,
        timeoutMs: Int,
        startedNs: Long,
    ): WebFrameResult {
        val outFormat = if (reqFormat == "auto" || reqFormat == "webp") "jpeg" else reqFormat
        val future = CompletableFuture<WebFrameResult>()
        val deadline = SystemClock.elapsedRealtime() + timeoutMs
        main.post {
            if (future.isDone || SystemClock.elapsedRealtime() >= deadline) {
                future.complete(WebFrameResult.error("webview_timeout", "PixelCopy expired before dispatch"))
                return@post
            }
            val view = webView
            val window = attachedActivity?.get()?.window
            if (view == null || !renderAliveFlag || window == null || view.width <= 0 || view.height <= 0) {
                future.complete(WebFrameResult.error("webview_frame_failed", "No visible WebView window for PixelCopy"))
                return@post
            }
            val loc = IntArray(2)
            view.getLocationInWindow(loc)
            // 小窗里 WebView 是缩小显示的，按屏幕上实际画出来的大小截。
            val webW = (view.width * view.scaleX).roundToInt().coerceAtLeast(1)
            val webH = (view.height * view.scaleY).roundToInt().coerceAtLeast(1)
            val left = floor(webW * crop[0]).toInt().coerceIn(0, webW - 1)
            val top = floor(webH * crop[1]).toInt().coerceIn(0, webH - 1)
            val width = floor(webW * crop[2]).toInt().coerceIn(1, webW - left)
            val height = floor(webH * crop[3]).toInt().coerceIn(1, webH - top)
            val rect = Rect(loc[0] + left, loc[1] + top, loc[0] + left + width, loc[1] + top + height)
            val bitmap = try {
                Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888)
            } catch (error: Throwable) {
                future.complete(WebFrameResult.error("webview_frame_failed", "Bitmap allocation failed: ${error.message}"))
                return@post
            }
            try {
                PixelCopy.request(window, rect, bitmap, { code ->
                    if (code != PixelCopy.SUCCESS) {
                        bitmap.recycle()
                        val elapsed = ((SystemClock.elapsedRealtimeNanos() - startedNs) / 1_000_000L).coerceAtLeast(0L)
                        future.complete(WebFrameResult.error("webview_frame_failed", "PixelCopy failed with code $code", elapsed))
                        return@request
                    }
                    encodeExecutor.execute {
                        try {
                            val bytes = when (outFormat) {
                                "rgba" -> {
                                    val buffer = ByteBuffer.allocate(bitmap.byteCount)
                                    bitmap.copyPixelsToBuffer(buffer)
                                    buffer.array()
                                }
                                "png" -> {
                                    val out = ByteArrayOutputStream()
                                    check(bitmap.compress(Bitmap.CompressFormat.PNG, 100, out)) { "PNG encode failed" }
                                    out.toByteArray()
                                }
                                else -> {
                                    val out = ByteArrayOutputStream()
                                    check(bitmap.compress(Bitmap.CompressFormat.JPEG, quality, out)) { "JPEG encode failed" }
                                    out.toByteArray()
                                }
                            }
                            val elapsed = ((SystemClock.elapsedRealtimeNanos() - startedNs) / 1_000_000L).coerceAtLeast(0L)
                            future.complete(
                                WebFrameResult(
                                    ok = true,
                                    bytes = bytes,
                                    format = outFormat,
                                    width = width,
                                    height = height,
                                    sourceWidth = webW,
                                    sourceHeight = webH,
                                    frameSeq = pixelCopySeq.incrementAndGet(),
                                    elapsedMs = elapsed,
                                    errorCode = null,
                                    errorMessage = null,
                                )
                            )
                        } catch (error: Throwable) {
                            val elapsed = ((SystemClock.elapsedRealtimeNanos() - startedNs) / 1_000_000L).coerceAtLeast(0L)
                            future.complete(WebFrameResult.error("webview_frame_failed", "PixelCopy encode failed: ${error.message}", elapsed))
                        } finally {
                            bitmap.recycle()
                        }
                    }
                }, main)
            } catch (error: Throwable) {
                bitmap.recycle()
                future.complete(WebFrameResult.error("webview_frame_failed", "PixelCopy request failed: ${error.message}"))
            }
        }
        return awaitFuture(
            future = future,
            timeoutMs = timeoutMs,
            respectCancel = true,
            onTimeout = {
                val elapsed = ((SystemClock.elapsedRealtimeNanos() - startedNs) / 1_000_000L).coerceAtLeast(0L)
                WebFrameResult.error("webview_timeout", "PixelCopy timed out", elapsed)
            },
            onCancelled = {
                val elapsed = ((SystemClock.elapsedRealtimeNanos() - startedNs) / 1_000_000L).coerceAtLeast(0L)
                WebFrameResult.error("webview_call_cancelled", "PixelCopy cancelled", elapsed)
            },
        )
    }

    /** 7. 发送键盘输入（native 原生 KeyEvent 或 dom window.m7cloud.key）。 */
    @JvmOverloads
    fun sendKey(
        key: String,
        action: String = "tap",
        holdMs: Int = 100,
        mode: String = "native",
        timeoutMs: Int = holdMs + 3_000,
    ): String {
        val act = action.trim().lowercase()
        val inputMode = mode.trim().lowercase()
        if (act !in setOf("tap", "down", "up")) {
            return errorJson("invalid_argument", "Unsupported key action: $act")
        }
        if (inputMode !in setOf("native", "dom")) {
            return errorJson("invalid_argument", "Unsupported key mode: $inputMode")
        }
        val clampedHold = holdMs.coerceIn(30, 2_000)
        val effectiveTimeout = timeoutMs.coerceAtLeast(if (act == "tap") clampedHold + 1_000 else 1_000)
        val callGen = generation.get()

        if (inputMode == "native") {
            val code = keyCodeForName(key)
                ?: return errorJson("invalid_argument", "Unsupported native key: $key")
            return executeOnMain(effectiveTimeout, respectCancel = true) { out ->
                val view = webView
                if (view == null || !renderAliveFlag) {
                    out.complete(errorJson("webview_render_gone", "WebView render process unavailable"))
                    return@executeOnMain
                }
                if (pausedFlag || generation.get() != callGen) {
                    out.complete(errorJson("webview_call_cancelled", "Key input cancelled"))
                    return@executeOnMain
                }
                when (act) {
                    "down" -> {
                        dispatchNativeKeyOnMain(view, code, down = true)
                        armNativeKeySafetyReleaseOnMain(code, callGen)
                        out.complete(keyOkJson("native"))
                    }
                    "up" -> {
                        cancelNativeKeyTimerOnMain(code)
                        heldNativeKeys.remove(code)
                        dispatchNativeKeyOnMain(view, code, down = false)
                        out.complete(keyOkJson("native"))
                    }
                    "tap" -> {
                        dispatchNativeKeyOnMain(view, code, down = true)
                        armNativeKeySafetyReleaseOnMain(code, callGen)
                        main.postDelayed({
                            if (generation.get() != callGen) {
                                out.complete(errorJson("webview_call_cancelled", "Key tap cancelled during hold"))
                                return@postDelayed
                            }
                            cancelNativeKeyTimerOnMain(code)
                            if (heldNativeKeys.remove(code)) {
                                webView?.takeIf { renderAliveFlag }?.let { dispatchNativeKeyOnMain(it, code, down = false) }
                            }
                            out.complete(keyOkJson("native"))
                        }, clampedHold.toLong())
                    }
                }
            } ?: errorJson("webview_timeout", "sendKey timed out")
        }

        // mode == "dom"
        return executeOnMain(effectiveTimeout, respectCancel = true) { out ->
            val view = webView
            if (view == null || !renderAliveFlag) {
                out.complete(errorJson("webview_render_gone", "WebView render process unavailable"))
                return@executeOnMain
            }
            if (pausedFlag || generation.get() != callGen) {
                out.complete(errorJson("webview_call_cancelled", "DOM key input cancelled"))
                return@executeOnMain
            }
            if (!isOfficialCloudHost(view.url)) {
                out.complete(errorJson("webview_page_not_ready", "Current page is not official cloud host"))
                return@executeOnMain
            }
            val keyJson = Json.encode(key)
            fun dispatchDomKey(down: Boolean, onDone: (Map<*, *>?) -> Unit) {
                val js = "(()=>{if(!window.m7cloud||typeof window.m7cloud.key!=='function'){" +
                    "return {ok:false,code:'webview_bridge_mismatch',message:'window.m7cloud.key unavailable'};}" +
                    "try{return window.m7cloud.key($keyJson,$down)}catch(e){return {ok:false,code:'webview_input_unresponsive',message:String(e&&e.message?e.message:e)}}})()"
                view.evaluateJavascript(js) { raw ->
                    onDone(runCatching { Json.decode(raw) as? Map<*, *> }.getOrNull())
                }
            }
            when (act) {
                "down" -> dispatchDomKey(true) { resp ->
                    if (resp?.get("ok") == true) {
                        heldDomKeys.add(key)
                        out.complete(keyOkJson("dom"))
                    } else {
                        out.complete(bridgeErrorJson(resp, "webview_input_unresponsive", "DOM key down failed"))
                    }
                }
                "up" -> dispatchDomKey(false) { resp ->
                    heldDomKeys.remove(key)
                    if (resp?.get("ok") == true) {
                        out.complete(keyOkJson("dom"))
                    } else {
                        out.complete(bridgeErrorJson(resp, "webview_input_unresponsive", "DOM key up failed"))
                    }
                }
                "tap" -> dispatchDomKey(true) { resp ->
                    if (resp?.get("ok") != true) {
                        out.complete(bridgeErrorJson(resp, "webview_input_unresponsive", "DOM key tap down failed"))
                        return@dispatchDomKey
                    }
                    heldDomKeys.add(key)
                    main.postDelayed({
                        if (generation.get() != callGen) {
                            out.complete(errorJson("webview_call_cancelled", "DOM key tap cancelled during hold"))
                            return@postDelayed
                        }
                        heldDomKeys.remove(key)
                        if (webView == null || !renderAliveFlag) {
                            out.complete(errorJson("webview_render_gone", "WebView render process gone during key tap"))
                            return@postDelayed
                        }
                        dispatchDomKey(false) { upResp ->
                            if (upResp?.get("ok") == true) out.complete(keyOkJson("dom"))
                            else out.complete(bridgeErrorJson(upResp, "webview_input_unresponsive", "DOM key tap up failed"))
                        }
                    }, clampedHold.toLong())
                }
            }
        } ?: errorJson("webview_timeout", "sendKey timed out")
    }

    /** 8. 发送鼠标操作（逻辑坐标 1920×1080；dom 走 window.m7cloud.mouse，touch 走 dispatchTouchEvent）。 */
    @JvmOverloads
    fun sendMouse(
        action: String,
        x: Double,
        y: Double,
        endX: Double = x,
        endY: Double = y,
        durationMs: Int = 0,
        wheelDeltaY: Double = 0.0,
        mode: String = "dom",
        timeoutMs: Int = durationMs + 3_000,
    ): String {
        val act = action.trim().lowercase()
        val inputMode = mode.trim().lowercase()
        if (act !in setOf("click", "down", "up", "move", "drag", "wheel")) {
            return errorJson("invalid_argument", "Unsupported mouse action: $act")
        }
        if (inputMode !in setOf("dom", "touch")) {
            return errorJson("invalid_argument", "Unsupported mouse mode: $inputMode")
        }
        if (act == "wheel") {
            if (!wheelDeltaY.isFinite()) return errorJson("invalid_argument", "wheelDeltaY must be finite")
            if (inputMode == "touch") return errorJson("invalid_argument", "touch mode does not support wheel")
        } else {
            if (!x.isFinite() || !y.isFinite() || x < 0.0 || x > LOGICAL_WIDTH || y < 0.0 || y > LOGICAL_HEIGHT) {
                return errorJson("invalid_argument", "Coordinates ($x, $y) outside logical 1920x1080 frame")
            }
            if (act == "drag" && (!endX.isFinite() || !endY.isFinite() || endX < 0.0 || endX > LOGICAL_WIDTH || endY < 0.0 || endY > LOGICAL_HEIGHT)) {
                return errorJson("invalid_argument", "End coordinates ($endX, $endY) outside logical 1920x1080 frame")
            }
        }

        val dragDuration = durationMs.coerceIn(100, 2_000)
        val effectiveTimeout = timeoutMs.coerceAtLeast(if (act == "drag") dragDuration + 1_500 else 1_500)
        val callGen = generation.get()

        if (inputMode == "touch") {
            return executeOnMain(effectiveTimeout, respectCancel = true) { out ->
                val view = webView
                if (view == null || !renderAliveFlag || view.width <= 0 || view.height <= 0) {
                    out.complete(errorJson("webview_input_unresponsive", "WebView surface unavailable for touch"))
                    return@executeOnMain
                }
                if (pausedFlag || generation.get() != callGen) {
                    out.complete(errorJson("webview_call_cancelled", "Touch input cancelled"))
                    return@executeOnMain
                }
                val scaleX = view.width / LOGICAL_WIDTH.toFloat()
                val scaleY = view.height / LOGICAL_HEIGHT.toFloat()
                val px = (x * scaleX).toFloat()
                val py = (y * scaleY).toFloat()
                val endPx = (endX * scaleX).toFloat()
                val endPy = (endY * scaleY).toFloat()
                when (act) {
                    "move" -> {
                        dispatchTouchOnMain(view, if (touchHeld) MotionEvent.ACTION_MOVE else MotionEvent.ACTION_HOVER_MOVE, px, py)
                        out.complete(mouseOkJson("touch"))
                    }
                    "down" -> {
                        dispatchTouchOnMain(view, MotionEvent.ACTION_DOWN, px, py)
                        out.complete(mouseOkJson("touch"))
                    }
                    "up" -> {
                        dispatchTouchOnMain(view, MotionEvent.ACTION_UP, px, py)
                        out.complete(mouseOkJson("touch"))
                    }
                    "click" -> {
                        dispatchTouchOnMain(view, MotionEvent.ACTION_DOWN, px, py)
                        main.postDelayed({
                            if (generation.get() != callGen) {
                                out.complete(errorJson("webview_call_cancelled", "Touch click cancelled"))
                                return@postDelayed
                            }
                            webView?.takeIf { renderAliveFlag }?.let { dispatchTouchOnMain(it, MotionEvent.ACTION_UP, px, py) }
                            out.complete(mouseOkJson("touch"))
                        }, 70L)
                    }
                    "drag" -> {
                        dispatchTouchOnMain(view, MotionEvent.ACTION_DOWN, px, py)
                        val steps = 10
                        for (step in 1..steps) {
                            val progress = step.toFloat() / steps
                            val curX = px + (endPx - px) * progress
                            val curY = py + (endPy - py) * progress
                            main.postDelayed({
                                if (generation.get() == callGen) {
                                    webView?.takeIf { renderAliveFlag }?.let { dispatchTouchOnMain(it, MotionEvent.ACTION_MOVE, curX, curY) }
                                }
                            }, (dragDuration * step / steps).toLong())
                        }
                        main.postDelayed({
                            if (generation.get() != callGen) {
                                out.complete(errorJson("webview_call_cancelled", "Touch drag cancelled"))
                                return@postDelayed
                            }
                            webView?.takeIf { renderAliveFlag }?.let { dispatchTouchOnMain(it, MotionEvent.ACTION_UP, endPx, endPy) }
                            out.complete(mouseOkJson("touch"))
                        }, dragDuration + 10L)
                    }
                }
            } ?: errorJson("webview_timeout", "sendMouse(touch) timed out")
        }

        // mode == "dom"
        return executeOnMain(effectiveTimeout, respectCancel = true) { out ->
            val view = webView
            if (view == null || !renderAliveFlag) {
                out.complete(errorJson("webview_render_gone", "WebView render process unavailable"))
                return@executeOnMain
            }
            if (pausedFlag || generation.get() != callGen) {
                out.complete(errorJson("webview_call_cancelled", "DOM mouse input cancelled"))
                return@executeOnMain
            }
            if (!isOfficialCloudHost(view.url)) {
                out.complete(errorJson("webview_page_not_ready", "Current page is not official cloud host"))
                return@executeOnMain
            }

            fun evalMouse(argsJs: String, onDone: (Map<*, *>?) -> Unit) {
                val js = "(()=>{if(!window.m7cloud||typeof window.m7cloud.mouse!=='function'){" +
                    "return {ok:false,code:'webview_bridge_mismatch',message:'window.m7cloud.mouse unavailable'};}" +
                    "try{return window.m7cloud.mouse($argsJs)}catch(e){return {ok:false,code:'webview_input_unresponsive',message:String(e&&e.message?e.message:e)}}})()"
                view.evaluateJavascript(js) { raw ->
                    onDone(runCatching { Json.decode(raw) as? Map<*, *> }.getOrNull())
                }
            }

            val altHeld = KeyEvent.KEYCODE_ALT_LEFT in heldNativeKeys || KeyEvent.KEYCODE_ALT_RIGHT in heldNativeKeys
            val shiftHeld = KeyEvent.KEYCODE_SHIFT_LEFT in heldNativeKeys || KeyEvent.KEYCODE_SHIFT_RIGHT in heldNativeKeys
            val ctrlHeld = KeyEvent.KEYCODE_CTRL_LEFT in heldNativeKeys || KeyEvent.KEYCODE_CTRL_RIGHT in heldNativeKeys
            val modExtraJs = "{altKey:$altHeld,shiftKey:$shiftHeld,ctrlKey:$ctrlHeld}"

            when (act) {
                "wheel" -> {
                    val safeX = if (x.isFinite()) x else LOGICAL_WIDTH / 2.0
                    val safeY = if (y.isFinite()) y else LOGICAL_HEIGHT / 2.0
                    evalMouse("'wheel',$safeX,$wheelDeltaY,{x:$safeX,y:$safeY,deltaY:$wheelDeltaY,altKey:$altHeld,shiftKey:$shiftHeld,ctrlKey:$ctrlHeld}") { resp ->
                        if (resp?.get("ok") == true) out.complete(mouseOkJson("dom"))
                        else out.complete(bridgeErrorJson(resp, "webview_input_unresponsive", "DOM wheel failed"))
                    }
                }
                "drag" -> {
                    evalMouse("'down',$x,$y,$modExtraJs") { downResp ->
                        if (downResp?.get("ok") != true) {
                            out.complete(bridgeErrorJson(downResp, "webview_input_unresponsive", "DOM drag down failed"))
                            return@evalMouse
                        }
                        val steps = 10
                        for (step in 1..steps) {
                            val progress = step.toDouble() / steps
                            val curX = x + (endX - x) * progress
                            val curY = y + (endY - y) * progress
                            main.postDelayed({
                                if (generation.get() == callGen && webView != null && renderAliveFlag) {
                                    evalMouse("'move',$curX,$curY,$modExtraJs") {}
                                }
                            }, (dragDuration * step / steps).toLong())
                        }
                        main.postDelayed({
                            if (generation.get() != callGen) {
                                out.complete(errorJson("webview_call_cancelled", "DOM drag cancelled"))
                                return@postDelayed
                            }
                            if (webView == null || !renderAliveFlag) {
                                out.complete(errorJson("webview_render_gone", "WebView render process gone during drag"))
                                return@postDelayed
                            }
                            evalMouse("'up',$endX,$endY,$modExtraJs") { upResp ->
                                if (upResp?.get("ok") == true) out.complete(mouseOkJson("dom"))
                                else out.complete(bridgeErrorJson(upResp, "webview_input_unresponsive", "DOM drag up failed"))
                            }
                        }, dragDuration + 10L)
                    }
                }
                else -> {
                    evalMouse("${Json.encode(act)},$x,$y,$modExtraJs") { resp ->
                        if (resp?.get("ok") == true) out.complete(mouseOkJson("dom"))
                        else out.complete(bridgeErrorJson(resp, "webview_input_unresponsive", "DOM mouse $act failed"))
                    }
                }
            }
        } ?: errorJson("webview_timeout", "sendMouse(dom) timed out")
    }

    /** 9. 发送视角相对位移（window.m7cloud.relative(dx, dy)）。 */
    @JvmOverloads
    fun sendRelativeMove(dx: Double, dy: Double, timeoutMs: Int = 3_000): String {
        if (!dx.isFinite() || !dy.isFinite() || abs(dx) > 2000.0 || abs(dy) > 2000.0) {
            return errorJson("invalid_argument", "Relative move ($dx, $dy) must be finite and within [-2000, 2000]")
        }
        val effectiveTimeout = timeoutMs.coerceAtLeast(500)
        val callGen = generation.get()
        return executeOnMain(effectiveTimeout, respectCancel = true) { out ->
            val view = webView
            if (view == null || !renderAliveFlag) {
                out.complete(errorJson("webview_render_gone", "WebView render process unavailable"))
                return@executeOnMain
            }
            if (pausedFlag || generation.get() != callGen) {
                out.complete(errorJson("webview_call_cancelled", "Relative move cancelled"))
                return@executeOnMain
            }
            if (!isOfficialCloudHost(view.url)) {
                out.complete(errorJson("webview_page_not_ready", "Current page is not official cloud host"))
                return@executeOnMain
            }
            val js = "(()=>{if(!window.m7cloud||typeof window.m7cloud.relative!=='function'){" +
                "return {ok:false,code:'webview_bridge_mismatch',message:'window.m7cloud.relative unavailable'};}" +
                "try{return window.m7cloud.relative($dx,$dy)}catch(e){return {ok:false,code:'webview_input_unresponsive',message:String(e&&e.message?e.message:e)}}})()"
            view.evaluateJavascript(js) { raw ->
                val resp = runCatching { Json.decode(raw) as? Map<*, *> }.getOrNull()
                if (resp?.get("ok") == true) {
                    val path = (resp["path"] as? String) ?: (resp["source"] as? String) ?: "dom"
                    out.complete(Json.encode(linkedMapOf<String, Any?>("ok" to true, "path" to path)))
                } else {
                    out.complete(bridgeErrorJson(resp, "webview_input_unresponsive", "Relative move failed"))
                }
            }
        } ?: errorJson("webview_timeout", "sendRelativeMove timed out")
    }

    /** 10. 立即释放全部原生按键、触摸与 DOM 键鼠状态；永不阻塞在暂停卡点上。 */
    fun releaseAllInputs(): String {
        generation.incrementAndGet()
        if (Looper.myLooper() == Looper.getMainLooper()) {
            releaseAllOnMain()
            return okJson()
        }
        val future = CompletableFuture<String>()
        main.post {
            runCatching { releaseAllOnMain() }
                .onSuccess { future.complete(okJson()) }
                .onFailure { future.complete(errorJson("release_failed", it.message ?: it.javaClass.simpleName)) }
        }
        return runCatching { future.get(2_000, TimeUnit.MILLISECONDS) }
            .getOrElse { errorJson("webview_timeout", "releaseAllInputs timed out") }
    }

    /** 11. 若在排队先走官方退出排队接口，否则调用 stopGame() 并轮询确认断开；收尾强制重置 WebView 状态，永不因任务取消而跳过。 */
    @JvmOverloads
    fun exitCloudGame(timeoutMs: Int = 8_000): String {
        val effectiveTimeout = timeoutMs.coerceAtLeast(1_000)
        val deadline = SystemClock.elapsedRealtime() + effectiveTimeout
        releaseAllInputs()

        var preProbe = probePageNoCancel(minOf(effectiveTimeout, 1_500))
        if (isProbeQueuing(preProbe)) {
            var leftByAction = false
            var bridgeFailed = false
            var transitionedToGame = false
            while (SystemClock.elapsedRealtime() < deadline) {
                if (!renderAliveFlag || webView == null) {
                    resetSessionStateSync()
                    return Json.encode(linkedMapOf("ok" to true, "disconnected" to true, "leftQueue" to true))
                }
                val leaveResp = callLeaveQueueOnMain(minOf(2_000, (deadline - SystemClock.elapsedRealtime()).toInt().coerceAtLeast(400)))
                val leaveMap = runCatching { Json.decode(leaveResp) as? Map<*, *> }.getOrNull()
                val leaveOk = leaveMap?.get("ok") == true
                val leaveCode = (leaveMap?.get("code") as? String) ?: (leaveMap?.get("errorCode") as? String)
                val action = leaveMap?.get("action") as? String
                if (action == "confirm_leave_queue" || action == "clicked_and_confirmed") {
                    leftByAction = true
                }
                if (!leaveOk && leaveCode == "webview_bridge_mismatch") {
                    bridgeFailed = true
                    break
                }
                try {
                    Thread.sleep(minOf(200L, (deadline - SystemClock.elapsedRealtime()).coerceAtLeast(1L)))
                } catch (_: InterruptedException) {
                    Thread.currentThread().interrupt()
                    break
                }
                val probe = probePageNoCancel(minOf(1_500, (deadline - SystemClock.elapsedRealtime()).toInt().coerceAtLeast(300)))
                preProbe = probe
                if (!isProbeQueuing(probe)) {
                    if (isProbeDisconnected(probe)) {
                        if (leftByAction) {
                            // 官方 exitQueue() 先切回大厅再异步发 POST /dispatcher/api/leaveDispatchQueue，留出短暂窗口让请求落达服务端。
                            val settleMs = minOf(700L, (deadline - SystemClock.elapsedRealtime()).coerceAtLeast(0L))
                            if (settleMs > 0L) {
                                try {
                                    Thread.sleep(settleMs)
                                } catch (_: InterruptedException) {
                                    Thread.currentThread().interrupt()
                                }
                            }
                        }
                        resetSessionStateSync()
                        recordEvent("exit_queue_left", "confirmed=$leftByAction,reset=blank")
                        return Json.encode(linkedMapOf("ok" to true, "disconnected" to true, "leftQueue" to true))
                    }
                    // 刚巧在退排瞬间排到并切入游戏加载/串流，继续走下方 stopGame() 断开。
                    transitionedToGame = true
                    break
                }
            }
            if (!transitionedToGame) {
                resetSessionStateSync()
                recordEvent("exit_queue_timeout_blank", if (bridgeFailed) "bridge_mismatch" else "forced about:blank")
                return errorJson(
                    if (bridgeFailed) "webview_bridge_mismatch" else "cleanup_pending",
                    "Timed out leaving cloud game queue; navigated to about:blank",
                )
            }
        }

        // 未进入游戏（如未登录、大厅、选队弹窗、报错弹窗或播放器未加载）时直接确认已断开并重置页面状态，避免残留弹窗或前端状态。
        if (isProbeDisconnected(preProbe)) {
            resetSessionStateSync()
            recordEvent("exit_already_disconnected", "pre_probe,reset=blank")
            return Json.encode(linkedMapOf("ok" to true, "disconnected" to true))
        }

        val stopResp = executeOnMain(minOf(effectiveTimeout, 2_500), respectCancel = false) { out ->
            val view = webView
            if (view == null || !renderAliveFlag || !isOfficialCloudHost(view.url)) {
                out.complete(Json.encode(linkedMapOf("ok" to true, "disconnected" to true)))
                return@executeOnMain
            }
            val js = "(()=>{if(!window.m7cloud||typeof window.m7cloud.stopGame!=='function'){" +
                "return {ok:false,code:'webview_bridge_mismatch',message:'window.m7cloud.stopGame unavailable'};}" +
                "try{return window.m7cloud.stopGame()}catch(e){return {ok:false,code:'webview_bridge_mismatch',message:String(e&&e.message?e.message:e)}}})()"
            view.evaluateJavascript(js) { raw ->
                val map = runCatching { Json.decode(raw) as? Map<*, *> }.getOrNull()
                if (map == null) {
                    out.complete(errorJson("webview_bridge_mismatch", "stopGame() returned non-object"))
                } else {
                    out.complete(Json.encode(map))
                }
            }
        } ?: errorJson("webview_timeout", "stopGame call timed out")

        val stopMap = runCatching { Json.decode(stopResp) as? Map<*, *> }.getOrNull()
        if (stopMap?.get("disconnected") == true && stopMap["ok"] == true) {
            resetSessionStateSync()
            return Json.encode(linkedMapOf("ok" to true, "disconnected" to true))
        }
        val stopOk = stopMap?.get("ok") == true
        val stopCode = (stopMap?.get("code") as? String) ?: (stopMap?.get("errorCode") as? String)
        if (!stopOk && stopCode == "webview_bridge_mismatch") {
            resetSessionStateSync()
            recordEvent("exit_fallback_blank", "bridge_mismatch")
            return errorJson("webview_bridge_mismatch", (stopMap?.get("message") as? String) ?: "stopGame unavailable; navigated to about:blank")
        }

        // 轮询 probe() 至 !connected && !started 且播放器卸载。
        while (SystemClock.elapsedRealtime() < deadline) {
            if (!renderAliveFlag || webView == null) {
                resetSessionStateSync()
                return Json.encode(linkedMapOf("ok" to true, "disconnected" to true))
            }
            val probe = probePageNoCancel(minOf(1_500, (deadline - SystemClock.elapsedRealtime()).toInt().coerceAtLeast(300)))
            if (isProbeDisconnected(probe)) {
                resetSessionStateSync()
                recordEvent("exit_confirmed", "disconnected=true,reset=blank")
                return Json.encode(linkedMapOf("ok" to true, "disconnected" to true))
            }
            try {
                Thread.sleep(minOf(250L, (deadline - SystemClock.elapsedRealtime()).coerceAtLeast(1L)))
            } catch (_: InterruptedException) {
                Thread.currentThread().interrupt()
                break
            }
        }
        // 超时兜底：强制导航 about:blank 断开 WebRTC 串流，避免白耗免费时长。
        resetSessionStateSync()
        recordEvent("exit_timeout_blank", "forced about:blank")
        return errorJson("cleanup_pending", "Timed out confirming cloud game disconnect; navigated to about:blank")
    }

    /**
     * 任务收尾兜底：强制重置 WebView 页面状态至 about:blank，清理残余弹窗、排队轮询定时器与前端内存态，
     * 同时持久化并保留登录态 Cookie；登录竖屏模式期间不干扰用户登录。
     */
    fun resetSessionState(): String {
        if (viewportModeValue == MODE_LOGIN_PORTRAIT) {
            return okJson()
        }
        return executeOnMain(3_000, respectCancel = false) { out ->
            if (viewportModeValue != MODE_LOGIN_PORTRAIT) {
                resetSessionStateOnMain()
            }
            out.complete(okJson())
        } ?: errorJson("webview_timeout", "resetSessionState timed out")
    }

    /** 12. 写入 Android 系统剪贴板，并经页面 bridge.setClipboard 同步到远端云游戏剪贴板（供兑换码步骤使用）。 */
    fun setClipboard(text: String): String {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            return setClipboardSyncFallbackOnMain(text)
        }
        return executeOnMain(2_000, respectCancel = false) { out ->
            val copied = runCatching {
                val cm = appContext.getSystemService(ClipboardManager::class.java)
                cm.setPrimaryClip(ClipData.newPlainText("m7a", text))
            }
            if (copied.isFailure) {
                out.complete(errorJson("clipboard_failed", copied.exceptionOrNull()?.message ?: "Clipboard error"))
                return@executeOnMain
            }
            val view = webView
            if (view == null || !renderAliveFlag) {
                out.complete(errorJson("webview_render_gone", "WebView render process unavailable"))
                return@executeOnMain
            }
            if (!isOfficialCloudHost(view.url)) {
                out.complete(errorJson("webview_page_not_ready", "setClipboard requires official cloud host"))
                return@executeOnMain
            }
            val quoted = Json.encode(text)
            val js = "(()=>{try{if(!window.m7cloud||typeof window.m7cloud.setClipboard!=='function'){" +
                "return {ok:false,code:'webview_bridge_mismatch',message:'m7cloud.setClipboard unavailable'};" +
                "}return window.m7cloud.setClipboard($quoted);}catch(e){" +
                "return {ok:false,code:'clipboard_failed',message:String(e&&e.message?e.message:e)};}})()"
            view.evaluateJavascript(js) { raw ->
                val map = runCatching { Json.decode(raw) as? Map<*, *> }.getOrNull()
                if (map == null) {
                    out.complete(errorJson("clipboard_failed", "Failed to parse setClipboard response"))
                } else {
                    out.complete(Json.encode(map))
                }
            }
        } ?: errorJson("webview_timeout", "setClipboard timed out")
    }

    private fun setClipboardSyncFallbackOnMain(text: String): String {
        val copied = runCatching {
            val cm = appContext.getSystemService(ClipboardManager::class.java)
            cm.setPrimaryClip(ClipData.newPlainText("m7a", text))
        }
        if (copied.isFailure) {
            return errorJson("clipboard_failed", copied.exceptionOrNull()?.message ?: "Clipboard error")
        }
        val view = webView
        if (view != null && renderAliveFlag && isOfficialCloudHost(view.url)) {
            val quoted = Json.encode(text)
            view.evaluateJavascript(
                "(()=>{try{if(window.m7cloud&&typeof window.m7cloud.setClipboard==='function'){window.m7cloud.setClipboard($quoted);}}catch(_){}})()",
                null,
            )
        }
        return okJson()
    }

    /** 13. 强制持久化登录 Cookie。 */
    fun flushCookies() {
        runCatching { CookieManager.getInstance().flush() }
    }

    /**
     * 清除网页云游戏登录态：清掉当前页存储、销毁现有 WebView（连同 sessionStorage 与内存状态）、
     * 清空 WebStorage、HTTP 认证与全部 Cookie，并等待 Cookie 删除回调完成并刷盘。
     */
    @JvmOverloads
    fun clearLoginData(timeoutMs: Int = 5_000): String {
        val effectiveTimeout = timeoutMs.coerceAtLeast(1_000)
        return executeOnMain(effectiveTimeout, respectCancel = false) { out ->
            generation.incrementAndGet()
            frameChannel.failAll("webview_call_cancelled", "Web login cleared")
            for (timer in nativeKeyTimers.values) main.removeCallbacks(timer)
            nativeKeyTimers.clear()
            heldNativeKeys.clear()
            heldDomKeys.clear()
            touchHeld = false
            closePopupOnMain()

            val finishClear: () -> Unit = {
                webView?.let { oldView ->
                    runCatching {
                        oldView.stopLoading()
                        oldView.clearHistory()
                        oldView.clearCache(true)
                        oldView.clearFormData()
                    }
                    hostWrapperLayout?.removeView(oldView)
                    runCatching { oldView.destroy() }
                }
                webView = null
                bridgeReadyFlag = false
                mainFrameLoadFailed = false
                currentUrl = ""
                renderAliveFlag = true
                runCatching { WebViewDatabase.getInstance(appContext).clearHttpAuthUsernamePassword() }

                var cookiesDone = false
                var storageDone = false
                var removedCookies: Boolean? = null
                var completed = false
                val completeNow = Runnable {
                    if (!completed) {
                        completed = true
                        recordEvent("login_cleared", "removed=$removedCookies,storage=$storageDone")
                        out.complete(okJson())
                    }
                }
                fun tryComplete() {
                    if (cookiesDone && storageDone) {
                        main.removeCallbacks(completeNow)
                        completeNow.run()
                    }
                }
                main.postDelayed(completeNow, 2_000L)

                val storage = runCatching { WebStorage.getInstance() }.getOrNull()
                if (storage == null) {
                    storageDone = true
                } else {
                    runCatching {
                        storage.deleteAllData()
                        // getOrigins 排在同一个 quota 队列后方，收到回调可确认 deleteAllData 已执行完成。
                        storage.getOrigins {
                            storageDone = true
                            tryComplete()
                        }
                    }.onFailure {
                        storageDone = true
                    }
                }

                val cookies = runCatching { CookieManager.getInstance() }.getOrNull()
                if (cookies == null) {
                    cookiesDone = true
                    tryComplete()
                } else {
                    runCatching {
                        cookies.removeAllCookies { removed ->
                            runCatching { cookies.flush() }
                            removedCookies = removed
                            cookiesDone = true
                            tryComplete()
                        }
                    }.onFailure {
                        cookiesDone = true
                        tryComplete()
                    }
                }
            }

            val existing = webView
            if (existing != null && renderAliveFlag && isOfficialCloudHost(existing.url)) {
                var finished = false
                val runOnce = Runnable {
                    if (!finished) {
                        finished = true
                        finishClear()
                    }
                }
                main.postDelayed(runOnce, 500L)
                runCatching {
                    existing.evaluateJavascript(
                        "(()=>{try{window.localStorage&&window.localStorage.clear();}catch(e){}" +
                            "try{window.sessionStorage&&window.sessionStorage.clear();}catch(e){}return true;})()",
                    ) {
                        main.removeCallbacks(runOnce)
                        runOnce.run()
                    }
                }.onFailure {
                    main.removeCallbacks(runOnce)
                    runOnce.run()
                }
            } else {
                finishClear()
            }
        } ?: errorJson("webview_timeout", "clearLoginData timed out")
    }

    // ==================== 内部实现（主线程 WebView 管理） ====================

    private fun probePageNoCancel(timeoutMs: Int): String = executeOnMain(timeoutMs, respectCancel = false) { out ->
        val view = webView
        if (view == null || !renderAliveFlag) {
            out.complete(Json.encode(linkedMapOf("ok" to true, "connected" to false, "started" to false)))
            return@executeOnMain
        }
        if (mainFrameLoadFailed || !isOfficialCloudHost(view.url)) {
            out.complete(Json.encode(linkedMapOf("ok" to true, "connected" to false, "started" to false)))
            return@executeOnMain
        }
        val js = "(()=>{if(!window.m7cloud||typeof window.m7cloud.probe!=='function'){" +
            "if(!document.querySelector('.game-player')&&!document.querySelector(\"[class*='waiting-in-queue']\")){return {ok:true,connected:false,started:false};}" +
            "return {ok:false};}" +
            "try{return window.m7cloud.probe()}catch(e){return {ok:false}}})()"
        view.evaluateJavascript(js) { raw ->
            val map = runCatching { Json.decode(raw) as? Map<*, *> }.getOrNull()
            out.complete(if (map != null) Json.encode(map) else errorJson("webview_bridge_mismatch", "probe failed"))
        }
    } ?: errorJson("webview_timeout", "probe timed out")

    private fun callLeaveQueueOnMain(timeoutMs: Int): String = executeOnMain(timeoutMs, respectCancel = false) { out ->
        val view = webView
        if (view == null || !renderAliveFlag || !isOfficialCloudHost(view.url)) {
            out.complete(Json.encode(linkedMapOf("ok" to true, "action" to "not_queuing", "queuing" to false)))
            return@executeOnMain
        }
        val js = "(()=>{if(!window.m7cloud||typeof window.m7cloud.leaveQueue!=='function'){" +
            "return {ok:false,code:'webview_bridge_mismatch',message:'window.m7cloud.leaveQueue unavailable'};}" +
            "try{return window.m7cloud.leaveQueue()}catch(e){return {ok:false,code:'webview_bridge_mismatch',message:String(e&&e.message?e.message:e)}}})()"
        view.evaluateJavascript(js) { raw ->
            val map = runCatching { Json.decode(raw) as? Map<*, *> }.getOrNull()
            out.complete(if (map != null) Json.encode(map) else errorJson("webview_bridge_mismatch", "leaveQueue() returned non-object"))
        }
    } ?: errorJson("webview_timeout", "leaveQueue call timed out")

    private fun resetSessionStateSync() {
        if (viewportModeValue == MODE_LOGIN_PORTRAIT) return
        val done = executeOnMain(2_000, respectCancel = false) { out ->
            if (viewportModeValue != MODE_LOGIN_PORTRAIT) {
                resetSessionStateOnMain()
            }
            out.complete("ok")
        }
        if (done == null) {
            runOnMain {
                if (viewportModeValue != MODE_LOGIN_PORTRAIT) {
                    resetSessionStateOnMain()
                }
            }
        }
    }

    private fun resetSessionStateOnMain() {
        val view = webView
        val alreadyBlank = currentUrl.equals("about:blank", ignoreCase = true) &&
            !bridgeReadyFlag &&
            popupWebView == null &&
            (view == null || !renderAliveFlag || view.url.orEmpty().equals("about:blank", ignoreCase = true))
        generation.incrementAndGet()
        frameChannel.failAll("webview_call_cancelled", "WebView session reset")
        releaseAllOnMain()
        closePopupOnMain()
        if (alreadyBlank) {
            return
        }
        if (view != null && renderAliveFlag) {
            runCatching { CookieManager.getInstance().flush() }
            runCatching { view.stopLoading() }
            view.loadUrl("about:blank")
        }
        currentUrl = "about:blank"
        bridgeReadyFlag = false
        mainFrameLoadFailed = false
        fittedViewportWidth = 0
        recordEvent("session_reset_blank", "forced about:blank")
    }

    private fun ensureWebViewOnMain(): AspectFrameLayout {
        val existingLayout = hostWrapperLayout
        if (webView != null && existingLayout != null && renderAliveFlag) {
            return existingLayout
        }
        val wrapperCtx = contextWrapper ?: MutableContextWrapper(appContext).also { contextWrapper = it }
        val layout = existingLayout ?: AspectFrameLayout(wrapperCtx).apply {
            setBackgroundColor(Color.BLACK)
        }.also { hostWrapperLayout = it }

        val overlay = popupLayer ?: FrameLayout(wrapperCtx).apply {
            setBackgroundColor(0xE6000000.toInt())
            visibility = View.GONE
        }.also { popupLayer = it }

        webMessageSupported = runCatching { WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_LISTENER) }.getOrDefault(false)
        arrayBufferSupported = runCatching { WebViewFeature.isFeatureSupported(WebViewFeature.WEB_MESSAGE_ARRAY_BUFFER) }.getOrDefault(false)
        docStartScriptSupported = runCatching { WebViewFeature.isFeatureSupported(WebViewFeature.DOCUMENT_START_SCRIPT) }.getOrDefault(false)

        val view = WebView(wrapperCtx)
        val defaultUa = runCatching { view.settings.userAgentString }.getOrNull()
        val pkgInfo = readWebViewPackageInfo(defaultUa)
        rememberDefaultUserAgent(pkgInfo.provider, pkgInfo.versionName, defaultUa)
        cachedChromeMajor = pkgInfo.majorVersion
        WebView.setWebContentsDebuggingEnabled(false)
        view.setBackgroundColor(Color.BLACK)

        val cookies = CookieManager.getInstance()
        cookies.setAcceptCookie(true)
        cookies.setAcceptThirdPartyCookies(view, true)

        view.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            userAgentString = uaForViewportMode(viewportModeValue, cachedChromeMajor)
            useWideViewPort = true
            loadWithOverviewMode = (viewportModeValue == MODE_GAME_1080)
            builtInZoomControls = true
            displayZoomControls = false
            mediaPlaybackRequiresUserGesture = false
            allowFileAccess = false
            allowContentAccess = false
            setSupportMultipleWindows(true)
            javaScriptCanOpenWindowsAutomatically = true
        }

        if (webMessageSupported) {
            WebViewCompat.addWebMessageListener(
                view,
                FRAME_CHANNEL_NAME,
                setOf(OFFICIAL_ORIGIN),
            ) { _, message, _, isMainFrame, _ ->
                if (!isMainFrame) return@addWebMessageListener
                handleFrameChannelMessage(message)
            }
        }

        val script = loadBridgeScript()
        if (docStartScriptSupported && script != null) {
            WebViewCompat.addDocumentStartJavaScript(view, script, setOf(OFFICIAL_ORIGIN))
        }

        view.webChromeClient = object : WebChromeClient() {
            override fun onConsoleMessage(consoleMessage: ConsoleMessage): Boolean {
                if (consoleMessage.messageLevel() == ConsoleMessage.MessageLevel.ERROR) {
                    recordEvent("console_error", consoleMessage.message().take(180))
                }
                return false
            }

            override fun onCreateWindow(
                view: WebView,
                isDialog: Boolean,
                isUserGesture: Boolean,
                resultMsg: Message?,
            ): Boolean {
                val transport = resultMsg?.obj as? WebView.WebViewTransport ?: return false
                openPopupOnMain(transport, resultMsg)
                return true
            }
        }

        view.webViewClient = object : WebViewClient() {
            override fun onPageStarted(view: WebView, url: String?, favicon: Bitmap?) {
                val nextUrl = url.orEmpty()
                currentUrl = nextUrl
                if (isOfficialCloudHost(nextUrl)) {
                    mainFrameLoadFailed = false
                } else {
                    bridgeReadyFlag = false
                }
            }

            override fun onReceivedError(
                view: WebView,
                request: WebResourceRequest,
                error: WebResourceError,
            ) {
                if (request.isForMainFrame) {
                    mainFrameLoadFailed = true
                    bridgeReadyFlag = false
                    recordEvent("main_frame_error", "code=${error.errorCode}")
                }
            }

            override fun doUpdateVisitedHistory(view: WebView, url: String?, isReload: Boolean) {
                if (!url.isNullOrEmpty()) currentUrl = url
            }

            override fun onPageFinished(view: WebView, url: String?) {
                CookieManager.getInstance().flush()
                val loadedUrl = url.orEmpty()
                currentUrl = loadedUrl
                if (isOfficialCloudHost(loadedUrl) && !mainFrameLoadFailed) {
                    view.evaluateJavascript("try{delete window.__m7NavPending;}catch(e){}", null)
                    if (forceGameViewport) {
                        injectGameViewportOnMain(view)
                    }
                    if (!docStartScriptSupported) {
                        loadBridgeScript()?.let { view.evaluateJavascript(it, null) }
                    }
                    view.evaluateJavascript(
                        "(()=>{return window.m7cloud?String(window.m7cloud.version||''):null})()"
                    ) { raw ->
                        val ver = runCatching { Json.decode(raw) as? String }.getOrNull()
                        if (ver != null) {
                            bridgeReadyFlag = true
                            bridgeVersionValue = ver.ifEmpty { null }
                        }
                    }
                }
                recordEvent("page_finished", loadedUrl.substringBefore('?').take(120))
            }

            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val targetUrl = request.url?.toString()
                return when (classifyNavigationUrl(targetUrl)) {
                    NavigationPolicy.ALLOW_IN_WEBVIEW -> false
                    NavigationPolicy.OPEN_EXTERNAL_BROWSER -> {
                        if (request.isForMainFrame) {
                            openExternalBrowser(request.url)
                            true
                        } else {
                            false
                        }
                    }
                    NavigationPolicy.BLOCK -> true
                }
            }

            override fun onRenderProcessGone(view: WebView, detail: RenderProcessGoneDetail): Boolean {
                handleRenderProcessGoneOnMain(view, detail.didCrash())
                return true
            }
        }

        layout.removeAllViews()
        layout.addView(view)
        layout.addView(
            overlay,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT,
                ViewGroup.LayoutParams.MATCH_PARENT,
            ),
        )
        webView = view
        renderAliveFlag = true
        bridgeReadyFlag = false
        mainFrameLoadFailed = false
        recordEvent(
            "webview_created",
            "mode=$viewportModeValue,msg=$webMessageSupported,ab=$arrayBufferSupported,docStart=$docStartScriptSupported",
        )
        return layout
    }

    private fun handleFrameChannelMessage(message: WebMessageCompat) {
        val nowNs = SystemClock.elapsedRealtimeNanos()
        when (message.type) {
            WebMessageCompat.TYPE_STRING -> {
                val raw = message.data ?: return
                frameChannel.onStringMessage(raw, nowNs)
            }
            WebMessageCompat.TYPE_ARRAY_BUFFER -> {
                frameChannel.onArrayBufferMessage(message.arrayBuffer, nowNs)
            }
        }
    }

    private fun applyViewportModeOnMain(mode: String, loadOfficial: Boolean, targetUrl: String) {
        generation.incrementAndGet()
        releaseAllOnMain()
        viewportModeValue = mode
        forceGameViewport = (mode == MODE_GAME_1080)
        aspect16x9 = (mode == MODE_GAME_1080)
        bridgeReadyFlag = false
        val view = webView ?: return
        view.settings.userAgentString = uaForViewportMode(mode, cachedChromeMajor)
        view.settings.loadWithOverviewMode = (mode == MODE_GAME_1080)
        hostWrapperLayout?.requestLayout()
        CookieManager.getInstance().flush()
        if (loadOfficial) {
            mainFrameLoadFailed = false
            // 方案 §7.3 硬性要求：切回 game_1080 时显式 loadUrl("/cloud/")，严禁对 /cloud/m/#/ 直接 reload()；登录直达 /cloud/m/。
            view.evaluateJavascript("try{window.__m7NavPending=true;}catch(e){}", null)
            view.loadUrl(targetUrl)
            currentUrl = targetUrl
        }
        recordEvent("viewport_mode", "mode=$mode,reloaded=$loadOfficial")
    }

    /** 固定 1920×1080 的 PC 排版，并让整页正好铺满 WebView。WebView 改了排版宽度要重写一次，见 AspectFrameLayout。 */
    private fun injectGameViewportOnMain(view: WebView) {
        fittedViewportWidth = view.width
        val content = gameViewportContent(view.width, view.resources.displayMetrics.density)
        view.evaluateJavascript(
            "(()=>{var m=document.querySelector('meta[name=viewport]');if(!m){m=document.createElement('meta');" +
                "m.name='viewport';(document.head||document.documentElement).appendChild(m);}m.content='$content';})()",
            null,
        )
    }

    private fun loadBridgeScript(): String? {
        if (bridgeScriptLoaded) return bridgeScript
        bridgeScriptLoaded = true
        bridgeScript = runCatching {
            appContext.assets.open(BRIDGE_ASSET_PATH).use { stream ->
                String(readStreamBytesCompat(stream), Charsets.UTF_8)
            }
        }.onFailure { error ->
            Log.w(TAG, "Cannot load $BRIDGE_ASSET_PATH", error)
            recordEvent("bridge_asset_missing", error.javaClass.simpleName)
        }.getOrNull()
        return bridgeScript
    }

    private fun dispatchNativeKeyOnMain(view: WebView, keyCode: Int, down: Boolean) {
        if (down) heldNativeKeys.add(keyCode) else heldNativeKeys.remove(keyCode)
        val metaState = metaStateForHeldKeys(heldNativeKeys)
        val scanCode = scanCodeForKeyCode(keyCode)
        view.requestFocus()
        val now = SystemClock.uptimeMillis()
        view.dispatchKeyEvent(
            KeyEvent(
                now, now,
                if (down) KeyEvent.ACTION_DOWN else KeyEvent.ACTION_UP,
                keyCode, 0, metaState, KeyEvent.KEYCODE_UNKNOWN, scanCode, 0,
                InputDevice.SOURCE_KEYBOARD,
            )
        )
    }

    private fun armNativeKeySafetyReleaseOnMain(keyCode: Int, expectedGen: Int) {
        cancelNativeKeyTimerOnMain(keyCode)
        val timer = Runnable {
            nativeKeyTimers.remove(keyCode)
            if (generation.get() == expectedGen && heldNativeKeys.remove(keyCode)) {
                webView?.takeIf { renderAliveFlag }?.let { dispatchNativeKeyOnMain(it, keyCode, down = false) }
            }
        }
        nativeKeyTimers[keyCode] = timer
        main.postDelayed(timer, SAFETY_KEY_HOLD_MS)
    }

    private fun cancelNativeKeyTimerOnMain(keyCode: Int) {
        nativeKeyTimers.remove(keyCode)?.let(main::removeCallbacks)
    }

    private fun dispatchTouchOnMain(view: WebView, action: Int, x: Float, y: Float) {
        val now = SystemClock.uptimeMillis()
        if (action == MotionEvent.ACTION_DOWN) {
            touchDownTime = now
            touchHeld = true
        }
        lastTouchX = x
        lastTouchY = y
        val property = MotionEvent.PointerProperties().apply {
            id = 0
            toolType = MotionEvent.TOOL_TYPE_FINGER
        }
        val coords = MotionEvent.PointerCoords().apply {
            this.x = x
            this.y = y
            pressure = if (action == MotionEvent.ACTION_UP) 0f else 1f
        }
        val event = MotionEvent.obtain(
            if (touchDownTime > 0L) touchDownTime else now,
            now, action, 1,
            arrayOf(property), arrayOf(coords),
            0, 0, 1f, 1f, 0, 0,
            InputDevice.SOURCE_TOUCHSCREEN, 0,
        )
        view.requestFocus()
        if (action == MotionEvent.ACTION_HOVER_MOVE) {
            view.dispatchGenericMotionEvent(event)
        } else {
            view.dispatchTouchEvent(event)
        }
        event.recycle()
        if (action == MotionEvent.ACTION_UP || action == MotionEvent.ACTION_CANCEL) {
            touchHeld = false
        }
    }

    private fun releaseAllOnMain() {
        for (timer in nativeKeyTimers.values) main.removeCallbacks(timer)
        nativeKeyTimers.clear()
        val view = webView?.takeIf { renderAliveFlag }
        if (view != null) {
            for (code in heldNativeKeys.toList()) {
                dispatchNativeKeyOnMain(view, code, down = false)
            }
            if (touchHeld) {
                dispatchTouchOnMain(view, MotionEvent.ACTION_UP, lastTouchX, lastTouchY)
            }
            if (isOfficialCloudHost(view.url)) {
                view.evaluateJavascript(
                    "(()=>{try{if(window.m7cloud&&typeof window.m7cloud.releaseAll==='function'){return window.m7cloud.releaseAll()}}catch(_){}})()",
                    null,
                )
            }
        }
        heldNativeKeys.clear()
        heldDomKeys.clear()
        touchHeld = false
    }

    private fun openPopupOnMain(transport: WebView.WebViewTransport, resultMsg: Message) {
        closePopupOnMain()
        val ctx = contextWrapper ?: MutableContextWrapper(appContext).also { contextWrapper = it }
        val overlay = popupLayer ?: return

        val box = LinearLayout(ctx).apply {
            orientation = LinearLayout.VERTICAL
            setBackgroundColor(Color.WHITE)
        }
        val topBar = LinearLayout(ctx).apply {
            orientation = LinearLayout.HORIZONTAL
            setBackgroundColor(0xFF222222.toInt())
        }
        val label = TextView(ctx).apply {
            text = "账号安全验证窗口"
            setTextColor(Color.WHITE)
            textSize = 13f
            setPadding(24, 16, 16, 16)
        }
        val closeButton = Button(ctx).apply {
            text = "关闭"
            setOnClickListener { closePopupOnMain() }
        }
        topBar.addView(label, LinearLayout.LayoutParams(0, ViewGroup.LayoutParams.WRAP_CONTENT, 1f))
        topBar.addView(closeButton, LinearLayout.LayoutParams(ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT))
        box.addView(topBar, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.WRAP_CONTENT))

        val child = WebView(ctx)
        val cookies = CookieManager.getInstance()
        cookies.setAcceptCookie(true)
        cookies.setAcceptThirdPartyCookies(child, true)
        child.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            userAgentString = uaForViewportMode(viewportModeValue, cachedChromeMajor)
            useWideViewPort = true
            loadWithOverviewMode = (viewportModeValue == MODE_GAME_1080)
            allowFileAccess = false
            allowContentAccess = false
        }
        child.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView, request: WebResourceRequest): Boolean {
                val targetUrl = request.url?.toString()
                return when (classifyNavigationUrl(targetUrl)) {
                    NavigationPolicy.ALLOW_IN_WEBVIEW -> false
                    NavigationPolicy.OPEN_EXTERNAL_BROWSER -> {
                        if (request.isForMainFrame) {
                            openExternalBrowser(request.url)
                            true
                        } else {
                            false
                        }
                    }
                    NavigationPolicy.BLOCK -> true
                }
            }

            override fun onPageFinished(view: WebView, url: String?) {
                CookieManager.getInstance().flush()
            }
        }
        child.webChromeClient = object : WebChromeClient() {
            override fun onCloseWindow(window: WebView) {
                recordEvent("popup_closed", "by_window_close")
                closePopupOnMain()
            }
        }

        box.addView(child, LinearLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, 0, 1f))
        overlay.removeAllViews()
        overlay.addView(
            box,
            FrameLayout.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT),
        )
        overlay.visibility = View.VISIBLE
        popupWebView = child
        recordEvent("popup_opened", "onCreateWindow")
        transport.webView = child
        resultMsg.sendToTarget()
    }

    private fun closePopupOnMain() {
        popupWebView?.let { child ->
            runCatching {
                child.stopLoading()
                child.destroy()
            }
        }
        popupWebView = null
        popupLayer?.let { overlay ->
            overlay.removeAllViews()
            overlay.visibility = View.GONE
        }
        CookieManager.getInstance().flush()
    }

    private fun handleRenderProcessGoneOnMain(goneView: WebView, didCrash: Boolean) {
        renderAliveFlag = false
        bridgeReadyFlag = false
        generation.incrementAndGet()
        frameChannel.failAll("webview_render_gone", "WebView render process exited (didCrash=$didCrash)")
        for (timer in nativeKeyTimers.values) main.removeCallbacks(timer)
        nativeKeyTimers.clear()
        heldNativeKeys.clear()
        heldDomKeys.clear()
        touchHeld = false
        closePopupOnMain()
        hostWrapperLayout?.removeView(goneView)
        runCatching { goneView.destroy() }
        if (webView === goneView) {
            webView = null
        }
        recordEvent("renderer_gone", "didCrash=$didCrash")
        onRenderProcessGone?.invoke(didCrash)
    }

    private fun openExternalBrowser(uri: Uri?) {
        if (uri == null) return
        val intent = Intent(Intent.ACTION_VIEW, uri)
        val activity = attachedActivity?.get()
        if (activity != null) {
            runCatching { activity.startActivity(intent) }
        } else {
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            runCatching { appContext.startActivity(intent) }
        }
    }

    private fun runOnMain(block: () -> Unit) {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            block()
        } else {
            main.post(block)
        }
    }

    private fun executeOnMain(
        timeoutMs: Int,
        respectCancel: Boolean,
        action: (CompletableFuture<String?>) -> Unit,
    ): String? {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            return errorJson("invalid_thread", "Blocking WebCloudHost call must not run on main thread")
        }
        val future = CompletableFuture<String?>()
        val deadline = SystemClock.elapsedRealtime() + timeoutMs
        main.post {
            if (future.isDone) return@post
            if (SystemClock.elapsedRealtime() >= deadline) {
                future.complete(errorJson("webview_timeout", "Main thread call expired"))
                return@post
            }
            try {
                action(future)
            } catch (error: Throwable) {
                future.complete(errorJson("webview_error", error.message ?: error.javaClass.simpleName))
            }
        }
        return awaitFuture(
            future = future,
            timeoutMs = timeoutMs,
            respectCancel = respectCancel,
            onTimeout = { errorJson("webview_timeout", "Host call timed out after ${timeoutMs}ms") },
            onCancelled = { errorJson("webview_call_cancelled", "Host call cancelled") },
        )
    }

    private fun <T> awaitFuture(
        future: CompletableFuture<T>,
        timeoutMs: Int,
        respectCancel: Boolean,
        onTimeout: () -> T,
        onCancelled: () -> T,
    ): T {
        val deadline = SystemClock.elapsedRealtime() + timeoutMs
        while (true) {
            if (respectCancel && isCancellationRequested?.invoke() == true) {
                future.cancel(false)
                return onCancelled()
            }
            val remaining = deadline - SystemClock.elapsedRealtime()
            if (remaining <= 0L) {
                future.cancel(false)
                return onTimeout()
            }
            try {
                return future.get(minOf(POLL_SLICE_MS, remaining), TimeUnit.MILLISECONDS)
            } catch (_: TimeoutException) {
                // 分段短轮询以便及时响应停止请求。
            } catch (_: InterruptedException) {
                Thread.currentThread().interrupt()
                future.cancel(false)
                return onCancelled()
            } catch (_: Exception) {
                return onTimeout()
            }
        }
    }

    private inner class AspectFrameLayout(context: Context) : FrameLayout(context) {
        override fun onWindowVisibilityChanged(visibility: Int) {
            super.onWindowVisibilityChanged(visibility)
            visibleFlag = attachedFlag && visibility == View.VISIBLE && isShown
        }

        override fun onMeasure(widthMeasureSpec: Int, heightMeasureSpec: Int) {
            super.onMeasure(widthMeasureSpec, heightMeasureSpec)
            val w = measuredWidth
            val h = measuredHeight
            val view = webView
            if (view != null && view.parent === this && w > 0 && h > 0) {
                // 比整页所需宽度还窄时（运行画面的小窗）按最小宽度排版，再整体缩小显示。
                val size = gameViewSize(w, h, (MIN_GAME_WIDTH_DP * resources.displayMetrics.density).roundToInt(), aspect16x9)
                view.measure(
                    MeasureSpec.makeMeasureSpec(size.width, MeasureSpec.EXACTLY),
                    MeasureSpec.makeMeasureSpec(size.height, MeasureSpec.EXACTLY),
                )
                view.pivotX = 0f
                view.pivotY = 0f
                view.scaleX = size.scale
                view.scaleY = size.scale
            }
            val overlay = popupLayer
            if (overlay != null && overlay.parent === this && w > 0 && h > 0) {
                overlay.measure(
                    MeasureSpec.makeMeasureSpec(w, MeasureSpec.EXACTLY),
                    MeasureSpec.makeMeasureSpec(h, MeasureSpec.EXACTLY),
                )
            }
        }

        override fun onLayout(changed: Boolean, left: Int, top: Int, right: Int, bottom: Int) {
            val w = right - left
            val h = bottom - top
            val view = webView
            if (view != null && view.parent === this) {
                // 缩小显示时按缩小后的尺寸居中。
                val x = (w - (view.measuredWidth * view.scaleX).roundToInt()) / 2
                val y = (h - (view.measuredHeight * view.scaleY).roundToInt()) / 2
                view.layout(x, y, x + view.measuredWidth, y + view.measuredHeight)
                // 排版宽度变了（切页签、缩小展开、进出全屏），重新让整页正好铺满。
                if (forceGameViewport && view.measuredWidth != fittedViewportWidth) {
                    fittedViewportWidth = view.measuredWidth
                    view.post { if (webView === view && forceGameViewport) injectGameViewportOnMain(view) }
                }
            }
            val overlay = popupLayer
            if (overlay != null && overlay.parent === this) {
                overlay.layout(0, 0, w, h)
            }
        }
    }

    companion object {
        private const val TAG = "M7AWebCloud"
        const val OFFICIAL_URL = "https://sr.mihoyo.com/cloud/"
        const val OFFICIAL_MOBILE_URL = "https://sr.mihoyo.com/cloud/m/"
        const val OFFICIAL_ORIGIN = "https://sr.mihoyo.com"
        const val MODE_GAME_1080 = "game_1080"
        const val MODE_LOGIN_PORTRAIT = "login_portrait"
        const val DEFAULT_MIN_WEBVIEW_VERSION = 82
        private const val FRAME_CHANNEL_NAME = "m7frameChannel"
        private const val BRIDGE_ASSET_PATH = "webcloud/bridge.js"
        private const val LOGICAL_WIDTH = 1920.0
        private const val LOGICAL_HEIGHT = 1080.0
        /** 网页最小缩到 0.1 倍，1920 宽的整页至少要 192dp；留一点余量。 */
        private const val MIN_GAME_WIDTH_DP = 200f
        private const val POLL_SLICE_MS = 150L
        private const val CAPABILITY_PROBE_TIMEOUT_MS = 6_000
        private const val SAFETY_KEY_HOLD_MS = 5_000L
        private const val MAX_EVENTS = 500
        @Volatile private var cachedBundledBridgeVersion: String? = null
        @Volatile private var bundledBridgeVersionLoaded = false

        /** 轻量读取设备 WebView 与缓存诊断快照，不创建 WebView 实例，避免增加纯 ADB 用户内存开销。 */
        internal fun readDiagnosticsLightweight(
            context: Context,
            state: TaskState? = null,
            minVersion: Int = state?.webViewMinVersion ?: DEFAULT_MIN_WEBVIEW_VERSION,
        ): WebViewDiagnostics {
            val appCtx = context.applicationContext
            val pkg = runCatching { WebViewCompat.getCurrentWebViewPackage(appCtx) }.getOrNull()
            val provider = pkg?.packageName?.takeIf { it.isNotBlank() } ?: state?.webViewProvider
            val version = pkg?.versionName?.takeIf { it.isNotBlank() } ?: state?.webViewVersion
            val cache = WebViewCapabilityCache(SharedPreferencesCapabilityStore.create(appCtx))
            val key = version?.let {
                WebViewCapabilityKey(provider.orEmpty(), it, Build.VERSION.SDK_INT, CAPABILITY_CHECK_VERSION)
            }
            val cachedCheck = key?.let { cache.readCheck(it) }
            val connect = key?.let { cache.readConnectOutcome(it) }
            val launch = cache.readLaunchOutcome()
            val status = cachedCheck?.status
                ?: state?.webViewCheck?.takeUnless { it == WebViewCheckStatus.CHECKING }
                ?: WebViewCheckStatus.UNCHECKED
            return WebViewDiagnostics(
                provider = provider,
                version = version,
                minVersion = minVersion,
                bridgeVersion = readBundledBridgeVersion(appCtx),
                checkResult = status.name.lowercase(),
                checkReason = cachedCheck?.reason,
                fromCache = if (cachedCheck != null) true else null,
                firstConnectResult = connect?.firstResult,
                lastConnectResult = connect?.lastResult,
                lastLaunchResult = launch?.result,
                lastLaunchErrorCode = launch?.errorCode,
            )
        }

        internal fun readBundledBridgeVersion(context: Context): String? {
            if (bundledBridgeVersionLoaded) return cachedBundledBridgeVersion
            bundledBridgeVersionLoaded = true
            cachedBundledBridgeVersion = runCatching {
                context.assets.open(BRIDGE_ASSET_PATH).use { stream ->
                    val buf = ByteArray(4096)
                    var read = 0
                    while (read < buf.size) {
                        val n = stream.read(buf, read, buf.size - read)
                        if (n <= 0) break
                        read += n
                    }
                    extractBridgeVersion(String(buf, 0, read, Charsets.UTF_8))
                }
            }.getOrNull()
            return cachedBundledBridgeVersion
        }

        private fun okJson(): String = """{"ok":true}"""

        private fun keyOkJson(mode: String): String =
            Json.encode(linkedMapOf<String, Any?>("ok" to true, "dispatched" to true, "mode" to mode))

        private fun mouseOkJson(mode: String): String =
            Json.encode(linkedMapOf<String, Any?>("ok" to true, "dispatched" to true, "mode" to mode))

        private fun errorJson(code: String, message: String): String =
            Json.encode(linkedMapOf<String, Any?>("ok" to false, "code" to code, "message" to message))

        private fun bridgeErrorJson(resp: Map<*, *>?, fallbackCode: String, fallbackMsg: String): String {
            val code = (resp?.get("code") as? String)?.takeIf { it.isNotBlank() }
                ?: (resp?.get("errorCode") as? String)?.takeIf { it.isNotBlank() }
                ?: fallbackCode
            val msg = (resp?.get("message") as? String)?.takeIf { it.isNotBlank() }
                ?: (resp?.get("error") as? String)?.takeIf { it.isNotBlank() }
                ?: fallbackMsg
            return errorJson(code, msg)
        }
    }
}
