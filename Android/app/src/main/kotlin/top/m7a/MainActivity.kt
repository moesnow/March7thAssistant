package top.m7a

import android.Manifest
import android.app.ActivityManager
import android.app.Application
import android.app.KeyguardManager
import android.content.BroadcastReceiver
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.graphics.BitmapFactory
import android.graphics.Color
import android.net.Uri
import android.os.Build
import android.os.Bundle
import android.os.PowerManager
import android.os.SystemClock
import android.provider.Settings
import android.widget.Toast
import androidx.annotation.StringRes
import android.view.KeyEvent
import android.view.WindowManager
import androidx.activity.ComponentActivity
import androidx.activity.SystemBarStyle
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.SnackbarDuration
import androidx.compose.material3.SnackbarHost
import androidx.compose.material3.SnackbarHostState
import androidx.compose.material3.SnackbarVisuals
import androidx.compose.material3.Surface
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.State
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.snapshotFlow
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.ViewModelProvider
import androidx.lifecycle.compose.collectAsStateWithLifecycle
import androidx.lifecycle.compose.currentStateAsState
import androidx.lifecycle.viewModelScope
import androidx.lifecycle.lifecycleScope
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import java.io.File
import top.m7a.ui.App
import top.m7a.ui.AndroidAppUpdater
import top.m7a.ui.AppActions
import top.m7a.ui.Appearance
import top.m7a.ui.EvernightIntro
import top.m7a.ui.DeviceInfo
import top.m7a.ui.FeedbackFrameSelection
import top.m7a.ui.FeedbackNotice
import top.m7a.ui.GitHubUpdateReleases
import top.m7a.ui.HOME_TASKS
import top.m7a.ui.HolidayKey
import top.m7a.ui.M7ATheme
import top.m7a.ui.MirrorUpdateReleases
import top.m7a.ui.normalizeHolidayPreference
import top.m7a.ui.Notice
import top.m7a.ui.NoticeEvent
import top.m7a.ui.NoticeLevel
import top.m7a.ui.ThemeMode
import top.m7a.ui.UpdateCheckController
import top.m7a.ui.UpdateApkStore
import top.m7a.ui.activeHoliday
import top.m7a.ui.apkInstallIntent
import top.m7a.ui.brandLogoResource
import top.m7a.ui.demoFrom
import top.m7a.ui.rememberDemoUpdater
import top.m7a.ui.rememberHolidayDay
import top.m7a.ui.rememberedWebLogin
import top.m7a.ui.reportServerFrom
import top.m7a.ui.resolveAndroidUpdateRelease
import top.m7a.ui.unknownApkSourcesIntent

/** 正式界面的宿主。任务状态和操作都走 TaskController，这里只处理系统权限、文件选择和外部跳转。 */
internal fun shouldKeepScreenOn(state: TaskState, demoMode: Boolean): Boolean =
    !demoMode && state.busy && !state.panelOff

/** 直接观察生效的角色和节日，退到后台结束首次动画时也能更新系统入口。 */
internal fun Appearance.systemBrand(holiday: State<HolidayKey?>) = snapshotFlow {
    val night = evernightActive
    SystemBrand(night, brandLogoResource(night, holiday.value?.artwork))
}

/** 需要跨应用或对话框显示的系统提示，使用文字标明级别。 */
internal enum class SystemNotice(val level: NoticeLevel, @param:StringRes val text: Int) {
    OPEN_FAILED(NoticeEvent.FAILED.level, R.string.no_app_to_open),
    INSTALL_PERMISSION(NoticeLevel.WARNING, R.string.update_install_permission),
    INSTALLER_FAILED(NoticeEvent.FAILED.level, R.string.update_install_failed),
    SHIZUKU_FAILED(NoticeEvent.FAILED.level, R.string.shizuku_install_failed);

    val label = if (level == NoticeLevel.WARNING) R.string.logs_filter_warning else R.string.logs_filter_error
}

