package top.m7a

/** 与 Windows 入口一一对应；ADB 触屏支持 4 项，网页版云游戏开放全部 13 项电脑版任务。 */
enum class TaskId {
    MAIN,
    ROUTINE,
    DAILY,
    POWER,
    REDEEM,
    CURRENCY_WARS,
    CURRENCY_WARS_LOOP,
    DIVERGENT,
    DIVERGENT_LOOP,
    FORGOTTEN_HALL,
    PURE_FICTION,
    APOCALYPTIC,
    UNKNOWABLE,
}

/** 运行方式：ADB（现有 Shizuku/Root 虚拟屏触屏）或 WEBVIEW_CLOUD（内置系统 WebView 跑 PC 版云·星穹铁道）。 */
enum class RunMode { ADB, WEBVIEW_CLOUD }

/** 系统 WebView 兼容性预检状态。 */
enum class WebViewCheckStatus { UNCHECKED, CHECKING, READY, VERSION_TOO_LOW, UNSUPPORTED, INDETERMINATE }

/** 官方云游戏网页登录态。 */
enum class WebLoginState { UNKNOWN, LOGGED_OUT, LOGGING_IN, LOGGED_IN }

/** 网页云游戏任务暂停原因。 */
enum class PauseReason { NONE, BACKGROUNDED, SCREEN_LOCKED, USER_REQUESTED }

/** ADB 触屏方式支持的任务集合。 */
val ADB_TASKS: Set<TaskId> = setOf(TaskId.ROUTINE, TaskId.DAILY, TaskId.POWER, TaskId.REDEEM)

/** 网页云游戏方式支持的电脑版任务集合。 */
val WEBVIEW_CLOUD_TASKS: Set<TaskId> = TaskId.entries.toSet()

/** 指定运行方式下是否开放该任务。 */
fun TaskId.isSupportedIn(runMode: RunMode): Boolean = when (runMode) {
    RunMode.ADB -> this in ADB_TASKS
    RunMode.WEBVIEW_CLOUD -> this in WEBVIEW_CLOUD_TASKS
}

/**
 * typeName 对应共享配置的副本类型，声明顺序与 Windows 的副本清单相同。
 * cost 是每次挑战的开拓力，maxBatch 是一次连续挑战的上限，都取自 tasks/power/policy.py。
 */
enum class InstanceType(val typeName: String, val cost: Int, val maxBatch: Int) {
    GOLDEN_CALYX("拟造花萼（金）", 10, 24),
    CRIMSON_CALYX("拟造花萼（赤）", 10, 24),
    STAGNANT_SHADOW("凝滞虚影", 30, 8),
    CAVERN("侵蚀隧洞", 40, 6),
    ORNAMENT("饰品提取", 40, 6),
    ECHO("历战余响", 30, 3);

    /** 能用来估算的消耗。历战余响超出每周奖励后不耗开拓力，饰品提取可以用沉浸器代付，两者不估算。 */
    val fixedCost: Int?
        get() = cost.takeUnless { this == ORNAMENT || this == ECHO }

    companion object {
        /** 默认副本可选的类型。历战余响只能放进体力计划或由「启用历战余响」处理。 */
        val defaults: List<InstanceType> = entries - ECHO

        /** 花藏繁生双倍活动可选的副本类型（金/赤花萼）。 */
        val gardenOfPlentyChoices: Set<InstanceType> = setOf(GOLDEN_CALYX, CRIMSON_CALYX)

        fun of(typeName: String?): InstanceType? = entries.firstOrNull { it.typeName == typeName }
    }
}

/** 界面上显示的步骤，顺序与完整运行一致。pythonName 是 Python 报来的步骤名。 */
enum class StepId(val pythonName: String, private val aliases: Set<String> = emptySet()) {
    REDEMPTION("兑换码"),
    RELIC_CLEANUP("每周遗器清理"),
    BUILD_TARGET("培养目标"),
    ACTIVITY("活动"),
    ECHO("历战余响"),
    POWER("清体力"),
    RESIN("合成自塑尘脂"),
    EMBER("余烬兑换"),
    CURRENCY_WARS("货币战争", setOf("货币战争积分奖励")),
    DIVERGENT("差分宇宙", setOf("差分宇宙积分奖励")),
    FORGOTTEN_HALL("混沌回忆"),
    PURE_FICTION("虚构叙事"),
    APOCALYPTIC("末日幻影"),
    REWARDS("日常领奖"),
    DAILY("每日实训"),
    UNKNOWABLE("模拟宇宙·不可知域");

    companion object {
        fun of(name: String): StepId? = entries.firstOrNull { it.pythonName == name || name in it.aliases }
    }
}

enum class StepStatus { PENDING, RUNNING, DONE, FAILED, STOPPED, DISABLED }

/** 培养目标的识别方案，value 是共享配置 build_target_scheme 的取值。 */
enum class BuildTargetScheme(val value: String) { INSTANCE("instance"), DROP("drop") }

/** 逐光捡金与回忆一编队成员：key 为 character_names.json 的英文键，technique 为秘技次数（-1 表示最后放秘技并普攻）。 */
data class ChallengeMember(val key: String, val technique: Int = 0)

/** 货币战争模式。 */
enum class CurrencyWarsType(val value: String) { NORMAL("normal"), OVERCLOCK("overclock") }

/** 货币战争职级难度。 */
enum class CurrencyWarsDifficulty(val value: String) {
    LOWEST("lowest"),
    CURRENT("current"),
    HIGHEST("highest"),
    PROMOTION_CAP("promotion_cap"),
}

/** 货币战争遇到未完成对局时的处理方式。 */
enum class CurrencyWarsUnfinished(val value: String) { RESTART("restart"), RESUME("resume") }

/** 货币战争 S2 阵容策略。 */
enum class CurrencyWarsStrategy(val value: String) {
    DEFAULT("default"),
    S2_ANAXA_HIGH("s2_anaxa_high"),
    S2_ANAXA_A820("s2_anaxa_a820"),
}

/** 货币战争投资环境和策略选择优先级。 */
enum class CurrencyWarsInvestment(val value: String) { STRATEGY("strategy"), CATALOG("catalog") }

/** 差分宇宙模式。 */
enum class DivergentType(val value: String) { NORMAL("normal"), CYCLE("cycle") }

/** 模拟宇宙·不可知域玩法模式。 */
enum class UnknowableMode(val value: String) { FRACTAL("分形档案"), COLLECTION("庸众集") }

/** 模拟宇宙·不可知域演算倾向。 */
enum class UnknowableTendency(val value: String) {
    ULTIMATE("终结技"),
    DOT("持续伤害"),
    FOLLOW_UP("追加攻击"),
    BREAK("击破"),
}

/** 消息推送级别，value 是共享配置 notify_level 的取值。 */
enum class NotifyLevel(val value: String) { ALL("all"), ERROR("error") }

/** 自动绑定收件标识时监听网关的秒数，与电脑版 QqBotOpenIdBinder.BIND_TIMEOUT 相同。 */
const val QQBOT_BIND_TIMEOUT_SECONDS = 60

/** 自动绑定收件标识的方式：wire 传给 Python，target 是成功后要写入的配置键名。 */
enum class QqbotBindMode(val wire: String, val target: String) {
    USER("user", "notify_qqbot_openid"),
    GROUP("group", "notify_qqbot_group_openid"),
}

/** 发送测试消息或自动绑定的结果。code 沿用电脑版通知通道的失败码，detail 是补充说明。 */
data class QqbotResult(
    val ok: Boolean,
    val code: String = "",
    val detail: String = "",
    val target: String? = null,
    val value: String? = null,
)

/** 解析 android_task.py 两个推送接口返回的 JSON；格式不对时按失败处理。 */
internal fun parseQqbotResult(text: String): QqbotResult {
    val root = runCatching { Json.decode(text) }.getOrNull() as? Map<*, *>
        ?: return QqbotResult(false, "failed")
    return QqbotResult(
        ok = root["ok"] == true,
        code = root["code"] as? String ?: "",
        detail = root["detail"] as? String ?: "",
        target = root["target"] as? String,
        value = root["value"] as? String,
    )
}

