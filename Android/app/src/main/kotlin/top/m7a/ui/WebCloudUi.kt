package top.m7a.ui

import android.view.ViewGroup
import android.widget.FrameLayout
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.ReadOnlyComposable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import top.m7a.CloudStage
import top.m7a.GameClient
import top.m7a.R
import top.m7a.RunMode
import top.m7a.TaskConfig
import top.m7a.TaskPhase
import top.m7a.TaskState
import top.m7a.WebLoginState
import top.m7a.WebViewCheckStatus
import top.m7a.parseWebViewMajorVersion
import top.m7a.progress
import top.m7a.redemptionServer
import java.util.Locale

/**
 * 界面上的「用哪个游戏」，一次选定运行方式和游戏客户端：网页版免授权；其余都是手机上装的游戏，走 ADB，要 Shizuku 或 Root。
 * 排列顺序就是界面上的顺序。
 */
internal enum class GameChoice(val client: GameClient?) {
    WEB(null),
    CN(GameClient.CN),
    BILIBILI(GameClient.BILIBILI),
    GLOBAL(GameClient.GLOBAL),
    CLOUD_APP(GameClient.CLOUD);

    companion object {
        fun of(client: GameClient): GameChoice = entries.first { it.client == client }
    }
}

internal val TaskConfig.gameChoice: GameChoice
    get() = if (runMode == RunMode.WEBVIEW_CLOUD) GameChoice.WEB else GameChoice.of(gameClient)

/**
 * 换成某个游戏后的设置。网页版只改运行方式，保留上次的手机游戏；
 * 换到另一服的游戏时清空待兑换列表（网页版按官服算），免得把旧服的兑换码交给新服。
 */
internal fun TaskConfig.withGameChoice(choice: GameChoice): TaskConfig {
    val client = choice.client ?: return copy(runMode = RunMode.WEBVIEW_CLOUD)
    val next = copy(runMode = RunMode.ADB, gameClient = client)
    return if (client.server != redemptionServer) next.copy(redemptionCodes = emptyList()) else next
}

/** 网页版交给 selectRunMode，顺带检查 WebView；手机上的游戏连同客户端一次保存。 */
internal fun selectGameChoice(config: TaskConfig, choice: GameChoice, actions: AppActions) {
    if (choice == config.gameChoice) return
    if (choice == GameChoice.WEB) actions.selectRunMode(RunMode.WEBVIEW_CLOUD)
    else actions.updateConfig(config.withGameChoice(choice))
}

internal val GameChoice.title: Int
    get() = when (this) {
        GameChoice.WEB -> R.string.run_mode_web
        GameChoice.CLOUD_APP -> R.string.game_choice_cloud_app
        else -> client!!.label
    }

/** 选项下面的一句说明，没有要特别说的就不写。 */
internal val GameChoice.detail: Int?
    get() = when (this) {
        GameChoice.WEB -> R.string.run_mode_web_detail
        GameChoice.GLOBAL -> R.string.game_choice_global_detail
        GameChoice.CLOUD_APP -> R.string.game_choice_cloud_app_detail
        else -> null
    }

internal val GameChoice.icon: ImageVector
    get() = when (this) {
        GameChoice.WEB -> M7Icons.Web
        GameChoice.CLOUD_APP -> M7Icons.Cloud
        else -> M7Icons.Game
    }

/** 选项上的标签，第二项为真的用绿色突出核心优势（免授权、支持更多任务），灰色说明使用条件。 */
internal val GameChoice.tags: List<Pair<Int, Boolean>>
    get() = when (this) {
        GameChoice.WEB -> listOf(
            R.string.run_mode_tag_no_grant to true,
            R.string.run_mode_tag_more_tasks to true,
            R.string.run_mode_tag_foreground to false,
            R.string.run_mode_tag_cloud_time to false,
        )
        GameChoice.CLOUD_APP -> listOf(R.string.run_mode_tag_cloud_time to false)
        else -> emptyList()
    }

