package top.m7a.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.selection.selectable
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import top.m7a.CatalogItem
import top.m7a.CurrencyWarsDifficulty
import top.m7a.CurrencyWarsInvestment
import top.m7a.CurrencyWarsStrategy
import top.m7a.CurrencyWarsType
import top.m7a.CurrencyWarsUnfinished
import top.m7a.DivergentType
import top.m7a.R
import top.m7a.SpecialTask
import top.m7a.TaskConfig
import top.m7a.TaskId
import top.m7a.UnknowableMode
import top.m7a.UnknowableTendency
import top.m7a.pendingHandOff

/** 选枚举值的单选框，选项不多，不带搜索。 */
@Composable
private fun <T : Enum<T>> EnumDialog(
    title: String,
    values: List<T>,
    selected: T,
    label: @Composable (T) -> String,
    onSelect: (T) -> Unit,
    onDismiss: () -> Unit,
    detail: @Composable (T) -> String? = { null },
) {
    val choices = values.map { CatalogItem(it.name, label(it), detail(it)) }
    ChoiceDialog(
        title, choices, selected.name,
        onSelect = { name -> values.firstOrNull { it.name == name }?.let(onSelect) },
        onDismiss = onDismiss,
        searchable = false,
    )
}

/** 「0 表示不限时」的分钟数。 */
@Composable
private fun minutesText(minutes: Int): String = if (minutes == 0) tr(R.string.time_limit_none) else tr(R.string.minutes_value, minutes)

/** 快捷配置用的选择块：和当前设置一致的那个高亮，点一下套用。 */
@Composable
private fun ChoiceChip(label: String, selected: Boolean, enabled: Boolean, modifier: Modifier = Modifier, onClick: () -> Unit) {
    val scheme = MaterialTheme.colorScheme
    val shape = MaterialTheme.shapes.small
    Box(
        modifier
            .alpha(if (enabled) 1f else 0.5f)
            .clip(shape)
            .background(if (selected) scheme.primaryContainer else Color.Transparent)
            .border(1.dp, if (selected) scheme.primary else scheme.outline, shape)
            .selectable(selected = selected, enabled = enabled, role = Role.RadioButton, onClick = onClick)
            .heightIn(min = 44.dp)
            .padding(horizontal = 6.dp, vertical = 8.dp),
        contentAlignment = Alignment.Center,
    ) {
        Text(
            label, style = MaterialTheme.typography.labelLarge, textAlign = TextAlign.Center, maxLines = 1,
            color = if (selected) scheme.onPrimaryContainer else scheme.onSurfaceVariant,
        )
    }
}

private enum class CwPicker { TYPE, DIFFICULTY, STRATEGY, INVESTMENT, UNFINISHED }

