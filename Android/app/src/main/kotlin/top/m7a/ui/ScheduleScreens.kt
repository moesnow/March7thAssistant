package top.m7a.ui

import android.Manifest
import android.content.Context
import android.content.pm.PackageManager
import android.os.Build
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.ExperimentalLayoutApi
import androidx.compose.foundation.layout.FlowRow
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
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.AssistChip
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.DatePicker
import androidx.compose.material3.DatePickerDialog
import androidx.compose.material3.ExperimentalMaterial3Api
import androidx.compose.material3.FilterChip
import androidx.compose.material3.FilterChipDefaults
import androidx.compose.material3.Icon
import androidx.compose.material3.IconButton
import androidx.compose.material3.InputChip
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.material3.TimePicker
import androidx.compose.material3.rememberDatePickerState
import androidx.compose.material3.rememberTimePickerState
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.res.stringResource
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.compose.LifecycleEventEffect
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import top.m7a.PermissionState
import top.m7a.R
import top.m7a.RunMode
import top.m7a.TaskId
import top.m7a.TaskState
import top.m7a.WebLoginState
import top.m7a.isSupportedIn
import top.m7a.schedule.AutoStartHelper
import top.m7a.schedule.AutoStartTarget
import top.m7a.schedule.BatteryOptimization
import top.m7a.schedule.ExecutionResult
import top.m7a.schedule.GestureRecordFailure
import top.m7a.schedule.GestureRecordResult
import top.m7a.schedule.GestureRecorder
import top.m7a.schedule.OemPowerHint
import top.m7a.schedule.OemPowerHints
import top.m7a.schedule.OverlaySettings
import top.m7a.schedule.ScheduleHealthIssue
import top.m7a.schedule.ScheduleHealthLogic
import top.m7a.schedule.ScheduleHealthSnapshot
import top.m7a.schedule.ScheduleKeeper
import top.m7a.schedule.ScheduleManager
import top.m7a.schedule.ScheduleRetryLogic
import top.m7a.schedule.ScheduleStrategy
import top.m7a.schedule.ScheduleTriggerLogger
import top.m7a.schedule.ScheduleType
import top.m7a.schedule.ScheduleUnlockSettings
import top.m7a.schedule.ScheduleUnlocker
import top.m7a.schedule.TriggerLogEntry
import top.m7a.schedule.UnlockGesture
import top.m7a.schedule.UnlockGestureStore
import top.m7a.schedule.UnlockResult
import top.m7a.schedule.UnlockSettings
import top.m7a.schedule.UnlockType
import java.time.DayOfWeek
import java.time.Instant
import java.time.LocalTime
import java.time.ZoneId
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.util.UUID

private val scheduleTimeFormatter: DateTimeFormatter = DateTimeFormatter.ofPattern("HH:mm")
private val scheduleDateTimeFormatter: DateTimeFormatter = DateTimeFormatter.ofPattern("MM-dd HH:mm")
private val scheduleStartFormatter: DateTimeFormatter = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm")
private val scheduleLogTimeFormatter: DateTimeFormatter = DateTimeFormatter.ofPattern("MM-dd HH:mm:ss")
private val scheduleLogFullFormatter: DateTimeFormatter = DateTimeFormatter.ofPattern("yyyy-MM-dd HH:mm:ss")
private val scheduleLogShortFormatter: DateTimeFormatter = DateTimeFormatter.ofPattern("HH:mm:ss.SSS")

@Composable
private fun scheduleDayLabel(day: DayOfWeek, short: Boolean = false): String = stringResource(
    when (day) {
        DayOfWeek.MONDAY -> if (short) R.string.schedule_day_short_monday else R.string.schedule_day_full_monday
        DayOfWeek.TUESDAY -> if (short) R.string.schedule_day_short_tuesday else R.string.schedule_day_full_tuesday
        DayOfWeek.WEDNESDAY -> if (short) R.string.schedule_day_short_wednesday else R.string.schedule_day_full_wednesday
        DayOfWeek.THURSDAY -> if (short) R.string.schedule_day_short_thursday else R.string.schedule_day_full_thursday
        DayOfWeek.FRIDAY -> if (short) R.string.schedule_day_short_friday else R.string.schedule_day_full_friday
        DayOfWeek.SATURDAY -> if (short) R.string.schedule_day_short_saturday else R.string.schedule_day_full_saturday
        DayOfWeek.SUNDAY -> if (short) R.string.schedule_day_short_sunday else R.string.schedule_day_full_sunday
    }
)

@Composable
private fun scheduleExecutionResultLabel(result: ExecutionResult): String = stringResource(
    when (result) {
        ExecutionResult.STARTED -> R.string.schedule_result_started
        ExecutionResult.FAILED_VALIDATION -> R.string.schedule_result_failed_validation
        ExecutionResult.FAILED_START -> R.string.schedule_result_failed_start
        ExecutionResult.SKIPPED_BUSY -> R.string.schedule_result_skipped_busy
        ExecutionResult.SKIPPED_LOCKED -> R.string.schedule_result_skipped_locked
        ExecutionResult.CANCELLED -> R.string.schedule_result_cancelled
    }
)

@Composable
private fun scheduleHealthIssueText(issue: ScheduleHealthIssue): Pair<String, String> = when (issue) {
    ScheduleHealthIssue.BACKEND ->
        tr(R.string.schedule_health_backend) to tr(R.string.schedule_health_backend_desc)

    ScheduleHealthIssue.BATTERY ->
        tr(R.string.schedule_health_battery) to tr(R.string.schedule_health_battery_desc)

    ScheduleHealthIssue.EXACT_ALARM ->
        tr(R.string.schedule_exact_alarm_blocked) to tr(R.string.schedule_exact_alarm_hint)

    ScheduleHealthIssue.NOTIFICATION ->
        tr(R.string.schedule_health_notification) to tr(R.string.schedule_health_notification_desc)

    ScheduleHealthIssue.OVERLAY ->
        tr(R.string.schedule_health_overlay) to tr(R.string.schedule_health_overlay_desc)

    ScheduleHealthIssue.KEEP_ALIVE ->
        tr(R.string.schedule_health_keepalive) to tr(R.string.schedule_health_keepalive_desc)
}

@Composable
private fun schedulePermissionActionText(issue: ScheduleHealthIssue): Pair<String, String> = when (issue) {
    ScheduleHealthIssue.BATTERY ->
        tr(R.string.schedule_permission_tip_battery_optimization) to tr(R.string.schedule_permission_battery_desc)

    ScheduleHealthIssue.EXACT_ALARM ->
        tr(R.string.schedule_permission_tip_exact_alarm) to tr(R.string.schedule_exact_alarm_hint)

    ScheduleHealthIssue.NOTIFICATION ->
        tr(R.string.schedule_permission_tip_notification) to tr(R.string.schedule_health_notification_desc)

    ScheduleHealthIssue.OVERLAY ->
        tr(R.string.schedule_permission_tip_overlay) to tr(R.string.schedule_permission_overlay_desc)

    ScheduleHealthIssue.BACKEND,
    ScheduleHealthIssue.KEEP_ALIVE -> scheduleHealthIssueText(issue)
}

