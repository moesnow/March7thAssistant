package top.m7a.ui

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.IntrinsicSize
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.FlowRow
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
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.TransformOrigin
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import top.m7a.CloudStage
import top.m7a.GameState
import top.m7a.GamePreviewSource
import top.m7a.PermissionState
import top.m7a.R
import top.m7a.ServiceState
import top.m7a.StepResult
import top.m7a.StepStatus
import top.m7a.TaskPhase
import top.m7a.TaskState
import top.m7a.idle
import top.m7a.plannedSteps
import top.m7a.progress
import java.time.LocalDate
import kotlinx.coroutines.launch

private class Headline(val pill: Int, val tone: Tone, val title: String, val detail: String, val art: Int)

/** 「有步骤失败」只在至少一步完成时算部分完成，全部失败沿用通用的失败标题。 */
private fun partial(state: TaskState) =
    state.errorCode == TASK_FAILED && state.steps.any { it.status == StepStatus.DONE }

private const val TASK_FAILED = "task_failed"

@Composable
private fun headline(state: TaskState): Headline {
    val task = tr(state.task.title)
    val error = errorInfo(state.errorCode)
    return when {
        state.service == ServiceState.RECOVERING -> Headline(
            R.string.pill_working, Tone.ACTIVE, tr(R.string.home_recovering), tr(R.string.home_recovering_detail), R.drawable.chibi_typing
        )
        state.phase == TaskPhase.PREPARING -> Headline(
            R.string.pill_running, Tone.ACTIVE, tr(R.string.phase_preparing), tr(R.string.home_preparing_detail), R.drawable.chibi_typing
        )
        state.phase == TaskPhase.WAITING_FOR_GAME && state.config.gameClient.cloud && state.game != GameState.MANUAL_LOGIN -> Headline(
            R.string.pill_running, Tone.ACTIVE,
            tr(if (state.cloudStage == CloudStage.QUEUE) R.string.home_cloud_queue else R.string.home_launching),
            cloudDetail(state), R.drawable.chibi_typing,
        )
        state.phase == TaskPhase.WAITING_FOR_GAME -> Headline(
            R.string.pill_running, Tone.ACTIVE, tr(R.string.home_launching),
            tr(
                when (state.game) {
                    GameState.FLASHING -> R.string.game_flashing_detail
                    GameState.RETURNING -> R.string.home_returning_detail
                    GameState.MANUAL_LOGIN -> R.string.home_manual_login_detail
                    else -> R.string.home_launching_detail
                }
            ),
            R.drawable.chibi_typing,
        )
        state.phase == TaskPhase.RUNNING -> {
            val detail = tr(if (state.game == GameState.FLASHING) R.string.game_flashing_detail else R.string.home_running_detail)
            val current = state.steps.progress()
            Headline(
                R.string.pill_running, Tone.ACTIVE, tr(R.string.home_running, task),
                if (current == null) detail else tr(R.string.home_running_step, stepName(current.step), current.number, current.total) + "\n" + detail,
                R.drawable.chibi_typing,
            )
        }
        state.phase == TaskPhase.STOPPING -> Headline(
            R.string.pill_working, Tone.WARNING, tr(R.string.phase_stopping), tr(R.string.home_stopping_detail), R.drawable.chibi_typing
        )
        state.phase == TaskPhase.CLEANING -> Headline(
            R.string.pill_working, Tone.ACTIVE, tr(R.string.phase_cleaning), tr(R.string.home_cleaning_detail), R.drawable.chibi_typing
        )
        partial(state) -> Headline(
            R.string.pill_partial, Tone.WARNING,
            tr(R.string.home_partial, state.steps.count { it.status == StepStatus.FAILED }),
            tr(R.string.home_partial_detail), R.drawable.chibi_full,
        )
        error != null -> Headline(
            R.string.pill_failed, Tone.ERROR, tr(R.string.home_failed), tr(R.string.home_failed_detail), R.drawable.chibi_lost
        )
        state.permission == PermissionState.CHECKING -> Headline(
            R.string.pill_working, Tone.ACTIVE, tr(R.string.permission_checking_root), "", R.drawable.chibi_typing
        )
        state.permission != PermissionState.READY -> Headline(
            R.string.pill_setup, Tone.WARNING, tr(R.string.home_setup),
            tr(rootPermissionHint(state.privilege, state.permission) ?: R.string.home_setup_detail), R.drawable.chibi_full,
        )
        state.phase == TaskPhase.SUCCEEDED -> Headline(
            R.string.pill_done, Tone.SUCCESS, tr(R.string.home_done, task),
            state.summary ?: tr(R.string.home_done_detail), R.drawable.chibi_wave,
        )
        state.phase == TaskPhase.STOPPED -> Headline(
            R.string.pill_stopped, Tone.NEUTRAL, tr(R.string.phase_stopped), tr(R.string.home_stopped_detail), R.drawable.chibi_full
        )
        else -> Headline(
            R.string.pill_ready, Tone.SUCCESS, tr(R.string.home_ready), tr(R.string.home_ready_detail), R.drawable.chibi_full
        )
    }
}