/** 设置页当前填写的机器人参数，键名与共享配置一致，去掉首尾空白。 */
internal fun TaskConfig.qqbotDraft(): Map<String, String> = linkedMapOf(
    "notify_qqbot_appid" to qqbotAppId.trim(),
    "notify_qqbot_client_secret" to qqbotAppSecret.trim(),
    "notify_qqbot_openid" to qqbotOpenId.trim(),
    "notify_qqbot_group_openid" to qqbotGroupOpenId.trim(),
)

/**
 * 本轮的一个步骤。step 为空的是 Python 报来的其他步骤，name 是它的原名。
 * detail 是这一步的摘要或失败原因。startDay 不为空时，历战余响要到这一天（周一为 1）才开始打。
 */
data class StepResult(
    val step: StepId?,
    val name: String,
    val status: StepStatus,
    val detail: String? = null,
    val startDay: Int? = null,
)

/** 体力计划的一项，name 是副本在 instance_names.json 里的键。 */
data class PlanItem(val type: InstanceType, val name: String, val count: Int)

/** key 是 character_names.json 里的角色键，owner 是好友昵称的一部分，空串表示不限好友。 */
data class Support(val key: String, val owner: String = "")

/** 给某个副本单独指定队伍。Python 只按副本名称匹配。 */
data class TeamRule(val instance: String, val team: Int)

/** 可选的副本或角色。id 写入配置，title 和 detail 用于显示。enabled 为 false 的显示为灰色，不能选。 */
class CatalogItem(val id: String, val title: String, val detail: String? = null, val enabled: Boolean = true)

/** 随 APK 打包的游戏数据里可选的副本和支援角色。 */
class Catalog(val instances: Map<InstanceType, List<CatalogItem>>, val characters: List<CatalogItem>)

