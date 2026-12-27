package top.m7a.ui

import top.m7a.ChallengeMember
import top.m7a.CurrencyWarsDifficulty
import top.m7a.CurrencyWarsStrategy
import top.m7a.CurrencyWarsType
import top.m7a.PermissionState
import top.m7a.R
import top.m7a.RunMode
import top.m7a.StepResult
import top.m7a.StepStatus
import top.m7a.TaskConfig
import top.m7a.TaskId
import top.m7a.TaskState
import top.m7a.isSupportedIn
import java.time.DayOfWeek
import java.time.Instant
import java.time.ZonedDateTime
import java.time.temporal.ChronoUnit

/**
 * 任务页里的一页。tasks 是在这一页能开始的任务，第一个是默认的；
 * 空的是只随日常或完整运行执行的设置页（领取奖励、活动、资产管理）。
 */
internal enum class TaskPage(val title: Int, val tasks: List<TaskId>) {
    ROUTINE(R.string.routine, listOf(TaskId.ROUTINE)),
    MAIN(R.string.task_main, listOf(TaskId.MAIN)),
    DAILY(R.string.daily, listOf(TaskId.DAILY)),
    POWER(R.string.power, listOf(TaskId.POWER)),
    REDEEM(R.string.redemption, listOf(TaskId.REDEEM)),
    CURRENCY_WARS(R.string.task_currency_wars, listOf(TaskId.CURRENCY_WARS, TaskId.CURRENCY_WARS_LOOP)),
    DIVERGENT(R.string.task_divergent, listOf(TaskId.DIVERGENT, TaskId.DIVERGENT_LOOP)),
    CHALLENGE(R.string.task_challenge, listOf(TaskId.FORGOTTEN_HALL, TaskId.PURE_FICTION, TaskId.APOCALYPTIC)),
    UNKNOWABLE(R.string.task_unknowable, listOf(TaskId.UNKNOWABLE)),
    DREAMLAND(R.string.task_dreamland, listOf(TaskId.DREAMLAND)),
    REWARDS(R.string.rewards, emptyList()),
    ACTIVITY(R.string.step_activity, emptyList()),
    ASSETS(R.string.task_assets, emptyList());

    /** 领取奖励两种运行方式都有；活动和资产管理只有网页版会执行。 */
    fun availableIn(mode: RunMode): Boolean = when (this) {
        REWARDS -> true
        ACTIVITY, ASSETS -> mode == RunMode.WEBVIEW_CLOUD
        else -> tasks.any { it.isSupportedIn(mode) }
    }
}

/** 任务所在的页。单次和循环在同一页，逐光捡金三种玩法也在同一页。 */
internal val TaskId.page: TaskPage
    get() = TaskPage.entries.first { this in it.tasks }

/** 「常规任务」里的分组，和电脑版任务页一样按「每天 / 每周」分；奖励领完就不用再跑的玩法在「专项任务」里，见 SpecialTask。 */
internal enum class TaskGroup(val title: Int, val note: Int?, val pages: List<TaskPage>) {
    COMMON(
        R.string.task_group_common, null,
        listOf(TaskPage.ROUTINE, TaskPage.MAIN, TaskPage.DAILY, TaskPage.POWER, TaskPage.REDEEM),
    ),
    WEEKLY(
        R.string.task_group_weekly, R.string.task_group_weekly_note,
        listOf(TaskPage.CURRENCY_WARS, TaskPage.DIVERGENT, TaskPage.CHALLENGE),
    ),
}

/** 首页大按钮能固定跑的任务：每天都可能跑的几项。周常、专项和兑换码在各自的任务页里单独开始。 */
internal val HOME_TASKS = listOf(TaskId.ROUTINE, TaskId.MAIN, TaskId.DAILY, TaskId.POWER)

/** 实际的首页任务：没设过、不在可选范围或当前运行方式不支持时用日常。 */
internal fun homeTaskFor(saved: TaskId?, mode: RunMode): TaskId =
    saved?.takeIf { it in HOME_TASKS && it.isSupportedIn(mode) } ?: TaskId.ROUTINE

