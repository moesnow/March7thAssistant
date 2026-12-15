package top.m7a.ui

import android.content.Intent
import android.os.SystemClock
import top.m7a.BuildConfig
import top.m7a.CloudStage
import top.m7a.GameClient
import top.m7a.GameState
import top.m7a.LogCategory
import top.m7a.LogEntry
import top.m7a.LogLevel
import top.m7a.PermissionState
import top.m7a.Privilege
import top.m7a.ReportEntry
import top.m7a.ReportProblem
import top.m7a.ReportState
import top.m7a.RunRecord
import top.m7a.SHIZUKU_MANAGER_PACKAGE
import top.m7a.ServiceState
import top.m7a.ShizukuApp
import top.m7a.ShizukuPrompt
import top.m7a.StepResult
import top.m7a.StepStatus
import top.m7a.TaskConfig
import top.m7a.TaskId
import top.m7a.TaskPhase
import top.m7a.TaskState
import top.m7a.environmentLine
import top.m7a.finished
import top.m7a.onStepEvent
import top.m7a.plannedSteps
import java.time.LocalDateTime
import java.time.ZoneId

/**
 * 调试构建里用模拟数据看各个状态下的界面，不启动任务：
 * adb shell am start -n top.m7a/.MainActivity --es demo running --es tab LOGS --es page STATUS
 * demo 取下面的场景名，其余值当作错误码；task 取一个 TaskId，默认 ROUTINE；tab 取 Tab，page 取 SubPage，theme 取 ThemeMode。
 * report 取反馈页的上报状态：sending、sent、sent-skipped、done、history，或 failed-network、failed-limit 这样的失败原因。
 */
