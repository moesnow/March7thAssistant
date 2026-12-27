package top.m7a.ui

import androidx.compose.runtime.Composable
import androidx.compose.runtime.ReadOnlyComposable
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.material3.MaterialTheme
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withStyle
import top.m7a.Catalog
import top.m7a.CurrencyWarsDifficulty
import top.m7a.CurrencyWarsInvestment
import top.m7a.CurrencyWarsStrategy
import top.m7a.CurrencyWarsType
import top.m7a.CurrencyWarsUnfinished
import top.m7a.DivergentType
import top.m7a.R
import top.m7a.StepId
import top.m7a.StepResult
import top.m7a.StepStatus
import top.m7a.TaskConfig
import top.m7a.TaskId
import top.m7a.UnknowableMode
import top.m7a.UnknowableTendency
import top.m7a.plannedSteps

/** 列表行尾、页头的状态胶囊。 */
internal class PillStatus(val text: String, val tone: Tone)

internal val TaskPage.icon: ImageVector
    get() = when (this) {
        TaskPage.ROUTINE -> M7Icons.Routine
        TaskPage.MAIN -> M7Icons.FullRun
        TaskPage.DAILY -> M7Icons.Daily
        TaskPage.POWER -> M7Icons.Bolt
        TaskPage.REDEEM -> M7Icons.Ticket
        TaskPage.CURRENCY_WARS -> M7Icons.Coins
        TaskPage.DIVERGENT -> M7Icons.Planet
        TaskPage.CHALLENGE -> M7Icons.Trophy
        TaskPage.UNKNOWABLE -> M7Icons.Wand
        TaskPage.DREAMLAND -> M7Icons.Equalizer
        TaskPage.REWARDS -> M7Icons.Gift
        TaskPage.ACTIVITY -> M7Icons.Sparkle
        TaskPage.ASSETS -> M7Icons.Inventory
    }

internal val CurrencyWarsType.title: Int
    get() = when (this) {
        CurrencyWarsType.NORMAL -> R.string.cw_type_normal
        CurrencyWarsType.OVERCLOCK -> R.string.cw_type_overclock
    }

internal val CurrencyWarsDifficulty.title: Int
    get() = when (this) {
        CurrencyWarsDifficulty.LOWEST -> R.string.cw_difficulty_lowest
        CurrencyWarsDifficulty.CURRENT -> R.string.cw_difficulty_current
        CurrencyWarsDifficulty.HIGHEST -> R.string.cw_difficulty_highest
        CurrencyWarsDifficulty.PROMOTION_CAP -> R.string.cw_difficulty_promotion_cap
    }

internal val CurrencyWarsStrategy.title: Int
    get() = when (this) {
        CurrencyWarsStrategy.DEFAULT -> R.string.cw_strategy_default
        CurrencyWarsStrategy.S2_ANAXA_HIGH -> R.string.cw_strategy_anaxa_high
        CurrencyWarsStrategy.S2_ANAXA_A820 -> R.string.cw_strategy_anaxa_a820
    }

internal val CurrencyWarsStrategy.detail: Int
    get() = when (this) {
        CurrencyWarsStrategy.DEFAULT -> R.string.cw_strategy_default_detail
        CurrencyWarsStrategy.S2_ANAXA_HIGH -> R.string.cw_strategy_anaxa_high_detail
        CurrencyWarsStrategy.S2_ANAXA_A820 -> R.string.cw_strategy_anaxa_a820_detail
    }

internal val CurrencyWarsUnfinished.title: Int
    get() = when (this) {
        CurrencyWarsUnfinished.RESTART -> R.string.cw_unfinished_restart
        CurrencyWarsUnfinished.RESUME -> R.string.cw_unfinished_resume
    }

internal val CurrencyWarsInvestment.title: Int
    get() = when (this) {
        CurrencyWarsInvestment.STRATEGY -> R.string.cw_investment_strategy
        CurrencyWarsInvestment.CATALOG -> R.string.cw_investment_catalog
    }

internal val DivergentType.title: Int
    get() = when (this) {
        DivergentType.NORMAL -> R.string.divergent_type_normal
        DivergentType.CYCLE -> R.string.divergent_type_cycle
    }

internal val UnknowableMode.title: Int
    get() = when (this) {
        UnknowableMode.FRACTAL -> R.string.unknowable_mode_fractal
        UnknowableMode.COLLECTION -> R.string.unknowable_mode_collection
    }

