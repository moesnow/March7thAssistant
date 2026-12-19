package top.m7a

import android.content.Context
import android.os.Handler
import android.os.Looper
import android.util.Log
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.concurrent.CompletableFuture
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean

internal data class DebugHttpRequest(
    val method: String,
    val path: String,
    val token: String,
    val body: ByteArray,
)

internal data class DebugHttpResponse(
    val statusCode: Int,
    val statusText: String,
    val contentType: String,
    val body: ByteArray,
) {
    companion object {
        fun json(rawJson: String, statusCode: Int = 200, statusText: String = "OK"): DebugHttpResponse =
            DebugHttpResponse(
                statusCode = statusCode,
                statusText = statusText,
                contentType = "application/json; charset=utf-8",
                body = rawJson.toByteArray(StandardCharsets.UTF_8),
            )

        fun ndjson(lines: String): DebugHttpResponse =
            DebugHttpResponse(
                statusCode = 200,
                statusText = "OK",
                contentType = "application/x-ndjson; charset=utf-8",
                body = lines.toByteArray(StandardCharsets.UTF_8),
            )
    }
}

/** 常量时间比对 X-Token，防止时序侧信道。 */
internal fun verifyDebugToken(expected: String, provided: String): Boolean {
    if (expected.isEmpty() || provided.isEmpty()) return false
    return MessageDigest.isEqual(
        expected.toByteArray(StandardCharsets.UTF_8),
        provided.toByteArray(StandardCharsets.UTF_8),
    )
}

internal fun generateDebugTokenHex(random: SecureRandom = SecureRandom()): String {
    val secret = ByteArray(32)
    random.nextBytes(secret)
    val sb = StringBuilder(64)
    for (b in secret) {
        sb.append("%02x".format(b.toInt() and 0xFF))
    }
    return sb.toString()
}

/** 兼容 API 29+ 的按行读取（严禁使用 API 33 专属的 readAllBytes / readNBytes）。 */
internal fun readAsciiLineCompat(input: InputStream, maxLineBytes: Int): String {
    val out = ByteArrayOutputStream()
    while (true) {
        val value = input.read()
        if (value == -1) break
        if (value == '\n'.code) break
        if (out.size() >= maxLineBytes) throw IllegalArgumentException("header line too long")
        if (value != '\r'.code) out.write(value)
    }
    return String(out.toByteArray(), StandardCharsets.US_ASCII)
}

/** 兼容 API 29+ 的定长读取。 */
internal fun readExactBytesCompat(input: InputStream, length: Int): ByteArray {
    if (length == 0) return ByteArray(0)
    val out = ByteArray(length)
    var offset = 0
    while (offset < length) {
        val n = input.read(out, offset, length - offset)
        if (n < 0) break
        offset += n
    }
    if (offset != length) throw IOException("incomplete request body: got $offset, expected $length")
    return out
}

internal fun parseDebugHttpRequest(
    input: InputStream,
    maxHeaderBytes: Int = 8_192,
    maxBodyBytes: Int = 65_536,
): DebugHttpRequest {
    val requestLine = readAsciiLineCompat(input, maxHeaderBytes)
    if (requestLine.isEmpty()) throw IllegalArgumentException("empty request")
    val parts = requestLine.split(' ')
    if (parts.size < 2) throw IllegalArgumentException("malformed request line")
    val method = parts[0].trim().uppercase()
    val rawPath = parts[1].trim()
    val path = rawPath.substringBefore('?')

    var headerBytes = requestLine.length + 2
    var contentLength = 0
    var token = ""
    while (true) {
        val line = readAsciiLineCompat(input, maxHeaderBytes)
        if (line.isEmpty()) break
        headerBytes += line.length + 2
        if (headerBytes > maxHeaderBytes) throw IllegalArgumentException("headers too large")
        val colon = line.indexOf(':')
        if (colon < 0) throw IllegalArgumentException("invalid header")
        val name = line.substring(0, colon).trim()
        val value = line.substring(colon + 1).trim()
        if (name.equals("Content-Length", ignoreCase = true)) {
            contentLength = value.toIntOrNull() ?: throw IllegalArgumentException("invalid Content-Length")
        } else if (name.equals("X-Token", ignoreCase = true)) {
            token = value
        }
    }
    if (contentLength < 0 || contentLength > maxBodyBytes) {
        throw IllegalArgumentException("body too large: $contentLength")
    }
    val body = readExactBytesCompat(input, contentLength)
    return DebugHttpRequest(method, path, token, body)
}

