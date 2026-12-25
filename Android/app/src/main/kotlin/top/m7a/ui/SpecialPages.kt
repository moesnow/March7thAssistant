package top.m7a.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.ReadOnlyComposable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import top.m7a.HandOff
import top.m7a.R
import top.m7a.SpecialTask
import top.m7a.TaskId
import top.m7a.TaskState
import top.m7a.pendingHandOff
import top.m7a.special
import top.m7a.specialFinished
import java.time.Instant

/** 一种停法的文字和图标：首页大标题、说明卡、任务页底部的按钮，以及「上次运行」那一行。 */
internal class HandOffText(
    val pill: Int, val title: Int, val detail: Int, val art: Int,
    val icon: ImageVector, val card: Int,
    val action: Int, val note: Int, val stopped: Int,
)

internal val HandOff.text: HandOffText
    get() = when (this) {
        HandOff.EPILOGUE_WALK -> HandOffText(
            R.string.handoff_walk_pill, R.string.handoff_walk_title, R.string.handoff_walk_detail, R.drawable.chibi_wave,
            M7Icons.Walk, R.string.handoff_walk_card,
            R.string.handoff_walk_action, R.string.handoff_walk_note, R.string.handoff_walk_stopped,
        )
        HandOff.TOMB_LOCKED -> HandOffText(
            R.string.handoff_tomb_pill, R.string.handoff_tomb_title, R.string.handoff_tomb_detail, R.drawable.chibi_lost,
            M7Icons.Lock, R.string.handoff_tomb_card,
            R.string.handoff_tomb_action, R.string.handoff_tomb_note, R.string.handoff_tomb_stopped,
        )
        HandOff.STORY_REQUIRED -> HandOffText(
            R.string.handoff_story_pill, R.string.handoff_story_title, R.string.handoff_story_detail, R.drawable.chibi_lost,
            M7Icons.Flag, R.string.handoff_story_card,
            R.string.handoff_story_action, R.string.handoff_story_note, R.string.handoff_story_stopped,
        )
        HandOff.TIME_LIMIT -> HandOffText(
            R.string.handoff_time_pill, R.string.handoff_time_title, R.string.handoff_time_detail, R.drawable.chibi_full,
            M7Icons.Hourglass, R.string.handoff_time_card,
            R.string.handoff_time_action, R.string.handoff_time_note, R.string.handoff_time_stopped,
        )
    }

/** 把整句里的 part 换个样式，其余不变。 */
private fun String.styled(part: String, style: SpanStyle): AnnotatedString = buildAnnotatedString {
    append(this@styled)
    val start = this@styled.indexOf(part)
    if (start >= 0) addStyle(style, start, start + part.length)
}

/** 句子里最要紧的几个字加粗，text 里用 %1$s 给 key 留位置。 */
@Composable
@ReadOnlyComposable
internal fun strongText(text: Int, key: Int): AnnotatedString {
    val part = tr(key)
    return tr(text, part).styled(part, SpanStyle(fontWeight = FontWeight.SemiBold))
}

@Composable
@ReadOnlyComposable
private fun daysLeftText(special: SpecialTask, now: Instant): String {
    val days = special.daysLeft(now) ?: 0
    return if (days > 0) tr(R.string.special_days_left, days) else tr(R.string.special_last_day)
}

/** 这个专项任务正在跑。 */
private fun TaskState.running(special: SpecialTask): Boolean = runActive && task == special.task

/** 上次跑得怎么样，没跑过时为空。 */
@Composable
private fun lastStatus(special: SpecialTask, state: TaskState): PillStatus? {
    val record = state.special(special.task)
    val handOff = record.handOff
    return when {
        state.running(special) -> PillStatus(tr(R.string.special_status_running), Tone.ACTIVE)
        record.ranAt == null -> null
        handOff != null -> PillStatus(tr(handOff.text.pill), RunNotice.HANDOFF.level.tone)
        record.result == "success" -> PillStatus(tr(R.string.special_status_done), RunNotice.COMPLETED.level.tone)
        record.result == "stopped" -> PillStatus(tr(R.string.special_status_stopped), RunNotice.STOPPED.level.tone)
        else -> PillStatus(tr(R.string.special_status_failed), RunNotice.FAILED.level.tone)
    }
}

