package top.m7a.ui

import android.os.Build
import androidx.annotation.StringRes
import androidx.compose.runtime.Composable
import androidx.compose.runtime.ReadOnlyComposable
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.res.stringArrayResource
import androidx.compose.ui.res.stringResource
import top.m7a.BuildTargetScheme
import top.m7a.Catalog
import top.m7a.GameClient
import top.m7a.GameExitDetails
import top.m7a.GameExitGuidance
import top.m7a.GameState
import top.m7a.InstanceType
import top.m7a.PermissionState
import top.m7a.PlanItem
import top.m7a.Privilege
import top.m7a.R
import top.m7a.RunMode
import top.m7a.ServiceState
import top.m7a.StepId
import top.m7a.StepResult
import top.m7a.StepStatus
import top.m7a.TaskId
import top.m7a.classifyGameExitGuidance
import top.m7a.isHonorDevice
import top.m7a.isOplusDevice
import top.m7a.isVivoDevice
import top.m7a.isXiaomiDevice
import java.time.Instant
import java.time.LocalDate
import java.time.ZoneId
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.Locale

/** 界面文案统一从资源读取，和 Context.tr 同名。 */
@Composable
@ReadOnlyComposable
internal fun tr(@StringRes id: Int, vararg args: Any): String = stringResource(id, *args)

internal val TaskId.title: Int
    get() = when (this) {
        TaskId.MAIN -> R.string.task_main
        TaskId.ROUTINE -> R.string.routine
        TaskId.DAILY -> R.string.daily
        TaskId.POWER -> R.string.power
        TaskId.REDEEM -> R.string.redemption
        TaskId.CURRENCY_WARS -> R.string.task_currency_wars
        TaskId.CURRENCY_WARS_LOOP -> R.string.task_currency_wars_loop
        TaskId.DIVERGENT -> R.string.task_divergent
        TaskId.DIVERGENT_LOOP -> R.string.task_divergent_loop
        TaskId.FORGOTTEN_HALL -> R.string.task_forgotten_hall
        TaskId.PURE_FICTION -> R.string.task_pure_fiction
        TaskId.APOCALYPTIC -> R.string.task_apocalyptic
        TaskId.UNKNOWABLE -> R.string.task_unknowable
        TaskId.DREAMLAND -> R.string.task_dreamland
    }

/** 和任务所在的任务页用同一个图标。 */
internal val TaskId.icon: ImageVector
    get() = page.icon

internal val StepId.title: Int
    get() = when (this) {
        StepId.REDEMPTION -> R.string.redemption
        StepId.RELIC_CLEANUP -> R.string.step_relic_cleanup
        StepId.BUILD_TARGET -> R.string.step_build_target
        StepId.ACTIVITY -> R.string.step_activity
        StepId.ECHO -> R.string.instance_echo
        StepId.POWER -> R.string.power
        StepId.RESIN -> R.string.step_resin
        StepId.EMBER -> R.string.step_ember
        StepId.CURRENCY_WARS -> R.string.task_currency_wars
        StepId.DIVERGENT -> R.string.task_divergent
        StepId.FORGOTTEN_HALL -> R.string.task_forgotten_hall
        StepId.PURE_FICTION -> R.string.task_pure_fiction
        StepId.APOCALYPTIC -> R.string.task_apocalyptic
        StepId.REWARDS -> R.string.rewards
        StepId.DAILY -> R.string.daily
        StepId.UNKNOWABLE -> R.string.task_unknowable
        StepId.DREAMLAND -> R.string.task_dreamland
    }

/** 表里的步骤用界面上的名字，其余步骤用 Python 报来的原名。 */
@Composable
@ReadOnlyComposable
internal fun stepName(step: StepResult): String = step.step?.let { tr(it.title) } ?: step.name

/** 周一为 1。 */
@Composable
@ReadOnlyComposable
internal fun weekday(day: Int): String = stringArrayResource(R.array.weekdays)[day - 1]

