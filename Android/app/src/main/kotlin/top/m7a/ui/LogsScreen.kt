package top.m7a.ui

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.selectable
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.FilterChip
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateMapOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import top.m7a.GameState
import top.m7a.HandOff
import top.m7a.LogCategory
import top.m7a.LogEntry
import top.m7a.LogLevel
import top.m7a.R
import top.m7a.RunMode
import top.m7a.RunRecord
import top.m7a.TaskPhase
import top.m7a.TaskState
import top.m7a.handOff
import top.m7a.schedule.ExecutionResult
import top.m7a.schedule.ScheduleManager
import top.m7a.schedule.ScheduleTriggerLogger
import top.m7a.schedule.TriggerLogEntry
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

private enum class LogsSection { LOG, HELP }
private const val MAX_SCHEDULE_LOGS = 20

/** 只有出错时才在日志页顶部显示版本和机型，方便截图反馈；重新开始任务、成功、主动停止或停下来等用户处理时隐藏。 */
internal fun shouldShowRunEnvironment(state: TaskState, lastRun: RunRecord?): Boolean {
    if (lastRun == null || lastRun.environment.isEmpty() || state.busy) return false
    return when (state.phase) {
        TaskPhase.FAILED -> state.handOff == null
        TaskPhase.SUCCEEDED, TaskPhase.STOPPED -> false
        TaskPhase.IDLE -> lastRun.result != "success" && lastRun.result != "stopped" && HandOff.of(lastRun.result) == null
        else -> false
    }
}

@Composable
internal fun LogsScreen(
    state: TaskState,
    logs: List<LogEntry>,
    lastRun: RunRecord?,
    device: DeviceInfo,
    navigator: Navigator,
) {
    var section by rememberSaveable { mutableStateOf(LogsSection.LOG) }
    var helpTarget by remember { mutableStateOf<String?>(null) }
    Column(Modifier.fillMaxSize().padding(start = 16.dp, end = 16.dp, top = 12.dp)) {
        Row(Modifier.evernightBackground(), verticalAlignment = Alignment.CenterVertically) {
            ScreenTitle(tr(R.string.logs_title), Modifier.weight(1f))
            OutlinedButton(
                { navigator.open(SubPage.FEEDBACK) }, Modifier.heightIn(min = 44.dp),
                enabled = logs.isNotEmpty() || lastRun != null,
            ) {
                Icon(M7Icons.Feedback, null, Modifier.size(18.dp))
                Spacer(Modifier.width(6.dp))
                Text(tr(R.string.feedback_open))
            }
        }
        // 出错时在日志页顶部显示版本和机型，方便截图反馈；重新开始新任务后隐藏。
        if (lastRun != null && shouldShowRunEnvironment(state, lastRun)) {
            Text(
                lastRun.environment, Modifier.padding(horizontal = 4.dp),
                style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                maxLines = 2, overflow = TextOverflow.Ellipsis,
            )
        }
        Spacer(Modifier.height(10.dp))
        Segmented(
            listOf(LogsSection.LOG to tr(R.string.logs_tab_log), LogsSection.HELP to tr(R.string.logs_tab_help)),
            section, {
                helpTarget = null
                section = it
            },
        )
        Spacer(Modifier.height(12.dp))
        when (section) {
            LogsSection.LOG -> LogList(state, logs) {
                helpTarget = state.noticeCode
                section = LogsSection.HELP
            }
            LogsSection.HELP -> HelpList(state, helpTarget, device) {
                navigator.open(SubPage.FEEDBACK)
            }
        }
    }
}

/** 本轮的手动操作有识别结果，其他帮助条目不能借用本轮的窗口状态。 */
internal fun TaskState.logErrorInfo(code: String? = noticeCode) = errorInfo(
    code, shizukuStopped = shizukuStopped && code == noticeCode, shizukuStopRisk = shizukuStopRisk,
    game = if (code == noticeCode) game else GameState.OFF,
    runMode = config.runMode,
)

