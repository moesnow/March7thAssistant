package top.m7a.ui

import androidx.activity.compose.BackHandler
import androidx.compose.foundation.clickable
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
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.layout.wrapContentWidth
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.RadioButton
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import top.m7a.ACCOUNT_ROTATION_ORDER
import top.m7a.AccountStore
import top.m7a.Catalog
import top.m7a.GameClient
import top.m7a.MobileAccount
import top.m7a.R
import top.m7a.SwitchMode
import top.m7a.TaskConfig
import top.m7a.TaskState
import top.m7a.cooldownDays
import top.m7a.directLaunchAvailable
import top.m7a.supportsInGameSwitch

private val ACCOUNT_GROUPS = ACCOUNT_ROTATION_ORDER

private data class ScreenNotice(val level: NoticeLevel, val resId: Int, val args: List<Any> = emptyList())

private data class AccountDraft(
    val id: String? = null,
    val name: String = "",
    val loginHint: String = "",
    val uid: String = "",
    val enabled: Boolean = true,
    val independentConfig: Boolean = false,
    val client: GameClient = GameClient.CN,
    val cloudPaidTime: Boolean? = null,
    val cloudQueueMinutes: Int? = null,
)

/** 手机端多账号管理：官服、B 服、云游戏 App、国际服各自独立列表，按已填账号顺序自动执行，互不混用。 */
@Composable
internal fun AccountsScreen(
    state: TaskState,
    accounts: AccountStore,
    navigator: Navigator,
    onEditAccountConfig: (MobileAccount) -> Unit,
    /** 账号任务配置弹窗保存后递增，用来刷新本页的「独立配置」标记。 */
    configVersion: Int = 0,
) {
    val busy = state.busy
    var items by remember { mutableStateOf(accounts.load()) }
    var multiEnabled by remember { mutableStateOf(accounts.multiAccountEnabled()) }
    var switchModes by remember { mutableStateOf(ACCOUNT_GROUPS.associateWith { accounts.switchMode(it) }) }
    // 提示只记资源 id：文案要在组合上下文里取，回调里不能直接调用 tr()。
    var notice by remember { mutableStateOf<ScreenNotice?>(null) }
    var draft by remember { mutableStateOf<AccountDraft?>(null) }
    var deleting by remember { mutableStateOf<MobileAccount?>(null) }
    val editable = !busy

    fun report(level: NoticeLevel, resId: Int, vararg args: Any) {
        notice = ScreenNotice(level, resId, args.toList())
    }

    fun reload() {
        items = accounts.load()
        switchModes = ACCOUNT_GROUPS.associateWith { accounts.switchMode(it) }
    }

    LaunchedEffect(configVersion) { reload() }

    Column(
        Modifier.fillMaxSize().verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 12.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        ScreenTitle(tr(R.string.accounts_title), Modifier.fillMaxWidth().evernightBackground())
        if (busy) Notice(NoticeLevel.WARNING, tr(R.string.accounts_busy_notice))
        notice?.let { current -> Notice(current.level, tr(current.resId, *current.args.toTypedArray())) }
        PanelCard {
            SwitchRow(
                tr(R.string.accounts_multi_account),
                multiEnabled,
                onCheckedChange = { on ->
                    if (accounts.setMultiAccountEnabled(on)) {
                        multiEnabled = on
                        report(NoticeEvent.COMPLETED.level, R.string.accounts_saved)
                    } else {
                        report(NoticeEvent.FAILED.level, R.string.accounts_save_failed)
                    }
                },
                icon = M7Icons.Routine,
                enabled = !busy,
            )
        }

        if (multiEnabled) {
            Notice(NoticeLevel.INFO, tr(R.string.accounts_guide))
            ACCOUNT_GROUPS.forEach { client ->
                val groupItems = items.filter { it.client == client }

                SectionLabel(tr(client.label))
                PanelCard(padding = PaddingValues(0.dp)) {
                    val direct = switchModes[client] == SwitchMode.DIRECT
                    if (supportsInGameSwitch(client)) {
                        val inGame = switchModes[client] == SwitchMode.IN_GAME
                        SwitchRow(
                            tr(R.string.accounts_in_game_switch),
                            inGame,
                            onCheckedChange = { on ->
                                val mode = if (on) SwitchMode.IN_GAME else SwitchMode.RESTART
                                if (accounts.setSwitchMode(client, mode)) {
                                    switchModes = switchModes + (client to mode)
                                    report(NoticeEvent.COMPLETED.level, R.string.accounts_saved)
                                } else {
                                    report(NoticeEvent.FAILED.level, R.string.accounts_save_failed)
                                }
                            },
                            icon = M7Icons.Routine,
                            summary = tr(R.string.accounts_in_game_switch_summary),
                            enabled = editable && !direct,
                        )
                        RowDivider()
                    }
                    if (directLaunchAvailable(items, client)) {
                        SwitchRow(
                            tr(R.string.accounts_direct_launch),
                            direct,
                            onCheckedChange = { on ->
                                if (accounts.setDirectLaunch(client, on, items)) {
                                    switchModes = switchModes + (client to accounts.switchMode(client, items))
                                    report(NoticeEvent.COMPLETED.level, R.string.accounts_saved)
                                } else {
                                    report(NoticeEvent.FAILED.level, R.string.accounts_save_failed)
                                }
                            },
                            icon = M7Icons.Routine,
                            summary = tr(R.string.accounts_direct_launch_summary),
                            enabled = editable,
                        )
                        RowDivider()
                    }
                    SettingRow(
                        tr(R.string.accounts_list),
                        icon = M7Icons.Tasks,
                        value = tr(R.string.accounts_count, groupItems.size, AccountStore.rotationOrder(groupItems, client).size),
                        summary = tr(if (groupItems.isEmpty()) R.string.accounts_empty_skip else R.string.accounts_list_summary),
                        enabled = editable,
                        trailing = {
                            TextButton(onClick = {
                                val wait = accounts.addCooldownRemaining(client)
                                if (wait > 0L) {
                                    report(NoticeLevel.WARNING, R.string.accounts_add_cooldown, cooldownDays(wait))
                                } else {
                                    draft = AccountDraft(client = client)
                                }
                            }) { Text(tr(R.string.accounts_add)) }
                        },
                    )
                }

                groupItems.forEach { account ->
                    AccountCard(
                        account = account,
                        accounts = accounts,
                        editable = editable,
                        onToggle = { on ->
                            val updated = items.map { row -> if (row.id == account.id) row.copy(enabled = on) else row }
                            if (accounts.save(updated)) {
                                reload()
                                report(NoticeEvent.COMPLETED.level, R.string.accounts_saved)
                            } else {
                                report(NoticeEvent.FAILED.level, R.string.accounts_save_failed)
                            }
                        },
                        onEdit = {
                            draft = AccountDraft(
                                id = account.id, name = account.name, loginHint = account.loginHint,
                                uid = account.uid, enabled = account.enabled,
                                independentConfig = account.independentConfig, client = account.client,
                                cloudPaidTime = account.cloudPaidTime,
                                cloudQueueMinutes = account.cloudQueueMinutes,
                            )
                        },
                        onDelete = { deleting = account },
                        onSaveConfig = { onEditAccountConfig(account) },
                    )
                }
            }
        }
        Spacer(Modifier.height(4.dp))
    }

    draft?.let { current ->
        val draftConfig = accounts.configFor(
            MobileAccount(
                id = current.id.orEmpty(), name = current.name, loginHint = current.loginHint,
                enabled = current.enabled, independentConfig = current.independentConfig,
                uid = current.uid, client = current.client,
                cloudPaidTime = current.cloudPaidTime, cloudQueueMinutes = current.cloudQueueMinutes,
            ),
            state.config,
        )
        AccountEditorDialog(
            draft = current,
            sharedConfig = draftConfig,
            onDismiss = { draft = null },
            onSave = { next ->
                val error = AccountStore.validate(next.name, next.loginHint, next.uid)
                if (error != null) {
                    report(NoticeLevel.WARNING, error)
                    return@AccountEditorDialog
                }
                val saved = if (next.id == null) {
                    val wait = accounts.addCooldownRemaining(next.client)
                    if (wait > 0L) {
                        report(NoticeLevel.WARNING, R.string.accounts_add_cooldown, cooldownDays(wait))
                        return@AccountEditorDialog
                    }
                    val groupCount = items.count { it.client == next.client }
                    val account = MobileAccount(
                        id = AccountStore.newId(),
                        name = next.name.trim(),
                        loginHint = next.loginHint.trim(),
                        uid = next.uid.trim(),
                        enabled = next.enabled,
                        independentConfig = next.independentConfig,
                        client = next.client,
                        cloudPaidTime = next.cloudPaidTime,
                        cloudQueueMinutes = next.cloudQueueMinutes,
                    )
                    accounts.save(items + account).also { ok -> if (ok) accounts.recordAdd(next.client, groupCount) }
                } else {
                    accounts.save(items.map { row ->
                        if (row.id == next.id) row.copy(
                            name = next.name.trim(), loginHint = next.loginHint.trim(),
                            uid = next.uid.trim(), enabled = next.enabled,
                            independentConfig = next.independentConfig,
                            cloudPaidTime = next.cloudPaidTime,
                            cloudQueueMinutes = next.cloudQueueMinutes,
                        ) else row
                    })
                }
                if (saved) {
                    reload()
                    draft = null
                    report(NoticeEvent.COMPLETED.level, R.string.accounts_saved)
                } else {
                    report(NoticeEvent.FAILED.level, R.string.accounts_save_failed)
                }
            },
        )
    }

    deleting?.let { account ->
        AlertDialog(
            onDismissRequest = { deleting = null },
            title = { Text(tr(R.string.accounts_delete_title)) },
            text = { Text(tr(R.string.accounts_delete_message, account.name)) },
            confirmButton = {
                TextButton(onClick = {
                    val remaining = items.filter { it.id != account.id }
                    val ok = accounts.save(remaining) && accounts.removeConfigFor(account.id)
                    reload()
                    deleting = null
                    report(
                        if (ok) NoticeEvent.COMPLETED.level else NoticeEvent.FAILED.level,
                        if (ok) R.string.accounts_saved else R.string.accounts_save_failed,
                    )
                }) { Text(tr(R.string.accounts_delete_short)) }
            },
            dismissButton = { TextButton(onClick = { deleting = null }) { Text(tr(R.string.cancel)) } },
        )
    }
}

