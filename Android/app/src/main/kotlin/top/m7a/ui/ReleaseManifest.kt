package top.m7a.ui

import top.m7a.Json
import java.net.URI

internal const val RELEASE_MANIFEST_SCHEMA_VERSION = 1
internal const val RELEASE_MANIFEST_MARKER = "m7a:release-manifest"

private const val MAX_MANIFEST_JSON_BYTES = 32 * 1024
private const val MAX_MANIFEST_ASSETS = 32
private const val MAX_MANIFEST_ASSET_BYTES = 10L * 1024L * 1024L * 1024L

private val manifestTagRegex = Regex("""^v[0-9]+(?:\.[0-9]+)+(?:-[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*)?$""")
private val manifestAssetNameRegex = Regex("""^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$""")
private val manifestSlugRegex = Regex("""^[a-z][a-z0-9_-]{0,31}$""")
private val manifestArchRegex = Regex("""^[a-z0-9][a-z0-9_-]{0,31}$""")
private val manifestSha256Regex = Regex("""^[0-9a-f]{64}$""")

private val manifestCommentRegex = Regex(
    """<!--\s*m7a:release-manifest(?:\s+(.*?))?\s*-->""",
    RegexOption.DOT_MATCHES_ALL,
)
private val standaloneManifestLineRegex = Regex(
    """(?:\r?\n[ \t]*<!--\s*m7a:release-manifest(?:\s+.*?)?\s*-->[ \t]*(?=\r?\n|$)|^[ \t]*<!--\s*m7a:release-manifest(?:\s+.*?)?\s*-->[ \t]*(?:\r?\n|$))""",
    setOf(RegexOption.DOT_MATCHES_ALL, RegexOption.MULTILINE),
)
private val inlineManifestCommentRegex = Regex(
    """<!--\s*m7a:release-manifest(?:\s+.*?)?\s*-->""",
    RegexOption.DOT_MATCHES_ALL,
)

internal data class ReleaseAssetMeta(
    val name: String,
    val platform: String,
    val arch: String,
    val type: String,
    val size: Long,
    val sha256: String,
) {
    fun downloadUrl(tag: String): String {
        require(isValidManifestTag(tag)) { "无效的发布标签：$tag" }
        require(isValidAssetName(name)) { "无效的安装包文件名：$name" }
        val encodedTag = URI(null, null, "/$tag", null).rawPath.substring(1)
        val encodedName = URI(null, null, "/$name", null).rawPath.substring(1)
        return "${UpdateSource.GITHUB.pageUrl}/download/$encodedTag/$encodedName"
    }
}

internal data class ReleaseManifest(
    val version: Int,
    val tag: String,
    val assets: List<ReleaseAssetMeta>,
) {
    fun findAsset(platform: String, arch: String? = null, type: String? = null): ReleaseAssetMeta? =
        assets.firstOrNull { asset ->
            asset.platform == platform &&
                (arch == null || asset.arch == arch) &&
                (type == null || asset.type == type)
        }

    /** 优先匹配设备 ABI，否则回退到通用包（universal）。 */
    fun androidApkAsset(supportedAbis: List<String> = emptyList()): ReleaseAssetMeta? {
        val apks = assets.filter {
            it.platform == "android" && it.type == "full" && it.name.endsWith(".apk", ignoreCase = true)
        }
        for (abi in supportedAbis) {
            apks.firstOrNull { it.arch.equals(abi, ignoreCase = true) }?.let { return it }
        }
        return apks.firstOrNull { it.arch == "universal" }
    }

    fun toAndroidUpdateRelease(rawNotes: String, supportedAbis: List<String> = emptyList()): UpdateRelease? {
        val apk = androidApkAsset(supportedAbis) ?: return null
        return UpdateRelease(
            version = tag,
            publishedOn = null,
            notes = rawNotes,
            sizeBytes = apk.size,
            sha256 = apk.sha256,
            assetName = apk.name,
        )
    }

    fun androidApkDownload(supportedAbis: List<String> = emptyList()): ApkDownload? {
        val apk = androidApkAsset(supportedAbis) ?: return null
        return runCatching { apkDownload(apk.downloadUrl(tag), apk.size, apk.sha256) }.getOrNull()
    }
}

internal fun stripReleaseManifestComments(markdown: String): String {
    if (!markdown.contains(RELEASE_MANIFEST_MARKER)) return markdown
    val withoutLines = standaloneManifestLineRegex.replace(markdown, "")
    return inlineManifestCommentRegex.replace(withoutLines, "")
}

/** 从原始 Release / Mirror酱 更新日志中解析隐藏更新清单；缺失、冲突或字段非法时返回 null。 */
internal fun parseReleaseManifest(body: String, expectedTag: String? = null): ReleaseManifest? {
    if (!body.contains(RELEASE_MANIFEST_MARKER)) return null
    val matches = manifestCommentRegex.findAll(body).toList()
    if (matches.size != 1) return null

    val payload = matches.single().groupValues[1].trim()
    if (payload.isEmpty() || payload.toByteArray(Charsets.UTF_8).size > MAX_MANIFEST_JSON_BYTES) return null
    if (payload.contains("--")) return null

    val root = runCatching { Json.decode(payload) as? Map<*, *> }.getOrNull() ?: return null
    val version = (root["v"] as? Long)?.takeIf { it == RELEASE_MANIFEST_SCHEMA_VERSION.toLong() }?.toInt()
        ?: return null

    val tag = (root["tag"] as? String)?.takeIf(::isValidManifestTag) ?: return null
    if (expectedTag != null && tag != expectedTag) return null

    val rawAssets = root["assets"] as? List<*> ?: return null
    if (rawAssets.size !in 1..MAX_MANIFEST_ASSETS) return null

    val assets = ArrayList<ReleaseAssetMeta>(rawAssets.size)
    val seenNames = HashSet<String>(rawAssets.size)
    for (item in rawAssets) {
        val entry = item as? Map<*, *> ?: return null
        val name = (entry["name"] as? String)?.takeIf(::isValidAssetName) ?: return null
        if (!seenNames.add(name)) return null
        val platform = (entry["platform"] as? String)?.takeIf { isValidSlug(it, manifestSlugRegex) } ?: return null
        val arch = (entry["arch"] as? String)?.takeIf { isValidSlug(it, manifestArchRegex) } ?: return null
        val type = (entry["type"] as? String)?.takeIf { isValidSlug(it, manifestSlugRegex) } ?: return null
        val size = (entry["size"] as? Long)?.takeIf { it in 1L..MAX_MANIFEST_ASSET_BYTES } ?: return null
        val sha256 = (entry["sha256"] as? String)?.takeIf(manifestSha256Regex::matches) ?: return null
        assets += ReleaseAssetMeta(name, platform, arch, type, size, sha256)
    }

    return ReleaseManifest(version, tag, assets)
}

private fun isValidManifestTag(tag: String): Boolean =
    manifestTagRegex.matches(tag) && !tag.contains("--")

private fun isValidAssetName(name: String): Boolean =
    manifestAssetNameRegex.matches(name) && !name.contains("..") && !name.contains("--")

private fun isValidSlug(value: String, pattern: Regex): Boolean =
    pattern.matches(value) && !value.contains("--")
