package top.m7a.ui

import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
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
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.input.ImeAction
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.text.input.VisualTransformation
import androidx.compose.ui.unit.dp
import kotlin.random.Random
import top.m7a.NotifyLevel
import top.m7a.QQBOT_BIND_TIMEOUT_SECONDS
import top.m7a.QqbotBindMode
import top.m7a.QqbotResult
import top.m7a.R
import top.m7a.TaskConfig
import top.m7a.TaskState

/**
 * 消息推送设置：总开关、推送截图、仅推送错误，以及安卓版目前唯一支持的 QQ 官方机器人。
 * 测试消息和自动绑定沿用电脑端的通知通道与网关监听，由 TaskController 转到 Python 执行。
 */
@Composable
internal fun QqbotScreen(state: TaskState, actions: AppActions, navigator: Navigator) {
    val config = state.config
    val editable = !state.busy
    val latestConfig = rememberUpdatedState(config)
    var revealSecret by rememberSaveable { mutableStateOf(false) }
    var testing by remember { mutableStateOf(false) }
    var testResult by remember { mutableStateOf<QqbotResult?>(null) }
    var binding by remember { mutableStateOf<QqbotBindMode?>(null) }
    var bindReady by remember { mutableStateOf(false) }
    var bindCode by rememberSaveable { mutableStateOf("") }
    var bindResult by remember { mutableStateOf<QqbotResult?>(null) }
    var bindDialog by remember { mutableStateOf<QqbotBindMode?>(null) }
    val running = testing || binding != null
    val credentialsFilled = config.qqbotAppId.isNotBlank() && config.qqbotAppSecret.isNotBlank()

    fun startBind(mode: QqbotBindMode, code: String) {
        binding = mode
        bindReady = false
        bindResult = null
        actions.bindQqbotOpenId(
            latestConfig.value, mode, code,
            { result ->
                binding = null
                bindReady = false
                bindResult = if (result.ok && result.value.isNullOrBlank()) QqbotResult(false, "failed") else result
            },
            { bindReady = true },
        )
    }

    Column(Modifier.fillMaxSize()) {
        SubPageBar(tr(R.string.notify_title), navigator.back)
        Column(
            Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(horizontal = 16.dp, vertical = 12.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            Text(
                tr(R.string.notify_page_hint),
                Modifier.padding(horizontal = 4.dp),
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
            PanelCard(padding = PaddingValues(0.dp)) {
                SwitchRow(
                    tr(R.string.notify_master),
                    config.notificationEnable,
                    { actions.updateConfig(config.copy(notificationEnable = it)) },
                    icon = M7Icons.Notifications,
                    summary = tr(R.string.notify_master_summary),
                    enabled = editable,
                )
                RowDivider()
                SwitchRow(
                    tr(R.string.notify_send_images),
                    config.notifySendImages,
                    { actions.updateConfig(config.copy(notifySendImages = it)) },
                    icon = M7Icons.Share,
                    summary = tr(R.string.notify_send_images_summary),
                    enabled = editable,
                )
                RowDivider()
                SwitchRow(
                    tr(R.string.notify_error_only),
                    config.notifyLevel == NotifyLevel.ERROR,
                    { actions.updateConfig(config.copy(notifyLevel = if (it) NotifyLevel.ERROR else NotifyLevel.ALL)) },
                    icon = M7Icons.Warning,
                    summary = tr(R.string.notify_error_only_summary),
                    enabled = editable,
                )
            }
            if (!config.notificationEnable) {
                Notice(tr(R.string.notify_master_off_hint), tone = NoticeLevel.INFO.tone, icon = M7Icons.Info)
            }

            PanelCard(padding = PaddingValues(0.dp)) {
                SwitchRow(
                    tr(R.string.notify_qqbot),
                    config.qqbotEnable,
                    { actions.updateConfig(config.copy(qqbotEnable = it)) },
                    icon = M7Icons.Account,
                    summary = tr(R.string.notify_qqbot_summary),
                    enabled = editable,
                )
                RowDivider()
                Column(
                    Modifier.padding(horizontal = 16.dp, vertical = 10.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    QqbotField(
                        tr(R.string.notify_qqbot_appid), config.qqbotAppId,
                        { actions.updateConfig(config.copy(qqbotAppId = it)) },
                        hint = tr(R.string.notify_qqbot_appid_hint), enabled = editable,
                    )
                    QqbotField(
                        tr(R.string.notify_qqbot_secret), config.qqbotAppSecret,
                        { actions.updateConfig(config.copy(qqbotAppSecret = it)) },
                        hint = tr(R.string.notify_qqbot_secret_hint), enabled = editable,
                        password = true, revealed = revealSecret, onToggleReveal = { revealSecret = !revealSecret },
                    )
                    QqbotField(
                        tr(R.string.notify_qqbot_openid), config.qqbotOpenId,
                        { actions.updateConfig(config.copy(qqbotOpenId = it)) },
                        hint = tr(R.string.notify_qqbot_openid_hint), enabled = editable,
                    )
                    QqbotField(
                        tr(R.string.notify_qqbot_group_openid), config.qqbotGroupOpenId,
                        { actions.updateConfig(config.copy(qqbotGroupOpenId = it)) },
                        hint = tr(R.string.notify_qqbot_group_openid_hint), enabled = editable,
                    )
                    Notice(
                        tr(R.string.notify_qqbot_group_permission_hint),
                        tone = NoticeLevel.INFO.tone,
                        icon = M7Icons.Info,
                    )
                    Text(
                        tr(R.string.notify_qqbot_recipients_hint),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                }
                RowDivider()
                Column(
                    Modifier.padding(horizontal = 16.dp, vertical = 12.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    Text(
                        tr(R.string.notify_bind_hint, QQBOT_BIND_TIMEOUT_SECONDS),
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.onSurfaceVariant,
                    )
                    Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                        for (mode in QqbotBindMode.entries) {
                            OutlinedButton(
                                {
                                    bindCode = Random.nextInt(1000, 10000).toString()
                                    bindResult = null
                                    bindDialog = mode
                                },
                                Modifier.weight(1f).heightIn(min = 48.dp),
                                enabled = editable && credentialsFilled && !running,
                            ) {
                                Icon(M7Icons.Refresh, null, Modifier.size(18.dp))
                                Spacer(Modifier.width(6.dp))
                                Text(
                                    tr(
                                        if (mode == QqbotBindMode.USER) R.string.notify_bind_user
                                        else R.string.notify_bind_group
                                    ),
                                    maxLines = 1,
                                )
                            }
                        }
                    }
                    if (!credentialsFilled) {
                        Text(
                            tr(R.string.notify_bind_need_credentials),
                            style = MaterialTheme.typography.bodySmall,
                            color = MaterialTheme.colorScheme.onSurfaceVariant,
                        )
                    }
                    binding?.let { mode ->
                        Notice(
                            if (bindReady) {
                                tr(
                                    if (mode == QqbotBindMode.USER) R.string.notify_bind_listening_user
                                    else R.string.notify_bind_listening_group,
                                    bindCode, QQBOT_BIND_TIMEOUT_SECONDS,
                                )
                            } else {
                                tr(R.string.notify_bind_connecting)
                            },
                            tone = NoticeLevel.INFO.tone,
                            icon = M7Icons.Refresh,
                        )
                    }
                    bindResult?.let { result ->
                        Notice(
                            qqbotResultText(result, tr(R.string.notify_bind_success)),
                            tone = if (result.ok) NoticeLevel.SUCCESS.tone else NoticeLevel.ERROR.tone,
                        )
                    }
                }
                RowDivider()
                Column(
                    Modifier.padding(16.dp),
                    verticalArrangement = Arrangement.spacedBy(10.dp),
                ) {
                    OutlinedButton(
                        {
                            testing = true
                            testResult = null
                            actions.testQqbotNotification(latestConfig.value) { result ->
                                testing = false
                                testResult = result
                            }
                        },
                        Modifier.fillMaxWidth().heightIn(min = 48.dp),
                        enabled = editable && !running,
                    ) {
                        if (testing) {
                            CircularProgressIndicator(Modifier.size(18.dp), strokeWidth = 2.dp)
                            Spacer(Modifier.width(8.dp))
                            Text(tr(R.string.notify_testing))
                        } else {
                            Icon(M7Icons.Send, null, Modifier.size(18.dp))
                            Spacer(Modifier.width(8.dp))
                            Text(tr(R.string.notify_send_test))
                        }
                    }
                    testResult?.let { result ->
                        Notice(
                            qqbotResultText(result, tr(R.string.notify_test_success)),
                            tone = if (result.ok) NoticeLevel.SUCCESS.tone else NoticeLevel.ERROR.tone,
                        )
                    }
                }
            }

            Notice(tr(R.string.notify_secret_notice), tone = NoticeLevel.WARNING.tone, icon = M7Icons.Shield)

            SectionLabel(tr(R.string.notify_help_title))
            PanelCard {
                BodyText(tr(R.string.notify_help_body))
            }
        }
    }

    bindDialog?.let { mode ->
        AlertDialog(
            onDismissRequest = { bindDialog = null },
            title = { Text(tr(R.string.notify_bind_title)) },
            text = {
                BodyText(
                    tr(
                        if (mode == QqbotBindMode.USER) R.string.notify_bind_user_tip
                        else R.string.notify_bind_group_tip,
                        QQBOT_BIND_TIMEOUT_SECONDS, bindCode,
                    )
                )
            },
            confirmButton = {
                TextButton({
                    bindDialog = null
                    startBind(mode, bindCode)
                }) { Text(tr(R.string.notify_bind_start)) }
            },
            dismissButton = { TextButton({ bindDialog = null }) { Text(tr(R.string.cancel)) } },
        )
    }
}

/** 单行输入框：控制字符和过长内容直接过滤，AppSecret 默认密文显示。 */
@Composable
private fun QqbotField(
    label: String,
    value: String,
    onValueChange: (String) -> Unit,
    hint: String,
    enabled: Boolean,
    password: Boolean = false,
    revealed: Boolean = false,
    onToggleReveal: (() -> Unit)? = null,
) {
    OutlinedTextField(
        value,
        { input -> onValueChange(input.filter { it.code >= 32 }.take(TaskConfig.MAX_QQBOT_FIELD_LENGTH)) },
        Modifier.fillMaxWidth(),
        enabled = enabled,
        label = { Text(label) },
        supportingText = { Text(hint) },
        singleLine = true,
        visualTransformation = if (password && !revealed) PasswordVisualTransformation() else VisualTransformation.None,
        keyboardOptions = KeyboardOptions(
            keyboardType = if (password) KeyboardType.Password else KeyboardType.Text,
            imeAction = ImeAction.Next,
        ),
        trailingIcon = if (password && onToggleReveal != null) {
            {
                TextButton(onClick = onToggleReveal, contentPadding = PaddingValues(horizontal = 8.dp)) {
                    Text(tr(if (revealed) R.string.notify_secret_hide else R.string.notify_secret_show))
                }
            }
        } else null,
    )
}

/** 失败时优先显示 Python 给出的说明；成功或没有说明时按电脑版通知通道的失败码换成提示。 */
@Composable
private fun qqbotResultText(result: QqbotResult, success: String): String {
    if (result.ok) return success
    val detail = result.detail.trim()
    if (detail.isNotEmpty()) return detail
    return when {
        result.code == "busy" -> tr(R.string.notify_result_busy)
        result.code == "stale" -> tr(R.string.notify_result_stale)
        result.code == "config" -> tr(R.string.notify_result_config)
        result.code == "timeout" -> tr(R.string.notify_result_timeout)
        result.code == "connection" -> tr(R.string.notify_result_connection)
        result.code == "auth" -> tr(R.string.notify_result_auth)
        result.code == "rejected" -> tr(R.string.notify_result_rejected)
        result.code.startsWith("http_") -> tr(R.string.notify_result_http, result.code.removePrefix("http_"))
        else -> tr(R.string.notify_result_failed)
    }
}