/** 上次什么时候跑的、跑到哪了，例如「12月23日 21:40 · 通关 1 次」。 */
@Composable
private fun lastRunText(special: SpecialTask, state: TaskState): String {
    val record = state.special(special.task)
    // 限时活动是和这份记录一起加的；常驻玩法可能在有记录之前就跑过。
    val ranAt = record.ranAt ?: return tr(if (special.ends != null) R.string.special_never_ran else R.string.special_no_record)
    if (state.running(special)) return recordTime(ranAt)
    val handOff = record.handOff
    val outcome = when {
        handOff != null -> tr(handOff.text.stopped)
        record.result == "success" -> record.summary ?: tr(R.string.step_done)
        record.result == "stopped" -> tr(R.string.phase_stopped)
        else -> tr(R.string.special_unfinished)
    }
    return tr(R.string.brief_pair, recordTime(ranAt), outcome)
}

private fun Navigator.openSpecial(task: TaskId) = openRoute(Route(SubPage.TASK, taskPageArg(task.page)))

/** 任务页「专项任务」里的内容：还能跑的在上面，标为已领完和过了结束时间的收在最下面。 */
@Composable
internal fun SpecialTaskList(state: TaskState, actions: AppActions, navigator: Navigator) {
    val now = Instant.now()
    val (finished, active) = SpecialTask.entries.partition { state.specialFinished(it, now) }
    SectionLabel(tr(R.string.special_active))
    if (active.isEmpty()) BodyText(tr(R.string.special_none), Modifier.padding(horizontal = 4.dp))
    for (special in active) SpecialCard(special, state, now) { navigator.openSpecial(special.task) }
    Notice(tr(R.string.special_notice))
    if (finished.isNotEmpty()) FinishedGroup(finished, state, now, actions, navigator)
}

/** 一项专项任务：名称和要做什么，下面一行是剩余天数或上次运行。 */
@Composable
private fun SpecialCard(special: SpecialTask, state: TaskState, now: Instant, onClick: () -> Unit) {
    val scheme = MaterialTheme.colorScheme
    val small = MaterialTheme.typography.bodySmall
    val status = lastStatus(special, state)
    val ends = special.ends
    PanelCard(onClick = onClick, padding = PaddingValues(0.dp)) {
        Row(
            Modifier.fillMaxWidth().padding(start = 16.dp, end = 12.dp, top = 12.dp, bottom = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            IconBadge(special.task.icon)
            Spacer(Modifier.width(14.dp))
            Column(Modifier.weight(1f)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        tr(special.task.title), Modifier.weight(1f, fill = false), style = MaterialTheme.typography.titleMedium,
                        maxLines = 1, overflow = TextOverflow.Ellipsis,
                    )
                    if (ends != null) {
                        Spacer(Modifier.width(6.dp))
                        Tag(tr(R.string.special_limited), primary = true)
                    }
                }
                Text(specialBrief(special, state), style = small, color = scheme.onSurfaceVariant)
            }
            Spacer(Modifier.width(4.dp))
            Icon(M7Icons.ChevronRight, null, tint = scheme.outline)
        }
        RowDivider()
        // 窄屏或大字号下一行放不下时，状态整个换到下一行，不把日期拆开。
        FlowRow(
            Modifier.fillMaxWidth().heightIn(min = 44.dp).padding(horizontal = 16.dp, vertical = 8.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalArrangement = Arrangement.spacedBy(6.dp, Alignment.CenterVertically),
        ) {
            val centered = Modifier.align(Alignment.CenterVertically)
            if (ends != null) {
                val days = daysLeftText(special, now)
                Row(centered, verticalAlignment = Alignment.CenterVertically) {
                    Icon(M7Icons.Hourglass, null, Modifier.size(16.dp), tint = scheme.primary)
                    Spacer(Modifier.width(6.dp))
                    Text(
                        tr(R.string.special_deadline, days, deadlineTime(ends))
                            .styled(days, SpanStyle(color = scheme.onSurface, fontWeight = FontWeight.SemiBold)),
                        style = small, color = scheme.onSurfaceVariant,
                    )
                }
            }
            if (ends == null || status == null) {
                Text(lastRunText(special, state), centered, style = small, color = scheme.onSurfaceVariant)
            }
            if (status != null) StatusPill(status.text, status.tone, centered)
        }
    }
}