/** Python 交回的完成时间戳键名，见 PROGRESS_TIMESTAMP_KEYS。 */
internal object Stamp {
    const val DAILY = "last_run_timestamp"
    const val ECHO = "echo_of_war_timestamp"
    const val RELIC = "weekly_relic_cleanup_timestamp"
    const val RESIN = "asset_self_molding_resin_timestamp"
    const val EMBER_SPECIAL = "asset_ember_special_pass_timestamp"
    const val EMBER_REGULAR = "asset_ember_regular_pass_timestamp"
    const val EMBER_DESTINY = "asset_ember_tracks_of_destiny_timestamp"
    const val CURRENCY_WARS = "currencywars_timestamp"
    const val DIVERGENT = "weekly_divergent_timestamp"
    const val FORGOTTEN_HALL = "forgottenhall_timestamp"
    const val PURE_FICTION = "purefiction_timestamp"
    const val APOCALYPTIC = "apocalyptic_timestamp"
}

/** 完成记录按哪种周期刷新。 */
internal enum class Cycle { DAY, WEEK, MONTH }

/** 游戏每天 4 点刷新，和 Python 配置 refresh_hour 的默认值一致。 */
internal const val REFRESH_HOUR = 4

/**
 * 上次完成后是否已经过了下一次刷新，规则照抄 Python 的 Date.is_next_x_am、is_next_mon_x_am 和 is_next_month_x_am。
 * 没有记录算已到期。
 */
internal fun isDue(cycle: Cycle, lastMillis: Long?, now: ZonedDateTime = ZonedDateTime.now(), hour: Int = REFRESH_HOUR): Boolean {
    if (lastMillis == null || lastMillis <= 0) return true
    val last = Instant.ofEpochMilli(lastMillis).atZone(now.zone)
    val sameDay = last.withHour(hour).truncatedTo(ChronoUnit.HOURS)
    val next = when (cycle) {
        Cycle.DAY -> if (last.hour < hour) sameDay else sameDay.plusDays(1)
        Cycle.WEEK -> if (last.dayOfWeek == DayOfWeek.MONDAY && last.hour < hour) {
            sameDay
        } else {
            // Python 的 weekday() 周一为 0；周一 4 点以后完成的，要等到下周一。
            val weekday = last.dayOfWeek.value - 1
            sameDay.plusDays(if (weekday == 0) 7L else (7 - weekday).toLong())
        }
        Cycle.MONTH -> if (last.dayOfMonth == 1 && last.hour < hour) sameDay else sameDay.withDayOfMonth(1).plusMonths(1)
    }
    return !now.isBefore(next)
}

/** Python 交回的完成时间（毫秒）。每日实训和历战余响兼容旧字段。 */
internal fun TaskState.stamp(key: String): Long? = taskTimestamps[key] ?: when (key) {
    Stamp.DAILY -> lastDailyDone
    Stamp.ECHO -> lastEchoDone
    else -> null
}

/** 这个周期里已经完成过。 */
internal fun TaskState.doneThis(cycle: Cycle, key: String, now: ZonedDateTime = ZonedDateTime.now()): Boolean =
    !isDue(cycle, stamp(key), now)

/** 逐光捡金的三种玩法：设置字段各一套，完成时间各记一个。 */
internal enum class ChallengeMode(val task: TaskId, val title: Int, val maxLevel: Int, val stamp: String) {
    FORGOTTEN_HALL(TaskId.FORGOTTEN_HALL, R.string.task_forgotten_hall, TaskConfig.MAX_FORGOTTEN_HALL_LEVEL, Stamp.FORGOTTEN_HALL),
    PURE_FICTION(TaskId.PURE_FICTION, R.string.task_pure_fiction, TaskConfig.MAX_PURE_FICTION_LEVEL, Stamp.PURE_FICTION),
    APOCALYPTIC(TaskId.APOCALYPTIC, R.string.task_apocalyptic, TaskConfig.MAX_APOCALYPTIC_LEVEL, Stamp.APOCALYPTIC),
}

