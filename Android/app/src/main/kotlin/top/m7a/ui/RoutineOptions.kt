package top.m7a.ui

import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ColumnScope
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Slider
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.launch
import top.m7a.BuildTargetScheme
import top.m7a.Catalog
import top.m7a.CatalogItem
import top.m7a.InstanceType
import top.m7a.R
import top.m7a.RedemptionCodeList
import top.m7a.RunMode
import top.m7a.Support
import top.m7a.TaskConfig
import top.m7a.TaskState
import top.m7a.parseRedemptionCodes
import top.m7a.redemptionServer
import top.m7a.usedCodesForCurrentServer
import top.m7a.withFetchedCodes
import top.m7a.withoutCurrentServerUsedCodes
import kotlin.math.roundToInt

/** 属于上一个开关的子项，缩进一格。 */
@Composable
internal fun Nested(content: @Composable ColumnScope.() -> Unit) {
    Column(Modifier.padding(start = 16.dp), content = content)
}

@Composable
internal fun NoteText(text: String) {
    Text(
        text, Modifier.padding(start = 16.dp, end = 16.dp, bottom = 12.dp),
        style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
    )
}

private enum class Picker { TYPE, INSTANCE, SUPPORTS, ECHO_INSTANCE, ECHO_DAY, COUNTS, SCHEME, RELIC_DAY }

private enum class Confirm { FUEL, RELIC, RELIC_WEEKLY, SMART_DISCARD }

/**
 * 清体力的设置，分组和电脑版一样：刷什么、开拓力不够时、战斗与高级。
 * 历战余响和每周清理遗器只在日常和完整运行里做，单独放一组。
 */
