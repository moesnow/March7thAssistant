package top.m7a

/** active-task 既用于检测中断，也用于恢复游戏声音。旧版本只保存了权限名。 */
internal data class ActiveTaskMarker(val privilege: Privilege, val runId: String?) {
    fun encode(): String = if (runId == null) privilege.name else "${privilege.name}\n$runId"

    companion object {
        fun decode(text: String): ActiveTaskMarker? {
            val privilege = Privilege.entries.firstOrNull { it.name == text.substringBefore('\n') } ?: return null
            val runId = text.substringAfter('\n', "").takeIf { it.isNotBlank() && '\n' !in it }
            return ActiveTaskMarker(privilege, runId)
        }
    }
}

/** 已记录终态的同一轮可能仅有音频待恢复，保留正常启动状态，结果仍可在反馈页查看。 */
internal fun TaskState.withActiveMarker(marker: ActiveTaskMarker?, lastRun: RunRecord?): TaskState {
    val matching = lastRun?.takeIf { it.id == marker?.runId }
    if (!matching?.result.isNullOrBlank()) return this
    return copy(phase = TaskPhase.FAILED, errorCode = "interrupted", resultTask = matching?.task)
}
