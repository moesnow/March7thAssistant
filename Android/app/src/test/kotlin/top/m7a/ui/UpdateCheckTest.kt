package top.m7a.ui

import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.yield
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.m7a.R

class UpdateCheckTest {
    @Test
    fun stableOnlyOffersPublishedAndroidStableReleases() {
        val entries = listOf(
            AndroidRelease(null, draft = false, prerelease = false),
            candidate("v2026.11.15", draft = true),
            candidate("v2026.11.14-beta"),
            candidate("v2026.11.11", prerelease = true),
            candidate("v2026.10.31"),
            candidate("v2026.11.8"),
        )

        assertEquals("v2026.11.8", selectAndroidRelease(entries, UpdateChannel.STABLE)?.version)
        assertEquals("v2026.11.14-beta", selectAndroidRelease(entries, UpdateChannel.BETA)?.version)
    }

    @Test
    fun betaAlsoOffersNewerStableVersion() {
        val entries = listOf(candidate("v2026.11.9-beta", prerelease = true), candidate("v2026.11.10"))

        assertEquals("v2026.11.10", selectAndroidRelease(entries, UpdateChannel.BETA)?.version)
    }

    @Test(timeout = 5000)
    fun switchingChannelCancelsPreviousCheckAndPersistsChoice() = runBlocking {
        val enteredStable = CompletableDeferred<Unit>()
        val stableResponse = CompletableDeferred<UpdateRelease>()
        val checks = mutableListOf<UpdateChannel>()
        val saved = mutableListOf<UpdateChannel>()
        val checker = UpdateCheckController(
            scope = this,
            initialChannel = UpdateChannel.STABLE,
            installedVersion = "v2026.11.7",
            findRelease = {
                checks += it
                if (it == UpdateChannel.STABLE) {
                    enteredStable.complete(Unit)
                    stableResponse.await()
                } else release("v2026.11.9-beta")
            },
            saveChannel = { saved += it },
        )

        checker.check(automatic = true)
        enteredStable.await()
        checker.check()
        checker.selectChannel(UpdateChannel.BETA)
        stableResponse.complete(release("v2026.11.8"))
        val result = checker.snapshot.first { it.state is UpdateState.Available }

        assertEquals(UpdateChannel.BETA, result.channel)
        assertEquals("v2026.11.9-beta", result.detectedVersion)
        assertEquals(listOf(UpdateChannel.STABLE, UpdateChannel.BETA), checks)
        assertEquals(listOf(UpdateChannel.BETA), saved)
    }

    @Test(timeout = 5000)
    fun offlineStartupKeepsPreviouslyDetectedVersion() = runBlocking {
        val checker = UpdateCheckController(
            scope = this,
            initialChannel = UpdateChannel.STABLE,
            installedVersion = "v2026.11.7",
            initialDetectedVersion = "v2026.11.8",
            findRelease = { error("offline") },
            saveChannel = {},
            saveDetectedVersion = { error("An unsuccessful check must not overwrite the cached version") },
        )
        checker.check(automatic = true)

        val result = checker.snapshot.first { it.state == UpdateState.CheckFailed }
        assertEquals("v2026.11.8", result.detectedVersion)
        assertEquals(NoticeLevel.ERROR, result.state.checkLevel)
        assertEquals(R.string.update_check_failed, result.state.checkNoticeText)
    }

    @Test(timeout = 5000)
    fun failedManualRecheckKeepsTheVersionButReportsAnError() = runBlocking {
        val checker = UpdateCheckController(
            this, UpdateChannel.STABLE, "v2026.11.7", findRelease = { error("offline") }, saveChannel = {},
            initialState = UpdateState.Available(release("v2026.11.8")),
        )
        checker.check()

        val result = checker.snapshot.first { it.state == UpdateState.CheckFailed }
        assertEquals("v2026.11.8", result.detectedVersion)
        assertEquals(NoticeLevel.ERROR, result.state.checkLevel)
        assertEquals(R.string.update_check_failed, result.state.checkNoticeText)
    }