@Composable
internal fun PowerOptions(state: TaskState, catalog: Catalog, enabled: Boolean, actions: AppActions, navigator: Navigator) {
    val config = state.config
    val update = actions.updateConfig
    val web = config.runMode == RunMode.WEBVIEW_CLOUD
    var picker by rememberSaveable { mutableStateOf<Picker?>(null) }
    var confirm by rememberSaveable { mutableStateOf<Confirm?>(null) }
    var ownerOf by rememberSaveable { mutableStateOf<String?>(null) }
    var advanced by rememberSaveable { mutableStateOf(false) }
    val type = config.instanceType
    val instance = catalog.instances[type].orEmpty().firstOrNull { it.id == config.instanceName(type, catalog) }
    val characters = catalog.characters.associate { it.id to it.title }

    PanelCard(padding = PaddingValues(0.dp)) {
        SwitchRow(
            tr(if (web) R.string.power_include_web else R.string.power_include), config.powerEnable,
            { update(config.copy(powerEnable = it)) },
            summary = tr(if (web) R.string.power_include_web_summary else R.string.power_include_summary), enabled = enabled,
        )
    }

    SectionLabel(tr(R.string.power_section_what))
    PanelCard(padding = PaddingValues(0.dp)) {
        SettingRow(
            tr(R.string.option_plan),
            value = if (config.powerPlan.isEmpty()) tr(R.string.plan_none) else planSize(config.powerPlan),
            summary = tr(R.string.option_plan_summary),
            onClick = { navigator.open(SubPage.POWER_PLAN) },
        )
        RowDivider()
        // 与清体力选副本的顺序一致：体力计划、培养目标、下面选的副本。
        SwitchRow(
            tr(R.string.option_build_target), config.buildTarget, { update(config.copy(buildTarget = it)) },
            summary = tr(R.string.option_build_target_summary), enabled = enabled,
        )
        if (config.buildTarget) {
            Nested {
                SettingRow(
                    tr(R.string.option_build_target_scheme), value = tr(config.buildTargetScheme.title),
                    summary = tr(R.string.option_build_target_scheme_summary),
                    enabled = enabled, onClick = { picker = Picker.SCHEME },
                )
                SwitchRow(
                    tr(R.string.option_target_fallback), config.targetFallback, { update(config.copy(targetFallback = it)) },
                    summary = tr(R.string.option_target_fallback_summary), enabled = enabled,
                )
                // 改刷选好的副本时，用不到饰品提取的天数。
                StepperRow(
                    tr(R.string.option_ornament_days), config.ornamentDays, 0..TaskConfig.MAX_ORNAMENT_DAYS,
                    { update(config.copy(ornamentDays = it)) },
                    summary = tr(R.string.option_ornament_days_summary), enabled = enabled && !config.targetFallback,
                )
            }
        }
        RowDivider()
        SettingRow(
            tr(R.string.option_instance_type), value = tr(type.title), summary = tr(R.string.instance_cost, type.cost),
            enabled = enabled, onClick = { picker = Picker.TYPE },
        )
        SettingRow(
            tr(R.string.option_instance), value = instance?.title ?: config.instanceName(type, catalog), summary = instance?.detail,
            enabled = enabled, onClick = { picker = Picker.INSTANCE },
        )
        NoteText(tr(if (config.buildTarget) R.string.option_instance_note_target else R.string.option_instance_note))
    }

    SectionLabel(tr(R.string.power_section_refill))
    PanelCard(padding = PaddingValues(0.dp)) {
        SwitchRow(
            tr(R.string.option_reserve), config.reserve, { update(config.copy(reserve = it)) },
            summary = tr(R.string.option_reserve_summary), enabled = enabled,
        )
        RowDivider()
        SwitchRow(
            tr(R.string.option_fuel), config.fuel,
            { if (it) confirm = Confirm.FUEL else update(config.copy(fuel = false)) },
            summary = tr(R.string.option_fuel_summary), enabled = enabled,
        )
        if (web) {
            RowDivider()
            SwitchRow(
                tr(R.string.option_fuel_tickets), config.preferFuelTickets, { update(config.copy(preferFuelTickets = it)) },
                summary = tr(R.string.option_fuel_tickets_summary), enabled = enabled,
            )
        }
    }

    SectionLabel(tr(R.string.power_section_routine))
    PanelCard(padding = PaddingValues(0.dp)) {
        SwitchRow(
            tr(R.string.option_echo), config.echoEnable, { update(config.copy(echoEnable = it)) },
            summary = tr(R.string.option_echo_summary), enabled = enabled,
        )
        if (config.echoEnable) {
            val echo = catalog.instances[InstanceType.ECHO].orEmpty()
                .firstOrNull { it.id == config.instanceName(InstanceType.ECHO, catalog) }
            Nested {
                SettingRow(
                    tr(R.string.option_echo_instance), value = echo?.title ?: config.instanceName(InstanceType.ECHO, catalog),
                    summary = echo?.detail, enabled = enabled, onClick = { picker = Picker.ECHO_INSTANCE },
                )
                SettingRow(
                    tr(R.string.option_echo_day), value = weekday(config.echoStartDay), summary = tr(R.string.option_echo_day_summary),
                    enabled = enabled, onClick = { picker = Picker.ECHO_DAY },
                )
                SettingRow(tr(R.string.option_echo_done), value = recordTime(state.stamp(Stamp.ECHO)))
            }
        }
        if (web) {
            RowDivider()
            SwitchRow(
                tr(R.string.option_relic_weekly), config.relicWeeklyEnable,
                { if (it) confirm = Confirm.RELIC_WEEKLY else update(config.copy(relicWeeklyEnable = false)) },
                summary = tr(R.string.option_relic_weekly_summary), enabled = enabled,
            )
            if (config.relicWeeklyEnable) {
                Nested {
                    SettingRow(
                        tr(R.string.option_relic_weekly_day), value = weekday(config.relicWeeklyDay),
                        summary = tr(R.string.option_relic_weekly_day_summary),
                        enabled = enabled, onClick = { picker = Picker.RELIC_DAY },
                    )
                    SwitchRow(
                        tr(R.string.option_smart_discard), config.relicWeeklySmartDiscard,
                        { if (it) confirm = Confirm.SMART_DISCARD else update(config.copy(relicWeeklySmartDiscard = false)) },
                        summary = tr(R.string.option_smart_discard_summary), enabled = enabled,
                    )
                    SettingRow(tr(R.string.option_relic_weekly_done), value = recordTime(state.stamp(Stamp.RELIC)))
                }
            }
        }
    }

    ExpandableGroup(
        tr(R.string.power_section_advanced), tr(R.string.power_advanced_summary), M7Icons.Settings, advanced, { advanced = !advanced },
    ) {
        SwitchRow(
            tr(R.string.option_team), config.teamEnable, { update(config.copy(teamEnable = it)) },
            summary = tr(R.string.option_team_summary), enabled = enabled,
        )
        if (config.teamEnable) {
            Nested {
                StepperRow(
                    tr(R.string.option_team_default), config.teamNumber, 1..TaskConfig.MAX_TEAM,
                    { update(config.copy(teamNumber = it)) },
                    summary = tr(R.string.option_team_default_summary), enabled = enabled,
                )
                SettingRow(
                    tr(R.string.option_team_rules),
                    value = if (config.teamRules.isEmpty()) tr(R.string.team_rules_none) else tr(R.string.team_rules_count, config.teamRules.size),
                    onClick = { navigator.open(SubPage.TEAM_RULES) },
                )
            }
        }
        RowDivider()
        SwitchRow(
            tr(R.string.option_borrow), config.borrowEnable, { update(config.copy(borrowEnable = it)) },
            summary = tr(R.string.option_borrow_summary), enabled = enabled,
        )
        if (config.borrowEnable) {
            Nested {
                SettingRow(
                    tr(R.string.option_supports),
                    value = config.supports.takeIf { it.isNotEmpty() }
                        ?.joinToString(tr(R.string.list_separator)) { characters[it.key] ?: it.key },
                    summary = tr(R.string.option_supports_summary, TaskConfig.MAX_SUPPORTS),
                    enabled = enabled, onClick = { picker = Picker.SUPPORTS },
                )
                if (config.supports.isEmpty()) {
                    Notice(
                        tr(R.string.option_supports_empty), Modifier.padding(start = 16.dp, end = 16.dp, bottom = 12.dp),
                        tone = Tone.WARNING, icon = M7Icons.Warning,
                    )
                }
                for (support in config.supports) {
                    val name = characters[support.key] ?: support.key
                    SettingRow(
                        name,
                        value = if (support.owner.isEmpty()) tr(R.string.support_any_owner) else tr(R.string.support_owner, support.owner),
                        enabled = enabled, onClick = { ownerOf = support.key },
                        leading = { CharacterAvatar(support.key, name) },
                    )
                }
                SwitchRow(
                    tr(R.string.option_borrow_always), config.borrowAlways, { update(config.copy(borrowAlways = it)) },
                    summary = tr(R.string.option_borrow_always_summary), enabled = enabled,
                )
                StepperRow(
                    tr(R.string.option_scroll), config.borrowScrollTimes, 1..TaskConfig.MAX_SCROLL_TIMES,
                    { update(config.copy(borrowScrollTimes = it)) },
                    summary = tr(R.string.option_scroll_summary), enabled = enabled,
                )
            }
        }
        RowDivider()
        SwitchRow(
            tr(R.string.option_teleport), config.teleportFirst, { update(config.copy(teleportFirst = it)) },
            summary = tr(R.string.option_teleport_summary), enabled = false,
        )
        SwitchRow(
            tr(R.string.option_relic_cleanup), config.relicCleanup,
            { if (it) confirm = Confirm.RELIC else update(config.copy(relicCleanup = false)) },
            summary = tr(R.string.option_relic_cleanup_summary), enabled = enabled,
        )
        SettingRow(
            tr(R.string.option_challenge_counts), summary = tr(R.string.option_challenge_counts_summary),
            enabled = enabled, onClick = { picker = Picker.COUNTS },
        )
        SwitchRow(
            tr(R.string.option_auto_battle), config.autoBattle, { update(config.copy(autoBattle = it)) },
            summary = tr(R.string.option_auto_battle_summary), enabled = enabled,
        )
    }

    fun close() {
        picker = null
    }
    when (picker.takeIf { enabled }) {
        Picker.TYPE -> ChoiceDialog(
            tr(R.string.option_instance_type),
            InstanceType.defaults.map { CatalogItem(it.name, tr(it.title), tr(R.string.instance_cost, it.cost)) },
            type.name,
            onSelect = {
                // 每种类型各记一个副本，换回来时还是上次的选择。
                update(config.copy(instanceType = InstanceType.valueOf(it)))
                close()
            },
            onDismiss = ::close,
        )
        Picker.INSTANCE -> InstancePicker(type, config, catalog, update, ::close)
        Picker.ECHO_INSTANCE -> InstancePicker(InstanceType.ECHO, config, catalog, update, ::close)
        Picker.SUPPORTS -> MultiChoiceDialog(
            tr(R.string.option_supports_dialog),
            catalog.characters,
            config.supports.map { it.key },
            TaskConfig.MAX_SUPPORTS,
            onConfirm = { keys ->
                // 保留已经填好的好友名称。
                update(config.copy(supports = keys.map { key -> config.supports.firstOrNull { it.key == key } ?: Support(key) }))
                close()
            },
            onDismiss = ::close,
            leading = { CharacterAvatar(it.id, it.title) },
        )
        Picker.ECHO_DAY -> ChoiceDialog(
            tr(R.string.option_echo_day),
            (1..7).map { CatalogItem(it.toString(), weekday(it)) },
            config.echoStartDay.toString(),
            onSelect = {
                update(config.copy(echoStartDay = it.toInt()))
                close()
            },
            onDismiss = ::close,
        )
        Picker.RELIC_DAY -> ChoiceDialog(
            tr(R.string.option_relic_weekly_day),
            (1..7).map { CatalogItem(it.toString(), weekday(it)) },
            config.relicWeeklyDay.toString(),
            onSelect = {
                update(config.copy(relicWeeklyDay = it.toInt()))
                close()
            },
            onDismiss = ::close,
        )
        Picker.COUNTS -> ChallengeCountsDialog(config, update, ::close)
        Picker.SCHEME -> ChoiceDialog(
            tr(R.string.option_build_target_scheme),
            BuildTargetScheme.entries.map { CatalogItem(it.name, tr(it.title), tr(it.detail)) },
            config.buildTargetScheme.name,
            onSelect = {
                update(config.copy(buildTargetScheme = BuildTargetScheme.valueOf(it)))
                close()
            },
            onDismiss = ::close,
        )
        null -> {}
    }
    ownerOf?.takeIf { enabled }?.let { key ->
        val support = config.supports.firstOrNull { it.key == key }
        if (support != null) {
            TextDialog(
                tr(R.string.support_owner_title, characters[key] ?: key),
                support.owner,
                tr(R.string.support_owner_label),
                tr(R.string.support_owner_hint),
                onConfirm = { owner ->
                    update(config.copy(supports = config.supports.map { if (it.key == key) it.copy(owner = owner) else it }))
                    ownerOf = null
                },
                onDismiss = { ownerOf = null },
            )
        }
    }
    when (confirm.takeIf { enabled }) {
        Confirm.FUEL -> ConfirmDialog(
            tr(R.string.fuel_confirm_title), tr(R.string.fuel_confirm_body),
            onConfirm = {
                update(config.copy(fuel = true))
                confirm = null
            },
            onDismiss = { confirm = null },
        )
        Confirm.RELIC -> ConfirmDialog(
            tr(R.string.relic_confirm_title), tr(R.string.relic_confirm_body),
            onConfirm = {
                update(config.copy(relicCleanup = true))
                confirm = null
            },
            onDismiss = { confirm = null },
        )
        Confirm.RELIC_WEEKLY -> ConfirmDialog(
            tr(R.string.relic_weekly_confirm_title), tr(R.string.relic_weekly_confirm_body),
            onConfirm = {
                update(config.copy(relicWeeklyEnable = true))
                confirm = null
            },
            onDismiss = { confirm = null },
        )
        Confirm.SMART_DISCARD -> ConfirmDialog(
            tr(R.string.smart_discard_confirm_title), tr(R.string.smart_discard_confirm_body),
            onConfirm = {
                update(config.copy(relicWeeklySmartDiscard = true))
                confirm = null
            },
            onDismiss = { confirm = null },
        )
        null -> {}
    }
}