class MainActivity : ComponentActivity() {
    private val controller by lazy { TaskController.get(this) }
    private lateinit var appearance: Appearance
    private val updatePreferences by lazy { UpdatePreferences(applicationContext) }
    private val liveUpdater by lazy { ViewModelProvider(this)[AndroidUpdateViewModel::class.java].updater }
    private val usage by lazy { UsageTelemetry.get(this) }
    private val reporter by lazy { IssueReporter.get(this) }
    private var demoMode = false
    private var demoHonorPrompt by mutableStateOf(false)
    private var demoOplusPrompt by mutableStateOf(false)
    private var demoDisplayScalePrompt by mutableStateOf(false)
    private lateinit var signaturePromptGate: UnofficialSignaturePromptGate
    private var showUnofficialSignatureDialog by mutableStateOf(false)
    private var notificationsAllowed by mutableStateOf(true)
    private var ignoringBatteryOptimizations by mutableStateOf<Boolean?>(null)
    private var powerSaveMode by mutableStateOf<Boolean?>(null)
    private var colorCorrectionActive by mutableStateOf<Boolean?>(null)
    private var hasOplusGameAssistant by mutableStateOf(false)
    private var telemetryEnabled by mutableStateOf(true)
    private val uiPrefs by lazy { getSharedPreferences(UI_PREFS, MODE_PRIVATE) }
    /** 网页版上次确认过已登录。App 重启后网页登录态回到 UNKNOWN，首页据此直接给「开始」。 */
    private var webLoginRemembered by mutableStateOf(false)
    /** 首页大按钮固定跑的任务。任务页里单独开始的任务不改它。 */
    private var homeTask by mutableStateOf(TaskId.ROUTINE)
    private var preparingShizukuInstall = false
    private var packingFeedback by mutableStateOf(false)
    private var pendingFeedbackSelection: BooleanArray? = null
    private val feedbackNotices = SnackbarHostState()
    private var screenOffRegistered = false
    private val screenOffReceiver = object : BroadcastReceiver() {
        override fun onReceive(context: Context?, intent: Intent?) {
            if (intent?.action == Intent.ACTION_SCREEN_OFF && !demoMode) {
                controller.onScreenOff()
            }
        }
    }

