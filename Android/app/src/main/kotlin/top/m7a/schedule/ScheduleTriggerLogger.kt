package top.m7a.schedule

import android.content.Context
import org.json.JSONObject
import java.io.BufferedWriter
import java.io.File
import java.io.FileWriter
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.concurrent.atomic.AtomicBoolean

/** 定时触发日志：每次触发一个 JSON 行文件，超过上限自动清理最旧的。 */
class ScheduleTriggerLogger(private val context: Context) {

    private val logDir: File
        get() = File(context.filesDir, "schedule").apply { if (!exists()) mkdirs() }

    /** 打开一次触发会话；并发会话各写不同文件，互不影响。 */
    fun open(
        strategyId: String,
        strategyName: String,
        scheduledTimeMs: Long,
        runMode: String = "",
    ): Session {
        val now = System.currentTimeMillis()
        val timeStr = Instant.ofEpochMilli(now).atZone(ZoneId.systemDefault()).format(FILE_DATE_FORMAT)
        val file = File(logDir, "$LOG_PREFIX$timeStr$LOG_EXTENSION")
        val writer = BufferedWriter(FileWriter(file, true))
        val session = Session(writer)
        try {
            session.writeEntry(
                TriggerLogEntry.Header(
                    strategyId = strategyId,
                    strategyName = strategyName,
                    scheduledTimeMs = scheduledTimeMs,
                    actualTimeMs = now,
                    runMode = runMode,
                )
            )
        } catch (_: Exception) {
            session.forceClose()
        }
        return session
    }

    fun writeClosed(
        strategyId: String,
        strategyName: String,
        scheduledTimeMs: Long,
        result: ExecutionResult,
        message: String? = null,
        runMode: String = "",
    ) {
        val session = open(strategyId, strategyName, scheduledTimeMs, runMode)
        if (!message.isNullOrBlank()) session.append(message)
        session.end(result, message)
    }

    data class TriggerLogSummary(
        val fileName: String,
        val header: TriggerLogEntry.Header,
        val footer: TriggerLogEntry.Footer?,
    )

    fun getLogSummaries(): List<TriggerLogSummary> = try {
        logDir.listFiles { file ->
            file.isFile && file.name.startsWith(LOG_PREFIX) && file.name.endsWith(LOG_EXTENSION)
        }?.mapNotNull(::parseSummary)?.sortedByDescending { it.header.actualTimeMs } ?: emptyList()
    } catch (_: Exception) {
        emptyList()
    }

    fun readLogFile(fileName: String): List<TriggerLogEntry> = try {
        val file = File(logDir, fileName)
        if (!file.exists()) emptyList() else file.readLines().mapNotNull { line ->
            if (line.isBlank()) null else runCatching { decodeEntry(JSONObject(line)) }.getOrNull()
        }
    } catch (_: Exception) {
        emptyList()
    }

    fun deleteLog(fileName: String): Boolean = try {
        File(logDir, fileName).delete()
    } catch (_: Exception) {
        false
    }

    fun clearAll() {
        try {
            logDir.listFiles { file ->
                file.isFile && file.name.startsWith(LOG_PREFIX) && file.name.endsWith(LOG_EXTENSION)
            }?.forEach { it.delete() }
        } catch (_: Exception) {
            // 清理失败不影响后续触发
        }
    }

    private fun parseSummary(file: File): TriggerLogSummary? = try {
        val lines = file.readLines().filter { it.isNotBlank() }
        if (lines.isEmpty()) null else {
            val header = decodeEntry(JSONObject(lines.first())) as? TriggerLogEntry.Header
            val footer = lines.lastOrNull()?.let { runCatching { decodeEntry(JSONObject(it)) }.getOrNull() }
                as? TriggerLogEntry.Footer
            header?.let { TriggerLogSummary(file.name, it, footer) }
        }
    } catch (_: Exception) {
        null
    }