/** 选某个类型的副本，选中的名称记在该类型下。 */
@Composable
internal fun InstancePicker(
    type: InstanceType,
    config: TaskConfig,
    catalog: Catalog,
    update: (TaskConfig) -> Unit,
    onDismiss: () -> Unit,
) {
    ChoiceDialog(
        tr(type.title),
        catalog.instances[type].orEmpty(),
        config.instanceName(type, catalog),
        onSelect = {
            update(config.copy(instanceNames = config.instanceNames + (type to it)))
            onDismiss()
        },
        onDismiss = onDismiss,
    )
}

/** 每种副本一个滑块，松手即保存。 */
@Composable
private fun ChallengeCountsDialog(config: TaskConfig, update: (TaskConfig) -> Unit, onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        confirmButton = { TextButton(onClick = onDismiss) { Text(tr(R.string.done)) } },
        title = { Text(tr(R.string.option_challenge_counts)) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                Text(
                    tr(R.string.option_challenge_counts_summary),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                for (type in InstanceType.entries) {
                    val count = config.challengeCount(type)
                    var dragging by remember(count) { mutableFloatStateOf(count.toFloat()) }
                    val shown = dragging.roundToInt()
                    Row(Modifier.padding(top = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text(tr(type.title), Modifier.weight(1f), style = MaterialTheme.typography.bodyLarge)
                        Text(tr(R.string.challenge_count_value, shown), style = MaterialTheme.typography.titleSmall)
                    }
                    Slider(
                        value = dragging,
                        onValueChange = { dragging = it },
                        valueRange = 1f..type.maxBatch.toFloat(),
                        steps = (type.maxBatch - 2).coerceAtLeast(0),
                        onValueChangeFinished = {
                            update(config.copy(challengeCounts = config.challengeCounts + (type to shown)))
                        },
                    )
                }
            }
        },
    )
}