internal fun TaskConfig.challengeEnabled(mode: ChallengeMode): Boolean = when (mode) {
    ChallengeMode.FORGOTTEN_HALL -> forgottenHallEnable
    ChallengeMode.PURE_FICTION -> pureFictionEnable
    ChallengeMode.APOCALYPTIC -> apocalypticEnable
}

internal fun TaskConfig.withChallengeEnabled(mode: ChallengeMode, value: Boolean): TaskConfig = when (mode) {
    ChallengeMode.FORGOTTEN_HALL -> copy(forgottenHallEnable = value)
    ChallengeMode.PURE_FICTION -> copy(pureFictionEnable = value)
    ChallengeMode.APOCALYPTIC -> copy(apocalypticEnable = value)
}

internal fun TaskConfig.challengeStellar(mode: ChallengeMode): Boolean = when (mode) {
    ChallengeMode.FORGOTTEN_HALL -> forgottenHallStellar
    ChallengeMode.PURE_FICTION -> pureFictionStellar
    ChallengeMode.APOCALYPTIC -> apocalypticStellar
}

internal fun TaskConfig.withChallengeStellar(mode: ChallengeMode, value: Boolean): TaskConfig = when (mode) {
    ChallengeMode.FORGOTTEN_HALL -> copy(forgottenHallStellar = value)
    ChallengeMode.PURE_FICTION -> copy(pureFictionStellar = value)
    ChallengeMode.APOCALYPTIC -> copy(apocalypticStellar = value)
}

internal fun TaskConfig.challengeLevels(mode: ChallengeMode): IntRange = when (mode) {
    ChallengeMode.FORGOTTEN_HALL -> forgottenHallLevelStart..forgottenHallLevelEnd
    ChallengeMode.PURE_FICTION -> pureFictionLevelStart..pureFictionLevelEnd
    ChallengeMode.APOCALYPTIC -> apocalypticLevelStart..apocalypticLevelEnd
}

internal fun TaskConfig.withChallengeLevels(mode: ChallengeMode, start: Int, end: Int): TaskConfig = when (mode) {
    ChallengeMode.FORGOTTEN_HALL -> copy(forgottenHallLevelStart = start, forgottenHallLevelEnd = end)
    ChallengeMode.PURE_FICTION -> copy(pureFictionLevelStart = start, pureFictionLevelEnd = end)
    ChallengeMode.APOCALYPTIC -> copy(apocalypticLevelStart = start, apocalypticLevelEnd = end)
}

internal fun TaskConfig.challengeTeam(mode: ChallengeMode, index: Int): List<ChallengeMember> = when (mode) {
    ChallengeMode.FORGOTTEN_HALL -> when (index) {
        1 -> forgottenHallTeam1
        2 -> forgottenHallTeam2
        else -> forgottenHallTeam3
    }
    ChallengeMode.PURE_FICTION -> when (index) {
        1 -> pureFictionTeam1
        2 -> pureFictionTeam2
        else -> pureFictionTeam3
    }
    ChallengeMode.APOCALYPTIC -> when (index) {
        1 -> apocalypticTeam1
        2 -> apocalypticTeam2
        else -> apocalypticTeam3
    }
}

internal fun TaskConfig.withChallengeTeam(mode: ChallengeMode, index: Int, team: List<ChallengeMember>): TaskConfig = when (mode) {
    ChallengeMode.FORGOTTEN_HALL -> when (index) {
        1 -> copy(forgottenHallTeam1 = team)
        2 -> copy(forgottenHallTeam2 = team)
        else -> copy(forgottenHallTeam3 = team)
    }
    ChallengeMode.PURE_FICTION -> when (index) {
        1 -> copy(pureFictionTeam1 = team)
        2 -> copy(pureFictionTeam2 = team)
        else -> copy(pureFictionTeam3 = team)
    }
    ChallengeMode.APOCALYPTIC -> when (index) {
        1 -> copy(apocalypticTeam1 = team)
        2 -> copy(apocalypticTeam2 = team)
        else -> copy(apocalypticTeam3 = team)
    }
}

