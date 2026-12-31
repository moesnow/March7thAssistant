package top.m7a

import java.io.File
import java.nio.file.Files
import java.nio.file.StandardCopyOption
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

enum class LogLevel { DEBUG, INFO, WARNING, ERROR }
enum class LogCategory { TASK, DEVICE, APP }

data class LogEntry(
    val time: String?,
    val level: LogLevel,
    val category: LogCategory,
    val message: String,
    val heading: Boolean = false,
)

/** 每轮最后一行日志的开头，后面接结果。上报取出错原因时跳过这一行。 */
internal const val RUN_END_LOG = "本轮结束："

/** 收尾没能确认时那行错误日志的开头。它是结果不是原因，上报取出错原因时也跳过。 */
internal const val CLEANUP_UNCONFIRMED_LOG = "任务清理未确认："

private val clockFormat = DateTimeFormatter.ofPattern("HH:mm:ss", Locale.ROOT)
private const val tracebackHeader = "Traceback (most recent call last):"
private val readableErrors = setOf("AdbError", "GameRecoveryError", "PowerError", "TouchProfileInputError")

/** 日志行首可能带区服标签（如 "[官服] "），拆成标签和正文，方便着色和不影响内容识别。 */
internal data class LogTagParts(val tag: String, val body: String)

private const val MAX_TAG_LENGTH = 24

internal fun splitLogTag(message: String): LogTagParts? {
    if (!message.startsWith("[")) return null
    val end = message.indexOf(']')
    if (end <= 1 || end > MAX_TAG_LENGTH || message.getOrNull(end + 1) != ' ') return null
    val label = message.substring(1, end)
    if (label.any { it == '\n' || it == '[' || it == ']' }) return null
    return LogTagParts(message.substring(0, end + 1), message.substring(end + 2))
}

internal fun LogEntry.forDisplay(fallback: String): LogEntry {
    if (level != LogLevel.ERROR) return this
    // 区服标签加在消息前面后，仍然要能识别并压缩后面的 Python 堆栈。
    val parts = splitLogTag(message)
    val prefix = parts?.let { it.tag + " " }.orEmpty()
    val body = parts?.body ?: message
    if (body.substringBefore('\n') != tracebackHeader) return this
    val lastHeader = body.lastIndexOf("\n$tracebackHeader\n")
    val exception = body.substring(lastHeader + 1).lineSequence().drop(1)
        .firstOrNull { it.isNotBlank() && !it.first().isWhitespace() }
    val name = exception?.substringBefore(':')?.substringAfterLast('.')
    val reason = exception?.substringAfter(':', "")?.trim()?.takeIf { it.isNotEmpty() }
    val summary = if (name != null && name in readableErrors && reason != null) reason.take(240) else fallback
    return copy(message = prefix + summary)
}

internal fun logEntry(
    timeMs: Long, level: LogLevel, category: LogCategory, message: String, heading: Boolean = false,
) = LogEntry(
    Instant.ofEpochMilli(timeMs).atZone(ZoneId.systemDefault()).format(clockFormat),
    level, category, message.replace("\r\n", "\n").replace('\r', '\n'), heading,
)

// 首行记录字段，后续行缩进一个制表符。导出的就是这份可直接阅读的日志。
internal fun LogEntry.toLogText(): String {
    val kind = if (heading) "H" else "-"
    return "[$time ${level.name} ${category.name} $kind] " + message.replace("\n", "\n\t") + "\n"
}

private fun readHeader(line: String): LogEntry? {
    if (!line.startsWith("[")) return null
    val end = line.indexOf("] ")
    if (end < 0) return null
    val fields = line.substring(1, end).split(' ')
    if (fields.size != 4 || fields[0].length != 8 || fields[3] !in setOf("H", "-")) return null
    val level = LogLevel.entries.firstOrNull { it.name == fields[1] } ?: return null
    val category = LogCategory.entries.firstOrNull { it.name == fields[2] } ?: return null
    return LogEntry(fields[0], level, category, line.substring(end + 2), heading = fields[3] == "H")
}

internal fun File.readRunLog(limit: Int): List<LogEntry> = useLines { lines ->
    val tail = ArrayDeque<LogEntry>()
    var entry: LogEntry? = null
    val message = StringBuilder()
    fun add(item: LogEntry) {
        if (tail.size == limit) tail.removeFirst()
        tail.addLast(item)
    }
    fun flush() {
        entry?.let { add(it.copy(message = message.toString())) }
        entry = null
        message.clear()
    }
    for (line in lines) {
        if (entry != null && line.startsWith('\t')) {
            message.append('\n').append(line, 1, line.length)
        } else {
            flush()
            val header = readHeader(line)
            if (header == null) {
                // U2 的日志缺少类别和分节字段，保留原文供查看和导出。
                add(LogEntry(null, LogLevel.INFO, LogCategory.APP, line))
            } else {
                entry = header
                message.append(header.message)
            }
        }
    }
    flush()
    tail.toList()
}

/** 保留近期调试记录，和本轮原始运行日志一起打进反馈文件。调用方与运行日志共用一把锁。 */
internal class RunDiagnostics(directory: File, private val chunkBytes: Long = 512L * 1024) {
    private val current = File(directory, "last-run-diagnostics.log")
    private val previous = File(directory, "last-run-diagnostics.previous.log")

    fun clear() {
        Files.deleteIfExists(previous.toPath())
        Files.deleteIfExists(current.toPath())
    }

    fun append(entry: LogEntry) {
        val bytes = entry.toLogText().toByteArray(Charsets.UTF_8)
        if (current.length() > 0 && current.length() + bytes.size > chunkBytes) {
            Files.move(current.toPath(), previous.toPath(), StandardCopyOption.REPLACE_EXISTING)
        }
        current.appendBytes(bytes)
    }

    /** 有内容的诊断文件，先旧后新。 */
    fun files(): List<File> = listOf(previous, current).filter { it.length() > 0 }
}