@Composable
private fun scheduleOemPowerHintText(hint: OemPowerHint?): String? = when (hint) {
    OemPowerHint.MIUI -> tr(R.string.schedule_oem_hint_miui)
    OemPowerHint.HUAWEI -> tr(R.string.schedule_oem_hint_huawei)
    OemPowerHint.OPPO -> tr(R.string.schedule_oem_hint_oppo)
    OemPowerHint.VIVO -> tr(R.string.schedule_oem_hint_vivo)
    OemPowerHint.SAMSUNG -> tr(R.string.schedule_oem_hint_samsung)
    OemPowerHint.MEIZU -> tr(R.string.schedule_oem_hint_meizu)
    null -> null
}

@Composable
private fun scheduleUnlockSummary(settings: UnlockSettings, deviceSecure: Boolean, gesture: UnlockGesture?): String {
    val typeText = tr(
        when (settings.type) {
            UnlockType.SWIPE -> R.string.schedule_unlock_type_swipe
            UnlockType.GESTURE -> R.string.schedule_unlock_type_gesture
            UnlockType.PIN -> R.string.schedule_unlock_type_pin
        }
    )
    return when {
        settings.type == UnlockType.PIN && settings.pin.isBlank() ->
            "$typeText · ${tr(R.string.schedule_unlock_pin_missing)}"

        settings.type == UnlockType.GESTURE && gesture == null ->
            "$typeText · ${tr(R.string.schedule_unlock_gesture_empty)}"

        settings.type == UnlockType.GESTURE && gesture != null ->
            "$typeText · ${tr(R.string.schedule_unlock_gesture_summary, gesture.steps.size, gesture.screenWidth, gesture.screenHeight)}"

        deviceSecure && settings.type == UnlockType.SWIPE ->
            "$typeText · ${tr(R.string.schedule_unlock_secure_swipe_warning)}"

        else -> typeText
    }
}

@Composable
private fun localizedScheduleStrategySummary(strategy: ScheduleStrategy): String = when (strategy.scheduleType) {
    ScheduleType.FIXED_TIME -> {
        val days = strategy.daysOfWeek.sortedBy { it.value }
            .map { scheduleDayLabel(it, short = true) }
            .joinToString(" ")
        val times = strategy.executionTimes.joinToString(" ") { it.format(scheduleTimeFormatter) }
        listOf(days, times).filter { it.isNotBlank() }.joinToString(" ")
    }

    ScheduleType.INTERVAL -> {
        val totalMinutes = strategy.intervalMinutes ?: 0
        val days = totalMinutes / (24 * 60)
        val hours = (totalMinutes % (24 * 60)) / 60
        val intervalText = when {
            days > 0 && hours > 0 -> tr(R.string.schedule_interval_every_days_hours, days, hours)
            days > 0 -> tr(R.string.schedule_interval_every_days, days)
            else -> tr(R.string.schedule_interval_every_hours, hours)
        }
        val startText = strategy.startTimeMs?.let { ms ->
            val formatted = Instant.ofEpochMilli(ms).atZone(ZoneId.systemDefault()).format(scheduleDateTimeFormatter)
            tr(R.string.schedule_interval_starts_from, formatted)
        }.orEmpty()
        listOf(intervalText, startText).filter { it.isNotBlank() }.joinToString(" ")
    }
}