    private val notificationRequest = registerForActivityResult(ActivityResultContracts.RequestPermission()) {
        refreshNotifications()
        controller.start()
    }
    private val feedbackRequest = registerForActivityResult(ActivityResultContracts.CreateDocument("application/zip")) { target ->
        val selection = FeedbackFrameSelection.restore(pendingFeedbackSelection)
        pendingFeedbackSelection = null
        if (target != null) saveFeedback(target, selection) else showFeedbackNotice(FeedbackNotice.CANCELED)
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putBooleanArray(FEEDBACK_SELECTION, pendingFeedbackSelection)
        outState.putBoolean(UNOFFICIAL_SIGNATURE_VISIBLE, signaturePromptGate.visible)
        outState.putBoolean(UNOFFICIAL_SIGNATURE_ARMED, signaturePromptGate.armed)
        super.onSaveInstanceState(outState)
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        pendingFeedbackSelection = savedInstanceState?.getBooleanArray(FEEDBACK_SELECTION)
        telemetryEnabled = usage.enabled
        webLoginRemembered = uiPrefs.getBoolean(KEY_WEB_LOGIN, false)
        val demo = demoFrom(intent)
        demoMode = demo != null
        val shouldWarnSignature = if (demo != null) {
            demo.unofficialSignaturePrompt
        } else {
            checkAppSignature().shouldWarnOnLaunch
        }
        signaturePromptGate = UnofficialSignaturePromptGate(
            shouldWarn = shouldWarnSignature,
            initialVisible = savedInstanceState?.getBoolean(UNOFFICIAL_SIGNATURE_VISIBLE, false) ?: false,
            initialArmed = savedInstanceState?.getBoolean(UNOFFICIAL_SIGNATURE_ARMED, true) ?: true,
        )
        showUnofficialSignatureDialog = signaturePromptGate.visible
        homeTask = if (demo != null) demo.homeTask ?: demo.state.task.takeIf { it in HOME_TASKS } ?: TaskId.ROUTINE else loadHomeTask()
        if (!demoMode) {
            ContextCompat.registerReceiver(
                this,
                screenOffReceiver,
                IntentFilter(Intent.ACTION_SCREEN_OFF),
                ContextCompat.RECEIVER_NOT_EXPORTED,
            )
            screenOffRegistered = true
        }
        demoHonorPrompt = demo?.state?.honorSmartResolutionPrompt == true
        demoOplusPrompt = demo?.state?.oplusPermissionMonitoringPrompt == true
        demoDisplayScalePrompt = demo?.state?.displayScalePrompt == true
        reportServerFrom(intent)?.let { reporter.server = it }
        val appearanceModel = ViewModelProvider(this)[AppearanceViewModel::class.java]
        appearance = appearanceModel.load(demo != null, demo?.theme, demo?.holiday)
        val actions = actions()
        // 先注册兜底，之后 Compose 的页面、全屏、任务确认和解锁动画优先处理返回。
        onBackPressedDispatcher.registerLauncherBack(
            Build.VERSION.SDK_INT, isTaskRoot, intent.getBooleanExtra(EXTRA_FROM_LAUNCHER, false),
        ) { moveTaskToBack(false) }
        setContent {
            val dark = when (appearance.mode) {
                ThemeMode.SYSTEM -> isSystemInDarkTheme()
                ThemeMode.LIGHT -> false
                ThemeMode.DARK, ThemeMode.EVERNIGHT -> true
            }
            DisposableEffect(dark) {
                val bars = SystemBarStyle.auto(Color.TRANSPARENT, Color.TRANSPARENT) { dark }
                enableEdgeToEdge(bars, bars)
                onDispose {}
            }
            val state by controller.state.collectAsStateWithLifecycle()
            LaunchedEffect(state.webLogin, state.errorCode) {
                if (demo == null) rememberWebLogin(rememberedWebLogin(webLoginRemembered, state.webLogin, state.errorCode))
            }
            val keepScreenOn = shouldKeepScreenOn(state, demo != null)
            DisposableEffect(keepScreenOn) {
                if (keepScreenOn) {
                    window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                } else {
                    window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                }
                onDispose {
                    window.clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
                }
            }
            val logs by controller.logs.collectAsStateWithLifecycle()
            val lastRun by controller.lastRun.collectAsStateWithLifecycle()
            val report by reporter.state.collectAsStateWithLifecycle()
            val reportHistory by reporter.history.collectAsStateWithLifecycle()
            val device = remember(
                notificationsAllowed, ignoringBatteryOptimizations, powerSaveMode, colorCorrectionActive, hasOplusGameAssistant,
                webLoginRemembered, homeTask,
            ) {
                DeviceInfo(
                    sdk = demo?.sdk ?: Build.VERSION.SDK_INT,
                    release = demo?.release ?: Build.VERSION.RELEASE,
                    miui = demo?.miui ?: isXiaomiDevice(),
                    honor = demo?.honor ?: isHonorDevice(),
                    oplus = demo?.oplus ?: isOplusDevice(),
                    vivo = demo?.vivo ?: isVivoDevice(),
                    notificationsAllowed = notificationsAllowed,
                    version = demo?.installedVersion ?: BuildConfig.VERSION_NAME,
                    ignoringBatteryOptimizations = if (demo != null) null else ignoringBatteryOptimizations,
                    powerSaveMode = if (demo != null) demo.powerSaveMode else powerSaveMode,
                    colorCorrectionActive = if (demo != null) null else colorCorrectionActive,
                    hasOplusGameAssistant = if (demo != null) demo.oplus == true else hasOplusGameAssistant,
                    webLoginRemembered = if (demo != null) demo.webLoginRemembered else webLoginRemembered,
                    homeTask = homeTask,
                )
            }
            val today = rememberHolidayDay()
            val holiday = remember(appearance, today) { appearance.activeHoliday(today) }
            M7ATheme(dark, appearance, holiday.value) {
                LaunchedEffect(appearance, holiday) {
                    var previousLogo: Int? = null
                    appearance.systemBrand(holiday).collect { brand ->
                        val name = tr(brand.label)
                        title = name
                        val bitmap = BitmapFactory.decodeResource(resources, brand.logo)
                        @Suppress("DEPRECATION")
                        fun updateRecents() = setTaskDescription(ActivityManager.TaskDescription(name, bitmap))

                        updateRecents()
                        if (demo == null) appearanceModel.refreshLauncher(brand)
                        // Android 异步覆盖同一任务的图标文件，最近任务可能短暂读到旧图。
                        // 换图时用同一张位图再提交一次，便于系统从待写队列读取新图。
                        if (demo == null && previousLogo != null && previousLogo != brand.logo) updateRecents()
                        previousLogo = brand.logo
                    }
                }
                Box(Modifier.fillMaxSize()) {
                    if (demo != null) {
                        val preview = rememberDemoUpdater(intent, updatePreferences)
                        App(
                            demo.state.copy(
                                honorSmartResolutionPrompt = demoHonorPrompt,
                                oplusPermissionMonitoringPrompt = demoOplusPrompt,
                                displayScalePrompt = demoDisplayScalePrompt,
                            ),
                            demo.logs, controller::catalog, device, appearance, actions, updatePreferences,
                            initialTab = demo.tab, initialPage = demo.page, initialPageArg = demo.pageArg, initialLive = demo.live,
                            updater = preview, telemetryEnabled = telemetryEnabled,
                            lastRun = demo.record, feedbackFrames = controller::feedbackFrames, packingFeedback = packingFeedback,
                            report = demo.report ?: ReportState.Idle, reportHistory = demo.reportHistory,
                            demoMode = true,
                            unofficialSignaturePrompt = showUnofficialSignatureDialog,
                            onDismissUnofficialSignaturePrompt = {
                                signaturePromptGate.onDismiss()
                                showUnofficialSignatureDialog = false
                            },
                        )
                    } else {
                        val gamePreview by controller.preview.collectAsStateWithLifecycle()
                        App(
                            state, logs, controller::catalog, device, appearance, actions, updatePreferences,
                            updater = liveUpdater, gamePreview = gamePreview, telemetryEnabled = telemetryEnabled,
                            lastRun = lastRun, feedbackFrames = controller::feedbackFrames, packingFeedback = packingFeedback,
                            report = report, reportHistory = reportHistory,
                            unofficialSignaturePrompt = showUnofficialSignatureDialog,
                            onDismissUnofficialSignaturePrompt = {
                                signaturePromptGate.onDismiss()
                                showUnofficialSignatureDialog = false
                            },
                        )
                    }
                    // 系统分享面板挡住界面时暂停计时，回到应用后仍能看到打包提示。
                    if (lifecycle.currentStateAsState().value == Lifecycle.State.RESUMED) {
                        SnackbarHost(
                            feedbackNotices,
                            Modifier.align(Alignment.BottomCenter).navigationBarsPadding().imePadding().padding(16.dp),
                        ) { data ->
                            val message = data.visuals as FeedbackMessage
                            Surface(shape = MaterialTheme.shapes.medium) {
                                Notice(message.notice.level, message.message)
                            }
                        }
                    }
                    if (appearance.intro != null) EvernightIntro(appearance)
                }
            }
        }
    }

