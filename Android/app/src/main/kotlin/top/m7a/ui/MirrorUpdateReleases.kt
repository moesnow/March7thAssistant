package top.m7a.ui

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import top.m7a.Json
import java.io.IOException
import java.net.URI
import java.net.URLEncoder
import javax.net.ssl.HttpsURLConnection

private const val MIRROR_LATEST_API = "https://mirrorchyan.com/api/resources/March7thAssistant/latest"
private const val MIRROR_USER_AGENT = "m7a_app_android"
private const val MIRROR_MAX_RESPONSE_CHARS = 256 * 1024
private const val MIRROR_TIMEOUT_MS = 12_000L
private const val MIRROR_MAX_APK_BYTES = 2L * 1024L * 1024L * 1024L
private const val MIRROR_ERROR_RESOURCE_NOT_FOUND = 8001
private val MIRROR_CDK_FALLBACK_CODES = setOf(7001, 7002, 7003, 7004, 7005, 8001, 8009)

/**
 * 通过 Mirror酱 接口查询安卓更新：
 * - 携带 CDK 直连时优先解析更新日志隐藏清单，若清单缺失或损坏则直接采用 Mirror酱 返回的 `filesize` 与 `sha256`；
 * - 无 CDK 回退时从更新日志隐藏清单中恢复 GitHub 下载元数据。
 */
internal object MirrorUpdateReleases {
    private data class Lookup(val release: UpdateRelease?)

    suspend fun latest(
        channel: UpdateChannel,
        installedVersion: String,
        cdk: String? = null,
        supportedAbis: List<String> = emptyList(),
        openConnection: (URI) -> HttpsURLConnection = ::openApkConnection,
    ): UpdateRelease? {
        val result = withTimeoutOrNull(MIRROR_TIMEOUT_MS) {
            Lookup(fetchLatest(channel, installedVersion, cdk, supportedAbis, openConnection))
        } ?: throw IOException("查询 Mirror酱 安卓发布超时")
        return result.release
    }

    private suspend fun fetchLatest(
        channel: UpdateChannel,
        installedVersion: String,
        cdk: String?,
        supportedAbis: List<String>,
        openConnection: (URI) -> HttpsURLConnection,
    ): UpdateRelease? = withContext(Dispatchers.IO) {
        val context = currentCoroutineContext()
        val uri = buildMirrorLatestUri(channel, cdk)
        val connection = openConnection(uri)
        val rawBody = withUpdateConnection(connection) {
            connection.connectTimeout = 5_000
            connection.readTimeout = 5_000
            connection.instanceFollowRedirects = false
            // 含 CDK 的响应只用于这次查询，避免 HTTP 缓存保存请求 URL。
            connection.useCaches = false
            connection.setRequestProperty("Accept", "application/json")
            val status = connection.responseCode
            val stream = (if (status == 200) connection.inputStream else connection.errorStream)
                ?: throw IOException("Mirror酱 HTTP $status")
            val body = stream.bufferedReader(Charsets.UTF_8).use { reader ->
                val out = StringBuilder()
                val buffer = CharArray(4096)
                val deadline = System.nanoTime() + 5_000_000_000L
                while (true) {
                    context.ensureActive()
                    if (System.nanoTime() >= deadline) throw IOException("Mirror酱接口请求超时")
                    val count = reader.read(buffer)
                    if (count < 0) break
                    if (out.length + count > MIRROR_MAX_RESPONSE_CHARS) throw IOException("Mirror酱接口响应过大")
                    out.append(buffer, 0, count)
                }
                out.toString()
            }
            status to body
        }
        parseMirrorLatestResponse(rawBody.first, rawBody.second, channel, installedVersion, supportedAbis)
    }
}

private fun encodeQueryParam(value: String): String =
    URLEncoder.encode(value, Charsets.UTF_8.name()).replace("+", "%20")

internal fun buildMirrorLatestUri(channel: UpdateChannel, cdk: String? = null): URI {
    // 不传 current_version，避免服务端在同版本时返回 placeholder 占位日志，并保持与 mirrorApkDownload 一致。
    val query = buildString {
        append("user_agent=").append(MIRROR_USER_AGENT)
        append("&os=android")
        append("&channel=").append(channel.mirrorQuery)
        val trimmedCdk = cdk?.trim().orEmpty()
        if (trimmedCdk.isNotEmpty()) {
            append("&cdk=").append(encodeQueryParam(trimmedCdk))
        }
    }
    return URI("$MIRROR_LATEST_API?$query")
}