/** 手机上装没装这个游戏；网页版不用装，返回 null。 */
internal fun GameChoice.installed(state: TaskState): Boolean? = client?.let { it in state.installedClients }

/** 设置页「用哪个游戏」的摘要：「官服 · 已安装」，网页版写开始前的状态，如「网页版 · 可以开始」。 */
@Composable
@ReadOnlyComposable
internal fun gameChoiceSummary(state: TaskState, webLoginRemembered: Boolean): String {
    val choice = state.config.gameChoice
    val status = when (choice.installed(state)) {
        null -> webSetup(state, webLoginRemembered).status
        true -> R.string.client_installed
        false -> R.string.client_not_installed
    }
    return tr(R.string.game_choice_summary, tr(choice.title), tr(status))
}

/** 设置页那一行的图标颜色：没装所选的游戏时提醒。 */
internal fun gameChoiceTone(state: TaskState, webLoginRemembered: Boolean): Tone = when (state.config.gameChoice.installed(state)) {
    null -> webSetup(state, webLoginRemembered).tone
    true -> NoticeEvent.COMPLETED.level.tone
    false -> NoticeLevel.WARNING.tone
}

/** 首页那一行：「官服 · Shizuku」这样带上权限方式；网页版只写「网页版」。 */
@Composable
@ReadOnlyComposable
internal fun gameChoiceWithPrivilege(state: TaskState): String {
    val choice = state.config.gameChoice
    return if (choice == GameChoice.WEB) tr(choice.title) else tr(R.string.game_choice_summary, tr(choice.title), tr(state.privilege.title))
}

/** 网页版开始前还差什么，按检查 WebView、登录的顺序一次只提示一件事。 */
internal enum class WebSetup(val tone: Tone, val status: Int) {
    CHECKING(Tone.ACTIVE, R.string.web_status_checking),
    VERSION_LOW(Tone.WARNING, R.string.web_status_version_low),
    UNSUPPORTED(Tone.ERROR, R.string.web_status_unsupported),
    LOGIN(Tone.WARNING, R.string.web_status_login),
    INDETERMINATE(Tone.WARNING, R.string.web_status_indeterminate),
    READY(Tone.SUCCESS, R.string.web_status_ready),
}

/** 网页登录态在 App 重启后回到 UNKNOWN，这时按上次是否登录过显示；跑起来以后以 Python 报的实际状态为准。 */
internal fun webLoggedIn(login: WebLoginState, remembered: Boolean): Boolean =
    login == WebLoginState.LOGGED_IN || (login == WebLoginState.UNKNOWN && remembered)

/** 要不要记作登录过：确认已登录就记住；网页报没登录、或这一轮因为没登录而失败就忘掉；其余情况不变。 */
internal fun rememberedWebLogin(previous: Boolean, login: WebLoginState, errorCode: String?): Boolean = when {
    login == WebLoginState.LOGGED_IN -> true
    login == WebLoginState.LOGGED_OUT || errorCode == "webview_not_logged_in" -> false
    else -> previous
}

internal fun webSetup(state: TaskState, loginRemembered: Boolean): WebSetup = when (state.webViewCheck) {
    WebViewCheckStatus.UNCHECKED, WebViewCheckStatus.CHECKING -> WebSetup.CHECKING
    WebViewCheckStatus.VERSION_TOO_LOW -> WebSetup.VERSION_LOW
    WebViewCheckStatus.UNSUPPORTED -> WebSetup.UNSUPPORTED
    WebViewCheckStatus.READY, WebViewCheckStatus.INDETERMINATE -> when {
        !webLoggedIn(state.webLogin, loginRemembered) -> WebSetup.LOGIN
        state.webViewCheck == WebViewCheckStatus.INDETERMINATE -> WebSetup.INDETERMINATE
        else -> WebSetup.READY
    }
}

/** 网页版这一轮还没结束（含暂停）：各页面顶部固定显示云游戏画面，WebView 一直挂着。 */
internal val TaskState.webRunActive: Boolean
    get() = config.runMode == RunMode.WEBVIEW_CLOUD && runActive