@Composable
private fun LogList(state: TaskState, logs: List<LogEntry>, onHelp: () -> Unit) {
    val scheme = MaterialTheme.colorScheme
    var showDeviceEvents by rememberSaveable { mutableStateOf(false) }
    var level by rememberSaveable { mutableStateOf<LogLevel?>(null) }
    var query by rememberSaveable { mutableStateOf("") }
    val entries = remember(logs, showDeviceEvents) {
        if (showDeviceEvents) logs else logs.filter { it.category != LogCategory.DEVICE }
    }
    val shown = remember(entries, level, query) {
        val term = query.trim()
        entries.filter { (level == null || it.level == level) && it.message.contains(term, ignoreCase = true) }
    }
    val error = state.logErrorInfo().takeUnless { state.busy }

    Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.spacedBy(10.dp)) {
        if (error != null) {
            // 日志页把空间留给日志，处理步骤放在「常见问题」里。
            val result = state.runNotice
            val level = result?.level ?: NoticeLevel.ERROR
            val colors = level.tone.colors()
            Row(
                Modifier.fillMaxWidth().clip(MaterialTheme.shapes.medium).background(colors.container)
                    .clickable(role = Role.Button, onClick = onHelp).heightIn(min = 48.dp).padding(start = 14.dp, end = 8.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Icon(level.icon, null, Modifier.size(20.dp), tint = colors.accent)
                Spacer(Modifier.width(10.dp))
                Text(
                    if (result == RunNotice.PARTIAL) tr(R.string.home_partial, state.failedStepCount) else tr(error.title),
                    Modifier.weight(1f), style = MaterialTheme.typography.titleSmall, color = colors.content,
                )
                Text(tr(R.string.logs_see_fix), style = MaterialTheme.typography.labelLarge, color = colors.accent)
                Icon(M7Icons.ChevronRight, null, tint = colors.accent)
            }
        }
        Row(Modifier.horizontalScroll(rememberScrollState()), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            LevelChip(tr(R.string.logs_filter_all), entries.size, level == null, Tone.ACTIVE) { level = null }
            LevelChip(tr(R.string.logs_filter_info), entries.count { it.level == LogLevel.INFO }, level == LogLevel.INFO, Tone.ACTIVE) {
                level = LogLevel.INFO
            }
            LevelChip(tr(R.string.logs_filter_warning), entries.count { it.level == LogLevel.WARNING }, level == LogLevel.WARNING, Tone.WARNING) {
                level = LogLevel.WARNING
            }
            LevelChip(tr(R.string.logs_filter_error), entries.count { it.level == LogLevel.ERROR }, level == LogLevel.ERROR, Tone.ERROR) {
                level = LogLevel.ERROR
            }
        }
        Row(verticalAlignment = Alignment.CenterVertically, horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            SearchField(query, { query = it }, Modifier.weight(1f))
            FilterChip(
                selected = showDeviceEvents,
                onClick = { showDeviceEvents = !showDeviceEvents },
                label = { Text(tr(R.string.logs_filter_device)) },
            )
        }

        Surface(
            Modifier.fillMaxWidth().weight(1f).padding(bottom = 12.dp),
            shape = MaterialTheme.shapes.large,
            color = LocalBrand.current.card,
            border = BorderStroke(1.dp, scheme.outlineVariant),
        ) {
            LogLines(shown, query, logs.isEmpty())
        }
    }
}

