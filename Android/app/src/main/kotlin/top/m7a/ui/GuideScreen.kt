package top.m7a.ui

import androidx.compose.animation.AnimatedVisibility
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.rotate
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.dp
import top.m7a.BundledShizuku
import top.m7a.PermissionState
import top.m7a.Privilege
import top.m7a.R
import top.m7a.SHIZUKU_MANAGER_PACKAGE
import top.m7a.ShizukuApp
import top.m7a.ShizukuPrompt
import top.m7a.TaskState
import top.m7a.bundledShizukuForSdk

@Composable
internal fun GuideScreen(state: TaskState, device: DeviceInfo, actions: AppActions, navigator: Navigator) {
    val ready = state.permission == PermissionState.READY
    Column(Modifier.fillMaxSize()) {
        SubPageBar(tr(R.string.guide_title), navigator.back)
        Column(
            Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(start = 16.dp, end = 16.dp, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            BodyText(tr(R.string.guide_intro), Modifier.padding(horizontal = 4.dp))
            Segmented(
                listOf(Privilege.SHIZUKU to tr(R.string.method_shizuku), Privilege.ROOT to tr(R.string.method_root)),
                state.privilege, actions.selectPrivilege, enabled = !state.busy,
            )
            if (state.busy) {
                Notice(NoticeLevel.WARNING, tr(R.string.guide_locked))
            }
            PanelCard {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Text(
                        tr(if (state.privilege == Privilege.SHIZUKU) R.string.guide_shizuku_heading else R.string.guide_root_heading),
                        Modifier.weight(1f), style = MaterialTheme.typography.titleMedium,
                    )
                    StatusPill(
                        tr(if (state.shizukuOutdated) R.string.permission_outdated else permissionLabel(state.privilege, state.permission)),
                        state.permissionLevel.tone, indicator = state.permissionLevel.icon,
                    )
                }
                BodyText(
                    tr(if (state.privilege == Privilege.SHIZUKU) R.string.guide_shizuku_about else R.string.guide_root_about),
                    Modifier.padding(top = 4.dp, bottom = 16.dp),
                )
                if (state.privilege == Privilege.SHIZUKU) {
                    ShizukuSteps(
                        state.permission, device, !state.busy, actions,
                        state.shizukuAndroid17Warning, state.shizukuStopRisk, state.officialShizukuOnAndroid17,
                        state.shizukuPrompt, state.shizukuOutdated, state.shizukuApp,
                    )
                } else {
                    RootSteps(state, actions)
                }
            }
            // 旧版 Shizuku 在 Android 17 上已就绪也会中途停止，这时不再招呼回首页开始，先换装。
            if (ready && !state.shizukuStopRisk) {
                PanelCard {
                    Row(verticalAlignment = Alignment.CenterVertically) {
                        Column(Modifier.weight(1f)) {
                            Text(tr(R.string.guide_ready_title), style = MaterialTheme.typography.titleMedium)
                            BodyText(tr(R.string.guide_ready_detail), Modifier.padding(top = 4.dp))
                        }
                        MascotImage(R.drawable.chibi_ok, themeArt(R.drawable.chibi_ok), null, Modifier.padding(start = 8.dp).width(112.dp))
                    }
                    Button({ navigator.openTab(Tab.HOME) }, Modifier.padding(top = 12.dp).fillMaxWidth().heightIn(min = 48.dp)) {
                        Text(tr(R.string.guide_back_home))
                    }
                }
            }

            SectionLabel(tr(R.string.guide_what_happens))
            PanelCard {
                TipRow(M7Icons.Display, tr(R.string.guide_happens_virtual))
                TipRow(M7Icons.Phone, tr(R.string.guide_happens_flash))
                TipRow(M7Icons.Game, tr(R.string.guide_happens_login))
                TipRow(M7Icons.Info, tr(R.string.guide_happens_account))
            }

            SectionLabel(tr(R.string.guide_stability))
            PanelCard {
                if (device.oplus) {
                    TipRow(M7Icons.Warning, tr(R.string.guide_tip_oplus), tone = Tone.WARNING)
                    TipRow(M7Icons.Display, tr(R.string.guide_tip_oplus_display), tone = Tone.WARNING)
                    TipRow(M7Icons.Warning, tr(R.string.guide_tip_miui), tone = Tone.NEUTRAL)
                } else {
                    TipRow(
                        M7Icons.Warning, tr(R.string.guide_tip_miui),
                        tone = if (device.miui) Tone.WARNING else Tone.NEUTRAL,
                    )
                    TipRow(M7Icons.Warning, tr(R.string.guide_tip_oplus), tone = Tone.NEUTRAL)
                    TipRow(M7Icons.Display, tr(R.string.guide_tip_oplus_display), tone = Tone.NEUTRAL)
                }
                TipRow(M7Icons.ScreenOff, tr(R.string.guide_tip_lock))
                TipRow(M7Icons.Stop, tr(R.string.guide_tip_clean))
                TipRow(M7Icons.Battery, tr(R.string.guide_tip_battery))
                if (device.sdk >= 33) {
                    TipRow(M7Icons.Notifications, tr(R.string.guide_tip_notification))
                }
                OutlinedButton(actions.openAppSettings, Modifier.padding(top = 8.dp).fillMaxWidth().heightIn(min = 48.dp)) {
                    Text(tr(R.string.open_app_settings))
                }
            }
        }
    }
}

