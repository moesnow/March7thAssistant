package top.m7a.ui

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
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
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import top.m7a.R
import top.m7a.TaskState

/** 三种运行方式并排列出，讲清要不要授权、游戏在哪里运行。网页版排第一，新用户一眼就能看到免授权这条路。 */
@Composable
internal fun RunModeOptions(state: TaskState, actions: AppActions, modifier: Modifier = Modifier) {
    val current = state.config.runChoice
    Column(modifier.selectableGroup(), verticalArrangement = Arrangement.spacedBy(12.dp)) {
        for (choice in RunChoice.entries) {
            RunModeCard(choice, choice == current, enabled = !state.busy) { selectRunChoice(state.config, choice, actions) }
        }
    }
}

/** 整张卡片可点，语义是单选。 */
@Composable
private fun RunModeCard(choice: RunChoice, selected: Boolean, enabled: Boolean, onSelect: () -> Unit) {
    val scheme = MaterialTheme.colorScheme
    val shape = MaterialTheme.shapes.large
    Surface(
        Modifier
            .fillMaxWidth()
            .clip(shape)
            .selectable(selected = selected, enabled = enabled, role = Role.RadioButton, onClick = onSelect),
        shape = shape,
        color = LocalBrand.current.card,
        border = if (selected) BorderStroke(2.dp, scheme.primary) else BorderStroke(1.dp, scheme.outlineVariant),
    ) {
        Row(Modifier.padding(start = 4.dp, end = 16.dp, top = 12.dp, bottom = 14.dp)) {
            RadioButton(selected, onClick = null, Modifier.padding(horizontal = 10.dp, vertical = 2.dp), enabled = enabled)
            Column(Modifier.weight(1f)) {
                Row(Modifier.padding(top = 2.dp), verticalAlignment = Alignment.CenterVertically) {
                    Icon(choice.icon, null, Modifier.size(20.dp), tint = if (selected) scheme.primary else scheme.onSurfaceVariant)
                    Spacer(Modifier.width(8.dp))
                    Text(tr(choice.title), style = MaterialTheme.typography.titleMedium)
                }
                FlowRow(
                    Modifier.padding(top = 8.dp),
                    horizontalArrangement = Arrangement.spacedBy(6.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp),
                ) {
                    for ((tag, highlight) in choice.tags) ModeTag(tr(tag), highlight)
                }
                Text(
                    tr(choice.detail),
                    Modifier.padding(top = 8.dp),
                    style = MaterialTheme.typography.bodySmall,
                    color = scheme.onSurfaceVariant,
                )
            }
        }
    }
}

/** 运行方式页：三选一，下面是所选方式还差什么。 */
@Composable
internal fun RunModeScreen(state: TaskState, device: DeviceInfo, actions: AppActions, navigator: Navigator) {
    Column(Modifier.fillMaxSize()) {
        SubPageBar(tr(R.string.run_mode), navigator.back)
        Column(
            Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(start = 16.dp, end = 16.dp, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            BodyText(tr(R.string.run_mode_intro), Modifier.padding(horizontal = 4.dp))
            if (state.busy) {
                Notice(NoticeLevel.WARNING, tr(R.string.run_mode_locked))
            }
            RunModeOptions(state, actions)
            when (state.config.runChoice) {
                RunChoice.WEB -> {
                    PanelCard(padding = PaddingValues(0.dp)) {
                        WebViewRow(state, actions)
                        RowDivider()
                        WebAccountRow(state, device.webLoginRemembered, navigator)
                    }
                    if (webSetup(state, device.webLoginRemembered) == WebSetup.VERSION_LOW) {
                        WebViewUpdateCard(state, actions)
                    }
                }
                else -> PanelCard(padding = PaddingValues(0.dp)) {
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
                    RowDivider()
                    val client = state.config.gameClient
                    SettingRow(
                        tr(R.string.run_mode_client_row),
                        icon = M7Icons.Game,
                        iconTone = if (client in state.installedClients) NoticeEvent.COMPLETED.level.tone else NoticeLevel.WARNING.tone,
                        summary = tr(
                            R.string.game_client_summary, tr(client.label),
                            tr(if (client in state.installedClients) R.string.client_installed else R.string.client_not_installed),
                        ),
                        onClick = { navigator.openTab(Tab.SETTINGS) },
                    )
                }
            }
        }
    }
}
