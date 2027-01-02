package top.m7a

import android.content.Context
import java.util.UUID

/** 手机版多账号。loginHint 是游戏登录记录里显示的脱敏账号，用于切号时比对。 */
internal data class MobileAccount(
    val id: String,
    val name: String,
    val loginHint: String,
    val enabled: Boolean = true,
    val independentConfig: Boolean = false,
    val uid: String = "",
    /** 所属客户端：官服、B 服、云游戏 App、国际服分开管理，不混在一个轮转列表里。 */
    val client: GameClient = GameClient.CN,
    /** 云游戏账号单独设置的「使用付费时长」「最长排队时间」；null 表示沿用共享/独立配置里的值。 */
    val cloudPaidTime: Boolean? = null,
    val cloudQueueMinutes: Int? = null,
)

/** 轮转中某个账号的结果，直接转成首页的步骤结果展示。 */
data class RotationResult(
    val id: String,
    val name: String,
    val result: String,
    val client: GameClient = GameClient.CN,
)

/** 界面展示的轮转进度。planned 是完整轮转名单（含还没执行到的账号），运行状态页据此列出每个账号。 */
data class RotationState(
    val current: Int,
    val total: Int,
    val name: String,
    val results: List<RotationResult> = emptyList(),
    val planned: List<RotationResult> = emptyList(),
)

/** 每个服前 4 个账号可直接添加，不设冷却。 */
internal const val FREE_ACCOUNTS_PER_CLIENT = 4

/** 第 5 个起，每次成功添加后需间隔一个月（按 30 天计）才能在该服再添加一个。 */
internal const val ADD_COOLDOWN_MS = 30L * 24 * 60 * 60 * 1000

/**
 * 计算该服还能不能添加账号：前 4 个不冷却；第 5 个起距上次添加满 30 天后才可再添加。
 * totalAdded 累计的是该服历史成功添加次数，删除账号不会清零，避免删号绕过限制。
 * 返回还需等待的毫秒数，0 表示现在可以添加。
 */
internal fun addCooldownRemainingMs(totalAdded: Long, lastAddedAt: Long, now: Long): Long {
    if (totalAdded < FREE_ACCOUNTS_PER_CLIENT) return 0L
    if (lastAddedAt <= 0L) return 0L
    return (lastAddedAt + ADD_COOLDOWN_MS - now).coerceAtLeast(0L)
}

/** 只剩几十毫秒时也按 1 天提示。 */
internal fun cooldownDays(ms: Long): Int = ((ms + 86_399_999L) / 86_400_000L).toInt().coerceAtLeast(1)

/** 手机上装的 4 个本地客户端依次执行：官服 → B 服 → 云游戏 App → 国际服。 */
internal val ACCOUNT_ROTATION_ORDER = listOf(GameClient.CN, GameClient.BILIBILI, GameClient.CLOUD, GameClient.GLOBAL)

/** 只处理手机上安装的本地客户端（ADB 触屏）；网页云游戏不支持多账号。 */
internal fun supportsAccountSwitch(client: GameClient, runMode: RunMode): Boolean =
    runMode == RunMode.ADB

/** 切号方式：默认重启切号（与电脑版一致），官服/B 服/国际服可选不杀进程的游戏内切换；区服只有 1 个账号时可选直接进游戏。 */
internal enum class SwitchMode(val wire: String) {
    RESTART("restart"),
    IN_GAME("in_game"),
    DIRECT("direct"),
}

/** 只有云游戏 App 不适用游戏内切换，固定使用重启切号；官服、B 服、国际服均可选择。 */
internal fun supportsInGameSwitch(client: GameClient): Boolean =
    client != GameClient.CLOUD

/** 该区服只有 1 个账号时，「直接进入游戏」才可用；有 2 个及以上账号时自动隐藏并失效。 */
internal fun directLaunchAvailable(items: List<MobileAccount>, client: GameClient): Boolean =
    items.count { it.client == client } == 1

/**
 * 云游戏账号的「使用付费时长」「最长排队时间」按账号单独覆盖，不依赖「使用独立任务配置」开关；
 * 未单独设置（null）时沿用共享配置或该账号独立配置里的值。其他客户端保持原配置不变。
 */
