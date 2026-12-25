package top.m7a.ui

import androidx.compose.foundation.ScrollState
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import top.m7a.Catalog
import top.m7a.R
import top.m7a.RunMode
import top.m7a.TaskId
import top.m7a.TaskState
import top.m7a.hasNewEvent
import top.m7a.plannedSteps
import java.time.LocalDate

private enum class TasksSection { REGULAR, SPECIAL }

/**
 * 任务页，点一项进入它的任务页看设置、单独开始。网页版分成「常规任务」和「专项任务」两页，
 * 限时活动和领完奖励就不用再跑的玩法放在后一页，免得压在长列表最底下。
 */
@Composable
internal fun TasksScreen(
    state: TaskState, catalog: () -> Catalog, device: DeviceInfo, actions: AppActions, navigator: Navigator,
) {
    val web = state.config.runMode == RunMode.WEBVIEW_CLOUD
    var picked by rememberSaveable { mutableStateOf(TasksSection.REGULAR) }
    val section = if (web) picked else TasksSection.REGULAR
    // 换到另一页时从头看起，从二级页回来时还停在原处。
    val scroll = rememberSaveable(section, saver = ScrollState.Saver) { ScrollState(0) }
    Column(
        Modifier.fillMaxSize().verticalScroll(scroll).padding(horizontal = 16.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        ScreenTitle(
            tr(R.string.tasks_title), Modifier.fillMaxWidth().evernightBackground(),
            subtitle = tr(if (section == TasksSection.SPECIAL) R.string.special_subtitle else R.string.tasks_subtitle),
        )
        if (web) {
            val new = tr(R.string.tasks_special_new)
            Segmented(
                listOf(TasksSection.REGULAR to tr(R.string.tasks_regular), TasksSection.SPECIAL to tr(R.string.tasks_special)),
                section, { picked = it },
                marked = if (state.hasNewEvent()) mapOf(TasksSection.SPECIAL to new) else emptyMap(),
            )
        }
        if (state.busy) {
            Notice(NoticeLevel.WARNING, tr(R.string.tasks_locked))
        }
        when (section) {
            TasksSection.REGULAR -> RegularTaskList(state, catalog, device, navigator)
            TasksSection.SPECIAL -> SpecialTaskList(state, actions, navigator)
        }
    }
}

/** 按节奏分组的常规任务。首页大按钮跑的是首页任务，在这里标「首页」，点进任务页不会改它。 */
@Composable
private fun RegularTaskList(state: TaskState, catalog: () -> Catalog, device: DeviceInfo, navigator: Navigator) {
    val mode = state.config.runMode
    val home = homeTaskFor(device.homeTask, mode)
    val groups = TaskGroup.entries.mapNotNull { group ->
        group.pages.filter { it.availableIn(mode) }.takeIf { it.isNotEmpty() }?.let { group to it }
    }
    for ((group, pages) in groups) {
        // 只有一组时（授权方式只有常用的四项）不写组名。
        if (groups.size > 1) {
            SectionHeader(tr(group.title), group.note?.let { tr(it) })
        }
        PanelCard(padding = PaddingValues(0.dp)) {
            pages.forEachIndexed { index, page ->
                if (index > 0) RowDivider()
                TaskRow(page, state, catalog, home) {
                    navigator.openRoute(Route(SubPage.TASK, taskPageArg(page)))
                }
            }
        }
    }
    if (mode == RunMode.ADB) {
        Notice(tr(R.string.tasks_more_in_web))
    }
}

/** 一行任务：图标、名称和标签、按现在的设置会做什么，行尾是这个周期的完成情况。 */
@Composable
private fun TaskRow(page: TaskPage, state: TaskState, catalog: () -> Catalog, home: TaskId, onClick: () -> Unit) {
    val scheme = MaterialTheme.colorScheme
    val status = pageStatus(page, state)
    Row(
        Modifier
            .fillMaxWidth()
            .clickable(role = Role.Button, onClick = onClick)
            .heightIn(min = 72.dp)
            .padding(start = 16.dp, end = 12.dp, top = 12.dp, bottom = 12.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        IconBadge(page.icon)
        Spacer(Modifier.width(14.dp))
        Column(Modifier.weight(1f)) {
            Row(verticalAlignment = Alignment.CenterVertically) {
                Text(
                    tr(page.title), Modifier.weight(1f, fill = false), style = MaterialTheme.typography.titleMedium,
                    maxLines = 1, overflow = TextOverflow.Ellipsis,
                )
                if (page == TaskPage.ROUTINE) {
                    Spacer(Modifier.width(6.dp))
                    Tag(tr(R.string.task_recommended), primary = true)
                }
                if (home in page.tasks) {
                    Spacer(Modifier.width(6.dp))
                    Tag(tr(R.string.task_home_tag), primary = false)
                }
            }
            Text(
                pageBrief(page, state, catalog), style = MaterialTheme.typography.bodySmall, color = scheme.onSurfaceVariant,
                maxLines = 2, overflow = TextOverflow.Ellipsis,
            )
        }
        if (status != null) {
            Spacer(Modifier.width(8.dp))
            StatusPill(status.text, status.tone)
        }
        Spacer(Modifier.width(4.dp))
        Icon(M7Icons.ChevronRight, null, tint = scheme.outline)
    }
}

/** 名称后面的小标签：「推荐」「限时」用主色，「首页」用中性色。 */
@Composable
internal fun Tag(text: String, primary: Boolean) {
    val scheme = MaterialTheme.colorScheme
    Text(
        text,
        Modifier.clip(CircleShape)
            .background(if (primary) scheme.primaryContainer else scheme.surfaceContainerHighest)
            .padding(horizontal = 8.dp, vertical = 2.dp),
        style = MaterialTheme.typography.labelSmall,
        color = if (primary) scheme.onPrimaryContainer else scheme.onSurfaceVariant,
        maxLines = 1,
    )
}

/** 列表里的一句话：按现在的设置这一项会做什么。 */
@Composable
private fun pageBrief(page: TaskPage, state: TaskState, catalog: () -> Catalog): String {
    val config = state.config
    val today = LocalDate.now().dayOfWeek.value
    return when (page) {
        TaskPage.ROUTINE -> stepsBrief(plannedSteps(TaskId.ROUTINE, config, today))
        TaskPage.MAIN -> mainBrief(config, today)
        TaskPage.DAILY -> tr(dailyBrief(config))
        TaskPage.POWER -> powerBrief(config, catalog())
        TaskPage.REDEEM -> if (config.redemptionCodes.isEmpty()) {
            tr(R.string.task_redeem_empty)
        } else {
            tr(R.string.task_redeem_codes, config.redemptionCodes.size)
        }
        TaskPage.CURRENCY_WARS -> tr(R.string.brief_pair, tr(config.currencyWarsType.title), tr(config.currencyWarsDifficulty.title))
        TaskPage.DIVERGENT -> tr(R.string.brief_pair, tr(config.weeklyDivergentType.title), tr(R.string.divergent_level_value, config.weeklyDivergentLevel))
        TaskPage.CHALLENGE -> ChallengeMode.entries.map { tr(it.title) }.joinToString(tr(R.string.list_separator))
        TaskPage.UNKNOWABLE -> unknowableBrief(config)
        TaskPage.DREAMLAND -> tr(R.string.dreamland_brief)
        TaskPage.REWARDS -> rewardsSummary(config, config.runMode == RunMode.WEBVIEW_CLOUD)
        TaskPage.ACTIVITY -> activitySummary(config)
        TaskPage.ASSETS -> assetsSummary(config)
    }
}

/** 行尾的状态：只写已经做完的和待处理的，没做的不提示，免得一排都是提示。 */
@Composable
private fun pageStatus(page: TaskPage, state: TaskState): PillStatus? = when (page) {
    TaskPage.DAILY -> PillStatus(tr(R.string.status_done_today), Tone.SUCCESS).takeIf { state.doneThis(Cycle.DAY, Stamp.DAILY) }
    TaskPage.REDEEM -> state.config.redemptionCodes.size.takeIf { it > 0 }?.let { PillStatus(tr(R.string.status_codes_waiting, it), Tone.ACTIVE) }
    TaskPage.CURRENCY_WARS -> weekStatus(state, Stamp.CURRENCY_WARS)
    TaskPage.DIVERGENT -> weekStatus(state, Stamp.DIVERGENT)
    TaskPage.CHALLENGE -> {
        val done = ChallengeMode.entries.count { state.doneThis(Cycle.WEEK, it.stamp) }
        when (done) {
            0 -> null
            ChallengeMode.entries.size -> PillStatus(tr(R.string.status_done_week), Tone.SUCCESS)
            else -> PillStatus(tr(R.string.status_done_week_some, done, ChallengeMode.entries.size), Tone.SUCCESS)
        }
    }
    else -> null
}