@Composable
private fun LogLines(shown: List<LogEntry>, query: String, noLogs: Boolean) {
    val scheme = MaterialTheme.colorScheme
    val context = LocalContext.current
    val manager = remember { ScheduleManager.get(context) }
    val list = rememberLazyListState()
    val scope = rememberCoroutineScope()
    val expanded = remember { mutableStateMapOf<LogEntry, Boolean>() }
    // 停在底部时跟随新日志，用户往上翻看时不打扰。
    var follow by remember { mutableStateOf(true) }

    var scheduleSummaries by remember { mutableStateOf<List<ScheduleTriggerLogger.TriggerLogSummary>?>(null) }
    var expandedScheduleFile by remember { mutableStateOf<String?>(null) }
    var scheduleDetailFile by remember { mutableStateOf<String?>(null) }
    var scheduleDetail by remember { mutableStateOf<List<TriggerLogEntry>?>(null) }
    var deleteScheduleFile by remember { mutableStateOf<String?>(null) }
    var showClearSchedule by remember { mutableStateOf(false) }

    LaunchedEffect(Unit) {
        scheduleSummaries = withContext(Dispatchers.IO) { manager.logger.getLogSummaries() }
    }

    val term = query.trim()
    val scheduleShown = remember(scheduleSummaries, term) {
        val all = scheduleSummaries.orEmpty()
        val filtered = if (term.isEmpty()) {
            all
        } else {
            all.filter { summary ->
                summary.header.strategyName.contains(term, ignoreCase = true) ||
                    summary.footer?.message?.contains(term, ignoreCase = true) == true
            }
        }
        filtered.take(MAX_SCHEDULE_LOGS)
    }
    val showSchedule = scheduleSummaries != null && scheduleShown.isNotEmpty()
    val scheduleOffset = if (showSchedule) 1 else 0
    val scheduleTotal = scheduleSummaries.orEmpty().size

    LaunchedEffect(list) {
        var scrolled = false
        snapshotFlow { list.isScrollInProgress }.collect { scrolling ->
            if (scrolling) scrolled = true else if (scrolled) follow = !list.canScrollForward
        }
    }
    LaunchedEffect(shown, scheduleOffset) {
        if (follow && shown.isNotEmpty()) list.scrollToItem(scheduleOffset + shown.lastIndex)
    }
    Box(Modifier.fillMaxSize()) {
        LazyColumn(Modifier.fillMaxSize(), list, contentPadding = PaddingValues(vertical = 8.dp)) {
            if (showSchedule) {
                item(key = "schedule-logs") {
                    ScheduleTriggerLogBlock(
                        summaries = scheduleShown,
                        total = scheduleTotal,
                        expandedFile = expandedScheduleFile,
                        detailFile = scheduleDetailFile,
                        detail = scheduleDetail,
                        onToggle = { summary ->
                            if (expandedScheduleFile == summary.fileName) {
                                expandedScheduleFile = null
                                scheduleDetailFile = null
                                scheduleDetail = null
                            } else {
                                expandedScheduleFile = summary.fileName
                                scheduleDetailFile = null
                                scheduleDetail = null
                                scope.launch {
                                    val entries = withContext(Dispatchers.IO) {
                                        manager.logger.readLogFile(summary.fileName)
                                    }
                                    if (expandedScheduleFile == summary.fileName) {
                                        scheduleDetailFile = summary.fileName
                                        scheduleDetail = entries
                                    }
                                }
                            }
                        },
                        onDelete = { deleteScheduleFile = it },
                        onClear = { showClearSchedule = true },
                    )
                    HorizontalDivider(Modifier.padding(vertical = 4.dp), color = scheme.outlineVariant)
                }
            }
            if (shown.isEmpty()) {
                item {
                    Column(
                        Modifier.fillMaxWidth().padding(24.dp),
                        horizontalAlignment = Alignment.CenterHorizontally,
                        verticalArrangement = Arrangement.Center,
                    ) {
                        MascotImage(R.drawable.chibi_ok, themeArt(R.drawable.chibi_ok), null, Modifier.width(150.dp))
                        Spacer(Modifier.height(12.dp))
                        Text(
                            tr(if (noLogs) R.string.logs_empty else R.string.logs_no_match),
                            style = MaterialTheme.typography.titleMedium, textAlign = TextAlign.Center,
                        )
                        BodyText(tr(if (noLogs) R.string.logs_empty_detail else R.string.logs_no_match_detail))
                    }
                }
            } else {
                items(shown.size) { index ->
                    val entry = shown[index]
                    if (entry.heading) {
                        Column(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp)) {
                            HorizontalDivider(color = scheme.outlineVariant)
                            Text(
                                entry.message, Modifier.padding(top = 8.dp),
                                style = MaterialTheme.typography.titleSmall, color = scheme.primary,
                            )
                        }
                    } else {
                        val open = expanded[entry] == true
                        val tint = when (entry.level) {
                            LogLevel.INFO, LogLevel.DEBUG -> scheme.onSurface
                            LogLevel.WARNING -> LocalBrand.current.warning
                            LogLevel.ERROR -> scheme.error
                        }
                        Row(
                            Modifier.fillMaxWidth().clickable { expanded[entry] = !open }.padding(horizontal = 12.dp, vertical = 5.dp),
                        ) {
                            Text(
                                entry.time ?: tr(R.string.logs_app_line),
                                Modifier.width(62.dp),
                                style = LogStyle, fontFamily = FontFamily.Monospace,
                                color = if (entry.level == LogLevel.INFO) scheme.onSurfaceVariant else tint,
                            )
                            Text(
                                entry.message, Modifier.weight(1f),
                                style = LogStyle, color = tint,
                                fontWeight = if (entry.level == LogLevel.INFO) FontWeight.Normal else FontWeight.Medium,
                                maxLines = if (open) Int.MAX_VALUE else 4,
                                overflow = TextOverflow.Ellipsis,
                            )
                        }
                    }
                }
            }
            item {
                Text(
                    tr(R.string.logs_footer),
                    Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 10.dp),
                    style = MaterialTheme.typography.labelSmall, color = scheme.onSurfaceVariant, textAlign = TextAlign.Center,
                )
            }
        }
        if (!follow) {
            val footerIndex = scheduleOffset + if (shown.isEmpty()) 1 else shown.size
            Box(
                Modifier.align(Alignment.BottomEnd).padding(12.dp).size(48.dp).clip(CircleShape).background(scheme.primary)
                    .clickable(role = Role.Button, onClickLabel = tr(R.string.logs_to_bottom)) {
                        follow = true
                        scope.launch { list.scrollToItem(footerIndex) }
                    },
                contentAlignment = Alignment.Center,
            ) {
                Icon(M7Icons.ArrowDown, tr(R.string.logs_to_bottom), tint = scheme.onPrimary)
            }
        }
    }

    deleteScheduleFile?.let { fileName ->
        ConfirmDialog(
            tr(R.string.schedule_log_delete_title),
            tr(R.string.schedule_log_delete_message),
            onConfirm = {
                scope.launch {
                    withContext(Dispatchers.IO) { manager.logger.deleteLog(fileName) }
                    scheduleSummaries = scheduleSummaries?.filter { it.fileName != fileName }
                    if (expandedScheduleFile == fileName) {
                        expandedScheduleFile = null
                        scheduleDetailFile = null
                        scheduleDetail = null
                    }
                }
                deleteScheduleFile = null
            },
            onDismiss = { deleteScheduleFile = null },
        )
    }

    if (showClearSchedule) {
        ConfirmDialog(
            tr(R.string.schedule_log_clear_title),
            tr(R.string.schedule_log_clear_message),
            onConfirm = {
                scope.launch {
                    withContext(Dispatchers.IO) { manager.logger.clearAll() }
                    scheduleSummaries = emptyList()
                    expandedScheduleFile = null
                    scheduleDetailFile = null
                    scheduleDetail = null
                }
                showClearSchedule = false
            },
            onDismiss = { showClearSchedule = false },
        )
    }
}