/** 结果卡和步骤清单里每一行的说明。running 为真时还没轮到的步骤显示「等待执行」，结束后才是「没有执行」。 */
@Composable
@ReadOnlyComposable
internal fun stepDetail(step: StepResult, running: Boolean = false): String = when (step.status) {
    StepStatus.DONE -> step.detail ?: tr(R.string.step_done)
    StepStatus.FAILED -> step.detail ?: tr(R.string.step_failed_detail)
    StepStatus.STOPPED -> tr(R.string.step_stopped)
    StepStatus.PENDING -> tr(if (running) R.string.step_waiting else R.string.step_pending)
    StepStatus.RUNNING -> tr(R.string.step_running)
    StepStatus.DISABLED -> step.startDay?.let { tr(R.string.step_starts_on, weekday(it)) } ?: tr(R.string.step_disabled)
}

/** 赤萼在数据里用地区作名称，显示时带上花萼名。 */
@Composable
@ReadOnlyComposable
internal fun instanceLabel(type: InstanceType, name: String, catalog: Catalog): String {
    if (type != InstanceType.CRIMSON_CALYX) return name
    val bud = catalog.instances[type].orEmpty().firstOrNull { it.id == name }?.detail ?: return name
    return tr(R.string.option_instance_summary, name, bud)
}

/** 「N 项，共 M 次」。 */
@Composable
@ReadOnlyComposable
internal fun planSize(plan: List<PlanItem>): String = tr(R.string.plan_size, plan.size, plan.sumOf { it.count })

private val clock = DateTimeFormatter.ofPattern("HH:mm", Locale.ROOT)

/** 「今天 21:47」「昨天 21:47」「11月9日 21:47」，不是今年的再带上年份。 */
@Composable
@ReadOnlyComposable
internal fun recordTime(millis: Long?): String {
    if (millis == null) return tr(R.string.time_none)
    val zone = ZoneId.systemDefault()
    val time = Instant.ofEpochMilli(millis).atZone(zone)
    val today = LocalDate.now(zone)
    val text = time.format(clock)
    return when (val date = time.toLocalDate()) {
        today -> tr(R.string.time_today, text)
        today.minusDays(1) -> tr(R.string.time_yesterday, text)
        else -> if (date.year == today.year) {
            tr(R.string.time_date, date.monthValue, date.dayOfMonth, text)
        } else {
            tr(R.string.time_full_date, date.year, date.monthValue, date.dayOfMonth, text)
        }
    }
}

/** 「12月26日」，只关心是哪天时用。 */
@Composable
@ReadOnlyComposable
internal fun recordDay(millis: Long): String {
    val date = Instant.ofEpochMilli(millis).atZone(ZoneId.systemDefault()).toLocalDate()
    return tr(R.string.time_day, date.monthValue, date.dayOfMonth)
}

/** 「2月1日 03:59」。活动截止和公告一样按服务器时间写，不换算成手机的时区。 */
@Composable
@ReadOnlyComposable
internal fun deadlineTime(time: ZonedDateTime): String = tr(R.string.time_date, time.monthValue, time.dayOfMonth, time.format(clock))

internal val Privilege.title: Int
    get() = when (this) {
        Privilege.SHIZUKU -> R.string.method_shizuku
        Privilege.ROOT -> R.string.method_root
    }

internal fun permissionLabel(privilege: Privilege, permission: PermissionState): Int = when (permission) {
    PermissionState.NOT_CHECKED -> R.string.permission_unchecked
    PermissionState.CHECKING -> R.string.permission_checking_root
    PermissionState.NOT_INSTALLED ->
        if (privilege == Privilege.ROOT) R.string.permission_no_root else R.string.permission_missing
    PermissionState.NOT_RUNNING -> R.string.permission_inactive
    PermissionState.NOT_AUTHORIZED -> R.string.permission_denied
    PermissionState.READY -> R.string.permission_ready
}

internal fun rootPermissionHint(privilege: Privilege, permission: PermissionState): Int? {
    if (privilege != Privilege.ROOT) return null
    return when (permission) {
        PermissionState.NOT_CHECKED -> R.string.guide_root_unchecked
        PermissionState.NOT_INSTALLED -> R.string.guide_root_missing
        PermissionState.NOT_AUTHORIZED -> R.string.guide_root_denied
        else -> null
    }
}

