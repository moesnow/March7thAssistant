package top.m7a.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxHeight
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import top.m7a.Catalog
import top.m7a.R
import top.m7a.RunMode
import top.m7a.TaskId
import top.m7a.TaskState
import top.m7a.idle
import top.m7a.plannedSteps
import java.time.LocalDate

/** 任务页的参数：页名，逐光捡金可以带上要先显示的玩法，例如 CHALLENGE.PURE_FICTION。 */
internal fun taskPageArg(page: TaskPage, mode: ChallengeMode? = null): String =
    if (mode == null) page.name else "${page.name}.${mode.name}"

/** 任务页：说明和状态、这一项的设置，以及底部的开始按钮。 */
@Composable
internal fun TaskPageScreen(
    arg: String?,
    state: TaskState,
    catalog: () -> Catalog,
    device: DeviceInfo,
    actions: AppActions,
    navigator: Navigator,
) {
    val parts = arg.orEmpty().split('.')
    val page = TaskPage.entries.firstOrNull { it.name == parts[0] } ?: TaskPage.ROUTINE
    val context = PageContext(state, catalog, device, actions, navigator)
    when (page) {
        TaskPage.ROUTINE -> RoutinePage(context)
        TaskPage.MAIN -> MainPage(context)
        TaskPage.DAILY -> DailyPage(context)
        TaskPage.POWER -> PowerPage(context)
        TaskPage.REDEEM -> RedeemPage(context)
        TaskPage.CURRENCY_WARS -> CurrencyWarsPage(context)
        TaskPage.DIVERGENT -> DivergentPage(context)
        TaskPage.CHALLENGE -> ChallengePage(context, ChallengeMode.entries.firstOrNull { it.name == parts.getOrNull(1) })
        TaskPage.UNKNOWABLE -> UnknowablePage(context)
        TaskPage.DREAMLAND -> DreamlandPage(context)
        TaskPage.REWARDS -> RewardsPage(context)
        TaskPage.ACTIVITY -> ActivityPage(context)
        TaskPage.ASSETS -> AssetsPage(context)
    }
}

/** 各任务页都要用到的状态和操作。 */
internal class PageContext(
    val state: TaskState,
    val catalog: () -> Catalog,
    val device: DeviceInfo,
    val actions: AppActions,
    val navigator: Navigator,
) {
    val config get() = state.config
    val enabled get() = !state.busy
    val web get() = state.config.runMode == RunMode.WEBVIEW_CLOUD
    val update get() = actions.updateConfig

    fun open(page: TaskPage, mode: ChallengeMode? = null) = navigator.openRoute(Route(SubPage.TASK, taskPageArg(page, mode)))
}