/** 领取奖励：总开关关闭时子项置灰，保留各自的选择。网页版多一项成就。 */
@Composable
internal fun RewardOptions(config: TaskConfig, enabled: Boolean, actions: AppActions) {
    val update = actions.updateConfig
    val web = config.runMode == RunMode.WEBVIEW_CLOUD
    SwitchRow(
        tr(R.string.option_reward_enable), config.rewardEnable, { update(config.copy(rewardEnable = it)) },
        summary = tr(R.string.option_reward_enable_summary), enabled = enabled,
    )
    RowDivider()
    val items = enabled && config.rewardEnable
    SwitchRow(
        tr(R.string.option_dispatch), config.dispatch, { update(config.copy(dispatch = it)) },
        summary = tr(R.string.option_dispatch_summary), enabled = items,
    )
    SwitchRow(
        tr(R.string.option_mail), config.mail, { update(config.copy(mail = it)) },
        summary = tr(R.string.option_mail_summary), enabled = items,
    )
    SwitchRow(
        tr(R.string.option_assist), config.assist, { update(config.copy(assist = it)) },
        summary = tr(R.string.option_assist_summary), enabled = items,
    )
    SwitchRow(
        tr(R.string.option_quest), config.quest, { update(config.copy(quest = it)) },
        summary = tr(R.string.option_quest_summary), enabled = items,
    )
    SwitchRow(
        tr(R.string.option_srpass), config.srpass, { update(config.copy(srpass = it)) },
        summary = tr(R.string.option_srpass_summary), enabled = items,
    )
    SwitchRow(
        tr(R.string.redemption), config.redemption, { update(config.copy(redemption = it)) },
        summary = tr(R.string.option_redemption_summary), enabled = items,
    )
    if (web) {
        SwitchRow(
            tr(R.string.option_achievement), config.achievement, { update(config.copy(achievement = it)) },
            summary = tr(R.string.option_achievement_summary), enabled = items,
        )
    }
    SwitchRow(
        tr(R.string.option_message), config.message, { update(config.copy(message = it)) },
        summary = tr(R.string.option_message_summary), enabled = items,
    )
}