internal val UnknowableMode.detail: Int
    get() = when (this) {
        UnknowableMode.FRACTAL -> R.string.unknowable_mode_fractal_detail
        UnknowableMode.COLLECTION -> R.string.unknowable_mode_collection_detail
    }

internal val UnknowableTendency.title: Int
    get() = when (this) {
        UnknowableTendency.ULTIMATE -> R.string.unknowable_tendency_ultimate
        UnknowableTendency.DOT -> R.string.unknowable_tendency_dot
        UnknowableTendency.FOLLOW_UP -> R.string.unknowable_tendency_follow_up
        UnknowableTendency.BREAK -> R.string.unknowable_tendency_break
    }

/** 秘技选项的名称，和电脑版一样。 */
@Composable
@ReadOnlyComposable
internal fun techniqueLabel(technique: Int): String = when (technique) {
    -1 -> tr(R.string.technique_opener)
    0 -> tr(R.string.technique_none)
    else -> tr(R.string.technique_count, technique)
}

internal fun characterName(key: String, catalog: Catalog): String =
    catalog.characters.firstOrNull { it.id == key }?.title ?: key

/** 长名字可以断开的地方：括号前、间隔号后。「三月七「冬去煦至」」排不下时换成「三月七」和「「冬去煦至」」两行。 */
internal fun nameParts(name: String): List<String> {
    val parts = mutableListOf<String>()
    var start = 0
    for (i in 1 until name.length) {
        if (name[i] == '「' || name[i] == '（' || name[i - 1] == '·') {
            parts += name.substring(start, i)
            start = i
        }
    }
    parts += name.substring(start)
    return parts
}

/** 这一轮会做的步骤，按顺序用「、」连起来；一步都不做时提示去打开。 */
@Composable
@ReadOnlyComposable
internal fun stepsBrief(steps: List<StepResult>): String {
    val names = steps.filter { it.status == StepStatus.PENDING }.map { stepName(it) }
    return if (names.isEmpty()) tr(R.string.task_brief_nothing) else tr(R.string.task_routine_brief, names.joinToString(tr(R.string.list_separator)))
}

/** 完整运行比日常多做的周常和月常。 */
internal val MAIN_EXTRA_STEPS = listOf(
    StepId.CURRENCY_WARS, StepId.DIVERGENT, StepId.FORGOTTEN_HALL, StepId.PURE_FICTION, StepId.APOCALYPTIC, StepId.RESIN, StepId.EMBER,
)

/** 完整运行这一轮会顺带做的周常和月常（已经开着的）。 */
internal fun mainExtras(config: TaskConfig, today: Int): List<StepId> =
    plannedSteps(TaskId.MAIN, config, today).filter { it.step in MAIN_EXTRA_STEPS && it.status == StepStatus.PENDING }.mapNotNull { it.step }

@Composable
@ReadOnlyComposable
internal fun mainBrief(config: TaskConfig, today: Int): String {
    val extras = mainExtras(config, today)
    return if (extras.isEmpty()) {
        tr(R.string.task_main_same)
    } else {
        tr(R.string.task_main_brief, extras.map { tr(it.title) }.joinToString(tr(R.string.list_separator)))
    }
}

internal fun dailyBrief(config: TaskConfig): Int = when {
    config.dailyEnable && config.rewardEnable && config.quest -> R.string.task_daily_both
    config.dailyEnable -> R.string.task_daily_complete_only
    config.rewardEnable && config.quest -> R.string.task_daily_collect_only
    else -> R.string.task_daily_nothing
}

@Composable
@ReadOnlyComposable
internal fun unknowableBrief(config: TaskConfig): String = when (config.unknowableMode) {
    UnknowableMode.FRACTAL -> tr(R.string.unknowable_brief_fractal, config.unknowableDifficulty, config.unknowableCount)
    UnknowableMode.COLLECTION -> tr(R.string.unknowable_brief_collection)
}

/** 步骤链，这一轮不做的步骤置灰并划掉，读屏时读出原因。 */
internal class Brief(val text: AnnotatedString, val spoken: String)

