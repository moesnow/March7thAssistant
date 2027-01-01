package top.m7a.ui

import androidx.annotation.StringRes
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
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
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.DropdownMenu
import androidx.compose.material3.DropdownMenuItem
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import top.m7a.CLOUD_SERVER_MODE_DEFAULT
import top.m7a.CLOUD_SERVER_MODE_SHORTEST
import top.m7a.CatalogItem
import top.m7a.R
import top.m7a.RunMode
import top.m7a.TaskConfig
import top.m7a.TaskState

/** 普通设置只知道修改是否被接受，不能把异步写入当成已落盘。 */
internal class SettingsSaveNotice(@param:StringRes val message: Int) {
    var failure by mutableStateOf<Long?>(null)
        private set
    private var attempt = 0L

    fun report(accepted: Boolean) {
        failure = if (accepted) null else ++attempt
    }

    fun dismiss(shown: Long) {
        if (failure == shown) failure = null
    }
}

/** 主题还可以在首页解锁。浮动提示不会随设置卡片滚出屏幕。 */
@Composable
internal fun SaveFailureNotice(state: SettingsSaveNotice) {
    val shown = state.failure ?: return
    LaunchedEffect(state, shown) {
        delay(5_000)
        state.dismiss(shown)
    }
    Notice(NoticeEvent.FAILED.level, tr(state.message),
        Modifier.padding(horizontal = 16.dp, vertical = 8.dp).semantics { liveRegion = LiveRegionMode.Polite })
}

@Composable
internal fun ConfigFallbackNotice(modifier: Modifier = Modifier) {
    Notice(NoticeEvent.DEGRADED.level, tr(R.string.settings_load_fallback), modifier)
}

@Composable
private fun ThemePicker(appearance: Appearance) {
    val options = buildList {
        add(ThemeMode.SYSTEM to tr(R.string.theme_system))
        add(ThemeMode.LIGHT to tr(R.string.theme_light))
        add(ThemeMode.DARK to tr(R.string.theme_dark))
        if (appearance.unlocked) add(ThemeMode.EVERNIGHT to tr(R.string.theme_evernight))
    }
    val measurer = rememberTextMeasurer()
    val style = MaterialTheme.typography.labelLarge
    BoxWithConstraints {
        val widths = options.map { (_, label) -> measurer.measure(label, style, softWrap = false).size.width }
        val density = LocalDensity.current
        val available = constraints.maxWidth - with(density) { 8.dp.roundToPx() }
        val equalFits = widths.max() + with(density) { 16.dp.roundToPx() } <= available / options.size
        val compact = widths.map { with(density) { maxOf(40.dp.toPx(), it + 4.dp.toPx()) } }
        val columns = if (equalFits || compact.sum() <= available) options.size else 2
        val artwork = eveyPainter(wide = true)
        Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
            options.chunked(columns).forEachIndexed { row, choices ->
                val start = row * columns
                Segmented(choices, appearance.mode, appearance::select, selectedArtwork = artwork,
                    labelWeights = if (equalFits) null else compact.subList(start, start + choices.size))
            }
        }
    }
}

@Composable
private fun HolidayThemeRow(appearance: Appearance) {
    val options = remember { holidayOptions() }
    var menu by remember { mutableStateOf(false) }
    val selectedLabel = tr(holidayOptionLabel(appearance.holidayTheme))
    SettingRow(
        tr(R.string.settings_holiday_theme),
        icon = M7Icons.Sparkle,
        summary = tr(R.string.settings_holiday_theme_summary),
        onClick = { menu = true },
        trailing = {
            Box {
                OutlinedButton(
                    { menu = true },
                    Modifier.widthIn(min = 88.dp),
                    contentPadding = PaddingValues(start = 12.dp, end = 6.dp),
                ) {
                    Text(
                        selectedLabel,
                        style = MaterialTheme.typography.labelLarge,
                        maxLines = 1,
                        overflow = TextOverflow.Ellipsis,
                    )
                    Icon(M7Icons.ExpandMore, null, Modifier.size(18.dp))
                }
                DropdownMenu(menu, { menu = false }) {
                    for (option in options) {
                        DropdownMenuItem(
                            text = { Text(tr(option.label)) },
                            onClick = {
                                appearance.selectHoliday(option.id)
                                menu = false
                            },
                            leadingIcon = {
                                if (option.id == appearance.holidayTheme) {
                                    Icon(M7Icons.Check, null)
                                } else {
                                    Spacer(Modifier.size(24.dp))
                                }
                            },
                        )
                    }
                }
            }
        },
    )
}