/** 各任务共用的设置。字段与 Python 配置键的对照见 toSettings 和界面契约。 */
data class TaskConfig(
    val panelOff: Boolean = false,
    val muteGame: Boolean = true,
    /** 手机上用来玩的游戏。下面三项只对云·星穹铁道生效。 */
    val gameClient: GameClient = GameClient.CN,
    /** 允许用星云币时长：排队走快速通道，免费时长用完时继续。 */
    val cloudPaidTime: Boolean = false,
    val cloudQueueMinutes: Int = DEFAULT_QUEUE_MINUTES,
    /** 云·星穹铁道提示正在用移动数据时继续玩；关闭时停止本轮。 */
    val cloudMobileData: Boolean = false,
    /** 网页版默认开启兼容模式（强制 H264 解码），规避部分设备 HEVC 渲染失败。 */
    val cloudCompatibleMode: Boolean = true,
    val powerEnable: Boolean = true,
    val powerPlan: List<PlanItem> = emptyList(),
    val planKeep: Boolean = false,
    val planContinue: Boolean = true,
    val instanceType: InstanceType = InstanceType.GOLDEN_CALYX,
    /** 每种类型各记一个副本，换类型时回到上次的选择。没有记录的类型取清单第一项。 */
    val instanceNames: Map<InstanceType, String> = DEFAULT_INSTANCE_NAMES,
    val buildTarget: Boolean = false,
    val buildTargetScheme: BuildTargetScheme = BuildTargetScheme.INSTANCE,
    /** 培养目标只剩侵蚀隧洞和饰品提取时，每周最后几天改刷饰品提取。 */
    val ornamentDays: Int = 1,
    /** 培养目标只剩侵蚀隧洞和饰品提取时，改刷 instanceType 里选的副本。 */
    val targetFallback: Boolean = false,
    val reserve: Boolean = false,
    val fuel: Boolean = false,
    /** 网页版优先用助燃券速刷花萼/凝滞虚影。 */
    val preferFuelTickets: Boolean = false,
    val teamEnable: Boolean = false,
    val teamNumber: Int = 6,
    val teamRules: List<TeamRule> = emptyList(),
    val borrowEnable: Boolean = false,
    val borrowAlways: Boolean = false,
    val supports: List<Support> = emptyList(),
    val borrowScrollTimes: Int = MAX_SCROLL_TIMES,
    val echoEnable: Boolean = false,
    val echoStartDay: Int = 1,
    val teleportFirst: Boolean = false,
    val relicCleanup: Boolean = false,
    /** 网页版每周清理四星及以下遗器；可展开启用智能弃置五星遗器。 */
    val relicWeeklyEnable: Boolean = false,
    val relicWeeklySmartDiscard: Boolean = false,
    val relicWeeklyDay: Int = 1,
    val challengeCounts: Map<InstanceType, Int> = DEFAULT_CHALLENGE_COUNTS,
    val autoBattle: Boolean = true,
    val rewardEnable: Boolean = true,
    val dispatch: Boolean = true,
    val mail: Boolean = true,
    val assist: Boolean = true,
    val quest: Boolean = true,
    val srpass: Boolean = true,
    val redemption: Boolean = true,
    /** 「兑换码」任务要兑换的码，按 [parseRedemptionCodes] 整理过。 */
    val redemptionCodes: List<String> = emptyList(),
    /** 兑换过、过期或无效的码，Python 记下新的就交回。获取最新和「日常」都跳过它们。 */
    val usedCodes: List<String> = emptyList(),
    val message: Boolean = false,
    /** 网页版领取成就奖励。 */
    val achievement: Boolean = false,
    val dailyEnable: Boolean = true,
    val synthesis: Boolean = true,
    /** 网页版通过「回忆一」完成每日实训及其队伍。 */
    val memoryOneEnable: Boolean = false,
    val memoryOneTeam: List<ChallengeMember> = DEFAULT_MEMORY_ONE_TEAM,
    /** 运行方式：升级老用户默认保留 ADB，网页版为 WEBVIEW_CLOUD。 */
    val runMode: RunMode = RunMode.ADB,
    // ---- 活动与每月资产（网页版 PC） ----
    val activityEnable: Boolean = true,
    val activityDailyCheckin: Boolean = true,
    val activityGardenOfPlenty: Boolean = false,
    val activityGardenOfPlentyType: InstanceType = InstanceType.GOLDEN_CALYX,
    val activityRealmOfTheStrange: Boolean = false,
    val activityPlanarFissure: Boolean = false,
    val assetManagerEnable: Boolean = false,
    val assetResinEnable: Boolean = false,
    val assetEmberSpecialPass: Boolean = false,
    val assetEmberRegularPass: Boolean = false,
    val assetEmberTracksOfDestiny: Boolean = false,
    // ---- 货币战争（网页版 PC） ----
    val currencyWarsEnable: Boolean = false,
    val currencyWarsType: CurrencyWarsType = CurrencyWarsType.OVERCLOCK,
    val currencyWarsTimeLimit: Int = DEFAULT_TIME_LIMIT_MINUTES,
    val currencyWarsDifficulty: CurrencyWarsDifficulty = CurrencyWarsDifficulty.LOWEST,
    val currencyWarsUnfinished: CurrencyWarsUnfinished = CurrencyWarsUnfinished.RESTART,
    val currencyWarsBonusEnable: Boolean = false,
    val currencyWarsFastMode: Boolean = false,
    val currencyWarsInmatchGuide: Boolean = false,
    val currencyWarsStrategy: CurrencyWarsStrategy = CurrencyWarsStrategy.DEFAULT,
    val currencyWarsInvestment: CurrencyWarsInvestment = CurrencyWarsInvestment.STRATEGY,
    val currencyWarsTrailblazerName: String = "",
    // ---- 差分宇宙（网页版 PC） ----
    val weeklyDivergentEnable: Boolean = false,
    val weeklyDivergentType: DivergentType = DivergentType.CYCLE,
    val weeklyDivergentLevel: Int = 5,
    val weeklyDivergentBonusEnable: Boolean = false,
    val divergentAutoSave: Boolean = true,
    val divergentStationPriorityEnable: Boolean = false,
    val divergentStationPriority: Map<String, Int> = DEFAULT_DIVERGENT_STATION_PRIORITY,
    val divergentStationDisabled: List<String> = emptyList(),
    // ---- 逐光捡金：混沌回忆 / 虚构叙事 / 末日幻影（网页版 PC） ----
    val forgottenHallEnable: Boolean = false,
    val forgottenHallStellar: Boolean = false,
    val forgottenHallLevelStart: Int = 10,
    val forgottenHallLevelEnd: Int = 12,
    val forgottenHallTeam1: List<ChallengeMember> = DEFAULT_CHALLENGE_TEAM1,
    val forgottenHallTeam2: List<ChallengeMember> = DEFAULT_CHALLENGE_TEAM2,
    val forgottenHallTeam3: List<ChallengeMember> = DEFAULT_CHALLENGE_TEAM3,
    val pureFictionEnable: Boolean = false,
    val pureFictionStellar: Boolean = false,
    val pureFictionLevelStart: Int = 3,
    val pureFictionLevelEnd: Int = 4,
    val pureFictionTeam1: List<ChallengeMember> = DEFAULT_CHALLENGE_TEAM1,
    val pureFictionTeam2: List<ChallengeMember> = DEFAULT_CHALLENGE_TEAM2,
    val pureFictionTeam3: List<ChallengeMember> = DEFAULT_CHALLENGE_TEAM3,
    val apocalypticEnable: Boolean = false,
    val apocalypticStellar: Boolean = false,
    val apocalypticLevelStart: Int = 3,
    val apocalypticLevelEnd: Int = 4,
    val apocalypticTeam1: List<ChallengeMember> = DEFAULT_CHALLENGE_TEAM1,
    val apocalypticTeam2: List<ChallengeMember> = DEFAULT_CHALLENGE_TEAM2,
    val apocalypticTeam3: List<ChallengeMember> = DEFAULT_CHALLENGE_TEAM3,
    // ---- 模拟宇宙·不可知域（网页版 PC） ----
    val unknowableMode: UnknowableMode = UnknowableMode.FRACTAL,
    val unknowableTendency: UnknowableTendency = UnknowableTendency.ULTIMATE,
    val unknowableDifficulty: Int = 0,
    val unknowableTeamNumber: Int = 1,
    val unknowableFourthPlane: Boolean = false,
    val unknowableWorkbench: Boolean = true,
    val unknowableRewriteLimit: Int = 20,
    val unknowableCount: Int = 1,
    val unknowableRetryDefeat: Boolean = true,
    val unknowableTimeLimit: Int = DEFAULT_TIME_LIMIT_MINUTES,
    val unknowableMaxRestarts: Int = 3,
    // ---- 消息推送（QQ 官方机器人，ADB 与网页版共用） ----
    /** 消息推送总开关；关闭后所有推送渠道停用。 */
    val notificationEnable: Boolean = true,
    /** 推送级别：全部通知，或仅推送错误和异常。 */
    val notifyLevel: NotifyLevel = NotifyLevel.ALL,
    /** 推送消息时附带截图（QQ 官方机器人走分片上传）。 */
    val notifySendImages: Boolean = true,
    val qqbotEnable: Boolean = false,
    val qqbotAppId: String = "",
    val qqbotAppSecret: String = "",
    val qqbotOpenId: String = "",
    val qqbotGroupOpenId: String = "",
) {
    /** 是否都在 Windows 设置页允许的范围内。网页版不依赖本地游戏客户端。 */
    val isValid: Boolean
        get() = (runMode == RunMode.WEBVIEW_CLOUD || gameClient.available) &&
            cloudQueueMinutes in 0..MAX_QUEUE_MINUTES &&
            powerPlan.size <= MAX_PLAN_ITEMS &&
            powerPlan.all { it.count in 1..MAX_PLAN_COUNT && it.name.isNotBlank() } &&
            instanceType != InstanceType.ECHO &&
            instanceNames.values.all { it.isNotBlank() } &&
            ornamentDays in 0..MAX_ORNAMENT_DAYS &&
            redemptionCodes == parseRedemptionCodes(redemptionCodes.joinToString("\n")) &&
            usedCodes == parseUsedCodes(usedCodes) &&
            teamNumber in 1..MAX_TEAM &&
            teamRules.all { it.team in 1..MAX_TEAM && it.instance.isNotBlank() } &&
            teamRules.distinctBy { it.instance }.size == teamRules.size &&
            supports.size <= MAX_SUPPORTS &&
            supports.distinctBy { it.key }.size == supports.size &&
            borrowScrollTimes in 1..MAX_SCROLL_TIMES &&
            echoStartDay in 1..7 &&
            relicWeeklyDay in 1..7 &&
            challengeCounts.all { (type, count) -> count in 1..type.maxBatch } &&
            activityGardenOfPlentyType in InstanceType.gardenOfPlentyChoices &&
            isValidChallengeTeam(memoryOneTeam) &&
            currencyWarsTimeLimit in 0..MAX_TIME_LIMIT_MINUTES &&
            currencyWarsTrailblazerName.length <= MAX_TRAILBLAZER_NAME_LENGTH &&
            currencyWarsTrailblazerName.none { it.code < 32 } &&
            weeklyDivergentLevel in 1..MAX_DIVERGENT_LEVEL &&
            divergentStationPriority.keys == DIVERGENT_STATIONS.toSet() &&
            divergentStationPriority.values.all { it in 1..DIVERGENT_STATIONS.size } &&
            divergentStationDisabled.all { it in DIVERGENT_STATIONS } &&
            divergentStationDisabled.distinct().size == divergentStationDisabled.size &&
            forgottenHallLevelStart in 1..MAX_FORGOTTEN_HALL_LEVEL &&
            forgottenHallLevelEnd in forgottenHallLevelStart..MAX_FORGOTTEN_HALL_LEVEL &&
            isValidChallengeTeam(forgottenHallTeam1) &&
            isValidChallengeTeam(forgottenHallTeam2) &&
            isValidChallengeTeam(forgottenHallTeam3) &&
            pureFictionLevelStart in 1..MAX_PURE_FICTION_LEVEL &&
            pureFictionLevelEnd in pureFictionLevelStart..MAX_PURE_FICTION_LEVEL &&
            isValidChallengeTeam(pureFictionTeam1) &&
            isValidChallengeTeam(pureFictionTeam2) &&
            isValidChallengeTeam(pureFictionTeam3) &&
            apocalypticLevelStart in 1..MAX_APOCALYPTIC_LEVEL &&
            apocalypticLevelEnd in apocalypticLevelStart..MAX_APOCALYPTIC_LEVEL &&
            isValidChallengeTeam(apocalypticTeam1) &&
            isValidChallengeTeam(apocalypticTeam2) &&
            isValidChallengeTeam(apocalypticTeam3) &&
            unknowableDifficulty in 0..MAX_UNKNOWABLE_DIFFICULTY &&
            unknowableTeamNumber in 1..MAX_UNKNOWABLE_TEAM &&
            unknowableRewriteLimit in 0..MAX_UNKNOWABLE_REWRITE_LIMIT &&
            unknowableCount in 1..MAX_UNKNOWABLE_COUNT &&
            unknowableTimeLimit in 0..MAX_TIME_LIMIT_MINUTES &&
            unknowableMaxRestarts in 0..MAX_UNKNOWABLE_RESTARTS &&
            qqbotFieldValid(qqbotAppId) &&
            qqbotFieldValid(qqbotAppSecret) &&
            qqbotFieldValid(qqbotOpenId) &&
            qqbotFieldValid(qqbotGroupOpenId)

    /** 实际使用的副本名称：已存名称不在清单里时取清单第一项。 */
    fun instanceName(type: InstanceType, catalog: Catalog): String {
        val stored = instanceNames[type]
        val items = catalog.instances[type].orEmpty()
        return when {
            items.any { it.id == stored } -> stored!!
            items.isNotEmpty() -> items.first().id
            else -> stored.orEmpty()
        }
    }

    fun challengeCount(type: InstanceType): Int = challengeCounts[type] ?: type.maxBatch

    companion object {
        const val MAX_PLAN_ITEMS = 8
        const val MAX_PLAN_COUNT = 999
        const val MAX_SUPPORTS = 6
        const val MAX_TEAM = 12
        const val MAX_SCROLL_TIMES = 10
        const val MAX_ORNAMENT_DAYS = 7
        const val MAX_CODES = 20
        const val MAX_CODE_LENGTH = 32
        const val MAX_USED_CODES = 200
        /** 0 表示无限制（不主动停止），其余与电脑版「最大排队等待时间（分钟）」的范围相同。 */
        const val UNLIMITED_QUEUE_MINUTES = 0
        const val DEFAULT_QUEUE_MINUTES = UNLIMITED_QUEUE_MINUTES
        const val MAX_QUEUE_MINUTES = 120
        const val DEFAULT_TIME_LIMIT_MINUTES = 240
        const val MAX_TIME_LIMIT_MINUTES = 1440
        const val MAX_TRAILBLAZER_NAME_LENGTH = 24
        const val MAX_DIVERGENT_LEVEL = 6
        const val MAX_FORGOTTEN_HALL_LEVEL = 12
        const val MAX_PURE_FICTION_LEVEL = 4
        const val MAX_APOCALYPTIC_LEVEL = 4
        const val MAX_CHALLENGE_TEAM_SIZE = 4
        const val MIN_TECHNIQUE_COUNT = -1
        const val MAX_TECHNIQUE_COUNT = 10
        const val MAX_UNKNOWABLE_DIFFICULTY = 6
        const val MAX_UNKNOWABLE_TEAM = 19
        const val MAX_UNKNOWABLE_REWRITE_LIMIT = 999
        const val MAX_UNKNOWABLE_COUNT = 99
        const val MAX_UNKNOWABLE_RESTARTS = 20
        /** QQ 官方机器人的 AppID、AppSecret 与 openid 上限，只收可打印的单行文本。 */
        const val MAX_QQBOT_FIELD_LENGTH = 128

        // 取自 config.example.yaml。模板里凝滞虚影是「无」，没有记录时取清单第一项。
        val DEFAULT_INSTANCE_NAMES = mapOf(
            InstanceType.GOLDEN_CALYX to "回忆之蕾",
            InstanceType.CRIMSON_CALYX to "收容舱段",
            InstanceType.CAVERN to "睿治之径",
            InstanceType.ORNAMENT to "永恒笑剧",
            InstanceType.ECHO to "毁灭的开端",
        )
        val DEFAULT_CHALLENGE_COUNTS = InstanceType.entries.associateWith { it.maxBatch }

        val DIVERGENT_STATIONS: List<String> = listOf("战斗", "精英", "事件", "奖励", "异常", "铸造", "空白", "商店", "财富")
        val DEFAULT_DIVERGENT_STATION_PRIORITY: Map<String, Int> = linkedMapOf(
            "战斗" to 1, "精英" to 1, "事件" to 2, "奖励" to 2, "异常" to 2,
            "铸造" to 2, "空白" to 3, "商店" to 3, "财富" to 3,
        )

        val DEFAULT_MEMORY_ONE_TEAM: List<ChallengeMember> = listOf(
            ChallengeMember("DanHeng", -1),
            ChallengeMember("Natasha", 0),
            ChallengeMember("March7th", 0),
            ChallengeMember("Asta", 0),
        )
        val DEFAULT_CHALLENGE_TEAM1: List<ChallengeMember> = listOf(
            ChallengeMember("Asta", -1),
            ChallengeMember("JingYuan", 1),
            ChallengeMember("Tingyun", 2),
            ChallengeMember("Huohuo", 1),
        )
        val DEFAULT_CHALLENGE_TEAM2: List<ChallengeMember> = listOf(
            ChallengeMember("FuXuan", 1),
            ChallengeMember("Bronya", 1),
            ChallengeMember("Pela", -1),
            ChallengeMember("Qingque", 1),
        )
        val DEFAULT_CHALLENGE_TEAM3: List<ChallengeMember> = listOf(
            ChallengeMember("DanHeng", -1),
        )

        internal fun isValidChallengeTeam(team: List<ChallengeMember>): Boolean =
            team.size in 1..MAX_CHALLENGE_TEAM_SIZE &&
                team.all { it.key.isNotBlank() && it.technique in MIN_TECHNIQUE_COUNT..MAX_TECHNIQUE_COUNT } &&
                team.distinctBy { it.key }.size == team.size
    }
}