    override fun onStart() {
        super.onStart()
        appearance.visible = true
        showUnofficialSignatureDialog = signaturePromptGate.onStart()
        if (!demoMode) {
            controller.appVisibilityChanged(true)
            liveUpdater.check(automatic = true)
        }
    }

    override fun onStop() {
        signaturePromptGate.onStop(isChangingConfigurations)
        if (!isChangingConfigurations) {
            if (!demoMode) {
                controller.appVisibilityChanged(false)
                controller.onActivityBackgrounded()
            }
            appearance.visible = false
            appearance.finishIntro()
        }
        super.onStop()
    }

    override fun onDestroy() {
        if (screenOffRegistered) {
            runCatching { unregisterReceiver(screenOffReceiver) }
            screenOffRegistered = false
        }
        if (!demoMode) {
            controller.onActivityDestroyed(this, isChangingConfigurations, isFinishing)
        }
        super.onDestroy()
    }

    override fun dispatchKeyEvent(event: KeyEvent): Boolean {
        if (event.keyCode == KeyEvent.KEYCODE_ESCAPE && appearance.intro != null) {
            if (event.action == KeyEvent.ACTION_UP) appearance.finishIntro()
            return true
        }
        return super.dispatchKeyEvent(event)
    }

    override fun onPause() {
        controller.foregroundChanged(resumed = false)
        super.onPause()
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        // 有的授权服务用悬浮窗弹授权窗口，界面不会暂停，只会失去焦点。
        controller.foregroundChanged(resumed = hasFocus)
    }

    override fun onResume() {
        super.onResume()
        usage.appOpened(controller.currentWebViewDiagnostics())
        controller.foregroundChanged(resumed = true)
        if (!demoMode) {
            val locked = runCatching { getSystemService(KeyguardManager::class.java).isKeyguardLocked }.getOrDefault(false)
            controller.onActivityForegroundResumed(locked)
        }
        controller.refreshPermission()
        controller.recover()
        refreshNotifications()
        refreshBatteryOptimization()
        refreshDisplayEnvironment()
    }