@Composable
private fun AccountCard(
    account: MobileAccount,
    accounts: AccountStore,
    editable: Boolean,
    onToggle: (Boolean) -> Unit,
    onEdit: () -> Unit,
    onDelete: () -> Unit,
    onSaveConfig: () -> Unit,
) {
    PanelCard(padding = PaddingValues(0.dp)) {
        SettingRow(
            account.name,
            icon = M7Icons.Daily,
            value = account.loginHint,
            summary = buildList {
                add(tr(R.string.accounts_hint_label, account.loginHint))
                if (account.uid.isNotBlank()) add(tr(R.string.accounts_uid_label, account.uid))
                add(tr(if (account.independentConfig) R.string.accounts_independent_on else R.string.accounts_independent_off))
                if (account.client == GameClient.CLOUD) {
                    add(tr(
                        R.string.accounts_cloud_summary,
                        account.cloudPaidTime?.let {
                            tr(if (it) R.string.accounts_cloud_paid_on else R.string.accounts_cloud_paid_off)
                        } ?: tr(R.string.accounts_cloud_follow),
                        account.cloudQueueMinutes?.let { cloudQueueLabel(it) } ?: tr(R.string.accounts_cloud_follow),
                    ))
                }
            }.joinToString(" · "),
            enabled = editable,
            trailing = {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Switch(checked = account.enabled, onCheckedChange = onToggle, enabled = editable)
                    Spacer(Modifier.width(4.dp))
                    TextButton(onClick = onEdit) { Text(tr(R.string.accounts_edit_short)) }
                    TextButton(onClick = onDelete) { Text(tr(R.string.accounts_delete_short)) }
                }
            },
        )
        // 未勾选「使用独立任务配置」时，整块入口都不显示，避免与编辑弹窗里的开关状态矛盾。
        if (account.independentConfig) {
            RowDivider()
            SettingRow(
                tr(R.string.accounts_config),
                value = if (accounts.hasConfigFor(account.id)) tr(R.string.accounts_config_ready) else null,
                summary = tr(R.string.accounts_config_summary),
                enabled = editable,
                onClick = onSaveConfig,
            )
        }
    }
}

