package top.m7a.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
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
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.selection.selectableGroup
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import top.m7a.R
import top.m7a.TaskState

/** 手机上装的游戏，按界面顺序。 */
private val appChoices = GameChoice.entries.filter { it.client != null }

/**
 * 首页折叠后还显示的手机游戏：装了的和当前选中的。其余的没装，收进「另外 N 个手机上没有找到」。
 * 一个都没装时全部折叠，只剩网页版摆在上面。
 */
internal fun visibleAppChoices(state: TaskState): List<GameChoice> =
    appChoices.filter { it.installed(state) == true || it == state.config.gameChoice }

/**
 * 「用哪个游戏」的选项，一次选定运行方式和客户端。网页版一组、手机上装的游戏一组，分组标题写清要不要授权。
 * compact 用在首页：一张卡片装下，网页版只留一句说明，手机上没装的游戏折叠起来，点「展开」再显示。
 */
@Composable
internal fun GameChoiceOptions(state: TaskState, actions: AppActions, modifier: Modifier = Modifier, compact: Boolean = false) {
    val select = { choice: GameChoice -> selectGameChoice(state.config, choice, actions) }
    if (compact) {
        var expanded by rememberSaveable { mutableStateOf(false) }
        val visible = visibleAppChoices(state)
        val hidden = appChoices.size - visible.size
        PanelCard(modifier.selectableGroup(), padding = PaddingValues(0.dp)) {
            GameOptionRow(GameChoice.WEB, state, compact = true, onSelect = select)
            RowDivider()
            Row(Modifier.padding(start = 16.dp, end = 16.dp, top = 10.dp, bottom = 2.dp), verticalAlignment = Alignment.CenterVertically) {
                Icon(M7Icons.Shield, null, Modifier.size(14.dp), tint = MaterialTheme.colorScheme.onSurfaceVariant)
                Spacer(Modifier.width(6.dp))
                Text(
                    tr(R.string.game_choice_apps_header),
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            for (choice in if (expanded) appChoices else visible) {
                GameOptionRow(choice, state, compact = true, onSelect = select)
            }
            if (hidden > 0) {
                RowDivider()
                FoldRow(expanded, hidden) { expanded = !expanded }
            }
        }
    } else {
        Column(modifier.selectableGroup(), verticalArrangement = Arrangement.spacedBy(12.dp)) {
            SectionLabel(tr(R.string.game_choice_no_grant))
            PanelCard(padding = PaddingValues(0.dp)) {
                GameOptionRow(GameChoice.WEB, state, compact = false, onSelect = select)
            }
            Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                SectionLabel(tr(R.string.game_choice_apps))
                Text(
                    tr(R.string.game_choice_apps_hint),
                    Modifier.padding(horizontal = 4.dp),
                    style = MaterialTheme.typography.labelMedium,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            PanelCard(padding = PaddingValues(0.dp)) {
                appChoices.forEachIndexed { index, choice ->
                    if (index > 0) RowDivider()
                    GameOptionRow(choice, state, compact = false, onSelect = select)
                }
            }
        }
    }
}

/** 一个选项：整行可点，语义是单选。手机上的游戏在右侧写装没装，没装的颜色淡一些，但仍然可以选。 */
@Composable
private fun GameOptionRow(choice: GameChoice, state: TaskState, compact: Boolean, onSelect: (GameChoice) -> Unit) {
    val scheme = MaterialTheme.colorScheme
    val selected = choice == state.config.gameChoice
    val enabled = !state.busy
    val installed = choice.installed(state)
    val faded = Modifier.alpha(if (installed == false) 0.62f else 1f)
    Row(
        Modifier
            .fillMaxWidth()
            .selectable(selected = selected, enabled = enabled, role = Role.RadioButton, onClick = { onSelect(choice) })
            .background(if (selected) scheme.primary.copy(alpha = 0.06f) else Color.Transparent)
            .heightIn(min = 52.dp)
            .padding(start = 4.dp, end = 16.dp, top = 12.dp, bottom = 12.dp),
    ) {
        RadioButton(selected, onClick = null, Modifier.padding(horizontal = 10.dp, vertical = 2.dp), enabled = enabled)
        Icon(
            choice.icon, null, faded.padding(top = 2.dp).size(20.dp),
            tint = if (selected) scheme.primary else scheme.onSurfaceVariant,
        )
        Spacer(Modifier.width(10.dp))
        Column(Modifier.weight(1f)) {
            FlowRow(
                faded,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                Text(
                    tr(choice.title),
                    Modifier.align(Alignment.CenterVertically),
                    style = MaterialTheme.typography.titleMedium,
                )
                if (compact && choice == GameChoice.WEB) {
                    ModeTag(tr(R.string.run_mode_tag_no_grant), highlight = true, Modifier.align(Alignment.CenterVertically))
                    ModeTag(tr(R.string.run_mode_tag_more_tasks), highlight = true, Modifier.align(Alignment.CenterVertically))
                }
            }
            val tags = if (compact) emptyList() else choice.tags
            if (tags.isNotEmpty()) {
                FlowRow(
                    Modifier.padding(top = 6.dp),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    for ((tag, highlight) in tags) ModeTag(tr(tag), highlight)
                }
            }
            val detail = if (compact && choice == GameChoice.WEB) R.string.game_choice_web_short else choice.detail
            if (detail != null) {
                Text(
                    tr(detail),
                    Modifier.padding(top = 4.dp),
                    style = MaterialTheme.typography.bodySmall,
                    color = scheme.onSurfaceVariant,
                )
            }
        }
        if (installed != null) {
            Spacer(Modifier.width(8.dp))
            InstalledLabel(installed, Modifier.padding(top = 3.dp))
        }
    }
}

@Composable
private fun InstalledLabel(installed: Boolean, modifier: Modifier = Modifier) {
    if (installed) {
        val color = Tone.SUCCESS.colors().accent
        Row(modifier, verticalAlignment = Alignment.CenterVertically) {
            Icon(M7Icons.CheckCircle, null, Modifier.size(14.dp), tint = color)
            Spacer(Modifier.width(3.dp))
            Text(tr(R.string.client_installed), style = MaterialTheme.typography.labelMedium, color = color)
        }
    } else {
        Text(
            tr(R.string.client_not_installed), modifier,
            style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.outline,
        )
    }
}

/** 首页折叠没装的游戏：收起时写还有几个没找到，点一下展开；展开后同一处收起。 */
@Composable
private fun FoldRow(expanded: Boolean, hidden: Int, onToggle: () -> Unit) {
    val scheme = MaterialTheme.colorScheme
    Row(
        Modifier
            .fillMaxWidth()
            .clickable(role = Role.Button, onClick = onToggle)
            .heightIn(min = 48.dp)
            .padding(horizontal = 16.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            if (expanded) "" else tr(R.string.game_choice_more, hidden),
            Modifier.weight(1f),
            style = MaterialTheme.typography.bodySmall,
            color = scheme.onSurfaceVariant,
        )
        Text(
            tr(if (expanded) R.string.game_choice_collapse else R.string.game_choice_expand),
            style = MaterialTheme.typography.labelLarge,
            color = scheme.primary,
        )
        Icon(if (expanded) M7Icons.ExpandLess else M7Icons.ExpandMore, null, Modifier.size(20.dp), tint = scheme.primary)
    }
}

/** 「用哪个游戏」页：五选一，下面是所选的游戏开始前还要准备什么。 */
@Composable
internal fun GameChoiceScreen(state: TaskState, device: DeviceInfo, actions: AppActions, navigator: Navigator) {
    Column(Modifier.fillMaxSize()) {
        SubPageBar(tr(R.string.game_choice), navigator.back)
        Column(
            Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(start = 16.dp, end = 16.dp, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            BodyText(tr(R.string.game_choice_intro), Modifier.padding(horizontal = 4.dp))
            if (state.busy) {
                Notice(NoticeLevel.WARNING, tr(R.string.run_mode_locked))
            }
            GameChoiceOptions(state, actions)
            SectionLabel(tr(R.string.game_choice_check))
            if (state.config.gameChoice == GameChoice.WEB) {
                PanelCard(padding = PaddingValues(0.dp)) {
                    WebViewRow(state, actions)
                    RowDivider()
                    WebAccountRow(state, device.webLoginRemembered, actions, navigator)
                }
                if (webSetup(state, device.webLoginRemembered) == WebSetup.VERSION_LOW) {
                    WebViewUpdateCard(state, actions)
                }
            } else {
                PanelCard(padding = PaddingValues(0.dp)) {
                    SettingRow(
                        tr(R.string.home_permission),
                        icon = M7Icons.Shield,
                        iconTone = state.permissionLevel.tone,
                        summary = tr(
                            R.string.settings_permission_summary,
                            tr(state.privilege.title), tr(permissionLabel(state.privilege, state.permission)),
                        ),
                        onClick = { navigator.open(SubPage.GUIDE) },
                    )
                }
            }
        }
    }
}