@Composable
private fun ShizukuSteps(
    permission: PermissionState,
    device: DeviceInfo,
    enabled: Boolean,
    actions: AppActions,
    android17Warning: Boolean,
    stopRisk: Boolean,
    officialOnAndroid17: Boolean,
    prompt: ShizukuPrompt,
    outdated: Boolean,
    app: ShizukuApp?,
) {
    val compat = bundledShizukuForSdk(device.sdk) == BundledShizuku.ANDROID17
    // 按手机上实际用的授权服务写名字：大多数是 Shizuku，也可能是 Stellar、Sui 等。
    val serviceName = app?.label ?: tr(R.string.method_shizuku)
    val position = when (permission) {
        PermissionState.NOT_INSTALLED -> 0
        PermissionState.NOT_RUNNING -> 1
        PermissionState.NOT_AUTHORIZED, PermissionState.NOT_CHECKED, PermissionState.CHECKING -> 2
        PermissionState.READY -> 3
    }
    fun stateOf(index: Int) = when {
        index < position -> StepState.DONE
        index == position -> StepState.CURRENT
        else -> StepState.PENDING
    }

    // 旧版在 Android 17 上已就绪也会中途停止，直接说要换装；其余官方旧版只是可能不兼容，连不上时再换。
    if (stopRisk) {
        Notice(NoticeLevel.WARNING, tr(R.string.shizuku_android17_stop_warning))
    } else if (android17Warning) {
        Notice(NoticeLevel.WARNING, tr(R.string.shizuku_android17_warning))
        BodyText(tr(R.string.shizuku_android17_migration), Modifier.padding(top = 8.dp))
    } else if (officialOnAndroid17) {
        // 官方版已就绪时能正常用，只是 Shizuku 里的授权列表显示为空，解释一句，不劝换装。
        Notice(NoticeLevel.INFO, tr(R.string.shizuku_android17_empty_list), Modifier.padding(bottom = 12.dp))
    }
    if (stopRisk || android17Warning) {
        TextButton(actions.openShizukuSettings, enabled = enabled) {
            Text(tr(R.string.shizuku_uninstall_original))
        }
    }
    StepItem(1, tr(R.string.guide_install_title), stateOf(0)) {
        if (position == 0) {
            BodyText(tr(if (compat) R.string.guide_install_compat_detail else R.string.guide_install_detail), Modifier.padding(top = 4.dp))
            StepButton(tr(R.string.install_shizuku_offline), actions.installShizuku, enabled = enabled)
            TextButton(actions.downloadShizuku, enabled = enabled) {
                Text(tr(if (compat) R.string.shizuku_compat_releases else R.string.shizuku_releases))
            }
        } else {
            BodyText(tr(R.string.guide_install_done))
        }
    }
    StepItem(2, tr(R.string.guide_start_title), stateOf(1)) {
        when {
            position < 1 -> BodyText(tr(R.string.guide_start_pending))
            position > 1 -> BodyText(tr(R.string.guide_start_done))
            else -> {
                val legacy = device.sdk <= 29
                Text(
                    tr(R.string.guide_this_device, device.release),
                    Modifier.padding(top = 4.dp),
                    style = MaterialTheme.typography.labelLarge, color = MaterialTheme.colorScheme.primary,
                )
                BodyText(tr(if (legacy) R.string.guide_start_usb else R.string.guide_start_wireless), Modifier.padding(top = 4.dp))
                Notice(
                    NoticeLevel.INFO, tr(if (legacy) R.string.guide_start_usb_reboot else R.string.guide_start_wireless_reboot),
                    Modifier.padding(top = 10.dp),
                )
                StepButton(tr(R.string.open_shizuku, serviceName), actions.openShizuku)
                Expandable(tr(if (legacy) R.string.guide_other_wireless else R.string.guide_other_usb)) {
                    BodyText(tr(if (legacy) R.string.guide_start_wireless else R.string.guide_start_usb))
                }
                TextButton(actions.openShizukuManual) {
                    Text(tr(R.string.shizuku_manual))
                    Spacer(Modifier.width(6.dp))
                    Icon(M7Icons.OpenInNew, null, Modifier.size(16.dp))
                }
            }
        }
    }
    StepItem(3, tr(R.string.guide_grant_title), stateOf(2), last = true) {
        when {
            position < 2 -> BodyText(tr(R.string.guide_grant_pending))
            position > 2 -> BodyText(tr(R.string.guide_grant_done))
            // 接口版本低于 13 时不会弹窗，小助手也用不了，先换新版。
            outdated -> {
                Notice(tr(R.string.guide_grant_outdated, serviceName), Modifier.padding(top = 4.dp), tone = Tone.WARNING, icon = M7Icons.Warning)
                StepButton(tr(R.string.install_shizuku_offline), actions.installShizuku, enabled = enabled)
                TextButton(actions.downloadShizuku, enabled = enabled) {
                    Text(tr(if (compat) R.string.shizuku_compat_releases else R.string.shizuku_releases))
                }
            }
            prompt == ShizukuPrompt.NOT_SHOWN -> ManualGrant(app, serviceName, officialOnAndroid17, enabled, actions)
            else -> {
                if (prompt == ShizukuPrompt.DENIED) {
                    Notice(tr(R.string.guide_grant_denied), Modifier.padding(top = 4.dp), tone = Tone.WARNING, icon = M7Icons.Warning)
                } else {
                    BodyText(tr(R.string.guide_grant_detail), Modifier.padding(top = 4.dp))
                }
                StepButton(tr(R.string.authorize), actions.requestPermission, enabled = enabled)
                // 没弹窗时用户会去找小助手自己的权限；给一个能点的入口，点了直接换成手动授权的步骤。
                TextButton(actions.showManualGrant, enabled = enabled) {
                    Text(tr(R.string.guide_grant_manual_link, serviceName))
                }
            }
        }
    }
}