@Composable
internal fun ScheduleListScreen(
    state: TaskState,
    device: DeviceInfo,
    actions: AppActions,
    navigator: Navigator,
) {
    val context = LocalContext.current
    val manager = remember { ScheduleManager.get(context) }
    val strategies by manager.strategies.collectAsStateWithLifecycle()
    val keepAlive by ScheduleKeeper.running.collectAsStateWithLifecycle()
    var tick by remember { mutableIntStateOf(0) }
    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) { tick++ }
    var deleteConfirmId by remember { mutableStateOf<String?>(null) }
    var autoStartTarget by remember { mutableStateOf<AutoStartTarget?>(null) }
    val schedulePrefs = remember { context.getSharedPreferences("schedule_prefs", Context.MODE_PRIVATE) }

    val hasEnabledStrategy = strategies.any { it.enabled }
    LaunchedEffect(hasEnabledStrategy) {
        if (!hasEnabledStrategy) return@LaunchedEffect
        val target = withContext(Dispatchers.IO) {
            if (!AutoStartHelper.shouldRemindThisBoot(context, schedulePrefs)) return@withContext null
            AutoStartHelper.resolveTarget(context)?.also { AutoStartHelper.markRemindedThisBoot(context, schedulePrefs) }
        }
        autoStartTarget = target
    }

    val exactAlarmAllowed = remember(tick) { manager.canScheduleExact() }
    val overlayAllowed = remember(tick) { OverlaySettings.isAllowed(context) }
    val backendReady = if (state.config.runMode == RunMode.WEBVIEW_CLOUD) {
        state.webLogin == WebLoginState.LOGGED_IN || device.webLoginRemembered
    } else {
        state.permission == PermissionState.READY
    }
    val healthIssues = ScheduleHealthLogic.failingIssues(
        ScheduleHealthSnapshot(
            backendGranted = backendReady,
            batteryWhitelist = device.ignoringBatteryOptimizations == true,
            notification = device.notificationsAllowed,
            exactAlarmAllowed = exactAlarmAllowed,
            keepAliveGranted = keepAlive,
            keepAliveNeeded = ScheduleHealthLogic.keepAliveNeeded(strategies),
            overlayAllowed = overlayAllowed,
            overlayNeeded = ScheduleHealthLogic.overlayNeeded(strategies),
        )
    )
    val unlockSettings = remember(tick) { ScheduleUnlockSettings(context).get() }
    val deviceSecure = remember { ScheduleUnlockSettings.isDeviceSecure(context) }
    val unlockGesture = remember(tick) { UnlockGestureStore(context).read() }
    val unlockReady = unlockSettings.isReady &&
        !(deviceSecure && unlockSettings.type == UnlockType.SWIPE) &&
        (unlockSettings.type != UnlockType.GESTURE || unlockGesture != null)

    fun fixHealthIssue(issue: ScheduleHealthIssue) {
        when (issue) {
            ScheduleHealthIssue.BACKEND ->
                navigator.open(if (state.config.runMode == RunMode.WEBVIEW_CLOUD) SubPage.WEB_LOGIN else SubPage.GUIDE)

            ScheduleHealthIssue.BATTERY -> actions.requestIgnoreBatteryOptimization()
            ScheduleHealthIssue.EXACT_ALARM -> actions.openExactAlarmSettings()
            ScheduleHealthIssue.NOTIFICATION -> actions.requestNotificationPermission()
            ScheduleHealthIssue.OVERLAY -> actions.openOverlaySettings()
            ScheduleHealthIssue.KEEP_ALIVE -> {
                ScheduleKeeper.sync(context)
                tick++
            }
        }
    }

    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        SubPageBar(
            tr(R.string.schedule_title),
            navigator.back,
            action = {
                Row {
                    IconButton(onClick = { navigator.open(SubPage.SCHEDULE_LOGS) }) {
                        Icon(M7Icons.History, tr(R.string.schedule_trigger_log_title))
                    }
                    IconButton(onClick = { navigator.openRoute(Route(SubPage.SCHEDULE_EDIT, "new")) }) {
                        Icon(M7Icons.Add, tr(R.string.schedule_create_strategy))
                    }
                }
            },
        )

        SectionLabel(tr(R.string.schedule_unlock_title))
        PanelCard(padding = PaddingValues(0.dp)) {
            SettingRow(
                tr(R.string.schedule_unlock_title),
                icon = M7Icons.Lock,
                iconTone = if (unlockReady) Tone.SUCCESS else Tone.WARNING,
                summary = scheduleUnlockSummary(unlockSettings, deviceSecure, unlockGesture),
                onClick = { navigator.open(SubPage.SCHEDULE_UNLOCK) },
            )
        }

        if (healthIssues.isNotEmpty()) {
            SectionLabel(tr(R.string.schedule_health_title))
            PanelCard(padding = PaddingValues(0.dp)) {
                healthIssues.forEachIndexed { index, issue ->
                    if (index > 0) RowDivider()
                    val (title, description) = scheduleHealthIssueText(issue)
                    SettingRow(
                        title,
                        summary = description,
                        trailing = {
                            TextButton(onClick = { fixHealthIssue(issue) }) {
                                Text(tr(R.string.schedule_health_fix))
                            }
                        },
                    )
                }
            }
        }

        if (strategies.isEmpty()) {
            PanelCard {
                Column(
                    Modifier.fillMaxWidth().padding(vertical = 24.dp),
                    horizontalAlignment = Alignment.CenterHorizontally,
                ) {
                    Icon(
                        M7Icons.DateRange, null,
                        Modifier.size(48.dp),
                        tint = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.5f),
                    )
                    Spacer(Modifier.height(12.dp))
                    Text(tr(R.string.schedule_empty_state), style = MaterialTheme.typography.bodyLarge)
                    Text(
                        tr(R.string.schedule_empty_hint_add),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
            }
        } else {
            for (strategy in strategies) {
                val nextTrigger = if (strategy.enabled) {
                    manager.computeNextTrigger(strategy)?.format(scheduleDateTimeFormatter)
                } else null
                val lastResultText = strategy.lastResult?.let { result ->
                    val label = tr(R.string.schedule_last_result, scheduleExecutionResultLabel(result))
                    if (strategy.lastResultMessage.isNullOrBlank()) label else "$label · ${strategy.lastResultMessage}"
                }
                PanelCard(
                    onClick = { navigator.openRoute(Route(SubPage.SCHEDULE_EDIT, strategy.id)) },
                    padding = PaddingValues(start = 16.dp, top = 12.dp, bottom = 12.dp, end = 4.dp),
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(strategy.name, style = MaterialTheme.typography.titleMedium)
                            Text(
                                "${tr(strategy.task.title)} · ${localizedScheduleStrategySummary(strategy)}",
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                            if (strategy.enabled && nextTrigger != null) {
                                Text(
                                    tr(R.string.schedule_next_trigger, nextTrigger),
                                    Modifier.padding(top = 2.dp),
                                    style = MaterialTheme.typography.labelSmall,
                                    color = MaterialTheme.colorScheme.primary,
                                )
                            }
                            if (lastResultText != null) {
                                Text(
                                    lastResultText,
                                    Modifier.padding(top = 4.dp),
                                    style = MaterialTheme.typography.labelSmall,
                                    color = when (strategy.lastResult) {
                                        ExecutionResult.STARTED -> MaterialTheme.colorScheme.primary
                                        ExecutionResult.FAILED_VALIDATION,
                                        ExecutionResult.FAILED_START -> MaterialTheme.colorScheme.error
                                        else -> MaterialTheme.colorScheme.tertiary
                                    },
                                )
                            }
                        }
                        IconButton(onClick = { deleteConfirmId = strategy.id }) {
                            Icon(
                                M7Icons.Delete, tr(R.string.schedule_delete_strategy_title),
                                tint = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                        Switch(
                            checked = strategy.enabled,
                            onCheckedChange = { manager.setEnabled(strategy.id, it) },
                        )
                    }
                }
            }
        }
    }

    deleteConfirmId?.let { id ->
        ConfirmDialog(
            tr(R.string.schedule_delete_strategy_title),
            tr(R.string.schedule_delete_strategy_message),
            onConfirm = {
                manager.remove(id)
                deleteConfirmId = null
            },
            onDismiss = { deleteConfirmId = null },
        )
    }

    autoStartTarget?.let { target ->
        AlertDialog(
            onDismissRequest = { autoStartTarget = null },
            title = { Text(tr(R.string.schedule_auto_start_permission_title)) },
            text = {
                Text(
                    tr(
                        if (target is AutoStartTarget.AppDetails) R.string.schedule_auto_start_permission_message_fallback
                        else R.string.schedule_auto_start_permission_message
                    )
                )
            },
            confirmButton = {
                TextButton(onClick = {
                    AutoStartHelper.intentFor(context, target)?.let { runCatching { context.startActivity(it) } }
                    autoStartTarget = null
                }) { Text(tr(R.string.schedule_go_to_settings)) }
            },
            dismissButton = {
                Row {
                    TextButton(onClick = {
                        AutoStartHelper.markNeverRemind(schedulePrefs)
                        autoStartTarget = null
                    }) { Text(tr(R.string.schedule_auto_start_dont_remind)) }
                    TextButton(onClick = { autoStartTarget = null }) { Text(tr(R.string.cancel)) }
                }
            },
        )
    }
}