/** 二级页的骨架：顶栏、可滚动的内容，底部可以固定一排按钮。 */
@Composable
internal fun PageScaffold(
    title: String,
    context: PageContext,
    action: (@Composable () -> Unit)? = null,
    bottom: (@Composable () -> Unit)? = null,
    content: @Composable ColumnScope.() -> Unit,
) {
    Column(Modifier.fillMaxSize()) {
        SubPageBar(title, context.navigator.back, action = action)
        Column(
            Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(start = 16.dp, end = 16.dp, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            if (context.state.busy) {
                Notice(NoticeLevel.WARNING, tr(R.string.tasks_locked))
            }
            content()
        }
        if (bottom != null) {
            Box(Modifier.padding(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 12.dp)) { bottom() }
        }
    }
}

/** 页头：这一项做什么，下面可以跟一行状态。 */
@Composable
internal fun PageIntro(icon: ImageVector, text: String, status: PillStatus? = null, detail: String? = null) {
    PanelCard {
        Row(verticalAlignment = Alignment.Top) {
            IconBadge(icon)
            Spacer(Modifier.width(14.dp))
            Column(Modifier.weight(1f).padding(top = 2.dp)) {
                Text(text, style = MaterialTheme.typography.bodyMedium)
                if (status != null) {
                    Spacer(Modifier.height(8.dp))
                    StatusPill(status.text, status.tone)
                }
                if (detail != null) {
                    Spacer(Modifier.height(4.dp))
                    Text(detail, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
        }
    }
}

/** 每周刷新的项目：这周有没有完成、上次什么时候完成。 */
@Composable
internal fun WeeklyIntro(icon: ImageVector, text: String, last: Long?) {
    val done = !isDue(Cycle.WEEK, last)
    val record = if (last == null) tr(R.string.status_no_record) else tr(R.string.status_last_done, recordTime(last))
    PageIntro(
        icon, text,
        status = PillStatus(tr(if (done) R.string.status_done_week else R.string.status_not_done_week), if (done) Tone.SUCCESS else Tone.NEUTRAL),
        detail = tr(R.string.status_week_detail, record),
    )
}

/** 分组标题，右边可以带一句说明。 */
@Composable
internal fun SectionHeader(title: String, note: String? = null) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.Bottom) {
        SectionLabel(title, Modifier.weight(1f))
        if (note != null) {
            Text(
                note, Modifier.padding(start = 8.dp, end = 4.dp),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                textAlign = TextAlign.End,
            )
        }
    }
}

/** 顶栏右侧：设为首页任务；已经是首页任务时显示标记。 */
@Composable
internal fun HomePin(task: TaskId, context: PageContext) {
    val home = homeTaskFor(context.device.homeTask, context.config.runMode)
    if (home == task) {
        val scheme = MaterialTheme.colorScheme
        Row(
            Modifier.padding(end = 12.dp).clip(CircleShape).background(scheme.primaryContainer)
                .padding(start = 8.dp, end = 10.dp, top = 4.dp, bottom = 4.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Icon(M7Icons.Home, null, Modifier.size(16.dp), tint = scheme.onPrimaryContainer)
            Spacer(Modifier.width(4.dp))
            Text(tr(R.string.task_home_current), style = MaterialTheme.typography.labelLarge, color = scheme.onPrimaryContainer)
        }
    } else {
        TextButton({ context.actions.setHomeTask(task) }, Modifier.padding(end = 4.dp)) {
            Icon(M7Icons.Home, null, Modifier.size(18.dp))
            Spacer(Modifier.width(6.dp))
            Text(tr(R.string.task_set_home))
        }
    }
}

/** 底部按钮能开始的一个任务。primary 为假时用次要样式，比如「循环运行」。 */
internal class StartChoice(val task: TaskId, val label: String, val icon: ImageVector, val primary: Boolean = true)

/**
 * 任务页底部的开始按钮：选中这个任务并开始，然后回首页看进度；不改首页任务。
 * 还不能开始时（没授权、没登录、正在运行……）换成对应的去处，和首页大按钮一致。
 */
@Composable
internal fun StartBar(context: PageContext, choices: List<StartChoice>, idle: Boolean, note: String? = null, ready: Boolean = true) {
    val state = context.state
    val navigator = context.navigator
    val actions = context.actions
    val web = if (context.web) webSetup(state, context.device.webLoginRemembered) else null
    val block = startBlock(state, web, idle)
    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
        if (note != null && block == null) {
            Text(
                note, Modifier.fillMaxWidth(), style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant, textAlign = TextAlign.Center,
            )
        }
        when (block) {
            null, StartBlock.IDLE -> Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                for (choice in choices) {
                    BigActionButton(
                        choice.label,
                        {
                            actions.startTask(choice.task)
                            navigator.openTab(Tab.HOME)
                        },
                        Modifier.weight(1f),
                        icon = choice.icon,
                        style = if (choice.primary) ActionStyle.START else ActionStyle.PLAIN,
                        enabled = block == null && ready,
                        compact = choices.size > 1,
                    )
                }
            }
            StartBlock.BUSY -> BigActionButton(
                tr(R.string.task_view_running), { navigator.openTab(Tab.HOME) }, icon = M7Icons.Home, style = ActionStyle.PLAIN,
            )
            StartBlock.WEB_CHECKING -> BigActionButton(
                tr(R.string.home_web_checking_action), {}, icon = M7Icons.Web, enabled = false, loading = true,
            )
            StartBlock.WEB_UPDATE -> BigActionButton(tr(R.string.web_update), actions.openWebViewUpdate, icon = M7Icons.Download)
            StartBlock.WEB_SWITCH -> BigActionButton(
                tr(R.string.web_switch_mode), { navigator.open(SubPage.RUN_MODE) }, icon = M7Icons.Swap, style = ActionStyle.PLAIN,
            )
            StartBlock.WEB_LOGIN -> BigActionButton(
                tr(R.string.home_web_login_action), { navigator.open(SubPage.WEB_LOGIN) }, icon = M7Icons.Login,
            )
            StartBlock.PERMISSION_CHECKING -> BigActionButton(
                choices.first().label, {}, icon = M7Icons.Play, enabled = false, loading = true,
            )
            StartBlock.AUTHORIZE -> BigActionButton(
                tr(R.string.go_authorize), { navigator.open(SubPage.GUIDE) }, icon = M7Icons.Shield, style = ActionStyle.PLAIN,
            )
        }
    }
}

/**
 * 组合任务里的一项：点左边进入它的设置，右边的开关决定这一项要不要做。
 * 和电脑版任务页的「加入完整运行」是同一个开关。
 */
@Composable
internal fun PartRow(
    icon: ImageVector,
    title: String,
    summary: String?,
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit,
    enabled: Boolean,
    onOpen: () -> Unit,
    status: PillStatus? = null,
) {
    val scheme = MaterialTheme.colorScheme
    val open = tr(R.string.task_open_settings)
    Row(Modifier.fillMaxWidth().height(IntrinsicSize.Min), verticalAlignment = Alignment.CenterVertically) {
        Row(
            Modifier.weight(1f).fillMaxHeight().clickable(role = Role.Button, onClickLabel = open, onClick = onOpen)
                .heightIn(min = 64.dp).padding(start = 16.dp, end = 8.dp, top = 12.dp, bottom = 12.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            IconBadge(icon, if (checked) Tone.ACTIVE else Tone.NEUTRAL)
            Spacer(Modifier.width(14.dp))
            Column(Modifier.weight(1f)) {
                Text(title, style = MaterialTheme.typography.titleMedium)
                if (summary != null) {
                    Text(
                        summary, style = MaterialTheme.typography.bodySmall, color = scheme.onSurfaceVariant,
                        maxLines = 2, overflow = TextOverflow.Ellipsis,
                    )
                }
                if (status != null) {
                    Spacer(Modifier.height(6.dp))
                    StatusPill(status.text, status.tone)
                }
            }
            Spacer(Modifier.width(4.dp))
            Icon(M7Icons.ChevronRight, null, tint = scheme.outline)
        }
        Box(Modifier.padding(vertical = 16.dp).width(1.dp).fillMaxHeight().background(scheme.outlineVariant))
        Box(
            Modifier.fillMaxHeight()
                .toggleable(value = checked, enabled = enabled, role = Role.Switch, onValueChange = onCheckedChange)
                .semantics { contentDescription = title }
                .padding(horizontal = 16.dp),
            contentAlignment = Alignment.Center,
        ) {
            Switch(checked, null, enabled = enabled)
        }
    }
}

/** 日常和完整运行共用的「每天」几项。 */
@Composable
private fun DailyParts(context: PageContext) {
    val config = context.config
    val update = context.update
    val enabled = context.enabled
    val catalog = context.catalog()
    PanelCard(padding = PaddingValues(0.dp)) {
        PartRow(
            M7Icons.Bolt, tr(R.string.power), powerSummary(config, catalog), config.powerEnable,
            { update(config.copy(powerEnable = it)) }, enabled, { context.open(TaskPage.POWER) },
        )
        RowDivider()
        PartRow(
            M7Icons.Gift, tr(R.string.rewards), rewardsSummary(config, context.web), config.rewardEnable,
            { update(config.copy(rewardEnable = it)) }, enabled, { context.open(TaskPage.REWARDS) },
        )
        RowDivider()
        PartRow(
            M7Icons.Daily, tr(R.string.daily), dailySummary(config, context.web), config.dailyEnable,
            { update(config.copy(dailyEnable = it)) }, enabled, { context.open(TaskPage.DAILY) },
        )
        if (context.web) {
            RowDivider()
            PartRow(
                M7Icons.Sparkle, tr(R.string.step_activity), activitySummary(config), config.activityEnable,
                { update(config.copy(activityEnable = it)) }, enabled, { context.open(TaskPage.ACTIVITY) },
            )
        }
    }
}

/** 这一轮会按顺序做的步骤，不做的划掉。 */
@Composable
private fun StepChain(task: TaskId, context: PageContext) {
    val steps = plannedSteps(task, context.config, LocalDate.now().dayOfWeek.value)
    val brief = routineBrief(steps)
    Text(
        brief.text, Modifier.padding(horizontal = 4.dp).semantics { contentDescription = brief.spoken },
        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
}

@Composable
private fun RoutinePage(context: PageContext) {
    val steps = plannedSteps(TaskId.ROUTINE, context.config, LocalDate.now().dayOfWeek.value)
    PageScaffold(
        tr(R.string.routine), context,
        action = { HomePin(TaskId.ROUTINE, context) },
        bottom = {
            StartBar(context, listOf(StartChoice(TaskId.ROUTINE, tr(R.string.start_task, tr(R.string.routine)), M7Icons.Play)), steps.idle)
        },
    ) {
        PageIntro(M7Icons.Routine, tr(R.string.routine_intro))
        if (steps.idle) {
            Notice(NoticeLevel.WARNING, tr(R.string.task_page_idle))
        }
        SectionHeader(tr(R.string.task_parts), tr(R.string.task_parts_note))
        DailyParts(context)
        StepChain(TaskId.ROUTINE, context)
    }
}

@Composable
private fun MainPage(context: PageContext) {
    val config = context.config
    val update = context.update
    val enabled = context.enabled
    val state = context.state
    val today = LocalDate.now().dayOfWeek.value
    val steps = plannedSteps(TaskId.MAIN, config, today)
    PageScaffold(
        tr(R.string.task_main), context,
        action = { HomePin(TaskId.MAIN, context) },
        bottom = {
            StartBar(context, listOf(StartChoice(TaskId.MAIN, tr(R.string.start_task, tr(R.string.task_main)), M7Icons.Play)), steps.idle)
        },
    ) {
        PageIntro(M7Icons.FullRun, tr(R.string.main_intro))
        if (steps.idle) {
            Notice(NoticeLevel.WARNING, tr(R.string.task_page_idle))
        } else if (mainExtras(config, today).isEmpty()) {
            Notice(tr(R.string.main_same_notice))
        }
        SectionHeader(tr(R.string.main_section_daily), tr(R.string.main_section_daily_note))
        DailyParts(context)
        SectionHeader(tr(R.string.main_section_weekly), tr(R.string.main_section_weekly_note))
        PanelCard(padding = PaddingValues(0.dp)) {
            PartRow(
                M7Icons.Coins, tr(R.string.main_part_currency_wars), tr(R.string.main_part_points_summary), config.currencyWarsEnable,
                { update(config.copy(currencyWarsEnable = it)) }, enabled, { context.open(TaskPage.CURRENCY_WARS) },
                weekStatus(state, Stamp.CURRENCY_WARS),
            )
            RowDivider()
            PartRow(
                M7Icons.Planet, tr(R.string.main_part_divergent), tr(R.string.main_part_points_summary), config.weeklyDivergentEnable,
                { update(config.copy(weeklyDivergentEnable = it)) }, enabled, { context.open(TaskPage.DIVERGENT) },
                weekStatus(state, Stamp.DIVERGENT),
            )
            for (mode in ChallengeMode.entries) {
                RowDivider()
                val levels = config.challengeLevels(mode)
                PartRow(
                    M7Icons.Trophy, tr(mode.title), tr(R.string.challenge_levels_value, levels.first, levels.last),
                    config.challengeEnabled(mode), { update(config.withChallengeEnabled(mode, it)) }, enabled,
                    { context.open(TaskPage.CHALLENGE, mode) }, weekStatus(state, mode.stamp),
                )
            }
        }
        SectionHeader(tr(R.string.main_section_monthly), tr(R.string.main_section_monthly_note))
        PanelCard(padding = PaddingValues(0.dp)) {
            PartRow(
                M7Icons.Inventory, tr(R.string.task_assets), assetsSummary(config), config.assetManagerEnable,
                { update(config.copy(assetManagerEnable = it)) }, enabled, { context.open(TaskPage.ASSETS) },
                monthStatus(state),
            )
        }
        StepChain(TaskId.MAIN, context)
    }
}

/** 本周已完成时的胶囊。没完成不显示，免得一排都是提示。 */
@Composable
internal fun weekStatus(state: TaskState, key: String): PillStatus? =
    if (state.doneThis(Cycle.WEEK, key)) PillStatus(tr(R.string.status_done_week), Tone.SUCCESS) else null

/** 资产管理里打开的项目这个月都做过了。 */
@Composable
private fun monthStatus(state: TaskState): PillStatus? {
    val config = state.config
    val keys = listOfNotNull(
        Stamp.RESIN.takeIf { config.assetResinEnable },
        Stamp.EMBER_SPECIAL.takeIf { config.assetEmberSpecialPass },
        Stamp.EMBER_REGULAR.takeIf { config.assetEmberRegularPass },
        Stamp.EMBER_DESTINY.takeIf { config.assetEmberTracksOfDestiny },
    )
    val done = config.assetManagerEnable && keys.isNotEmpty() && keys.all { state.doneThis(Cycle.MONTH, it) }
    return if (done) PillStatus(tr(R.string.status_done_month), Tone.SUCCESS) else null
}

@Composable
private fun DailyPage(context: PageContext) {
    val state = context.state
    val steps = plannedSteps(TaskId.DAILY, context.config, LocalDate.now().dayOfWeek.value)
    val done = state.doneThis(Cycle.DAY, Stamp.DAILY)
    PageScaffold(
        tr(R.string.daily), context,
        action = { HomePin(TaskId.DAILY, context) },
        bottom = {
            StartBar(context, listOf(StartChoice(TaskId.DAILY, tr(R.string.start_task, tr(R.string.daily)), M7Icons.Play)), steps.idle)
        },
    ) {
        PageIntro(
            M7Icons.Daily, tr(R.string.daily_intro),
            status = PillStatus(tr(R.string.status_done_today), Tone.SUCCESS).takeIf { done },
        )
        if (steps.idle) {
            Notice(NoticeLevel.WARNING, tr(R.string.task_page_idle))
        }
        PanelCard(padding = PaddingValues(0.dp)) {
            DailyOptions(state, context.catalog(), context.enabled, context.actions, context.navigator)
        }
    }
}

@Composable
private fun PowerPage(context: PageContext) {
    PageScaffold(
        tr(R.string.power), context,
        action = { HomePin(TaskId.POWER, context) },
        bottom = {
            StartBar(context, listOf(StartChoice(TaskId.POWER, tr(R.string.start_task, tr(R.string.power)), M7Icons.Play)), idle = false)
        },
    ) {
        PageIntro(M7Icons.Bolt, powerBrief(context.config, context.catalog()))
        PowerOptions(context.state, context.catalog(), context.enabled, context.actions, context.navigator)
    }
}

@Composable
private fun RedeemPage(context: PageContext) {
    var fetching by remember { mutableStateOf(false) }
    val codes = context.config.redemptionCodes
    PageScaffold(
        tr(R.string.redemption), context,
        bottom = {
            StartBar(
                context, listOf(StartChoice(TaskId.REDEEM, tr(R.string.redeem_start), M7Icons.Play)), codes.isEmpty(),
                ready = !fetching,
            )
        },
    ) {
        PageIntro(M7Icons.Ticket, tr(R.string.redeem_intro))
        if (context.web) {
            Notice(tr(R.string.redeem_web_server))
        }
        RedeemPanel(context.state, context.enabled, context.actions, fetching) { fetching = it }
        Notice(
            tr(R.string.redeem_routine_note),
            actionLabel = tr(R.string.task_open_rewards),
            onAction = { context.open(TaskPage.REWARDS) },
        )
    }
}

@Composable
private fun RewardsPage(context: PageContext) {
    PageScaffold(tr(R.string.rewards), context) {
        PageIntro(M7Icons.Gift, tr(R.string.rewards_intro))
        PanelCard(padding = PaddingValues(0.dp)) {
            RewardOptions(context.config, context.enabled, context.actions)
        }
    }
}

@Composable
private fun ActivityPage(context: PageContext) {
    PageScaffold(tr(R.string.step_activity), context) {
        PageIntro(M7Icons.Sparkle, tr(R.string.activity_intro))
        PanelCard(padding = PaddingValues(0.dp)) {
            ActivityOptions(context.config, context.enabled, context.actions)
        }
    }
}

@Composable
private fun AssetsPage(context: PageContext) {
    PageScaffold(tr(R.string.task_assets), context) {
        PageIntro(M7Icons.Inventory, tr(R.string.assets_intro))
        PanelCard(padding = PaddingValues(0.dp)) {
            AssetOptions(context.state, context.enabled, context.actions)
        }
        Notice(
            tr(R.string.assets_relic_note),
            actionLabel = tr(R.string.task_open_power),
            onAction = { context.open(TaskPage.POWER) },
        )
    }
}