@Composable
private fun ScheduleTriggerLogBlock(
    summaries: List<ScheduleTriggerLogger.TriggerLogSummary>,
    total: Int,
    expandedFile: String?,
    detailFile: String?,
    detail: List<TriggerLogEntry>?,
    onToggle: (ScheduleTriggerLogger.TriggerLogSummary) -> Unit,
    onDelete: (String) -> Unit,
    onClear: () -> Unit,
) {
    val scheme = MaterialTheme.colorScheme
    Column(Modifier.fillMaxWidth().padding(horizontal = 12.dp, vertical = 8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Text(
                tr(R.string.schedule_trigger_log_title),
                Modifier.weight(1f).padding(top = 4.dp),
                style = MaterialTheme.typography.titleSmall, color = scheme.primary,
            )
            IconButton(onClick = onClear) {
                Icon(M7Icons.Delete, tr(R.string.schedule_log_clear_title), tint = scheme.onSurfaceVariant)
            }
        }
        if (total > summaries.size) {
            Text(
                tr(R.string.schedule_log_recent_limited, summaries.size),
                Modifier.padding(bottom = 4.dp),
                style = MaterialTheme.typography.labelSmall,
                color = scheme.onSurfaceVariant,
            )
        }
        for (summary in summaries) {
            val open = expandedFile == summary.fileName
            val footer = summary.footer
            val resultLabel = if (footer == null) {
                tr(R.string.schedule_result_in_progress)
            } else {
                scheduleExecutionResultLabel(footer.result)
            }
            Column(Modifier.fillMaxWidth().clickable { onToggle(summary) }.padding(vertical = 5.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        formatTriggerClock(summary.header.actualTimeMs),
                        Modifier.width(86.dp),
                        style = LogStyle, fontFamily = FontFamily.Monospace, color = scheme.onSurfaceVariant,
                    )
                    Text(
                        buildString {
                            append(summary.header.strategyName)
                            append(" · ")
                            append(resultLabel)
                            footer?.message?.takeIf { it.isNotBlank() }?.let { append("：").append(it) }
                        },
                        Modifier.weight(1f),
                        style = LogStyle,
                        color = when (footer?.result) {
                            ExecutionResult.FAILED_VALIDATION, ExecutionResult.FAILED_START -> scheme.error
                            ExecutionResult.STARTED -> scheme.primary
                            else -> scheme.onSurface
                        },
                        maxLines = if (open) Int.MAX_VALUE else 3,
                        overflow = TextOverflow.Ellipsis,
                    )
                    Icon(
                        M7Icons.ChevronRight, null,
                        Modifier.size(16.dp),
                        tint = scheme.onSurfaceVariant,
                    )
                }
                if (open) {
                    if (detailFile == summary.fileName && detail != null) {
                        for (entry in detail) {
                            when (entry) {
                                is TriggerLogEntry.Header -> {
                                    Text(
                                        tr(R.string.schedule_log_scheduled_time, formatTriggerFull(entry.scheduledTimeMs)),
                                        style = MaterialTheme.typography.labelSmall, color = scheme.onSurfaceVariant,
                                        modifier = Modifier.padding(top = 4.dp),
                                    )
                                    Text(
                                        tr(R.string.schedule_log_triggered_time, formatTriggerFull(entry.actualTimeMs)),
                                        style = MaterialTheme.typography.labelSmall, color = scheme.onSurfaceVariant,
                                    )
                                }
                                is TriggerLogEntry.Log -> Row(Modifier.padding(top = 2.dp)) {
                                    Text(
                                        formatTriggerShort(entry.time),
                                        Modifier.width(62.dp),
                                        style = LogStyle, fontFamily = FontFamily.Monospace, color = scheme.onSurfaceVariant,
                                    )
                                    Text(entry.message, Modifier.weight(1f), style = LogStyle, color = scheme.onSurface)
                                }
                                is TriggerLogEntry.Footer -> Row(Modifier.padding(top = 2.dp)) {
                                    Text(
                                        formatTriggerShort(entry.time),
                                        Modifier.width(62.dp),
                                        style = LogStyle, fontFamily = FontFamily.Monospace, color = scheme.onSurfaceVariant,
                                    )
                                    Text(
                                        tr(R.string.schedule_log_result, scheduleExecutionResultLabel(entry.result)) +
                                            (entry.message?.takeIf { it.isNotBlank() }?.let { "：$it" } ?: ""),
                                        Modifier.weight(1f), style = LogStyle,
                                        color = when (entry.result) {
                                            ExecutionResult.FAILED_VALIDATION, ExecutionResult.FAILED_START -> scheme.error
                                            ExecutionResult.STARTED -> scheme.primary
                                            else -> scheme.onSurface
                                        },
                                    )
                                }
                            }
                        }
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                            TextButton(onClick = { onDelete(summary.fileName) }) {
                                Text(tr(R.string.schedule_log_delete_title))
                            }
                        }
                    } else {
                        CircularProgressIndicator(
                            Modifier.padding(start = 62.dp, top = 6.dp).size(16.dp),
                            strokeWidth = 2.dp,
                        )
                    }
                }
            }
            HorizontalDivider(color = scheme.outlineVariant.copy(alpha = 0.4f))
        }
    }
}