@OptIn(ExperimentalLayoutApi::class, ExperimentalMaterial3Api::class)
@Composable
internal fun ScheduleEditScreen(
    strategyId: String?,
    state: TaskState,
    actions: AppActions,
    navigator: Navigator,
) {
    val context = LocalContext.current
    val manager = remember { ScheduleManager.get(context) }
    val isNew = strategyId == null || strategyId == "new"
    val existing = remember(strategyId) { if (isNew) null else strategyId?.let(manager.store::get) }
    val initialName = remember {
        existing?.name ?: context.getString(R.string.schedule_default_name, manager.strategies.value.size + 1)
    }

    var name by rememberSaveable { mutableStateOf(initialName) }
    var scheduleType by rememberSaveable { mutableStateOf(existing?.scheduleType ?: ScheduleType.FIXED_TIME) }
    var days by remember { mutableStateOf(existing?.daysOfWeek?.map { it.value }?.sorted() ?: emptyList()) }
    var times by remember {
        mutableStateOf(existing?.executionTimes?.map { it.hour * 60 + it.minute }?.sorted() ?: emptyList())
    }
    // 0 表示尚未选择开始时间。
    var startTimeMs by rememberSaveable { mutableStateOf(existing?.startTimeMs ?: 0L) }
    var intervalDays by rememberSaveable { mutableStateOf((existing?.intervalMinutes ?: 0) / (24 * 60)) }
    var intervalHours by rememberSaveable { mutableStateOf(((existing?.intervalMinutes ?: 0) % (24 * 60)) / 60) }
    val supportedTasks = remember(state.config.runMode) { TaskId.entries.filter { it.isSupportedIn(state.config.runMode) } }
    var taskName by rememberSaveable {
        mutableStateOf((existing?.task ?: TaskId.ROUTINE).takeIf { it in supportedTasks }?.name ?: TaskId.ROUTINE.name)
    }
    var forceStart by rememberSaveable { mutableStateOf(existing?.forceStart ?: false) }
    var unlockRetryCount by rememberSaveable { mutableStateOf(existing?.unlockRetryCount ?: 0) }
    var autoScreenSaver by rememberSaveable { mutableStateOf(existing?.autoScreenSaver ?: false) }
    var autoSleepAfterTask by rememberSaveable { mutableStateOf(existing?.autoSleepAfterTask ?: false) }
    var error by remember { mutableStateOf<String?>(null) }
    var errorLevel by remember { mutableStateOf(NoticeLevel.WARNING) }

    var showTimePicker by remember { mutableStateOf(false) }
    var editingTime by remember { mutableStateOf<Int?>(null) }
    var showDatePicker by remember { mutableStateOf(false) }
    var pendingDateMs by remember { mutableStateOf<Long?>(null) }
    var showStartTimePicker by remember { mutableStateOf(false) }

    var saved by remember { mutableStateOf(false) }
    var wizardDismissed by remember { mutableStateOf(false) }
    var wizardPending by remember { mutableStateOf<List<ScheduleHealthIssue>>(emptyList()) }

    fun refreshWizard() {
        val notificationsGranted = Build.VERSION.SDK_INT < 33 ||
            context.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
        wizardPending = ScheduleHealthLogic.wizardItems(
            ScheduleHealthSnapshot(
                backendGranted = true,
                batteryWhitelist = BatteryOptimization.isIgnoring(context),
                notification = notificationsGranted,
                exactAlarmAllowed = manager.canScheduleExact(),
                keepAliveGranted = true,
                keepAliveNeeded = true,
                overlayAllowed = OverlaySettings.isAllowed(context),
                overlayNeeded = autoScreenSaver,
            )
        )
    }

    fun save() {
        if (saved) return
        errorLevel = NoticeLevel.WARNING
        if (name.isBlank()) {
            error = context.getString(R.string.schedule_error_name_required)
            return
        }
        val intervalMinutes = intervalDays * 24 * 60 + intervalHours * 60
        when (scheduleType) {
            ScheduleType.FIXED_TIME -> {
                if (days.isEmpty()) {
                    error = context.getString(R.string.schedule_error_days_required)
                    return
                }
                if (times.isEmpty()) {
                    error = context.getString(R.string.schedule_error_times_required)
                    return
                }
            }

            ScheduleType.INTERVAL -> {
                if (startTimeMs <= 0L) {
                    error = context.getString(R.string.schedule_error_start_time_required)
                    return
                }
                if (intervalMinutes < 60) {
                    error = context.getString(R.string.schedule_error_interval_too_short)
                    return
                }
            }
        }
        error = null
        val selectedTask = TaskId.entries.firstOrNull { it.name == taskName } ?: TaskId.ROUTINE
        val strategy = (existing ?: ScheduleStrategy(id = UUID.randomUUID().toString(), name = name)).copy(
            name = name.trim(),
            scheduleType = scheduleType,
            daysOfWeek = days.mapNotNull { value -> DayOfWeek.entries.firstOrNull { it.value == value } }.toSet(),
            executionTimes = times.distinct().sorted().map { LocalTime.of(it / 60, it % 60) },
            startTimeMs = startTimeMs.takeIf { it > 0L },
            intervalMinutes = if (scheduleType == ScheduleType.INTERVAL) intervalMinutes else null,
            task = selectedTask,
            forceStart = forceStart,
            unlockRetryCount = unlockRetryCount.coerceIn(0, ScheduleRetryLogic.MAX_UNLOCK_RETRY),
            autoScreenSaver = autoScreenSaver,
            autoSleepAfterTask = autoSleepAfterTask,
        )
        runCatching {
            if (existing == null) manager.add(strategy) else manager.update(strategy)
        }.onFailure {
            errorLevel = NoticeLevel.ERROR
            error = context.getString(R.string.schedule_error_save_failed, it.message ?: "")
        }.onSuccess {
            saved = true
            refreshWizard()
        }
    }

    LifecycleEventEffect(Lifecycle.Event.ON_RESUME) {
        if (saved && !wizardDismissed) refreshWizard()
    }
    LaunchedEffect(saved, wizardPending, wizardDismissed) {
        if (saved && !wizardDismissed && wizardPending.isEmpty()) navigator.back()
    }

    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        SubPageBar(
            tr(if (isNew) R.string.schedule_edit_title_new else R.string.schedule_edit_title_edit),
            navigator.back,
            action = {
                TextButton(onClick = { save() }) { Text(tr(R.string.schedule_save)) }
            },
        )

        error?.let { Notice(errorLevel, it) }

        SectionLabel(tr(R.string.schedule_section_basic_info))
        PanelCard {
            OutlinedTextField(
                value = name,
                onValueChange = { name = it },
                label = { Text(tr(R.string.schedule_name)) },
                placeholder = { Text(tr(R.string.schedule_name_placeholder)) },
                singleLine = true,
                modifier = Modifier.fillMaxWidth(),
            )
        }

        SectionLabel(tr(R.string.schedule_section_type))
        Segmented(
            listOf(
                ScheduleType.FIXED_TIME to tr(R.string.schedule_type_fixed_time),
                ScheduleType.INTERVAL to tr(R.string.schedule_type_interval),
            ),
            scheduleType,
            { scheduleType = it },
        )

        when (scheduleType) {
            ScheduleType.FIXED_TIME -> {
                SectionLabel(tr(R.string.schedule_section_days))
                PanelCard {
                    FlowRow(
                        Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        val chipColors = FilterChipDefaults.filterChipColors(
                            selectedContainerColor = MaterialTheme.colorScheme.primary,
                            selectedLabelColor = MaterialTheme.colorScheme.onPrimary,
                        )
                        val allSelected = DayOfWeek.entries.all { it.value in days }
                        FilterChip(
                            selected = allSelected,
                            onClick = {
                                days = if (allSelected) emptyList() else DayOfWeek.entries.map { it.value }
                            },
                            label = { Text(tr(R.string.schedule_every_day)) },
                            colors = chipColors,
                        )
                        DayOfWeek.entries.forEach { day ->
                            FilterChip(
                                selected = day.value in days,
                                onClick = {
                                    days = if (day.value in days) days - day.value else (days + day.value).sorted()
                                },
                                label = { Text(scheduleDayLabel(day)) },
                                colors = chipColors,
                            )
                        }
                    }
                }

                SectionLabel(tr(R.string.schedule_section_times))
                PanelCard {
                    FlowRow(
                        Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                    ) {
                        times.sorted().forEach { minuteOfDay ->
                            InputChip(
                                selected = false,
                                onClick = {
                                    editingTime = minuteOfDay
                                    showTimePicker = true
                                },
                                label = { Text(LocalTime.of(minuteOfDay / 60, minuteOfDay % 60).format(scheduleTimeFormatter)) },
                                trailingIcon = {
                                    IconButton(
                                        onClick = { times = times - minuteOfDay },
                                        modifier = Modifier.size(18.dp),
                                    ) {
                                        Icon(M7Icons.Close, tr(R.string.schedule_delete_strategy_title), Modifier.size(14.dp))
                                    }
                                },
                            )
                        }
                        AssistChip(
                            onClick = {
                                editingTime = null
                                showTimePicker = true
                            },
                            label = { Text(tr(R.string.schedule_add_time)) },
                            leadingIcon = { Icon(M7Icons.Add, null, Modifier.size(18.dp)) },
                        )
                    }
                }
            }

            ScheduleType.INTERVAL -> {
                SectionLabel(tr(R.string.schedule_section_start_time))
                PanelCard(onClick = { showDatePicker = true }) {
                    Text(
                        tr(R.string.schedule_first_execution_time),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    Text(
                        startTimeMs.takeIf { it > 0L }?.let {
                            Instant.ofEpochMilli(it).atZone(ZoneId.systemDefault()).format(scheduleStartFormatter)
                        } ?: tr(R.string.schedule_tap_to_choose),
                        style = MaterialTheme.typography.bodyLarge,
                    )
                }

                SectionLabel(tr(R.string.schedule_section_interval))
                PanelCard {
                    Row(
                        Modifier.fillMaxWidth(),
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        OutlinedTextField(
                            value = if (intervalDays > 0) intervalDays.toString() else "",
                            onValueChange = { intervalDays = (it.toIntOrNull() ?: 0).coerceAtLeast(0) },
                            label = { Text(tr(R.string.schedule_days_unit)) },
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                            singleLine = true,
                            modifier = Modifier.width(80.dp),
                        )
                        OutlinedTextField(
                            value = if (intervalHours > 0) intervalHours.toString() else "",
                            onValueChange = { intervalHours = (it.toIntOrNull() ?: 0).coerceIn(0, 23) },
                            label = { Text(tr(R.string.schedule_hours_unit)) },
                            keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number),
                            singleLine = true,
                            modifier = Modifier.width(80.dp),
                        )
                        val totalMinutes = intervalDays * 24 * 60 + intervalHours * 60
                        if (totalMinutes > 0) {
                            Text(
                                tr(R.string.schedule_total_hours, totalMinutes / 60),
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }
                }
            }
        }

        SectionLabel(tr(R.string.schedule_section_task_config))
        PanelCard {
            FlowRow(
                Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                supportedTasks.forEach { task ->
                    FilterChip(
                        selected = task.name == taskName,
                        onClick = { taskName = task.name },
                        label = { Text(tr(task.title)) },
                        colors = FilterChipDefaults.filterChipColors(
                            selectedContainerColor = MaterialTheme.colorScheme.primary,
                            selectedLabelColor = MaterialTheme.colorScheme.onPrimary,
                        ),
                    )
                }
            }
        }

        SectionLabel(tr(R.string.schedule_section_advanced))
        PanelCard(padding = PaddingValues(0.dp)) {
            SwitchRow(
                tr(R.string.schedule_force_start),
                forceStart,
                { forceStart = it },
                summary = tr(R.string.schedule_force_start_tip),
            )
            RowDivider()
            Row(
                Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 12.dp),
                verticalAlignment = Alignment.CenterVertically,
            ) {
                Column(Modifier.weight(1f)) {
                    Text(tr(R.string.schedule_unlock_retry), style = MaterialTheme.typography.titleMedium)
                    Text(
                        tr(R.string.schedule_unlock_retry_summary),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                Spacer(Modifier.width(12.dp))
                IconButton(
                    onClick = { unlockRetryCount = (unlockRetryCount - 1).coerceAtLeast(0) },
                    enabled = unlockRetryCount > 0,
                ) {
                    Icon(M7Icons.Remove, tr(R.string.schedule_unlock_retry), Modifier.size(20.dp))
                }
                Text(
                    tr(R.string.schedule_unlock_retry_count_value, unlockRetryCount),
                    style = MaterialTheme.typography.titleMedium,
                )
                IconButton(
                    onClick = {
                        unlockRetryCount = (unlockRetryCount + 1).coerceAtMost(ScheduleRetryLogic.MAX_UNLOCK_RETRY)
                    },
                    enabled = unlockRetryCount < ScheduleRetryLogic.MAX_UNLOCK_RETRY,
                ) {
                    Icon(M7Icons.Add, tr(R.string.schedule_unlock_retry), Modifier.size(20.dp))
                }
            }
            RowDivider()
            SwitchRow(
                tr(R.string.schedule_auto_screen_saver),
                autoScreenSaver,
                { autoScreenSaver = it },
                summary = tr(R.string.schedule_auto_screen_saver_summary),
            )
            RowDivider()
            SwitchRow(
                tr(R.string.schedule_auto_sleep_after_task),
                autoSleepAfterTask,
                { autoSleepAfterTask = it },
                summary = tr(R.string.schedule_auto_sleep_after_task_summary),
            )
        }
    }

    if (showTimePicker) {
        ScheduleTimePickerDialog(
            initialMinutes = editingTime,
            onDismiss = { showTimePicker = false },
            onConfirm = { minuteOfDay ->
                val old = editingTime
                times = if (old != null) {
                    (times - old + minuteOfDay).distinct().sorted()
                } else {
                    (times + minuteOfDay).distinct().sorted()
                }
                showTimePicker = false
            },
        )
    }

    if (showDatePicker) {
        val datePickerState = rememberDatePickerState(
            initialSelectedDateMillis = startTimeMs.takeIf { it > 0L } ?: System.currentTimeMillis()
        )
        DatePickerDialog(
            onDismissRequest = { showDatePicker = false },
            confirmButton = {
                TextButton(onClick = {
                    pendingDateMs = datePickerState.selectedDateMillis
                    showDatePicker = false
                    showStartTimePicker = true
                }) { Text(tr(R.string.schedule_next_step)) }
            },
            dismissButton = {
                TextButton(onClick = { showDatePicker = false }) { Text(tr(R.string.cancel)) }
            },
        ) {
            DatePicker(state = datePickerState)
        }
    }

    if (showStartTimePicker) {
        val existingMinutes = startTimeMs.takeIf { it > 0L }?.let { ms ->
            val time = Instant.ofEpochMilli(ms).atZone(ZoneId.systemDefault()).toLocalTime()
            time.hour * 60 + time.minute
        }
        ScheduleTimePickerDialog(
            initialMinutes = existingMinutes,
            onDismiss = { showStartTimePicker = false },
            onConfirm = { minuteOfDay ->
                val dateMs = pendingDateMs ?: return@ScheduleTimePickerDialog
                val date = Instant.ofEpochMilli(dateMs).atZone(ZoneOffset.UTC).toLocalDate()
                startTimeMs = date.atTime(LocalTime.of(minuteOfDay / 60, minuteOfDay % 60))
                    .atZone(ZoneId.systemDefault()).toInstant().toEpochMilli()
                showStartTimePicker = false
            },
        )
    }

    if (saved && !wizardDismissed && wizardPending.isNotEmpty()) {
        val current = wizardPending.first()
        val oemHint = scheduleOemPowerHintText(OemPowerHints.hintFor(Build.MANUFACTURER))
            .takeIf { current == ScheduleHealthIssue.BATTERY }
        PermissionWizardDialog(
            current = current,
            oemHint = oemHint,
            onGo = {
                when (current) {
                    ScheduleHealthIssue.BATTERY -> actions.requestIgnoreBatteryOptimization()
                    ScheduleHealthIssue.EXACT_ALARM -> actions.openExactAlarmSettings()
                    ScheduleHealthIssue.NOTIFICATION -> actions.requestNotificationPermission()
                    ScheduleHealthIssue.OVERLAY -> actions.openOverlaySettings()
                    ScheduleHealthIssue.BACKEND,
                    ScheduleHealthIssue.KEEP_ALIVE -> Unit
                }
                refreshWizard()
            },
            onLater = {
                wizardDismissed = true
                navigator.back()
            },
        )
    }
}

@Composable
private fun PermissionWizardDialog(
    current: ScheduleHealthIssue,
    oemHint: String?,
    onGo: () -> Unit,
    onLater: () -> Unit,
) {
    val (tip, desc) = schedulePermissionActionText(current)
    AlertDialog(
        onDismissRequest = onLater,
        title = { Text(tr(R.string.schedule_permission_title)) },
        text = {
            Column {
                Text(tip, style = MaterialTheme.typography.titleSmall)
                Spacer(Modifier.height(4.dp))
                Text(desc, style = MaterialTheme.typography.bodySmall)
                if (oemHint != null) {
                    Spacer(Modifier.height(8.dp))
                    Text(oemHint, style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.tertiary)
                }
            }
        },
        confirmButton = {
            TextButton(onClick = onGo) { Text(tr(R.string.schedule_go_to_settings)) }
        },
        dismissButton = {
            TextButton(onClick = onLater) { Text(tr(R.string.schedule_later)) }
        },
    )
}

@OptIn(ExperimentalMaterial3Api::class)
@Composable
private fun ScheduleTimePickerDialog(
    initialMinutes: Int?,
    onDismiss: () -> Unit,
    onConfirm: (Int) -> Unit,
) {
    val pickerState = rememberTimePickerState(
        initialHour = (initialMinutes ?: 0) / 60,
        initialMinute = (initialMinutes ?: 0) % 60,
        is24Hour = true,
    )
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(tr(R.string.schedule_time_picker_title)) },
        text = { TimePicker(state = pickerState) },
        confirmButton = {
            TextButton(onClick = { onConfirm(pickerState.hour * 60 + pickerState.minute) }) {
                Text(tr(R.string.confirm))
            }
        },
        dismissButton = {
            TextButton(onClick = onDismiss) { Text(tr(R.string.cancel)) }
        },
    )
}