    @Test
    fun checkNoticesDistinguishMissingResultsFromCompletedChecks() {
        assertEquals(NoticeLevel.INFO, UpdateState.Checking.checkLevel)
        assertEquals(NoticeLevel.INFO, UpdateState.NoAndroidRelease.checkLevel)
        assertEquals(NoticeLevel.SUCCESS, UpdateState.Latest(null).checkLevel)
        assertEquals(NoticeLevel.ERROR, UpdateState.CheckFailed.checkLevel)
        assertEquals(R.string.update_check_failed, UpdateState.CheckFailed.checkNoticeText)
        assertEquals(R.string.update_no_android_release, UpdateState.NoAndroidRelease.checkNoticeText)
        assertNull(UpdateState.Latest(null).checkNoticeText)
        assertNull(UpdateState.Checking.checkNoticeText)
    }

    @Test
    fun failedDownloadsAreErrorsEvenWhenTheUserCanSwitchSources() {
        for (problem in UpdateProblem.entries) {
            val failed = UpdatePackageState.DownloadFailed(UpdateSource.MIRROR, problem)
            assertEquals(problem.name, NoticeLevel.ERROR, failed.level)
        }
    }

    @Test
    fun installationRequiresSystemConfirmationEvenAfterThePackageIsReady() {
        assertEquals(NoticeLevel.SUCCESS, InstallStatus.READY.notice(false).level)
        assertEquals(NoticeLevel.INFO, InstallStatus.OPENED.notice(false).level)
        assertEquals(NoticeLevel.WARNING, InstallStatus.PERMISSION_REQUIRED.notice(false).level)
        assertEquals(NoticeLevel.ERROR, InstallStatus.FAILED.notice(false).level)
        assertEquals(InstallNotice(NoticeLevel.ERROR, R.string.update_install_failed), InstallStatus.FAILED.notice(true))
        assertEquals(InstallNotice(NoticeLevel.INFO, R.string.update_install_wait), InstallStatus.READY.notice(true))
    }

    @Test
    fun cancellationIgnoresLateResultsAndAllowsANewDownloadAfterCleanup() = runBlocking {
        val checker = UpdateCheckController(
            this, UpdateChannel.STABLE, "v2026.11.7", findRelease = { null }, saveChannel = {},
            initialState = UpdateState.Available(release("v2026.11.8"), UpdatePackageState.Downloading(1, 2)),
        )
        fun available() = checker.snapshot.value.state as UpdateState.Available
        checker.updatePackageState(UpdatePackageState.Cancelling)
        checker.check()
        checker.selectChannel(UpdateChannel.BETA)
        checker.updatePackageState(UpdatePackageState.Downloading(2, 2))
        checker.updatePackageState(UpdatePackageState.DownloadFailed(UpdateSource.GITHUB))
        checker.updatePackageState(UpdatePackageState.Ready())
        assertEquals(UpdateChannel.STABLE, checker.snapshot.value.channel)
        assertEquals(UpdatePackageState.Cancelling, available().packageState)
        assertFalse(available().downloadCancelled)
        checker.updatePackageState(UpdatePackageState.Idle)
        checker.check(automatic = true)
        assertEquals(UpdatePackageState.Idle, available().packageState)
        assertTrue(available().downloadCancelled)
        assertFalse(available().packageState.busy)
        checker.updatePackageState(UpdatePackageState.Connecting)
        assertEquals(UpdatePackageState.Connecting, available().packageState)
        assertFalse(available().downloadCancelled)
    }

    @Test
    fun clearingACdkFailureDoesNotReportCancellation() = runBlocking {
        val failed = UpdatePackageState.DownloadFailed(UpdateSource.MIRROR, UpdateProblem.CDK_INVALID)
        val checker = UpdateCheckController(
            this, UpdateChannel.STABLE, "v2026.11.7", findRelease = { null }, saveChannel = {},
            initialState = UpdateState.Available(release("v2026.11.8"), failed),
        )
        checker.updatePackageState(UpdatePackageState.Idle)
        assertFalse((checker.snapshot.value.state as UpdateState.Available).downloadCancelled)
    }

    @Test(timeout = 5000)
    fun switchingToStableKeepsInstalledBetaWhenStableIsOlder() = runBlocking {
        val checker = UpdateCheckController(
            scope = this,
            initialChannel = UpdateChannel.BETA,
            installedVersion = "v2026.11.9-beta",
            initialDetectedVersion = "v2026.11.9-beta",
            findRelease = { release("v2026.11.8") },
            saveChannel = {},
        )
        assertNull(checker.snapshot.value.detectedVersion)
        checker.selectChannel(UpdateChannel.STABLE)

        val result = checker.snapshot.first { it.state is UpdateState.Latest }
        assertEquals(UpdateState.Latest(null), result.state)
        assertNull(result.detectedVersion)
    }

