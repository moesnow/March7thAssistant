package top.m7a.schedule

import android.content.Context
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import top.m7a.Json
import top.m7a.TaskId
import java.time.DayOfWeek
import java.time.LocalTime
import java.time.format.DateTimeFormatter
import java.util.UUID

/** 定时策略持久化。沿用简单 JSON 存在 SharedPreferences，读写都在锁内完成。 */
class ScheduleStore private constructor(context: Context) {
    private val prefs = context.applicationContext.getSharedPreferences(PREFS, Context.MODE_PRIVATE)
    private val lock = Any()

    private val _strategies = MutableStateFlow(read())
    val strategies: StateFlow<List<ScheduleStrategy>> = _strategies.asStateFlow()

    fun all(): List<ScheduleStrategy> = _strategies.value

    fun get(id: String): ScheduleStrategy? = all().firstOrNull { it.id == id }

    fun add(strategy: ScheduleStrategy) = mutate { it + strategy }

    fun update(strategy: ScheduleStrategy) = mutate { list ->
        list.map { if (it.id == strategy.id) strategy else it }
    }

    fun remove(id: String) = mutate { list -> list.filterNot { it.id == id } }

    fun setEnabled(id: String, enabled: Boolean) = mutate { list ->
        list.map { if (it.id == id) it.copy(enabled = enabled) else it }
    }

    fun recordResult(
        id: String,
        result: ExecutionResult,
        message: String? = null,
        executedAt: Long = System.currentTimeMillis(),
    ) = mutate { list ->
        list.map {
            if (it.id == id) {
                it.copy(lastExecutedAt = executedAt, lastResult = result, lastResultMessage = message)
            } else {
                it
            }
        }
    }

    fun importAll(strategies: List<ScheduleStrategy>) = mutate { strategies }

    private fun mutate(transform: (List<ScheduleStrategy>) -> List<ScheduleStrategy>) {
        synchronized(lock) {
            val next = transform(_strategies.value)
            prefs.edit().putString(KEY, encode(next)).commit()
            _strategies.value = next
        }
    }

    private fun read(): List<ScheduleStrategy> = decode(prefs.getString(KEY, null))

    companion object {
        private const val PREFS = "schedule-strategies"
        private const val KEY = "strategies"
        private val TIME_FORMAT = DateTimeFormatter.ofPattern("HH:mm")

        @Volatile
        private var instance: ScheduleStore? = null

        fun get(context: Context): ScheduleStore = instance ?: synchronized(this) {
            instance ?: ScheduleStore(context).also { instance = it }
        }

        internal fun encode(strategies: List<ScheduleStrategy>): String =
            Json.encode(strategies.map(::encodeStrategy))

        internal fun decode(raw: String?): List<ScheduleStrategy> {
            if (raw.isNullOrBlank()) return emptyList()
            return runCatching {
                val list = Json.decode(raw) as? List<*> ?: return emptyList()
                list.mapNotNull { item -> (item as? Map<*, *>)?.let(::decodeStrategy) }
            }.getOrDefault(emptyList())
        }

        private fun encodeStrategy(strategy: ScheduleStrategy): Map<String, Any?> = buildMap {
            put("id", strategy.id)
            put("name", strategy.name)
            put("enabled", strategy.enabled)
            put("scheduleType", strategy.scheduleType.name)
            put("daysOfWeek", strategy.daysOfWeek.sortedBy { it.value }.map { it.value })
            put("executionTimes", strategy.executionTimes.sorted().map { it.format(TIME_FORMAT) })
            strategy.startTimeMs?.let { put("startTimeMs", it) }
            strategy.intervalMinutes?.let { put("intervalMinutes", it) }
            put("task", strategy.task.name)
            put("forceStart", strategy.forceStart)
            put("unlockRetryCount", strategy.unlockRetryCount)
            put("autoScreenSaver", strategy.autoScreenSaver)
            put("autoSleepAfterTask", strategy.autoSleepAfterTask)
            put("createdAt", strategy.createdAt)
            strategy.lastExecutedAt?.let { put("lastExecutedAt", it) }
            strategy.lastResult?.let { put("lastResult", it.name) }
            strategy.lastResultMessage?.let { put("lastResultMessage", it) }
        }

        private fun decodeStrategy(map: Map<*, *>): ScheduleStrategy? {
            val name = (map["name"] as? String)?.takeIf { it.isNotBlank() } ?: return null
            val type = enumOrNull<ScheduleType>(map["scheduleType"] as? String) ?: ScheduleType.FIXED_TIME
            val days = (map["daysOfWeek"] as? List<*>).orEmpty().mapNotNull { value ->
                DayOfWeek.entries.firstOrNull { it.value == (value as? Number)?.toInt() }
            }.toSet()
            val times = (map["executionTimes"] as? List<*>).orEmpty().mapNotNull { value ->
                (value as? String)?.let { runCatching { LocalTime.parse(it, TIME_FORMAT) }.getOrNull() }
            }.distinct().sorted()
            return ScheduleStrategy(
                id = (map["id"] as? String)?.takeIf { it.isNotBlank() } ?: UUID.randomUUID().toString(),
                name = name,
                enabled = (map["enabled"] as? Boolean) ?: true,
                scheduleType = type,
                daysOfWeek = days,
                executionTimes = times,
                startTimeMs = (map["startTimeMs"] as? Number)?.toLong()?.takeIf { it > 0 },
                intervalMinutes = (map["intervalMinutes"] as? Number)?.toInt()?.takeIf { it > 0 },
                task = enumOrNull<TaskId>(map["task"] as? String) ?: TaskId.ROUTINE,
                forceStart = (map["forceStart"] as? Boolean) ?: false,
                unlockRetryCount = (
                    (map["unlockRetryCount"] as? Number)?.toInt()
                        ?: if ((map["unlockRetry"] as? Boolean) == true) 1 else 0
                    ).coerceIn(0, ScheduleRetryLogic.MAX_UNLOCK_RETRY),
                autoScreenSaver = (map["autoScreenSaver"] as? Boolean) ?: false,
                autoSleepAfterTask = (map["autoSleepAfterTask"] as? Boolean) ?: false,
                createdAt = (map["createdAt"] as? Number)?.toLong() ?: System.currentTimeMillis(),
                lastExecutedAt = (map["lastExecutedAt"] as? Number)?.toLong()?.takeIf { it > 0 },
                lastResult = enumOrNull<ExecutionResult>(map["lastResult"] as? String),
                lastResultMessage = (map["lastResultMessage"] as? String)?.takeIf { it.isNotBlank() },
            )
        }

        private inline fun <reified T : Enum<T>> enumOrNull(name: String?): T? =
            enumValues<T>().firstOrNull { it.name == name }
    }
}