private val CODE_SEPARATOR = Regex("[\\s,，、;；]+")
private val NON_CODE_CHARACTER = Regex("[^A-Za-z0-9\\u4e00-\\u9fff]")

/**
 * 把输入框里的文字整理成兑换码。空白、逗号、顿号和分号都算分隔，和电脑版一样只保留字母、数字和汉字。
 * 去掉重复的和超过 [TaskConfig.MAX_CODE_LENGTH] 个字的片段，最多保留 [TaskConfig.MAX_CODES] 个。
 */
fun parseRedemptionCodes(text: String): List<String> = text.split(CODE_SEPARATOR)
    .map { it.replace(NON_CODE_CHARACTER, "") }
    .filter { it.isNotEmpty() && it.length <= TaskConfig.MAX_CODE_LENGTH }
    .distinct()
    .take(TaskConfig.MAX_CODES)

/** 已使用的兑换码原样保留，去掉空项和重复，只留最近的 [TaskConfig.MAX_USED_CODES] 个。不是列表时返回 null。 */
fun parseUsedCodes(value: Any?): List<String>? = (value as? List<*>)
    ?.filterIsInstance<String>()?.filter { it.isNotBlank() }?.distinct()?.takeLast(TaskConfig.MAX_USED_CODES)

internal const val GLOBAL_USED_CODE_PREFIX = "global:"

internal fun usedCodeKey(code: String, server: String): String =
    if (server == "global") "$GLOBAL_USED_CODE_PREFIX$code" else code

/** 网页版云·星穹铁道固定为官服（cn），不随 ADB 客户端设置变动。 */
val TaskConfig.redemptionServer: String
    get() = if (runMode == RunMode.WEBVIEW_CLOUD) GameClient.CN.server else gameClient.server

/** 当前运行方式与客户端服务器对应的已使用兑换码，展示和复制时隐藏内部 global: 前缀。 */
fun TaskConfig.usedCodesForCurrentServer(): List<String> =
    if (redemptionServer == "global") {
        usedCodes.mapNotNull { entry ->
            entry.takeIf { it.startsWith(GLOBAL_USED_CODE_PREFIX) }
                ?.removePrefix(GLOBAL_USED_CODE_PREFIX)
                ?.takeIf { it.isNotBlank() }
        }
    } else {
        usedCodes.filterNot { it.startsWith(GLOBAL_USED_CODE_PREFIX) }
    }

/** 只清空当前服务器的已使用兑换码，保留另一服务器的记录。 */
fun TaskConfig.withoutCurrentServerUsedCodes(): TaskConfig {
    val isGlobal = redemptionServer == "global"
    return copy(usedCodes = usedCodes.filter { it.startsWith(GLOBAL_USED_CODE_PREFIX) != isGlobal })
}

/** 切换游戏客户端；跨服务器切换时清空待兑换列表，避免将旧服务器专属兑换码提交到新服务器。 */
fun TaskConfig.withGameClient(client: GameClient): TaskConfig =
    if (client.server != gameClient.server) copy(gameClient = client, redemptionCodes = emptyList())
    else copy(gameClient = client)

/** 获取到的兑换码并入待兑换列表：原有的排在前面，已使用的都去掉。 */
fun TaskConfig.withFetchedCodes(fetched: List<String>): TaskConfig {
    val used = usedCodes.toSet()
    val server = redemptionServer
    val codes = (redemptionCodes + fetched).filterNot { usedCodeKey(it, server) in used }
    return copy(redemptionCodes = parseRedemptionCodes(codes.joinToString("\n")))
}

private fun encodeChallengeTeam(team: List<ChallengeMember>): List<List<Any>> =
    team.map { listOf(it.key, it.technique) }