    private fun actions() = AppActions(
        start = ::start,
        stop = controller::stop,
        selectTask = { controller.selectTask(it) },
        tryUpdateConfig = controller::updateConfig,
        selectPrivilege = { controller.selectPrivilege(it) },
        requestPermission = controller::requestPermission,
        showManualGrant = controller::showManualGrant,
        openShizuku = {
            open(DeviceAccess.SHIZUKU_MANAGER_PACKAGES.firstNotNullOfOrNull {
                packageManager.getLaunchIntentForPackage(it)
            } ?: view(bundledShizukuForSdk(Build.VERSION.SDK_INT).releaseUrl))
        },
        installShizuku = ::installShizuku,
        downloadShizuku = { open(view(bundledShizukuForSdk(Build.VERSION.SDK_INT).releaseUrl)) },
        openShizukuSettings = {
            open(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", SHIZUKU_MANAGER_PACKAGE, null)))
        },
        openShizukuManual = { open(view(tr(R.string.url_shizuku_manual))) },
        openProjectPage = { open(view(PROJECT_PAGE)) },
        openUpdateUrl = { open(view(it)) },
        openAppSettings = {
            open(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.fromParts("package", packageName, null)))
        },
        openNotificationSettings = {
            open(Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS).putExtra(Settings.EXTRA_APP_PACKAGE, packageName))
        },
        openDisplaySettings = ::openDisplaySettings,
        openBatterySaverSettings = ::openBatterySaverSettings,
        openOplusGameAssistant = ::openOplusGameAssistant,
        openDeveloperSettings = ::openDeveloperSettings,
        openLocaleSettings = ::openLocaleSettings,
        dismissHonorSmartResolutionPrompt = { confirmedClosed ->
            if (demoMode) demoHonorPrompt = false
            else controller.dismissHonorSmartResolutionPrompt(confirmedClosed)
        },
        dismissOplusPermissionMonitoringPrompt = { confirmedEnabled ->
            if (demoMode) demoOplusPrompt = false
            else controller.dismissOplusPermissionMonitoringPrompt(confirmedEnabled)
        },
        dismissDisplayScalePrompt = {
            if (demoMode) demoDisplayScalePrompt = false
            else controller.dismissDisplayScalePrompt()
        },
        saveFeedback = { selection ->
            pendingFeedbackSelection = selection.savedState()
            runCatching { feedbackRequest.launch(feedbackFileName(System.currentTimeMillis())) }
                .onFailure {
                    pendingFeedbackSelection = null
                    showFeedbackNotice(FeedbackNotice.PICKER_FAILED)
                }
        },
        shareFeedback = ::shareFeedback,
        pendingReport = reporter::pendingReport,
        uploadReport = ::uploadReport,
        copyReportCode = ::copyReportCode,
        dismissReport = { reporter.dismiss() },
        setTelemetryEnabled = {
            usage.setEnabled(it)
            telemetryEnabled = usage.enabled
        },
        // 演示模式不碰真实的运行方式、WebView 和任务。
        selectRunMode = { if (!demoMode) controller.selectRunMode(it) },
        recheckWebView = { if (!demoMode) controller.recheckWebView() },
        openWebViewUpdate = { if (!controller.openWebViewUpdate(this)) toast(SystemNotice.OPEN_FAILED) },
        openWebLogin = { if (!demoMode) controller.openWebLogin() },
        closeWebLogin = { if (!demoMode) controller.closeWebLogin() },
        logoutWebLogin = { onCleared ->
            if (demoMode) {
                onCleared()
            } else {
                rememberWebLogin(false)
                controller.logoutWebLogin {
                    if (!isFinishing && !isDestroyed) onCleared()
                }
            }
        },
        resumeTask = { if (!demoMode) controller.resumeTask() },
        // 先选中再开始；选不上（运行中或这种运行方式没有这个任务）就什么都不做，免得开始了别的任务。
        startTask = { task -> if (!demoMode && controller.selectTask(task)) start() },
        setHomeTask = ::saveHomeTask,
        setSpecialDone = { task, done -> if (!demoMode) controller.setSpecialDone(task, done) },
        setWebStreamDimmed = { if (!demoMode) controller.setWebStreamDimmed(it) },
        attachWebView = { if (!demoMode) controller.attachWebView(this, it) },
        detachWebView = { if (!demoMode) controller.detachWebView(it) },
    )

    /** 读首页任务。第一次用到时沿用原来选中的任务（能放在首页的那几项），以后就不再跟着任务页里开始的任务变。 */
    private fun loadHomeTask(): TaskId {
        val saved = uiPrefs.getString(KEY_HOME_TASK, null)?.let { name -> TaskId.entries.firstOrNull { it.name == name } }
        if (saved != null) return saved
        val migrated = controller.state.value.task.takeIf { it in HOME_TASKS } ?: TaskId.ROUTINE
        uiPrefs.edit().putString(KEY_HOME_TASK, migrated.name).apply()
        return migrated
    }

    private fun saveHomeTask(task: TaskId) {
        homeTask = task
        if (!demoMode) uiPrefs.edit().putString(KEY_HOME_TASK, task.name).apply()
    }

    private fun rememberWebLogin(value: Boolean) {
        if (value == webLoginRemembered) return
        webLoginRemembered = value
        uiPrefs.edit().putBoolean(KEY_WEB_LOGIN, value).apply()
    }

    /** Android 13 起先问一次通知权限，前台服务的进度和停止按钮靠它显示。无论是否允许都继续启动。 */
    private fun start() {
        if (Build.VERSION.SDK_INT >= 33 && !askedForNotifications &&
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED
        ) {
            askedForNotifications = true
            notificationRequest.launch(Manifest.permission.POST_NOTIFICATIONS)
        } else {
            controller.start()
        }
    }

    private fun refreshNotifications() {
        notificationsAllowed = Build.VERSION.SDK_INT < 33 ||
            checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) == PackageManager.PERMISSION_GRANTED
    }

    private fun refreshBatteryOptimization() {
        ignoringBatteryOptimizations = runCatching {
            getSystemService(PowerManager::class.java).isIgnoringBatteryOptimizations(packageName)
        }.getOrNull()
    }

    private fun refreshDisplayEnvironment() {
        powerSaveMode = runCatching {
            getSystemService(PowerManager::class.java).isPowerSaveMode
        }.getOrNull()
        colorCorrectionActive = runCatching {
            Settings.Secure.getInt(contentResolver, "accessibility_display_inversion_enabled", 0) == 1 ||
                Settings.Secure.getInt(contentResolver, "accessibility_display_daltonizer_enabled", 0) == 1
        }.getOrNull()
        hasOplusGameAssistant = OPLUS_GAME_ASSISTANT_PACKAGES.any {
            runCatching { packageManager.getLaunchIntentForPackage(it) != null }.getOrDefault(false)
        }
    }

    private fun installShizuku() {
        if (controller.state.value.busy || preparingShizukuInstall) return
        if (shizukuPermission() != PermissionState.NOT_INSTALLED) {
            controller.refreshPermission()
            return
        }
        try {
            if (!packageManager.canRequestPackageInstalls()) {
                startActivity(unknownApkSourcesIntent(this))
                toast(SystemNotice.INSTALL_PERMISSION)
                return
            }
        } catch (_: Exception) {
            toast(SystemNotice.INSTALLER_FAILED)
            return
        }
        preparingShizukuInstall = true
        lifecycleScope.launch {
            try {
                val apk = withContext(Dispatchers.IO) { prepareBundledShizuku(this@MainActivity) }
                if (shizukuPermission() != PermissionState.NOT_INSTALLED) {
                    controller.refreshPermission()
                } else if (!controller.state.value.busy) {
                    open(apkInstallIntent(this@MainActivity, apk), SystemNotice.INSTALLER_FAILED)
                }
            } catch (error: CancellationException) {
                throw error
            } catch (_: Exception) {
                toast(SystemNotice.SHIZUKU_FAILED)
            } finally {
                preparingShizukuInstall = false
            }
        }
    }

    private class FeedbackMessage(val notice: FeedbackNotice, override val message: String) : SnackbarVisuals {
        override val actionLabel: String? = null
        override val withDismissAction = false
        override val duration = SnackbarDuration.Short
    }

    private fun showFeedbackNotice(notice: FeedbackNotice) {
        lifecycleScope.launch {
            feedbackNotices.currentSnackbarData?.dismiss()
            feedbackNotices.showSnackbar(FeedbackMessage(notice, tr(notice.text)))
        }
    }

    private fun saveFeedback(target: Uri, selection: FeedbackFrameSelection) {
        if (packingFeedback) return
        packingFeedback = true
        lifecycleScope.launch {
            try {
                val result = withContext(Dispatchers.IO) {
                    runCatching {
                        checkNotNull(contentResolver.openOutputStream(target)).use { output ->
                            val status = controller.writeFeedback(output, selection.withFrames)
                            selection.missingFromPackage(status)
                        }
                    }
                }
                showFeedbackNotice(FeedbackNotice.saved(result))
            } finally {
                packingFeedback = false
            }
        }
    }

    /** 打包到缓存目录再交给系统分享面板。 */
    private fun shareFeedback(selection: FeedbackFrameSelection) {
        if (packingFeedback) return
        packingFeedback = true
        lifecycleScope.launch {
            try {
                val (file, missingFrames) = withContext(Dispatchers.IO) {
                    // 缓存里只留最新的一份。
                    val folder = File(cacheDir, FEEDBACK_FOLDER).apply {
                        deleteRecursively()
                        mkdirs()
                    }
                    val zip = File(folder, feedbackFileName(System.currentTimeMillis()))
                    val status = zip.outputStream().use { controller.writeFeedback(it, selection.withFrames) }
                    zip to selection.missingFromPackage(status)
                }
                val uri = FileProvider.getUriForFile(this@MainActivity, "$packageName.feedback", file)
                val send = Intent(Intent.ACTION_SEND)
                    .setType("application/zip")
                    .putExtra(Intent.EXTRA_STREAM, uri)
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                send.clipData = ClipData.newRawUri(null, uri)
                startActivity(Intent.createChooser(send, tr(R.string.feedback_share_title)))
                FeedbackNotice.packed(missingFrames)?.let(::showFeedbackNotice)
            } catch (error: CancellationException) {
                throw error
            } catch (_: Exception) {
                showFeedbackNotice(FeedbackNotice.SHARE_FAILED)
            } finally {
                packingFeedback = false
            }
        }
    }

    /** 一键上报最近一轮。任务进行中和演示模式下不上报。 */
    private fun uploadReport(withFrames: Boolean, note: String) {
        val record = controller.lastRun.value ?: return
        if (demoMode || controller.state.value.busy || record.feedbackFiles != FeedbackFiles.READY) return
        reporter.send(record.id, record.task, withFrames, note, usage::identity) { directory, runId ->
            controller.prepareReport(directory, runId, record.id, withFrames, note)
        }
    }

    private fun copyReportCode(code: String) {
        val copied = runCatching {
            getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText(tr(R.string.feedback_code_label), code))
        }.isSuccess
        FeedbackNotice.copied(copied, Build.VERSION.SDK_INT)?.let(::showFeedbackNotice)
    }

    private fun openDisplaySettings() {
        if (runCatching { startActivity(Intent(Settings.ACTION_DISPLAY_SETTINGS)) }.isSuccess) return
        open(Intent(Settings.ACTION_SETTINGS))
    }

    private fun openBatterySaverSettings() {
        if (runCatching { startActivity(Intent(Settings.ACTION_BATTERY_SAVER_SETTINGS)) }.isSuccess) return
        open(Intent(Settings.ACTION_SETTINGS))
    }

    private fun openOplusGameAssistant() {
        val launch = OPLUS_GAME_ASSISTANT_PACKAGES.firstNotNullOfOrNull {
            runCatching { packageManager.getLaunchIntentForPackage(it) }.getOrNull()
        }
        if (launch != null && runCatching { startActivity(launch) }.isSuccess) return
        openDisplaySettings()
    }

    private fun openDeveloperSettings() {
        if (runCatching { startActivity(Intent(Settings.ACTION_APPLICATION_DEVELOPMENT_SETTINGS)) }.isSuccess) return
        open(Intent(Settings.ACTION_SETTINGS))
    }

    private fun openLocaleSettings() {
        if (runCatching { startActivity(Intent(Settings.ACTION_LOCALE_SETTINGS)) }.isSuccess) return
        open(Intent(Settings.ACTION_SETTINGS))
    }

    private fun view(url: String) = Intent(Intent.ACTION_VIEW, Uri.parse(url))

    private fun open(intent: Intent, failure: SystemNotice = SystemNotice.OPEN_FAILED) {
        runCatching { startActivity(intent) }.onFailure { toast(failure) }
    }

    private fun toast(notice: SystemNotice) {
        val message = tr(R.string.brief_pair, tr(notice.label), tr(notice.text))
        Toast.makeText(this, message, Toast.LENGTH_SHORT).show()
    }

    companion object {
        private const val FEEDBACK_SELECTION = "feedback.selection"
        private const val UNOFFICIAL_SIGNATURE_VISIBLE = "unofficial_signature.visible"
        private const val UNOFFICIAL_SIGNATURE_ARMED = "unofficial_signature.armed"
        // 与 res/xml/feedback_paths.xml 的 cache-path 一致。
        private const val FEEDBACK_FOLDER = "feedback"
        // 与 AppearanceViewModel 共用界面自己的偏好文件。
        private const val UI_PREFS = "ui"
        private const val KEY_WEB_LOGIN = "web_login_remembered"
        private const val KEY_HOME_TASK = "home_task"
        private const val PROJECT_PAGE = "https://github.com/moesnow/March7thAssistant"
        private var askedForNotifications = false
    }
}