/**
 * 仅用于本机回环（127.0.0.1）的可测试轻量 HTTP 服务。
 */
internal class DebugLoopbackServer(
    private val portRange: IntRange,
    val token: String,
    private val handler: (DebugHttpRequest) -> DebugHttpResponse,
    private val onError: (Throwable) -> Unit = {},
) {
    private val running = AtomicBoolean(false)
    @Volatile private var serverSocket: ServerSocket? = null
    @Volatile var boundPort: Int = -1
        private set
    private var acceptThread: Thread? = null

    fun start(): Int {
        if (!running.compareAndSet(false, true)) return boundPort
        val loopback = InetAddress.getByName("127.0.0.1")
        var bound: ServerSocket? = null
        var lastError: IOException? = null
        for (port in portRange) {
            try {
                bound = ServerSocket(port, 4, loopback)
                boundPort = bound.localPort
                break
            } catch (error: IOException) {
                lastError = error
            }
        }
        if (bound == null) {
            running.set(false)
            throw lastError ?: IOException("No available port in $portRange")
        }
        serverSocket = bound
        acceptThread = Thread({ serveLoop(bound) }, "m7a-webcloud-debug").apply {
            isDaemon = true
            start()
        }
        return boundPort
    }

    fun stop() {
        running.set(false)
        runCatching { serverSocket?.close() }
        serverSocket = null
    }

    private fun serveLoop(socketServer: ServerSocket) {
        while (running.get()) {
            val client = try {
                socketServer.accept()
            } catch (error: IOException) {
                if (running.get()) onError(error)
                break
            }
            try {
                handleClient(client)
            } catch (error: Throwable) {
                onError(error)
            } finally {
                runCatching { client.close() }
            }
        }
    }

    private fun handleClient(socket: Socket) {
        socket.soTimeout = SOCKET_TIMEOUT_MS
        val response = try {
            val req = parseDebugHttpRequest(socket.getInputStream(), MAX_HEADER_BYTES, MAX_BODY_BYTES)
            if (!verifyDebugToken(token, req.token)) {
                DebugHttpResponse.json("""{"ok":false,"error":"unauthorized"}""", 401, "Unauthorized")
            } else {
                handler(req)
            }
        } catch (error: IllegalArgumentException) {
            DebugHttpResponse.json(
                Json.encode(linkedMapOf<String, Any?>("ok" to false, "error" to (error.message ?: "bad request"))),
                400,
                "Bad Request",
            )
        } catch (error: Throwable) {
            DebugHttpResponse.json(
                Json.encode(linkedMapOf<String, Any?>("ok" to false, "error" to (error.message ?: error.javaClass.simpleName))),
                500,
                "Internal Server Error",
            )
        }
        val header = "HTTP/1.1 ${response.statusCode} ${response.statusText}\r\n" +
            "Content-Type: ${response.contentType}\r\n" +
            "Content-Length: ${response.body.size}\r\n" +
            "Connection: close\r\n\r\n"
        val out = socket.getOutputStream()
        out.write(header.toByteArray(StandardCharsets.US_ASCII))
        out.write(response.body)
        out.flush()
    }

    companion object {
        private const val SOCKET_TIMEOUT_MS = 15_000
        private const val MAX_HEADER_BYTES = 8_192
        private const val MAX_BODY_BYTES = 65_536
    }
}

/**
 * Debug 构建专用本机回环调试通道（方案 §9）。
 *
 * 仅监听 127.0.0.1:18777..18786，随机 32 字节令牌写入 files/webcloud-debug-token。
 */
object WebCloudDebugServerImpl : WebCloudDebugHook {
    private const val TAG = "M7AWebCloudDebug"
    private const val TOKEN_FILENAME = "webcloud-debug-token"
    private val PORT_RANGE = 18777..18786

    private val lock = Any()
    private var server: DebugLoopbackServer? = null