/** 运行画面旁的状态。排队的进度原文另起一行显示。 */
internal fun webRunStatus(state: TaskState): Int? = when (state.phase) {
    TaskPhase.PREPARING -> R.string.phase_preparing
    TaskPhase.WAITING_FOR_GAME -> when (state.cloudStage) {
        CloudStage.QUEUE -> R.string.home_cloud_queue
        CloudStage.GAME -> R.string.web_run_entering
        else -> R.string.web_run_opening
    }
    TaskPhase.RUNNING -> if (state.steps.progress() != null) R.string.web_run_step else R.string.home_running
    TaskPhase.PAUSED -> R.string.phase_paused
    TaskPhase.STOPPING -> R.string.phase_stopping
    TaskPhase.CLEANING -> R.string.web_run_cleaning
    else -> null
}

internal val WebViewCheckStatus.label: Int
    get() = when (this) {
        WebViewCheckStatus.UNCHECKED -> R.string.web_check_unchecked
        WebViewCheckStatus.CHECKING -> R.string.web_check_checking
        WebViewCheckStatus.READY -> R.string.web_check_ready
        WebViewCheckStatus.VERSION_TOO_LOW -> R.string.web_check_low
        WebViewCheckStatus.UNSUPPORTED -> R.string.web_check_unsupported
        WebViewCheckStatus.INDETERMINATE -> R.string.web_check_indeterminate
    }

/** 常见的系统 WebView 提供方（覆盖 Google/AOSP、Chrome 与国内主流厂商自带实现）。 */
internal fun webViewProviderName(provider: String?): Int? = when (provider?.trim()?.lowercase(Locale.ROOT)) {
    "com.google.android.webview", "com.android.webview", "com.google.android.webview.beta",
    "com.google.android.webview.dev", "com.google.android.webview.canary",
    "com.google.android.webview.debug" -> R.string.webview_provider_system
    "com.android.chrome", "com.chrome.beta", "com.chrome.dev", "com.chrome.canary" -> R.string.webview_provider_chrome
    "com.hihonor.webview" -> R.string.webview_provider_honor
    "com.huawei.webview" -> R.string.webview_provider_huawei
    "com.miui.webview" -> R.string.webview_provider_xiaomi
    "com.heytap.webview", "com.coloros.webview" -> R.string.webview_provider_vendor
    "com.vivo.webview" -> R.string.webview_provider_vivo
    "com.sec.android.webview" -> R.string.webview_provider_samsung
    else -> null
}

/** 厂商定制包的组件版本号（如 1.0.2.300、14.0.0.331）与真实 Chromium 内核主版本不一致时，单独标出内核版本避免误解。 */
internal fun shouldShowSeparateCoreVersion(versionName: String?, majorVersion: Int?): Boolean {
    if (majorVersion == null || majorVersion <= 0) return false
    if (versionName.isNullOrBlank()) return false
    return parseWebViewMajorVersion(versionName) != majorVersion
}

@Composable
@ReadOnlyComposable
private fun webViewSummary(state: TaskState): String {
    val name = webViewProviderName(state.webViewProvider)?.let { tr(it) }
    val version = state.webViewVersion?.takeIf { it.isNotBlank() }
    val major = state.webViewMajorVersion
    val versionText = when {
        version != null && shouldShowSeparateCoreVersion(version, major) ->
            tr(R.string.web_webview_version_with_core, version, major!!)
        version != null -> version
        major != null -> tr(R.string.web_webview_core_only, major)
        else -> null
    }
    val label = when {
        name != null && versionText != null -> tr(R.string.web_webview_version, name, versionText)
        versionText != null -> versionText
        name != null -> name
        else -> tr(R.string.web_webview_unknown)
    }
    return tr(R.string.web_webview_summary, label, tr(state.webViewCheck.label))
}