internal fun accountScopedConfig(account: MobileAccount, config: TaskConfig): TaskConfig =
    if (account.client != GameClient.CLOUD) config
    else config.copy(
        cloudPaidTime = account.cloudPaidTime ?: config.cloudPaidTime,
        cloudQueueMinutes = account.cloudQueueMinutes ?: config.cloudQueueMinutes,
    )

/** 轮转整轮结果：主动停止优先，全部成功才算成功，否则按失败收尾。 */
internal fun rotationSummary(results: List<RotationResult>, stopped: Boolean): String = when {
    stopped || results.any { it.result == "stopped" } -> "stopped"
    results.all { it.result == "success" } -> "success"
    else -> "task_failed"
}

/** 「本轮结果」按多账号页已勾选账号的完整顺序列出，未执行到的账号也保留占位。 */
internal fun rotationDisplayResults(
    entries: List<MobileAccount>,
    results: List<RotationResult>,
): List<RotationResult> {
    val byId = results.associateBy { it.id }
    return entries.map { account ->
        byId[account.id] ?: RotationResult(account.id, account.name, "not_run", account.client)
    }
}

/** 把多账号结果显示成步骤行：每行带上所属区服，同名账号也能分清是哪个客户端。 */
internal fun rotationResultSteps(visible: List<RotationResult>): List<StepResult> = visible.map { row ->
    StepResult(
        step = null,
        name = row.name,
        status = when (row.result) {
            "success" -> StepStatus.DONE
            "stopped" -> StepStatus.STOPPED
            "not_run" -> StepStatus.PENDING
            else -> StepStatus.FAILED
        },
        detail = row.result.takeUnless { it == "success" || it == "not_run" },
        client = row.client,
    )
}

/** 切号阶段的失败不是「任务执行出错」，不触发杀后台重做任务。 */
internal val ACCOUNT_SWITCH_ERRORS = setOf(
    "account_verification", "account_not_found", "account_no_login",
    "account_record_missing", "account_no_login_record", "account_record_ambiguous", "account_login_expired",
    "account_mismatch", "account_server_mismatch", "account_timeout",
    "account_unsupported",
    "account_switch_failed", "account_switch_timeout",
)

/** 切号画面长时间无法识别：与账号数据无关，杀后台重启切号重试一次可能恢复，不算切号本身的失败。 */
internal val PAGE_UNKNOWN_SWITCH_ERRORS = setOf("account_page_unknown")

/** 勾选「游戏内切换账号」且切号画面长时间无法识别时，降级为杀后台重启切号重试一次。 */
internal fun shouldRetryAccountPageError(
    result: String,
    switchMode: SwitchMode,
    stopped: Boolean,
    alreadyRetried: Boolean,
): Boolean =
    result in PAGE_UNKNOWN_SWITCH_ERRORS && !stopped && switchMode == SwitchMode.IN_GAME && !alreadyRetried

/** 勾选「游戏内切换账号」且任务执行阶段出错时，才降级为杀后台重启切号重试一次（每个账号最多一次）。 */
internal fun shouldDowngradeToRestart(
    result: String,
    switchMode: SwitchMode,
    stopped: Boolean,
    alreadyRetried: Boolean,
    failedDuringAccountSwitch: Boolean = false,
): Boolean =
    result != "success" && result != "stopped" && !stopped && result !in ACCOUNT_SWITCH_ERRORS &&
        !failedDuringAccountSwitch && switchMode == SwitchMode.IN_GAME && !alreadyRetried

/** 账号列表与按账号隔离的任务配置。 */
internal class AccountStore(context: Context) {
    private val prefs = context.getSharedPreferences("mobile-accounts", Context.MODE_PRIVATE)

    fun load(): List<MobileAccount> {
        val text = prefs.getString(KEY_ACCOUNTS, null) ?: return emptyList()
        val decoded = runCatching { Json.decode(text) }.getOrNull() as? List<*> ?: return emptyList()
        return decoded.mapNotNull { item ->
            val row = item as? Map<*, *> ?: return@mapNotNull null
            val id = row["id"] as? String ?: return@mapNotNull null
            val name = row["name"] as? String ?: return@mapNotNull null
            val loginHint = row["loginHint"] as? String ?: return@mapNotNull null
            MobileAccount(
                id = id,
                name = name,
                loginHint = loginHint,
                enabled = row["enabled"] as? Boolean ?: true,
                independentConfig = row["independentConfig"] as? Boolean ?: false,
                uid = row["uid"] as? String ?: "",
                client = (row["clientId"] as? String)?.let { id -> GameClient.entries.firstOrNull { it.id == id } }
                    ?: GameClient.CN,
                cloudPaidTime = row["cloudPaidTime"] as? Boolean,
                cloudQueueMinutes = (row["cloudQueueMinutes"] as? Number)?.toInt(),
            )
        }.filter { it.id.isNotBlank() && it.name.isNotBlank() && it.loginHint.isNotBlank() }
            .distinctBy { it.id }
    }