/** 列表里的一句话：按现在的设置会做什么。 */
@Composable
private fun specialBrief(special: SpecialTask, state: TaskState): String = when (special) {
    SpecialTask.DREAMLAND -> tr(R.string.dreamland_brief)
    SpecialTask.UNKNOWABLE -> unknowableBrief(state.config)
}

@Composable
private fun FinishedGroup(
    finished: List<SpecialTask>, state: TaskState, now: Instant, actions: AppActions, navigator: Navigator,
) {
    val scheme = MaterialTheme.colorScheme
    // 默认展开，刚标完就能看到收到了哪里。
    var expanded by rememberSaveable { mutableStateOf(true) }
    val action = tr(if (expanded) R.string.task_collapse else R.string.task_expand)
    Row(
        Modifier.fillMaxWidth().clip(MaterialTheme.shapes.small)
            .clickable(onClickLabel = action, role = Role.Button) { expanded = !expanded }
            .heightIn(min = 48.dp).padding(start = 4.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            tr(R.string.special_finished), Modifier.weight(1f),
            style = MaterialTheme.typography.titleSmall, color = scheme.primary,
        )
        Text(
            tr(R.string.special_finished_count, finished.size),
            style = MaterialTheme.typography.bodySmall, color = scheme.onSurfaceVariant,
        )
        Icon(M7Icons.ExpandMore, null, Modifier.rotate(if (expanded) 180f else 0f), tint = scheme.outline)
    }
    if (!expanded) return
    PanelCard(padding = PaddingValues(0.dp)) {
        finished.forEachIndexed { index, special ->
            if (index > 0) RowDivider()
            val doneAt = state.special(special.task).doneAt
            val ends = special.ends
            SettingRow(
                tr(special.task.title), icon = special.task.icon, iconTone = Tone.NEUTRAL,
                summary = when {
                    doneAt != null -> tr(R.string.special_marked_at, recordDay(doneAt))
                    ends != null -> tr(R.string.special_ended_at, deadlineTime(ends))
                    else -> null
                },
                onClick = { navigator.openSpecial(special.task) },
                // 活动结束后恢复也还在这一组里，不放按钮。
                trailing = if (doneAt == null || special.ended(now)) null else {
                    { TextButton({ actions.setSpecialDone(special.task, false) }) { Text(tr(R.string.special_restore)) } }
                },
            )
        }
    }
}