/** 队伍编辑页编辑的队伍：mode 为空是「回忆一」的队伍，否则是逐光捡金某种玩法的第 index 队（1～3）。 */
internal data class TeamSlot(val mode: ChallengeMode?, val index: Int) {
    val key: String
        get() = mode?.let { "${it.name}.$index" } ?: MEMORY_ONE

    /** 默认队伍只是示例，开始前要换成自己账号里有的角色。 */
    val example: List<ChallengeMember>
        get() = when {
            mode == null -> TaskConfig.DEFAULT_MEMORY_ONE_TEAM
            index == 1 -> TaskConfig.DEFAULT_CHALLENGE_TEAM1
            index == 2 -> TaskConfig.DEFAULT_CHALLENGE_TEAM2
            else -> TaskConfig.DEFAULT_CHALLENGE_TEAM3
        }

    /** 和这一队同时上场、不能出现同一个角色的队伍：逐光捡金的队伍一和队伍二。 */
    val partner: TeamSlot?
        get() = when {
            mode == null -> null
            index == 1 -> TeamSlot(mode, 2)
            index == 2 -> TeamSlot(mode, 1)
            else -> null
        }

    companion object {
        const val MEMORY_ONE = "MEMORY_ONE"
        val MEMORY = TeamSlot(null, 1)

        fun parse(key: String?): TeamSlot? {
            if (key == MEMORY_ONE) return MEMORY
            val parts = key?.split('.') ?: return null
            val mode = ChallengeMode.entries.firstOrNull { it.name == parts.getOrNull(0) } ?: return null
            val index = parts.getOrNull(1)?.toIntOrNull()?.takeIf { it in 1..3 } ?: return null
            return TeamSlot(mode, index)
        }
    }
}

internal fun TaskConfig.team(slot: TeamSlot): List<ChallengeMember> =
    slot.mode?.let { challengeTeam(it, slot.index) } ?: memoryOneTeam

internal fun TaskConfig.withTeam(slot: TeamSlot, team: List<ChallengeMember>): TaskConfig =
    slot.mode?.let { withChallengeTeam(it, slot.index, team) } ?: copy(memoryOneTeam = team)

/** 秘技选项和电脑版一样：-1 是秘技 / 开怪，0 是无操作，1、2 是放几次秘技。 */
internal val TECHNIQUE_CHOICES = listOf(-1, 0, 1, 2)

/** 第 position 个位置换成 key，保留这个位置的秘技；position 等于人数时在末尾加人。已经在队里的角色不重复加。 */
internal fun List<ChallengeMember>.withMember(position: Int, key: String): List<ChallengeMember> = when {
    key.isBlank() || any { it.key == key } -> this
    position >= size -> if (size >= TaskConfig.MAX_CHALLENGE_TEAM_SIZE) this else this + ChallengeMember(key)
    else -> mapIndexed { index, member -> if (index == position) ChallengeMember(key, member.technique) else member }
}

/** 让第 position 个位置的角色下场，至少留一人。 */
internal fun List<ChallengeMember>.withoutMember(position: Int): List<ChallengeMember> =
    if (size <= 1 || position !in indices) this else filterIndexed { index, _ -> index != position }

/** 改秘技。每队只能有一人「秘技 / 开怪」，交给新的人时原来那位改成无操作。 */
internal fun List<ChallengeMember>.withTechnique(position: Int, technique: Int): List<ChallengeMember> =
    mapIndexed { index, member ->
        when {
            index == position -> member.copy(technique = technique)
            technique == -1 && member.technique == -1 -> member.copy(technique = 0)
            else -> member
        }
    }

