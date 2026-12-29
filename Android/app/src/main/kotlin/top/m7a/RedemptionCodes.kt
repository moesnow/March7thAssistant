package top.m7a

import android.content.Context
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.runInterruptible
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.net.URI
import java.time.Instant
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZoneOffset
import java.util.concurrent.Callable
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.ExecutorCompletionService
import java.util.concurrent.Executors
import java.util.concurrent.Future
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.zip.ZipInputStream
import javax.net.ssl.HttpsURLConnection

/** 官网维护的兑换码列表，与电脑版 tasks.daily.redemption 读同一份、用同样的主源与 Mirror酱 兜底。 */
internal object RedemptionCodeList {
    internal val URLS = listOf(
        "https://m7a.top/assets/config/redemption_codes.json",
        "https://raw.githubusercontent.com/moesnow/March7thAssistant/refs/heads/main/assets/config/redemption_codes.json",
    )
    internal const val MIRROR_FALLBACK_URL =
        "https://mirrorchyan.com/api/resources/March7thAssistant/latest?user_agent=m7a_app_android&channel=stable"
    private const val BUNDLED = "assets/config/redemption_codes.json"
    private const val MAX_BYTES = 512 * 1024
    private const val BUDGET_MS = 15_000L

    /** bundled 为 true 表示联网都没成功，用的是安装包自带的列表。 */
    class Latest(val codes: List<String>, val bundled: Boolean)

    /** 优先并发请求主地址，采用第一份有效列表；都失败时回退 Mirror酱 隐藏注释，最后再读安装包自带列表。 */
    suspend fun latest(context: Context, server: String = "cn"): Latest =
        latest(bundled = { bundled(context) }, server = server)

    internal suspend fun latest(
        bundled: () -> String,
        openConnection: (String) -> HttpsURLConnection = { URI(it).toURL().openConnection() as HttpsURLConnection },
        budgetMs: Long = BUDGET_MS,
        server: String = "cn",
        nowInstant: () -> Instant = Instant::now,
    ): Latest = withContext(Dispatchers.IO) {
        val context = coroutineContext
        val deadline = now() + budgetMs
        val stopped = AtomicBoolean()
        val connections = ConcurrentHashMap.newKeySet<HttpsURLConnection>()
        val executor = Executors.newFixedThreadPool(URLS.size)
        val responses = ExecutorCompletionService<List<String>?>(executor)
        val futures = mutableListOf<Future<List<String>?>>()

        fun checkActive() {
            context.ensureActive()
            if (stopped.get()) throw CancellationException()
            if (now() >= deadline) throw IOException("获取兑换码列表超时")
        }

        try {
            for (url in URLS) {
                futures += responses.submit(Callable {
                    try {
                        checkActive()
                        val connection = openConnection(url)
                        connections.add(connection)
                        try {
                            checkActive()
                            validCodes(download(connection, deadline, ::checkActive), nowInstant(), server).also { checkActive() }
                        } finally {
                            runCatching { connection.disconnect() }
                            connections.remove(connection)
                        }
                    } catch (_: Exception) {
                        null
                    }
                })
            }
            for (attempt in URLS.indices) {
                context.ensureActive()
                val remaining = deadline - now()
                if (remaining <= 0) break
                val response = runInterruptible { responses.poll(remaining, TimeUnit.MILLISECONDS) } ?: break
                val codes = response.get()
                if (codes != null) return@withContext Latest(codes, bundled = false)
            }

            // 主源均失败且尚未超时：单次无 CDK 回退请求 Mirror酱 stable 更新日志解析隐藏兑换码注释。
            context.ensureActive()
            val mirrorRemaining = deadline - now()
            if (mirrorRemaining > 0) {
                val mirrorFuture = executor.submit(Callable {
                    try {
                        checkActive()
                        val connection = openConnection(MIRROR_FALLBACK_URL)
                        connections.add(connection)
                        try {
                            checkActive()
                            val body = download(connection, deadline, ::checkActive)
                            validCodesFromMirrorResponse(body, nowInstant(), server).also { checkActive() }
                        } finally {
                            runCatching { connection.disconnect() }
                            connections.remove(connection)
                        }
                    } catch (_: Exception) {
                        null
                    }
                })
                futures += mirrorFuture
                val fallbackCodes = try {
                    runInterruptible { mirrorFuture.get(mirrorRemaining, TimeUnit.MILLISECONDS) }
                } catch (error: CancellationException) {
                    throw error
                } catch (_: Exception) {
                    null
                }
                if (fallbackCodes != null) return@withContext Latest(fallbackCodes, bundled = false)
            }
        } finally {
            stopped.set(true)
            futures.forEach { it.cancel(true) }
            executor.shutdownNow()
            connections.forEach { runCatching { it.disconnect() } }
        }
        context.ensureActive()
        Latest(validCodes(bundled(), nowInstant(), server), bundled = true)
    }