/** 每日实训。网页版可以改用「回忆一」完成实训，队伍在单独的页面里编辑。 */
@Composable
internal fun DailyOptions(state: TaskState, catalog: Catalog, enabled: Boolean, actions: AppActions, navigator: Navigator) {
    val config = state.config
    val update = actions.updateConfig
    val web = config.runMode == RunMode.WEBVIEW_CLOUD
    SwitchRow(
        tr(R.string.option_daily_enable), config.dailyEnable, { update(config.copy(dailyEnable = it)) },
        summary = tr(R.string.option_daily_enable_summary), enabled = enabled,
    )
    RowDivider()
    SwitchRow(
        tr(R.string.option_synthesis), config.synthesis, { update(config.copy(synthesis = it)) },
        summary = tr(R.string.option_synthesis_summary), enabled = enabled && config.dailyEnable,
    )
    if (web) {
        RowDivider()
        SwitchRow(
            tr(R.string.option_memory_one), config.memoryOneEnable, { update(config.copy(memoryOneEnable = it)) },
            summary = tr(R.string.option_memory_one_summary), enabled = enabled && config.dailyEnable,
        )
        val example = config.memoryOneTeam == TeamSlot.MEMORY.example
        SettingRow(
            tr(R.string.option_memory_one_team),
            summary = tr(if (example) R.string.team_example_hint else R.string.option_memory_one_team_summary),
            onClick = { navigator.openRoute(Route(SubPage.TEAM, TeamSlot.MEMORY.key)) },
            media = { TeamPreview(config.memoryOneTeam, catalog) },
        )
    }
    RowDivider()
    SettingRow(tr(R.string.option_daily_done), value = recordTime(state.stamp(Stamp.DAILY)))
}