/** 货币战争的快捷配置，取值和电脑版任务页的「快捷配置」一致（app/content/task_model.py 的 apply_preset）。 */
internal enum class CurrencyWarsPreset(
    val title: Int,
    val detail: Int,
    val type: CurrencyWarsType,
    val difficulty: CurrencyWarsDifficulty,
    val strategy: CurrencyWarsStrategy,
    val fast: Boolean,
) {
    WEEKLY(
        R.string.cw_preset_weekly, R.string.cw_preset_weekly_detail,
        CurrencyWarsType.OVERCLOCK, CurrencyWarsDifficulty.LOWEST, CurrencyWarsStrategy.DEFAULT, true,
    ),
    PROMOTION(
        R.string.cw_preset_promotion, R.string.cw_preset_promotion_detail,
        CurrencyWarsType.OVERCLOCK, CurrencyWarsDifficulty.PROMOTION_CAP, CurrencyWarsStrategy.S2_ANAXA_HIGH, false,
    ),
    RANK(
        R.string.cw_preset_rank, R.string.cw_preset_rank_detail,
        CurrencyWarsType.NORMAL, CurrencyWarsDifficulty.HIGHEST, CurrencyWarsStrategy.S2_ANAXA_HIGH, false,
    );

    fun matches(config: TaskConfig): Boolean = config.currencyWarsType == type && config.currencyWarsDifficulty == difficulty &&
        config.currencyWarsStrategy == strategy && config.currencyWarsFastMode == fast

    fun applyTo(config: TaskConfig): TaskConfig = config.copy(
        currencyWarsType = type,
        currencyWarsDifficulty = difficulty,
        currencyWarsStrategy = strategy,
        currencyWarsFastMode = fast,
    )
}

/** 除「最低职级」外的职级难度都可能进入较高难度对局。 */
internal val CurrencyWarsDifficulty.isHigherDifficulty: Boolean
    get() = this != CurrencyWarsDifficulty.LOWEST

/** 较高职级难度搭配通用策略（且未启用局内推荐攻略）时，应提醒调整策略。 */
internal fun TaskConfig.needsCurrencyWarsStrategyGuidance(): Boolean =
    !currencyWarsInmatchGuide &&
        currencyWarsStrategy == CurrencyWarsStrategy.DEFAULT &&
        currencyWarsDifficulty.isHigherDifficulty

/** 手动切换到较高职级难度且仍使用通用策略时，主动弹窗引导。 */
internal fun shouldPromptCurrencyWarsStrategy(previous: TaskConfig, newDifficulty: CurrencyWarsDifficulty): Boolean =
    newDifficulty != previous.currencyWarsDifficulty &&
        previous.copy(currencyWarsDifficulty = newDifficulty).needsCurrencyWarsStrategyGuidance()

/** 任务页底部按钮暂时不能开始的原因，判断顺序和首页大按钮一致。 */
internal enum class StartBlock { BUSY, WEB_CHECKING, WEB_UPDATE, WEB_SWITCH, WEB_LOGIN, PERMISSION_CHECKING, AUTHORIZE, IDLE }

internal fun startBlock(state: TaskState, web: WebSetup?, idle: Boolean): StartBlock? = when {
    state.busy -> StartBlock.BUSY
    web == WebSetup.CHECKING -> StartBlock.WEB_CHECKING
    web == WebSetup.VERSION_LOW -> StartBlock.WEB_UPDATE
    web == WebSetup.UNSUPPORTED -> StartBlock.WEB_SWITCH
    web == WebSetup.LOGIN -> StartBlock.WEB_LOGIN
    web != null -> StartBlock.IDLE.takeIf { idle }
    state.permission == PermissionState.CHECKING -> StartBlock.PERMISSION_CHECKING
    state.permission != PermissionState.READY -> StartBlock.AUTHORIZE
    idle -> StartBlock.IDLE
    else -> null
}

/** 结果卡和步骤清单里照常列出的步骤。没启用的收成一行；要等到周几才开始的照常列出。 */
internal val StepResult.listed: Boolean
    get() = status != StepStatus.DISABLED || startDay != null