/** 专项任务页的页头：做什么、还剩几天、上次运行，以及「标为已领完」。 */
@Composable
internal fun SpecialIntro(special: SpecialTask, text: String, context: PageContext) {
    val state = context.state
    val now = Instant.now()
    val doneAt = state.special(special.task).doneAt
    val limited = special.ends != null && !state.specialFinished(special, now)
    val status = when {
        doneAt != null -> PillStatus(tr(R.string.special_status_claimed), Tone.SUCCESS)
        special.ended(now) -> PillStatus(tr(R.string.special_status_ended), Tone.NEUTRAL)
        // 停下来等用户处理时，页面最上面已经有说明卡。
        state.pendingHandOff(special, now) != null -> null
        else -> lastStatus(special, state)
    }
    PanelCard(padding = PaddingValues(0.dp)) {
        Row(Modifier.padding(start = 16.dp, end = 16.dp, top = 16.dp, bottom = 12.dp), verticalAlignment = Alignment.Top) {
            IconBadge(special.task.icon)
            Spacer(Modifier.width(14.dp))
            Column(Modifier.weight(1f).padding(top = 2.dp)) {
                Text(text, style = MaterialTheme.typography.bodyMedium)
                if (limited || status != null) {
                    FlowRow(
                        Modifier.padding(top = 8.dp),
                        horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp),
                    ) {
                        if (limited) {
                            StatusPill(
                                tr(R.string.brief_pair, tr(R.string.special_limited), daysLeftText(special, now)), Tone.ACTIVE,
                                indicator = M7Icons.Hourglass,
                            )
                        }
                        if (status != null) StatusPill(status.text, status.tone)
                    }
                }
            }
        }
        RowDivider()
        Row(Modifier.fillMaxWidth().padding(start = 16.dp, end = 4.dp, top = 2.dp, bottom = 2.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(
                if (doneAt != null) tr(R.string.special_marked_at, recordDay(doneAt)) else lastRunText(special, state),
                Modifier.weight(1f), style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            TextButton({ context.actions.setSpecialDone(special.task, doneAt == null) }) {
                Text(tr(if (doneAt == null) R.string.special_mark_done else R.string.special_restore))
            }
        }
    }
}

/** 「运行前须知」的标题，有网页文档时右边放「完整说明」。 */
@Composable
internal fun NotesHeader(onManual: (() -> Unit)? = null) {
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.Bottom) {
        SectionLabel(tr(R.string.special_notes), Modifier.weight(1f))
        if (onManual != null) {
            val color: Color = MaterialTheme.colorScheme.primary
            Row(
                Modifier.clip(CircleShape).clickable(role = Role.Button, onClick = onManual)
                    .padding(start = 12.dp, end = 4.dp, top = 6.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Text(tr(R.string.special_manual), style = MaterialTheme.typography.labelLarge, color = color)
                Icon(M7Icons.ChevronRight, null, Modifier.size(18.dp), tint = color)
            }
        }
    }
}

/** 须知里的一条。 */
@Composable
internal fun NoteRow(icon: ImageVector, text: AnnotatedString, tone: Tone = Tone.NEUTRAL) = TipRow(icon, text, tone = tone, boxed = false)

/** 停在要用户自己处理的地方时，写清接下来做什么。任务页的按钮在底部，首页的放在卡片里。 */
@Composable
internal fun HandOffCard(handOff: HandOff, buttons: (@Composable () -> Unit)? = null) {
    val text = handOff.text
    val body = MaterialTheme.typography.bodyMedium
    PanelCard(padding = PaddingValues(start = 16.dp, end = 16.dp, top = 16.dp, bottom = if (buttons == null) 16.dp else 10.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(text.icon, null, Modifier.size(22.dp), tint = RunNotice.HANDOFF.level.tone.colors().accent)
            Spacer(Modifier.width(8.dp))
            Text(tr(text.card), Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
        }
        Spacer(Modifier.height(10.dp))
        when (handOff) {
            HandOff.EPILOGUE_WALK -> {
                StepItem(1, tr(R.string.handoff_walk_step_client), StepState.CURRENT, titleStyle = body)
                StepItem(2, tr(R.string.handoff_walk_step_walk), StepState.CURRENT, titleStyle = body)
                val back = if (buttons == null) R.string.handoff_walk_step_back_below else R.string.handoff_walk_step_back
                StepItem(3, tr(back), StepState.CURRENT, last = true, titleStyle = body)
            }
            HandOff.TOMB_LOCKED -> {
                Text(tr(R.string.handoff_tomb_levels), style = body, fontWeight = FontWeight.SemiBold)
                Text(tr(R.string.handoff_tomb_body), Modifier.padding(top = 6.dp), style = body)
            }
            HandOff.STORY_REQUIRED -> Text(tr(R.string.handoff_story_body), style = body)
            HandOff.TIME_LIMIT -> Text(tr(R.string.handoff_time_body), style = body)
        }
        if (buttons != null) {
            FlowRow(
                Modifier.fillMaxWidth().padding(top = 10.dp),
                horizontalArrangement = Arrangement.spacedBy(4.dp, Alignment.End),
            ) { buttons() }
        }
    }
}

/** 首页的说明卡，处理完可以直接接着跑。还要登录或更新 WebView 时先不能开始。 */
@Composable
internal fun HomeHandOffCard(handOff: HandOff, ready: Boolean, actions: AppActions, navigator: Navigator) {
    HandOffCard(handOff) {
        if (handOff == HandOff.TIME_LIMIT) {
            TextButton({ navigator.openSpecial(handOff.task) }) { Text(tr(R.string.handoff_time_change)) }
        } else {
            TextButton({ navigator.openTab(Tab.LOGS) }) { Text(tr(R.string.view_logs)) }
        }
        Button({ actions.startTask(handOff.task) }, enabled = ready, contentPadding = ButtonDefaults.ButtonWithIconContentPadding) {
            Icon(M7Icons.Play, null, Modifier.size(18.dp))
            Spacer(Modifier.width(6.dp))
            Text(tr(handOff.text.action))
        }
    }
}

/** 首页的限时活动：还剩几天、跑到哪一步，点开直接进活动页。 */
@Composable
internal fun HomeEventCard(special: SpecialTask, state: TaskState, navigator: Navigator) {
    val record = state.special(special.task)
    val progress = record.handOff?.text?.pill
        ?: if (record.ranAt == null) R.string.special_home_new else R.string.special_home_unfinished
    PanelCard(padding = PaddingValues(0.dp)) {
        SettingRow(
            tr(special.task.title), icon = special.task.icon,
            titleBadge = { Tag(tr(R.string.special_limited), primary = true) },
            summary = tr(R.string.brief_pair, daysLeftText(special, Instant.now()), tr(progress)),
            onClick = { navigator.openSpecial(special.task) },
        )
    }
}

/** 二相乐园游梦记（活动「嗯呢」乐园交响！）。没有要设置的，页面上只写清运行前要知道的事。 */
@Composable
internal fun DreamlandPage(context: PageContext) {
    val special = SpecialTask.DREAMLAND
    val now = Instant.now()
    val handOff = context.state.pendingHandOff(special, now)
    val name = tr(special.task.title)
    PageScaffold(
        name, context,
        bottom = {
            val deadline = special.ends?.let { deadlineTime(it) }.orEmpty()
            StartBar(
                context,
                listOf(StartChoice(special.task, if (handOff == null) tr(R.string.start_task, name) else tr(handOff.text.action), M7Icons.Play)),
                idle = false,
                note = when {
                    handOff != null -> tr(handOff.text.note)
                    special.ended(now) -> tr(R.string.dreamland_note_ended, deadline)
                    else -> tr(R.string.dreamland_note, deadline)
                },
            )
        },
    ) {
        if (handOff != null) HandOffCard(handOff)
        SpecialIntro(special, tr(R.string.dreamland_intro), context)
        NotesHeader()
        PanelCard(padding = PaddingValues(horizontal = 16.dp, vertical = 8.dp)) {
            NoteRow(M7Icons.Lock, strongText(R.string.dreamland_note_unlock, R.string.dreamland_note_unlock_key))
            NoteRow(M7Icons.Walk, strongText(R.string.dreamland_note_walk, R.string.dreamland_note_walk_key), Tone.WARNING)
            NoteRow(M7Icons.Refresh, AnnotatedString(tr(R.string.dreamland_note_resume)))
            NoteRow(M7Icons.Hourglass, AnnotatedString(tr(R.string.dreamland_note_time)))
            NoteRow(M7Icons.Phone, AnnotatedString(tr(R.string.special_note_performance)), Tone.WARNING)
        }
        PanelCard(padding = PaddingValues(0.dp)) {
            SettingRow(
                tr(R.string.dreamland_skip_title), icon = M7Icons.FastForward, iconTone = Tone.NEUTRAL,
                summary = tr(R.string.dreamland_skip_summary),
            )
        }
    }
}
