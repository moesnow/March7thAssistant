package top.m7a.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import top.m7a.GameState
import top.m7a.R
import top.m7a.ServiceState
import top.m7a.StepResult
import top.m7a.StepStatus
import top.m7a.TaskPhase
import top.m7a.TaskState
import top.m7a.label

@Composable
internal fun StatusScreen(state: TaskState, lastLog: String?, navigator: Navigator) {
    Column(Modifier.fillMaxSize()) {
        SubPageBar(tr(R.string.status_title), navigator.back)
        Column(
            Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(start = 16.dp, end = 16.dp, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            PanelCard {
                val result = state.runNotice
                Row(verticalAlignment = Alignment.CenterVertically) {
                    IconBadge(state.runTask?.icon ?: M7Icons.Tasks)
                    Spacer(Modifier.width(12.dp))
                    Column(Modifier.weight(1f)) {
                        Text(
                            tr(R.string.status_current_task),
                            style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                        Text(tr(state.runTaskTitle), style = MaterialTheme.typography.titleMedium)
                    }
                    if (result != null) {
                        StatusPill(result)
                    } else {
                        val tone = when (state.phase) {
                            TaskPhase.IDLE -> Tone.NEUTRAL
                            TaskPhase.STOPPING -> NoticeEvent.IN_PROGRESS.level.tone
                            else -> Tone.ACTIVE
                        }
                        StatusPill(tr(state.phase.label), tone)
                    }
                }
                Spacer(Modifier.height(18.dp))
                Timeline(state, result)
            }

            // 多账号轮转进行中时另列每个账号的进度；未启动多账号时不显示这一块，页面保持原样。
            state.rotation?.let { rotation ->
                SectionLabel(tr(R.string.status_rotation))
                PanelCard {
                    Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
                        rotation.planned.forEachIndexed { index, planned ->
                            val finished = rotation.results.getOrNull(index)
                            val row = finished ?: planned
                            val current = index + 1 == rotation.current
                            StepResultRow(
                                StepResult(
                                    step = null,
                                    name = row.name,
                                    status = when {
                                        finished == null && current -> StepStatus.RUNNING
                                        finished == null -> StepStatus.PENDING
                                        row.result == "success" -> StepStatus.DONE
                                        row.result == "stopped" -> StepStatus.STOPPED
                                        row.result == "not_run" -> StepStatus.PENDING
                                        else -> StepStatus.FAILED
                                    },
                                    client = row.client,
                                ),
                                detailOverride = if (current && state.switchingAccount) {
                                    tr(R.string.phase_switching)
                                } else null,
                            )
                        }
                    }
                }
            }

            SectionLabel(tr(R.string.status_where))
            PanelCard {
                ScreensDiagram(state)
                Spacer(Modifier.height(14.dp))
                val gameNotice = state.gameNoticeText
                if (gameNotice != null) {
                    Notice(state.gameNoticeLevel, tr(gameNotice))
                } else {
                    BodyText(tr(whereCaption(state)))
                }
            }

            SectionLabel(tr(R.string.status_details))
            // 关屏状态在下方有独立的一行。
            val degraded = state.degradedNotices(includePanel = false)
            if (degraded.isNotEmpty()) {
                Notice(NoticeEvent.DEGRADED.level, degraded.map { tr(it) }.joinToString("\n"))
            }
            PanelCard(padding = PaddingValues(0.dp)) {
                val serviceLevel = state.service.noticeLevel
                SettingRow(
                    tr(R.string.status_service),
                    icon = M7Icons.Service,
                    iconTone = serviceLevel.tone,
                    summary = tr(state.service.detail),
                    trailing = { StatusPill(tr(state.service.label), serviceLevel.tone, indicator = serviceLevel.icon) },
                )
                RowDivider()
                val display = state.displayId
                val displayLevel = if (display != null) NoticeEvent.COMPLETED.level else NoticeLevel.INFO
                SettingRow(
                    tr(R.string.status_display),
                    icon = M7Icons.Display,
                    iconTone = displayLevel.tone,
                    summary = if (display != null) tr(R.string.status_display_detail, display) else tr(R.string.status_display_none),
                    trailing = {
                        StatusPill(
                            tr(if (display != null) R.string.status_display_on else R.string.status_display_off),
                            displayLevel.tone, indicator = displayLevel.icon,
                        )
                    },
                )
                RowDivider()
                val gameLevel = state.gameNoticeLevel
                SettingRow(
                    tr(R.string.status_game),
                    icon = M7Icons.Game,
                    iconTone = gameLevel.tone,
                    summary = gameLocation(state),
                    trailing = { StatusPill(tr(state.game.label), gameLevel.tone, indicator = gameLevel.icon) },
                )
                RowDivider()
                val panelLevel = when {
                    state.panelFallback -> NoticeEvent.DEGRADED.level
                    state.panelOff -> NoticeEvent.COMPLETED.level
                    else -> NoticeLevel.INFO
                }
                SettingRow(
                    tr(R.string.status_panel),
                    icon = if (state.panelOff) M7Icons.ScreenOff else M7Icons.Phone,
                    iconTone = panelLevel.tone,
                    summary = tr(
                        when {
                            state.panelFallback -> R.string.status_panel_fallback_detail
                            state.panelOff -> R.string.status_panel_off_detail
                            else -> R.string.status_panel_on_detail
                        }
                    ),
                    trailing = {
                        StatusPill(tr(panelLabel(state)), panelLevel.tone, indicator = panelLevel.icon)
                    },
                )
                RowDivider()
                val permissionLevel = state.permissionLevel
                SettingRow(
                    tr(R.string.home_permission),
                    icon = M7Icons.Shield,
                    iconTone = permissionLevel.tone,
                    summary = tr(rootPermissionHint(state.privilege, state.permission) ?: state.privilege.title),
                    onClick = { navigator.open(SubPage.GUIDE) },
                    trailing = {
                        StatusPill(
                            tr(permissionLabel(state.privilege, state.permission)),
                            permissionLevel.tone, indicator = permissionLevel.icon,
                        )
                    },
                )
            }

            if (lastLog != null) {
                PanelCard(padding = PaddingValues(0.dp)) {
                    SettingRow(
                        tr(R.string.home_latest_log),
                        icon = M7Icons.Logs,
                        iconTone = Tone.NEUTRAL,
                        summary = lastLog,
                        summaryMaxLines = 3,
                        onClick = { navigator.openTab(Tab.LOGS) },
                    )
                }
            }
        }
    }
}

private val ServiceState.detail: Int
    get() = when (this) {
        ServiceState.IDLE -> R.string.service_idle_detail
        ServiceState.RECOVERING -> R.string.service_recovering_detail
        ServiceState.STARTING -> R.string.service_starting_detail
        ServiceState.CONNECTED -> R.string.service_connected_detail
        ServiceState.CLEANING -> R.string.service_cleaning_detail
    }

private fun panelLabel(state: TaskState): Int = when {
    state.panelFallback -> R.string.status_panel_fallback
    state.panelOff -> R.string.status_panel_off
    else -> R.string.status_panel_on
}

private fun onVirtual(state: TaskState) = state.gameDisplayId != null && state.gameDisplayId == state.displayId
private fun onPhysical(state: TaskState) = state.gameDisplayId == 0

@Composable
private fun gameLocation(state: TaskState): String {
    val id = state.gameDisplayId
    return when {
        id == null -> tr(R.string.status_game_nowhere)
        onVirtual(state) -> tr(R.string.status_game_virtual, id)
        id == 0 -> tr(R.string.status_game_physical)
        else -> tr(R.string.status_game_other, id)
    }
}

internal fun whereCaption(state: TaskState): Int = when {
    state.phase == TaskPhase.STOPPING -> R.string.home_stopping_detail
    state.phase == TaskPhase.CLEANING -> R.string.home_cleaning_detail
    state.showGameNotice && state.game == GameState.FLASHING -> R.string.game_flashing_detail
    state.showGameNotice && state.game == GameState.RETURNING -> R.string.home_returning_detail
    onVirtual(state) && state.panelOff -> R.string.status_where_virtual_panel_off
    onVirtual(state) -> R.string.status_where_virtual
    state.displayId != null -> R.string.status_where_waiting
    else -> R.string.status_where_idle
}

/** 关掉面板的手机屏幕，深浅主题下都画成黑屏。 */
private val PanelOffColor = Color(0xFF0E0C10)

/** 手机屏幕和后台虚拟屏并排画出来，「游戏」标记落在它当前所在的那一块。 */
@Composable
private fun ScreensDiagram(state: TaskState) {
    val scheme = MaterialTheme.colorScheme
    val hasDisplay = state.displayId != null
    val physical = onPhysical(state)
    val virtual = onVirtual(state)
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.Bottom, horizontalArrangement = Arrangement.Center) {
        ScreenBox(
            width = 62.dp, height = 110.dp, corner = 12.dp,
            label = tr(R.string.status_screen_physical),
            caption = tr(panelLabel(state)),
            active = true, dimmed = state.panelOff, game = physical,
        )
        Column(Modifier.padding(horizontal = 10.dp).padding(bottom = 64.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            Icon(
                M7Icons.ArrowBack, null,
                Modifier.size(22.dp).rotate(180f).alpha(if (physical) 1f else 0.25f),
                tint = if (physical) scheme.primary else scheme.outline,
            )
        }
        ScreenBox(
            width = 150.dp, height = 84.dp, corner = 10.dp,
            label = tr(R.string.status_screen_virtual),
            caption = state.displayId?.let { tr(R.string.status_display_id, it) } ?: tr(R.string.status_display_off),
            active = hasDisplay, dimmed = false, game = virtual,
        )
    }
}

@Composable
private fun ScreenBox(width: Dp, height: Dp, corner: Dp, label: String, caption: String, active: Boolean, dimmed: Boolean, game: Boolean) {
    val scheme = MaterialTheme.colorScheme
    val shape = RoundedCornerShape(corner)
    Column(horizontalAlignment = Alignment.CenterHorizontally) {
        Box(
            Modifier
                .size(width, height)
                .alpha(if (active) 1f else 0.45f)
                .clip(shape)
                .background(if (dimmed) PanelOffColor else if (game) scheme.primaryContainer else scheme.surfaceContainerHigh)
                .border(2.dp, if (game) scheme.primary else scheme.outline.copy(alpha = 0.6f), shape),
            contentAlignment = Alignment.Center,
        ) {
            if (game) {
                Column(horizontalAlignment = Alignment.CenterHorizontally) {
                    Box(Modifier.size(32.dp).clip(CircleShape).background(scheme.primary), contentAlignment = Alignment.Center) {
                        Icon(M7Icons.Game, null, Modifier.size(20.dp), tint = scheme.onPrimary)
                    }
                    Text(
                        tr(R.string.status_game), Modifier.padding(top = 2.dp),
                        style = MaterialTheme.typography.labelSmall,
                        color = if (dimmed) Color.White else scheme.onPrimaryContainer,
                    )
                }
            }
        }
        Spacer(Modifier.height(8.dp))
        Text(label, style = MaterialTheme.typography.labelLarge, textAlign = TextAlign.Center)
        Text(caption, style = MaterialTheme.typography.bodySmall, color = scheme.onSurfaceVariant, textAlign = TextAlign.Center)
    }
}

@Composable
private fun Timeline(state: TaskState, result: RunNotice?) {
    val current = when (state.phase) {
        TaskPhase.PREPARING -> 0
        TaskPhase.WAITING_FOR_GAME -> 1
        TaskPhase.RUNNING -> 2
        TaskPhase.STOPPING, TaskPhase.CLEANING -> 3
        TaskPhase.SUCCEEDED -> 4
        else -> -1
    }
    val steps = listOf(
        R.string.phase_preparing_short to R.string.timeline_prepare,
        R.string.step_game to R.string.timeline_game,
        R.string.step_task to R.string.timeline_task,
        R.string.phase_cleaning_short to R.string.timeline_cleanup,
    )
    steps.forEachIndexed { index, (title, detail) ->
        val step = when {
            current < 0 -> StepState.PENDING
            index < current -> StepState.DONE
            index == current -> StepState.CURRENT
            else -> StepState.PENDING
        }
        StepItem(index + 1, tr(title), step) {
            BodyText(
                when {
                    index == 3 && state.phase == TaskPhase.STOPPING -> tr(R.string.home_stopping_detail)
                    index == 2 -> state.runTask?.let { tr(detail, tr(it.title)) } ?: tr(R.string.status_unknown_task)
                    else -> tr(detail)
                }
            )
            // 本轮各步骤及状态列在「执行任务」下面。
            if (index == 2 && state.steps.isNotEmpty()) {
                Column(Modifier.padding(top = 6.dp)) {
                    StepList(state.steps, running = state.runActive)
                }
            }
        }
    }
    val title = when (result) {
        null -> R.string.timeline_result
        RunNotice.PARTIAL -> result.pill
        RunNotice.FAILED, RunNotice.HANDOFF -> errorInfo(
            state.noticeCode, shizukuStopped = state.shizukuStopped, shizukuStopRisk = state.shizukuStopRisk,
        )?.title ?: R.string.phase_failed
        else -> state.phase.label
    }
    val marker = if (result == null) StepState.PENDING else StepState.Result(result.level)
    StepItem(5, tr(title), marker, last = true) {
        when (state.phase) {
            TaskPhase.SUCCEEDED -> state.summary?.let { BodyText(it) }
            TaskPhase.FAILED -> BodyText(
                when {
                    result == RunNotice.HANDOFF -> errorInfo(state.noticeCode)!!.adviceText()
                    state.failedStepCount > 0 -> tr(R.string.home_partial, state.failedStepCount)
                    else -> tr(R.string.timeline_failed_detail)
                }
            )
            TaskPhase.STOPPED -> BodyText(tr(R.string.home_stopped_detail))
            else -> Unit
        }
    }
}