/** 货币战争：本周积分、加入完整运行、快捷配置、博弈策略，底部是运行一次和循环运行。 */
@Composable
internal fun CurrencyWarsPage(context: PageContext) {
    val config = context.config
    val update = context.update
    val enabled = context.enabled
    var picker by rememberSaveable { mutableStateOf<CwPicker?>(null) }
    var showStrategyGuidance by rememberSaveable { mutableStateOf(false) }
    var showPresetPicker by rememberSaveable { mutableStateOf(false) }
    var dismissedGuidance by rememberSaveable { mutableStateOf(false) }
    var advanced by rememberSaveable { mutableStateOf(false) }
    PageScaffold(
        tr(R.string.task_currency_wars), context,
        bottom = {
            StartBar(
                context,
                listOf(
                    StartChoice(TaskId.CURRENCY_WARS_LOOP, tr(R.string.run_loop), M7Icons.Repeat, primary = false),
                    StartChoice(TaskId.CURRENCY_WARS, tr(R.string.run_once), M7Icons.Play),
                ),
                idle = false, note = tr(R.string.cw_loop_note),
            )
        },
    ) {
        WeeklyIntro(M7Icons.Coins, tr(R.string.cw_intro), context.state.stamp(Stamp.CURRENCY_WARS))
        if (config.needsCurrencyWarsStrategyGuidance()) {
            Notice(
                NoticeLevel.WARNING,
                tr(R.string.cw_high_difficulty_default_notice),
                actionLabel = if (enabled) tr(R.string.cw_view_presets) else null,
                onAction = if (enabled) ({ showPresetPicker = true }) else null,
            )
        }
        PanelCard(padding = PaddingValues(0.dp)) {
            SwitchRow(
                tr(R.string.include_main), config.currencyWarsEnable, { update(config.copy(currencyWarsEnable = it)) },
                summary = tr(R.string.cw_include_summary), enabled = enabled,
            )
        }
        SectionHeader(tr(R.string.cw_presets), tr(R.string.cw_presets_note))
        PanelCard {
            val matched = CurrencyWarsPreset.entries.firstOrNull { it.matches(config) }
            Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                for (preset in CurrencyWarsPreset.entries) {
                    ChoiceChip(tr(preset.title), preset == matched, enabled, Modifier.weight(1f)) {
                        dismissedGuidance = false
                        update(preset.applyTo(config))
                    }
                }
            }
            Spacer(Modifier.height(8.dp))
            Text(
                matched?.let { tr(it.detail) } ?: tr(R.string.cw_preset_custom),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        SectionHeader(tr(R.string.cw_section_strategy))
        PanelCard(padding = PaddingValues(0.dp)) {
            SettingRow(
                tr(R.string.cw_type), value = tr(config.currencyWarsType.title),
                enabled = enabled, onClick = { picker = CwPicker.TYPE },
            )
            RowDivider()
            SettingRow(
                tr(R.string.cw_difficulty), value = tr(config.currencyWarsDifficulty.title),
                enabled = enabled, onClick = { picker = CwPicker.DIFFICULTY },
            )
            RowDivider()
            SettingRow(
                tr(R.string.cw_strategy), value = tr(config.currencyWarsStrategy.title),
                summary = tr(config.currencyWarsStrategy.detail),
                enabled = enabled, onClick = { picker = CwPicker.STRATEGY },
            )
            RowDivider()
            SwitchRow(
                tr(R.string.cw_inmatch_guide), config.currencyWarsInmatchGuide,
                {
                    if (it) dismissedGuidance = false
                    update(config.copy(currencyWarsInmatchGuide = it))
                },
                summary = tr(R.string.cw_inmatch_guide_summary), enabled = enabled,
            )
            RowDivider()
            SettingRow(
                tr(R.string.cw_investment), value = tr(config.currencyWarsInvestment.title), summary = tr(R.string.cw_investment_summary),
                enabled = enabled, onClick = { picker = CwPicker.INVESTMENT },
            )
            RowDivider()
            SettingRow(
                tr(R.string.cw_unfinished), value = tr(config.currencyWarsUnfinished.title), summary = tr(R.string.cw_unfinished_summary),
                enabled = enabled, onClick = { picker = CwPicker.UNFINISHED },
            )
            RowDivider()
            SwitchRow(
                tr(R.string.cw_bonus), config.currencyWarsBonusEnable, { update(config.copy(currencyWarsBonusEnable = it)) },
                summary = tr(R.string.cw_bonus_summary), enabled = enabled,
            )
        }
        ExpandableGroup(
            tr(R.string.section_advanced),
            tr(
                R.string.cw_advanced_summary,
                tr(if (config.currencyWarsFastMode) R.string.state_on else R.string.state_off),
                minutesText(config.currencyWarsTimeLimit),
            ),
            M7Icons.Settings, advanced, { advanced = !advanced },
        ) {
            SwitchRow(
                tr(R.string.cw_fast_mode), config.currencyWarsFastMode, { update(config.copy(currencyWarsFastMode = it)) },
                summary = tr(R.string.cw_fast_mode_summary), enabled = enabled,
            )
            RowDivider()
            StepperRow(
                tr(R.string.cw_time_limit), config.currencyWarsTimeLimit, 0..TaskConfig.MAX_TIME_LIMIT_MINUTES,
                { update(config.copy(currencyWarsTimeLimit = it)) },
                summary = tr(R.string.cw_time_limit_summary), enabled = enabled,
            )
        }
    }

    fun close() {
        picker = null
    }
    when (picker.takeIf { enabled }) {
        CwPicker.TYPE -> EnumDialog(
            tr(R.string.cw_type), CurrencyWarsType.entries, config.currencyWarsType, { tr(it.title) },
            onSelect = {
                update(config.copy(currencyWarsType = it))
                close()
            },
            onDismiss = ::close,
        )
        CwPicker.DIFFICULTY -> EnumDialog(
            tr(R.string.cw_difficulty), CurrencyWarsDifficulty.entries, config.currencyWarsDifficulty, { tr(it.title) },
            onSelect = {
                val changed = it != config.currencyWarsDifficulty
                update(config.copy(currencyWarsDifficulty = it))
                close()
                if (!it.isHigherDifficulty) {
                    dismissedGuidance = false
                } else if (changed && !dismissedGuidance && shouldPromptCurrencyWarsStrategy(config, it)) {
                    showStrategyGuidance = true
                }
            },
            onDismiss = ::close,
        )
        CwPicker.STRATEGY -> EnumDialog(
            tr(R.string.cw_strategy), CurrencyWarsStrategy.entries, config.currencyWarsStrategy, { tr(it.title) },
            onSelect = {
                if (it != CurrencyWarsStrategy.DEFAULT) dismissedGuidance = false
                update(config.copy(currencyWarsStrategy = it))
                close()
            },
            onDismiss = ::close,
            detail = { tr(it.detail) },
        )
        CwPicker.INVESTMENT -> EnumDialog(
            tr(R.string.cw_investment), CurrencyWarsInvestment.entries, config.currencyWarsInvestment, { tr(it.title) },
            onSelect = {
                update(config.copy(currencyWarsInvestment = it))
                close()
            },
            onDismiss = ::close,
        )
        CwPicker.UNFINISHED -> EnumDialog(
            tr(R.string.cw_unfinished), CurrencyWarsUnfinished.entries, config.currencyWarsUnfinished, { tr(it.title) },
            onSelect = {
                update(config.copy(currencyWarsUnfinished = it))
                close()
            },
            onDismiss = ::close,
        )
        null -> {}
    }
    if (showStrategyGuidance && enabled) {
        AlertDialog(
            onDismissRequest = {
                dismissedGuidance = true
                showStrategyGuidance = false
            },
            icon = { Icon(M7Icons.Warning, null, tint = LocalBrand.current.warning) },
            title = { Text(tr(R.string.cw_strategy_guide_title)) },
            text = { Text(tr(R.string.cw_strategy_guide_body)) },
            confirmButton = {
                TextButton({
                    showStrategyGuidance = false
                    showPresetPicker = true
                }) { Text(tr(R.string.cw_view_presets)) }
            },
            dismissButton = {
                TextButton({
                    dismissedGuidance = true
                    showStrategyGuidance = false
                }) { Text(tr(R.string.cw_keep_strategy)) }
            },
        )
    }
    if (showPresetPicker && enabled) {
        val matched = CurrencyWarsPreset.entries.firstOrNull { it.matches(config) }
        ChoiceDialog(
            tr(R.string.cw_presets),
            CurrencyWarsPreset.entries.map { CatalogItem(it.name, tr(it.title), tr(it.detail)) },
            matched?.name,
            onSelect = { name ->
                CurrencyWarsPreset.entries.firstOrNull { it.name == name }?.let { preset ->
                    dismissedGuidance = false
                    update(preset.applyTo(config))
                }
                showPresetPicker = false
            },
            onDismiss = { showPresetPicker = false },
            searchable = false,
        )
    }
}

/** 差分宇宙：本周积分、加入完整运行和积分奖励的设置，底部是运行一次和循环运行。 */
@Composable
internal fun DivergentPage(context: PageContext) {
    val config = context.config
    val update = context.update
    val enabled = context.enabled
    var picker by rememberSaveable { mutableStateOf(false) }
    PageScaffold(
        tr(R.string.task_divergent), context,
        bottom = {
            StartBar(
                context,
                listOf(
                    StartChoice(TaskId.DIVERGENT_LOOP, tr(R.string.run_loop), M7Icons.Repeat, primary = false),
                    StartChoice(TaskId.DIVERGENT, tr(R.string.run_once), M7Icons.Play),
                ),
                idle = false, note = tr(R.string.divergent_loop_note),
            )
        },
    ) {
        WeeklyIntro(M7Icons.Planet, tr(R.string.divergent_intro), context.state.stamp(Stamp.DIVERGENT))
        PanelCard(padding = PaddingValues(0.dp)) {
            SwitchRow(
                tr(R.string.include_main), config.weeklyDivergentEnable, { update(config.copy(weeklyDivergentEnable = it)) },
                summary = tr(R.string.divergent_include_summary), enabled = enabled,
            )
        }
        SectionHeader(tr(R.string.divergent_section_points))
        PanelCard(padding = PaddingValues(0.dp)) {
            SettingRow(
                tr(R.string.divergent_type), value = tr(config.weeklyDivergentType.title),
                enabled = enabled, onClick = { picker = true },
            )
            RowDivider()
            StepperRow(
                tr(R.string.divergent_level), config.weeklyDivergentLevel, 1..TaskConfig.MAX_DIVERGENT_LEVEL,
                { update(config.copy(weeklyDivergentLevel = it)) },
                summary = tr(R.string.divergent_level_summary), enabled = enabled,
            )
            RowDivider()
            SwitchRow(
                tr(R.string.divergent_bonus), config.weeklyDivergentBonusEnable, { update(config.copy(weeklyDivergentBonusEnable = it)) },
                summary = tr(R.string.divergent_bonus_summary), enabled = enabled,
            )
            RowDivider()
            SwitchRow(
                tr(R.string.divergent_auto_save), config.divergentAutoSave, { update(config.copy(divergentAutoSave = it)) },
                summary = tr(R.string.divergent_auto_save_summary), enabled = enabled,
            )
            RowDivider()
            val disabled = config.divergentStationDisabled.size
            SettingRow(
                tr(R.string.divergent_stations),
                value = when {
                    !config.divergentStationPriorityEnable -> tr(R.string.stations_default)
                    disabled > 0 -> tr(R.string.stations_custom_with_off, disabled)
                    else -> tr(R.string.stations_customized)
                },
                summary = tr(R.string.divergent_stations_summary),
                onClick = { context.navigator.open(SubPage.STATIONS) },
            )
            NoteText(tr(R.string.divergent_stable_note))
        }
    }
    if (picker && enabled) {
        EnumDialog(
            tr(R.string.divergent_type), DivergentType.entries, config.weeklyDivergentType, { tr(it.title) },
            onSelect = {
                update(config.copy(weeklyDivergentType = it))
                picker = false
            },
            onDismiss = { picker = false },
        )
    }
}

/** 第几队的名字：队伍一、队伍二、队伍三。 */
@Composable
internal fun teamLabel(index: Int): String = tr(
    when (index) {
        1 -> R.string.team_1
        2 -> R.string.team_2
        else -> R.string.team_3
    }
)

/** 逐光捡金：顶部切换三种玩法，每种各有加入完整运行、关卡范围、星启模式和三支队伍。 */
@Composable
internal fun ChallengePage(context: PageContext, initial: ChallengeMode?) {
    val config = context.config
    val update = context.update
    val enabled = context.enabled
    val catalog = context.catalog()
    var mode by rememberSaveable { mutableStateOf(initial ?: ChallengeMode.FORGOTTEN_HALL) }
    var levels by rememberSaveable { mutableStateOf(false) }
    val stellar = config.challengeStellar(mode)
    PageScaffold(
        tr(R.string.task_challenge), context,
        bottom = {
            StartBar(context, listOf(StartChoice(mode.task, tr(R.string.start_task, tr(mode.title)), M7Icons.Play)), idle = false)
        },
    ) {
        Segmented(ChallengeMode.entries.map { it to tr(it.title) }, mode, { mode = it })
        WeeklyIntro(M7Icons.Trophy, tr(R.string.challenge_intro), context.state.stamp(mode.stamp))
        PanelCard(padding = PaddingValues(0.dp)) {
            SwitchRow(
                tr(R.string.include_main), config.challengeEnabled(mode), { update(config.withChallengeEnabled(mode, it)) },
                summary = tr(R.string.challenge_include_summary, tr(mode.title)), enabled = enabled,
            )
        }
        SectionHeader(tr(R.string.challenge_section_settings))
        PanelCard(padding = PaddingValues(0.dp)) {
            val range = config.challengeLevels(mode)
            SettingRow(
                tr(R.string.challenge_levels), value = tr(R.string.challenge_levels_value, range.first, range.last),
                summary = tr(R.string.challenge_levels_summary), enabled = enabled, onClick = { levels = true },
            )
            RowDivider()
            SwitchRow(
                tr(R.string.challenge_stellar), stellar, { update(config.withChallengeStellar(mode, it)) },
                summary = tr(R.string.challenge_stellar_summary), enabled = enabled,
            )
        }
        SectionHeader(tr(R.string.challenge_section_teams), tr(R.string.challenge_teams_note))
        PanelCard(padding = PaddingValues(0.dp)) {
            for (index in 1..3) {
                if (index > 1) RowDivider()
                val slot = TeamSlot(mode, index)
                val team = config.team(slot)
                val example = team == slot.example
                SettingRow(
                    teamLabel(index),
                    summary = if (index == 3) tr(if (stellar) R.string.challenge_team3_on else R.string.challenge_team3_off) else null,
                    onClick = { context.navigator.openRoute(Route(SubPage.TEAM, slot.key)) },
                    media = { TeamPreview(team, catalog) },
                    trailing = {
                        if (example) {
                            StatusPill(tr(R.string.team_example), Tone.WARNING)
                        } else {
                            Icon(M7Icons.ChevronRight, null, tint = MaterialTheme.colorScheme.outline)
                        }
                    },
                )
            }
        }
        val used = if (stellar) 3 else 2
        if ((1..used).any { config.team(TeamSlot(mode, it)) == TeamSlot(mode, it).example }) {
            Notice(NoticeLevel.WARNING, tr(R.string.team_example_notice))
        }
    }
    if (levels && enabled) {
        LevelRangeDialog(
            mode, config.challengeLevels(mode),
            onConfirm = { start, end ->
                update(config.withChallengeLevels(mode, start, end))
                levels = false
            },
            onDismiss = { levels = false },
        )
    }
}

/** 关卡范围：起止两个步进器，起始不会大于结束。 */
@Composable
private fun LevelRangeDialog(mode: ChallengeMode, initial: IntRange, onConfirm: (Int, Int) -> Unit, onDismiss: () -> Unit) {
    var start by rememberSaveable { mutableIntStateOf(initial.first) }
    var end by rememberSaveable { mutableIntStateOf(initial.last) }
    AlertDialog(
        onDismissRequest = onDismiss,
        confirmButton = { TextButton({ onConfirm(start, end) }) { Text(tr(R.string.confirm)) } },
        dismissButton = { TextButton(onDismiss) { Text(tr(R.string.cancel)) } },
        title = { Text(tr(R.string.challenge_levels)) },
        text = {
            Column {
                Text(
                    tr(R.string.challenge_levels_dialog, tr(mode.title), mode.maxLevel),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                StepperRow(
                    tr(R.string.challenge_level_start), start, 1..mode.maxLevel,
                    {
                        start = it
                        if (end < it) end = it
                    },
                )
                StepperRow(
                    tr(R.string.challenge_level_end), end, 1..mode.maxLevel,
                    {
                        end = it
                        if (start > it) start = it
                    },
                )
            }
        },
    )
}

private enum class UnknowablePicker { MODE, TENDENCY }

/** 不可知域的运行前须知：会让任务停下的条件都写在设置前面，免得跑起来才发现。 */
@Composable
private fun UnknowableNotes(timeLimit: Int) {
    PanelCard(padding = PaddingValues(horizontal = 16.dp, vertical = 8.dp)) {
        val resume = tr(if (timeLimit > 0) R.string.unknowable_note_resume else R.string.unknowable_note_resume_unlimited)
        val time = if (timeLimit > 0) {
            val length = if (timeLimit % 60 == 0) tr(R.string.hours_value, timeLimit / 60) else tr(R.string.minutes_value, timeLimit)
            tr(R.string.unknowable_note_time, length)
        } else tr(R.string.unknowable_note_time_unlimited)
        NoteRow(M7Icons.Person, strongText(R.string.unknowable_note_lead, R.string.unknowable_note_lead_key))
        NoteRow(M7Icons.Lock, strongText(R.string.unknowable_note_unlock, R.string.unknowable_note_unlock_key))
        NoteRow(M7Icons.Flag, strongText(R.string.unknowable_note_story, R.string.unknowable_note_story_key))
        NoteRow(M7Icons.Refresh, AnnotatedString(resume))
        NoteRow(M7Icons.Hourglass, AnnotatedString(time))
        NoteRow(M7Icons.Phone, AnnotatedString(tr(R.string.special_note_performance)), Tone.WARNING)
    }
}

/** 模拟宇宙·不可知域：分组照电脑版的专项任务页。 */
@Composable
internal fun UnknowablePage(context: PageContext) {
    val config = context.config
    val update = context.update
    val enabled = context.enabled
    var picker by rememberSaveable { mutableStateOf<UnknowablePicker?>(null) }
    var recovery by rememberSaveable { mutableStateOf(false) }
    val fractal = config.unknowableMode == UnknowableMode.FRACTAL
    val handOff = context.state.pendingHandOff(SpecialTask.UNKNOWABLE)
    PageScaffold(
        tr(R.string.task_unknowable), context,
        bottom = {
            StartBar(
                context,
                listOf(StartChoice(TaskId.UNKNOWABLE, tr(handOff?.text?.action ?: R.string.unknowable_start), M7Icons.Play)),
                idle = false,
                note = tr(handOff?.text?.note ?: if (fractal) R.string.unknowable_note else R.string.unknowable_note_collection),
            )
        },
    ) {
        if (handOff != null) HandOffCard(handOff)
        SpecialIntro(SpecialTask.UNKNOWABLE, tr(R.string.unknowable_intro), context)
        val manual = tr(R.string.url_unknowable_manual)
        NotesHeader { context.actions.openUpdateUrl(manual) }
        UnknowableNotes(config.unknowableTimeLimit)
        SectionHeader(tr(R.string.unknowable_section_mode))
        PanelCard(padding = PaddingValues(0.dp)) {
            SettingRow(
                tr(R.string.unknowable_mode), value = tr(config.unknowableMode.title), summary = tr(config.unknowableMode.detail),
                enabled = enabled, onClick = { picker = UnknowablePicker.MODE },
            )
            RowDivider()
            SettingRow(
                tr(R.string.unknowable_tendency), value = tr(config.unknowableTendency.title),
                summary = tr(R.string.unknowable_tendency_summary),
                enabled = enabled, onClick = { picker = UnknowablePicker.TENDENCY },
            )
            RowDivider()
            StepperRow(
                tr(R.string.unknowable_team), config.unknowableTeamNumber, 1..TaskConfig.MAX_UNKNOWABLE_TEAM,
                { update(config.copy(unknowableTeamNumber = it)) },
                summary = tr(R.string.unknowable_team_summary), enabled = enabled,
            )
            RowDivider()
            SwitchRow(
                tr(R.string.unknowable_workbench), config.unknowableWorkbench, { update(config.copy(unknowableWorkbench = it)) },
                summary = tr(R.string.unknowable_workbench_summary), enabled = enabled,
            )
            StepperRow(
                tr(R.string.unknowable_rewrite), config.unknowableRewriteLimit, 0..TaskConfig.MAX_UNKNOWABLE_REWRITE_LIMIT,
                { update(config.copy(unknowableRewriteLimit = it)) },
                summary = tr(R.string.unknowable_rewrite_summary), enabled = enabled && config.unknowableWorkbench,
            )
        }
        SectionHeader(tr(R.string.unknowable_mode_fractal), tr(R.string.unknowable_fractal_only).takeUnless { fractal })
        PanelCard(padding = PaddingValues(0.dp)) {
            StepperRow(
                tr(R.string.unknowable_difficulty), config.unknowableDifficulty, 0..TaskConfig.MAX_UNKNOWABLE_DIFFICULTY,
                { update(config.copy(unknowableDifficulty = it)) },
                summary = tr(R.string.unknowable_difficulty_summary), enabled = enabled && fractal,
            )
            RowDivider()
            StepperRow(
                tr(R.string.unknowable_count), config.unknowableCount, 1..TaskConfig.MAX_UNKNOWABLE_COUNT,
                { update(config.copy(unknowableCount = it)) },
                summary = tr(R.string.unknowable_count_summary), enabled = enabled && fractal,
            )
            RowDivider()
            SwitchRow(
                tr(R.string.unknowable_fourth_plane), config.unknowableFourthPlane, { update(config.copy(unknowableFourthPlane = it)) },
                summary = tr(R.string.unknowable_fourth_plane_summary), enabled = enabled && fractal,
            )
            RowDivider()
            SwitchRow(
                tr(R.string.unknowable_retry_defeat), config.unknowableRetryDefeat, { update(config.copy(unknowableRetryDefeat = it)) },
                summary = tr(R.string.unknowable_retry_defeat_summary), enabled = enabled && fractal,
            )
        }
        ExpandableGroup(
            tr(R.string.unknowable_section_recovery),
            tr(R.string.unknowable_recovery_summary, minutesText(config.unknowableTimeLimit), config.unknowableMaxRestarts),
            M7Icons.Hourglass, recovery, { recovery = !recovery },
        ) {
            StepperRow(
                tr(R.string.unknowable_time_limit), config.unknowableTimeLimit, 0..TaskConfig.MAX_TIME_LIMIT_MINUTES,
                { update(config.copy(unknowableTimeLimit = it)) },
                summary = tr(R.string.unknowable_time_limit_summary), enabled = enabled,
            )
            RowDivider()
            StepperRow(
                tr(R.string.unknowable_max_restarts), config.unknowableMaxRestarts, 0..TaskConfig.MAX_UNKNOWABLE_RESTARTS,
                { update(config.copy(unknowableMaxRestarts = it)) },
                summary = tr(R.string.unknowable_max_restarts_summary), enabled = enabled,
            )
        }
    }
    when (picker.takeIf { enabled }) {
        UnknowablePicker.MODE -> EnumDialog(
            tr(R.string.unknowable_mode), UnknowableMode.entries, config.unknowableMode, { tr(it.title) },
            onSelect = {
                update(config.copy(unknowableMode = it))
                picker = null
            },
            onDismiss = { picker = null },
            detail = { tr(it.detail) },
        )
        UnknowablePicker.TENDENCY -> EnumDialog(
            tr(R.string.unknowable_tendency), UnknowableTendency.entries, config.unknowableTendency, { tr(it.title) },
            onSelect = {
                update(config.copy(unknowableTendency = it))
                picker = null
            },
            onDismiss = { picker = null },
        )
        null -> {}
    }
}