/** 活动：签到和三种双倍掉落活动。随日常和完整运行执行。 */
@Composable
internal fun ActivityOptions(config: TaskConfig, enabled: Boolean, actions: AppActions) {
    val update = actions.updateConfig
    var picker by rememberSaveable { mutableStateOf(false) }
    SwitchRow(
        tr(R.string.option_activity_enable), config.activityEnable, { update(config.copy(activityEnable = it)) },
        summary = tr(R.string.option_activity_enable_summary), enabled = enabled,
    )
    RowDivider()
    val items = enabled && config.activityEnable
    SwitchRow(
        tr(R.string.activity_checkin), config.activityDailyCheckin, { update(config.copy(activityDailyCheckin = it)) },
        summary = tr(R.string.activity_checkin_summary), enabled = items,
    )
    SwitchRow(
        tr(R.string.activity_garden), config.activityGardenOfPlenty, { update(config.copy(activityGardenOfPlenty = it)) },
        summary = tr(R.string.activity_garden_summary), enabled = items,
    )
    if (config.activityGardenOfPlenty) {
        Nested {
            SettingRow(
                tr(R.string.activity_garden_type), value = tr(config.activityGardenOfPlentyType.title),
                enabled = items, onClick = { picker = true },
            )
        }
    }
    SwitchRow(
        tr(R.string.activity_realm), config.activityRealmOfTheStrange, { update(config.copy(activityRealmOfTheStrange = it)) },
        summary = tr(R.string.activity_realm_summary), enabled = items,
    )
    SwitchRow(
        tr(R.string.activity_fissure), config.activityPlanarFissure, { update(config.copy(activityPlanarFissure = it)) },
        summary = tr(R.string.activity_fissure_summary), enabled = items,
    )
    if (picker && items) {
        ChoiceDialog(
            tr(R.string.activity_garden_type),
            InstanceType.entries.filter { it in InstanceType.gardenOfPlentyChoices }.map { CatalogItem(it.name, tr(it.title)) },
            config.activityGardenOfPlentyType.name,
            onSelect = {
                update(config.copy(activityGardenOfPlentyType = InstanceType.valueOf(it)))
                picker = false
            },
            onDismiss = { picker = false },
            searchable = false,
        )
    }
}

/** 资产管理：每月合成自塑尘脂和余烬兑换，只在完整运行里执行。 */
@Composable
internal fun AssetOptions(state: TaskState, enabled: Boolean, actions: AppActions) {
    val config = state.config
    val update = actions.updateConfig
    SwitchRow(
        tr(R.string.option_assets_enable), config.assetManagerEnable, { update(config.copy(assetManagerEnable = it)) },
        summary = tr(R.string.option_assets_enable_summary), enabled = enabled,
    )
    RowDivider()
    val items = enabled && config.assetManagerEnable
    AssetSwitch(
        tr(R.string.option_assets_resin), tr(R.string.option_assets_resin_summary), config.assetResinEnable, items,
        state.doneThis(Cycle.MONTH, Stamp.RESIN),
    ) { update(config.copy(assetResinEnable = it)) }
    AssetSwitch(
        tr(R.string.option_assets_special_pass), tr(R.string.option_assets_ember_summary), config.assetEmberSpecialPass, items,
        state.doneThis(Cycle.MONTH, Stamp.EMBER_SPECIAL),
    ) { update(config.copy(assetEmberSpecialPass = it)) }
    AssetSwitch(
        tr(R.string.option_assets_regular_pass), tr(R.string.option_assets_ember_summary), config.assetEmberRegularPass, items,
        state.doneThis(Cycle.MONTH, Stamp.EMBER_REGULAR),
    ) { update(config.copy(assetEmberRegularPass = it)) }
    AssetSwitch(
        tr(R.string.option_assets_destiny), tr(R.string.option_assets_ember_summary), config.assetEmberTracksOfDestiny, items,
        state.doneThis(Cycle.MONTH, Stamp.EMBER_DESTINY),
    ) { update(config.copy(assetEmberTracksOfDestiny = it)) }
}

