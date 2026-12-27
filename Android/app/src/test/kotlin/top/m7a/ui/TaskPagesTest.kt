package top.m7a.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertSame
import org.junit.Assert.assertTrue
import org.junit.Test
import top.m7a.ChallengeMember
import top.m7a.CurrencyWarsDifficulty
import top.m7a.CurrencyWarsStrategy
import top.m7a.CurrencyWarsType
import top.m7a.PermissionState
import top.m7a.RunMode
import top.m7a.SpecialTask
import top.m7a.StepId
import top.m7a.TaskConfig
import top.m7a.TaskId
import top.m7a.TaskPhase
import top.m7a.TaskState
import top.m7a.plannedSteps
import java.time.ZoneId
import java.time.ZonedDateTime

class TaskPagesTest {
    private val zone = ZoneId.of("Asia/Shanghai")

    private fun at(year: Int, month: Int, day: Int, hour: Int, minute: Int = 0): ZonedDateTime =
        ZonedDateTime.of(year, month, day, hour, minute, 0, 0, zone)

    private fun millis(time: ZonedDateTime) = time.toInstant().toEpochMilli()

    @Test
    fun everyTaskHasExactlyOnePageAndEveryPageIsListed() {
        for (task in TaskId.entries) {
            assertEquals(task.name, 1, TaskPage.entries.count { task in it.tasks })
        }
        val listed = TaskGroup.entries.flatMap { it.pages } + SpecialTask.entries.map { it.task.page }
        assertEquals(listed.size, listed.toSet().size)
        assertTrue(TaskId.entries.all { it.page in listed })
    }

    @Test
    fun adbListsOnlyTheFourTouchTasks() {
        val listed = TaskGroup.entries.flatMap { it.pages }
        assertEquals(
            listOf(TaskPage.ROUTINE, TaskPage.DAILY, TaskPage.POWER, TaskPage.REDEEM),
            listed.filter { it.availableIn(RunMode.ADB) },
        )
        assertTrue(listed.all { it.availableIn(RunMode.WEBVIEW_CLOUD) })
        assertTrue(TaskPage.REWARDS.availableIn(RunMode.ADB))
        assertFalse(TaskPage.ACTIVITY.availableIn(RunMode.ADB))
        assertFalse(TaskPage.ASSETS.availableIn(RunMode.ADB))
    }

    @Test
    fun homeTaskFallsBackToRoutine() {
        assertEquals(TaskId.ROUTINE, homeTaskFor(null, RunMode.ADB))
        assertEquals(TaskId.POWER, homeTaskFor(TaskId.POWER, RunMode.ADB))
        // 授权方式没有完整运行；换回网页版时还是完整运行。
        assertEquals(TaskId.ROUTINE, homeTaskFor(TaskId.MAIN, RunMode.ADB))
        assertEquals(TaskId.MAIN, homeTaskFor(TaskId.MAIN, RunMode.WEBVIEW_CLOUD))
        // 周常、专项和兑换码不放首页。
        assertEquals(TaskId.ROUTINE, homeTaskFor(TaskId.CURRENCY_WARS_LOOP, RunMode.WEBVIEW_CLOUD))
        assertEquals(TaskId.ROUTINE, homeTaskFor(TaskId.REDEEM, RunMode.ADB))
    }

    @Test
    fun dailyRefreshFollowsPythonIsNextXAm() {
        val evening = millis(at(2026, 12, 16, 21))
        assertFalse(isDue(Cycle.DAY, evening, at(2026, 12, 17, 3, 59)))
        assertTrue(isDue(Cycle.DAY, evening, at(2026, 12, 17, 4)))
        // 4 点前完成的算前一天，当天 4 点就刷新。
        assertTrue(isDue(Cycle.DAY, millis(at(2026, 12, 16, 3)), at(2026, 12, 16, 4)))
        assertTrue(isDue(Cycle.DAY, null, at(2026, 12, 16, 4)))
        assertTrue(isDue(Cycle.DAY, 0L, at(2026, 12, 16, 4)))
    }

    @Test
    fun weeklyRefreshFollowsPythonIsNextMonXAm() {
        // 2026-12-16 是周三，12-14 和 12-21 是周一。
        val wednesday = millis(at(2026, 12, 16, 21))
        assertFalse(isDue(Cycle.WEEK, wednesday, at(2026, 12, 21, 3, 59)))
        assertTrue(isDue(Cycle.WEEK, wednesday, at(2026, 12, 21, 4)))
        assertTrue(isDue(Cycle.WEEK, millis(at(2026, 12, 14, 2)), at(2026, 12, 14, 4)))
        val mondayNoon = millis(at(2026, 12, 14, 12))
        assertFalse(isDue(Cycle.WEEK, mondayNoon, at(2026, 12, 20, 23)))
        assertTrue(isDue(Cycle.WEEK, mondayNoon, at(2026, 12, 21, 4)))
        assertTrue(isDue(Cycle.WEEK, millis(at(2026, 12, 20, 23)), at(2026, 12, 21, 4)))
    }

