package top.m7a

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class AccountsTest {
    @Test
    fun validateAcceptsMaskedPhoneFullPhoneAndEmail() {
        assertNull(AccountStore.validate("小号", "138******66", ""))
        assertNull(AccountStore.validate("大号", "13800138000", "100000789"))
        assertNull(AccountStore.validate("国际服", "abc***@example.com", ""))
        assertNull(AccountStore.validate("米游社", "小号A", ""))
        assertNull(AccountStore.validate("米游社", "小**号", ""))
    }

    @Test
    fun validateRejectsBlankOrMalformedInput() {
        assertEquals(R.string.accounts_name_invalid, AccountStore.validate("", "138******66", ""))
        assertEquals(R.string.accounts_name_invalid, AccountStore.validate("a".repeat(33), "138******66", ""))
        assertEquals(R.string.accounts_hint_invalid, AccountStore.validate("小号", "", ""))
        assertEquals(R.string.accounts_hint_invalid, AccountStore.validate("小号", "138**", ""))
        assertEquals(R.string.accounts_hint_invalid, AccountStore.validate("小号", "155", ""))
        assertEquals(R.string.accounts_hint_invalid, AccountStore.validate("小号", "1*5", ""))
        assertEquals(R.string.accounts_uid_invalid, AccountStore.validate("小号", "138******66", "12a"))
    }

    @Test
    fun accountSwitchIsSupportedForAllLocalAppsInAdbMode() {
        assertEquals(true, supportsAccountSwitch(GameClient.CN, RunMode.ADB))
        assertEquals(true, supportsAccountSwitch(GameClient.GLOBAL, RunMode.ADB))
        assertEquals(true, supportsAccountSwitch(GameClient.BILIBILI, RunMode.ADB))
        assertEquals(true, supportsAccountSwitch(GameClient.CLOUD, RunMode.ADB))
        assertEquals(false, supportsAccountSwitch(GameClient.CN, RunMode.WEBVIEW_CLOUD))
        assertEquals(false, supportsAccountSwitch(GameClient.CLOUD, RunMode.WEBVIEW_CLOUD))
    }

    @Test
    fun inGameSwitchIsAvailableForAllLocalAccounts() {
        assertEquals(true, supportsInGameSwitch(GameClient.CN))
        assertEquals(true, supportsInGameSwitch(GameClient.BILIBILI))
        assertEquals(true, supportsInGameSwitch(GameClient.GLOBAL))
        assertEquals(false, supportsInGameSwitch(GameClient.CLOUD))
        assertEquals("restart", SwitchMode.RESTART.wire)
        assertEquals("in_game", SwitchMode.IN_GAME.wire)
        assertEquals("direct", SwitchMode.DIRECT.wire)
    }

    @Test
    fun directLaunchOnlyAvailableWhenClientHasExactlyOneAccount() {
        val accounts = listOf(
            MobileAccount("a", "A", "138******11", client = GameClient.CN),
            MobileAccount("b", "B", "138******22", client = GameClient.CN, enabled = false),
            MobileAccount("c", "C", "小号A", client = GameClient.BILIBILI),
            MobileAccount("d", "D", "138******44", client = GameClient.CN),
        )
        // 按该区服账号总数判断：官服 3 个、国际服 0 个 -> 不可选，B 服 1 个 -> 可选。
        assertEquals(false, directLaunchAvailable(accounts, GameClient.CN))
        assertEquals(true, directLaunchAvailable(accounts, GameClient.BILIBILI))
        assertEquals(false, directLaunchAvailable(accounts, GameClient.GLOBAL))
        // 2 个账号但只有 1 个参与轮流时，仍然不显示「直接进入游戏」。
        assertEquals(false, directLaunchAvailable(accounts.filter { it.id != "d" }, GameClient.CN))
        assertEquals(true, directLaunchAvailable(accounts.filter { it.id !in listOf("b", "d") }, GameClient.CN))
    }

    @Test
    fun rotationOrderSkipsDisabledAndIncompleteAccounts() {
        val accounts = listOf(
            MobileAccount("a", "A", "138******11"),
            MobileAccount("b", "B", "138******22", enabled = false),
            MobileAccount("c", "C", ""),
            MobileAccount("d", "D", "138******44"),
        )
        assertEquals(listOf("a", "d"), AccountStore.rotationOrder(accounts).map { it.id })
    }

    @Test
    fun rotationOrderKeepsClientsSeparate() {
        val accounts = listOf(
            MobileAccount("a", "A", "138******11", client = GameClient.CN),
            MobileAccount("b", "B", "小号A", client = GameClient.BILIBILI),
            MobileAccount("c", "C", "abc***@example.com", client = GameClient.GLOBAL),
            MobileAccount("d", "D", "138******44", client = GameClient.CN),
        )
        assertEquals(listOf("a", "d"), AccountStore.rotationOrder(accounts, GameClient.CN).map { it.id })
        assertEquals(listOf("b"), AccountStore.rotationOrder(accounts, GameClient.BILIBILI).map { it.id })
        assertEquals(listOf("c"), AccountStore.rotationOrder(accounts, GameClient.GLOBAL).map { it.id })
        assertEquals(listOf("a", "b", "c", "d"), AccountStore.rotationOrder(accounts).map { it.id })
    }

    @Test
    fun rotationEntriesRunCnThenBiliThenCloudThenGlobalInFixedOrder() {
        val accounts = listOf(
            MobileAccount("g1", "G1", "abc***@example.com", client = GameClient.GLOBAL),
            MobileAccount("c1", "C1", "138******11", client = GameClient.CN),
            MobileAccount("b1", "B1", "小号A", client = GameClient.BILIBILI),
            MobileAccount("c2", "C2", "138******22", client = GameClient.CN),
            MobileAccount("g2", "G2", "def***@example.com", client = GameClient.GLOBAL),
            MobileAccount("b2", "B2", "小号B", client = GameClient.BILIBILI),
            MobileAccount("cloud", "云", "138******33", client = GameClient.CLOUD),
        )
        val all = setOf(GameClient.CN, GameClient.BILIBILI, GameClient.CLOUD, GameClient.GLOBAL)
        assertEquals(listOf(GameClient.CN, GameClient.BILIBILI, GameClient.CLOUD, GameClient.GLOBAL), ACCOUNT_ROTATION_ORDER)
        assertEquals(
            listOf("c1", "c2", "b1", "b2", "cloud", "g1", "g2"),
            AccountStore.rotationEntries(accounts, all).map { it.id },
        )
        // 当前首页选中的服整服插队：本服全部账号连续先做完，再按固定顺序继续其余服。
        assertEquals(
            listOf("b1", "b2", "c1", "c2", "cloud", "g1", "g2"),
            AccountStore.rotationEntries(accounts, all, GameClient.BILIBILI).map { it.id },
        )
        assertEquals(
            listOf("cloud", "c1", "c2", "b1", "b2", "g1", "g2"),
            AccountStore.rotationEntries(accounts, all, GameClient.CLOUD).map { it.id },
        )
        assertEquals(
            listOf("g1", "g2", "c1", "c2", "b1", "b2", "cloud"),
            AccountStore.rotationEntries(accounts, all, GameClient.GLOBAL).map { it.id },
        )
        // 当前服未安装时不插队，其余仍按固定顺序。
        assertEquals(
            listOf("c1", "c2", "g1", "g2"),
            AccountStore.rotationEntries(accounts, setOf(GameClient.CN, GameClient.GLOBAL), GameClient.BILIBILI).map { it.id },
        )
        // 没填账号的服自动跳过，顺序仍保持。
        assertEquals(
            listOf("b1", "b2", "cloud", "g1", "g2"),
            AccountStore.rotationEntries(accounts.filter { it.client != GameClient.CN }, all).map { it.id },
        )
        // 未安装的客户端组自动跳过。
        assertEquals(
            listOf("c1", "c2", "g1", "g2"),
            AccountStore.rotationEntries(accounts, setOf(GameClient.CN, GameClient.GLOBAL)).map { it.id },
        )
    }

    @Test
    fun firstFourAccountsHaveNoAddCooldownAndFifthWaitsOneMonth() {
        val day = 86_400_000L
        val now = 1_000_000_000_000L
        // 前 4 个账号直接添加，不受上次添加时间限制。
        assertEquals(0L, addCooldownRemainingMs(0, now, now))
        assertEquals(0L, addCooldownRemainingMs(3, now, now))
        // 第 5 个起，距上次添加满 30 天才能再添加。
        assertEquals(30 * day, addCooldownRemainingMs(4, now, now))
        assertEquals(29 * day, addCooldownRemainingMs(4, now, now + day))
        assertEquals(1L, addCooldownRemainingMs(4, now, now + 30 * day - 1))
        assertEquals(0L, addCooldownRemainingMs(4, now, now + 30 * day))
        // 第 6 个及以后同样每次间隔 30 天。
        assertEquals(15 * day, addCooldownRemainingMs(5, now, now + 15 * day))
        // 升级前没有记录过添加时间时允许先添加一次，由添加后重新开始计时。
        assertEquals(0L, addCooldownRemainingMs(6, 0L, now))
        // 剩余时间不足一天也按 1 天提示。
        assertEquals(1, cooldownDays(1L))
        assertEquals(1, cooldownDays(day))
        assertEquals(2, cooldownDays(day + 1))
    }

    @Test
    fun cloudAccountOverridesPaidTimeAndQueueMinutesIndependently() {
        val shared = TaskConfig(cloudPaidTime = false, cloudQueueMinutes = 45)
        val cloudA = MobileAccount(
            "c1", "云A", "138******11", client = GameClient.CLOUD,
            cloudPaidTime = true, cloudQueueMinutes = TaskConfig.UNLIMITED_QUEUE_MINUTES,
        )
        val cloudB = MobileAccount(
            "c2", "云B", "138******22", client = GameClient.CLOUD,
            cloudPaidTime = false, cloudQueueMinutes = 10,
        )
        val cloudFollow = MobileAccount("c3", "云C", "138******33", client = GameClient.CLOUD)
        val cn = MobileAccount(
            "cn", "官服", "138******44", client = GameClient.CN,
            cloudPaidTime = true, cloudQueueMinutes = 10,
        )
        assertEquals(true, accountScopedConfig(cloudA, shared).cloudPaidTime)
        assertEquals(TaskConfig.UNLIMITED_QUEUE_MINUTES, accountScopedConfig(cloudA, shared).cloudQueueMinutes)
        assertEquals(false, accountScopedConfig(cloudB, shared).cloudPaidTime)
        assertEquals(10, accountScopedConfig(cloudB, shared).cloudQueueMinutes)
        assertEquals(false, accountScopedConfig(cloudFollow, shared).cloudPaidTime)
        assertEquals(45, accountScopedConfig(cloudFollow, shared).cloudQueueMinutes)
        assertEquals(shared, accountScopedConfig(cn, shared))
    }

    @Test
    fun rotationSummaryDistinguishesStoppedSuccessAndPartialFailure() {
        val ok = RotationResult("a", "A", "success")
        val failed = RotationResult("b", "B", "account_switch_failed")
        assertEquals("success", rotationSummary(listOf(ok), stopped = false))
        assertEquals("task_failed", rotationSummary(listOf(ok, failed), stopped = false))
        assertEquals("stopped", rotationSummary(listOf(ok, failed), stopped = true))
        assertEquals("stopped", rotationSummary(listOf(RotationResult("a", "A", "stopped")), stopped = false))
    }

    @Test
    fun rotationDisplayResultsListEveryEnabledAccountInOrder() {
        val entries = listOf(
            MobileAccount("cn1", "浅帅", "199******12", client = GameClient.CN),
            MobileAccount("b1", "小B", "b***", client = GameClient.BILIBILI),
            MobileAccount("cn2", "小天", "帅毕小天", client = GameClient.CN),
        )
        val rows = listOf(
            RotationResult("cn1", "浅帅", "success", GameClient.CN),
            RotationResult("cn2", "小天", "stopped", GameClient.CN),
        )
        val display = rotationDisplayResults(entries, rows)
        assertEquals(listOf("cn1", "b1", "cn2"), display.map { it.id })
        assertEquals(listOf("success", "not_run", "stopped"), display.map { it.result })
    }

    @Test
    fun inGameTaskFailureDowngradesToRestartOnceOnly() {
        val inGame = SwitchMode.IN_GAME
        val restart = SwitchMode.RESTART
        assertEquals(true, shouldDowngradeToRestart("task_failed", inGame, stopped = false, alreadyRetried = false))
        assertEquals(false, shouldDowngradeToRestart("task_failed", inGame, stopped = false, alreadyRetried = true))
        assertEquals(false, shouldDowngradeToRestart("success", inGame, stopped = false, alreadyRetried = false))
        assertEquals(false, shouldDowngradeToRestart("stopped", inGame, stopped = false, alreadyRetried = false))
        assertEquals(false, shouldDowngradeToRestart("task_failed", inGame, stopped = true, alreadyRetried = false))
        assertEquals(false, shouldDowngradeToRestart("task_failed", restart, stopped = false, alreadyRetried = false))
    }

    @Test
    fun rotationResultStepsKeepTheClientOfEachAccount() {
        val visible = listOf(
            RotationResult("a", "小天", "success", GameClient.CN),
            RotationResult("b", "浅帅", "stopped", GameClient.CLOUD),
            RotationResult("c", "浅帅", "not_run", GameClient.BILIBILI),
        )

        val steps = rotationResultSteps(visible)

        assertEquals(listOf("小天", "浅帅", "浅帅"), steps.map { it.name })
        assertEquals(listOf(GameClient.CN, GameClient.CLOUD, GameClient.BILIBILI), steps.map { it.client })
        assertEquals(listOf(StepStatus.DONE, StepStatus.STOPPED, StepStatus.PENDING), steps.map { it.status })
        assertEquals(listOf(null, "stopped", null), steps.map { it.detail })
    }

    @Test
    fun accountSwitchFailureDoesNotRedoTheTask() {
        val inGame = SwitchMode.IN_GAME
        for (error in ACCOUNT_SWITCH_ERRORS) {
            assertEquals(false, shouldDowngradeToRestart(error, inGame, stopped = false, alreadyRetried = false))
        }
        // 切号阶段无论返回什么错误码，都不得降级到杀后台重做任务。
        for (error in listOf("task_failed", "runtime_error", "unknown_static")) {
            assertEquals(
                false,
                shouldDowngradeToRestart(
                    error, inGame, stopped = false, alreadyRetried = false,
                    failedDuringAccountSwitch = true,
                ),
            )
        }
    }

    @Test
    fun accountPageUnknownDowngradesToRestartOnceOnly() {
        val inGame = SwitchMode.IN_GAME
        val restart = SwitchMode.RESTART
        // 切号画面长时间无法识别：允许杀后台重启切号重试一次。
        assertEquals(true, shouldRetryAccountPageError("account_page_unknown", inGame, stopped = false, alreadyRetried = false))
        assertEquals(false, shouldRetryAccountPageError("account_page_unknown", inGame, stopped = false, alreadyRetried = true))
        assertEquals(false, shouldRetryAccountPageError("account_page_unknown", inGame, stopped = true, alreadyRetried = false))
        assertEquals(false, shouldRetryAccountPageError("account_page_unknown", restart, stopped = false, alreadyRetried = false))
        // 其他错误码不在页面异常白名单里，切号阶段失败仍不降级。
        for (error in ACCOUNT_SWITCH_ERRORS + "task_failed") {
            assertEquals(false, shouldRetryAccountPageError(error, inGame, stopped = false, alreadyRetried = false))
        }
        assertEquals(false, ACCOUNT_SWITCH_ERRORS.contains("account_page_unknown"))
    }

    @Test
    fun accountProgressIsIsolatedFromSharedConfigAndOtherAccounts() {
        val shared = TaskConfig(
            gameClient = GameClient.BILIBILI,
            dailyEnable = true,
            powerPlan = listOf(PlanItem(InstanceType.CAVERN, "霜风之径", 6)),
            redemptionCodes = listOf("CODE1"),
            usedCodes = emptyList(),
        )
        // 账号 A 跑完后保存的进度：只应回填体力计划与兑换码，不改区服和任务开关。
        val progressA = shared.copy(
            gameClient = GameClient.CN,
            dailyEnable = false,
            powerPlan = emptyList(),
            redemptionCodes = emptyList(),
            usedCodes = listOf("CODE1"),
        )
        val a = shared.copy(gameClient = GameClient.BILIBILI).withAccountProgress(progressA)
        assertEquals(GameClient.BILIBILI, a.gameClient)
        assertEquals(true, a.dailyEnable)
        assertEquals(emptyList<PlanItem>(), a.powerPlan)
        assertEquals(emptyList<String>(), a.redemptionCodes)
        assertEquals(listOf("CODE1"), a.usedCodes)
        // 账号 B 没有进度记录，仍从共享配置的原始计划开始，不受 A 影响。
        val b = shared.copy(gameClient = GameClient.CN).withAccountProgress(null)
        assertEquals(listOf(PlanItem(InstanceType.CAVERN, "霜风之径", 6)), b.powerPlan)
        assertEquals(listOf("CODE1"), b.redemptionCodes)
        assertEquals(emptyList<String>(), b.usedCodes)
        // 首页共享配置仍是最初选中的 B 服，再次启动的轮转顺序不变。
        val accounts = listOf(
            MobileAccount("b1", "浅帅", "gddydd", client = GameClient.BILIBILI),
            MobileAccount("c1", "小天", "帅毕小天", client = GameClient.CN),
            MobileAccount("c2", "华晨", "155***57", client = GameClient.CN),
        )
        assertEquals(
            listOf("b1", "c1", "c2"),
            AccountStore.rotationEntries(accounts, setOf(GameClient.CN, GameClient.BILIBILI), shared.gameClient)
                .map { it.id },
        )
    }
}