/** 写入 Python 配置的设置，键与 android_task.SETTING_KEYS 一一对应。 */
fun TaskConfig.toSettings(catalog: Catalog): Map<String, Any> = linkedMapOf(
    "power_enable" to powerEnable,
    "power_plan" to powerPlan.map { listOf(it.type.typeName, it.name, it.count) },
    "power_plan_keep" to planKeep,
    "power_plan_continue" to planContinue,
    "instance_type" to instanceType.typeName,
    "instance_names" to InstanceType.entries.associate { it.typeName to instanceName(it, catalog) },
    "use_reserved_trailblaze_power" to reserve,
    "use_fuel" to fuel,
    "prefer_fuel_tickets" to preferFuelTickets,
    "build_target_enable" to buildTarget,
    "build_target_scheme" to buildTargetScheme.value,
    "build_target_ornament_weekly_count" to ornamentDays,
    "build_target_use_user_instance_when_only_erosion_and_ornament" to targetFallback,
    "instance_team_enable" to teamEnable,
    "instance_team_number" to teamNumber.toString(),
    "instance_teams" to teamRules.map { mapOf("instance_name" to it.instance, "team_number" to it.team) },
    // 没选角色时不进支援列表，也不为支援实训多查一次任务卡。
    "borrow_enable" to (borrowEnable && supports.isNotEmpty()),
    "borrow_character_enable" to borrowAlways,
    "borrow_friends" to supports.map { listOf(it.key, it.owner) },
    "borrow_scroll_times" to borrowScrollTimes,
    "echo_of_war_enable" to echoEnable,
    "echo_of_war_start_day_of_week" to echoStartDay,
    "tp_before_instance" to teleportFirst,
    "relic_bag_cleanup_enable" to relicCleanup,
    "break_down_level_four_relicset" to relicWeeklyEnable,
    "weekly_relic_smart_discard_enable" to relicWeeklySmartDiscard,
    "weekly_relic_cleanup_day_of_week" to relicWeeklyDay,
    "instance_names_challenge_count" to InstanceType.entries.associate { it.typeName to challengeCount(it) },
    "auto_battle_detect_enable" to autoBattle,
    "reward_enable" to rewardEnable,
    "reward_dispatch_enable" to dispatch,
    "reward_mail_enable" to mail,
    "reward_assist_enable" to assist,
    "reward_quest_enable" to quest,
    "reward_srpass_enable" to srpass,
    "reward_redemption_code_enable" to redemption,
    "reward_message_enable" to message,
    "reward_achievement_enable" to achievement,
    "redemption_code" to redemptionCodes,
    "already_used_codes" to usedCodes,
    "daily_enable" to dailyEnable,
    "daily_material_enable" to synthesis,
    "daily_memory_one_enable" to memoryOneEnable,
    "daily_memory_one_team" to encodeChallengeTeam(memoryOneTeam),
    "adb_game_client" to gameClient.id,
    "cloud_game_use_paid_time" to cloudPaidTime,
    "cloud_game_max_queue_time" to cloudQueueMinutes,
    "cloud_game_use_mobile_data" to cloudMobileData,
    "cloud_game_compatible_mode" to cloudCompatibleMode,
    "activity_enable" to activityEnable,
    "activity_dailycheckin_enable" to activityDailyCheckin,
    "activity_gardenofplenty_enable" to activityGardenOfPlenty,
    "activity_gardenofplenty_instance_type" to activityGardenOfPlentyType.typeName,
    "activity_realmofthestrange_enable" to activityRealmOfTheStrange,
    "activity_planarfissure_enable" to activityPlanarFissure,
    "asset_manager_enable" to assetManagerEnable,
    "asset_self_molding_resin_enable" to assetResinEnable,
    "asset_ember_special_pass_enable" to assetEmberSpecialPass,
    "asset_ember_regular_pass_enable" to assetEmberRegularPass,
    "asset_ember_tracks_of_destiny_enable" to assetEmberTracksOfDestiny,
    "currencywars_enable" to currencyWarsEnable,
    "currencywars_type" to currencyWarsType.value,
    "currencywars_time_limit" to currencyWarsTimeLimit,
    "currencywars_rank_difficulty" to currencyWarsDifficulty.value,
    "currencywars_unfinished_match" to currencyWarsUnfinished.value,
    "currencywars_bonus_enable" to currencyWarsBonusEnable,
    "currencywars_fast_mode" to currencyWarsFastMode,
    "currencywars_inmatch_guide" to currencyWarsInmatchGuide,
    "currencywars_strategy" to currencyWarsStrategy.value,
    "currencywars_investment_priority" to currencyWarsInvestment.value,
    "currencywars_remembrance_trailblazer_name" to currencyWarsTrailblazerName,
    "weekly_divergent_enable" to weeklyDivergentEnable,
    "weekly_divergent_type" to weeklyDivergentType.value,
    "weekly_divergent_level" to weeklyDivergentLevel,
    "weekly_divergent_bonus_enable" to weeklyDivergentBonusEnable,
    "divergent_auto_save_enable" to divergentAutoSave,
    "divergent_station_priority_enable" to divergentStationPriorityEnable,
    "divergent_station_priority" to TaskConfig.DIVERGENT_STATIONS.associateWith {
        divergentStationPriority[it] ?: TaskConfig.DEFAULT_DIVERGENT_STATION_PRIORITY.getValue(it)
    },
    "divergent_station_disabled" to divergentStationDisabled,
    "forgottenhall_enable" to forgottenHallEnable,
    "forgottenhall_stellar_enable" to forgottenHallStellar,
    "forgottenhall_level" to listOf(forgottenHallLevelStart, forgottenHallLevelEnd),
    "forgottenhall_team1" to encodeChallengeTeam(forgottenHallTeam1),
    "forgottenhall_team2" to encodeChallengeTeam(forgottenHallTeam2),
    "forgottenhall_team3" to encodeChallengeTeam(forgottenHallTeam3),
    "purefiction_enable" to pureFictionEnable,
    "purefiction_stellar_enable" to pureFictionStellar,
    "purefiction_level" to listOf(pureFictionLevelStart, pureFictionLevelEnd),
    "purefiction_team1" to encodeChallengeTeam(pureFictionTeam1),
    "purefiction_team2" to encodeChallengeTeam(pureFictionTeam2),
    "purefiction_team3" to encodeChallengeTeam(pureFictionTeam3),
    "apocalyptic_enable" to apocalypticEnable,
    "apocalyptic_stellar_enable" to apocalypticStellar,
    "apocalyptic_level" to listOf(apocalypticLevelStart, apocalypticLevelEnd),
    "apocalyptic_team1" to encodeChallengeTeam(apocalypticTeam1),
    "apocalyptic_team2" to encodeChallengeTeam(apocalypticTeam2),
    "apocalyptic_team3" to encodeChallengeTeam(apocalypticTeam3),
    "unknowable_mode" to unknowableMode.value,
    "unknowable_tendency" to unknowableTendency.value,
    "unknowable_difficulty" to unknowableDifficulty,
    "unknowable_team_number" to unknowableTeamNumber,
    "unknowable_fourth_plane" to unknowableFourthPlane,
    "unknowable_workbench" to unknowableWorkbench,
    "unknowable_rewrite_limit" to unknowableRewriteLimit,
    "unknowable_count" to unknowableCount,
    "unknowable_retry_defeat" to unknowableRetryDefeat,
    "unknowable_time_limit" to unknowableTimeLimit,
    "unknowable_max_restarts" to unknowableMaxRestarts,
    // 消息推送：去掉首尾空白，空串表示未填写。
    "notification_enable" to notificationEnable,
    "notify_level" to notifyLevel.value,
    "notify_send_images" to notifySendImages,
    "notify_qqbot_enable" to qqbotEnable,
    "notify_qqbot_appid" to qqbotAppId.trim(),
    "notify_qqbot_client_secret" to qqbotAppSecret.trim(),
    "notify_qqbot_openid" to qqbotOpenId.trim(),
    "notify_qqbot_group_openid" to qqbotGroupOpenId.trim(),
)