private val triggerClockFormatter = DateTimeFormatter.ofPattern("MM-dd HH:mm", Locale.ROOT)
private val triggerFullFormatter = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss", Locale.ROOT)
private val triggerShortFormatter = DateTimeFormatter.ofPattern("HH:mm:ss", Locale.ROOT)

private fun formatTriggerClock(epochMs: Long): String =
    if (epochMs <= 0) "--" else Instant.ofEpochMilli(epochMs).atZone(ZoneId.systemDefault()).format(triggerClockFormatter)

private fun formatTriggerFull(epochMs: Long): String =
    if (epochMs <= 0) "--" else Instant.ofEpochMilli(epochMs).atZone(ZoneId.systemDefault()).format(triggerFullFormatter)

private fun formatTriggerShort(epochMs: Long): String =
    if (epochMs <= 0) "--" else Instant.ofEpochMilli(epochMs).atZone(ZoneId.systemDefault()).format(triggerShortFormatter)

@Composable
private fun LevelChip(label: String, count: Int, selected: Boolean, tone: Tone, onClick: () -> Unit) {
    val scheme = MaterialTheme.colorScheme
    val colors = tone.colors()
    Row(
        Modifier
            .clip(CircleShape)
            .background(if (selected) colors.container else scheme.surfaceContainerHigh)
            .selectable(selected = selected, role = Role.RadioButton, onClick = onClick)
            .heightIn(min = 40.dp)
            .padding(horizontal = 14.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            label, style = MaterialTheme.typography.labelLarge,
            color = if (selected) colors.content else scheme.onSurfaceVariant,
        )
        Spacer(Modifier.width(6.dp))
        Text(
            count.toString(), style = MaterialTheme.typography.labelMedium,
            color = if (selected) colors.accent else scheme.outline,
        )
    }
}

