package top.m7a.ui

import top.m7a.GameState
import top.m7a.PermissionState
import top.m7a.Privilege
import top.m7a.R
import top.m7a.RunMode
import top.m7a.ServiceState
import top.m7a.TaskPhase
import top.m7a.TaskState

/** Shizuku 报告当前的前置条件。Root 只有尝试过 su 才会报告启动失败或未取得授权。 */
internal val TaskState.permissionLevel: NoticeLevel
    get() = when (permission) {
        PermissionState.NOT_CHECKED -> NoticeLevel.INFO
        PermissionState.CHECKING -> NoticeEvent.IN_PROGRESS.level
        PermissionState.READY -> NoticeEvent.COMPLETED.level
        PermissionState.NOT_INSTALLED, PermissionState.NOT_AUTHORIZED ->
            if (privilege == Privilege.ROOT) NoticeEvent.FAILED.level else NoticeLevel.WARNING
        PermissionState.NOT_RUNNING -> NoticeLevel.WARNING
    }

internal val ServiceState.noticeLevel: NoticeLevel
    get() = when (this) {
        ServiceState.IDLE -> NoticeLevel.INFO
        ServiceState.STARTING, ServiceState.CLEANING -> NoticeEvent.IN_PROGRESS.level
        ServiceState.CONNECTED -> NoticeEvent.COMPLETED.level
        ServiceState.RECOVERING -> NoticeLevel.WARNING
    }

/** 空闲时和开始按钮使用相同的任务计划。没有可运行的内容或未安装客户端时不报就绪；网页版不看授权和客户端。 */
internal fun TaskState.launchHint(idle: Boolean): Int? = when {
    phase != TaskPhase.IDLE || busy -> null
    config.runMode == RunMode.WEBVIEW_CLOUD -> R.string.home_no_steps.takeIf { idle }
    permission != PermissionState.READY -> null
    idle -> R.string.home_no_steps
    config.gameClient !in installedClients -> R.string.home_missing_client
    else -> null
}

/** 只在相应的运行阶段展示提示，收尾后不再建议用户操作屏幕。 */
internal val TaskState.showGameNotice: Boolean
    get() = phase == TaskPhase.WAITING_FOR_GAME || phase == TaskPhase.RUNNING

/** 登录超时与移回失败有单独的提示，进入游戏或开始收尾后不再展示启动排查。 */
internal val TaskState.startupWarning: NoticeEvent?
    get() = when {
        phase != TaskPhase.WAITING_FOR_GAME || gameNoticeText != null -> null
        startupDisplayDegraded -> NoticeEvent.DEGRADED
        startupInputUnresponsive -> NoticeEvent.RETRYING
        else -> null
    }

internal val TaskState.gameNoticeLevel: NoticeLevel
    get() = when (game) {
        GameState.OFF -> if (retryingLogin) NoticeEvent.RETRYING.level else NoticeLevel.INFO
        GameState.READY -> NoticeEvent.COMPLETED.level
        GameState.MANUAL_LOGIN, GameState.EXIT_DIALOG, GameState.MANUAL_ACTION -> NoticeEvent.FAILED.level
        GameState.RETRYING_MOVE -> NoticeEvent.RETRYING.level
        GameState.MOVE_FAILED -> NoticeEvent.RETRIES_EXHAUSTED.level
        // 启动时登录界面短暂出现在实体屏，随后移回虚拟屏，属于预期过程。
        GameState.STARTING, GameState.FLASHING, GameState.RETURNING ->
            if (retryingLogin) NoticeEvent.RETRYING.level else startupWarning?.level ?: NoticeEvent.IN_PROGRESS.level
    }

/** 关屏未生效（包括唤醒后未能再次关屏）时，任务会保持亮屏继续运行。 */
internal val TaskState.panelFallback: Boolean
    get() = phase == TaskPhase.RUNNING && config.panelOff && panelStateReported && !panelOff

/** 启动与执行期间共用同一份窗口提示，不改变整轮结果。 */
internal val TaskState.gameProgressDetail: Int
    get() = when (game) {
        GameState.MANUAL_LOGIN -> R.string.home_manual_login_detail
        GameState.EXIT_DIALOG -> R.string.error_exit_dialog_title
        GameState.MANUAL_ACTION -> R.string.error_manual_action_title
        GameState.RETRYING_MOVE -> R.string.home_returning_detail
        GameState.MOVE_FAILED -> R.string.game_move_failed
        GameState.FLASHING -> R.string.game_flashing_detail
        else -> when {
            phase == TaskPhase.RUNNING -> R.string.home_running_detail
            game == GameState.RETURNING -> R.string.home_returning_detail
            else -> R.string.home_launching_detail
        }
    }

private val TaskState.retryingLogin: Boolean
    get() = phase == TaskPhase.WAITING_FOR_GAME && game != GameState.READY && loginNetworkRetrying &&
        !startupDisplayDegraded && !startupInputUnresponsive

internal val TaskState.gameNoticeText: Int?
    get() = if (!showGameNotice) null else when (game) {
        GameState.MANUAL_LOGIN -> R.string.home_manual_login_notice
        GameState.EXIT_DIALOG -> R.string.error_exit_dialog_advice
        GameState.MANUAL_ACTION -> R.string.error_manual_action_advice
        GameState.RETRYING_MOVE -> R.string.game_move_retrying_detail
        GameState.MOVE_FAILED -> R.string.game_move_failed_detail
        else -> if (retryingLogin) R.string.game_login_retrying else null
    }

internal fun TaskState.degradedNotices(includePanel: Boolean = true): List<Int> = buildList {
    if (!showGameNotice) return@buildList
    if (keepAwakeUnavailable) add(R.string.home_keep_awake_unavailable)
    if (muteUnavailable) add(R.string.home_mute_unavailable)
    if (includePanel && panelFallback) add(R.string.status_panel_fallback_detail)
}