private fun unlockFailureText(context: Context, result: UnlockResult): String = context.getString(
    when (result) {
        UnlockResult.CREDENTIAL_REQUIRED -> R.string.schedule_unlock_reason_credential
        UnlockResult.GESTURE_EMPTY -> R.string.schedule_unlock_reason_gesture_empty
        UnlockResult.GESTURE_MISMATCH -> R.string.schedule_unlock_reason_gesture_mismatch
        UnlockResult.PERMISSION_UNAVAILABLE -> R.string.schedule_unlock_reason_permission
        UnlockResult.WAKE_FAILED -> R.string.schedule_unlock_reason_wake
        else -> R.string.schedule_unlock_reason_failed
    }
)

private fun gestureRecordFailureText(context: Context, reason: GestureRecordFailure): String = context.getString(
    when (reason) {
        GestureRecordFailure.PERMISSION -> R.string.schedule_unlock_reason_permission
        GestureRecordFailure.NO_DEVICE -> R.string.schedule_unlock_record_no_device
        GestureRecordFailure.LOCK_FAILED -> R.string.schedule_unlock_record_lock_failed
        GestureRecordFailure.WAKE_FAILED -> R.string.schedule_unlock_reason_wake
        GestureRecordFailure.NO_KEYGUARD -> R.string.schedule_unlock_record_no_keyguard
        GestureRecordFailure.TIMEOUT -> R.string.schedule_unlock_record_timeout
        GestureRecordFailure.NO_TOUCH -> R.string.schedule_unlock_record_no_touch
        GestureRecordFailure.SAVE_FAILED -> R.string.schedule_unlock_record_save_failed
        GestureRecordFailure.UNSUPPORTED -> R.string.schedule_unlock_reason_failed
    }
)