@Composable
private fun SearchField(value: String, onChange: (String) -> Unit, modifier: Modifier) {
    val scheme = MaterialTheme.colorScheme
    BasicTextField(
        value, onChange,
        modifier.clip(CircleShape).background(scheme.surfaceContainerHigh).heightIn(min = 44.dp),
        textStyle = MaterialTheme.typography.bodyMedium.copy(color = scheme.onSurface),
        singleLine = true,
        keyboardOptions = KeyboardOptions(imeAction = ImeAction.Search),
        cursorBrush = SolidColor(scheme.primary),
        decorationBox = { field ->
            Row(Modifier.padding(horizontal = 16.dp), verticalAlignment = Alignment.CenterVertically) {
                Box(Modifier.weight(1f)) {
                    if (value.isEmpty()) {
                        Text(tr(R.string.logs_search), style = MaterialTheme.typography.bodyMedium, color = scheme.outline)
                    }
                    field()
                }
                if (value.isNotEmpty()) {
                    Text(
                        tr(R.string.logs_search_clear),
                        Modifier.clip(CircleShape).clickable(role = Role.Button) { onChange("") }.padding(horizontal = 8.dp, vertical = 6.dp),
                        style = MaterialTheme.typography.labelLarge, color = scheme.primary,
                    )
                }
            }
        },
    )
}