internal fun demoFrom(intent: Intent): Demo? {
    val name = intent.getStringExtra("demo") ?: return null
    val task = TaskId.entries.firstOrNull { it.name == intent.getStringExtra("task") } ?: TaskId.ROUTINE
    // 演示用周一，历战余响不会因为开始日期被跳过；兑换码任务带几个示例兑换码。
    val config = if (task == TaskId.REDEEM) TaskConfig(redemptionCodes = DEMO_CODES, usedCodes = listOf("OLDCODE1")) else TaskConfig()
    val planned = plannedSteps(task, config, 1)
    val ready = TaskState(permission = PermissionState.READY, task = task, config = config, installedClients = setOf(GameClient.CN))
    val live = ready.copy(service = ServiceState.CONNECTED, displayId = 65, gameDisplayId = 65, game = GameState.STARTING)
    // 云·星穹铁道的场景：设置页多出三项，首页显示排队进度。
    val cloud = config.copy(gameClient = GameClient.CLOUD)
    // 权限引导第 3 步：Shizuku 在运行、还没授权。
    val granting = ready.copy(permission = PermissionState.NOT_AUTHORIZED, shizukuApp = DEMO_SHIZUKU)
    val state = when (name) {
        "ready" -> ready
        "checking" -> ready.copy(privilege = Privilege.ROOT, permission = PermissionState.CHECKING)
        "recovering" -> ready.copy(service = ServiceState.RECOVERING)
        "install" -> ready.copy(permission = PermissionState.NOT_INSTALLED)
        "start" -> ready.copy(permission = PermissionState.NOT_RUNNING, shizukuApp = DEMO_SHIZUKU)
        "grant" -> granting
        // 点「授权」以后：点了拒绝；窗口没弹出来（Shizuku、Stellar、Sui、Android 17 上的官方版）；服务版本太旧。
        "grant-denied" -> granting.copy(shizukuPrompt = ShizukuPrompt.DENIED)
        "grant-no-dialog" -> granting.copy(shizukuPrompt = ShizukuPrompt.NOT_SHOWN)
        "grant-no-dialog-stellar" -> granting.copy(
            shizukuPrompt = ShizukuPrompt.NOT_SHOWN, shizukuApp = ShizukuApp("roro.stellar.manager", "Stellar"),
        )
        "grant-no-dialog-sui" -> granting.copy(shizukuPrompt = ShizukuPrompt.NOT_SHOWN, shizukuApp = ShizukuApp(null, "Sui"))
        "grant-no-dialog-android17" -> granting.copy(
            shizukuPrompt = ShizukuPrompt.NOT_SHOWN, shizukuAndroid17Warning = true, officialShizukuOnAndroid17 = true,
        )
        "grant-outdated" -> granting.copy(shizukuOutdated = true)
        "android17-shizuku" -> ready.copy(permission = PermissionState.NOT_RUNNING, shizukuAndroid17Warning = true)
        // Android 17 上装着旧版 Shizuku：已就绪时首页提醒换装；跑起来以后 Shizuku 停了的错误卡。
        "android17-old-shizuku" -> ready.copy(shizukuStopRisk = true)
        // Android 17 上的官方 13.6.0 已就绪：权限引导只解释授权列表为空。
        "android17-official-shizuku" -> ready.copy(officialShizukuOnAndroid17 = true)
        "android17-shizuku-stopped" -> ready.copy(
            permission = PermissionState.NOT_RUNNING, shizukuAndroid17Warning = true, shizukuStopRisk = true,
            phase = TaskPhase.FAILED, errorCode = "disconnected", steps = planned, shizukuStopped = true,
        )
        "shizuku-stopped" -> ready.copy(
            permission = PermissionState.NOT_RUNNING, phase = TaskPhase.FAILED, errorCode = "disconnected",
            steps = running(task, planned).finished("disconnected"), shizukuStopped = true,
        )
        "root" -> ready.copy(privilege = Privilege.ROOT, permission = PermissionState.NOT_AUTHORIZED)
        "root-unchecked" -> ready.copy(privilege = Privilege.ROOT, permission = PermissionState.NOT_CHECKED)
        "idle" -> ready.copy(config = TaskConfig(powerEnable = false, rewardEnable = false, dailyEnable = false))
        "cloud" -> ready.copy(config = cloud, installedClients = setOf(GameClient.CN, GameClient.CLOUD))
        "cloud-launching" -> live.copy(phase = TaskPhase.WAITING_FOR_GAME, config = cloud, steps = planned, cloudStage = CloudStage.LOBBY)
        "cloud-queue" -> live.copy(
            phase = TaskPhase.WAITING_FOR_GAME, config = cloud, steps = planned,
            cloudStage = CloudStage.QUEUE, cloudProgress = "预计等待时间，10～20分钟",
        )
        "game_client_other" -> ready.copy(
            phase = TaskPhase.FAILED, errorCode = name, steps = planned, installedClients = setOf(GameClient.CLOUD),
        )
        "preparing" -> ready.copy(phase = TaskPhase.PREPARING, service = ServiceState.STARTING, steps = planned)
        "launching" -> live.copy(phase = TaskPhase.WAITING_FOR_GAME, steps = planned)
        "slow-launching" -> live.copy(
            phase = TaskPhase.WAITING_FOR_GAME, steps = planned,
            waitingForGameSince = (SystemClock.elapsedRealtime() - SLOW_GAME_START_NOTICE_MS).coerceAtLeast(0L),
        )
        "unresponsive-launching" -> live.copy(
            phase = TaskPhase.WAITING_FOR_GAME, steps = planned,
            startupInputUnresponsive = true,
        )
        "degraded-launching" -> live.copy(
            phase = TaskPhase.WAITING_FOR_GAME, steps = planned,
            startupDisplayDegraded = true,
        )
        "flashing" -> live.copy(phase = TaskPhase.WAITING_FOR_GAME, game = GameState.FLASHING, gameDisplayId = 0, steps = planned)
        "returning" -> live.copy(phase = TaskPhase.WAITING_FOR_GAME, game = GameState.RETURNING, steps = planned)
        "login" -> live.copy(phase = TaskPhase.WAITING_FOR_GAME, game = GameState.MANUAL_LOGIN, gameDisplayId = 0, steps = planned)
        "manual_exit_dialog", "manual_action_required" -> ready.copy(
            phase = TaskPhase.FAILED, errorCode = "manual_action_required",
            game = GameState.OFF.withManualAction(name), steps = planned,
        )
        "running" -> live.copy(phase = TaskPhase.RUNNING, game = GameState.READY, steps = running(task, planned))
        "panel" -> live.copy(phase = TaskPhase.RUNNING, game = GameState.READY, panelOff = true, steps = running(task, planned))
        "stopping" -> live.copy(phase = TaskPhase.STOPPING, game = GameState.READY, steps = running(task, planned))
        "cleaning" -> ready.copy(phase = TaskPhase.CLEANING, service = ServiceState.CLEANING, steps = running(task, planned))
        "done" -> ready.copy(phase = TaskPhase.SUCCEEDED, steps = done(task, planned), summary = summary(task))
        "partial" -> ready.copy(phase = TaskPhase.FAILED, errorCode = "task_failed", steps = partial(task, planned))
        "stopped" -> ready.copy(phase = TaskPhase.STOPPED, steps = running(task, planned).finished("stopped"))
        "honor-smart-resolution" -> ready.copy(
            phase = TaskPhase.FAILED, errorCode = "game_start_timeout", steps = planned, honorSmartResolutionPrompt = true,
        )
        "oplus-permission-monitoring" -> ready.copy(
            phase = TaskPhase.FAILED, errorCode = "touch_unresponsive", steps = planned, oplusPermissionMonitoringPrompt = true,
        )
        "display-scale-abnormal" -> ready.copy(
            phase = TaskPhase.FAILED, errorCode = "display_scale_abnormal", steps = planned,
            displayScalePrompt = true,
            displayScaleDetails = """{"template":"click_enter","score":0.676,"best_scale":0.95,"best_score":0.901,"buffer_size":"960x540","downscale_factor":0.75,"power_save_mode":true}""",
        )
        // 息屏和运行时错误发生在执行途中，其余错误发生在步骤开始之前。
        in MID_RUN_ERRORS -> ready.copy(phase = TaskPhase.FAILED, errorCode = name, steps = running(task, planned).finished(name))
        else -> ready.copy(phase = TaskPhase.FAILED, errorCode = name, steps = planned)
    }
    val logs = when {
        name in setOf(
            "ready", "install", "start", "grant", "android17-shizuku", "android17-old-shizuku", "android17-official-shizuku", "root",
            "root-unchecked", "idle", "cloud",
        ) || name.startsWith("grant-") -> emptyList()
        state.phase == TaskPhase.FAILED ->
            SAMPLE + FAILURE + sample("21:47:10", "本轮结束：${state.errorCode}", LogLevel.ERROR, LogCategory.APP)
        state.phase == TaskPhase.SUCCEEDED ->
            SAMPLE + sample("21:47:02", "本轮结束：success", category = LogCategory.APP)
        else -> SAMPLE + sample("21:47:02", "ADB 看门狗 frames_resumed", category = LogCategory.DEVICE)
    }
    // 有日志的场景带一份本轮概况，日志页顶部和反馈页都读它。
    val started = LocalDateTime.of(2026, 12, 4, 21, 44, 13).atZone(ZoneId.systemDefault()).toInstant().toEpochMilli()
    val record = RunRecord(
        "demo", task, state.privilege, state.config.gameClient, started, BuildConfig.VERSION_NAME,
        environmentLine(BuildConfig.VERSION_NAME, "Redmi Note 7", "17", 37, state.privilege, "官服"),
        finishedAt = started + 177_000,
        result = when (state.phase) {
            TaskPhase.SUCCEEDED -> "success"
            TaskPhase.STOPPED -> "stopped"
            TaskPhase.FAILED -> state.errorCode
            else -> null
        },
        steps = state.steps,
    ).takeIf { logs.isNotEmpty() }
    val (report, reportHistory) = demoReport(intent.getStringExtra("report"), task)
    return Demo(
        state, logs,
        Tab.entries.firstOrNull { it.name == intent.getStringExtra("tab") } ?: Tab.HOME,
        SubPage.entries.firstOrNull { it.name == intent.getStringExtra("page") }
            ?: SubPage.GUIDE.takeIf { name == "android17-shizuku" || name == "android17-official-shizuku" || name.startsWith("grant-") },
        ThemeMode.entries.firstOrNull { it.name == intent.getStringExtra("theme") },
        demoInstalledVersion(intent.getStringExtra("update") ?: "idle"),
        sdk = 37.takeIf { name in ANDROID17_DEMOS },
        release = "17".takeIf { name in ANDROID17_DEMOS },
        honor = true.takeIf { name == "honor-smart-resolution" || intent.getBooleanExtra("honor", false) },
        oplus = true.takeIf {
            name == "oplus-permission-monitoring" || name == "display-scale-abnormal" || intent.getBooleanExtra("oplus", false)
        },
        miui = true.takeIf { intent.getBooleanExtra("miui", false) },
        powerSaveMode = true.takeIf { name == "display-scale-abnormal" || intent.getBooleanExtra("power_save", false) },
        record = record,
        report = report,
        reportHistory = reportHistory,
    )
}

