package top.m7a.ui

import android.content.Intent
import android.content.Context
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.ui.platform.LocalContext
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import top.m7a.UpdatePreferences
import java.io.IOException
import java.time.Instant
import java.time.LocalDate
import java.time.temporal.ChronoUnit

/** adb shell am start … --es demo ready --es tab SETTINGS --es page UPDATE --es update available */
@Composable
internal fun rememberDemoUpdater(intent: Intent, preferences: UpdatePreferences): AppUpdater {
    val scene = intent.getStringExtra("update") ?: "idle"
    val scope = rememberCoroutineScope()
    val assets = LocalContext.current.assets
    return remember(scene, scope, assets, preferences) {
        val fullChangelog = assets.open("Changelog.md").bufferedReader(Charsets.UTF_8).use { it.readText() }
        val changelog = if (scene == "markdown" || scene == "alerts") {
            fullChangelog.lineSequence().dropWhile { it != "## $MARKDOWN_VERSION" }.joinToString("\n")
        } else {
            fullChangelog.lineSequence().dropWhile { it != "## $BETA_VERSION" }.joinToString("\n")
        }
        fun release(version: String, date: LocalDate) = UpdateRelease(
            version, date,
            changelog.lineSequence().dropWhile { it != "## $version" }.drop(1)
                .takeWhile { !it.startsWith("## ") }.joinToString("\n").trim(),
            187_600_000,
        )
        val stable = when (scene) {
            "alerts" -> UpdateRelease(MARKDOWN_VERSION, LocalDate.of(2026, 12, 12), ALERTS_DEMO_NOTE, 187_600_000)
            "markdown" -> release(MARKDOWN_VERSION, LocalDate.of(2026, 12, 11))
            else -> release(STABLE_VERSION, LocalDate.of(2026, 11, 8))
        }
        val beta = if (scene == "markdown" || scene == "alerts") stable else release(BETA_VERSION, LocalDate.of(2026, 11, 9))
        val installedVersion = demoInstalledVersion(scene)
        val update = if (preferences.channel.includesPrerelease) beta else stable
        val checker = UpdateCheckController(
            scope = scope,
            initialChannel = preferences.channel,
            installedVersion = installedVersion,
            findRelease = { channel ->
                delay(750)
                when (scene) {
                    "offline" -> throw IOException("演示更新检查失败")
                    "latest" -> stable.copy(version = installedVersion)
                    else -> if (channel.includesPrerelease) beta else stable
                }
            },
            saveChannel = { preferences.channel = it },
            initialState = when (scene) {
                "available", "history", "history-error", "history-partial", "history-many", "history-live", "markdown", "alerts" ->
                    UpdateState.Available(update)
                "failed" -> UpdateState.CheckFailed
                "latest" -> UpdateState.Latest(null)
                "ready" -> UpdateState.Available(update, UpdatePackageState.Ready())
                else -> UpdateState.Idle
            },
        )
        if (scene == "discovery") checker.check(automatic = true)
        DemoUpdater(scene, scope, checker, changelog)
    }
}

private const val STABLE_VERSION = "v2026.11.8"
private const val BETA_VERSION = "v2026.11.9-beta"
private const val MARKDOWN_VERSION = "v2026.12.12"

private val ALERTS_DEMO_NOTE = """
> [!WARNING]
> 使用 **v2026.12.5 ～ v2026.12.7** 且提示「更新被阻塞」的用户，请参阅 [旧版本升级处理办法](https://m7a.top/docs/#/assets/docs/UpdateBlocked)。

> [!IMPORTANT]
> 本次升级调整了配置目录结构，请勿删除 `userdata` 文件夹。

> [!CAUTION]
> 覆盖安装前请先彻底退出正在运行的旧版本，否则可能写入失败。

> [!TIP]
> 已有 Mirror酱 CDK 的用户可直接使用高速增量更新。

> [!NOTE]
> 以下为普通补充说明，适合放兼容性或背景信息。

> 这是普通引用块（不带 `[!...]` 标记），仍然保持原有的粉色竖条样式。
""".trimIndent()

internal fun demoInstalledVersion(scene: String): String = when (scene) {
    "discovery", "history", "history-error", "history-partial", "history-live" -> "v2026.10.16"
    "history-many" -> "v2026.1.19"
    "markdown", "alerts" -> "v2026.12.8"
    else -> "v2026.11.7"
}

private class DemoUpdater(
    private val scene: String,
    private val scope: CoroutineScope,
    private val checker: UpdateCheckController,
    private val changelog: String,
) : AppUpdater, UpdateChecker by checker {
    private var transfer: Job? = null

    override suspend fun loadHistory(installedVersion: String, release: UpdateRelease, includePrerelease: Boolean): UpdateHistory {
        if (scene == "history-live") return super.loadHistory(installedVersion, release, includePrerelease)
        delay(600)
        if (scene == "history-error") throw IOException("演示历史更新记录请求失败")
        return withContext(Dispatchers.Default) {
            val fromTarget = changelog.lineSequence().dropWhile { it != "## ${release.version}" }.joinToString("\n")
            val document = if (scene == "history-partial") fromTarget.substringBefore("\n## $installedVersion\n") else fromTarget
            collectUpdateHistory(document, installedVersion, release, includePrerelease)
        }
    }

    override suspend fun queryCdkExpiry(cdk: String): Instant {
        if (scene == "cdk-live") return super.queryCdkExpiry(cdk)
        delay(500)
        if (cdk == "PREVIEW-EXPIRED") throw MirrorCdkError(7001)
        return Instant.now().plus(26, ChronoUnit.DAYS).plusSeconds(60)
    }

    override fun onCdkChanged() {
        val available = snapshot.value.state as? UpdateState.Available ?: return
        val failed = available.packageState as? UpdatePackageState.DownloadFailed
        if (failed?.source == UpdateSource.MIRROR && failed.problem.needsNewCdk) {
            checker.updatePackageState(UpdatePackageState.Idle)
        }
    }

    override fun download(source: UpdateSource, cdk: String?) {
        if (transfer?.isActive == true) return
        val available = snapshot.value.state as? UpdateState.Available ?: return
        if (source == UpdateSource.MIRROR && (cdk.isNullOrBlank() || cdk == "PREVIEW-EXPIRED")) {
            checker.updatePackageState(UpdatePackageState.DownloadFailed(UpdateSource.MIRROR, UpdateProblem.CDK_EXPIRED))
            return
        }
        val total = checkNotNull(available.release.sizeBytes)
        checker.updatePackageState(UpdatePackageState.Downloading(0, total))
        transfer = scope.launch {
            if (scene == "download-failed") {
                delay(600)
                checker.updatePackageState(UpdatePackageState.DownloadFailed(source))
                return@launch
            }
            for (tick in 1..20) {
                delay(500)
                checker.updatePackageState(UpdatePackageState.Downloading(total * tick / 20, total))
            }
            checker.updatePackageState(UpdatePackageState.Verifying)
            delay(900)
            checker.updatePackageState(UpdatePackageState.Ready())
        }
    }

    override fun cancelDownload() {
        checker.updatePackageState(UpdatePackageState.Cancelling)
        transfer?.cancel()
        checker.updatePackageState(UpdatePackageState.Idle)
    }

    override fun install(context: Context) {
        checker.updatePackageState(UpdatePackageState.Ready(InstallStatus.OPENED))
    }
}