    @Test
    fun monthlyRefreshFollowsPythonIsNextMonthXAm() {
        val december = millis(at(2026, 12, 16, 21))
        assertFalse(isDue(Cycle.MONTH, december, at(2027, 1, 1, 3)))
        assertTrue(isDue(Cycle.MONTH, december, at(2027, 1, 1, 4)))
        assertTrue(isDue(Cycle.MONTH, millis(at(2026, 12, 1, 2)), at(2026, 12, 1, 4)))
    }

    @Test
    fun stampsFallBackToTheOlderFields() {
        val state = TaskState(lastDailyDone = 5L, lastEchoDone = 7L, taskTimestamps = mapOf(Stamp.CURRENCY_WARS to 9L))
        assertEquals(5L, state.stamp(Stamp.DAILY))
        assertEquals(7L, state.stamp(Stamp.ECHO))
        assertEquals(9L, state.stamp(Stamp.CURRENCY_WARS))
        assertNull(state.stamp(Stamp.DIVERGENT))
    }

    @Test
    fun onlyOneMemberOpensTheFight() {
        val team = TaskConfig.DEFAULT_CHALLENGE_TEAM1
        assertEquals(listOf(-1, 1, 2, 1), team.map { it.technique })
        assertEquals(listOf(0, 1, -1, 1), team.withTechnique(2, -1).map { it.technique })
        assertEquals(listOf(-1, 1, 2, 0), team.withTechnique(3, 0).map { it.technique })
    }

    @Test
    fun membersAreReplacedAddedAndRemovedWithoutDuplicates() {
        val team = listOf(ChallengeMember("Asta", -1), ChallengeMember("JingYuan", 1))
        val replaced = team.withMember(0, "Bronya")
        assertEquals(listOf("Bronya", "JingYuan"), replaced.map { it.key })
        // 换人时保留这个位置的秘技。
        assertEquals(-1, replaced[0].technique)
        assertEquals(listOf("Asta", "JingYuan", "Pela"), team.withMember(2, "Pela").map { it.key })
        assertSame(team, team.withMember(1, "Asta"))
        val full = team.withMember(2, "Pela").withMember(3, "Qingque")
        assertSame(full, full.withMember(4, "Natasha"))
        assertTrue(TaskConfig.isValidChallengeTeam(full))
        assertEquals(listOf("JingYuan"), team.withoutMember(0).map { it.key })
        // 至少留一人。
        val one = listOf(ChallengeMember("Asta"))
        assertSame(one, one.withoutMember(0))
    }

    @Test
    fun teamSlotsRoundTripAndWriteOnlyTheirOwnField() {
        val team = listOf(ChallengeMember("Pela", -1))
        for (mode in ChallengeMode.entries) {
            for (index in 1..3) {
                val slot = TeamSlot(mode, index)
                assertEquals(slot, TeamSlot.parse(slot.key))
                val config = TaskConfig().withTeam(slot, team)
                assertEquals(team, config.team(slot))
                for (other in (1..3) - index) {
                    assertEquals(TaskConfig().team(TeamSlot(mode, other)), config.team(TeamSlot(mode, other)))
                }
                assertTrue(config.isValid)
            }
        }
        assertEquals(TeamSlot.MEMORY, TeamSlot.parse(TeamSlot.MEMORY_ONE))
        assertEquals(team, TaskConfig().withTeam(TeamSlot.MEMORY, team).memoryOneTeam)
        assertNull(TeamSlot.parse("FORGOTTEN_HALL.4"))
        assertNull(TeamSlot.parse("nonsense"))
        assertNull(TeamSlot.parse(null))
        assertEquals(TeamSlot(ChallengeMode.PURE_FICTION, 1), TeamSlot(ChallengeMode.PURE_FICTION, 2).partner)
        assertNull(TeamSlot(ChallengeMode.PURE_FICTION, 3).partner)
        assertNull(TeamSlot.MEMORY.partner)
    }