internal fun parseMirrorLatestResponse(
    status: Int,
    body: String,
    channel: UpdateChannel,
    installedVersion: String,
    supportedAbis: List<String> = emptyList(),
): UpdateRelease? {
    val root = runCatching { Json.decode(body) as? Map<*, *> }.getOrNull()
        ?: throw IOException("Mirror酱响应格式无效（HTTP $status）")
    val code = (root["code"] as? Long)?.toInt()
        ?: throw IOException("Mirror酱响应缺少状态码（HTTP $status）")
    if (code != 0) throw MirrorCdkError(code)
    if (status != 200) throw IOException("Mirror酱 HTTP $status")

    val data = root["data"] as? Map<*, *>
        ?: throw IOException("Mirror酱响应缺少 data 字段")
    val versionName = (data["version_name"] as? String)?.trim().orEmpty()
    if (versionName.isEmpty()) throw IOException("Mirror酱响应缺少 version_name")
    val releaseNote = data["release_note"] as? String ?: ""
    val packageSize = data["filesize"] as? Long
    val packageSha256 = data["sha256"] as? String
    val updateType = data["update_type"] as? String ?: ""
    return parseMirrorAndroidRelease(
        versionName = versionName,
        releaseNote = releaseNote,
        channel = channel,
        installedVersion = installedVersion,
        supportedAbis = supportedAbis,
        packageSize = packageSize,
        packageSha256 = packageSha256,
        updateType = updateType,
    )
}

internal fun parseMirrorAndroidRelease(
    versionName: String,
    releaseNote: String,
    channel: UpdateChannel,
    installedVersion: String,
    supportedAbis: List<String> = emptyList(),
    packageSize: Long? = null,
    packageSha256: String? = null,
    updateType: String = "",
): UpdateRelease? {
    val target = UpdateVersion.parse(versionName)
        ?: throw IOException("Mirror酱返回的版本号无效：$versionName")
    if (!channel.includesPrerelease && target.isPrerelease) return null

    val manifest = parseReleaseManifest(releaseNote, expectedTag = versionName)
    if (manifest != null) {
        return manifest.toAndroidUpdateRelease(releaseNote, supportedAbis)
    }

    // 携带 CDK 查询时，若更新日志缺少隐藏清单，可直接使用 Mirror酱 响应中的包大小与 SHA-256。
    val normalizedType = updateType.trim().lowercase()
    val validSize = packageSize?.takeIf { it in 1L..MIRROR_MAX_APK_BYTES }
    val validSha = packageSha256?.let(::normalizeUpdateSha256)
    if (validSize != null && validSha != null && (normalizedType.isEmpty() || normalizedType == "full")) {
        val cleanNotes = if (releaseNote.trim().equals("placeholder", ignoreCase = true)) "" else releaseNote
        return UpdateRelease(
            version = versionName,
            publishedOn = null,
            notes = cleanNotes,
            sizeBytes = validSize,
            sha256 = validSha,
        )
    }

    val installed = UpdateVersion.parse(installedVersion)
    if (installed != null && target <= installed) {
        // 已是最新版本时无需下载元数据，保留公告展示即可（过滤服务端 placeholder 占位值）。
        val notes = if (releaseNote.trim().equals("placeholder", ignoreCase = true)) "" else releaseNote
        return UpdateRelease(version = versionName, publishedOn = null, notes = notes, sizeBytes = null)
    }
    throw IOException("Mirror酱更新日志缺少有效的安卓安装包元数据")
}

/**
 * 统一更新检测路由：
 * - 更新源选择 Mirror酱 且已配置非空 CDK 时，直接携带 CDK 通过 Mirror酱 检查更新；
 *   若 CDK 失效或该通道暂缺则回退到 GitHub → Mirror酱无 CDK 路径；
 * - 其他情况优先访问 GitHub API，失败后再尝试通过 Mirror酱 无 CDK 获取更新日志清单。
 */
internal suspend fun resolveAndroidUpdateRelease(
    channel: UpdateChannel,
    source: UpdateSource,
    readCdk: suspend () -> String?,
    fetchGitHub: suspend (UpdateChannel) -> UpdateRelease?,
    fetchMirror: suspend (channel: UpdateChannel, cdk: String?) -> UpdateRelease?,
): UpdateRelease? {
    val configuredCdk = if (source == UpdateSource.MIRROR) {
        try {
            readCdk()?.trim()?.takeIf(String::isNotEmpty)
        } catch (error: CancellationException) {
            throw error
        } catch (_: Exception) {
            null
        }
    } else {
        null
    }

    if (configuredCdk != null) {
        return try {
            fetchMirror(channel, configuredCdk)
        } catch (error: CancellationException) {
            throw error
        } catch (error: MirrorCdkError) {
            if (error.code in MIRROR_CDK_FALLBACK_CODES) {
                fetchGitHubWithMirrorFallback(channel, fetchGitHub, fetchMirror)
            } else {
                throw error
            }
        }
    }

    return fetchGitHubWithMirrorFallback(channel, fetchGitHub, fetchMirror)
}

private suspend fun fetchGitHubWithMirrorFallback(
    channel: UpdateChannel,
    fetchGitHub: suspend (UpdateChannel) -> UpdateRelease?,
    fetchMirror: suspend (channel: UpdateChannel, cdk: String?) -> UpdateRelease?,
): UpdateRelease? = try {
    fetchGitHub(channel)
} catch (error: CancellationException) {
    throw error
} catch (githubError: Exception) {
    try {
        fetchMirror(channel, null)
    } catch (fallbackError: CancellationException) {
        throw fallbackError
    } catch (fallbackError: MirrorCdkError) {
        if (fallbackError.code == MIRROR_ERROR_RESOURCE_NOT_FOUND) null else throw githubError
    } catch (_: Exception) {
        throw githubError
    }
}