@Composable
private fun AccountEditorDialog(
    draft: AccountDraft,
    sharedConfig: TaskConfig,
    onDismiss: () -> Unit,
    onSave: (AccountDraft) -> Unit,
) {
    var name by remember(draft.id) { mutableStateOf(draft.name) }
    var hint by remember(draft.id) { mutableStateOf(draft.loginHint) }
    var uid by remember(draft.id) { mutableStateOf(draft.uid) }
    var enabled by remember(draft.id) { mutableStateOf(draft.enabled) }
    var independent by remember(draft.id) { mutableStateOf(draft.independentConfig) }
    // 云游戏账号的「使用付费时长」「最长排队时间」按账号单独保存，图三两项与全局设置解耦。
    val cloud = draft.client == GameClient.CLOUD
    var paidTime by remember(draft.id) { mutableStateOf(draft.cloudPaidTime ?: sharedConfig.cloudPaidTime) }
    var queueMinutes by remember(draft.id) { mutableStateOf(draft.cloudQueueMinutes ?: sharedConfig.cloudQueueMinutes) }
    var paidConfirm by remember(draft.id) { mutableStateOf(false) }
    var queuePicker by remember(draft.id) { mutableStateOf(false) }
    AlertDialog(
        onDismissRequest = onDismiss,
        title = { Text(tr(if (draft.id == null) R.string.accounts_add else R.string.accounts_edit)) },
        text = {
            Column(
                Modifier.verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Text(tr(draft.client.label), style = MaterialTheme.typography.bodySmall)
                OutlinedTextField(
                    value = name, onValueChange = { name = it },
                    label = { Text(tr(R.string.accounts_name)) }, singleLine = true,
                )
                OutlinedTextField(
                    value = hint, onValueChange = { hint = it },
                    label = { Text(tr(R.string.accounts_hint)) },
                    placeholder = { Text(tr(R.string.accounts_hint_placeholder)) }, singleLine = true,
                )
                OutlinedTextField(
                    value = uid, onValueChange = { uid = it },
                    label = { Text(tr(R.string.accounts_uid_optional)) }, singleLine = true,
                )
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(tr(R.string.accounts_enabled), style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
                    Switch(checked = enabled, onCheckedChange = { enabled = it })
                }
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(tr(R.string.accounts_independent), style = MaterialTheme.typography.bodyMedium, modifier = Modifier.weight(1f))
                    Switch(checked = independent, onCheckedChange = { independent = it })
                }
                if (cloud) {
                    Text(tr(R.string.accounts_cloud_only), style = MaterialTheme.typography.labelMedium)
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(tr(R.string.cloud_paid_time), style = MaterialTheme.typography.bodyMedium)
                            Text(tr(R.string.cloud_paid_time_summary), style = MaterialTheme.typography.bodySmall)
                        }
                        Switch(
                            checked = paidTime,
                            onCheckedChange = { on -> if (on) paidConfirm = true else paidTime = false },
                        )
                    }
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(tr(R.string.cloud_queue_minutes), style = MaterialTheme.typography.bodyMedium)
                            Text(tr(cloudQueueSummaryRes(queueMinutes)), style = MaterialTheme.typography.bodySmall)
                        }
                        TextButton(onClick = { queuePicker = true }) {
                            Text(cloudQueueLabel(queueMinutes))
                        }
                    }
                }
            }
        },
        confirmButton = {
            Button(onClick = {
                onSave(draft.copy(
                    name = name, loginHint = hint, uid = uid, enabled = enabled, independentConfig = independent,
                    cloudPaidTime = if (cloud) paidTime else null,
                    cloudQueueMinutes = if (cloud) queueMinutes else null,
                ))
            }) { Text(tr(R.string.accounts_save_short)) }
        },
        dismissButton = { TextButton(onClick = onDismiss) { Text(tr(R.string.cancel)) } },
    )
    if (paidConfirm) {
        ConfirmDialog(
            tr(R.string.cloud_paid_confirm_title), tr(R.string.cloud_paid_confirm_body),
            onConfirm = { paidTime = true; paidConfirm = false },
            onDismiss = { paidConfirm = false },
        )
    }
    if (queuePicker) {
        AlertDialog(
            onDismissRequest = { queuePicker = false },
            title = { Text(tr(R.string.cloud_queue_minutes)) },
            text = {
                Column(Modifier.verticalScroll(rememberScrollState())) {
                    cloudQueueChoices(queueMinutes).forEach { minutes ->
                        val label = cloudQueueLabel(minutes)
                        Row(
                            Modifier.fillMaxWidth().clickable {
                                queueMinutes = minutes
                                queuePicker = false
                            }.padding(vertical = 10.dp),
                            verticalAlignment = Alignment.CenterVertically,
                        ) {
                            RadioButton(selected = minutes == queueMinutes, onClick = {
                                queueMinutes = minutes
                                queuePicker = false
                            })
                            Spacer(Modifier.width(8.dp))
                            Text(label, style = MaterialTheme.typography.bodyMedium)
                        }
                    }
                }
            },
            confirmButton = { TextButton(onClick = { queuePicker = false }) { Text(tr(R.string.cancel)) } },
        )
    }
}

