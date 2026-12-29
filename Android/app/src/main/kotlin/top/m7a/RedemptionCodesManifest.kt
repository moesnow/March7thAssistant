package top.m7a

import java.time.Instant
import java.time.LocalDateTime
import java.time.OffsetDateTime
import java.time.ZoneOffset

internal const val REDEMPTION_CODES_SCHEMA_VERSION = 1
internal const val REDEMPTION_CODES_MARKER = "m7a:redemption-codes"

private const val MAX_REDEMPTION_JSON_BYTES = 16 * 1024
private const val MAX_REDEMPTION_ENTRIES = 128
private const val MAX_CODE_CHARS = 128

private val redemptionServerRegex = Regex("""^[a-z][a-z0-9_-]{0,31}$""")
private val redemptionCommentRegex = Regex(
    """<!--\s*m7a:redemption-codes(?:\s+(.*?))?\s*-->""",
    RegexOption.DOT_MATCHES_ALL,
)
private val standaloneRedemptionLineRegex = Regex(
    """(?:\r?\n[ \t]*<!--\s*m7a:redemption-codes(?:\s+.*?)?\s*-->[ \t]*(?=\r?\n|$)|^[ \t]*<!--\s*m7a:redemption-codes(?:\s+.*?)?\s*-->[ \t]*(?:\r?\n|$))""",
    setOf(RegexOption.DOT_MATCHES_ALL, RegexOption.MULTILINE),
)
private val inlineRedemptionCommentRegex = Regex(
    """<!--\s*m7a:redemption-codes(?:\s+.*?)?\s*-->""",
    RegexOption.DOT_MATCHES_ALL,
)

internal data class RedemptionCodeEntry(
    val server: String,
    val code: String,
    val expiresAt: String?,
)

internal fun stripRedemptionCodesComments(markdown: String): String {
    if (!markdown.contains(REDEMPTION_CODES_MARKER)) return markdown
    val withoutLines = standaloneRedemptionLineRegex.replace(markdown, "")
    return inlineRedemptionCommentRegex.replace(withoutLines, "")
}

/** 从 Release / Mirror酱 更新日志中解析隐藏兑换码注释；缺失、冲突或字段非法时返回 null。 */
internal fun parseRedemptionCodesComment(body: String): List<RedemptionCodeEntry>? {
    if (!body.contains(REDEMPTION_CODES_MARKER)) return null
    val matches = redemptionCommentRegex.findAll(body).toList()
    if (matches.size != 1) return null

    val payload = matches.single().groupValues[1].trim()
    if (payload.isEmpty() || payload.toByteArray(Charsets.UTF_8).size > MAX_REDEMPTION_JSON_BYTES) return null
    if (payload.contains("--")) return null

    val root = runCatching { Json.decode(payload) as? Map<*, *> }.getOrNull() ?: return null
    val version = (root["v"] as? Long)?.takeIf { it == REDEMPTION_CODES_SCHEMA_VERSION.toLong() }
        ?: return null
    if (version != REDEMPTION_CODES_SCHEMA_VERSION.toLong()) return null

    val rawCodes = root["codes"] as? List<*> ?: return null
    if (rawCodes.size > MAX_REDEMPTION_ENTRIES) return null

    val entries = ArrayList<RedemptionCodeEntry>(rawCodes.size)
    val seen = HashSet<Pair<String, String>>(rawCodes.size)
    for (item in rawCodes) {
        val entry = item as? Map<*, *> ?: return null
        val server = (entry["s"] as? String)?.takeIf { redemptionServerRegex.matches(it) && !it.contains("--") }
            ?: return null
        val code = (entry["c"] as? String)?.trim()?.takeIf { candidate ->
            candidate.isNotEmpty() && candidate.length <= MAX_CODE_CHARS && candidate.none { it.code < 32 || it.code == 127 }
        } ?: return null
        val rawExpires = entry["e"]
        val expiresAt = when (rawExpires) {
            null -> null
            is String -> rawExpires.trim().takeIf { it.isNotEmpty() }?.also {
                if (parseRedemptionExpiry(it) == null) return null
            }
            else -> return null
        }
        if (!seen.add(server to code)) return null
        entries += RedemptionCodeEntry(server = server, code = code, expiresAt = expiresAt)
    }

    return entries
}

internal fun validCodesFromEntries(
    entries: List<RedemptionCodeEntry>,
    now: Instant,
    server: String,
): List<String> = entries.mapNotNull { entry ->
    if (entry.server != server) return@mapNotNull null
    val exp = entry.expiresAt ?: return@mapNotNull entry.code
    entry.code.takeIf { parseRedemptionExpiry(exp)?.isAfter(now) == true }
}.distinct()

private fun parseRedemptionExpiry(text: String): Instant? = runCatching { OffsetDateTime.parse(text).toInstant() }
    .recoverCatching { LocalDateTime.parse(text).toInstant(ZoneOffset.UTC) }
    .getOrNull()
