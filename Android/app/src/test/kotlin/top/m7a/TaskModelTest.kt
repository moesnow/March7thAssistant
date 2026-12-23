package top.m7a

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class TaskModelTest {
    @Test
    fun renamedEchoKeepsStoredSelectionPlanAndTeam() {
        val config = decodeTaskConfig("""{
            "instanceNames":{"ECHO":"蛀星的旧靥"},
            "powerPlan":[["ECHO","蛀星的旧靥",2]],
            "teamRules":[["蛀星的旧靥",3]]
        }""")
        val updated = "蛀星的旧魇"
        val updatedCatalog = Catalog(mapOf(InstanceType.ECHO to items("毁灭的开端", updated)), emptyList())
        assertEquals(updated, config.instanceName(InstanceType.ECHO, updatedCatalog))
        assertEquals(listOf(PlanItem(InstanceType.ECHO, updated, 2)), config.powerPlan)
        assertEquals(listOf(TeamRule(updated, 3)), config.teamRules)
    }

    private val catalog = Catalog(
        mapOf(
            InstanceType.GOLDEN_CALYX to items("回忆之蕾", "以太之蕾", "藏珍之蕾"),
            InstanceType.CRIMSON_CALYX to items("收容舱段", "支援舱段"),
            InstanceType.STAGNANT_SHADOW to items("空海之形", "巽风之形"),
            InstanceType.CAVERN to items("睿治之径", "霜风之径"),
            InstanceType.ORNAMENT to items("永恒笑剧", "蠹役饥肠"),
            InstanceType.ECHO to items("毁灭的开端", "寒潭指月"),
        ),
        listOf(CatalogItem("March7th", "三月七"), CatalogItem("Qingque", "青雀")),
    )

    private fun items(vararg ids: String) = ids.map { CatalogItem(it, it, "说明") }

    private val defaultSettings = mapOf(
        "power_enable" to true,
        "power_plan" to emptyList<Any>(),
        "power_plan_keep" to false,
        "power_plan_continue" to true,
        "instance_type" to "拟造花萼（金）",
        "instance_names" to mapOf(
            "拟造花萼（金）" to "回忆之蕾", "拟造花萼（赤）" to "收容舱段", "凝滞虚影" to "空海之形",
            "侵蚀隧洞" to "睿治之径", "饰品提取" to "永恒笑剧", "历战余响" to "毁灭的开端",
        ),
        "use_reserved_trailblaze_power" to false,
        "use_fuel" to false,
        "prefer_fuel_tickets" to false,
        "build_target_enable" to false,
        "build_target_scheme" to "instance",
        "build_target_ornament_weekly_count" to 1,
        "build_target_use_user_instance_when_only_erosion_and_ornament" to false,
        "instance_team_enable" to false,
        "instance_team_number" to "6",
        "instance_teams" to emptyList<Any>(),
        "borrow_enable" to false,
        "borrow_character_enable" to false,
        "borrow_friends" to emptyList<Any>(),
        "borrow_scroll_times" to 10,
        "echo_of_war_enable" to false,
        "echo_of_war_start_day_of_week" to 1,
        "tp_before_instance" to false,
        "relic_bag_cleanup_enable" to false,
        "break_down_level_four_relicset" to false,
        "weekly_relic_smart_discard_enable" to false,
        "weekly_relic_cleanup_day_of_week" to 1,
        "instance_names_challenge_count" to mapOf(
            "拟造花萼（金）" to 24, "拟造花萼（赤）" to 24, "凝滞虚影" to 8, "侵蚀隧洞" to 6, "饰品提取" to 6, "历战余响" to 3,
        ),
        "auto_battle_detect_enable" to true,
        "reward_enable" to true,
        "reward_dispatch_enable" to true,
        "reward_mail_enable" to true,
        "reward_assist_enable" to true,
        "reward_quest_enable" to true,
        "reward_srpass_enable" to true,
        "reward_redemption_code_enable" to true,
        "reward_message_enable" to false,
        "reward_achievement_enable" to false,
        "redemption_code" to emptyList<Any>(),
        "already_used_codes" to emptyList<Any>(),
        "daily_enable" to true,
        "daily_material_enable" to true,
        "daily_memory_one_enable" to false,
        "daily_memory_one_team" to listOf(
            listOf("DanHeng", -1), listOf("Natasha", 0), listOf("March7th", 0), listOf("Asta", 0),
        ),
        "adb_game_client" to "cn",
        "cloud_game_use_paid_time" to false,
        "cloud_game_max_queue_time" to 0,
        "cloud_game_use_mobile_data" to false,
        "cloud_game_compatible_mode" to true,
        "activity_enable" to true,
        "activity_dailycheckin_enable" to true,
        "activity_gardenofplenty_enable" to false,
        "activity_gardenofplenty_instance_type" to "拟造花萼（金）",
        "activity_realmofthestrange_enable" to false,
        "activity_planarfissure_enable" to false,
        "asset_manager_enable" to false,
        "asset_self_molding_resin_enable" to false,
        "asset_ember_special_pass_enable" to false,
        "asset_ember_regular_pass_enable" to false,
        "asset_ember_tracks_of_destiny_enable" to false,
        "currencywars_enable" to false,
        "currencywars_type" to "overclock",
        "currencywars_time_limit" to 240,
        "currencywars_rank_difficulty" to "lowest",
        "currencywars_unfinished_match" to "restart",
        "currencywars_bonus_enable" to false,
        "currencywars_fast_mode" to false,
        "currencywars_inmatch_guide" to false,
        "currencywars_strategy" to "default",
        "currencywars_investment_priority" to "strategy",
        "currencywars_remembrance_trailblazer_name" to "",
        "weekly_divergent_enable" to false,
        "weekly_divergent_type" to "cycle",
        "weekly_divergent_level" to 5,
        "weekly_divergent_bonus_enable" to false,
        "divergent_auto_save_enable" to true,
        "divergent_station_priority_enable" to false,
        "divergent_station_priority" to mapOf(
            "战斗" to 1, "精英" to 1, "事件" to 2, "奖励" to 2, "异常" to 2,
            "铸造" to 2, "空白" to 3, "商店" to 3, "财富" to 3,
        ),
        "divergent_station_disabled" to emptyList<Any>(),
        "forgottenhall_enable" to false,
        "forgottenhall_stellar_enable" to false,
        "forgottenhall_level" to listOf(10, 12),
        "forgottenhall_team1" to listOf(
            listOf("Asta", -1), listOf("JingYuan", 1), listOf("Tingyun", 2), listOf("Huohuo", 1),
        ),
        "forgottenhall_team2" to listOf(
            listOf("FuXuan", 1), listOf("Bronya", 1), listOf("Pela", -1), listOf("Qingque", 1),
        ),
        "forgottenhall_team3" to listOf(listOf("DanHeng", -1)),
        "purefiction_enable" to false,
        "purefiction_stellar_enable" to false,
        "purefiction_level" to listOf(3, 4),
        "purefiction_team1" to listOf(
            listOf("Asta", -1), listOf("JingYuan", 1), listOf("Tingyun", 2), listOf("Huohuo", 1),
        ),
        "purefiction_team2" to listOf(
            listOf("FuXuan", 1), listOf("Bronya", 1), listOf("Pela", -1), listOf("Qingque", 1),
        ),
        "purefiction_team3" to listOf(listOf("DanHeng", -1)),
        "apocalyptic_enable" to false,
        "apocalyptic_stellar_enable" to false,
        "apocalyptic_level" to listOf(3, 4),
        "apocalyptic_team1" to listOf(
            listOf("Asta", -1), listOf("JingYuan", 1), listOf("Tingyun", 2), listOf("Huohuo", 1),
        ),
        "apocalyptic_team2" to listOf(
            listOf("FuXuan", 1), listOf("Bronya", 1), listOf("Pela", -1), listOf("Qingque", 1),
        ),
        "apocalyptic_team3" to listOf(listOf("DanHeng", -1)),
        "unknowable_mode" to "分形档案",
        "unknowable_tendency" to "终结技",
        "unknowable_difficulty" to 0,
        "unknowable_team_number" to 1,
        "unknowable_fourth_plane" to false,
        "unknowable_workbench" to true,
        "unknowable_rewrite_limit" to 20,
        "unknowable_count" to 1,
        "unknowable_retry_defeat" to true,
        "unknowable_time_limit" to 240,
        "unknowable_max_restarts" to 3,
        "notification_enable" to true,
        "notify_level" to "all",
        "notify_send_images" to true,
        "notify_qqbot_enable" to false,
        "notify_qqbot_appid" to "",
        "notify_qqbot_client_secret" to "",
        "notify_qqbot_openid" to "",
        "notify_qqbot_group_openid" to "",
    )

    private val custom = TaskConfig(
        panelOff = true,
        muteGame = false,
        gameClient = GameClient.CLOUD,
        cloudPaidTime = true,
        cloudQueueMinutes = 90,
        cloudMobileData = true,
        cloudCompatibleMode = false,
        powerEnable = false,
        powerPlan = listOf(
            PlanItem(InstanceType.CRIMSON_CALYX, "支援舱段", 6),
            PlanItem(InstanceType.ECHO, "寒潭指月", 999),
        ),
        planKeep = true,
        planContinue = false,
        instanceType = InstanceType.CAVERN,
        instanceNames = TaskConfig.DEFAULT_INSTANCE_NAMES + mapOf(
            InstanceType.CAVERN to "霜风之径", InstanceType.STAGNANT_SHADOW to "巽风之形", InstanceType.ORNAMENT to "已下架",
        ),
        buildTarget = true,
        buildTargetScheme = BuildTargetScheme.DROP,
        ornamentDays = 0,
        targetFallback = true,
        reserve = true,
        fuel = true,
        preferFuelTickets = true,
        teamEnable = true,
        teamNumber = 12,
        teamRules = listOf(TeamRule("霜风之径", 3)),
        borrowEnable = true,
        borrowAlways = true,
        supports = listOf(Support("Qingque", "用牌"), Support("March7th")),
        borrowScrollTimes = 1,
        echoEnable = true,
        echoStartDay = 7,
        teleportFirst = true,
        relicCleanup = true,
        relicWeeklyEnable = true,
        relicWeeklySmartDiscard = true,
        relicWeeklyDay = 5,
        challengeCounts = TaskConfig.DEFAULT_CHALLENGE_COUNTS + mapOf(InstanceType.GOLDEN_CALYX to 1, InstanceType.ECHO to 2),
        autoBattle = false,
        rewardEnable = false,
        dispatch = false,
        mail = false,
        assist = false,
        quest = false,
        srpass = false,
        redemption = false,
        redemptionCodes = listOf("ABC123", "永远不会抛弃你"),
        usedCodes = listOf("OLD1", "OLD2"),
        message = true,
        achievement = true,
        dailyEnable = false,
        synthesis = false,
        memoryOneEnable = true,
        memoryOneTeam = listOf(ChallengeMember("March7th", 1), ChallengeMember("Qingque", -1)),
        activityEnable = false,
        activityDailyCheckin = false,
        activityGardenOfPlenty = true,
        activityGardenOfPlentyType = InstanceType.CRIMSON_CALYX,
        activityRealmOfTheStrange = true,
        activityPlanarFissure = true,
        assetManagerEnable = true,
        assetResinEnable = true,
        assetEmberSpecialPass = true,
        assetEmberRegularPass = true,
        assetEmberTracksOfDestiny = true,
        currencyWarsEnable = true,
        currencyWarsType = CurrencyWarsType.NORMAL,
        currencyWarsTimeLimit = 120,
        currencyWarsDifficulty = CurrencyWarsDifficulty.PROMOTION_CAP,
        currencyWarsUnfinished = CurrencyWarsUnfinished.RESUME,
        currencyWarsBonusEnable = true,
        currencyWarsFastMode = true,
        currencyWarsInmatchGuide = true,
        currencyWarsStrategy = CurrencyWarsStrategy.S2_ANAXA_A820,
        currencyWarsInvestment = CurrencyWarsInvestment.CATALOG,
        currencyWarsTrailblazerName = "星",
        weeklyDivergentEnable = true,
        weeklyDivergentType = DivergentType.NORMAL,
        weeklyDivergentLevel = 6,
        weeklyDivergentBonusEnable = true,
        divergentAutoSave = false,
        divergentStationPriorityEnable = true,
        divergentStationPriority = TaskConfig.DEFAULT_DIVERGENT_STATION_PRIORITY + ("商店" to 1),
        divergentStationDisabled = listOf("空白", "财富"),
        forgottenHallEnable = true,
        forgottenHallStellar = true,
        forgottenHallLevelStart = 8,
        forgottenHallLevelEnd = 12,
        forgottenHallTeam1 = listOf(ChallengeMember("March7th", 1)),
        forgottenHallTeam2 = listOf(ChallengeMember("Qingque", -1)),
        forgottenHallTeam3 = listOf(ChallengeMember("March7th", 0)),
        pureFictionEnable = true,
        pureFictionStellar = true,
        pureFictionLevelStart = 2,
        pureFictionLevelEnd = 4,
        pureFictionTeam1 = listOf(ChallengeMember("March7th", 2)),
        pureFictionTeam2 = listOf(ChallengeMember("Qingque", 0)),
        pureFictionTeam3 = listOf(ChallengeMember("March7th", -1)),
        apocalypticEnable = true,
        apocalypticStellar = true,
        apocalypticLevelStart = 1,
        apocalypticLevelEnd = 4,
        apocalypticTeam1 = listOf(ChallengeMember("Qingque", 1)),
        apocalypticTeam2 = listOf(ChallengeMember("March7th", -1)),
        apocalypticTeam3 = listOf(ChallengeMember("Qingque", 0)),
        unknowableMode = UnknowableMode.COLLECTION,
        unknowableTendency = UnknowableTendency.BREAK,
        unknowableDifficulty = 4,
        unknowableTeamNumber = 9,
        unknowableFourthPlane = true,
        unknowableWorkbench = false,
        unknowableRewriteLimit = 10,
        unknowableCount = 3,
        unknowableRetryDefeat = false,
        unknowableTimeLimit = 180,
        unknowableMaxRestarts = 5,
        notificationEnable = false,
        notifyLevel = NotifyLevel.ERROR,
        notifySendImages = false,
        qqbotEnable = true,
        qqbotAppId = "102000001",
        qqbotAppSecret = "secret-value",
        qqbotOpenId = "user-openid",
        qqbotGroupOpenId = "group-openid",
    )

    @Test
    fun defaultSettingsMatchTheTemplateDefaults() {
        val settings = TaskConfig().toSettings(catalog)

        assertEquals(defaultSettings, settings)
        assertEquals(116, settings.size)
        assertEquals("6", settings["instance_team_number"])
    }

    @Test
    fun customSettingsUseThePythonShapes() {
        val expected = mapOf(
            "power_enable" to false,
            "power_plan" to listOf(listOf("拟造花萼（赤）", "支援舱段", 6), listOf("历战余响", "寒潭指月", 999)),
            "power_plan_keep" to true,
            "power_plan_continue" to false,
            "instance_type" to "侵蚀隧洞",
            // 不在清单里的名称回落到清单第一项，任何一项都不会是「无」。
            "instance_names" to mapOf(
                "拟造花萼（金）" to "回忆之蕾", "拟造花萼（赤）" to "收容舱段", "凝滞虚影" to "巽风之形",
                "侵蚀隧洞" to "霜风之径", "饰品提取" to "永恒笑剧", "历战余响" to "毁灭的开端",
            ),
            "use_reserved_trailblaze_power" to true,
            "use_fuel" to true,
            "prefer_fuel_tickets" to true,
            "build_target_enable" to true,
            "build_target_scheme" to "drop",
            "build_target_ornament_weekly_count" to 0,
            "build_target_use_user_instance_when_only_erosion_and_ornament" to true,
            "instance_team_enable" to true,
            "instance_team_number" to "12",
            "instance_teams" to listOf(mapOf("instance_name" to "霜风之径", "team_number" to 3)),
            "borrow_enable" to true,
            "borrow_character_enable" to true,
            "borrow_friends" to listOf(listOf("Qingque", "用牌"), listOf("March7th", "")),
            "borrow_scroll_times" to 1,
            "echo_of_war_enable" to true,
            "echo_of_war_start_day_of_week" to 7,
            "tp_before_instance" to true,
            "relic_bag_cleanup_enable" to true,
            "break_down_level_four_relicset" to true,
            "weekly_relic_smart_discard_enable" to true,
            "weekly_relic_cleanup_day_of_week" to 5,
            "instance_names_challenge_count" to mapOf(
                "拟造花萼（金）" to 1, "拟造花萼（赤）" to 24, "凝滞虚影" to 8, "侵蚀隧洞" to 6, "饰品提取" to 6, "历战余响" to 2,
            ),
            "auto_battle_detect_enable" to false,
            "reward_enable" to false,
            "reward_dispatch_enable" to false,
            "reward_mail_enable" to false,
            "reward_assist_enable" to false,
            "reward_quest_enable" to false,
            "reward_srpass_enable" to false,
            "reward_redemption_code_enable" to false,
            "reward_message_enable" to true,
            "reward_achievement_enable" to true,
            "redemption_code" to listOf("ABC123", "永远不会抛弃你"),
            "already_used_codes" to listOf("OLD1", "OLD2"),
            "daily_enable" to false,
            "daily_material_enable" to false,
            "daily_memory_one_enable" to true,
            "daily_memory_one_team" to listOf(listOf("March7th", 1), listOf("Qingque", -1)),
            "adb_game_client" to "cloud",
            "cloud_game_use_paid_time" to true,
            "cloud_game_max_queue_time" to 90,
            "cloud_game_use_mobile_data" to true,
            "cloud_game_compatible_mode" to false,
            "activity_enable" to false,
            "activity_dailycheckin_enable" to false,
            "activity_gardenofplenty_enable" to true,
            "activity_gardenofplenty_instance_type" to "拟造花萼（赤）",
            "activity_realmofthestrange_enable" to true,
            "activity_planarfissure_enable" to true,
            "asset_manager_enable" to true,
            "asset_self_molding_resin_enable" to true,
            "asset_ember_special_pass_enable" to true,
            "asset_ember_regular_pass_enable" to true,
            "asset_ember_tracks_of_destiny_enable" to true,
            "currencywars_enable" to true,
            "currencywars_type" to "normal",
            "currencywars_time_limit" to 120,
            "currencywars_rank_difficulty" to "promotion_cap",
            "currencywars_unfinished_match" to "resume",
            "currencywars_bonus_enable" to true,
            "currencywars_fast_mode" to true,
            "currencywars_inmatch_guide" to true,
            "currencywars_strategy" to "s2_anaxa_a820",
            "currencywars_investment_priority" to "catalog",
            "currencywars_remembrance_trailblazer_name" to "星",
            "weekly_divergent_enable" to true,
            "weekly_divergent_type" to "normal",
            "weekly_divergent_level" to 6,
            "weekly_divergent_bonus_enable" to true,
            "divergent_auto_save_enable" to false,
            "divergent_station_priority_enable" to true,
            "divergent_station_priority" to mapOf(
                "战斗" to 1, "精英" to 1, "事件" to 2, "奖励" to 2, "异常" to 2,
                "铸造" to 2, "空白" to 3, "商店" to 1, "财富" to 3,
            ),
            "divergent_station_disabled" to listOf("空白", "财富"),
            "forgottenhall_enable" to true,
            "forgottenhall_stellar_enable" to true,
            "forgottenhall_level" to listOf(8, 12),
            "forgottenhall_team1" to listOf(listOf("March7th", 1)),
            "forgottenhall_team2" to listOf(listOf("Qingque", -1)),
            "forgottenhall_team3" to listOf(listOf("March7th", 0)),
            "purefiction_enable" to true,
            "purefiction_stellar_enable" to true,
            "purefiction_level" to listOf(2, 4),
            "purefiction_team1" to listOf(listOf("March7th", 2)),
            "purefiction_team2" to listOf(listOf("Qingque", 0)),
            "purefiction_team3" to listOf(listOf("March7th", -1)),
            "apocalyptic_enable" to true,
            "apocalyptic_stellar_enable" to true,
            "apocalyptic_level" to listOf(1, 4),
            "apocalyptic_team1" to listOf(listOf("Qingque", 1)),
            "apocalyptic_team2" to listOf(listOf("March7th", -1)),
            "apocalyptic_team3" to listOf(listOf("Qingque", 0)),
            "unknowable_mode" to "庸众集",
            "unknowable_tendency" to "击破",
            "unknowable_difficulty" to 4,
            "unknowable_team_number" to 9,
            "unknowable_fourth_plane" to true,
            "unknowable_workbench" to false,
            "unknowable_rewrite_limit" to 10,
            "unknowable_count" to 3,
            "unknowable_retry_defeat" to false,
            "unknowable_time_limit" to 180,
            "unknowable_max_restarts" to 5,
            "notification_enable" to false,
            "notify_level" to "error",
            "notify_send_images" to false,
            "notify_qqbot_enable" to true,
            "notify_qqbot_appid" to "102000001",
            "notify_qqbot_client_secret" to "secret-value",
            "notify_qqbot_openid" to "user-openid",
            "notify_qqbot_group_openid" to "group-openid",
        )

        assertEquals(expected, custom.toSettings(catalog))
        assertEquals(defaultSettings.keys, expected.keys)
    }

    @Test
    fun borrowingNeedsAtLeastOneCharacter() {
        val settings = TaskConfig(borrowEnable = true, supports = emptyList()).toSettings(catalog)

        assertEquals(false, settings["borrow_enable"])
        assertEquals(emptyList<Any>(), settings["borrow_friends"])
    }

    @Test
    fun settingsSurviveAPreferenceRoundTrip() {
        assertEquals(TaskConfig(), decodeTaskConfig(TaskConfig().encode()))
        assertEquals(custom, decodeTaskConfig(custom.encode()))
        // 写进 JSON 的正好是 Python 能读的值。
        assertEquals(
            Json.decode(Json.encode(custom.toSettings(catalog))),
            Json.decode(Json.encode(decodeTaskConfig(custom.encode()).toSettings(catalog))),
        )
    }

    @Test
    fun bilibiliSettingsSurviveAPreferenceRoundTrip() {
        val settings = custom.copy(gameClient = GameClient.BILIBILI)
        val decoded = decodeTaskConfig(settings.encode())

        assertEquals(settings, decoded)
        assertTrue(decoded.isValid)
        assertEquals("bilibili", decoded.toSettings(catalog)["adb_game_client"])
    }

    @Test
    fun globalSettingsSurviveAPreferenceRoundTrip() {
        val settings = custom.copy(gameClient = GameClient.GLOBAL)
        val decoded = decodeTaskConfig(settings.encode())

        assertEquals(settings, decoded)
        assertTrue(decoded.isValid)
        assertEquals("global", decoded.toSettings(catalog)["adb_game_client"])
    }

    @Test
    fun unsupportedClientsAndQueueLimitsFallBackToDefaults() {
        val stored = custom.encode().replace("\"CLOUD\"", "\"UNKNOWN_CLIENT\"").replace("\"cloudQueueMinutes\":90", "\"cloudQueueMinutes\":600")
        val decoded = decodeTaskConfig(stored)

        assertEquals(GameClient.CN, decoded.gameClient)
        assertEquals(TaskConfig.DEFAULT_QUEUE_MINUTES, decoded.cloudQueueMinutes)
        assertTrue(decoded.cloudPaidTime)
        assertTrue(decoded.cloudMobileData)
        assertFalse(decoded.cloudCompatibleMode)
        assertTrue(decodeTaskConfig("{}").cloudCompatibleMode)
        assertEquals(0, TaskConfig.DEFAULT_QUEUE_MINUTES)
        assertTrue(custom.copy(cloudQueueMinutes = 0).isValid)
        assertEquals(0, decodeTaskConfig(custom.copy(cloudQueueMinutes = 0).encode()).cloudQueueMinutes)
        assertFalse(custom.copy(cloudQueueMinutes = -1).isValid)
        assertTrue(custom.isValid)
    }

    @Test
    fun missingOrBrokenPreferencesFallBackToDefaults() {
        assertEquals(TaskConfig(), decodeTaskConfig(null))
        assertEquals(TaskConfig(), decodeTaskConfig("{\"tasks\": \"POWER,DAILY\""))
        assertEquals(TaskConfig(), decodeTaskConfig("[1, 2]"))
        val partial = decodeTaskConfig(
            """{"fuel": true, "teamNumber": 13, "echoStartDay": 0, "instanceType": "ECHO", "borrowScrollTimes": "5",
               "ornamentDays": 8, "buildTargetScheme": "OCR", "redemption": "false",
               "redemptionCodes": ["ABC123", 5, "ABC123", "永远不会抛弃你"], "usedCodes": ["OLD1", 3, "", "OLD1"],
               "powerPlan": [["ECHO", "寒潭指月", 0], ["CAVERN", "睿治之径", 2], ["UNKNOWN", "x", 1], ["CAVERN", "", 1]],
               "challengeCounts": {"CAVERN": 7, "ECHO": 2}, "supports": [["March7th", ""], ["March7th", "重复"]]}"""
        )

        assertEquals(TaskConfig().copy(
            fuel = true,
            powerPlan = listOf(PlanItem(InstanceType.CAVERN, "睿治之径", 2)),
            challengeCounts = TaskConfig.DEFAULT_CHALLENGE_COUNTS + (InstanceType.ECHO to 2),
            supports = listOf(Support("March7th")),
            redemptionCodes = listOf("ABC123", "永远不会抛弃你"),
            usedCodes = listOf("OLD1"),
        ), partial)
    }

    @Test
    fun validationFollowsTheWindowsRanges() {
        assertTrue(TaskConfig().isValid)
        assertTrue(custom.isValid)
        val plan = List(TaskConfig.MAX_PLAN_ITEMS) { PlanItem(InstanceType.GOLDEN_CALYX, "回忆之蕾", 1) }
        assertTrue(TaskConfig(powerPlan = plan).isValid)
        val invalid = listOf(
            TaskConfig(powerPlan = plan + plan.first()),
            TaskConfig(powerPlan = listOf(PlanItem(InstanceType.GOLDEN_CALYX, "回忆之蕾", 0))),
            TaskConfig(powerPlan = listOf(PlanItem(InstanceType.GOLDEN_CALYX, "回忆之蕾", 1000))),
            TaskConfig(instanceType = InstanceType.ECHO),
            TaskConfig(teamNumber = 0),
            TaskConfig(teamNumber = 13),
            TaskConfig(teamRules = listOf(TeamRule("回忆之蕾", 13))),
            TaskConfig(teamRules = listOf(TeamRule("回忆之蕾", 1), TeamRule("回忆之蕾", 2))),
            TaskConfig(supports = List(7) { Support("角色$it") }),
            TaskConfig(supports = listOf(Support("March7th"), Support("March7th", "好友"))),
            TaskConfig(borrowScrollTimes = 0),
            TaskConfig(borrowScrollTimes = 11),
            TaskConfig(echoStartDay = 0),
            TaskConfig(echoStartDay = 8),
            TaskConfig(ornamentDays = -1),
            TaskConfig(ornamentDays = 8),
            TaskConfig(redemptionCodes = List(TaskConfig.MAX_CODES + 1) { "CODE$it" }),
            TaskConfig(redemptionCodes = listOf("ABC123", "ABC123")),
            TaskConfig(redemptionCodes = listOf("ABC 123")),
            TaskConfig(redemptionCodes = listOf("")),
            TaskConfig(usedCodes = List(TaskConfig.MAX_USED_CODES + 1) { "USED$it" }),
            TaskConfig(usedCodes = listOf("OLD1", "OLD1")),
            TaskConfig(usedCodes = listOf(" ")),
            TaskConfig(challengeCounts = TaskConfig.DEFAULT_CHALLENGE_COUNTS + (InstanceType.STAGNANT_SHADOW to 9)),
            TaskConfig(challengeCounts = TaskConfig.DEFAULT_CHALLENGE_COUNTS + (InstanceType.ECHO to 0)),
            TaskConfig(relicWeeklyDay = 0),
            TaskConfig(relicWeeklyDay = 8),
            TaskConfig(activityGardenOfPlentyType = InstanceType.CAVERN),
            TaskConfig(memoryOneTeam = emptyList()),
            TaskConfig(memoryOneTeam = listOf(ChallengeMember("March7th", -2))),
            TaskConfig(currencyWarsTimeLimit = -1),
            TaskConfig(currencyWarsTimeLimit = 1441),
            TaskConfig(currencyWarsTrailblazerName = "a".repeat(25)),
            TaskConfig(weeklyDivergentLevel = 0),
            TaskConfig(weeklyDivergentLevel = 7),
            TaskConfig(divergentStationDisabled = listOf("不存在的站台")),
            TaskConfig(forgottenHallLevelStart = 12, forgottenHallLevelEnd = 10),
            TaskConfig(pureFictionLevelStart = 0, pureFictionLevelEnd = 4),
            TaskConfig(apocalypticLevelStart = 1, apocalypticLevelEnd = 5),
            TaskConfig(unknowableDifficulty = -1),
            TaskConfig(unknowableDifficulty = 7),
            TaskConfig(unknowableTeamNumber = 0),
            TaskConfig(unknowableTeamNumber = 20),
            TaskConfig(unknowableCount = 0),
            TaskConfig(unknowableMaxRestarts = 21),
        )
        for (config in invalid) assertFalse(config.toString(), config.isValid)
    }

    @Test
    fun redemptionCodesKeepTheWindowsCharactersAndSplitOnSeparators() {
        assertEquals(
            listOf("ABC123", "DEF456", "永远不会抛弃你", "ghi789"),
            parseRedemptionCodes("ABC123 DEF456\n永远不会抛弃你，ABC123、 ghi-789;；\n\n${"X".repeat(TaskConfig.MAX_CODE_LENGTH + 1)}"),
        )
        assertEquals(TaskConfig.MAX_CODES, parseRedemptionCodes((1..30).joinToString(" ") { "CODE$it" }).size)
        assertEquals(emptyList<String>(), parseRedemptionCodes(" ，、\n"))
    }

    @Test
    fun fetchedCodesJoinTheListWithoutUsedOnes() {
        val config = TaskConfig(redemptionCodes = listOf("MANUAL1", "OLD1"), usedCodes = listOf("OLD1", "OLD2"))

        assertEquals(
            listOf("MANUAL1", "NEW1", "NEW2"),
            config.withFetchedCodes(listOf("OLD2", "NEW1", "MANUAL1", "NEW2")).redemptionCodes,
        )
        assertEquals(TaskConfig.MAX_CODES, TaskConfig().withFetchedCodes(List(30) { "NEW$it" }).redemptionCodes.size)
        assertTrue(config.withFetchedCodes(listOf("NEW1")).isValid)

        val globalConfig = TaskConfig(
            gameClient = GameClient.GLOBAL,
            usedCodes = listOf("SHARED", "global:GLOBALUSED"),
        )
        assertEquals(
            listOf("SHARED", "GLOBALNEW"),
            globalConfig.withFetchedCodes(listOf("SHARED", "GLOBALUSED", "GLOBALNEW")).redemptionCodes,
        )

        val cnWithCodes = TaskConfig(gameClient = GameClient.CN, redemptionCodes = listOf("SR8888"))
        assertEquals(listOf("SR8888"), cnWithCodes.withGameClient(GameClient.BILIBILI).redemptionCodes)
        assertEquals(emptyList<String>(), cnWithCodes.withGameClient(GameClient.GLOBAL).redemptionCodes)
    }

    @Test
    fun usedCodesDisplayAndClearStayScopedToCurrentServer() {
        val mixed = listOf("CN1", "global:STARRAILGIFT", "CN2", "global:GLOBAL2")
        val cnConfig = TaskConfig(gameClient = GameClient.CN, usedCodes = mixed)
        val globalConfig = TaskConfig(gameClient = GameClient.GLOBAL, usedCodes = mixed)

        assertTrue(cnConfig.isValid)
        assertTrue(globalConfig.isValid)
        assertEquals(listOf("CN1", "CN2"), cnConfig.usedCodesForCurrentServer())
        assertEquals(listOf("STARRAILGIFT", "GLOBAL2"), globalConfig.usedCodesForCurrentServer())
        assertEquals(listOf("global:STARRAILGIFT", "global:GLOBAL2"), cnConfig.withoutCurrentServerUsedCodes().usedCodes)
        assertEquals(listOf("CN1", "CN2"), globalConfig.withoutCurrentServerUsedCodes().usedCodes)
        assertTrue(cnConfig.withoutCurrentServerUsedCodes().isValid)
        assertTrue(globalConfig.withoutCurrentServerUsedCodes().isValid)
    }

    @Test
    fun runModePersistsAndDefaultsToAdbForUpgradeUsers() {
        assertEquals(RunMode.ADB, TaskConfig().runMode)
        assertEquals(RunMode.ADB, decodeTaskConfig("""{"fuel": true}""").runMode)
        assertEquals(RunMode.ADB, decodeTaskConfig("""{"runMode": "UNKNOWN"}""").runMode)

        val webConfig = custom.copy(runMode = RunMode.WEBVIEW_CLOUD)
        val decoded = decodeTaskConfig(webConfig.encode())
        assertEquals(webConfig, decoded)
        assertEquals(RunMode.WEBVIEW_CLOUD, decoded.runMode)
        assertTrue(decoded.isValid)
        assertEquals(116, decoded.toSettings(catalog).size)

        // 网页版云游戏开放全部 13 项电脑版任务；ADB 触屏仅保留 4 项。
        assertEquals(13, WEBVIEW_CLOUD_TASKS.size)
        assertEquals(setOf(TaskId.ROUTINE, TaskId.DAILY, TaskId.POWER, TaskId.REDEEM), ADB_TASKS)
        for (id in TaskId.entries) {
            assertTrue(id.name, id.isSupportedIn(RunMode.WEBVIEW_CLOUD))
            assertEquals(id.name, id in ADB_TASKS, id.isSupportedIn(RunMode.ADB))
        }

        // 网页版云游戏下兑换码作用域固定为官服 cn，即使 ADB 客户端选了 GLOBAL。
        val webGlobal = TaskConfig(
            runMode = RunMode.WEBVIEW_CLOUD,
            gameClient = GameClient.GLOBAL,
            usedCodes = listOf("CN_USED", "global:GL_USED"),
        )
        assertEquals("cn", webGlobal.redemptionServer)
        assertEquals(listOf("CN_USED"), webGlobal.usedCodesForCurrentServer())
        assertEquals(listOf("NEW1"), webGlobal.withFetchedCodes(listOf("CN_USED", "NEW1")).redemptionCodes)
        assertEquals(listOf("global:GL_USED"), webGlobal.withoutCurrentServerUsedCodes().usedCodes)
    }

    @Test
    fun jsonKeepsTextAndNumbersIntact() {
        val value = mapOf(
            "text" to "引号\"、反斜杠\\、换行\n、制表\t、控制\u0001",
            "numbers" to listOf(0L, -3L, 1762900000L, 1762900000.5, 1.0E-4),
            "flags" to listOf(true, false, null),
            "nested" to mapOf("empty" to emptyMap<String, Any>(), "list" to emptyList<Any>()),
        )

        assertEquals(value, Json.decode(Json.encode(value)))
        assertEquals(mapOf("a" to "é/x"), Json.decode(""" { "a" : "é\/x" } """))
        for (broken in listOf("", "{", "[1,]", "{\"a\" 1}", "tru", "1 2", "\"x")) {
            assertTrue(broken, runCatching { Json.decode(broken) }.isFailure)
        }
    }
    @Test
    fun qqbotFieldsTrimAndRejectUnsafeInput() {
        val decoded = decodeTaskConfig("""{"qqbotAppId":"  102000001  ","qqbotAppSecret":"sec\nret"}""")

        assertEquals("102000001", decoded.qqbotAppId)
        assertEquals("", decoded.qqbotAppSecret)
        assertEquals("all", decoded.toSettings(catalog)["notify_level"])
        assertEquals("102000001", decoded.toSettings(catalog)["notify_qqbot_appid"])

        val tooLong = "x".repeat(TaskConfig.MAX_QQBOT_FIELD_LENGTH + 1)
        assertFalse(TaskConfig(qqbotAppId = tooLong).isValid)
        assertFalse(TaskConfig(qqbotGroupOpenId = "bad\nid").isValid)
        assertTrue(
            TaskConfig(qqbotAppId = "102000001", qqbotAppSecret = "secret-value", qqbotOpenId = "user-openid").isValid
        )
    }

    @Test
    fun qqbotResultParsesBindAndFailureReplies() {
        assertEquals(
            QqbotResult(true, "", "", "notify_qqbot_group_openid", "group-openid"),
            parseQqbotResult("""{"ok":true,"code":"","detail":"","target":"notify_qqbot_group_openid","value":"group-openid"}"""),
        )
        assertEquals(
            QqbotResult(false, "timeout", "监听超时"),
            parseQqbotResult("""{"ok":false,"code":"timeout","detail":"监听超时"}"""),
        )
        assertEquals("failed", parseQqbotResult("not json").code)
        assertFalse(parseQqbotResult("[]").ok)
    }

    @Test
    fun qqbotDraftUsesSharedSettingKeysAndTrimsValues() {
        val config = TaskConfig(
            qqbotAppId = " 102000001 ",
            qqbotAppSecret = " secret-value ",
            qqbotOpenId = " user-openid ",
            qqbotGroupOpenId = "   ",
        )
        assertEquals(
            mapOf(
                "notify_qqbot_appid" to "102000001",
                "notify_qqbot_client_secret" to "secret-value",
                "notify_qqbot_openid" to "user-openid",
                "notify_qqbot_group_openid" to "",
            ),
            config.qqbotDraft(),
        )
    }

    @Test
    fun qqbotBindFailureIsNeverTreatedAsStale() {
        val config = TaskConfig(
            qqbotAppId = "102000001",
            qqbotAppSecret = "secret-value",
            qqbotOpenId = "user-openid",
            qqbotGroupOpenId = "group-openid",
        )
        val failures = listOf(
            QqbotResult(false, "timeout", "监听超时"),
            QqbotResult(false, "failed", "鉴权失败"),
            QqbotResult(false, "busy"),
        )
        for (result in failures) {
            assertFalse(isQqbotBindStale(
                result, config, "102000001", "secret-value", "user-openid", "group-openid",
                QqbotBindMode.USER.target,
            ))
        }
    }

    @Test
    fun hostFailureNotificationUsesActualRaisedCode() {
        // 宿主强制中止（含移动数据中止、暂停超时）都设立了 forcedErrorCode，须补报该码。
        for (code in listOf(
            "cloud_mobile_data_disabled", "webview_render_gone", "webview_pause_timeout",
        )) {
            assertEquals(
                code,
                hostFailureCodeToNotify(code, code, code, pythonStarted = true, userStopped = false),
            )
        }
        // 任务先判成功、清理等待期间渲染进程退出：result 仍是 success，补报的必须是实际故障码。
        assertEquals(
            "webview_render_gone",
            hostFailureCodeToNotify("success", "success", "webview_render_gone", pythonStarted = true, userStopped = false),
        )
        // 清理阶段把成功/停止改写为 cleanup_pending 时补报清理故障。
        assertEquals(
            "cleanup_pending",
            hostFailureCodeToNotify("success", "cleanup_pending", null, pythonStarted = true, userStopped = false),
        )
        // 启动阶段 openDevice 就返回 cleanup_pending，Python 已发具体启动错误，不重复补发。
        assertNull(
            hostFailureCodeToNotify("cleanup_pending", "cleanup_pending", null, pythonStarted = true, userStopped = false),
        )
        // Python 自身返回的同名失败（如重复登录断线）与普通失败/成功/停止不补发。
        for (code in listOf("webview_disconnected", "task_failed", "runtime_error", "success", "stopped")) {
            assertNull(hostFailureCodeToNotify(code, code, null, pythonStarted = true, userStopped = false))
        }
        // Python 未启动（预检失败）或用户主动停止保持静默。
        assertNull(hostFailureCodeToNotify("success", "cleanup_pending", null, pythonStarted = false, userStopped = false))
        assertNull(hostFailureCodeToNotify("stopped", "cleanup_pending", null, pythonStarted = true, userStopped = true))
        assertNull(hostFailureCodeToNotify("stopped", "stopped", null, pythonStarted = true, userStopped = true))
    }

    @Test
    fun qqbotBindSuccessDetectsChangedCredentialsOrTarget() {
        val bound = TaskConfig(
            qqbotAppId = "102000001",
            qqbotAppSecret = "secret-value",
            qqbotOpenId = "user-openid",
            qqbotGroupOpenId = "group-openid",
        )
        val success = QqbotResult(true, "", "", QqbotBindMode.USER.target, "new-openid")
        assertFalse(isQqbotBindStale(
            success, bound, "102000001", "secret-value", "user-openid", "group-openid",
            QqbotBindMode.USER.target,
        ))
        assertTrue(isQqbotBindStale(
            success, bound, "999999999", "secret-value", "user-openid", "group-openid",
            QqbotBindMode.USER.target,
        ))
        assertTrue(isQqbotBindStale(
            success, bound.copy(qqbotOpenId = "edited"), "102000001", "secret-value",
            "user-openid", "group-openid", QqbotBindMode.USER.target,
        ))
        assertTrue(isQqbotBindStale(
            success, bound, "102000001", "secret-value", "user-openid", "group-openid",
            QqbotBindMode.GROUP.target,
        ))
    }

}