@Composable
private fun cloudQueueLabel(minutes: Int): String =
    if (minutes == TaskConfig.UNLIMITED_QUEUE_MINUTES) tr(R.string.cloud_queue_unlimited)
    else tr(R.string.minutes_value, minutes)

/**
 * 弹出完整「任务」界面，直接编辑单个账号的任务配置，不用先在任务页改全局、再回账号页覆盖。
 * 所有任务开关的写入都重定向到这个账号的独立配置，不影响全局配置；修改即时落盘。
 */
@Composable
internal fun AccountConfigDialog(
    account: MobileAccount,
    state: TaskState,
    catalog: () -> Catalog,
    accounts: AccountStore,
    device: DeviceInfo,
    actions: AppActions,
    navigator: Navigator,
    onDismiss: () -> Unit,
    onSaved: () -> Unit,
) {
    var config by remember(account.id) {
        mutableStateOf(accounts.configFor(account, state.config).copy(gameClient = account.client))
    }
    // 弹窗内自己维护任务子页面栈；与任务配置无关的页面（运行方式、授权等）交回主界面。
    var localRoutes by remember(account.id) { mutableStateOf(listOf<Route>()) }
    BackHandler(true) {
        if (localRoutes.isNotEmpty()) localRoutes = localRoutes.dropLast(1) else onDismiss()
    }
    fun persist(next: TaskConfig): Boolean {
        if (state.busy) return false
        val updated = accounts.load().map { row ->
            if (row.id == account.id) row.copy(independentConfig = true) else row
        }
        if (!accounts.save(updated) || !accounts.saveConfigFor(account, next)) return false
        onSaved()
        return true
    }
    val localState = state.copy(config = config)
    val localActions = actions.copy(
        tryUpdateConfig = { next ->
            if (!persist(next)) false else {
                config = next
                true
            }
        },
        startTask = { task ->
            onDismiss()
            actions.startTask(task)
        },
    )
    val editablePages = setOf(
        SubPage.TASK, SubPage.TEAM, SubPage.STATIONS, SubPage.POWER_PLAN, SubPage.TEAM_RULES,
    )
    val localNavigator = Navigator(
        openTab = { tab -> onDismiss(); navigator.openTab(tab) },
        open = { page ->
            if (page in editablePages) localRoutes = localRoutes + Route(page)
            else { onDismiss(); navigator.open(page) }
        },
        back = { localRoutes = localRoutes.dropLast(1) },
        openRoute = { route ->
            if (route.page in editablePages) localRoutes = localRoutes + route
            else { onDismiss(); navigator.openRoute(route) }
        },
    )
    Dialog(
        onDismissRequest = onDismiss,
        properties = DialogProperties(usePlatformDefaultWidth = false),
    ) {
        Surface(
            modifier = Modifier.fillMaxSize(),
            color = MaterialTheme.colorScheme.background,
        ) {
            Column(Modifier.fillMaxSize()) {
                Row(
                    Modifier.fillMaxWidth().padding(horizontal = 16.dp, vertical = 8.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        tr(R.string.accounts_config_title, account.name),
                        style = MaterialTheme.typography.titleMedium,
                        modifier = Modifier.weight(1f),
                    )
                    TextButton(onClick = onDismiss) { Text(tr(R.string.accounts_config_done)) }
                }
                RowDivider()
                Box(Modifier.fillMaxSize().wrapContentWidth().widthIn(max = 640.dp)) {
                    val route = localRoutes.lastOrNull()
                    when (route?.page) {
                        SubPage.TASK -> TaskPageScreen(route.arg, localState, catalog, device, localActions, localNavigator)
                        SubPage.TEAM -> TeamScreen(route.arg, localState, catalog, localActions, localNavigator)
                        SubPage.STATIONS -> StationsScreen(localState, localActions, localNavigator)
                        SubPage.POWER_PLAN -> PowerPlanScreen(localState, catalog, localActions, localNavigator)
                        SubPage.TEAM_RULES -> TeamRulesScreen(localState, catalog, localActions, localNavigator)
                        else -> TasksScreen(localState, catalog, device, localActions, localNavigator)
                    }
                }
            }
        }
    }
}