@Composable
internal fun ScheduleUnlockScreen(state: TaskState, navigator: Navigator) {
    val context = LocalContext.current
    val store = remember { ScheduleUnlockSettings(context) }
    val gestureStore = remember { UnlockGestureStore(context) }
    val initial = remember { store.get() }
    var type by rememberSaveable { mutableStateOf(initial.type) }
    var pin by rememberSaveable { mutableStateOf(initial.pin) }
    var gesture by remember { mutableStateOf(gestureStore.read()) }
    var error by remember { mutableStateOf<String?>(null) }
    val deviceSecure = remember { ScheduleUnlockSettings.isDeviceSecure(context) }
    val scope = rememberCoroutineScope()
    var testing by remember { mutableStateOf(false) }
    var testResult by remember { mutableStateOf<Pair<Boolean, String>?>(null) }
    var showTestConfirm by remember { mutableStateOf(false) }
    var recording by remember { mutableStateOf(false) }
    var recordResult by remember { mutableStateOf<Pair<Boolean, String>?>(null) }
    var showRecordConfirm by remember { mutableStateOf(false) }

    fun runRecord() {
        if (state.permission != PermissionState.READY) {
            error = context.getString(R.string.schedule_unlock_reason_permission)
            return
        }
        error = null
        recordResult = null
        recording = true
        scope.launch {
            val result = withContext(Dispatchers.IO) {
                GestureRecorder(context).record(state.privilege, state.permission)
            }
            recording = false
            when (result) {
                is GestureRecordResult.Done -> {
                    gesture = gestureStore.read()
                    recordResult = true to context.getString(
                        R.string.schedule_unlock_record_ok,
                        result.gesture.steps.size, result.gesture.screenWidth, result.gesture.screenHeight,
                    )
                }

                GestureRecordResult.Cancelled ->
                    recordResult = false to context.getString(R.string.schedule_unlock_record_cancelled)

                is GestureRecordResult.Failed -> recordResult = false to context.getString(
                    R.string.schedule_unlock_record_failed,
                    gestureRecordFailureText(context, result.reason),
                )
            }
        }
    }

    fun runTest() {
        if (type == UnlockType.PIN && pin.isBlank()) {
            error = context.getString(R.string.schedule_unlock_pin_required)
            return
        }
        if (type == UnlockType.GESTURE && gesture == null) {
            error = context.getString(R.string.schedule_unlock_gesture_required)
            return
        }
        error = null
        testing = true
        testResult = null
        val testSettings = UnlockSettings(type, pin.filter(Char::isDigit))
        scope.launch {
            val result = withContext(Dispatchers.IO) {
                ScheduleUnlocker(context).testUnlock(state.privilege, state.permission, testSettings)
            }
            testing = false
            val ok = result == UnlockResult.UNLOCKED || result == UnlockResult.ALREADY_UNLOCKED
            testResult = ok to if (ok) {
                context.getString(R.string.schedule_unlock_test_ok)
            } else {
                context.getString(R.string.schedule_unlock_test_failed, unlockFailureText(context, result))
            }
        }
    }

    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        SubPageBar(
            tr(R.string.schedule_unlock_title),
            navigator.back,
            action = {
                TextButton(onClick = {
                    when {
                        type == UnlockType.PIN && pin.isBlank() ->
                            error = context.getString(R.string.schedule_unlock_pin_required)

                        type == UnlockType.GESTURE && gesture == null ->
                            error = context.getString(R.string.schedule_unlock_gesture_required)

                        else -> {
                            store.save(UnlockSettings(type, pin.filter(Char::isDigit)))
                            navigator.back()
                        }
                    }
                }) { Text(tr(R.string.schedule_save)) }
            },
        )
        error?.let { Notice(NoticeLevel.WARNING, it) }
        if (deviceSecure && type == UnlockType.SWIPE) {
            Notice(NoticeLevel.WARNING, tr(R.string.schedule_unlock_secure_swipe_warning))
        }
        SectionLabel(tr(R.string.schedule_unlock_type))
        Segmented(
            listOf(
                UnlockType.SWIPE to tr(R.string.schedule_unlock_type_swipe),
                UnlockType.GESTURE to tr(R.string.schedule_unlock_type_gesture),
                UnlockType.PIN to tr(R.string.schedule_unlock_type_pin),
            ),
            type,
            { type = it },
        )
        if (type == UnlockType.GESTURE) {
            SectionLabel(tr(R.string.schedule_unlock_gesture_title))
            PanelCard {
                Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                    Text(
                        gesture?.let {
                            tr(R.string.schedule_unlock_gesture_summary, it.steps.size, it.screenWidth, it.screenHeight)
                        } ?: tr(R.string.schedule_unlock_gesture_empty),
                        style = MaterialTheme.typography.titleMedium,
                    )
                    Text(
                        tr(R.string.schedule_unlock_gesture_hint),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    if (recording) {
                        Notice(NoticeLevel.INFO, tr(R.string.schedule_unlock_gesture_recording))
                    } else {
                        Row(horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            OutlinedButton(
                                onClick = { showRecordConfirm = true },
                                modifier = Modifier.weight(1f),
                            ) {
                                Text(
                                    tr(
                                        if (gesture == null) R.string.schedule_unlock_gesture_record
                                        else R.string.schedule_unlock_gesture_rerecord
                                    )
                                )
                            }
                            OutlinedButton(
                                onClick = {
                                    gestureStore.clear()
                                    gesture = null
                                    recordResult = null
                                },
                                enabled = gesture != null,
                                modifier = Modifier.weight(1f),
                            ) {
                                Text(tr(R.string.schedule_unlock_gesture_clear))
                            }
                        }
                    }
                    recordResult?.let { (ok, text) ->
                        Notice(if (ok) NoticeLevel.SUCCESS else NoticeLevel.ERROR, text)
                    }
                }
            }
        }
        if (type == UnlockType.PIN) {
            SectionLabel(tr(R.string.schedule_unlock_pin))
            PanelCard {
                OutlinedTextField(
                    value = pin,
                    onValueChange = { pin = it.filter(Char::isDigit).take(16) },
                    label = { Text(tr(R.string.schedule_unlock_pin)) },
                    placeholder = { Text(tr(R.string.schedule_unlock_pin_placeholder)) },
                    singleLine = true,
                    visualTransformation = PasswordVisualTransformation(),
                    keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.NumberPassword),
                    modifier = Modifier.fillMaxWidth(),
                )
            }
        }
        Notice(tr(R.string.schedule_unlock_hint))

        SectionLabel(tr(R.string.schedule_unlock_test_title))
        PanelCard {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(
                    tr(R.string.schedule_unlock_test_hint),
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
                OutlinedButton(
                    onClick = { showTestConfirm = true },
                    enabled = !testing && !recording,
                    modifier = Modifier.fillMaxWidth(),
                ) {
                    if (testing) {
                        CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                        Spacer(Modifier.width(8.dp))
                        Text(tr(R.string.schedule_unlock_test_running))
                    } else {
                        Text(tr(R.string.schedule_unlock_test))
                    }
                }
                testResult?.let { (ok, text) ->
                    Notice(if (ok) NoticeLevel.SUCCESS else NoticeLevel.ERROR, text)
                }
            }
        }
    }

    if (showRecordConfirm) {
        ConfirmDialog(
            tr(R.string.schedule_unlock_record_confirm_title),
            tr(R.string.schedule_unlock_record_confirm_message),
            onConfirm = {
                showRecordConfirm = false
                runRecord()
            },
            onDismiss = { showRecordConfirm = false },
        )
    }
    if (showTestConfirm) {
        ConfirmDialog(
            tr(R.string.schedule_unlock_test_confirm_title),
            tr(R.string.schedule_unlock_test_confirm_message),
            onConfirm = {
                showTestConfirm = false
                runTest()
            },
            onDismiss = { showTestConfirm = false },
        )
    }
}

