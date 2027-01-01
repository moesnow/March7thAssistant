package top.m7a.ui

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Job
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

internal const val AUTO_UPDATE_CHECK_COOLDOWN_MS = 60L * 60L * 1_000L

internal data class UpdateSnapshot(
    val channel: UpdateChannel,
    val state: UpdateState = UpdateState.Idle,
    val detectedVersion: String? = null,
)

/** 启动检查、切回前台冷却复查、手动检查和切换通道共用同一份状态。由界面线程调用。 */
internal class UpdateCheckController(
    private val scope: CoroutineScope,
    initialChannel: UpdateChannel,
    private val installedVersion: String,
    private val findRelease: suspend (UpdateChannel) -> UpdateRelease?,
    private val saveChannel: (UpdateChannel) -> Unit,
    initialDetectedVersion: String? = null,
    private val saveDetectedVersion: (String?) -> Unit = {},
    initialState: UpdateState = UpdateState.Idle,
    private val restorePackage: suspend (UpdateRelease?) -> Boolean = { false },
    private val now: () -> Long = { System.nanoTime() / 1_000_000L },
    private val autoCheckCooldownMs: Long = AUTO_UPDATE_CHECK_COOLDOWN_MS,
) : UpdateChecker {
    private val installed = requireNotNull(UpdateVersion.parse(installedVersion))
    private val initialVersion = initialDetectedVersion?.takeIf { tag ->
        UpdateVersion.parse(tag)?.let { it > installed && (initialChannel.includesPrerelease || !it.isPrerelease) } == true
    }
    private val data = MutableStateFlow(
        UpdateSnapshot(initialChannel, initialState, (initialState as? UpdateState.Available)?.release?.version ?: initialVersion),
    )
    override val snapshot: StateFlow<UpdateSnapshot> = data.asStateFlow()
    private var request: Job? = null
    private var lastCheckedAt: Long? = if (initialState == UpdateState.Idle) null else now()

    override fun check(automatic: Boolean) {
        val current = data.value
        if (current.state == UpdateState.Checking) return
        if ((current.state as? UpdateState.Available)?.packageState.busy) return
        if (automatic) {
            if (request?.isActive == true || inCooldown()) return
        } else if (request?.isActive == true) {
            // 手动检查覆盖正在后台进行的静默复查，立即向用户反馈进度。
            request?.cancel()
            request = null
        }
        val channel = current.channel
        val silent = automatic && current.state != UpdateState.Idle && current.state != UpdateState.CheckFailed
        if (!silent) data.update { it.copy(state = UpdateState.Checking) }
        request = scope.launch {
            val found = try {
                CheckOutcome.Found(findRelease(channel))
            } catch (error: CancellationException) {
                throw error
            } catch (_: Exception) {
                CheckOutcome.Failed
            }
            ensureActive()
            lastCheckedAt = now()
            val release = when (found) {
                is CheckOutcome.Found -> found.release
                CheckOutcome.Failed -> {
                    if (!silent) {
                        data.value = UpdateSnapshot(channel, UpdateState.CheckFailed, data.value.detectedVersion)
                    }
                    return@launch
                }
            }
            val beforeRestore = data.value
            if (silent) {
                if (beforeRestore.channel != channel) return@launch
                val existing = beforeRestore.state as? UpdateState.Available
                if (existing?.packageState.busy == true) return@launch
                if (existing != null && release != null && samePackage(existing.release, release)) {
                    data.value = beforeRestore.copy(state = existing.copy(release = release), detectedVersion = release.version)
                    return@launch
                }
            }
            val result = try {
                resultFor(release)
            } catch (error: CancellationException) {
                throw error
            } catch (_: Exception) {
                if (silent) return@launch
                UpdateState.CheckFailed
            }
            ensureActive()
            val latest = data.value
            if (latest.channel != channel) return@launch
            if (silent && (latest.state as? UpdateState.Available)?.packageState.busy == true) return@launch
            val detectedVersion = when (result) {
                is UpdateState.Available -> result.release.version
                UpdateState.CheckFailed -> latest.detectedVersion
                else -> null
            }
            if (result != UpdateState.CheckFailed) saveDetectedVersion(detectedVersion)
            data.value = UpdateSnapshot(channel, result, detectedVersion)
        }
    }

    override fun selectChannel(channel: UpdateChannel) {
        if (channel == data.value.channel) return
        if ((data.value.state as? UpdateState.Available)?.packageState.busy) return
        request?.cancel()
        request = null
        lastCheckedAt = null
        saveChannel(channel)
        data.value = UpdateSnapshot(channel)
        check()
    }

    fun updatePackageState(state: UpdatePackageState) {
        if (state.busy) {
            request?.cancel()
            request = null
        }
        data.update { current ->
            val available = current.state as? UpdateState.Available ?: return@update current
            val cancelling = available.packageState == UpdatePackageState.Cancelling
            if (cancelling && state != UpdatePackageState.Idle) return@update current
            current.copy(state = available.copy(packageState = state, downloadCancelled = cancelling))
        }
    }

    private fun inCooldown(): Boolean {
        val last = lastCheckedAt ?: return false
        val elapsed = now() - last
        return elapsed in 0L until autoCheckCooldownMs
    }

    private suspend fun resultFor(release: UpdateRelease?): UpdateState {
        val target = release?.let { requireNotNull(UpdateVersion.parse(it.version)) }
        if (release != null && target != null && target > installed) {
            val cached = if (restorePackage(release)) UpdatePackageState.Ready() else UpdatePackageState.Idle
            return UpdateState.Available(release, cached)
        }
        restorePackage(null)
        return if (release == null) UpdateState.NoAndroidRelease else UpdateState.Latest(release.takeIf { target == installed })
    }

    private fun samePackage(current: UpdateRelease, incoming: UpdateRelease): Boolean =
        current.version == incoming.version &&
            current.sha256 == incoming.sha256 &&
            current.sizeBytes == incoming.sizeBytes &&
            current.assetName == incoming.assetName

    private sealed interface CheckOutcome {
        data class Found(val release: UpdateRelease?) : CheckOutcome
        data object Failed : CheckOutcome
    }
}