/** 调试构建联调本机服务端：--es report_server http://127.0.0.1:8765/telemetry，配合 adb reverse。 */
internal fun reportServerFrom(intent: Intent): String? = intent.getStringExtra("report_server")

private fun LocalDateTime.toMillis() = atZone(ZoneId.systemDefault()).toInstant().toEpochMilli()

/** 反馈页的上报状态和上报记录。演示的这一轮 id 是 demo。 */
private fun demoReport(name: String?, task: TaskId): Pair<ReportState?, List<ReportEntry>> {
    val older = listOf(
        ReportEntry("Q2M8-7HZR", "old-1", TaskId.POWER, LocalDateTime.of(2026, 12, 2, 20, 31).toMillis()),
        ReportEntry("D4KP-1XWN", "old-2", TaskId.ROUTINE, LocalDateTime.of(2026, 11, 30, 9, 5).toMillis()),
    )
    val sent = ReportEntry("A7K3-F9QX", "demo", task, LocalDateTime.of(2026, 12, 4, 21, 48).toMillis())
    return when (name) {
        null -> null to emptyList()
        "sending" -> ReportState.Sending("demo", 1, 3) to older
        "sent" -> ReportState.Sent("demo", sent.code, framesSkipped = false) to listOf(sent) + older
        "sent-skipped" -> ReportState.Sent("demo", sent.code, framesSkipped = true) to listOf(sent) + older
        "done" -> null to listOf(sent) + older
        "history" -> null to older
        else -> {
            val problem = ReportProblem.entries.firstOrNull { "failed-${it.name.lowercase()}" == name } ?: ReportProblem.OTHER
            val wait = (3 * 3600L).takeIf { problem == ReportProblem.LIMIT }
            ReportState.Failed("demo", problem, wait, "HTTP 502".takeIf { problem == ReportProblem.OTHER }) to older
        }
    }
}