private val WebViewCheckStatus.tone: Tone
    get() = when (this) {
        WebViewCheckStatus.READY -> Tone.SUCCESS
        WebViewCheckStatus.UNCHECKED, WebViewCheckStatus.CHECKING -> Tone.ACTIVE
        WebViewCheckStatus.VERSION_TOO_LOW, WebViewCheckStatus.INDETERMINATE -> Tone.WARNING
        WebViewCheckStatus.UNSUPPORTED -> Tone.ERROR
    }

/** 系统 WebView 的版本和检查结果，右侧可以重新检查。 */
@Composable
internal fun WebViewRow(state: TaskState, actions: AppActions) {
    SettingRow(
        tr(R.string.web_webview),
        icon = M7Icons.Web,
        iconTone = state.webViewCheck.tone,
        summary = webViewSummary(state),
        trailing = {
            TextButton(
                actions.recheckWebView,
                enabled = !state.busy && state.webViewCheck != WebViewCheckStatus.CHECKING,
                contentPadding = PaddingValues(horizontal = 8.dp),
            ) { Text(tr(R.string.web_recheck)) }
        },
    )
}

/** 点按账号行的动作：未登录直接去登录页，已登录弹出退出或换号确认框。 */
internal enum class WebAccountAction { OPEN_LOGIN, MANAGE_ACCOUNT }

internal fun webAccountAction(login: WebLoginState, remembered: Boolean): WebAccountAction =
    if (webLoggedIn(login, remembered)) WebAccountAction.MANAGE_ACCOUNT else WebAccountAction.OPEN_LOGIN

/** 云·星穹铁道网页的登录状态：未登录时点按进内置登录页，已登录时可退出登录或更换账号。 */
@Composable
internal fun WebAccountRow(state: TaskState, loginRemembered: Boolean, actions: AppActions, navigator: Navigator) {
    val action = webAccountAction(state.webLogin, loginRemembered)
    val loggedIn = action == WebAccountAction.MANAGE_ACCOUNT
    var showAccountDialog by rememberSaveable { mutableStateOf(false) }
    val onOpen: () -> Unit = {
        if (loggedIn) showAccountDialog = true else navigator.open(SubPage.WEB_LOGIN)
    }
    SettingRow(
        tr(R.string.web_account),
        icon = M7Icons.Account,
        iconTone = if (loggedIn) Tone.SUCCESS else Tone.WARNING,
        summary = tr(
            when {
                state.webLogin == WebLoginState.LOGGING_IN -> R.string.web_account_logging_in
                loggedIn -> R.string.web_account_logged_in
                else -> R.string.web_account_logged_out
            }
        ),
        enabled = !state.busy,
        onClick = onOpen,
        trailing = if (loggedIn) {
            {
                TextButton(
                    onOpen,
                    enabled = !state.busy,
                    contentPadding = PaddingValues(horizontal = 8.dp),
                ) { Text(tr(R.string.web_account_logout_action)) }
            }
        } else null,
    )
    if (showAccountDialog && loggedIn && !state.busy) {
        WebAccountDialog(
            onSwitchAccount = {
                showAccountDialog = false
                actions.logoutWebLogin { navigator.open(SubPage.WEB_LOGIN) }
            },
            onLogoutOnly = {
                showAccountDialog = false
                actions.logoutWebLogin {}
            },
            onDismiss = { showAccountDialog = false },
        )
    }
}

@Composable
private fun WebAccountDialog(
    onSwitchAccount: () -> Unit,
    onLogoutOnly: () -> Unit,
    onDismiss: () -> Unit,
) {
    AlertDialog(
        onDismissRequest = onDismiss,
        icon = { Icon(M7Icons.Account, null, tint = MaterialTheme.colorScheme.primary) },
        title = { Text(tr(R.string.web_account_dialog_title)) },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                Text(tr(R.string.web_account_dialog_body), style = MaterialTheme.typography.bodyMedium)
                Spacer(Modifier.height(2.dp))
                Button(onSwitchAccount, Modifier.fillMaxWidth().heightIn(min = 44.dp)) {
                    Text(tr(R.string.web_account_switch))
                }
                OutlinedButton(onLogoutOnly, Modifier.fillMaxWidth().heightIn(min = 44.dp)) {
                    Text(tr(R.string.web_account_logout_only), color = MaterialTheme.colorScheme.error)
                }
            }
        },
        confirmButton = { TextButton(onDismiss) { Text(tr(R.string.cancel)) } },
    )
}

