package top.m7a

import java.time.Instant
import java.time.ZoneOffset
import java.time.ZonedDateTime
import java.time.temporal.ChronoUnit

/** 活动公告按官服服务器时间（北京时间）写结束时间。 */
private val SERVER_TIME: ZoneOffset = ZoneOffset.ofHours(8)

/**
 * 专项任务：限时活动和奖励领完就不用再开的玩法。不算在日常和完整运行里，只在任务页单独开始。
 * 限时活动排在前面，ends 是公告的结束时间，和电脑版 module/special_catalog.py 一致；常驻玩法没有结束时间。
 */
enum class SpecialTask(val task: TaskId, val ends: ZonedDateTime? = null) {
    DREAMLAND(TaskId.DREAMLAND, ZonedDateTime.of(2027, 2, 1, 3, 59, 0, 0, SERVER_TIME)),
    UNKNOWABLE(TaskId.UNKNOWABLE);

    fun ended(now: Instant = Instant.now()): Boolean = ends != null && now.isAfter(ends.toInstant())

    /** 离结束还剩几天，按服务器时间的日期算，0 表示今天结束；常驻玩法为空。 */
    fun daysLeft(now: Instant = Instant.now()): Int? = ends?.let {
        ChronoUnit.DAYS.between(now.atZone(SERVER_TIME).toLocalDate(), it.toLocalDate()).toInt()
    }

    companion object {
        fun of(task: TaskId?): SpecialTask? = entries.firstOrNull { it.task == task }
    }
}

/**
 * 任务停在要用户自己处理的地方：不算出错，按提示做完再开始会接着跑。
 * code 是 Python 交回的结果码，和 android_task.py 的 WEBCLOUD_HANDOFFS 一一对应。
 */
enum class HandOff(val code: String, val task: TaskId) {
    EPILOGUE_WALK("dreamland_epilogue_walk", TaskId.DREAMLAND),
    TOMB_LOCKED("unknowable_tomb_locked", TaskId.UNKNOWABLE),
    STORY_REQUIRED("unknowable_story_required", TaskId.UNKNOWABLE),
    TIME_LIMIT("unknowable_timeout", TaskId.UNKNOWABLE);

    companion object {
        fun of(code: String?): HandOff? = entries.firstOrNull { it.code == code }
    }
}

/** 专项任务最近一次的情况，时间都是毫秒。result 是那一轮的结果码，还在跑或者没有正常结束时为空。 */
data class SpecialRecord(
    val ranAt: Long? = null,
    val result: String? = null,
    val summary: String? = null,
    /** 用户标为已领完的时间，没标过或恢复后为空。 */
    val doneAt: Long? = null,
) {
    val handOff: HandOff?
        get() = HandOff.of(result)
}

fun TaskState.special(task: TaskId): SpecialRecord = specials[task] ?: SpecialRecord()

/** 收进「已领完 · 已结束」的专项任务。 */
internal fun TaskState.specialFinished(special: SpecialTask, now: Instant = Instant.now()): Boolean =
    special(special.task).doneAt != null || special.ended(now)

/** 上次停在要用户自己处理的地方，之后没再跑过，也没有收进「已领完 · 已结束」。隔天打开任务页还会提示。 */
internal fun TaskState.pendingHandOff(special: SpecialTask, now: Instant = Instant.now()): HandOff? =
    special(special.task).handOff.takeUnless { specialFinished(special, now) }

/** 有还没跑过的限时活动，任务页的「专项任务」上带一个圆点。 */
internal fun TaskState.hasNewEvent(now: Instant = Instant.now()): Boolean = SpecialTask.entries.any {
    it.ends != null && !specialFinished(it, now) && special(it.task).ranAt == null
}

/** 首页要提一下的限时活动：没结束、没标为已领完，上次也没有跑完。 */
internal fun TaskState.homeEvent(now: Instant = Instant.now()): SpecialTask? = SpecialTask.entries.firstOrNull {
    it.ends != null && !specialFinished(it, now) && special(it.task).result != "success"
}

/** 刚结束的这一轮停在哪个要用户自己处理的地方，没有就为空。 */
val TaskState.handOff: HandOff?
    get() = HandOff.of(errorCode).takeIf { phase == TaskPhase.FAILED }

/** 标为已领完，doneAt 为空是恢复。这一轮正停在这个任务上时，标完就不用再提示下一步。 */
internal fun TaskState.withSpecialDone(task: TaskId, doneAt: Long?): TaskState {
    val marked = copy(specials = specials + (task to special(task).copy(doneAt = doneAt)))
    if (doneAt == null || handOff?.task != task) return marked
    return marked.copy(
        phase = TaskPhase.IDLE, errorCode = null, cleanupUnconfirmed = false, resultTask = null, steps = emptyList(),
    )
}

internal fun encodeSpecials(records: Map<TaskId, SpecialRecord>): String = Json.encode(
    records.entries.associate { (task, record) ->
        task.name to linkedMapOf(
            "ran_at" to record.ranAt, "result" to record.result, "summary" to record.summary, "done_at" to record.doneAt,
        )
    },
)

/** 整份读不出来时当作没有记录，不认识的任务跳过。 */
internal fun decodeSpecials(text: String?): Map<TaskId, SpecialRecord> {
    val root = text?.let { runCatching { Json.decode(it) }.getOrNull() } as? Map<*, *> ?: return emptyMap()
    return SpecialTask.entries.mapNotNull { special ->
        val row = root[special.task.name] as? Map<*, *> ?: return@mapNotNull null
        fun time(key: String) = (row[key] as? Long)?.takeIf { it > 0 }
        special.task to SpecialRecord(time("ran_at"), row["result"] as? String, row["summary"] as? String, time("done_at"))
    }.toMap()
}