private val MID_RUN_ERRORS = setOf("device_asleep", "runtime_error")
private val ANDROID17_DEMOS = setOf(
    "android17-shizuku", "android17-old-shizuku", "android17-official-shizuku", "android17-shizuku-stopped",
    "grant-no-dialog-android17",
)
private const val POWER_SUMMARY = "已完成 6 次挑战，剩余开拓力 3/300"
private const val DAILY_SUMMARY = "每日实训活跃度 500/500"
private const val REDEEM_SUMMARY = "兑换成功 2 个，兑换码已被使用 1 个"
private val DEMO_CODES = listOf("ABC123DEF", "永远不会抛弃你", "XYZ789")
private val DEMO_SHIZUKU = ShizukuApp(SHIZUKU_MANAGER_PACKAGE, "Shizuku")

/** 日常做到第三个启用的步骤，单个任务正在进行它唯一的一步。 */
private fun running(task: TaskId, planned: List<StepResult>): List<StepResult> = when (task) {
    TaskId.ROUTINE -> planned
        .onStepEvent("兑换码", "started", null).onStepEvent("兑换码", "succeeded", null)
        .onStepEvent("清体力", "started", null).onStepEvent("清体力", "succeeded", POWER_SUMMARY)
        .onStepEvent("日常领奖", "started", null)
    else -> planned.onStepEvent(planned.single().name, "started", null)
}