/** 每月一次的项目：说明后面加一句这个月是否已经做过。 */
@Composable
private fun AssetSwitch(title: String, summary: String, checked: Boolean, enabled: Boolean, doneThisMonth: Boolean, onChange: (Boolean) -> Unit) {
    val text = if (doneThisMonth) tr(R.string.sentence_join, summary, tr(R.string.status_done_month)) else summary
    SwitchRow(title, checked, onChange, summary = text, enabled = enabled)
}

private enum class CodesDialog { EDIT, USED, CLEAR }

/** 联网失败时，只有内置清单实际补充了可用码，才算降级成功。 */
internal class RedemptionFetchResult(val added: Int, val bundled: Boolean = false, failed: Boolean = false) {
    val level = when {
        failed || (bundled && added == 0) -> NoticeEvent.FAILED.level
        bundled -> NoticeEvent.DEGRADED.level
        added > 0 -> NoticeEvent.COMPLETED.level
        else -> NoticeLevel.INFO
    }
}

/** 只统计已被接受的修改。切服后忽略旧结果，修改被拒时由设置提示说明原因。 */
internal fun TaskConfig.applyFetchedCodes(
    server: String,
    latest: RedemptionCodeList.Latest,
    applyConfig: (TaskConfig) -> Boolean,
): RedemptionFetchResult? {
    if (redemptionServer != server) return null
    val merged = withFetchedCodes(latest.codes)
    if (merged != this && !applyConfig(merged)) return null
    val added = merged.redemptionCodes.count { it !in redemptionCodes }
    return RedemptionFetchResult(added, bundled = latest.bundled)
}

/** 「兑换码」任务页的面板：获取最新兑换码、编辑要兑换的码、查看和清空已使用的码。开始按钮在页面底部。 */
@Composable
internal fun RedeemPanel(state: TaskState, enabled: Boolean, actions: AppActions, fetching: Boolean, onFetching: (Boolean) -> Unit) {
    val config = state.config
    val current by rememberUpdatedState(config)
    val context = LocalContext.current.applicationContext
    val scope = rememberCoroutineScope()
    var dialog by rememberSaveable { mutableStateOf<CodesDialog?>(null) }
    var result by remember { mutableStateOf<RedemptionFetchResult?>(null) }
    val codes = config.redemptionCodes
    val used = config.usedCodesForCurrentServer()

    fun fetch() {
        onFetching(true)
        result = null
        scope.launch {
            result = try {
                val server = current.redemptionServer
                val latest = RedemptionCodeList.latest(context, server)
                current.applyFetchedCodes(server, latest, actions.applyConfig)
            } catch (error: CancellationException) {
                throw error
            } catch (error: Exception) {
                RedemptionFetchResult(0, failed = true)
            } finally {
                onFetching(false)
            }
        }
    }

    PanelCard(padding = PaddingValues(0.dp)) {
        Column(Modifier.padding(start = 16.dp, end = 16.dp, top = 16.dp)) {
            OutlinedButton(::fetch, Modifier.fillMaxWidth().heightIn(min = 48.dp), enabled = enabled && !fetching) {
                if (fetching) {
                    CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                } else {
                    Icon(M7Icons.Download, null, Modifier.size(18.dp))
                }
                Spacer(Modifier.width(8.dp))
                Text(tr(if (fetching) R.string.redeem_fetching else R.string.redeem_fetch))
            }
            result?.let { Notice(it.level, fetchText(it), Modifier.padding(top = 8.dp)) }
        }
        SettingRow(
            tr(R.string.redeem_codes), icon = M7Icons.Ticket,
            value = if (codes.isEmpty()) tr(R.string.redeem_codes_none) else tr(R.string.redeem_codes_count, codes.size),
            summary = if (codes.isEmpty()) tr(R.string.redeem_codes_summary) else codes.joinToString(tr(R.string.list_separator)),
            summaryMaxLines = 2, enabled = enabled && !fetching, onClick = { dialog = CodesDialog.EDIT },
        )
        SettingRow(
            tr(R.string.redeem_used),
            value = if (used.isEmpty()) tr(R.string.redeem_used_none) else tr(R.string.redeem_codes_count, used.size),
            summary = tr(R.string.redeem_used_summary),
            enabled = enabled, onClick = if (used.isEmpty()) null else ({ dialog = CodesDialog.USED }),
        )
        NoteText(tr(R.string.redeem_note))
    }

    fun close() {
        dialog = null
    }
    when (dialog.takeIf { enabled }) {
        CodesDialog.EDIT -> EditCodesDialog(
            codes,
            onConfirm = {
                actions.updateConfig(current.copy(redemptionCodes = it))
                close()
            },
            onDismiss = ::close,
        )
        CodesDialog.USED -> UsedCodesDialog(used, onClear = { dialog = CodesDialog.CLEAR }, onDismiss = ::close)
        CodesDialog.CLEAR -> ConfirmDialog(
            tr(R.string.redeem_clear_title), tr(R.string.redeem_clear_body),
            onConfirm = {
                actions.updateConfig(current.withoutCurrentServerUsedCodes())
                close()
            },
            onDismiss = { dialog = CodesDialog.USED },
        )
        null -> {}
    }
}