    override fun start(host: WebCloudHost, controller: TaskController) {
        if (!BuildConfig.DEBUG) return
        synchronized(lock) {
            if (server != null) return
            val token = generateDebugTokenHex()
            val loopback = DebugLoopbackServer(
                portRange = PORT_RANGE,
                token = token,
                handler = { req -> dispatch(req, host, controller) },
                onError = { error ->
                    host.recordEvent("debug_server_error", "${error.javaClass.simpleName}: ${error.message}")
                    Log.w(TAG, "Debug server error", error)
                },
            )
            try {
                val port = loopback.start()
                val tokenPayload = Json.encode(linkedMapOf("port" to port, "token" to token))
                host.appContext.openFileOutput(TOKEN_FILENAME, Context.MODE_PRIVATE).use { stream ->
                    stream.write(tokenPayload.toByteArray(StandardCharsets.UTF_8))
                }
                server = loopback
                host.recordEvent("debug_server_started", "127.0.0.1:$port")
                Log.i(TAG, "WebCloud debug server listening on 127.0.0.1:$port")
            } catch (error: Throwable) {
                loopback.stop()
                Log.w(TAG, "Failed to start WebCloud debug server", error)
            }
        }
    }

    override fun stop() {
        synchronized(lock) {
            server?.stop()
            server = null
        }
    }

    private fun dispatch(
        req: DebugHttpRequest,
        host: WebCloudHost,
        controller: TaskController,
    ): DebugHttpResponse {
        val bodyText = String(req.body, StandardCharsets.UTF_8)
        return when {
            req.method == "GET" && req.path == "/state" -> handleState(host, controller)
            req.method == "GET" && req.path == "/probe" -> DebugHttpResponse.json(host.probePage(4_000))
            req.method == "POST" && req.path == "/eval" -> DebugHttpResponse.json(host.evalScript(bodyText, 5_000))
            req.method == "POST" && req.path == "/frame" -> handleFrame(bodyText, host)
            req.method == "POST" && req.path == "/capture" -> handleCapture(bodyText, host)
            req.method == "POST" && req.path == "/input" -> handleInput(bodyText, host)
            req.method == "POST" && req.path == "/release" -> DebugHttpResponse.json(host.releaseAllInputs())
            req.method == "POST" && req.path == "/stop_game" -> DebugHttpResponse.json(host.exitCloudGame(8_000))
            req.method == "POST" && req.path == "/terminate_renderer" -> {
                val terminated = host.terminateRenderer()
                DebugHttpResponse.json(Json.encode(linkedMapOf<String, Any?>("ok" to true, "terminated" to terminated)))
            }
            req.method == "GET" && req.path == "/events" -> {
                val lines = host.getEventsSnapshot(500)
                val payload = if (lines.isEmpty()) "" else lines.joinToString("\n") + "\n"
                DebugHttpResponse.ndjson(payload)
            }
            req.method == "POST" && req.path == "/viewport" -> handleViewport(bodyText, host)
            req.method == "POST" && req.path == "/login" -> handleLogin(bodyText, controller)
            req.method == "POST" && req.path == "/webview/check" -> handleWebViewCheck(bodyText, controller)
            req.method == "POST" && req.path == "/task/start" -> handleTaskStart(bodyText, controller)
            req.method == "POST" && req.path == "/task/stop" -> handleTaskStop(controller)
            req.method == "POST" && req.path == "/task/resume" -> handleTaskResume(controller)
            req.method == "GET" && req.path == "/task/logs" -> handleTaskLogs(host, controller)
            req.method == "POST" && req.path == "/report/send" -> handleReportSend(bodyText, host, controller)
            else -> DebugHttpResponse.json("""{"ok":false,"error":"unknown route"}""", 404, "Not Found")
        }
    }

    private fun handleState(host: WebCloudHost, controller: TaskController): DebugHttpResponse {
        val hostMap = runCatching { Json.decode(host.getHostState()) as? Map<*, *> }.getOrNull().orEmpty()
        val taskState = controller.state.value
        val merged = LinkedHashMap<String, Any?>()
        for ((k, v) in hostMap) {
            if (k is String) merged[k] = v
        }
        merged["phase"] = taskState.phase.name
        merged["runMode"] = taskState.config.runMode.name
        merged["webLogin"] = taskState.webLogin.name
        merged["webViewCheck"] = taskState.webViewCheck.name
        merged["webViewProvider"] = taskState.webViewProvider
        merged["webViewVersion"] = taskState.webViewVersion
        merged["webViewMajorVersion"] = taskState.webViewMajorVersion ?: host.lastCapabilityReport?.majorVersion
        merged["webViewMinVersion"] = taskState.webViewMinVersion
        val capReport = host.lastCapabilityReport
        merged["webViewCheckReason"] = capReport?.reason
        merged["webViewFromCache"] = capReport?.fromCache
        val connectOutcome = host.readConnectOutcome()
        val launchOutcome = host.readLaunchOutcome()
        merged["webViewFirstConnectResult"] = connectOutcome?.firstResult ?: capReport?.firstConnectResult
        merged["webViewLastConnectResult"] = connectOutcome?.lastResult ?: capReport?.lastConnectResult
        merged["webViewLastLaunchResult"] = launchOutcome?.result
        merged["webViewLastLaunchErrorCode"] = launchOutcome?.errorCode
        merged["cloudStage"] = taskState.cloudStage?.name
        merged["errorCode"] = taskState.errorCode
        merged["pauseReason"] = taskState.pauseReason.name
        merged["webRenderAlive"] = taskState.webRenderAlive
        return DebugHttpResponse.json(Json.encode(merged))
    }

