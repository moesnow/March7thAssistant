package top.m7a.ui

import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Checkbox
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import top.m7a.Catalog
import top.m7a.CatalogItem
import top.m7a.ChallengeMember
import top.m7a.R
import top.m7a.TaskConfig
import top.m7a.TaskState

/** 角色列表里「让这个位置空出来」那一项的 id，不会和角色键重名。 */
private const val REMOVE = ""

/**
 * 编辑一支队伍：按出场顺序 1～4 人，每人一个秘技选项。逐光捡金还能和另外两队交换。
 * 每改一次就保存，和其他设置一样。
 */
@Composable
internal fun TeamScreen(arg: String?, state: TaskState, catalog: () -> Catalog, actions: AppActions, navigator: Navigator) {
    val slot = TeamSlot.parse(arg) ?: TeamSlot.MEMORY
    val config = state.config
    val enabled = !state.busy
    val team = config.team(slot)
    var picking by rememberSaveable { mutableStateOf<Int?>(null) }
    fun save(next: List<ChallengeMember>) {
        if (next != team) actions.updateConfig(config.withTeam(slot, next))
    }
    val title = slot.mode?.let { tr(R.string.team_page_title, tr(it.title), teamLabel(slot.index)) } ?: tr(R.string.option_memory_one_team)

    Column(Modifier.fillMaxSize()) {
        SubPageBar(title, navigator.back)
        Column(
            Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(start = 16.dp, end = 16.dp, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            if (!enabled) {
                Notice(NoticeLevel.WARNING, tr(R.string.tasks_locked))
            }
            BodyText(tr(if (slot.mode == null) R.string.team_intro_memory_one else R.string.team_intro))
            if (team == slot.example) {
                Notice(NoticeLevel.WARNING, tr(R.string.team_example_notice))
            }
            PanelCard(padding = PaddingValues(0.dp)) {
                team.forEachIndexed { index, member ->
                    if (index > 0) RowDivider()
                    MemberRow(
                        index, member.key, characterName(member.key, catalog()), member.technique, enabled,
                        onPick = { picking = index },
                        onTechnique = { save(team.withTechnique(index, it)) },
                    )
                }
                if (team.size < TaskConfig.MAX_CHALLENGE_TEAM_SIZE) {
                    RowDivider()
                    TextButton(
                        { picking = team.size },
                        Modifier.padding(horizontal = 8.dp, vertical = 4.dp).heightIn(min = 48.dp),
                        enabled = enabled,
                    ) {
                        Icon(M7Icons.Add, null, Modifier.size(18.dp))
                        Spacer(Modifier.width(6.dp))
                        Text(tr(R.string.team_add_member))
                    }
                }
            }
            val mode = slot.mode
            if (mode != null) {
                SectionHeader(tr(R.string.team_swap_title))
                PanelCard(padding = PaddingValues(0.dp)) {
                    val others = (1..3).filter { it != slot.index }
                    others.forEachIndexed { position, index ->
                        if (position > 0) RowDivider()
                        val other = TeamSlot(mode, index)
                        val otherTeam = config.team(other)
                        SettingRow(
                            tr(R.string.team_swap, teamLabel(index)),
                            enabled = enabled,
                            onClick = { actions.updateConfig(config.withTeam(slot, otherTeam).withTeam(other, team)) },
                            media = { TeamPreview(otherTeam, catalog(), avatarSize = 32.dp, secondary = true) },
                        )
                    }
                }
            }
        }
    }

    picking?.takeIf { enabled }?.let { position ->
        val partner = slot.partner
        val partnerTeam = partner?.let { config.team(it) }.orEmpty()
        val choices = mutableListOf<CatalogItem>()
        if (position < team.size && team.size > 1) {
            choices += CatalogItem(REMOVE, tr(R.string.team_remove_member))
        }
        for (character in catalog().characters) {
            val at = team.indexOfFirst { it.key == character.id }
            val withPartner = partner != null && partnerTeam.any { it.key == character.id }
            val detail = when {
                at >= 0 -> tr(R.string.team_member_at, at + 1)
                withPartner -> tr(R.string.team_member_in, teamLabel(partner!!.index))
                else -> null
            }
            choices += CatalogItem(character.id, character.title, detail, enabled = at == position || (at < 0 && !withPartner))
        }
        ChoiceDialog(
            tr(R.string.team_pick_title, position + 1),
            choices,
            team.getOrNull(position)?.key,
            onSelect = { id ->
                save(if (id == REMOVE) team.withoutMember(position) else team.withMember(position, id))
                picking = null
            },
            onDismiss = { picking = null },
            searchable = true,
            searchHint = tr(R.string.option_supports_search),
            leading = { choice ->
                if (choice.id == REMOVE) AvatarIcon(M7Icons.Remove) else CharacterAvatar(choice.id, choice.title)
            },
        )
    }
}

/** 一个位置：角色头像和名字（点开换人）、几号位，右边是秘技选项。 */
@Composable
private fun MemberRow(
    index: Int,
    key: String,
    name: String,
    technique: Int,
    enabled: Boolean,
    onPick: () -> Unit,
    onTechnique: (Int) -> Unit,
) {
    val scheme = MaterialTheme.colorScheme
    var menu by remember { mutableStateOf(false) }
    Row(
        Modifier.fillMaxWidth().heightIn(min = 64.dp).padding(start = 8.dp, end = 12.dp, top = 6.dp, bottom = 6.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Row(
            Modifier.weight(1f).clip(MaterialTheme.shapes.small)
                .clickable(enabled, onClickLabel = tr(R.string.team_change_member), role = Role.Button, onClick = onPick)
                .heightIn(min = 60.dp).padding(horizontal = 8.dp, vertical = 6.dp)
                .alpha(if (enabled) 1f else 0.5f),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            CharacterAvatar(key, name, size = 44.dp)
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                FlowRow {
                    for (part in nameParts(name)) {
                        Text(part, style = MaterialTheme.typography.titleMedium)
                    }
                }
                Text(
                    tr(R.string.team_position, index + 1),
                    style = MaterialTheme.typography.labelMedium, color = scheme.onSurfaceVariant,
                )
            }
            Icon(M7Icons.ChevronRight, null, tint = scheme.outline)
        }
        Spacer(Modifier.width(8.dp))
        Box {
            // 按最长的「秘技 / 开怪」留宽，各行左边的箭头才对得齐。
            OutlinedButton(
                { menu = true }, Modifier.widthIn(min = 104.dp), enabled = enabled,
                contentPadding = PaddingValues(start = 12.dp, end = 6.dp),
            ) {
                Text(techniqueLabel(technique), style = MaterialTheme.typography.labelLarge, maxLines = 1)
                Icon(M7Icons.ExpandMore, null, Modifier.size(18.dp))
            }
            DropdownMenu(menu, { menu = false }) {
                for (value in TECHNIQUE_CHOICES) {
                    DropdownMenuItem(
                        text = { Text(techniqueLabel(value)) },
                        onClick = {
                            onTechnique(value)
                            menu = false
                        },
                        leadingIcon = {
                            if (value == technique) Icon(M7Icons.Check, null) else Spacer(Modifier.size(24.dp))
                        },
                    )
                }
            }
        }
    }
}

/** 差分宇宙「选择下一站」的站点优先级：数字越小越先选，不去的站点只在没有重抽次数时才会选。 */
@Composable
internal fun StationsScreen(state: TaskState, actions: AppActions, navigator: Navigator) {
    val config = state.config
    val enabled = !state.busy
    val custom = config.divergentStationPriorityEnable
    val update = actions.updateConfig
    val priority = TaskConfig.DIVERGENT_STATIONS.associateWith {
        config.divergentStationPriority[it] ?: TaskConfig.DEFAULT_DIVERGENT_STATION_PRIORITY.getValue(it)
    }
    Column(Modifier.fillMaxSize()) {
        SubPageBar(tr(R.string.divergent_stations), navigator.back)
        Column(
            Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(start = 16.dp, end = 16.dp, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            if (!enabled) {
                Notice(NoticeLevel.WARNING, tr(R.string.tasks_locked))
            }
            BodyText(tr(R.string.stations_intro))
            PanelCard(padding = PaddingValues(0.dp)) {
                SwitchRow(
                    tr(R.string.stations_custom), custom, { update(config.copy(divergentStationPriorityEnable = it)) },
                    summary = tr(R.string.stations_custom_summary), enabled = enabled,
                )
            }
            PanelCard(padding = PaddingValues(0.dp)) {
                val editable = enabled && custom
                Row(
                    Modifier.fillMaxWidth().padding(start = 16.dp, end = 4.dp, top = 12.dp, bottom = 4.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    val label = MaterialTheme.typography.labelMedium
                    val color = MaterialTheme.colorScheme.onSurfaceVariant
                    Text(tr(R.string.stations_column_station), Modifier.weight(1f), style = label, color = color)
                    Text(tr(R.string.stations_column_priority), Modifier.width(136.dp), style = label, color = color, textAlign = TextAlign.Center)
                    Text(tr(R.string.stations_column_off), Modifier.width(48.dp), style = label, color = color, textAlign = TextAlign.Center)
                }
                for (station in TaskConfig.DIVERGENT_STATIONS) {
                    RowDivider()
                    val off = station in config.divergentStationDisabled
                    Row(
                        Modifier.fillMaxWidth().heightIn(min = 56.dp).padding(start = 16.dp, end = 4.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        Text(
                            station, Modifier.weight(1f).alpha(if (editable) 1f else 0.5f),
                            style = MaterialTheme.typography.titleMedium,
                        )
                        Stepper(
                            priority.getValue(station), 1..TaskConfig.DIVERGENT_STATIONS.size,
                            { update(config.copy(divergentStationPriority = priority + (station to it))) },
                            station, Modifier.width(136.dp), enabled = editable && !off,
                        )
                        Checkbox(
                            off,
                            { checked ->
                                val rest = config.divergentStationDisabled - station
                                update(config.copy(divergentStationDisabled = if (checked) rest + station else rest))
                            },
                            enabled = editable,
                        )
                    }
                }
            }
            val changed = priority != TaskConfig.DEFAULT_DIVERGENT_STATION_PRIORITY || config.divergentStationDisabled.isNotEmpty()
            TextButton(
                {
                    update(
                        config.copy(
                            divergentStationPriority = TaskConfig.DEFAULT_DIVERGENT_STATION_PRIORITY,
                            divergentStationDisabled = emptyList(),
                        )
                    )
                },
                enabled = enabled && custom && changed,
            ) {
                Text(tr(R.string.stations_reset))
            }
        }
    }
}