    @Test
    fun challengeAccessorsWriteEachModesOwnFields() {
        for (mode in ChallengeMode.entries) {
            val config = TaskConfig().withChallengeEnabled(mode, true).withChallengeStellar(mode, true).withChallengeLevels(mode, 2, 3)
            assertTrue(config.challengeEnabled(mode))
            assertTrue(config.challengeStellar(mode))
            assertEquals(2..3, config.challengeLevels(mode))
            assertTrue(config.isValid)
            for (other in ChallengeMode.entries - mode) {
                assertFalse(config.challengeEnabled(other))
                assertFalse(config.challengeStellar(other))
            }
        }
    }

    @Test
    fun currencyWarsPresetsMatchTheDesktopValues() {
        val weekly = CurrencyWarsPreset.WEEKLY.applyTo(TaskConfig())
        assertEquals(CurrencyWarsType.OVERCLOCK, weekly.currencyWarsType)
        assertEquals(CurrencyWarsDifficulty.LOWEST, weekly.currencyWarsDifficulty)
        assertEquals(CurrencyWarsStrategy.DEFAULT, weekly.currencyWarsStrategy)
        assertTrue(weekly.currencyWarsFastMode)
        assertEquals(listOf(CurrencyWarsPreset.WEEKLY), CurrencyWarsPreset.entries.filter { it.matches(weekly) })
        val rank = CurrencyWarsPreset.RANK.applyTo(weekly)
        assertEquals(CurrencyWarsType.NORMAL, rank.currencyWarsType)
        assertEquals(CurrencyWarsDifficulty.HIGHEST, rank.currencyWarsDifficulty)
        assertEquals(CurrencyWarsStrategy.S2_ANAXA_HIGH, rank.currencyWarsStrategy)
        assertFalse(rank.currencyWarsFastMode)
        val promotion = CurrencyWarsPreset.PROMOTION.applyTo(rank)
        assertEquals(CurrencyWarsType.OVERCLOCK, promotion.currencyWarsType)
        assertEquals(CurrencyWarsDifficulty.PROMOTION_CAP, promotion.currencyWarsDifficulty)
        // 默认设置不属于任何一档，界面显示「自定义」。
        assertTrue(CurrencyWarsPreset.entries.none { it.matches(TaskConfig()) })
    }

    @Test
    fun currencyWarsStrategyGuidanceMatchesDifficultyAndStrategy() {
        assertFalse(CurrencyWarsDifficulty.LOWEST.isHigherDifficulty)
        assertTrue(CurrencyWarsDifficulty.CURRENT.isHigherDifficulty)
        assertTrue(CurrencyWarsDifficulty.HIGHEST.isHigherDifficulty)
        assertTrue(CurrencyWarsDifficulty.PROMOTION_CAP.isHigherDifficulty)

        val base = TaskConfig()
        assertFalse(base.needsCurrencyWarsStrategyGuidance())
        for (difficulty in listOf(
            CurrencyWarsDifficulty.CURRENT,
            CurrencyWarsDifficulty.HIGHEST,
            CurrencyWarsDifficulty.PROMOTION_CAP,
        )) {
            val highDefault = base.copy(currencyWarsDifficulty = difficulty)
            assertTrue(highDefault.needsCurrencyWarsStrategyGuidance())
            assertTrue(shouldPromptCurrencyWarsStrategy(base, difficulty))
            assertFalse(shouldPromptCurrencyWarsStrategy(highDefault, difficulty))
            assertFalse(shouldPromptCurrencyWarsStrategy(highDefault, CurrencyWarsDifficulty.LOWEST))
            assertFalse(highDefault.copy(currencyWarsStrategy = CurrencyWarsStrategy.S2_ANAXA_HIGH).needsCurrencyWarsStrategyGuidance())
            assertFalse(highDefault.copy(currencyWarsStrategy = CurrencyWarsStrategy.S2_ANAXA_A820).needsCurrencyWarsStrategyGuidance())
            assertFalse(highDefault.copy(currencyWarsInmatchGuide = true).needsCurrencyWarsStrategyGuidance())
            assertFalse(shouldPromptCurrencyWarsStrategy(base.copy(currencyWarsStrategy = CurrencyWarsStrategy.S2_ANAXA_HIGH), difficulty))
            assertFalse(shouldPromptCurrencyWarsStrategy(base.copy(currencyWarsInmatchGuide = true), difficulty))
        }
        // 所有快捷配置套用后都不会处于「高难度 + 通用策略」组合。
        for (preset in CurrencyWarsPreset.entries) {
            assertFalse(preset.applyTo(base).needsCurrencyWarsStrategyGuidance())
        }
        for (strategy in CurrencyWarsStrategy.entries) {
            assertTrue(strategy.detail != 0)
        }
    }