private fun done(task: TaskId, planned: List<StepResult>): List<StepResult> = planned.map { step ->
    if (step.status != StepStatus.PENDING) {
        step
    } else {
        step.copy(
            status = StepStatus.DONE,
            detail = when (step.name) {
                "清体力" -> POWER_SUMMARY
                "每日实训" -> DAILY_SUMMARY
                "兑换码" -> REDEEM_SUMMARY.takeIf { task == TaskId.REDEEM }
                else -> null
            },
        )
    }
}

private fun summary(task: TaskId) = when (task) {
    TaskId.ROUTINE -> "$POWER_SUMMARY；$DAILY_SUMMARY"
    TaskId.DAILY -> DAILY_SUMMARY
    TaskId.POWER -> POWER_SUMMARY
    TaskId.REDEEM -> REDEEM_SUMMARY
}

/** 领奖一步失败，其余照常完成；单个任务就是唯一的一步失败。 */
private fun partial(task: TaskId, planned: List<StepResult>): List<StepResult> {
    val failing = if (task == TaskId.ROUTINE) "日常领奖" else planned.single().name
    val reason = when (task) {
        TaskId.ROUTINE -> "邮件失败：未确认邮箱附件状态"
        TaskId.REDEEM -> "兑换码使用失败: XYZ789 (3/3)"
        else -> "每日实训页：400 档礼盒点击后仍显示可领取"
    }
    return done(task, planned).map { if (it.name == failing) it.copy(status = StepStatus.FAILED, detail = reason) else it }
}

private fun sample(
    time: String, message: String, level: LogLevel = LogLevel.INFO, category: LogCategory = LogCategory.TASK,
    heading: Boolean = false,
) = LogEntry(time, level, category, message, heading)

private val SAMPLE = listOf(
    sample("21:44:15", "Python 启动与资源准备耗时 2080 ms", category = LogCategory.APP),
    sample("21:44:15", "强制使用 ONNXRuntime(CPU) 初始化 OCR", LogLevel.INFO),
    sample("21:44:16", "OCR 运行时就绪，用时 1.94 秒"),
    sample("21:44:17", "设备端服务启动耗时 1081 ms", category = LogCategory.APP),
    sample("21:44:17", "已创建 1280×720 虚拟屏，display 65"),
    sample("21:44:52", "ADB 看门狗 task_display_changed：display 65 → 0", category = LogCategory.DEVICE),
    sample("21:44:53", "ADB 看门狗 move_back_succeeded：display 65", category = LogCategory.DEVICE),
    sample("21:45:37", "ADB 已点按标题进入"),
    sample("21:46:10", "游戏画面就绪，用时 113.2 秒"),
    sample("21:46:10", "开始触屏每日实训", heading = true),
    sample("21:46:11", "当前界面：主界面"),
    sample("21:46:19", "切换到：星际和平指南-每日实训"),
    sample("21:46:22", "当前活跃度 300/500"),
    sample("21:47:01", "派遣委托或收取1次委托奖励：已完成"),
    sample("21:47:01", "档位奖励：100 档已领取，200 档已领取，300 档已领取，400 档未达成，500 档未达成"),
    sample("21:47:01", "每日实训活跃度 300/500"),
)

private val FAILURE = listOf(
    sample("21:47:03", "切换界面超时，正在重试", LogLevel.WARNING),
    sample("21:47:09", "邮件失败：未确认邮箱附件状态", LogLevel.ERROR),
)