/**
 * 版本过低时的更新办法。各品牌应用商店的入口没有实机截图，先用通用说法。
 * 首页底部的大按钮已经是「去更新 WebView」，那里传 showUpdate = false，卡片只留「重新检查」。
 */
@Composable
internal fun WebViewUpdateCard(state: TaskState, actions: AppActions, modifier: Modifier = Modifier, showUpdate: Boolean = true) {
    val chrome = webViewProviderName(state.webViewProvider) == R.string.webview_provider_chrome
    PanelCard(modifier, padding = PaddingValues(start = 16.dp, end = 16.dp, top = 16.dp, bottom = 8.dp)) {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Icon(NoticeLevel.WARNING.icon, null, Modifier.size(22.dp), tint = NoticeLevel.WARNING.tone.colors().accent)
            Spacer(Modifier.width(8.dp))
            Text(tr(R.string.web_update_title), style = MaterialTheme.typography.titleMedium)
        }
        val versionText = when {
            shouldShowSeparateCoreVersion(state.webViewVersion, state.webViewMajorVersion) ->
                tr(
                    R.string.web_update_version_with_core,
                    state.webViewMajorVersion!!,
                    state.webViewVersion!!,
                    state.webViewMinVersion,
                )
            state.webViewVersion.isNullOrBlank() && state.webViewMajorVersion != null ->
                tr(R.string.web_update_version_core_only, state.webViewMajorVersion, state.webViewMinVersion)
            else ->
                tr(R.string.web_update_version, state.webViewVersion ?: tr(R.string.web_webview_unknown), state.webViewMinVersion)
        }
        BodyText(versionText, Modifier.padding(top = 8.dp))
        Text(
            tr(if (chrome) R.string.web_update_chrome else R.string.web_update_steps),
            Modifier.padding(top = 8.dp),
            style = MaterialTheme.typography.bodyMedium,
        )
        Row(
            Modifier.fillMaxWidth().padding(top = 8.dp),
            horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            TextButton(actions.recheckWebView, enabled = state.webViewCheck != WebViewCheckStatus.CHECKING) {
                Text(tr(R.string.web_recheck))
            }
            if (showUpdate) {
                Button(actions.openWebViewUpdate, Modifier.heightIn(min = 44.dp)) {
                    Text(tr(R.string.web_update))
                    Spacer(Modifier.width(6.dp))
                    Icon(M7Icons.OpenInNew, null, Modifier.size(16.dp))
                }
            }
        }
    }
}

/** 游戏选项上的小标签。 */
@Composable
internal fun ModeTag(text: String, highlight: Boolean = false, modifier: Modifier = Modifier) {
    val scheme = MaterialTheme.colorScheme
    val brand = LocalBrand.current
    Text(
        text,
        modifier.clip(CircleShape).background(if (highlight) brand.successContainer else scheme.surfaceContainerHigh)
            .padding(horizontal = 8.dp, vertical = 2.dp),
        style = MaterialTheme.typography.labelSmall,
        color = if (highlight) brand.onSuccessContainer else scheme.onSurfaceVariant,
    )
}

/**
 * 承载宿主的 WebView。容器离开界面时卸下 WebView，宿主把它挂回应用级 Context，网页和串流都不断；
 * 回到页面时再挂上同一个实例，不用重新加载。
 */
@Composable
internal fun WebViewSlot(attach: (ViewGroup) -> Unit, detach: (ViewGroup) -> Unit, modifier: Modifier = Modifier) {
    AndroidView(
        factory = { context -> FrameLayout(context).also(attach) },
        modifier = modifier,
        onRelease = detach,
    )
}