/** 保存到偏好的写法。枚举存名称，读取见 [decodeTaskConfig]。 */
fun TaskConfig.encode(): String = Json.encode(
    linkedMapOf(
        "panelOff" to panelOff,
        "muteGame" to muteGame,
        "gameClient" to gameClient.name,
        "cloudPaidTime" to cloudPaidTime,
        "cloudQueueMinutes" to cloudQueueMinutes,
        "cloudMobileData" to cloudMobileData,
        "cloudCompatibleMode" to cloudCompatibleMode,
        "powerEnable" to powerEnable,
        "powerPlan" to powerPlan.map { listOf(it.type.name, it.name, it.count) },
        "planKeep" to planKeep,
        "planContinue" to planContinue,
        "instanceType" to instanceType.name,
        "instanceNames" to instanceNames.mapKeys { it.key.name },
        "buildTarget" to buildTarget,
        "buildTargetScheme" to buildTargetScheme.name,
        "ornamentDays" to ornamentDays,
        "targetFallback" to targetFallback,
        "reserve" to reserve,
        "fuel" to fuel,
        "preferFuelTickets" to preferFuelTickets,
        "teamEnable" to teamEnable,
        "teamNumber" to teamNumber,
        "teamRules" to teamRules.map { listOf(it.instance, it.team) },
        "borrowEnable" to borrowEnable,
        "borrowAlways" to borrowAlways,
        "supports" to supports.map { listOf(it.key, it.owner) },
        "borrowScrollTimes" to borrowScrollTimes,
        "echoEnable" to echoEnable,
        "echoStartDay" to echoStartDay,
        "teleportFirst" to teleportFirst,
        "relicCleanup" to relicCleanup,
        "relicWeeklyEnable" to relicWeeklyEnable,
        "relicWeeklySmartDiscard" to relicWeeklySmartDiscard,
        "relicWeeklyDay" to relicWeeklyDay,
        "challengeCounts" to challengeCounts.mapKeys { it.key.name },
        "autoBattle" to autoBattle,
        "rewardEnable" to rewardEnable,
        "dispatch" to dispatch,
        "mail" to mail,
        "assist" to assist,
        "quest" to quest,
        "srpass" to srpass,
        "redemption" to redemption,
        "redemptionCodes" to redemptionCodes,
        "usedCodes" to usedCodes,
        "message" to message,
        "achievement" to achievement,
        "dailyEnable" to dailyEnable,
        "synthesis" to synthesis,
        "memoryOneEnable" to memoryOneEnable,
        "memoryOneTeam" to encodeChallengeTeam(memoryOneTeam),
        "runMode" to runMode.name,
        "activityEnable" to activityEnable,
        "activityDailyCheckin" to activityDailyCheckin,
        "activityGardenOfPlenty" to activityGardenOfPlenty,
        "activityGardenOfPlentyType" to activityGardenOfPlentyType.name,
        "activityRealmOfTheStrange" to activityRealmOfTheStrange,
        "activityPlanarFissure" to activityPlanarFissure,
        "assetManagerEnable" to assetManagerEnable,
        "assetResinEnable" to assetResinEnable,
        "assetEmberSpecialPass" to assetEmberSpecialPass,
        "assetEmberRegularPass" to assetEmberRegularPass,
        "assetEmberTracksOfDestiny" to assetEmberTracksOfDestiny,
        "currencyWarsEnable" to currencyWarsEnable,
        "currencyWarsType" to currencyWarsType.name,
        "currencyWarsTimeLimit" to currencyWarsTimeLimit,
        "currencyWarsDifficulty" to currencyWarsDifficulty.name,
        "currencyWarsUnfinished" to currencyWarsUnfinished.name,
        "currencyWarsBonusEnable" to currencyWarsBonusEnable,
        "currencyWarsFastMode" to currencyWarsFastMode,
        "currencyWarsInmatchGuide" to currencyWarsInmatchGuide,
        "currencyWarsStrategy" to currencyWarsStrategy.name,
        "currencyWarsInvestment" to currencyWarsInvestment.name,
        "currencyWarsTrailblazerName" to currencyWarsTrailblazerName,
        "weeklyDivergentEnable" to weeklyDivergentEnable,
        "weeklyDivergentType" to weeklyDivergentType.name,
        "weeklyDivergentLevel" to weeklyDivergentLevel,
        "weeklyDivergentBonusEnable" to weeklyDivergentBonusEnable,
        "divergentAutoSave" to divergentAutoSave,
        "divergentStationPriorityEnable" to divergentStationPriorityEnable,
        "divergentStationPriority" to divergentStationPriority,
        "divergentStationDisabled" to divergentStationDisabled,
        "forgottenHallEnable" to forgottenHallEnable,
        "forgottenHallStellar" to forgottenHallStellar,
        "forgottenHallLevelStart" to forgottenHallLevelStart,
        "forgottenHallLevelEnd" to forgottenHallLevelEnd,
        "forgottenHallTeam1" to encodeChallengeTeam(forgottenHallTeam1),
        "forgottenHallTeam2" to encodeChallengeTeam(forgottenHallTeam2),
        "forgottenHallTeam3" to encodeChallengeTeam(forgottenHallTeam3),
        "pureFictionEnable" to pureFictionEnable,
        "pureFictionStellar" to pureFictionStellar,
        "pureFictionLevelStart" to pureFictionLevelStart,
        "pureFictionLevelEnd" to pureFictionLevelEnd,
        "pureFictionTeam1" to encodeChallengeTeam(pureFictionTeam1),
        "pureFictionTeam2" to encodeChallengeTeam(pureFictionTeam2),
        "pureFictionTeam3" to encodeChallengeTeam(pureFictionTeam3),
        "apocalypticEnable" to apocalypticEnable,
        "apocalypticStellar" to apocalypticStellar,
        "apocalypticLevelStart" to apocalypticLevelStart,
        "apocalypticLevelEnd" to apocalypticLevelEnd,
        "apocalypticTeam1" to encodeChallengeTeam(apocalypticTeam1),
        "apocalypticTeam2" to encodeChallengeTeam(apocalypticTeam2),
        "apocalypticTeam3" to encodeChallengeTeam(apocalypticTeam3),
        "unknowableMode" to unknowableMode.name,
        "unknowableTendency" to unknowableTendency.name,
        "unknowableDifficulty" to unknowableDifficulty,
        "unknowableTeamNumber" to unknowableTeamNumber,
        "unknowableFourthPlane" to unknowableFourthPlane,
        "unknowableWorkbench" to unknowableWorkbench,
        "unknowableRewriteLimit" to unknowableRewriteLimit,
        "unknowableCount" to unknowableCount,
        "unknowableRetryDefeat" to unknowableRetryDefeat,
        "unknowableTimeLimit" to unknowableTimeLimit,
        "unknowableMaxRestarts" to unknowableMaxRestarts,
        "notificationEnable" to notificationEnable,
        "notifyLevel" to notifyLevel.name,
        "notifySendImages" to notifySendImages,
        "qqbotEnable" to qqbotEnable,
        "qqbotAppId" to qqbotAppId,
        "qqbotAppSecret" to qqbotAppSecret,
        "qqbotOpenId" to qqbotOpenId,
        "qqbotGroupOpenId" to qqbotGroupOpenId,
    )
)

/** 3.2 关卡更名，保证旧设置仍能在新副本清单中找到。 */
private fun canonicalInstanceName(name: String): String =
    if (name == "蛀星的旧靥") "蛀星的旧魇" else name

/** 读不出或超出范围的项用默认值，整份读不出时返回默认设置。 */
fun decodeTaskConfig(text: String?): TaskConfig = text?.let(::decodeStoredConfig) ?: TaskConfig()