    /** 从 Mirror酱 `/latest` JSON 响应体的 `data.release_note` 中提取并过滤有效兑换码。 */
    internal fun validCodesFromMirrorResponse(json: String, now: Instant, server: String = "cn"): List<String> {
        val root = requireNotNull(Json.decode(json) as? Map<*, *>) { "Mirror酱响应不是对象" }
        val code = (root["code"] as? Long)?.toInt()
        require(code == 0) { "Mirror酱返回异常状态码：$code" }
        val data = requireNotNull(root["data"] as? Map<*, *>) { "Mirror酱响应缺少 data 字段" }
        val releaseNote = requireNotNull(data["release_note"] as? String) { "Mirror酱响应缺少 release_note" }
        val entries = requireNotNull(parseRedemptionCodesComment(releaseNote)) { "Mirror酱更新日志缺少有效兑换码注释" }
        return validCodesFromEntries(entries, now, server)
    }

    /**
     * 指定服务器还没过期的兑换码，顺序与列表相同。expires_at 为 null 表示不过期，不带时区的按 UTC，读不出的跳过。
     * 整份不是 JSON 数组时抛出异常。
     */
    fun validCodes(json: String, now: Instant, server: String = "cn"): List<String> {
        val items = requireNotNull(Json.decode(json) as? List<*>) { "兑换码列表不是数组" }
        return items.mapNotNull { item ->
            val entry = item as? Map<*, *> ?: return@mapNotNull null
            val code = (entry["code"] as? String)?.takeIf { entry["server"] == server && it.isNotBlank() }
                ?: return@mapNotNull null
            when (val expires = entry["expires_at"]) {
                null -> code
                is String -> code.takeIf { expiry(expires)?.isAfter(now) == true }
                else -> null
            }
        }.distinct()
    }

    private fun expiry(text: String): Instant? = runCatching { OffsetDateTime.parse(text).toInstant() }
        .recoverCatching { LocalDateTime.parse(text).toInstant(ZoneOffset.UTC) }
        .getOrNull()

    private fun download(connection: HttpsURLConnection, deadline: Long, checkActive: () -> Unit): String {
        val remaining = deadline - now()
        if (remaining <= 0) throw IOException("获取兑换码列表超时")
        connection.connectTimeout = minOf(5_000L, remaining).toInt()
        connection.readTimeout = minOf(8_000L, remaining).toInt()
        connection.setRequestProperty("Accept", "application/json")
        connection.setRequestProperty("User-Agent", "March7thAssistant-Android")
        val status = connection.responseCode
        if (status != 200) throw IOException("兑换码列表 HTTP $status")
        // 和电脑版一样只收 JSON 和纯文本，代理出错时常返回网页。
        val type = connection.contentType?.substringBefore(';')?.trim()?.lowercase()
        if (type != null && type !in setOf("application/json", "text/plain")) throw IOException("兑换码列表类型 $type")
        val body = ByteArrayOutputStream()
        connection.inputStream.use { input ->
            val buffer = ByteArray(16 * 1024)
            while (true) {
                checkActive()
                val size = input.read(buffer)
                if (size < 0) break
                if (body.size() + size > MAX_BYTES) throw IOException("兑换码列表过大")
                body.write(buffer, 0, size)
            }
        }
        return body.toByteArray().decodeToString(throwOnInvalidSequence = true)
    }

    private fun bundled(context: Context): String = ZipInputStream(context.assets.open("project.zip").buffered()).use { zip ->
        generateSequence { zip.nextEntry }.firstOrNull { it.name == BUNDLED } ?: throw IOException("安装包里没有兑换码列表")
        zip.readBytes().decodeToString()
    }

    private fun now() = System.nanoTime() / 1_000_000
}