internal val ServiceState.label: Int
    get() = when (this) {
        ServiceState.IDLE -> R.string.service_idle
        ServiceState.RECOVERING -> R.string.service_recovering
        ServiceState.STARTING -> R.string.service_starting
        ServiceState.CONNECTED -> R.string.service_connected
        ServiceState.CLEANING -> R.string.service_cleaning
    }

internal val GameState.label: Int
    get() = when (this) {
        GameState.OFF -> R.string.game_off
        GameState.STARTING -> R.string.game_starting
        GameState.FLASHING -> R.string.game_flashing
        GameState.RETURNING -> R.string.game_returning
        GameState.RETRYING_MOVE -> R.string.game_move_retrying
        GameState.MOVE_FAILED -> R.string.game_move_failed
        GameState.READY -> R.string.game_ready
        GameState.MANUAL_LOGIN -> R.string.game_manual_login
        GameState.EXIT_DIALOG -> R.string.game_exit_dialog
        GameState.MANUAL_ACTION -> R.string.game_manual_action
    }

internal val InstanceType.title: Int
    get() = when (this) {
        InstanceType.GOLDEN_CALYX -> R.string.instance_golden_calyx
        InstanceType.CRIMSON_CALYX -> R.string.instance_crimson_calyx
        InstanceType.STAGNANT_SHADOW -> R.string.instance_stagnant_shadow
        InstanceType.CAVERN -> R.string.instance_cavern
        InstanceType.ECHO -> R.string.instance_echo
        InstanceType.ORNAMENT -> R.string.instance_ornament
    }

internal val BuildTargetScheme.title: Int
    get() = when (this) {
        BuildTargetScheme.INSTANCE -> R.string.build_target_scheme_instance
        BuildTargetScheme.DROP -> R.string.build_target_scheme_drop
    }

internal val BuildTargetScheme.detail: Int
    get() = when (this) {
        BuildTargetScheme.INSTANCE -> R.string.build_target_scheme_instance_detail
        BuildTargetScheme.DROP -> R.string.build_target_scheme_drop_detail
    }

/**
 * 出错后界面能直接带用户去的地方。SWITCH_CLIENT 改用手机上装着的另一个客户端；能直接开始时立即开始，否则前往任务页。
 * 网页版另有：WEB_LOGIN 去内置登录页，WEBVIEW_UPDATE 更新系统 WebView 后重新检查，RUN_MODE 去「用哪个游戏」换一个。
 */
internal enum class ErrorFix {
    NONE, GUIDE, LOGS, APP_SETTINGS, SETTINGS, SWITCH_CLIENT, DEVELOPER_SETTINGS, DISPLAY_SETTINGS,
    WEB_LOGIN, WEBVIEW_UPDATE, RUN_MODE, ENABLE_COMPATIBLE_MODE, OFFICIAL_DOWNLOAD,
}

internal class ErrorInfo(
    @param:StringRes val title: Int,
    @param:StringRes val advice: Int,
    val fix: ErrorFix,
    @param:StringRes val additionalAdvice: Int? = null,
    val event: NoticeEvent = NoticeEvent.FAILED,
)

@Composable
@ReadOnlyComposable
internal fun ErrorInfo.adviceText(): String {
    val base = tr(advice)
    val extra = additionalAdvice ?: return base
    return "$base\n${tr(extra)}"
}