/** 旋转和多窗口调整沿用同一套连点窗口与动画时钟，重新启动应用时只恢复已保存的选择。 */
internal class AppearanceViewModel(private val app: Application) : AndroidViewModel(app) {
    private val prefs = app.getSharedPreferences("ui", Application.MODE_PRIVATE)
    private val writes = Mutex()
    private var appearance: Appearance? = null

    fun load(preview: Boolean, previewTheme: ThemeMode?, previewHoliday: String? = null): Appearance = appearance ?: Appearance(
        savedTheme = previewTheme ?: ThemeMode.entries.firstOrNull { it.name == prefs.getString("theme", null) } ?: ThemeMode.SYSTEM,
        unlocked = prefs.getBoolean("evernight_unlocked", false) || previewTheme == ThemeMode.EVERNIGHT,
        shortcutUsed = prefs.getBoolean("evernight_shortcut_used", false),
        saveTheme = { theme, unlocked, done ->
            if (preview) done(true) else viewModelScope.launch {
                writes.withLock {
                    val saved = withContext(Dispatchers.IO) {
                        val previous = prefs.getString("theme", null)
                        val wasUnlocked = prefs.getBoolean("evernight_unlocked", false)
                        val ok = prefs.edit().putString("theme", theme.name).putBoolean("evernight_unlocked", unlocked).commit()
                        if (!ok) {
                            // commit 失败时 SharedPreferences 也会改内存值，须一起还原。
                            prefs.edit().putString("theme", previous).putBoolean("evernight_unlocked", wasUnlocked).apply()
                        }
                        ok
                    }
                    done(saved)
                }
            }
        },
        saveShortcutUsed = { if (!preview) prefs.edit().putBoolean("evernight_shortcut_used", true).apply() },
        savedHoliday = normalizeHolidayPreference(previewHoliday ?: prefs.getString("holiday_theme", null)),
        saveHoliday = { holiday, done ->
            if (preview) done(true) else viewModelScope.launch {
                writes.withLock {
                    val saved = withContext(Dispatchers.IO) {
                        val previous = prefs.getString("holiday_theme", null)
                        val ok = prefs.edit().putString("holiday_theme", holiday).commit()
                        if (!ok) {
                            prefs.edit().apply {
                                if (previous == null) remove("holiday_theme") else putString("holiday_theme", previous)
                            }.apply()
                        }
                        ok
                    }
                    done(saved)
                }
            }
        },
    ).also { appearance = it }