    private fun purgeLogs() {
        try {
            val files = logDir.listFiles { file ->
                file.isFile && file.name.startsWith(LOG_PREFIX) && file.name.endsWith(LOG_EXTENSION)
            }?.sortedByDescending { it.lastModified() } ?: return
            if (files.size > MAX_LOG_FILES) files.drop(MAX_LOG_FILES).forEach { it.delete() }
        } catch (_: Exception) {
            // 清理失败不影响后续触发
        }
    }

    private fun encodeEntry(entry: TriggerLogEntry): JSONObject = when (entry) {
        is TriggerLogEntry.Header -> JSONObject().apply {
            put("type", "header")
            put("strategyId", entry.strategyId)
            put("strategyName", entry.strategyName)
            put("scheduledTimeMs", entry.scheduledTimeMs)
            put("actualTimeMs", entry.actualTimeMs)
            put("runMode", entry.runMode)
        }

        is TriggerLogEntry.Log -> JSONObject().apply {
            put("type", "log")
            put("time", entry.time)
            put("message", entry.message)
        }

        is TriggerLogEntry.Footer -> JSONObject().apply {
            put("type", "footer")
            put("time", entry.time)
            put("result", entry.result.name)
            entry.message?.let { put("message", it) }
        }
    }

    private fun decodeEntry(json: JSONObject): TriggerLogEntry? = when (json.optString("type")) {
        "header" -> TriggerLogEntry.Header(
            strategyId = json.optString("strategyId"),
            strategyName = json.optString("strategyName"),
            scheduledTimeMs = json.optLong("scheduledTimeMs"),
            actualTimeMs = json.optLong("actualTimeMs"),
            runMode = json.optString("runMode"),
        )

        "log" -> TriggerLogEntry.Log(
            time = json.optLong("time"),
            message = json.optString("message"),
        )

        "footer" -> TriggerLogEntry.Footer(
            time = json.optLong("time"),
            result = ExecutionResult.entries.firstOrNull { it.name == json.optString("result") }
                ?: ExecutionResult.FAILED_START,
            message = json.optString("message", "").takeIf { it.isNotBlank() },
        )

        else -> null
    }

    inner class Session internal constructor(private val writer: BufferedWriter) {
        private val closed = AtomicBoolean(false)

        fun append(message: String) {
            if (message.isBlank()) return
            writeEntry(TriggerLogEntry.Log(time = System.currentTimeMillis(), message = message))
        }

        fun end(result: ExecutionResult, message: String? = null) {
            if (!closed.compareAndSet(false, true)) return
            try {
                val footer: TriggerLogEntry = TriggerLogEntry.Footer(
                    time = System.currentTimeMillis(),
                    result = result,
                    message = message?.takeIf { it.isNotBlank() },
                )
                synchronized(writer) {
                    writer.write(encodeEntry(footer).toString())
                    writer.newLine()
                    writer.flush()
                }
            } catch (_: Exception) {
                // 写失败不影响触发流程
            } finally {
                try {
                    writer.close()
                } catch (_: Exception) {
                }
                purgeLogs()
            }
        }

        internal fun writeEntry(entry: TriggerLogEntry) {
            if (closed.get()) return
            try {
                synchronized(writer) {
                    if (closed.get()) return
                    writer.write(encodeEntry(entry).toString())
                    writer.newLine()
                    writer.flush()
                }
            } catch (_: Exception) {
                // 写失败不影响触发流程
            }
        }

        internal fun forceClose() {
            closed.set(true)
            try {
                writer.close()
            } catch (_: Exception) {
            }
        }
    }

    private companion object {
        const val LOG_PREFIX = "trigger_"
        const val LOG_EXTENSION = ".log"
        const val MAX_LOG_FILES = 100
        val FILE_DATE_FORMAT: DateTimeFormatter = DateTimeFormatter.ofPattern("yyyyMMdd_HHmmss_SSS")
    }
}