/** 授权窗口没弹出来：先说明不是小助手缺权限，再带用户到授权服务里手动打开开关。 */
@Composable
private fun ManualGrant(app: ShizukuApp?, serviceName: String, officialOnAndroid17: Boolean, enabled: Boolean, actions: AppActions) {
    if (officialOnAndroid17) {
        // 官方版在 Android 17 上授权列表是空的，手动开关走不通；换装提示和「卸载原版」在步骤上方。
        Notice(tr(R.string.guide_grant_not_shown_android17), Modifier.padding(top = 4.dp), tone = Tone.WARNING, icon = M7Icons.Warning)
    } else {
        Notice(tr(R.string.guide_grant_not_shown, serviceName), Modifier.padding(top = 4.dp), tone = Tone.WARNING, icon = M7Icons.Warning)
        val manager = app?.packageName
        BodyText(
            when {
                manager == SHIZUKU_MANAGER_PACKAGE -> tr(R.string.guide_grant_manual_shizuku)
                manager != null -> tr(R.string.guide_grant_manual_other, serviceName)
                app != null -> tr(R.string.guide_grant_manual_sui)
                else -> tr(R.string.guide_grant_manual_unknown)
            },
            Modifier.padding(top = 10.dp),
        )
        if (manager != null) {
            StepButton(tr(R.string.guide_grant_open_manager, serviceName), actions.openShizuku)
        }
    }
    TextButton(actions.requestPermission, enabled = enabled) {
        Text(tr(R.string.guide_grant_retry))
    }
}

@Composable
private fun RootSteps(state: TaskState, actions: AppActions) {
    val permission = state.permission
    val ready = permission == PermissionState.READY
    StepItem(1, tr(R.string.guide_root_check_title), if (ready) StepState.DONE else StepState.CURRENT, last = true) {
        if (ready) {
            BodyText(tr(R.string.guide_root_done))
        } else if (permission == PermissionState.CHECKING) {
            BodyText(tr(R.string.permission_checking_root))
        } else {
            rootPermissionHint(state.privilege, permission)?.let { hint ->
                Notice(state.permissionLevel, tr(hint), Modifier.padding(top = 4.dp))
            }
            StepButton(tr(R.string.check_root), actions.requestPermission, enabled = !state.busy)
        }
    }
    Notice(NoticeLevel.INFO, tr(R.string.guide_root_fallback), Modifier.padding(top = 14.dp))
}

@Composable
private fun StepButton(text: String, onClick: () -> Unit, enabled: Boolean = true) {
    Button(onClick, Modifier.padding(top = 12.dp).fillMaxWidth().heightIn(min = 48.dp), enabled = enabled) {
        Text(text)
    }
}

@Composable
private fun Expandable(title: String, content: @Composable () -> Unit) {
    var open by rememberSaveable { mutableStateOf(false) }
    Column(Modifier.padding(top = 8.dp)) {
        Row(
            Modifier.fillMaxWidth().clickable(role = Role.Button) { open = !open }.heightIn(min = 48.dp),
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(title, Modifier.weight(1f), style = MaterialTheme.typography.labelLarge)
            Icon(M7Icons.ExpandMore, null, Modifier.rotate(if (open) 180f else 0f), tint = MaterialTheme.colorScheme.outline)
        }
        AnimatedVisibility(open) {
            Column {
                content()
                Spacer(Modifier.height(8.dp))
            }
        }
    }
}