@Composable
internal fun HomeScreen(
    state: TaskState,
    lastLog: String?,
    actions: AppActions,
    navigator: Navigator,
    updateVersion: String?,
    gamePreview: GamePreviewSource?,
) {
    val finished = !state.busy && state.phase in setOf(TaskPhase.SUCCEEDED, TaskPhase.FAILED, TaskPhase.STOPPED)
    val started = state.steps.any { it.status in setOf(StepStatus.DONE, StepStatus.FAILED, StepStatus.STOPPED) }
    // 有步骤失败时结果卡已经说清了情况，不再显示通用的错误卡。
    val stepFailure = state.errorCode == TASK_FAILED && state.steps.isNotEmpty()
    val error = errorInfo(
        state.errorCode, shizukuAndroid17Warning = state.shizukuAndroid17Warning, client = state.config.gameClient,
    ).takeUnless { state.busy || stepFailure }
    val showResult = finished && state.steps.isNotEmpty() && (state.phase == TaskPhase.SUCCEEDED || stepFailure || started)
    val idle = plannedSteps(state.task, state.config, LocalDate.now().dayOfWeek.value).idle
    Column(Modifier.fillMaxSize()) {
        Column(
            Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            FlowRow(
                Modifier.fillMaxWidth().padding(horizontal = 4.dp),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalArrangement = Arrangement.spacedBy(4.dp),
            ) {
                Row(Modifier.align(Alignment.CenterVertically), verticalAlignment = Alignment.CenterVertically) {
                    Image(
                        painterResource(R.drawable.brand_logo), null,
                        Modifier.size(36.dp).clip(RoundedCornerShape(10.dp)),
                    )
                    Spacer(Modifier.width(10.dp))
                    Text(tr(R.string.app_name), style = MaterialTheme.typography.titleLarge)
                }
                if (updateVersion != null) {
                    val description = tr(R.string.update_home_description, updateVersion)
                    Box(
                        Modifier.align(Alignment.CenterVertically).clip(CircleShape)
                            .clickable(role = Role.Button) { navigator.open(SubPage.UPDATE) }
                            .semantics { contentDescription = description }
                            .heightIn(min = 48.dp),
                        contentAlignment = Alignment.Center,
                    ) {
                        val colors = Tone.ACTIVE.colors()
                        Row(
                            Modifier.clip(CircleShape).background(colors.container).padding(start = 12.dp, end = 8.dp, top = 6.dp, bottom = 6.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            Text(tr(R.string.update_home_indicator), style = MaterialTheme.typography.labelLarge, color = colors.content)
                            Icon(M7Icons.ChevronRight, null, Modifier.size(18.dp), tint = colors.content)
                        }
                    }
                }
            }
            Hero(state)
            if (state.busy && state.game == GameState.MANUAL_LOGIN) {
                Notice(tr(R.string.home_manual_login_notice), tone = Tone.WARNING, icon = M7Icons.Warning)
            }
            val previewDisplay = state.displayId
            if (gamePreview != null && previewDisplay != null && state.service == ServiceState.CONNECTED &&
                (state.phase == TaskPhase.WAITING_FOR_GAME || state.phase == TaskPhase.RUNNING)
            ) {
                GamePreviewCard(gamePreview, previewDisplay, gameOnVirtualScreen = state.gameDisplayId == previewDisplay)
            }
            if (error != null) {
                ErrorCard(error, state, actions, navigator)
            }
            if (showResult) {
                ResultCard(state.steps, navigator)
                if (stepFailure) {
                    Notice(tr(R.string.result_retry))
                }
            }
            Row(Modifier.height(IntrinsicSize.Min), horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                val ready = state.permission == PermissionState.READY
                Tile(
                    Modifier.weight(1f).fillMaxHeight(),
                    icon = M7Icons.Shield,
                    tone = if (ready) Tone.SUCCESS else Tone.WARNING,
                    label = tr(R.string.home_permission),
                    value = tr(state.privilege.title),
                    status = tr(permissionLabel(state.privilege, state.permission)),
                    onClick = { navigator.open(SubPage.GUIDE) },
                )
                Tile(
                    Modifier.weight(1f).fillMaxHeight(),
                    icon = state.task.icon,
                    tone = Tone.ACTIVE,
                    label = tr(R.string.home_task),
                    value = tr(state.task.title),
                    status = tr(if (state.busy) R.string.home_task_locked else R.string.home_task_change),
                    onClick = { navigator.openTab(Tab.TASKS) },
                )
            }
            PanelCard(padding = PaddingValues(0.dp)) {
                SettingRow(
                    tr(R.string.status_title),
                    icon = M7Icons.Display,
                    iconTone = if (state.displayId != null) Tone.ACTIVE else Tone.NEUTRAL,
                    summary = runSummary(state),
                    onClick = { navigator.open(SubPage.STATUS) },
                )
                if (state.busy && lastLog != null) {
                    RowDivider()
                    SettingRow(
                        tr(R.string.home_latest_log),
                        icon = M7Icons.Logs,
                        iconTone = Tone.NEUTRAL,
                        summary = lastLog,
                        summaryMaxLines = 2,
                        onClick = { navigator.openTab(Tab.LOGS) },
                    )
                }
            }
            if (!state.busy) {
                Notice(tr(if (state.config.gameClient.cloud) R.string.home_tip_cloud else R.string.home_tip_cold_start))
                Notice(tr(R.string.home_tip_mobile_stability))
            }
        }
        Box(Modifier.padding(start = 16.dp, end = 16.dp, top = 8.dp, bottom = 12.dp)) {
            val winding = state.service == ServiceState.RECOVERING ||
                state.phase == TaskPhase.STOPPING || state.phase == TaskPhase.CLEANING
            when {
                state.busy -> BigActionButton(
                    tr(
                        when {
                            state.service == ServiceState.RECOVERING -> R.string.service_recovering
                            winding -> state.phase.stopLabel
                            else -> R.string.stop
                        }
                    ),
                    actions.stop, icon = M7Icons.Stop, style = ActionStyle.STOP, enabled = !winding, loading = winding,
                )
                state.permission == PermissionState.CHECKING -> BigActionButton(
                    tr(R.string.start_task, tr(state.task.title)), actions.start, icon = M7Icons.Play,
                    enabled = false, loading = true,
                )
                state.permission != PermissionState.READY -> BigActionButton(
                    tr(R.string.go_authorize), { navigator.open(SubPage.GUIDE) }, icon = M7Icons.Shield, style = ActionStyle.PLAIN,
                )
                idle -> BigActionButton(
                    tr(R.string.go_enable), { navigator.openTab(Tab.TASKS) }, icon = M7Icons.Tasks, style = ActionStyle.PLAIN,
                )
                else -> BigActionButton(tr(R.string.start_task, tr(state.task.title)), actions.start, icon = M7Icons.Play)
            }
        }
    }
}

private val TaskPhase.stopLabel: Int
    get() = if (this == TaskPhase.CLEANING) R.string.phase_cleaning else R.string.phase_stopping

@Composable
internal fun runSummary(state: TaskState): String {
    val display = state.displayId ?: return tr(
        if (state.busy) R.string.status_summary_starting else R.string.status_summary_idle
    )
    return tr(R.string.status_summary_running, display, tr(state.game.label))
}

@Composable
private fun Hero(state: TaskState) {
    val brand = LocalBrand.current
    val head = headline(state)
    Column(
        Modifier
            .fillMaxWidth()
            .clip(MaterialTheme.shapes.extraLarge)
            .background(Brush.linearGradient(listOf(brand.heroStart, brand.heroEnd))),
    ) {
        Row(Modifier.height(IntrinsicSize.Min)) {
            Column(Modifier.weight(1f).padding(start = 20.dp, top = 20.dp, bottom = 20.dp)) {
                StatusPill(tr(head.pill), head.tone, container = brand.card.copy(alpha = 0.72f))
                Spacer(Modifier.height(12.dp))
                Text(head.title, style = MaterialTheme.typography.headlineSmall)
                if (head.detail.isNotEmpty()) {
                    Spacer(Modifier.height(6.dp))
                    Text(head.detail, style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
                }
            }
            HeroArt(head.art)
        }
        if (state.busy && state.service != ServiceState.RECOVERING) {
            PhaseBar(state.phase, Modifier.padding(start = 20.dp, end = 20.dp, bottom = 18.dp))
        }
    }
}

@Composable
private fun HeroArt(art: Int) {
    val squash = remember { Animatable(0f) }
    val scope = rememberCoroutineScope()
    Image(
        painterResource(art),
        tr(R.string.home_march7th),
        Modifier.padding(start = 4.dp, end = 12.dp, top = 16.dp).width(104.dp).fillMaxHeight()
            .clickable(interactionSource = null, indication = null, role = Role.Button) {
                scope.launch {
                    // 连点时 animateTo 会打断上一轮，并从当前形变继续。
                    squash.animateTo(1f, tween(durationMillis = 70))
                    squash.animateTo(0f, spring(dampingRatio = 0.30f, stiffness = 700f))
                }
            }
            .graphicsLayer {
                val amount = squash.value
                transformOrigin = TransformOrigin(0.5f, 1f)
                scaleX = 1f + 0.14f * amount
                scaleY = 1f - 0.22f * amount
            },
        alignment = Alignment.BottomCenter,
        contentScale = ContentScale.Fit,
    )
}

/** 一轮任务的四个阶段。停止请求可能发生在任何阶段，统一算作收尾。 */
@Composable
internal fun PhaseBar(phase: TaskPhase, modifier: Modifier = Modifier) {
    val current = when (phase) {
        TaskPhase.PREPARING -> 0
        TaskPhase.WAITING_FOR_GAME -> 1
        TaskPhase.RUNNING -> 2
        TaskPhase.STOPPING, TaskPhase.CLEANING -> 3
        else -> -1
    }
    val steps = listOf(R.string.step_prepare, R.string.step_game, R.string.step_task, R.string.step_cleanup)
    val scheme = MaterialTheme.colorScheme
    Row(modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        steps.forEachIndexed { index, label ->
            Column(Modifier.weight(1f)) {
                val bar = Modifier.fillMaxWidth().height(6.dp).clip(CircleShape)
                when {
                    index < current -> Box(bar.background(scheme.primary))
                    index == current -> LinearProgressIndicator(
                        bar, color = scheme.primary, trackColor = scheme.primary.copy(alpha = 0.25f)
                    )
                    else -> Box(bar.background(scheme.onSurface.copy(alpha = 0.12f)))
                }
                Spacer(Modifier.height(6.dp))
                Text(
                    tr(label),
                    style = MaterialTheme.typography.labelMedium,
                    color = if (index <= current) scheme.onSurface else scheme.onSurfaceVariant,
                    maxLines = 1,
                )
            }
        }
    }
}

@Composable
private fun Tile(
    modifier: Modifier,
    icon: ImageVector,
    tone: Tone,
    label: String,
    value: String,
    status: String,
    onClick: () -> Unit,
) {
    PanelCard(modifier, onClick, PaddingValues(14.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            IconBadge(icon, tone)
            Spacer(Modifier.weight(1f))
            Icon(M7Icons.ChevronRight, null, tint = MaterialTheme.colorScheme.outline)
        }
        Spacer(Modifier.height(10.dp))
        Text(label, style = MaterialTheme.typography.labelMedium, color = MaterialTheme.colorScheme.onSurfaceVariant)
        Text(value, style = MaterialTheme.typography.titleMedium, maxLines = 1, overflow = TextOverflow.Ellipsis)
        Text(
            status,
            style = MaterialTheme.typography.bodySmall,
            color = if (tone == Tone.ACTIVE) MaterialTheme.colorScheme.onSurfaceVariant else tone.colors().accent,
        )
    }
}

/** 一轮结束后各步骤的结果，未启用的步骤排在最后。 */
@Composable
private fun ResultCard(steps: List<StepResult>, navigator: Navigator) {
    PanelCard(padding = PaddingValues(start = 16.dp, end = 16.dp, top = 16.dp, bottom = 6.dp)) {
        Text(tr(R.string.result_title), style = MaterialTheme.typography.titleMedium)
        Spacer(Modifier.height(6.dp))
        for (step in steps.sortedBy { it.status == StepStatus.DISABLED }) {
            StepResultRow(step)
        }
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
            TextButton({ navigator.openTab(Tab.LOGS) }) { Text(tr(R.string.view_logs)) }
        }
    }
}

/** 云·星穹铁道启动时的说明：排队时显示 Python 读到的进度原文和最长等待时间。 */
@Composable
private fun cloudDetail(state: TaskState): String = when (state.cloudStage) {
    CloudStage.QUEUE -> (state.cloudProgress ?: tr(R.string.home_cloud_queue_waiting)) + "\n" +
        tr(R.string.home_cloud_queue_limit, state.config.cloudQueueMinutes)
    CloudStage.GAME -> tr(R.string.home_cloud_entering)
    else -> tr(R.string.home_cloud_launching_detail, state.config.cloudQueueMinutes)
}

@Composable
private fun ErrorCard(error: ErrorInfo, state: TaskState, actions: AppActions, navigator: Navigator) {
    val scheme = MaterialTheme.colorScheme
    val code = state.errorCode.orEmpty()
    PanelCard(padding = PaddingValues(start = 16.dp, end = 16.dp, top = 16.dp, bottom = 6.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(M7Icons.Error, null, Modifier.size(22.dp), tint = scheme.error)
            Spacer(Modifier.width(8.dp))
            Text(tr(error.title), Modifier.weight(1f), style = MaterialTheme.typography.titleMedium)
        }
        Spacer(Modifier.height(8.dp))
        Text(error.adviceText(), style = MaterialTheme.typography.bodyMedium)
        Spacer(Modifier.height(6.dp))
        Text(tr(R.string.error_code, code), style = MaterialTheme.typography.labelSmall, color = scheme.onSurfaceVariant)
        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
            when (error.fix) {
                ErrorFix.GUIDE -> TextButton({ navigator.open(SubPage.GUIDE) }) { Text(tr(R.string.open_guide)) }
                ErrorFix.APP_SETTINGS -> TextButton(actions.openAppSettings) { Text(tr(R.string.open_app_settings)) }
                ErrorFix.SETTINGS -> TextButton({ navigator.openTab(Tab.SETTINGS) }) { Text(tr(R.string.open_game_settings)) }
                ErrorFix.SWITCH_CLIENT -> state.installedClients.firstOrNull { it != state.config.gameClient && it.available }?.let { other ->
                    TextButton({
                        actions.updateConfig(state.config.copy(gameClient = other))
                        actions.start()
                    }) { Text(tr(R.string.switch_client_start, tr(other.label))) }
                }
                else -> Unit
            }
            TextButton({ navigator.openTab(Tab.LOGS) }) { Text(tr(R.string.view_logs)) }
        }
    }
}