    private fun handleFrame(bodyText: String, host: WebCloudHost): DebugHttpResponse {
        val params = parseOptionalJsonMap(bodyText)
        val format = (params["format"] as? String)?.ifBlank { "auto" } ?: "auto"
        val quality = (params["quality"] as? Number)?.toInt() ?: 92
        val preferSource = params["preferSource"] as? Boolean ?: true
        val save = params["save"] as? Boolean ?: false
        val timeoutMs = (params["timeoutMs"] as? Number)?.toInt() ?: 4_000
        val cropList = params["crop"] as? List<*>
        val cropLeft = (cropList?.getOrNull(0) as? Number)?.toDouble() ?: 0.0
        val cropTop = (cropList?.getOrNull(1) as? Number)?.toDouble() ?: 0.0
        val cropWidth = (cropList?.getOrNull(2) as? Number)?.toDouble() ?: 1.0
        val cropHeight = (cropList?.getOrNull(3) as? Number)?.toDouble() ?: 1.0

        val frame = host.captureFrame(
            format = format,
            quality = quality,
            cropLeft = cropLeft,
            cropTop = cropTop,
            cropWidth = cropWidth,
            cropHeight = cropHeight,
            preferSource = preferSource,
            timeoutMs = timeoutMs,
        )
        return frameResultResponse(frame, save = save, baseName = "debug-frame", host = host)
    }

    private fun handleCapture(bodyText: String, host: WebCloudHost): DebugHttpResponse {
        val params = parseOptionalJsonMap(bodyText)
        val format = (params["format"] as? String)?.ifBlank { "jpeg" } ?: "jpeg"
        val quality = (params["quality"] as? Number)?.toInt() ?: 92
        val timeoutMs = (params["timeoutMs"] as? Number)?.toInt() ?: 4_000
        val frame = host.captureFrame(
            format = format,
            quality = quality,
            cropLeft = 0.0,
            cropTop = 0.0,
            cropWidth = 1.0,
            cropHeight = 1.0,
            preferSource = false,
            timeoutMs = timeoutMs,
        )
        return frameResultResponse(frame, save = true, baseName = "debug-capture", host = host)
    }

    private fun frameResultResponse(
        frame: WebFrameResult,
        save: Boolean,
        baseName: String,
        host: WebCloudHost,
    ): DebugHttpResponse {
        if (!frame.ok || frame.bytes == null) {
            return DebugHttpResponse.json(
                Json.encode(
                    linkedMapOf<String, Any?>(
                        "ok" to false,
                        "code" to (frame.errorCode ?: "webview_frame_failed"),
                        "message" to (frame.errorMessage ?: "capture failed"),
                        "elapsedMs" to frame.elapsedMs,
                    )
                )
            )
        }
        var savedPath: String? = null
        if (save) {
            val ext = when (frame.format.lowercase()) {
                "jpeg", "jpg" -> "jpg"
                "png" -> "png"
                "webp" -> "webp"
                else -> "rgba"
            }
            savedPath = runCatching { host.writePrivateFile("$baseName.$ext", frame.bytes) }.getOrNull()
        }
        return DebugHttpResponse.json(
            Json.encode(
                linkedMapOf<String, Any?>(
                    "ok" to true,
                    "format" to frame.format,
                    "width" to frame.width,
                    "height" to frame.height,
                    "sourceWidth" to frame.sourceWidth,
                    "sourceHeight" to frame.sourceHeight,
                    "bytes" to frame.bytes.size,
                    "frameSeq" to frame.frameSeq,
                    "elapsedMs" to frame.elapsedMs,
                    "path" to savedPath,
                )
            )
        )
    }