@Composable
private fun HelpList(
    state: TaskState,
    target: String?,
    device: DeviceInfo,
    onReport: () -> Unit,
) {
    val current = state.noticeCode
    val currentTitle = state.logErrorInfo()?.title
    val result = state.runNotice
    val targetTitle = state.logErrorInfo(target)?.title
    // 共用同一条说明的错误码只列一次，也按说明匹配跳转目标。
    val codes = remember(current, target, currentTitle, targetTitle) {
        val known = (if (state.config.runMode == RunMode.WEBVIEW_CLOUD) commonWebErrors else commonErrors).toMutableList()
        for (code in listOfNotNull(target, current)) {
            val title = state.logErrorInfo(code)?.title
            if (known.none { state.logErrorInfo(it)?.title == title }) known.add(0, code)
        }
        known
    }
    // 第 0 项是说明，直接浏览时从这里开始。
    val first = codes.indexOfFirst { targetTitle != null && state.logErrorInfo(it)?.title == targetTitle } + 1
    val list = rememberLazyListState(initialFirstVisibleItemIndex = first)
    LazyColumn(
        Modifier.fillMaxSize(), state = list, contentPadding = PaddingValues(bottom = 16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        item {
            BodyText(tr(R.string.help_intro), Modifier.padding(horizontal = 4.dp))
        }
        items(codes, key = { it }) { code ->
            val info = errorInfo(
                code,
                shizukuAndroid17Warning = state.shizukuAndroid17Warning,
                client = state.config.gameClient,
                privilege = state.privilege,
                honor = device.honor,
                oplus = device.oplus,
                miui = device.miui,
                // 只有本次遇到的这一条按这一轮的情况细分，其余条目是通用说明。
                game = if (code == current) state.game else GameState.OFF,
                shizukuStopped = state.shizukuStopped && code == current,
                shizukuStopRisk = state.shizukuStopRisk,
                runMode = state.config.runMode,
            ) ?: return@items
            val active = currentTitle == info.title
            var open by rememberSaveable(active, info.title) { mutableStateOf(active || targetTitle == info.title) }
            PanelCard(onClick = { open = !open }, padding = PaddingValues(16.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f)) {
                        if (active) {
                            val level = result?.level ?: NoticeLevel.ERROR
                            StatusPill(tr(R.string.help_current), level.tone, Modifier.padding(bottom = 6.dp), indicator = level.icon)
                        }
                        val title = if (active && result == RunNotice.PARTIAL) result.pill else info.title
                        Text(tr(title), style = MaterialTheme.typography.titleMedium)
                    }
                    Icon(
                        M7Icons.ExpandMore, null, Modifier.rotate(if (open) 180f else 0f),
                        tint = MaterialTheme.colorScheme.outline,
                    )
                }
                AnimatedVisibility(open) {
                    Column {
                        Text(info.adviceText(), Modifier.padding(top = 8.dp), style = MaterialTheme.typography.bodyMedium)
                        Text(
                            tr(R.string.error_code, code), Modifier.padding(top = 6.dp),
                            style = MaterialTheme.typography.labelSmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                }
            }
        }
        // 照着做了还不行的，在列表最后一步进反馈页上报。
        item {
            PanelCard(padding = PaddingValues(start = 16.dp, end = 16.dp, top = 16.dp, bottom = 6.dp)) {
                Text(tr(R.string.help_more_title), style = MaterialTheme.typography.titleMedium)
                Text(
                    tr(R.string.help_more_detail), Modifier.padding(top = 4.dp),
                    style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                    TextButton(onReport) { Text(tr(R.string.report_problem)) }
                }
            }
        }
    }
}