@Composable
internal fun SettingsScreen(
    state: TaskState,
    device: DeviceInfo,
    appearance: Appearance,
    actions: AppActions,
    navigator: Navigator,
    telemetryEnabled: Boolean,
    focusTheme: Boolean,
    onThemeFocused: () -> Unit,
) {
    val themeCard = remember { BringIntoViewRequester() }
    LaunchedEffect(focusTheme) {
        if (focusTheme) {
            themeCard.bringIntoView()
            onThemeFocused()
        }
    }
    val scheme = MaterialTheme.colorScheme
    val telemetryTitle = tr(R.string.settings_telemetry)
    var telemetryInfo by rememberSaveable { mutableStateOf(false) }
    var queuePicker by rememberSaveable { mutableStateOf(false) }
    var serverPicker by rememberSaveable { mutableStateOf(false) }
    var paidConfirm by rememberSaveable { mutableStateOf(false) }
    var compatOffConfirm by rememberSaveable { mutableStateOf(false) }
    val config = state.config
    val web = config.runMode == RunMode.WEBVIEW_CLOUD
    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        ScreenTitle(tr(R.string.settings_title), Modifier.fillMaxWidth().evernightBackground())
        if (state.configFallback) ConfigFallbackNotice()

        SectionLabel(tr(R.string.settings_game))
        PanelCard(padding = PaddingValues(0.dp)) {
            // 运行方式和游戏客户端合成一项，点进去五选一。
            SettingRow(
                tr(R.string.game_choice),
                icon = config.gameChoice.icon,
                iconTone = gameChoiceTone(state, device.webLoginRemembered),
                summary = gameChoiceSummary(state, device.webLoginRemembered),
                onClick = { navigator.open(SubPage.RUN_MODE) },
            )
            if (web || config.gameClient.cloud) {
                RowDivider()
                SwitchRow(
                    tr(R.string.cloud_paid_time),
                    config.cloudPaidTime,
                    { on -> if (on) paidConfirm = true else actions.updateConfig(config.copy(cloudPaidTime = false)) },
                    icon = M7Icons.Ticket,
                    summary = tr(R.string.cloud_paid_time_summary),
                    enabled = !state.busy,
                )
                RowDivider()
                SettingRow(
                    tr(R.string.cloud_queue_minutes),
                    icon = M7Icons.Hourglass,
                    value = cloudQueueValue(config.cloudQueueMinutes),
                    summary = tr(cloudQueueSummaryRes(config.cloudQueueMinutes)),
                    enabled = !state.busy,
                    onClick = { queuePicker = true },
                )
                RowDivider()
                SwitchRow(
                    tr(R.string.cloud_mobile_data),
                    config.cloudMobileData,
                    { actions.updateConfig(config.copy(cloudMobileData = it)) },
                    icon = M7Icons.MobileData,
                    summary = tr(if (web) R.string.cloud_mobile_data_web_summary else R.string.cloud_mobile_data_summary),
                    enabled = !state.busy,
                )
                // 「排队最少」只在 ADB 云 App 的流程里生效；网页版走 android_cloud.py，不读这个配置。
                if (!web && config.gameClient.cloud) {
                    RowDivider()
                    SettingRow(
                        tr(R.string.cloud_server_mode),
                        icon = M7Icons.Server,
                        value = tr(
                            if (config.cloudServerMode == CLOUD_SERVER_MODE_SHORTEST) R.string.cloud_server_shortest
                            else R.string.cloud_server_default
                        ),
                        summary = tr(R.string.cloud_server_mode_summary),
                        enabled = !state.busy,
                        onClick = { serverPicker = true },
                    )
                }
            }
        }

        if (web) {
            SectionLabel(tr(R.string.settings_web))
            PanelCard(padding = PaddingValues(0.dp)) {
                WebViewRow(state, actions)
                RowDivider()
                WebAccountRow(state, device.webLoginRemembered, actions, navigator)
                RowDivider()
                SwitchRow(
                    tr(R.string.web_compatible_mode),
                    config.cloudCompatibleMode,
                    { on -> if (on) actions.updateConfig(config.copy(cloudCompatibleMode = true)) else compatOffConfirm = true },
                    icon = M7Icons.Display,
                    summary = tr(R.string.web_compatible_mode_summary),
                    enabled = !state.busy,
                )
            }
        } else {
            SectionLabel(tr(R.string.settings_run))
            PanelCard(padding = PaddingValues(0.dp)) {
                val permission = tr(
                    R.string.settings_permission_summary,
                    tr(state.privilege.title), tr(permissionLabel(state.privilege, state.permission)),
                )
                val hint = rootPermissionHint(state.privilege, state.permission)
                SettingRow(
                    tr(R.string.home_permission),
                    icon = M7Icons.Shield,
                    iconTone = state.permissionLevel.tone,
                    summary = if (hint == null) permission else "$permission\n${tr(hint)}",
                    onClick = { navigator.open(SubPage.GUIDE) },
                )
                RowDivider()
                SwitchRow(
                    tr(R.string.panel_off),
                    state.config.panelOff,
                    { actions.updateConfig(state.config.copy(panelOff = it)) },
                    icon = M7Icons.ScreenOff,
                    summary = tr(R.string.panel_off_summary),
                    enabled = !state.busy,
                )
                RowDivider()
                SwitchRow(
                    tr(R.string.mute_game),
                    state.config.muteGame,
                    { actions.updateConfig(state.config.copy(muteGame = it)) },
                    icon = M7Icons.Mute,
                    summary = tr(R.string.mute_game_summary),
                    enabled = !state.busy,
                )
                RowDivider()
                SettingRow(
                    tr(R.string.status_title),
                    icon = M7Icons.Display,
                    iconTone = if (state.displayId != null) Tone.ACTIVE else Tone.NEUTRAL,
                    summary = runSummary(state),
                    onClick = { navigator.open(SubPage.STATUS) },
                )
            }
        }

        SectionLabel(tr(R.string.settings_appearance))
        PanelCard(modifier = Modifier.bringIntoViewRequester(themeCard), padding = PaddingValues(0.dp)) {
            Column(Modifier.padding(16.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    IconBadge(M7Icons.Palette)
                    Spacer(Modifier.width(14.dp))
                    Text(tr(R.string.settings_theme), style = MaterialTheme.typography.titleMedium)
                }
                Spacer(Modifier.height(12.dp))
                ThemePicker(appearance)
            }
            RowDivider()
            HolidayThemeRow(appearance)
        }

        SectionLabel(tr(R.string.settings_system))
        PanelCard(padding = PaddingValues(0.dp)) {
            if (device.sdk >= 33) {
                SettingRow(
                    tr(R.string.settings_notification),
                    icon = M7Icons.Notifications,
                    iconTone = if (device.notificationsAllowed) Tone.SUCCESS else Tone.WARNING,
                    summary = tr(
                        if (device.notificationsAllowed) R.string.settings_notification_on else R.string.settings_notification_off
                    ),
                    onClick = actions.openNotificationSettings,
                )
                RowDivider()
            }
            SettingRow(
                tr(R.string.settings_battery),
                icon = M7Icons.Battery,
                iconTone = when (device.ignoringBatteryOptimizations) {
                    true -> Tone.SUCCESS
                    false -> Tone.WARNING
                    null -> Tone.ACTIVE
                },
                summary = tr(
                    when (device.ignoringBatteryOptimizations) {
                        true -> R.string.settings_battery_on
                        false -> R.string.settings_battery_off
                        null -> R.string.settings_battery_summary
                    }
                ),
                onClick = actions.openAppSettings,
            )
        }

        SectionLabel(tr(R.string.settings_about))
        PanelCard(padding = PaddingValues(0.dp)) {
            Row(Modifier.padding(16.dp), verticalAlignment = Alignment.CenterVertically) {
                BrandLogo(52.dp, cornerRadius = 14.dp)
                Spacer(Modifier.width(14.dp))
                Column {
                    Text(assistantName(), style = MaterialTheme.typography.titleMedium)
                    Text(
                        tr(R.string.settings_version, device.version),
                        style = MaterialTheme.typography.bodySmall, color = scheme.onSurfaceVariant,
                    )
                }
            }
            RowDivider()
            SettingRow(tr(R.string.update_title), onClick = { navigator.open(SubPage.UPDATE) })
            RowDivider()
            SettingRow(
                tr(R.string.settings_project),
                summary = tr(R.string.settings_project_summary),
                onClick = actions.openProjectPage,
                trailing = { Icon(M7Icons.OpenInNew, null, Modifier.size(20.dp), tint = scheme.outline) },
            )
            RowDivider()
            SettingRow(
                tr(R.string.shizuku_manual),
                summary = tr(R.string.settings_manual_summary),
                onClick = actions.openShizukuManual,
                trailing = { Icon(M7Icons.OpenInNew, null, Modifier.size(20.dp), tint = scheme.outline) },
            )
            RowDivider()
            SettingRow(
                telemetryTitle,
                trailing = {
                    Row(
                        horizontalArrangement = Arrangement.spacedBy(8.dp),
                        verticalAlignment = Alignment.CenterVertically,
                    ) {
                        TextButton(
                            onClick = { telemetryInfo = true },
                            contentPadding = PaddingValues(horizontal = 8.dp),
                        ) {
                            Text(tr(R.string.settings_telemetry_details))
                        }
                        Switch(
                            checked = telemetryEnabled,
                            onCheckedChange = actions.setTelemetryEnabled,
                            modifier = Modifier.semantics { contentDescription = telemetryTitle },
                        )
                    }
                },
            )
        }
    }
    if (queuePicker) {
        ChoiceDialog(
            tr(R.string.cloud_queue_minutes),
            cloudQueueChoices(config.cloudQueueMinutes).map {
                CatalogItem(it.toString(), cloudQueueValue(it))
            },
            config.cloudQueueMinutes.toString(),
            onSelect = { value ->
                value.toIntOrNull()?.let { actions.updateConfig(config.copy(cloudQueueMinutes = it)) }
                queuePicker = false
            },
            onDismiss = { queuePicker = false },
            searchable = false,
        )
    }
    if (serverPicker) {
        ChoiceDialog(
            tr(R.string.cloud_server_mode),
            listOf(
                CatalogItem(CLOUD_SERVER_MODE_DEFAULT, tr(R.string.cloud_server_default)),
                CatalogItem(CLOUD_SERVER_MODE_SHORTEST, tr(R.string.cloud_server_shortest)),
            ),
            config.cloudServerMode,
            onSelect = { value ->
                actions.updateConfig(config.copy(cloudServerMode = value))
                serverPicker = false
            },
            onDismiss = { serverPicker = false },
        )
    }
    if (paidConfirm) {
        ConfirmDialog(
            tr(R.string.cloud_paid_confirm_title), tr(R.string.cloud_paid_confirm_body),
            onConfirm = {
                actions.updateConfig(config.copy(cloudPaidTime = true))
                paidConfirm = false
            },
            onDismiss = { paidConfirm = false },
        )
    }
    if (compatOffConfirm) {
        ConfirmDialog(
            tr(R.string.web_compatible_mode_off_title), tr(R.string.web_compatible_mode_off_body),
            onConfirm = {
                actions.updateConfig(config.copy(cloudCompatibleMode = false))
                compatOffConfirm = false
            },
            onDismiss = { compatOffConfirm = false },
        )
    }
    if (telemetryInfo) {
        AlertDialog(
            onDismissRequest = { telemetryInfo = false },
            title = { Text(telemetryTitle) },
            text = { BodyText(tr(R.string.settings_telemetry_description), Modifier.verticalScroll(rememberScrollState())) },
            confirmButton = { TextButton({ telemetryInfo = false }) { Text(tr(android.R.string.ok)) } },
        )
    }
}

/** 最长排队时间的可选值（分钟），与电脑版滑块的 1～120 同一范围。 */
private val QUEUE_CHOICES = listOf(10, 20, 30, 45, 60, 90, 120, TaskConfig.UNLIMITED_QUEUE_MINUTES)

internal fun cloudQueueChoices(current: Int): List<Int> =
    (QUEUE_CHOICES + current).distinct().sortedBy {
        if (it == TaskConfig.UNLIMITED_QUEUE_MINUTES) Int.MAX_VALUE else it
    }

internal fun cloudQueueSummaryRes(minutes: Int): Int =
    if (minutes == TaskConfig.UNLIMITED_QUEUE_MINUTES) R.string.cloud_queue_minutes_unlimited_summary
    else R.string.cloud_queue_minutes_summary

@Composable
private fun cloudQueueValue(minutes: Int): String =
    if (minutes == TaskConfig.UNLIMITED_QUEUE_MINUTES) tr(R.string.cloud_queue_unlimited)
    else tr(R.string.minutes_value, minutes)