    @Test(timeout = 5000)
    fun automaticRecheckWaitsForOneHourCooldownAndDiscoversSilently() = runBlocking {
        var now = 1_000L
        var checks = 0
        val savedVersions = mutableListOf<String?>()
        val checker = UpdateCheckController(
            scope = this,
            initialChannel = UpdateChannel.STABLE,
            installedVersion = "v2026.11.7",
            findRelease = {
                checks++
                if (checks == 1) release("v2026.11.7") else release("v2026.11.8")
            },
            saveChannel = {},
            saveDetectedVersion = { savedVersions += it },
            now = { now },
        )

        checker.check(automatic = true)
        assertTrue(checker.snapshot.first { it.state is UpdateState.Latest }.state is UpdateState.Latest)
        assertEquals(1, checks)

        // 冷却期内再次触发自动检查直接忽略。
        now += AUTO_UPDATE_CHECK_COOLDOWN_MS - 1
        checker.check(automatic = true)
        yield()
        assertEquals(1, checks)

        // 达到 1 小时后静默复查：不切到 Checking，查到新版本后直接更新状态。
        val seenStates = mutableListOf<UpdateState>()
        val collector = launch { checker.snapshot.collect { seenStates += it.state } }
        yield()
        now += 1
        checker.check(automatic = true)
        val available = checker.snapshot.first { it.state is UpdateState.Available }
        collector.cancel()

        assertEquals(2, checks)
        assertEquals("v2026.11.8", available.detectedVersion)
        assertFalse(seenStates.any { it == UpdateState.Checking })
        assertEquals(listOf(null, "v2026.11.8"), savedVersions)
    }

    @Test(timeout = 5000)
    fun failedSilentRecheckKeepsExistingStateAndRespectsCooldown() = runBlocking {
        var now = 0L
        var checks = 0
        val checker = UpdateCheckController(
            scope = this,
            initialChannel = UpdateChannel.STABLE,
            installedVersion = "v2026.11.7",
            findRelease = {
                checks++
                if (checks == 1) release("v2026.11.7") else error("offline")
            },
            saveChannel = {},
            now = { now },
        )

        checker.check(automatic = true)
        assertTrue(checker.snapshot.first { it.state is UpdateState.Latest }.state is UpdateState.Latest)

        now += AUTO_UPDATE_CHECK_COOLDOWN_MS
        checker.check(automatic = true)
        yield()
        assertEquals(2, checks)
        assertTrue(checker.snapshot.value.state is UpdateState.Latest)

        // 静默复查失败后同样进入冷却期，避免离线时频繁切回前台反复请求。
        now += AUTO_UPDATE_CHECK_COOLDOWN_MS - 1
        checker.check(automatic = true)
        yield()
        assertEquals(2, checks)
    }

    @Test(timeout = 5000)
    fun failedStartupRetriesAutomaticallyAfterCooldown() = runBlocking {
        var now = 0L
        var checks = 0
        val checker = UpdateCheckController(
            scope = this,
            initialChannel = UpdateChannel.STABLE,
            installedVersion = "v2026.11.7",
            initialDetectedVersion = "v2026.11.8",
            findRelease = {
                checks++
                if (checks == 1) error("offline") else release("v2026.11.9")
            },
            saveChannel = {},
            now = { now },
        )

        checker.check(automatic = true)
        assertEquals(UpdateState.CheckFailed, checker.snapshot.first { it.state == UpdateState.CheckFailed }.state)

        now += AUTO_UPDATE_CHECK_COOLDOWN_MS - 1
        checker.check(automatic = true)
        yield()
        assertEquals(1, checks)

        now += 1
        checker.check(automatic = true)
        val recovered = checker.snapshot.first { it.state is UpdateState.Available }
        assertEquals(2, checks)
        assertEquals("v2026.11.9", recovered.detectedVersion)
    }