@Composable
internal fun ScheduleLogScreen(navigator: Navigator) {
    val context = LocalContext.current
    val manager = remember { ScheduleManager.get(context) }
    val scope = rememberCoroutineScope()
    var summaries by remember { mutableStateOf<List<ScheduleTriggerLogger.TriggerLogSummary>?>(null) }
    var detail by remember { mutableStateOf<List<TriggerLogEntry>?>(null) }
    var deleteConfirmFileName by remember { mutableStateOf<String?>(null) }
    var showClearConfirm by remember { mutableStateOf(false) }

    LaunchedEffect(Unit) {
        summaries = withContext(Dispatchers.IO) { manager.logger.getLogSummaries() }
    }

    val currentDetail = detail
    if (currentDetail != null) {
        Column(
            Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            val header = currentDetail.firstOrNull() as? TriggerLogEntry.Header
            SubPageBar(header?.strategyName ?: tr(R.string.schedule_log_detail_title), { detail = null })
            for (entry in currentDetail) {
                when (entry) {
                    is TriggerLogEntry.Header -> {
                        Text(
                            tr(R.string.schedule_log_scheduled_time, formatFullTime(entry.scheduledTimeMs)),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                        Text(
                            tr(R.string.schedule_log_triggered_time, formatFullTime(entry.actualTimeMs)),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }

                    is TriggerLogEntry.Log -> Row {
                        Text(
                            formatShortTime(entry.time),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                        Spacer(Modifier.width(8.dp))
                        Text(entry.message, style = MaterialTheme.typography.bodySmall)
                    }

                    is TriggerLogEntry.Footer -> Row(verticalAlignment = Alignment.CenterVertically) {
                        Text(
                            formatShortTime(entry.time),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                        Spacer(Modifier.width(8.dp))
                        Text(
                            tr(R.string.schedule_log_result, scheduleExecutionResultLabel(entry.result)),
                            style = MaterialTheme.typography.bodySmall,
                            color = when (entry.result) {
                                ExecutionResult.STARTED -> MaterialTheme.colorScheme.primary
                                ExecutionResult.FAILED_VALIDATION,
                                ExecutionResult.FAILED_START -> MaterialTheme.colorScheme.error
                                else -> MaterialTheme.colorScheme.tertiary
                            },
                        )
                        if (!entry.message.isNullOrBlank()) {
                            Spacer(Modifier.width(8.dp))
                            Text(
                                entry.message,
                                style = MaterialTheme.typography.bodySmall,
                                color = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }
                }
            }
        }
        return
    }

    val list = summaries
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        SubPageBar(
            tr(R.string.schedule_trigger_log_title),
            navigator.back,
            action = {
                if (!list.isNullOrEmpty()) {
                    IconButton(onClick = { showClearConfirm = true }) {
                        Icon(M7Icons.Delete, tr(R.string.schedule_log_clear_title))
                    }
                }
            },
        )
        when {
            list == null -> Box(Modifier.fillMaxWidth().padding(vertical = 48.dp), contentAlignment = Alignment.Center) {
                CircularProgressIndicator()
            }

            list.isEmpty() -> Box(
                Modifier.fillMaxWidth().padding(vertical = 48.dp),
                contentAlignment = Alignment.Center,
            ) {
                Text(
                    tr(R.string.schedule_log_empty_state),
                    style = MaterialTheme.typography.bodyLarge,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }

            else -> for (summary in list) {
                val footer = summary.footer
                PanelCard(
                    onClick = {
                        scope.launch {
                            detail = withContext(Dispatchers.IO) { manager.logger.readLogFile(summary.fileName) }
                        }
                    },
                    padding = PaddingValues(start = 12.dp, top = 12.dp, bottom = 12.dp, end = 4.dp),
                ) {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                                Text(summary.header.strategyName, style = MaterialTheme.typography.titleSmall)
                                Text(
                                    footer?.let { scheduleExecutionResultLabel(it.result) }
                                        ?: tr(R.string.schedule_result_in_progress),
                                    style = MaterialTheme.typography.labelMedium,
                                    color = when (footer?.result) {
                                        ExecutionResult.STARTED -> MaterialTheme.colorScheme.primary
                                        ExecutionResult.FAILED_VALIDATION,
                                        ExecutionResult.FAILED_START -> MaterialTheme.colorScheme.error
                                        ExecutionResult.SKIPPED_BUSY,
                                        ExecutionResult.SKIPPED_LOCKED,
                                        ExecutionResult.CANCELLED -> MaterialTheme.colorScheme.tertiary
                                        null -> MaterialTheme.colorScheme.onSurfaceVariant
                                    },
                                )
                            }
                            Spacer(Modifier.height(4.dp))
                            Row {
                                Text(
                                    tr(R.string.schedule_log_scheduled_time, formatTime(summary.header.scheduledTimeMs)),
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                                Spacer(Modifier.width(12.dp))
                                Text(
                                    tr(R.string.schedule_log_triggered_time, formatTime(summary.header.actualTimeMs)),
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                                )
                            }
                            if (!footer?.message.isNullOrBlank()) {
                                Text(
                                    footer?.message ?: "",
                                    Modifier.padding(top = 2.dp),
                                    style = MaterialTheme.typography.bodySmall,
                                    color = MaterialTheme.colorScheme.onSurfaceVariant.copy(alpha = 0.8f),
                                )
                            }
                        }
                        IconButton(onClick = { deleteConfirmFileName = summary.fileName }) {
                            Icon(
                                M7Icons.Delete, tr(R.string.schedule_log_delete_title),
                                tint = MaterialTheme.colorScheme.onSurfaceVariant,
                            )
                        }
                    }
                }
            }
        }
    }

    deleteConfirmFileName?.let { fileName ->
        ConfirmDialog(
            tr(R.string.schedule_log_delete_title),
            tr(R.string.schedule_log_delete_message),
            onConfirm = {
                scope.launch {
                    withContext(Dispatchers.IO) { manager.logger.deleteLog(fileName) }
                    summaries = summaries?.filter { it.fileName != fileName }
                }
                deleteConfirmFileName = null
            },
            onDismiss = { deleteConfirmFileName = null },
        )
    }

    if (showClearConfirm) {
        ConfirmDialog(
            tr(R.string.schedule_log_clear_title),
            tr(R.string.schedule_log_clear_message),
            onConfirm = {
                scope.launch {
                    withContext(Dispatchers.IO) { manager.logger.clearAll() }
                    summaries = emptyList()
                }
                showClearConfirm = false
            },
            onDismiss = { showClearConfirm = false },
        )
    }
}

private fun formatTime(epochMs: Long): String {
    if (epochMs <= 0) return "--"
    return Instant.ofEpochMilli(epochMs).atZone(ZoneId.systemDefault()).format(scheduleLogTimeFormatter)
}

private fun formatFullTime(epochMs: Long): String {
    if (epochMs <= 0) return "--"
    return Instant.ofEpochMilli(epochMs).atZone(ZoneId.systemDefault()).format(scheduleLogFullFormatter)
}

private fun formatShortTime(epochMs: Long): String {
    if (epochMs <= 0) return "--"
    return Instant.ofEpochMilli(epochMs).atZone(ZoneId.systemDefault()).format(scheduleLogShortFormatter)
}