/** 契约里列出的错误码各有标题和处理步骤，其余错误码走通用说明并引导看日志。 */
internal fun errorInfo(
    code: String?,
    brand: String? = Build.BRAND,
    manufacturer: String? = Build.MANUFACTURER,
    shizukuAndroid17Warning: Boolean = false,
    client: GameClient = GameClient.CN,
    privilege: Privilege = Privilege.SHIZUKU,
    honor: Boolean = isHonorDevice(brand, manufacturer),
    oplus: Boolean = isOplusDevice(brand, manufacturer),
    miui: Boolean = isXiaomiDevice(brand, manufacturer),
    vivo: Boolean = isVivoDevice(brand, manufacturer),
    gameExitDetails: GameExitDetails? = null,
    shizukuStopped: Boolean = false,
    shizukuStopRisk: Boolean = false,
    game: GameState = GameState.OFF,
    runMode: RunMode = RunMode.ADB,
): ErrorInfo? = when (code) {
    null -> null
    "service_busy" -> ErrorInfo(R.string.error_busy_title, R.string.error_busy_advice, ErrorFix.NONE)
    "cleanup_pending" -> ErrorInfo(R.string.error_cleanup_pending_title, R.string.error_busy_advice, ErrorFix.NONE)
    "service_start", "permission_unavailable" -> ErrorInfo(
        R.string.error_service_title, R.string.error_service_advice, ErrorFix.GUIDE,
        additionalAdvice = R.string.shizuku_android17_advice.takeIf { shizukuAndroid17Warning },
    )
    "shizuku_unsupported" -> ErrorInfo(
        R.string.error_shizuku_api_title, R.string.error_shizuku_api_advice, ErrorFix.GUIDE,
        additionalAdvice = R.string.shizuku_android17_advice.takeIf { shizukuAndroid17Warning },
    )
    "root_unavailable" -> ErrorInfo(R.string.error_root_title, R.string.error_root_advice, ErrorFix.GUIDE)
    "game_not_installed" -> ErrorInfo(
        R.string.error_game_title, if (client.cloud) R.string.error_game_cloud_advice else R.string.error_game_advice, ErrorFix.SETTINGS,
    )
    "game_client_other" -> ErrorInfo(R.string.error_game_client_title, R.string.error_game_client_advice, ErrorFix.SWITCH_CLIENT)
    "cloud_time_exhausted" -> ErrorInfo(R.string.error_cloud_time_title, R.string.error_cloud_time_advice, ErrorFix.SETTINGS)
    "cloud_paid_time_disabled" -> ErrorInfo(R.string.error_cloud_paid_title, R.string.error_cloud_paid_advice, ErrorFix.SETTINGS)
    "cloud_queue_timeout" -> ErrorInfo(R.string.error_cloud_queue_title, R.string.error_cloud_queue_advice, ErrorFix.SETTINGS)
    // 网页版由小助手自己检查网络类型，不是云·星穹铁道弹的提示。
    "cloud_mobile_data_disabled" -> ErrorInfo(
        R.string.error_cloud_mobile_title,
        if (runMode == RunMode.WEBVIEW_CLOUD) R.string.error_cloud_mobile_web_advice else R.string.error_cloud_mobile_advice,
        ErrorFix.SETTINGS,
    )
    "cloud_floating_ball" -> ErrorInfo(R.string.error_cloud_floating_ball_title, R.string.error_cloud_floating_ball_advice, ErrorFix.NONE)
    "cloud_app_start_timeout", "cloud_time_unreadable", "cloud_app_input_unconfirmed" ->
        if (runMode == RunMode.WEBVIEW_CLOUD && code == "cloud_time_unreadable") {
            ErrorInfo(R.string.error_web_time_unreadable_title, R.string.error_web_time_unreadable_advice, ErrorFix.LOGS)
        } else {
            ErrorInfo(
                R.string.error_cloud_start_title, R.string.error_cloud_start_advice, ErrorFix.LOGS,
                additionalAdvice = R.string.error_oplus_permission_monitoring_advice.takeIf {
                    oplus && privilege == Privilege.SHIZUKU && code != "cloud_time_unreadable"
                },
            )
        }
    "game_exited" -> when (classifyGameExitGuidance(gameExitDetails, vivo)) {
        GameExitGuidance.PRIMARY_DISPLAY_PULL -> ErrorInfo(
            R.string.error_game_exited_title,
            R.string.error_game_exited_primary_pull_advice,
            ErrorFix.LOGS,
        )
        GameExitGuidance.LOW_MEMORY -> ErrorInfo(
            R.string.error_game_exited_title,
            R.string.error_game_exited_low_memory_advice,
            ErrorFix.LOGS,
        )
        GameExitGuidance.VIVO_FORCE_STOP -> ErrorInfo(
            R.string.error_game_exited_title,
            R.string.error_game_exited_advice,
            ErrorFix.LOGS,
            additionalAdvice = R.string.error_vivo_background_power_advice,
        )
        GameExitGuidance.SYSTEM_FORCE_STOP -> ErrorInfo(
            R.string.error_game_exited_title,
            R.string.error_game_exited_system_force_stop_advice,
            ErrorFix.LOGS,
        )
        GameExitGuidance.NONE -> ErrorInfo(
            R.string.error_game_exited_title,
            R.string.error_game_exited_advice,
            ErrorFix.LOGS,
        )
    }
    "display_failed" -> ErrorInfo(R.string.error_display_failed_title, R.string.error_display_failed_advice, ErrorFix.LOGS)
    "frame_timeout" -> ErrorInfo(R.string.error_frame_timeout_title, R.string.error_frame_timeout_advice, ErrorFix.LOGS)
    "virtual_display_black" -> ErrorInfo(R.string.error_virtual_display_black_title, R.string.error_virtual_display_black_advice, ErrorFix.LOGS)
    "move_back_failed" -> ErrorInfo(
        R.string.game_move_failed, R.string.game_move_failed_detail, ErrorFix.LOGS,
        event = NoticeEvent.RETRIES_EXHAUSTED,
    )
    "game_stuck_off_display" -> ErrorInfo(R.string.error_game_stuck_off_display_title, R.string.error_game_stuck_off_display_advice, ErrorFix.LOGS)
    "login_network_error" -> ErrorInfo(
        R.string.error_login_network_title, R.string.error_login_network_advice, ErrorFix.LOGS,
        event = NoticeEvent.RETRIES_EXHAUSTED,
    )
    "app_clone_picker" -> ErrorInfo(R.string.error_app_clone_picker_title, R.string.error_app_clone_picker_advice, ErrorFix.NONE)
    "app_background_frozen" -> ErrorInfo(R.string.error_app_background_frozen_title, R.string.error_app_background_frozen_advice, ErrorFix.APP_SETTINGS)
    "game_updating" -> ErrorInfo(R.string.error_game_updating_title, R.string.error_game_updating_advice, ErrorFix.NONE)
    "game_start_timeout" -> ErrorInfo(
        R.string.error_game_start_timeout_title, R.string.error_game_start_timeout_advice, ErrorFix.LOGS,
        additionalAdvice = when {
            honor -> R.string.error_honor_smart_resolution_advice
            oplus && privilege == Privilege.SHIZUKU -> R.string.error_oplus_game_start_timeout_advice
            oplus -> R.string.error_oplus_display_scale_advice
            else -> null
        },
    )
    "display_scale_abnormal" -> ErrorInfo(
        R.string.error_display_scale_abnormal_title,
        R.string.error_display_scale_abnormal_advice,
        ErrorFix.DISPLAY_SETTINGS,
        additionalAdvice = when {
            honor -> R.string.error_honor_smart_resolution_advice
            oplus -> R.string.error_oplus_display_scale_advice
            vivo -> R.string.error_vivo_display_scale_advice
            else -> null
        },
    )
    "touch_unresponsive" -> ErrorInfo(
        R.string.error_touch_unresponsive_title,
        R.string.error_touch_unresponsive_advice,
        if (privilege == Privilege.SHIZUKU && (oplus || miui)) ErrorFix.DEVELOPER_SETTINGS else ErrorFix.GUIDE,
        additionalAdvice = when {
            oplus && privilege == Privilege.SHIZUKU -> R.string.error_oplus_permission_monitoring_advice
            miui && privilege == Privilege.SHIZUKU -> R.string.error_miui_security_settings_advice
            honor -> R.string.error_honor_smart_resolution_advice
            else -> R.string.error_touch_unresponsive_brands_advice
        },
        event = NoticeEvent.RETRIES_EXHAUSTED,
    )
    "manual_action_required" -> when (game) {
        GameState.MANUAL_LOGIN -> ErrorInfo(R.string.error_login_title, R.string.error_login_advice, ErrorFix.NONE)
        GameState.EXIT_DIALOG -> ErrorInfo(R.string.error_exit_dialog_title, R.string.error_exit_dialog_advice, ErrorFix.NONE)
        else -> ErrorInfo(R.string.error_manual_action_title, R.string.error_manual_action_advice, ErrorFix.NONE)
    }
    "keyguard_locked" -> ErrorInfo(
        R.string.error_locked_title,
        if (runMode == RunMode.WEBVIEW_CLOUD) R.string.error_locked_web_advice else R.string.error_locked_advice,
        ErrorFix.NONE,
    )
    "device_asleep" -> ErrorInfo(R.string.error_asleep_title, R.string.error_asleep_advice, ErrorFix.NONE)
    "inject_denied" -> ErrorInfo(
        R.string.error_inject_title,
        R.string.error_inject_advice,
        if (privilege == Privilege.SHIZUKU && (oplus || miui)) ErrorFix.DEVELOPER_SETTINGS else ErrorFix.GUIDE,
    )
    "interrupted" -> ErrorInfo(R.string.error_interrupted_title, R.string.error_interrupted_advice, ErrorFix.APP_SETTINGS)
    "disconnected" -> when {
        // Android 17 上的旧版 Shizuku 打开游戏后不久就会停止，重试也一样，要换装兼容版。
        shizukuStopped && shizukuStopRisk -> ErrorInfo(
            R.string.error_shizuku_android17_stopped_title, R.string.error_shizuku_android17_stopped_advice, ErrorFix.GUIDE,
        )
        // Shizuku 自己停了，要重新启动它，省电设置帮不上。
        shizukuStopped -> ErrorInfo(
            R.string.error_shizuku_stopped_title, R.string.error_shizuku_stopped_advice, ErrorFix.GUIDE,
            additionalAdvice = R.string.shizuku_android17_advice.takeIf { shizukuAndroid17Warning },
        )
        else -> ErrorInfo(R.string.error_disconnected_title, R.string.error_disconnected_advice, ErrorFix.APP_SETTINGS)
    }
    "foreground_start" -> ErrorInfo(R.string.error_foreground_title, R.string.error_foreground_advice, ErrorFix.APP_SETTINGS)
    "webview_version_low" -> ErrorInfo(
        R.string.error_webview_version_title, R.string.error_webview_version_advice, ErrorFix.WEBVIEW_UPDATE,
    )
    "webview_unsupported" -> ErrorInfo(
        R.string.error_webview_unsupported_title, R.string.error_webview_unsupported_advice, ErrorFix.RUN_MODE,
    )
    "webview_not_logged_in" -> ErrorInfo(R.string.error_webview_login_title, R.string.error_webview_login_advice, ErrorFix.WEB_LOGIN)
    "webview_page_not_ready" -> ErrorInfo(
        R.string.error_webview_page_title, R.string.error_webview_page_advice, ErrorFix.LOGS, event = NoticeEvent.RETRIES_EXHAUSTED,
    )
    "webview_no_frame" -> ErrorInfo(
        R.string.error_webview_no_frame_title, R.string.error_webview_no_frame_advice, ErrorFix.LOGS,
        event = NoticeEvent.RETRIES_EXHAUSTED,
    )
    "webview_frame_failed" -> ErrorInfo(
        R.string.error_webview_frame_title, R.string.error_webview_frame_advice, ErrorFix.LOGS, event = NoticeEvent.RETRIES_EXHAUSTED,
    )
    "webview_input_unresponsive" -> ErrorInfo(
        R.string.error_webview_input_title, R.string.error_webview_input_advice, ErrorFix.LOGS, event = NoticeEvent.RETRIES_EXHAUSTED,
    )
    "webview_disconnected" -> ErrorInfo(R.string.error_webview_disconnected_title, R.string.error_webview_disconnected_advice, ErrorFix.LOGS)
    "webview_compatible_mode_required" -> ErrorInfo(
        R.string.error_webview_compatible_mode_title, R.string.error_webview_compatible_mode_advice, ErrorFix.ENABLE_COMPATIBLE_MODE,
    )
    "webview_render_failed" -> ErrorInfo(
        R.string.error_webview_render_failed_title, R.string.error_webview_render_failed_advice, ErrorFix.WEBVIEW_UPDATE,
    )
    "webview_render_gone" -> ErrorInfo(R.string.error_webview_render_title, R.string.error_webview_render_advice, ErrorFix.LOGS)
    "webview_bridge_mismatch" -> ErrorInfo(R.string.error_webview_bridge_title, R.string.error_webview_bridge_advice, ErrorFix.LOGS)
    "webview_pause_timeout" -> ErrorInfo(R.string.error_webview_pause_title, R.string.error_webview_pause_advice, ErrorFix.NONE)
    "apk_corrupted" -> ErrorInfo(R.string.error_apk_corrupted_title, R.string.error_apk_corrupted_advice, ErrorFix.OFFICIAL_DOWNLOAD)
    // 停在要用户自己处理的地方，不算出错，见 HandOff。
    "dreamland_epilogue_walk" -> ErrorInfo(
        R.string.handoff_walk_error, R.string.handoff_walk_advice, ErrorFix.NONE, event = NoticeEvent.PARTIAL,
    )
    "unknowable_tomb_locked" -> ErrorInfo(
        R.string.handoff_tomb_stopped, R.string.handoff_tomb_advice, ErrorFix.NONE, event = NoticeEvent.PARTIAL,
    )
    "unknowable_story_required" -> ErrorInfo(
        R.string.handoff_story_card, R.string.handoff_story_body, ErrorFix.NONE, event = NoticeEvent.PARTIAL,
    )
    "unknowable_timeout" -> ErrorInfo(
        R.string.handoff_time_card, R.string.handoff_time_body, ErrorFix.NONE, event = NoticeEvent.PARTIAL,
    )
    "account_verification" -> ErrorInfo(
        R.string.error_account_verification_title, R.string.error_account_verification_advice, ErrorFix.NONE,
        event = NoticeEvent.FAILED,
    )
    "account_record_missing", "account_no_login_record", "account_record_ambiguous", "account_login_expired" -> ErrorInfo(
        R.string.error_account_record_title, R.string.error_account_record_advice, ErrorFix.NONE,
        event = NoticeEvent.FAILED,
    )
    "account_mismatch", "account_server_mismatch" -> ErrorInfo(
        R.string.error_account_mismatch_title, R.string.error_account_mismatch_advice, ErrorFix.NONE,
        event = NoticeEvent.FAILED,
    )
    "account_unsupported" -> ErrorInfo(
        R.string.error_account_unsupported_title, R.string.error_account_unsupported_advice, ErrorFix.NONE,
        event = NoticeEvent.FAILED,
    )
    "account_switch_failed", "account_switch_timeout", "account_page_unknown" -> ErrorInfo(
        R.string.error_account_title, R.string.error_account_advice, ErrorFix.NONE,
        event = NoticeEvent.FAILED,
    )
    "task_failed" -> ErrorInfo(R.string.error_task_title, R.string.error_task_advice, ErrorFix.LOGS)
    "runtime_error" -> ErrorInfo(R.string.error_runtime_title, R.string.error_runtime_advice, ErrorFix.LOGS)
    else -> ErrorInfo(R.string.error_unknown_title, R.string.error_unknown_advice, ErrorFix.LOGS)
}

/** 「常见问题」里按这个顺序列出。 */
internal val commonErrors = listOf(
    "service_start", "disconnected", "inject_denied", "touch_unresponsive", "display_scale_abnormal", "keyguard_locked", "device_asleep",
    "manual_action_required", "service_busy", "interrupted", "game_exited", "game_not_installed", "root_unavailable",
    "account_switch_failed", "account_verification", "account_record_missing", "account_mismatch", "account_unsupported",
    "task_failed", "runtime_error",
)

/** 网页版的「常见问题」，按这个顺序列出。 */
internal val commonWebErrors = listOf(
    "webview_not_logged_in", "webview_compatible_mode_required", "webview_render_failed", "webview_disconnected",
    "webview_pause_timeout", "webview_render_gone", "webview_no_frame",
    "webview_page_not_ready", "webview_version_low", "webview_unsupported", "webview_bridge_mismatch", "keyguard_locked",
    "cloud_mobile_data_disabled", "interrupted", "task_failed", "runtime_error",
)