    // 与主题和节日的保存串行，避免快速切换或重建界面时旧的图标最后写入。
    fun refreshLauncher(brand: SystemBrand) = viewModelScope.launch {
        writes.withLock { withContext(Dispatchers.IO) { syncLauncherIcon(app, brand) } }
    }
}

internal class AndroidUpdateViewModel(application: Application) : AndroidViewModel(application) {
    private val preferences = UpdatePreferences(application)
    private val packages = UpdateApkStore(application, BuildConfig.VERSION_NAME)
    private val cleanup = viewModelScope.launch { packages.cleanAfterStartup() }
    private val checker = UpdateCheckController(
        scope = viewModelScope,
        initialChannel = preferences.channel,
        installedVersion = BuildConfig.VERSION_NAME,
        findRelease = { channel ->
            cleanup.join()
            resolveAndroidUpdateRelease(
                channel = channel,
                source = preferences.source,
                readCdk = { if (preferences.hasCdk) preferences.readCdk() else null },
                fetchGitHub = GitHubUpdateReleases::latest,
                fetchMirror = { ch, cdk ->
                    MirrorUpdateReleases.latest(ch, BuildConfig.VERSION_NAME, cdk, Build.SUPPORTED_ABIS.toList())
                },
            )
        },
        saveChannel = { preferences.channel = it },
        initialDetectedVersion = preferences.detectedVersion,
        saveDetectedVersion = preferences::setDetectedVersion,
        restorePackage = packages::restore,
        now = SystemClock::elapsedRealtime,
    )
    val updater = AndroidAppUpdater(viewModelScope, checker, packages)
}