    @Test(timeout = 5000)
    fun silentRecheckPreservesReadyPackageForSameReleaseAndUpgradesOnNewerRelease() = runBlocking {
        var now = 0L
        var checks = 0
        val restored = mutableListOf<String?>()
        val checker = UpdateCheckController(
            scope = this,
            initialChannel = UpdateChannel.STABLE,
            installedVersion = "v2026.11.7",
            findRelease = {
                checks++
                when (checks) {
                    1 -> UpdateRelease("v2026.11.8", null, "updated notes", 100L, "abc")
                    else -> UpdateRelease("v2026.11.9", null, "hotfix", 120L, "def")
                }
            },
            saveChannel = {},
            initialState = UpdateState.Available(
                UpdateRelease("v2026.11.8", null, "old notes", 100L, "abc"),
                UpdatePackageState.Ready(InstallStatus.PERMISSION_REQUIRED),
            ),
            restorePackage = {
                restored += it?.version
                false
            },
            now = { now },
        )

        now += AUTO_UPDATE_CHECK_COOLDOWN_MS
        checker.check(automatic = true)
        val same = checker.snapshot.first {
            (it.state as? UpdateState.Available)?.release?.notes == "updated notes"
        }.state as UpdateState.Available
        assertEquals(UpdatePackageState.Ready(InstallStatus.PERMISSION_REQUIRED), same.packageState)
        assertTrue(restored.isEmpty())

        now += AUTO_UPDATE_CHECK_COOLDOWN_MS
        checker.check(automatic = true)
        val newer = checker.snapshot.first {
            (it.state as? UpdateState.Available)?.release?.version == "v2026.11.9"
        }.state as UpdateState.Available
        assertEquals(UpdatePackageState.Idle, newer.packageState)
        assertEquals(listOf("v2026.11.9"), restored)
    }

    @Test(timeout = 5000)
    fun startingDownloadCancelsInFlightSilentRecheck() = runBlocking {
        var now = 0L
        val entered = CompletableDeferred<Unit>()
        val response = CompletableDeferred<UpdateRelease?>()
        var restored = false
        val checker = UpdateCheckController(
            scope = this,
            initialChannel = UpdateChannel.STABLE,
            installedVersion = "v2026.11.7",
            findRelease = {
                entered.complete(Unit)
                response.await()
            },
            saveChannel = {},
            initialState = UpdateState.Available(release("v2026.11.8")),
            restorePackage = {
                restored = true
                false
            },
            now = { now },
        )

        now += AUTO_UPDATE_CHECK_COOLDOWN_MS
        checker.check(automatic = true)
        entered.await()

        checker.updatePackageState(UpdatePackageState.Connecting)
        response.complete(release("v2026.11.9"))
        yield()

        val state = checker.snapshot.value.state as UpdateState.Available
        assertEquals("v2026.11.8", state.release.version)
        assertEquals(UpdatePackageState.Connecting, state.packageState)
        assertFalse(restored)
    }

    @Test(timeout = 5000)
    fun manualCheckOverridesInFlightSilentRecheckAndRefreshesCooldown() = runBlocking {
        var now = 0L
        val silentEntered = CompletableDeferred<Unit>()
        val silentResponse = CompletableDeferred<UpdateRelease?>()
        var calls = 0
        val checker = UpdateCheckController(
            scope = this,
            initialChannel = UpdateChannel.STABLE,
            installedVersion = "v2026.11.7",
            findRelease = {
                calls++
                if (calls == 1) {
                    silentEntered.complete(Unit)
                    silentResponse.await()
                } else {
                    error("offline")
                }
            },
            saveChannel = {},
            initialState = UpdateState.Latest(null),
            now = { now },
        )

        now += AUTO_UPDATE_CHECK_COOLDOWN_MS
        checker.check(automatic = true)
        silentEntered.await()
        assertTrue(checker.snapshot.value.state is UpdateState.Latest)

        // 手动点击检查时立即反馈进度，并在失败时明确提示。
        checker.check()
        assertEquals(UpdateState.Checking, checker.snapshot.value.state)
        silentResponse.complete(release("v2026.11.8"))
        assertEquals(UpdateState.CheckFailed, checker.snapshot.first { it.state == UpdateState.CheckFailed }.state)
        assertEquals(2, calls)

        // 手动检查完成后也会重置冷却计时。
        now += AUTO_UPDATE_CHECK_COOLDOWN_MS - 1
        checker.check(automatic = true)
        yield()
        assertEquals(2, calls)
    }

    private fun candidate(version: String, draft: Boolean = false, prerelease: Boolean = false) =
        AndroidRelease(release(version), draft, prerelease)

    private fun release(version: String) = UpdateRelease(version, null, "", null)
}