    fun save(accounts: List<MobileAccount>): Boolean {
        val editor = prefs.edit().putString(
            KEY_ACCOUNTS,
            Json.encode(accounts.map {
                mapOf(
                    "id" to it.id,
                    "name" to it.name,
                    "loginHint" to it.loginHint,
                    "enabled" to it.enabled,
                    "independentConfig" to it.independentConfig,
                    "uid" to it.uid,
                    "clientId" to it.client.id,
                    "cloudPaidTime" to it.cloudPaidTime,
                    "cloudQueueMinutes" to it.cloudQueueMinutes,
                )
            }),
        )
        // 区服账号变成 2 个及以上时，自动关闭「直接进入游戏」，避免下一次运行跳过切号。
        GameClient.entries.forEach { client ->
            if (accounts.count { it.client == client } != 1) editor.remove(directLaunchKey(client))
        }
        return editor.commit()
    }

    /** 多账号总开关：开启后才按已填账号跨服依次执行，关闭时按首页单账号运行。 */
    fun multiAccountEnabled(): Boolean = prefs.getBoolean(KEY_MULTI_ACCOUNT, true)

    fun setMultiAccountEnabled(enabled: Boolean): Boolean =
        prefs.edit().putBoolean(KEY_MULTI_ACCOUNT, enabled).commit()

    fun directLaunch(client: GameClient, items: List<MobileAccount> = load()): Boolean =
        prefs.getBoolean(directLaunchKey(client), false) && directLaunchAvailable(items, client)

    fun setDirectLaunch(client: GameClient, enabled: Boolean, items: List<MobileAccount> = load()): Boolean =
        if (enabled && !directLaunchAvailable(items, client)) false
        else prefs.edit().putBoolean(directLaunchKey(client), enabled).commit()

    fun switchMode(client: GameClient, items: List<MobileAccount> = load()): SwitchMode =
        if (directLaunch(client, items)) SwitchMode.DIRECT
        else if (!supportsInGameSwitch(client)) SwitchMode.RESTART
        else when (prefs.getString(switchModeKey(client), SwitchMode.RESTART.wire)) {
            SwitchMode.IN_GAME.wire -> SwitchMode.IN_GAME
            else -> SwitchMode.RESTART
        }

    fun setSwitchMode(client: GameClient, mode: SwitchMode): Boolean =
        if (!supportsInGameSwitch(client)) false
        else prefs.edit().putString(switchModeKey(client), mode.wire).commit()

    fun hasConfigFor(id: String): Boolean = prefs.contains(configKey(id))

    fun configFor(account: MobileAccount, shared: TaskConfig): TaskConfig {
        val config = if (!account.independentConfig) shared
        else prefs.getString(configKey(account.id), null)?.let(::decodeTaskConfig) ?: shared
        return accountScopedConfig(account, config)
    }

    fun saveConfigFor(account: MobileAccount, config: TaskConfig): Boolean =
        // 用户重新保存该账号的独立配置时清掉旧进度，让新设置生效；其他账号不受影响。
        prefs.edit()
            .putString(configKey(account.id), config.encode())
            .remove(progressKey(account.id))
            .commit()

    fun removeConfigFor(id: String): Boolean =
        prefs.edit().remove(configKey(id)).remove(progressKey(id)).commit()

    /** 多账号轮转时每个账号单独保存体力计划与兑换码进度，避免串到共享配置或其他账号。 */
    fun progressFor(id: String): TaskConfig? =
        prefs.getString(progressKey(id), null)?.let(::decodeTaskConfig)

    /** 用户手动修改共享计划或兑换码后，清掉各账号的旧进度，让新设置生效。 */
    fun clearAllProgress() {
        val editor = prefs.edit()
        load().forEach { editor.remove(progressKey(it.id)) }
        editor.apply()
    }