    private fun handleInput(bodyText: String, host: WebCloudHost): DebugHttpResponse {
        val params = parseOptionalJsonMap(bodyText)
        val kind = (params["kind"] as? String)?.trim()?.lowercase().orEmpty()
        val resultJson = when (kind) {
            "key" -> {
                val key = (params["key"] as? String).orEmpty()
                val action = (params["action"] as? String) ?: "tap"
                val holdMs = (params["holdMs"] as? Number)?.toInt() ?: 100
                val mode = (params["mode"] as? String) ?: "native"
                val timeoutMs = (params["timeoutMs"] as? Number)?.toInt() ?: (holdMs + 3_000)
                host.sendKey(key, action, holdMs, mode, timeoutMs)
            }
            "mouse" -> {
                val action = (params["action"] as? String) ?: "click"
                val x = (params["x"] as? Number)?.toDouble() ?: 0.0
                val y = (params["y"] as? Number)?.toDouble() ?: 0.0
                val endX = (params["endX"] as? Number)?.toDouble() ?: x
                val endY = (params["endY"] as? Number)?.toDouble() ?: y
                val durationMs = (params["durationMs"] as? Number)?.toInt()
                    ?: if (action.equals("drag", ignoreCase = true)) 500 else 0
                val wheelDeltaY = (params["wheelDeltaY"] as? Number)?.toDouble()
                    ?: (params["deltaY"] as? Number)?.toDouble()
                    ?: 0.0
                val rawMode = (params["mode"] as? String)?.trim()?.lowercase() ?: "dom"
                val mode = if (rawMode == "js") "dom" else rawMode
                val timeoutMs = (params["timeoutMs"] as? Number)?.toInt() ?: (durationMs + 3_000)
                host.sendMouse(action, x, y, endX, endY, durationMs, wheelDeltaY, mode, timeoutMs)
            }
            "relative" -> {
                val dx = (params["dx"] as? Number)?.toDouble() ?: Double.NaN
                val dy = (params["dy"] as? Number)?.toDouble() ?: 0.0
                val timeoutMs = (params["timeoutMs"] as? Number)?.toInt() ?: 3_000
                host.sendRelativeMove(dx, dy, timeoutMs)
            }
            else -> """{"ok":false,"code":"invalid_argument","message":"unknown input kind"}"""
        }
        return DebugHttpResponse.json(resultJson)
    }

    private fun parseOptionalJsonMap(bodyText: String): Map<*, *> {
        val trimmed = bodyText.trim()
        if (trimmed.isEmpty()) return emptyMap<String, Any?>()
        return runCatching { Json.decode(trimmed) as? Map<*, *> }.getOrNull()
            ?: throw IllegalArgumentException("JSON object expected")
    }

    private fun <T> runOnMainSync(timeoutMs: Long = 5_000, block: () -> T): T {
        if (Looper.myLooper() == Looper.getMainLooper()) return block()
        val future = CompletableFuture<T>()
        Handler(Looper.getMainLooper()).post {
            try {
                future.complete(block())
            } catch (error: Throwable) {
                future.completeExceptionally(error)
            }
        }
        return future.get(timeoutMs, TimeUnit.MILLISECONDS)
    }

    private fun handleViewport(bodyText: String, host: WebCloudHost): DebugHttpResponse {
        val params = parseOptionalJsonMap(bodyText)
        val mode = (params["mode"] as? String)?.trim().orEmpty()
        if (mode != WebCloudHost.MODE_GAME_1080 && mode != WebCloudHost.MODE_LOGIN_PORTRAIT) {
            return DebugHttpResponse.json("""{"ok":false,"code":"invalid_argument","message":"invalid mode"}""", 400, "Bad Request")
        }
        WebCloudDebugActivity.applyOrientation(mode)
        return DebugHttpResponse.json(host.setViewportMode(mode))
    }