@Composable
private fun fetchText(result: RedemptionFetchResult): String {
    if (result.level == NoticeLevel.ERROR) return tr(R.string.redeem_fetch_failed)
    val text = if (result.added > 0) tr(R.string.redeem_fetch_added, result.added) else tr(R.string.redeem_fetch_none)
    return if (result.bundled) tr(R.string.redeem_fetch_bundled, text) else text
}

/** 已使用的兑换码，最近的在前，可以长按复制，也可以清空。 */
@Composable
private fun UsedCodesDialog(used: List<String>, onClear: () -> Unit, onDismiss: () -> Unit) {
    AlertDialog(
        onDismissRequest = onDismiss,
        confirmButton = { TextButton(onClick = onDismiss) { Text(tr(R.string.done)) } },
        dismissButton = {
            TextButton(onClick = onClear) { Text(tr(R.string.redeem_clear_used), color = MaterialTheme.colorScheme.error) }
        },
        title = { Text(tr(R.string.redeem_used)) },
        text = {
            SelectionContainer {
                Column(Modifier.heightIn(max = 360.dp).verticalScroll(rememberScrollState())) {
                    for (code in used.asReversed()) {
                        Text(code, Modifier.padding(vertical = 4.dp), style = MaterialTheme.typography.bodyLarge)
                    }
                }
            }
        },
    )
}

/** 多行填写兑换码，下方实时显示整理后识别到几个，确定后才写回。 */
@Composable
private fun EditCodesDialog(initial: List<String>, onConfirm: (List<String>) -> Unit, onDismiss: () -> Unit) {
    var text by rememberSaveable { mutableStateOf(initial.joinToString("\n")) }
    val codes = parseRedemptionCodes(text)
    AlertDialog(
        onDismissRequest = onDismiss,
        confirmButton = { TextButton(onClick = { onConfirm(codes) }) { Text(tr(R.string.confirm)) } },
        dismissButton = { TextButton(onClick = onDismiss) { Text(tr(R.string.cancel)) } },
        title = { Text(tr(R.string.redeem_codes)) },
        text = {
            Column {
                OutlinedTextField(
                    text, { text = it }, Modifier.fillMaxWidth(),
                    placeholder = { Text(tr(R.string.redeem_codes_placeholder)) }, minLines = 4, maxLines = 8,
                )
                Text(
                    tr(R.string.redeem_codes_found, codes.size, TaskConfig.MAX_CODES), Modifier.padding(top = 8.dp),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
        },
    )
}