    /** 该服累计成功添加过的账号数；升级前没有记录时按当前已有数量作为初始值。 */
    fun addedCount(client: GameClient, current: Int): Long =
        prefs.getLong(addCountKey(client), current.toLong())

    fun lastAddedAt(client: GameClient): Long = prefs.getLong(lastAddKey(client), 0L)

    /** 该服当前距离下次允许添加还需等待的毫秒数，0 表示可以直接添加。 */
    fun addCooldownRemaining(client: GameClient, now: Long = System.currentTimeMillis()): Long =
        addCooldownRemainingMs(
            addedCount(client, load().count { it.client == client }),
            lastAddedAt(client),
            now,
        )

    /** 添加账号成功后累计该服添加次数并记录时间，用于第 5 个起的 30 天间隔限制。 */
    fun recordAdd(client: GameClient, current: Int, now: Long = System.currentTimeMillis()): Boolean =
        prefs.edit()
            .putLong(addCountKey(client), addedCount(client, current) + 1)
            .putLong(lastAddKey(client), now)
            .commit()

    companion object {
        private const val KEY_ACCOUNTS = "accounts"
        private const val KEY_MULTI_ACCOUNT = "multi-account-enabled"
        private fun switchModeKey(client: GameClient) = "switch-mode:${client.id}"
        private fun directLaunchKey(client: GameClient) = "direct-launch:${client.id}"
        private fun configKey(id: String) = "account-config:$id"
        internal fun progressKey(id: String) = "account-progress:$id"
        private fun addCountKey(client: GameClient) = "add-count:${client.id}"
        private fun lastAddKey(client: GameClient) = "last-add:${client.id}"

        fun newId(): String = "a-" + UUID.randomUUID().toString().take(12)

        /** 参与轮流的账号，按列表顺序；与电脑版一样，当前是否已登录由切号流程核对。 */
        fun rotationOrder(accounts: List<MobileAccount>, client: GameClient? = null): List<MobileAccount> =
            accounts.filter { (client == null || it.client == client) && it.enabled && it.loginHint.isNotBlank() }

        /**
         * 按「官服 → B 服 → 云游戏 App → 国际服」汇总用户已填账号；未安装或未填账号的客户端自动跳过。
         * priority 是当前首页选中的客户端：该服作为一个整体插队，本服下所有已启用账号先连续做完，
         * 再按固定顺序继续其余服的账号。
         */
        fun rotationEntries(
            accounts: List<MobileAccount>,
            installed: Set<GameClient>,
            priority: GameClient? = null,
        ): List<MobileAccount> {
            val first = priority?.takeIf { it in ACCOUNT_ROTATION_ORDER && it in installed }
            val order = first?.let { listOf(it) + (ACCOUNT_ROTATION_ORDER - it) } ?: ACCOUNT_ROTATION_ORDER
            return order.flatMap { client ->
                if (client in installed) rotationOrder(accounts, client) else emptyList()
            }
        }

        /** 校验账号输入，返回错误说明的资源 id，合法时返回 null。 */
        fun validate(name: String, loginHint: String, uid: String): Int? = when {
            name.isBlank() || name.length > 32 -> R.string.accounts_name_invalid
            !validHint(loginHint) -> R.string.accounts_hint_invalid
            uid.isNotBlank() && !uid.matches(Regex("[0-9]{1,20}")) -> R.string.accounts_uid_invalid
            else -> null
        }

        /** 与电脑版 login_records.mask_hint 一致：星号脱敏账号头尾都有内容，或完整手机号/邮箱/米游社昵称。 */
        private fun validHint(raw: String): Boolean {
            val text = raw.trim().lowercase().filterNot { it.isWhitespace() }
            if (text.isEmpty() || text.length > 64) return false
            val hasLetter = text.any { it.isLetter() }
            if ("*" in text) {
                val parts = text.split(Regex("\\*+")).filter { it.isNotEmpty() }
                val visible = parts.sumOf { it.length }
                return !text.startsWith("*") && !text.endsWith("*") &&
                    parts.size >= 2 && (visible >= 3 || (visible >= 2 && hasLetter))
            }
            if (Regex("1[0-9]{10}").matches(text) || Regex("[^@\\s]+@[^@\\s]+\\.[^@\\s]+").matches(text)) {
                return true
            }
            // 米游社登录的账号可能是中文昵称，照登录记录原样填写。
            return text.length >= 2 && hasLetter
        }
    }
}