    private fun handleLogin(bodyText: String, controller: TaskController): DebugHttpResponse {
        val params = parseOptionalJsonMap(bodyText)
        val action = (params["action"] as? String)?.trim()?.lowercase().orEmpty()
        when (action) {
            "open" -> {
                WebCloudDebugActivity.applyOrientation(WebCloudHost.MODE_LOGIN_PORTRAIT)
                runOnMainSync { controller.openWebLogin() }
            }
            "confirm" -> {
                WebCloudDebugActivity.applyOrientation(WebCloudHost.MODE_GAME_1080)
                runOnMainSync { controller.confirmWebLogin() }
            }
            "close" -> {
                WebCloudDebugActivity.applyOrientation(WebCloudHost.MODE_GAME_1080)
                runOnMainSync { controller.closeWebLogin() }
            }
            else -> return DebugHttpResponse.json("""{"ok":false,"code":"invalid_argument","message":"unknown login action"}""", 400, "Bad Request")
        }
        val state = controller.state.value
        return DebugHttpResponse.json(
            Json.encode(
                linkedMapOf<String, Any?>(
                    "ok" to true,
                    "action" to action,
                    "webLogin" to state.webLogin.name,
                )
            )
        )
    }

    private fun handleWebViewCheck(bodyText: String, controller: TaskController): DebugHttpResponse {
        val params = parseOptionalJsonMap(bodyText)
        val force = params["force"] as? Boolean ?: false
        val clearCache = params["clearCache"] as? Boolean ?: false
        val minVersionOverride = (params["minVersion"] as? Number)?.toInt()
        val report = controller.recheckWebViewSync(
            minVersionOverride = minVersionOverride,
            force = force,
            clearCache = clearCache,
        )
        val out = LinkedHashMap<String, Any?>()
        out["ok"] = true
        out.putAll(report.toDiagnosticMap())
        return DebugHttpResponse.json(Json.encode(out))
    }

    private fun handleTaskStart(bodyText: String, controller: TaskController): DebugHttpResponse {
        val params = parseOptionalJsonMap(bodyText)
        val taskName = (params["task"] as? String)?.trim()?.uppercase().orEmpty()
        val taskId = TaskId.entries.firstOrNull { it.name == taskName }
            ?: return DebugHttpResponse.json("""{"ok":false,"code":"invalid_argument","message":"unknown task"}""", 400, "Bad Request")
        val overrides = params["config"] as? Map<*, *>

        WebCloudDebugActivity.applyOrientation(WebCloudHost.MODE_GAME_1080)
        val started = runOnMainSync {
            val current = controller.state.value.config
            val mergedConfig = if (overrides != null) {
                val baseMap = (runCatching { Json.decode(current.encode()) as? Map<*, *> }.getOrNull().orEmpty())
                    .entries
                    .mapNotNull { (k, v) -> if (k is String) k to v else null }
                    .toMap(LinkedHashMap())
                for ((k, v) in overrides) {
                    if (k is String) baseMap[k] = v
                }
                baseMap["runMode"] = RunMode.WEBVIEW_CLOUD.name
                decodeTaskConfig(Json.encode(baseMap))
            } else {
                current.copy(runMode = RunMode.WEBVIEW_CLOUD)
            }
            if (!controller.updateConfig(mergedConfig)) {
                return@runOnMainSync false
            }
            if (!controller.selectTask(taskId)) {
                return@runOnMainSync false
            }
            controller.start()
        }
        val snapshot = controller.state.value
        return DebugHttpResponse.json(
            Json.encode(
                linkedMapOf<String, Any?>(
                    "ok" to started,
                    "started" to started,
                    "task" to snapshot.task.name,
                    "phase" to snapshot.phase.name,
                    "errorCode" to snapshot.errorCode,
                    "runMode" to snapshot.config.runMode.name,
                )
            )
        )
    }

    private fun handleTaskStop(controller: TaskController): DebugHttpResponse {
        runOnMainSync { controller.stop() }
        val snapshot = controller.state.value
        return DebugHttpResponse.json(
            Json.encode(linkedMapOf<String, Any?>("ok" to true, "phase" to snapshot.phase.name))
        )
    }

    private fun handleTaskResume(controller: TaskController): DebugHttpResponse {
        runOnMainSync { controller.resumeTask() }
        val snapshot = controller.state.value
        return DebugHttpResponse.json(
            Json.encode(linkedMapOf<String, Any?>("ok" to true, "phase" to snapshot.phase.name))
        )
    }