/** 整份配置损坏时返回 null，便于界面区分回退和首次使用。缺少个别字段仍兼容旧版。 */
internal fun decodeStoredConfig(text: String): TaskConfig? {
    val root = runCatching { Json.decode(text) }.getOrNull() as? Map<*, *> ?: return null
    val default = TaskConfig()
    fun flag(key: String, fallback: Boolean) = root[key] as? Boolean ?: fallback
    fun number(key: String, range: IntRange, fallback: Int) =
        (root[key] as? Long)?.takeIf { it >= range.first && it <= range.last }?.toInt() ?: fallback
    fun type(name: Any?) = InstanceType.entries.firstOrNull { it.name == name }
    fun rows(key: String) = (root[key] as? List<*>).orEmpty().mapNotNull { it as? List<*> }
    fun challengeTeam(key: String, fallback: List<ChallengeMember>): List<ChallengeMember> {
        val parsed = rows(key).mapNotNull { row ->
            val memberKey = row.getOrNull(0) as? String
            val tech = (row.getOrNull(1) as? Long)
                ?.takeIf { it in TaskConfig.MIN_TECHNIQUE_COUNT.toLong()..TaskConfig.MAX_TECHNIQUE_COUNT.toLong() }
                ?.toInt()
            if (row.size == 2 && !memberKey.isNullOrBlank() && tech != null) ChallengeMember(memberKey, tech) else null
        }.distinctBy { it.key }.take(TaskConfig.MAX_CHALLENGE_TEAM_SIZE)
        return parsed.ifEmpty { fallback }
    }
    fun levelRange(startKey: String, endKey: String, maxLevel: Int, defStart: Int, defEnd: Int): Pair<Int, Int> {
        val start = number(startKey, 1..maxLevel, defStart)
        val end = number(endKey, 1..maxLevel, defEnd)
        return if (start <= end) start to end else defStart to defEnd
    }

    val plan = rows("powerPlan").mapNotNull { row ->
        val type = type(row.getOrNull(0))
        val name = row.getOrNull(1) as? String
        val count = (row.getOrNull(2) as? Long)?.takeIf { it in 1L..TaskConfig.MAX_PLAN_COUNT }
        if (row.size == 3 && type != null && !name.isNullOrBlank() && count != null) PlanItem(type, canonicalInstanceName(name), count.toInt()) else null
    }.take(TaskConfig.MAX_PLAN_ITEMS)
    val names = (root["instanceNames"] as? Map<*, *>).orEmpty().mapNotNull { (key, value) ->
        val type = type(key)
        if (type != null && value is String && value.isNotBlank()) type to canonicalInstanceName(value) else null
    }.toMap()
    val counts = (root["challengeCounts"] as? Map<*, *>).orEmpty().mapNotNull { (key, value) ->
        val type = type(key)
        if (type != null && value is Long && value in 1L..type.maxBatch) type to value.toInt() else null
    }.toMap()
    val rules = rows("teamRules").mapNotNull { row ->
        val instance = row.getOrNull(0) as? String
        val team = (row.getOrNull(1) as? Long)?.takeIf { it in 1L..TaskConfig.MAX_TEAM }
        if (row.size == 2 && !instance.isNullOrBlank() && team != null) TeamRule(canonicalInstanceName(instance), team.toInt()) else null
    }.distinctBy { it.instance }
    val supports = rows("supports").mapNotNull { row ->
        val key = row.getOrNull(0) as? String
        val owner = row.getOrNull(1) as? String
        if (row.size == 2 && !key.isNullOrBlank() && owner != null) Support(key, owner) else null
    }.distinctBy { it.key }.take(TaskConfig.MAX_SUPPORTS)

    val stationPriority = LinkedHashMap(TaskConfig.DEFAULT_DIVERGENT_STATION_PRIORITY)
    (root["divergentStationPriority"] as? Map<*, *>).orEmpty().forEach { (k, v) ->
        val station = k as? String
        val weight = (v as? Long)?.takeIf { it in 1L..TaskConfig.DIVERGENT_STATIONS.size.toLong() }?.toInt()
        if (station != null && station in stationPriority && weight != null) {
            stationPriority[station] = weight
        }
    }
    val stationDisabled = (root["divergentStationDisabled"] as? List<*>).orEmpty()
        .filterIsInstance<String>()
        .filter { it in TaskConfig.DIVERGENT_STATIONS }
        .distinct()

    val (fhStart, fhEnd) = levelRange(
        "forgottenHallLevelStart", "forgottenHallLevelEnd",
        TaskConfig.MAX_FORGOTTEN_HALL_LEVEL, default.forgottenHallLevelStart, default.forgottenHallLevelEnd,
    )
    val (pfStart, pfEnd) = levelRange(
        "pureFictionLevelStart", "pureFictionLevelEnd",
        TaskConfig.MAX_PURE_FICTION_LEVEL, default.pureFictionLevelStart, default.pureFictionLevelEnd,
    )
    val (apStart, apEnd) = levelRange(
        "apocalypticLevelStart", "apocalypticLevelEnd",
        TaskConfig.MAX_APOCALYPTIC_LEVEL, default.apocalypticLevelStart, default.apocalypticLevelEnd,
    )
    val rawTrailblazer = (root["currencyWarsTrailblazerName"] as? String)
        ?.takeIf { it.length <= TaskConfig.MAX_TRAILBLAZER_NAME_LENGTH && it.none { ch -> ch.code < 32 } }
        ?: default.currencyWarsTrailblazerName
    fun pushText(key: String, fallback: String): String =
        (root[key] as? String)?.trim()?.takeIf(::qqbotFieldValid) ?: fallback

    return TaskConfig(
        panelOff = flag("panelOff", default.panelOff),
        muteGame = flag("muteGame", default.muteGame),
        gameClient = GameClient.entries.firstOrNull { it.name == root["gameClient"] && it.available } ?: default.gameClient,
        cloudPaidTime = flag("cloudPaidTime", default.cloudPaidTime),
        cloudQueueMinutes = number("cloudQueueMinutes", 0..TaskConfig.MAX_QUEUE_MINUTES, default.cloudQueueMinutes),
        cloudMobileData = flag("cloudMobileData", default.cloudMobileData),
        cloudCompatibleMode = flag("cloudCompatibleMode", default.cloudCompatibleMode),
        powerEnable = flag("powerEnable", default.powerEnable),
        powerPlan = plan,
        planKeep = flag("planKeep", default.planKeep),
        planContinue = flag("planContinue", default.planContinue),
        instanceType = type(root["instanceType"])?.takeIf { it != InstanceType.ECHO } ?: default.instanceType,
        instanceNames = default.instanceNames + names,
        buildTarget = flag("buildTarget", default.buildTarget),
        buildTargetScheme = BuildTargetScheme.entries.firstOrNull { it.name == root["buildTargetScheme"] }
            ?: default.buildTargetScheme,
        ornamentDays = number("ornamentDays", 0..TaskConfig.MAX_ORNAMENT_DAYS, default.ornamentDays),
        targetFallback = flag("targetFallback", default.targetFallback),
        reserve = flag("reserve", default.reserve),
        fuel = flag("fuel", default.fuel),
        preferFuelTickets = flag("preferFuelTickets", default.preferFuelTickets),
        teamEnable = flag("teamEnable", default.teamEnable),
        teamNumber = number("teamNumber", 1..TaskConfig.MAX_TEAM, default.teamNumber),
        teamRules = rules,
        borrowEnable = flag("borrowEnable", default.borrowEnable),
        borrowAlways = flag("borrowAlways", default.borrowAlways),
        supports = supports,
        borrowScrollTimes = number("borrowScrollTimes", 1..TaskConfig.MAX_SCROLL_TIMES, default.borrowScrollTimes),
        echoEnable = flag("echoEnable", default.echoEnable),
        echoStartDay = number("echoStartDay", 1..7, default.echoStartDay),
        teleportFirst = flag("teleportFirst", default.teleportFirst),
        relicCleanup = flag("relicCleanup", default.relicCleanup),
        relicWeeklyEnable = flag("relicWeeklyEnable", default.relicWeeklyEnable),
        relicWeeklySmartDiscard = flag("relicWeeklySmartDiscard", default.relicWeeklySmartDiscard),
        relicWeeklyDay = number("relicWeeklyDay", 1..7, default.relicWeeklyDay),
        challengeCounts = default.challengeCounts + counts,
        autoBattle = flag("autoBattle", default.autoBattle),
        rewardEnable = flag("rewardEnable", default.rewardEnable),
        dispatch = flag("dispatch", default.dispatch),
        mail = flag("mail", default.mail),
        assist = flag("assist", default.assist),
        quest = flag("quest", default.quest),
        srpass = flag("srpass", default.srpass),
        redemption = flag("redemption", default.redemption),
        redemptionCodes = parseRedemptionCodes((root["redemptionCodes"] as? List<*>).orEmpty().filterIsInstance<String>().joinToString("\n")),
        usedCodes = parseUsedCodes(root["usedCodes"]).orEmpty(),
        message = flag("message", default.message),
        achievement = flag("achievement", default.achievement),
        dailyEnable = flag("dailyEnable", default.dailyEnable),
        synthesis = flag("synthesis", default.synthesis),
        memoryOneEnable = flag("memoryOneEnable", default.memoryOneEnable),
        memoryOneTeam = challengeTeam("memoryOneTeam", default.memoryOneTeam),
        runMode = RunMode.entries.firstOrNull { it.name == root["runMode"] } ?: default.runMode,
        activityEnable = flag("activityEnable", default.activityEnable),
        activityDailyCheckin = flag("activityDailyCheckin", default.activityDailyCheckin),
        activityGardenOfPlenty = flag("activityGardenOfPlenty", default.activityGardenOfPlenty),
        activityGardenOfPlentyType = type(root["activityGardenOfPlentyType"])
            ?.takeIf { it in InstanceType.gardenOfPlentyChoices }
            ?: default.activityGardenOfPlentyType,
        activityRealmOfTheStrange = flag("activityRealmOfTheStrange", default.activityRealmOfTheStrange),
        activityPlanarFissure = flag("activityPlanarFissure", default.activityPlanarFissure),
        assetManagerEnable = flag("assetManagerEnable", default.assetManagerEnable),
        assetResinEnable = flag("assetResinEnable", default.assetResinEnable),
        assetEmberSpecialPass = flag("assetEmberSpecialPass", default.assetEmberSpecialPass),
        assetEmberRegularPass = flag("assetEmberRegularPass", default.assetEmberRegularPass),
        assetEmberTracksOfDestiny = flag("assetEmberTracksOfDestiny", default.assetEmberTracksOfDestiny),
        currencyWarsEnable = flag("currencyWarsEnable", default.currencyWarsEnable),
        currencyWarsType = CurrencyWarsType.entries.firstOrNull { it.name == root["currencyWarsType"] }
            ?: default.currencyWarsType,
        currencyWarsTimeLimit = number("currencyWarsTimeLimit", 0..TaskConfig.MAX_TIME_LIMIT_MINUTES, default.currencyWarsTimeLimit),
        currencyWarsDifficulty = CurrencyWarsDifficulty.entries.firstOrNull { it.name == root["currencyWarsDifficulty"] }
            ?: default.currencyWarsDifficulty,
        currencyWarsUnfinished = CurrencyWarsUnfinished.entries.firstOrNull { it.name == root["currencyWarsUnfinished"] }
            ?: default.currencyWarsUnfinished,
        currencyWarsBonusEnable = flag("currencyWarsBonusEnable", default.currencyWarsBonusEnable),
        currencyWarsFastMode = flag("currencyWarsFastMode", default.currencyWarsFastMode),
        currencyWarsInmatchGuide = flag("currencyWarsInmatchGuide", default.currencyWarsInmatchGuide),
        currencyWarsStrategy = CurrencyWarsStrategy.entries.firstOrNull { it.name == root["currencyWarsStrategy"] }
            ?: default.currencyWarsStrategy,
        currencyWarsInvestment = CurrencyWarsInvestment.entries.firstOrNull { it.name == root["currencyWarsInvestment"] }
            ?: default.currencyWarsInvestment,
        currencyWarsTrailblazerName = rawTrailblazer,
        weeklyDivergentEnable = flag("weeklyDivergentEnable", default.weeklyDivergentEnable),
        weeklyDivergentType = DivergentType.entries.firstOrNull { it.name == root["weeklyDivergentType"] }
            ?: default.weeklyDivergentType,
        weeklyDivergentLevel = number("weeklyDivergentLevel", 1..TaskConfig.MAX_DIVERGENT_LEVEL, default.weeklyDivergentLevel),
        weeklyDivergentBonusEnable = flag("weeklyDivergentBonusEnable", default.weeklyDivergentBonusEnable),
        divergentAutoSave = flag("divergentAutoSave", default.divergentAutoSave),
        divergentStationPriorityEnable = flag("divergentStationPriorityEnable", default.divergentStationPriorityEnable),
        divergentStationPriority = stationPriority,
        divergentStationDisabled = stationDisabled,
        forgottenHallEnable = flag("forgottenHallEnable", default.forgottenHallEnable),
        forgottenHallStellar = flag("forgottenHallStellar", default.forgottenHallStellar),
        forgottenHallLevelStart = fhStart,
        forgottenHallLevelEnd = fhEnd,
        forgottenHallTeam1 = challengeTeam("forgottenHallTeam1", default.forgottenHallTeam1),
        forgottenHallTeam2 = challengeTeam("forgottenHallTeam2", default.forgottenHallTeam2),
        forgottenHallTeam3 = challengeTeam("forgottenHallTeam3", default.forgottenHallTeam3),
        pureFictionEnable = flag("pureFictionEnable", default.pureFictionEnable),
        pureFictionStellar = flag("pureFictionStellar", default.pureFictionStellar),
        pureFictionLevelStart = pfStart,
        pureFictionLevelEnd = pfEnd,
        pureFictionTeam1 = challengeTeam("pureFictionTeam1", default.pureFictionTeam1),
        pureFictionTeam2 = challengeTeam("pureFictionTeam2", default.pureFictionTeam2),
        pureFictionTeam3 = challengeTeam("pureFictionTeam3", default.pureFictionTeam3),
        apocalypticEnable = flag("apocalypticEnable", default.apocalypticEnable),
        apocalypticStellar = flag("apocalypticStellar", default.apocalypticStellar),
        apocalypticLevelStart = apStart,
        apocalypticLevelEnd = apEnd,
        apocalypticTeam1 = challengeTeam("apocalypticTeam1", default.apocalypticTeam1),
        apocalypticTeam2 = challengeTeam("apocalypticTeam2", default.apocalypticTeam2),
        apocalypticTeam3 = challengeTeam("apocalypticTeam3", default.apocalypticTeam3),
        unknowableMode = UnknowableMode.entries.firstOrNull { it.name == root["unknowableMode"] }
            ?: default.unknowableMode,
        unknowableTendency = UnknowableTendency.entries.firstOrNull { it.name == root["unknowableTendency"] }
            ?: default.unknowableTendency,
        unknowableDifficulty = number("unknowableDifficulty", 0..TaskConfig.MAX_UNKNOWABLE_DIFFICULTY, default.unknowableDifficulty),
        unknowableTeamNumber = number("unknowableTeamNumber", 1..TaskConfig.MAX_UNKNOWABLE_TEAM, default.unknowableTeamNumber),
        unknowableFourthPlane = flag("unknowableFourthPlane", default.unknowableFourthPlane),
        unknowableWorkbench = flag("unknowableWorkbench", default.unknowableWorkbench),
        unknowableRewriteLimit = number("unknowableRewriteLimit", 0..TaskConfig.MAX_UNKNOWABLE_REWRITE_LIMIT, default.unknowableRewriteLimit),
        unknowableCount = number("unknowableCount", 1..TaskConfig.MAX_UNKNOWABLE_COUNT, default.unknowableCount),
        unknowableRetryDefeat = flag("unknowableRetryDefeat", default.unknowableRetryDefeat),
        unknowableTimeLimit = number("unknowableTimeLimit", 0..TaskConfig.MAX_TIME_LIMIT_MINUTES, default.unknowableTimeLimit),
        unknowableMaxRestarts = number("unknowableMaxRestarts", 0..TaskConfig.MAX_UNKNOWABLE_RESTARTS, default.unknowableMaxRestarts),
        notificationEnable = flag("notificationEnable", default.notificationEnable),
        notifyLevel = NotifyLevel.entries.firstOrNull { it.name == root["notifyLevel"] } ?: default.notifyLevel,
        notifySendImages = flag("notifySendImages", default.notifySendImages),
        qqbotEnable = flag("qqbotEnable", default.qqbotEnable),
        qqbotAppId = pushText("qqbotAppId", default.qqbotAppId),
        qqbotAppSecret = pushText("qqbotAppSecret", default.qqbotAppSecret),
        qqbotOpenId = pushText("qqbotOpenId", default.qqbotOpenId),
        qqbotGroupOpenId = pushText("qqbotGroupOpenId", default.qqbotGroupOpenId),
    )
}

/** QQ 官方机器人相关输入：长度受限，不含控制字符。 */
internal fun qqbotFieldValid(value: String): Boolean =
    value.length <= TaskConfig.MAX_QQBOT_FIELD_LENGTH && value.none { it.code < 32 }