    @Test
    fun startBlockFollowsTheHomeButtonOrder() {
        val ready = TaskState(permission = PermissionState.READY)
        assertNull(startBlock(ready, null, idle = false))
        assertEquals(StartBlock.IDLE, startBlock(ready, null, idle = true))
        assertEquals(StartBlock.AUTHORIZE, startBlock(TaskState(permission = PermissionState.NOT_RUNNING), null, idle = false))
        assertEquals(StartBlock.PERMISSION_CHECKING, startBlock(TaskState(permission = PermissionState.CHECKING), null, idle = false))
        assertEquals(StartBlock.BUSY, startBlock(ready.copy(phase = TaskPhase.RUNNING), null, idle = false))
        // 网页版不看授权，先把 WebView 和登录弄好。
        assertNull(startBlock(TaskState(permission = PermissionState.NOT_RUNNING), WebSetup.READY, idle = false))
        assertEquals(StartBlock.WEB_LOGIN, startBlock(ready, WebSetup.LOGIN, idle = true))
        assertEquals(StartBlock.WEB_UPDATE, startBlock(ready, WebSetup.VERSION_LOW, idle = false))
        assertEquals(StartBlock.WEB_SWITCH, startBlock(ready, WebSetup.UNSUPPORTED, idle = false))
        assertEquals(StartBlock.WEB_CHECKING, startBlock(ready, WebSetup.CHECKING, idle = false))
        assertEquals(StartBlock.IDLE, startBlock(ready, WebSetup.INDETERMINATE, idle = true))
    }

    @Test
    fun disabledStepsCollapseButScheduledOnesStay() {
        val config = TaskConfig(runMode = RunMode.WEBVIEW_CLOUD, echoEnable = true, echoStartDay = 5)
        val shown = plannedSteps(TaskId.MAIN, config, 3).filter { it.listed }.mapNotNull { it.step }
        assertTrue(StepId.ECHO in shown)
        assertTrue(StepId.POWER in shown)
        assertFalse(StepId.CURRENCY_WARS in shown)
        assertFalse(StepId.RESIN in shown)
    }

    @Test
    fun mainExtrasListOnlyTheWeeklyAndMonthlyStepsThatWillRun() {
        val web = TaskConfig(runMode = RunMode.WEBVIEW_CLOUD)
        assertTrue(mainExtras(web, 1).isEmpty())
        val more = web.copy(currencyWarsEnable = true, forgottenHallEnable = true, assetManagerEnable = true, assetResinEnable = true)
        assertEquals(listOf(StepId.RESIN, StepId.CURRENCY_WARS, StepId.FORGOTTEN_HALL), mainExtras(more, 1))
        // 资产管理总开关关着时，自塑尘脂不算。
        assertEquals(listOf(StepId.CURRENCY_WARS), mainExtras(web.copy(currencyWarsEnable = true, assetResinEnable = true), 1))
    }

    @Test
    fun routesRoundTripThroughTheSavedKeys() {
        val routes = listOf(
            Route(SubPage.TASK, taskPageArg(TaskPage.CHALLENGE, ChallengeMode.PURE_FICTION)),
            Route(SubPage.TEAM, TeamSlot(ChallengeMode.PURE_FICTION, 2).key),
            Route(SubPage.GUIDE),
        )
        assertEquals(routes, routes.map { Route.parse(it.key) })
        assertEquals("CHALLENGE.PURE_FICTION", routes[0].arg)
        assertNull(Route.parse("NOPE"))
    }

    @Test
    fun longNamesBreakBeforeBracketsAndAfterTheDot() {
        assertEquals(listOf("三月七", "「冬去煦至」"), nameParts("三月七「冬去煦至」"))
        assertEquals(listOf("三月七", "（虚数）"), nameParts("三月七（虚数）"))
        assertEquals(listOf("风堇·", "云边拾暖"), nameParts("风堇·云边拾暖"))
        assertEquals(listOf("阮·", "梅", "「雪绽梅笺」"), nameParts("阮·梅「雪绽梅笺」"))
        assertEquals(listOf("景元"), nameParts("景元"))
    }

    @Test
    fun avatarsAreTheCharacterScreenshotsInProjectZip() {
        assertEquals("Acheron", avatarKey("assets/images/share/character/Acheron.png"))
        assertNull(avatarKey("assets/images/share/character/"))
        assertNull(avatarKey("assets/images/share/character/old/Acheron.png"))
        assertNull(avatarKey("assets/images/share/character_panel/element_fire.png"))
        assertNull(avatarKey("assets/config/character_names.json"))
    }
}