    private fun handleTaskLogs(host: WebCloudHost, controller: TaskController): DebugHttpResponse {
        val snapshot = controller.state.value
        val lastRun = controller.lastRun.value
        val logFile = File(host.appContext.filesDir, "last-run.log")
        val rawTail = runCatching {
            if (!logFile.exists()) "" else {
                val text = logFile.readText(StandardCharsets.UTF_8)
                if (text.length <= 65_536) text else text.takeLast(65_536)
            }
        }.getOrDefault("")
        val stepsList = snapshot.steps.map { step ->
            linkedMapOf<String, Any?>(
                "step" to step.step?.name,
                "name" to step.name,
                "status" to step.status.name,
                "detail" to step.detail,
            )
        }
        val uiLogs = controller.logs.value.map { entry ->
            linkedMapOf<String, Any?>(
                "time" to entry.time,
                "level" to entry.level.name,
                "category" to entry.category.name,
                "message" to entry.message,
                "heading" to entry.heading,
            )
        }
        return DebugHttpResponse.json(
            Json.encode(
                linkedMapOf<String, Any?>(
                    "ok" to true,
                    "task" to snapshot.task.name,
                    "resultTask" to snapshot.resultTask?.name,
                    "phase" to snapshot.phase.name,
                    "errorCode" to snapshot.errorCode,
                    "summary" to snapshot.summary,
                    "cloudStage" to snapshot.cloudStage?.name,
                    "cloudProgress" to snapshot.cloudProgress,
                    "webLogin" to snapshot.webLogin.name,
                    "webViewCheck" to snapshot.webViewCheck.name,
                    "pauseReason" to snapshot.pauseReason.name,
                    "cleanupUnconfirmed" to snapshot.cleanupUnconfirmed,
                    "steps" to stepsList,
                    "logs" to uiLogs,
                    "lastRunResult" to lastRun?.result,
                    "lastRunFailure" to lastRun?.failure,
                    "lastRunSummary" to lastRun?.summary,
                    "rawLog" to rawTail,
                )
            )
        )
    }

    /**
     * 仅 Debug 通道 T6 验收使用：打包最近一轮报告，并在传入本机回环 server URL 时直接上传验证。
     * 为避免误向生产环境发测试报告，拒绝非 127.0.0.1 的目标地址。
     */
    private fun handleReportSend(bodyText: String, host: WebCloudHost, controller: TaskController): DebugHttpResponse {
        val params = parseOptionalJsonMap(bodyText)
        val server = (params["server"] as? String)?.trim().orEmpty()
        if (server.isNotEmpty() && !server.startsWith("http://127.0.0.1:")) {
            return DebugHttpResponse.json(
                """{"ok":false,"error":"only http://127.0.0.1:* loopback server is allowed in debug channel"}""",
                400,
                "Bad Request",
            )
        }
        val includeFrames = params["includeFrames"] as? Boolean ?: true
        val note = (params["note"] as? String).orEmpty()
        val record = controller.lastRun.value
            ?: return DebugHttpResponse.json("""{"ok":false,"error":"no_run_record"}""", 400, "Bad Request")
        val runId = (params["runId"] as? String)?.trim()?.takeIf { it.isNotEmpty() } ?: record.id
        val tempDir = File(host.appContext.filesDir, "debug-report-pkg")
        val pkg = controller.prepareReport(tempDir, runId, record.id, includeFrames, note)
        val applicationMap = runCatching { Json.decode(pkg.application.decodeToString()) as? Map<*, *> }.getOrNull()
        val metaMap = runCatching { Json.decode(pkg.files.getValue("meta").readText()) as? Map<*, *> }.getOrNull()
        val out = linkedMapOf<String, Any?>(
            "ok" to true,
            "runId" to pkg.runId,
            "parts" to pkg.files.keys.toList(),
            "application" to applicationMap,
            "meta" to metaMap,
        )
        if (server.isNotEmpty()) {
            val (install, secret) = UsageTelemetry.get(host.appContext).identity()
            when (val outcome = ReportClient(server).send(pkg, install, secret)) {
                is ReportOutcome.Sent -> {
                    out["uploaded"] = true
                    out["code"] = outcome.code
                    out["framesSkipped"] = outcome.framesSkipped
                }
                is ReportOutcome.Failed -> {
                    out["ok"] = false
                    out["uploaded"] = false
                    out["problem"] = outcome.problem.name
                    out["detail"] = outcome.detail
                }
            }
        }
        return DebugHttpResponse.json(Json.encode(out))
    }
}