@Composable
internal fun routineBrief(steps: List<StepResult>): Brief {
    val muted = MaterialTheme.colorScheme.outline
    val arrow = tr(R.string.step_separator)
    val marker = "\u0000"
    val parts = tr(R.string.task_routine_chain, marker).split(marker)
    val names = steps.map { stepName(it) }
    val spoken = steps.mapIndexed { index, step ->
        when {
            step.status != StepStatus.DISABLED -> names[index]
            step.startDay != null -> tr(R.string.task_step_later, names[index], tr(R.string.step_starts_on, weekday(step.startDay)))
            else -> tr(R.string.task_step_disabled, names[index])
        }
    }
    val text = buildAnnotatedString {
        append(parts.first())
        steps.forEachIndexed { index, step ->
            if (index > 0) append(arrow)
            if (step.status == StepStatus.DISABLED) {
                withStyle(SpanStyle(color = muted, textDecoration = TextDecoration.LineThrough)) { append(names[index]) }
            } else {
                append(names[index])
            }
        }
        append(parts.getOrElse(1) { "" })
    }
    return Brief(text, tr(R.string.task_routine_chain, spoken.joinToString(tr(R.string.list_separator))))
}

@Composable
internal fun powerBrief(config: TaskConfig, catalog: Catalog): String {
    val type = config.instanceType
    val name = instanceLabel(type, config.instanceName(type, catalog), catalog)
    val plan = config.powerPlan
    // 打开培养目标时，体力计划之后先按目标选副本，读不到才刷这里选的副本。
    val main = when {
        plan.isEmpty() && config.buildTarget -> tr(R.string.task_power_target, name)
        plan.isEmpty() -> tr(R.string.task_power_default, name)
        config.planContinue && config.buildTarget -> tr(R.string.task_power_plan_then_target, planSize(plan))
        config.planContinue -> tr(R.string.task_power_plan_then_default, planSize(plan), name)
        else -> tr(R.string.task_power_plan_only, planSize(plan))
    }
    val uses = when {
        config.reserve && config.fuel -> R.string.task_power_uses_both
        config.reserve -> R.string.task_power_uses_reserve
        config.fuel -> R.string.task_power_uses_fuel
        else -> return main
    }
    return tr(R.string.sentence_join, main, tr(uses))
}

@Composable
internal fun powerSummary(config: TaskConfig, catalog: Catalog): String {
    val type = config.instanceType
    val name = instanceLabel(type, config.instanceName(type, catalog), catalog)
    return if (config.buildTarget) tr(R.string.power_group_target, name) else tr(R.string.option_instance_summary, tr(type.title), name)
}

@Composable
internal fun rewardsSummary(config: TaskConfig, web: Boolean): String {
    if (!config.rewardEnable) return tr(R.string.rewards_off)
    return listOfNotNull(
        tr(R.string.option_dispatch).takeIf { config.dispatch },
        tr(R.string.option_mail).takeIf { config.mail },
        tr(R.string.option_assist).takeIf { config.assist },
        tr(R.string.option_quest).takeIf { config.quest },
        tr(R.string.option_srpass).takeIf { config.srpass },
        tr(R.string.redemption).takeIf { config.redemption },
        tr(R.string.option_achievement).takeIf { web && config.achievement },
        tr(R.string.option_message).takeIf { config.message },
    ).ifEmpty { listOf(tr(R.string.rewards_none)) }.joinToString(tr(R.string.list_separator))
}

@Composable
internal fun dailySummary(config: TaskConfig, web: Boolean): String = tr(
    when {
        config.dailyEnable && web && config.memoryOneEnable -> R.string.daily_group_memory_one
        config.dailyEnable && config.synthesis -> R.string.daily_group_synthesis
        config.dailyEnable -> R.string.daily_group_complete
        else -> R.string.daily_group_off
    }
)

@Composable
internal fun activitySummary(config: TaskConfig): String {
    if (!config.activityEnable) return tr(R.string.activity_off)
    return listOfNotNull(
        tr(R.string.activity_checkin).takeIf { config.activityDailyCheckin },
        tr(R.string.activity_garden).takeIf { config.activityGardenOfPlenty },
        tr(R.string.activity_realm).takeIf { config.activityRealmOfTheStrange },
        tr(R.string.activity_fissure).takeIf { config.activityPlanarFissure },
    ).ifEmpty { listOf(tr(R.string.activity_none)) }.joinToString(tr(R.string.list_separator))
}

@Composable
internal fun assetsSummary(config: TaskConfig): String {
    if (!config.assetManagerEnable) return tr(R.string.assets_off)
    return listOfNotNull(
        tr(R.string.assets_resin_short).takeIf { config.assetResinEnable },
        tr(R.string.assets_special_pass_short).takeIf { config.assetEmberSpecialPass },
        tr(R.string.assets_regular_pass_short).takeIf { config.assetEmberRegularPass },
        tr(R.string.assets_destiny_short).takeIf { config.assetEmberTracksOfDestiny },
    ).ifEmpty { listOf(tr(R.string.assets_none)) }.joinToString(tr(R.string.list_separator))
}
