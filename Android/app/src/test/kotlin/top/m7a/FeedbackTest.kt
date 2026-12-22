package top.m7a

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.io.ByteArrayOutputStream
import java.io.File
import java.time.ZoneId
import java.util.zip.ZipInputStream

class FeedbackTest {
    @get:Rule
    val folder = TemporaryFolder()

    @Test
    fun scrubsTheSameCasesAsPython() {
        // SCRUB_CASES 开始：与 tests/test_utils/test_privacy.py 相同，那边的用例会对照这一段。
        val cases = listOf(
            "当前账号 UID:100937547" to "当前账号 UID:***",
            "uid：100937547 已登录" to "uid:*** 已登录",
            "通行证ID 12345678" to "通行证ID:***",
            "OCR识别结果: ['100937547', '开拓等级 70']" to "OCR识别结果: ['*********', '开拓等级 70']",
            "绑定手机 13812345678" to "绑定手机 ***********",
            "Shizuku API=13, patch=5, UID=2000" to "Shizuku API=13, patch=5, UID=2000",
            "service_uid: 10234567" to "service_uid: 10234567",
            "版本号 2026120200，时间戳 1764806400，毫秒 1764806400123" to "版本号 2026120200，时间戳 1764806400，毫秒 1764806400123",
            "用时 1.234567890 秒，日期 20261204" to "用时 1.234567890 秒，日期 20261204",
        )
        // SCRUB_CASES 结束
        for ((text, expected) in cases) assertEquals(text, expected, scrubPrivateText(text))
    }

    @Test
    fun runRecordSurvivesARoundTrip() {
        val record = RunRecord(
            "id", TaskId.ROUTINE, Privilege.SHIZUKU, GameClient.CLOUD, 1_000, "2026.12.2", "v2026.12.2 · 测试机",
            finishedAt = 2_000, result = "task_failed", summary = null,
            steps = listOf(
                StepResult(StepId.POWER, "清体力", StepStatus.DONE, "已完成 6 次挑战"),
                StepResult(null, "其他步骤", StepStatus.FAILED, null),
            ),
        )
        assertEquals(record, RunRecord.decode(record.encode()))
        assertNull(RunRecord.decode("{}"))
        assertNull(RunRecord.decode("不是 JSON"))
    }

    @Test
    fun runRecordKeepsWhyTheRunFailedAndStillReadsOldRecords() {
        val record = RunRecord(
            "id", TaskId.ROUTINE, Privilege.SHIZUKU, GameClient.CN, 1_000, "2026.12.9", "v2026.12.9 · 测试机",
            finishedAt = 2_000, result = "disconnected",
            failure = "ADB 设备或设备端服务已断开，请重新连接后再运行 (launch/receive, EOFError)",
            disconnect = "Shizuku 首次断连，exit=未知（DeadObjectException: null），stdout=EOF，stderr=EOF，授权状态=NOT_RUNNING",
            cleanup = "android.os.DeadObjectException", shizukuStopped = true,
        )
        assertEquals(record, RunRecord.decode(record.encode()))
        assertEquals(true, record.toMap()["shizuku_stopped"])
        // 旧版本写的记录没有这几项，照样读得出来。
        val old = """{"id":"id","task":"ROUTINE","privilege":"SHIZUKU","client":"cn","started_at":1000,"version":"2026.12.9",""" +
            """"environment":"env","finished_at":2000,"result":"disconnected","summary":null,"steps":[]}"""
        val decoded = checkNotNull(RunRecord.decode(old))
        assertEquals("disconnected", decoded.result)
        assertNull(decoded.failure)
        assertNull(decoded.disconnect)
        assertFalse(decoded.shizukuStopped)
    }

    @Test
    fun readsOnlyTheFramesThatPythonSaved() {
        val directory = folder.newFolder("frames")
        File(directory, "error-1.png").writeBytes(byteArrayOf(1))
        File(folder.root, "outside.png").writeBytes(byteArrayOf(2))
        File(directory, "frames.json").writeText(
            """[{"file":"error-1.png","error_time":20,"frame_time":10,"message":"邮件失败","ocr":true},""" +
                """{"file":"error-2.png","message":"文件不在"},{"file":"../outside.png"},{"file":"error-3.jpg"},42]"""
        )

        val frames = readFeedbackFrames(directory)

        assertEquals(listOf("error-1.png"), frames.map { it.file.name })
        assertEquals(20L, frames.single().errorTime)
        assertEquals(10L, frames.single().frameTime)
        assertEquals("邮件失败", frames.single().message)
        assertTrue(frames.single().ocr)
        assertFalse(frames.single().cached)
        val attachments = readFeedbackAttachments(directory)
        assertTrue(attachments.unavailable)
        assertEquals(FeedbackFrameStatus.PARTIAL, attachments.status)
    }

    @Test
    fun absentScreenshotsDifferFromAnUnreadableIndexOrMissingFiles() {
        val directory = folder.newFolder("empty")
        assertEquals(FeedbackAttachments(), readFeedbackAttachments(directory))
        val index = File(directory, "frames.json")
        index.writeText("[]")
        assertEquals(FeedbackAttachments(), readFeedbackAttachments(directory))
        for (contents in listOf("broken", """[{"file":"error-1.png"}]""")) {
            index.writeText(contents)
            val attachments = readFeedbackAttachments(directory)
            assertTrue(attachments.unavailable)
            assertTrue(attachments.frames.isEmpty())
            assertEquals(FeedbackFrameStatus.UNAVAILABLE, attachments.status)
        }
        File(directory, "error-1.png").writeBytes(byteArrayOf(1))
        val available = readFeedbackAttachments(directory)
        assertFalse(available.unavailable)
        assertEquals(FeedbackFrameStatus.AVAILABLE, available.status)
        // 在选择附图和写文件之间，整份索引也可能已被清理。
        index.delete()
        assertEquals(FeedbackFrameStatus.NONE, readFeedbackAttachments(directory).status)
    }

    @Test
    fun cachedFrameKeepsItsTimeAndSourceInTheReportAndFeedbackZip() {
        val sources = sources()
        val frame = sources.frames.single()
        File(frame.file.parentFile, "frames.json").writeText(
            """[{"file":"error-1.png","error_time":101000,"frame_time":1000,"message":"邮件失败","ocr":false,"cached":true}]"""
        )
        val cached = readFeedbackFrames(frame.file.parentFile!!).single()
        assertTrue(cached.cached)
        assertEquals(true, cached.indexEntry()["cached"])
        assertEquals(1000L, cached.indexEntry()["frame_time"])
        assertEquals(101000L, cached.indexEntry()["error_time"])

        val output = ByteArrayOutputStream()
        val withCache = FeedbackSources(sources.record, sources.runLog, sources.diagnostics, listOf(cached), sources.environment, sources.settings)
        writeFeedbackZip(output, withCache, true, now = 0, zone = ZoneId.of("Asia/Shanghai"))
        val entries = unzip(output.toByteArray())
        assertTrue(entries.getValue("summary.txt").decodeToString().contains("缓存画面 1970-01-01 08:00:01"))
        val index = Json.decode(entries.getValue("frames/frames.json").decodeToString()) as List<*>
        assertEquals(true, (index.single() as Map<*, *>)["cached"])
    }

    @Test
    fun settingsHideFriendNamesButKeepTheCharacters() {
        val config = TaskConfig(
            supports = listOf(Support("1001", "好友甲"), Support("1002")),
            currencyWarsTrailblazerName = "星穹玩家",
        )
        val settings = config.feedbackSettings()
        assertTrue(settings.contains("1001") && settings.contains("1002"))
        assertFalse(settings.contains("好友甲"))
        assertFalse(settings.contains("星穹玩家"))
        assertTrue(settings.contains("\"currencyWarsTrailblazerName\":\"***\""))
        assertFalse(settings.contains("好友甲"))
        assertEquals(listOf(Support("1001", "***"), Support("1002")), decodeTaskConfig(settings).supports)
    }

    @Test
    fun settingsHideQqbotCredentialsAndRecipients() {
        val config = TaskConfig(
            qqbotAppId = "102000001",
            qqbotAppSecret = "secret-value",
            qqbotOpenId = "user-openid",
            qqbotGroupOpenId = "group-openid",
        )
        val settings = config.feedbackSettings()
        for (secret in listOf("102000001", "secret-value", "user-openid", "group-openid")) {
            assertFalse(secret, settings.contains(secret))
        }
        val decoded = decodeTaskConfig(settings)
        assertEquals("***", decoded.qqbotAppId)
        assertEquals("***", decoded.qqbotAppSecret)
        assertEquals("***", decoded.qqbotOpenId)
        assertEquals("***", decoded.qqbotGroupOpenId)
        // 没填写的字段仍保持空串，不写成 ***。
        assertEquals("", TaskConfig().feedbackSettings().let { decodeTaskConfig(it).qqbotAppId })
    }

    @Test
    fun environmentLineAndFileNameReadNaturally() {
        assertEquals(
            "v2026.12.2 · Redmi Note 7 · Android 17（API 37）· Shizuku · 官服",
            environmentLine("2026.12.2", "Redmi Note 7", "17", 37, Privilege.SHIZUKU, "官服"),
        )
        // BuildConfig.VERSION_NAME 来自 version.txt，本身就带 v。
        assertEquals(
            "v2026.12.2 · Redmi Note 7 · Android 17（API 37）· Root · 官服",
            environmentLine("v2026.12.2", "Redmi Note 7", "17", 37, Privilege.ROOT, "官服"),
        )
        assertEquals("march7th-android-feedback-19700101-080000.zip", feedbackFileName(0, ZoneId.of("Asia/Shanghai")))
    }

    @Test
    fun systemPropertiesKeepOnlyTheWhitelistAndEndTheProcess() {
        // 经 Shizuku 读到的 getprop 输出里什么都有，只留系统名和机型名，序列号这类标识不要。
        val output = listOf(
            "[ro.build.display.id]: [CP2A.260605.016 release-keys]",
            "[ro.crdroid.display.version]: [v13.1-20261110]",
            "[ro.serialno]: [4e6780d5]",
            "[ro.product.marketname]: []",
            "[persist.sys.timezone]: [Asia/Shanghai]",
            "不是属性的一行",
        ).joinToString("\n")
        var destroyed = false
        val process = object : Process() {
            override fun getOutputStream() = ByteArrayOutputStream()
            override fun getInputStream() = output.byteInputStream()
            override fun getErrorStream() = ByteArray(0).inputStream()
            override fun waitFor() = 0
            override fun exitValue() = 0
            override fun destroy() {
                destroyed = true
            }
        }
        assertEquals(
            mapOf("ro.build.display.id" to "CP2A.260605.016 release-keys", "ro.crdroid.display.version" to "v13.1-20261110"),
            readSystemProperties(process),
        )
        assertTrue(destroyed)
    }

    private fun sources(includeRecord: Boolean = true): FeedbackSources {
        val log = folder.newFile("last-run.log").apply { writeText("[12:00:00 INFO TASK -] 当前账号 UID:100937547\n") }
        val diagnostics = listOf(
            folder.newFile("old.log").apply { writeText("旧诊断 100937547\n") },
            folder.newFile("new.log").apply { writeText("新诊断\n") },
        )
        val frames = folder.newFolder("run-frames")
        File(frames, "error-1.png").writeBytes(byteArrayOf(9, 8, 7))
        File(frames, "frames.json").writeText("""[{"file":"error-1.png","error_time":2000,"frame_time":1000,"message":"邮件失败","ocr":false}]""")
        val record = RunRecord("id", TaskId.DAILY, Privilege.ROOT, GameClient.CN, 0, "2026.12.2", "v2026.12.2 · 测试机", result = "task_failed")
        return FeedbackSources(
            record.takeIf { includeRecord }, log, diagnostics, readFeedbackFrames(frames),
            linkedMapOf("device" to linkedMapOf("model" to "测试机"), "last_exit" to "上次退出：暂无记录"), "{}",
        )
    }

    private fun unzip(bytes: ByteArray): Map<String, ByteArray> {
        val entries = linkedMapOf<String, ByteArray>()
        ZipInputStream(bytes.inputStream()).use { zip ->
            while (true) {
                val entry = zip.nextEntry ?: break
                entries[entry.name] = zip.readBytes()
            }
        }
        return entries
    }

    @Test
    fun feedbackZipCarriesScrubbedLogsAndTheFramesWhenAsked() {
        val output = ByteArrayOutputStream()
        writeFeedbackZip(output, sources(), includeFrames = true, now = 0, zone = ZoneId.of("Asia/Shanghai"))
        val entries = unzip(output.toByteArray())

        assertEquals(
            listOf("summary.txt", "environment.json", "run.json", "settings.json", "run.log", "diagnostics.log", "frames/frames.json", "frames/error-1.png"),
            entries.keys.toList(),
        )
        assertEquals("[12:00:00 INFO TASK -] 当前账号 UID:***\n", entries.getValue("run.log").decodeToString())
        assertEquals("旧诊断 *********\n新诊断\n", entries.getValue("diagnostics.log").decodeToString())
        assertEquals(listOf<Byte>(9, 8, 7), entries.getValue("frames/error-1.png").toList())
        val summary = entries.getValue("summary.txt").decodeToString()
        assertTrue(summary.contains("结果：task_failed"))
        assertTrue(summary.contains("出错画面：1 张，UID 已遮挡"))
        assertTrue(summary.contains("（只遮了固定位置）"))
        assertFalse(summary.contains("100937547"))
    }

    @Test
    fun feedbackZipLeavesTheFramesOutWhenTheUserSaysSo() {
        val output = ByteArrayOutputStream()
        writeFeedbackZip(output, sources(includeRecord = false), includeFrames = false)
        val entries = unzip(output.toByteArray())

        assertFalse(entries.keys.any { it.startsWith("frames/") })
        assertFalse(entries.containsKey("run.json"))
        assertTrue(entries.getValue("summary.txt").decodeToString().contains("出错画面：没有附带"))
    }

    @Test
    fun longLogsKeepTheTailFromAWholeLine() {
        val log = folder.newFile("long.log").apply { writeText((1..50).joinToString("") { "第 $it 行\n" }) }
        val output = ByteArrayOutputStream()
        writeFeedbackZip(output, FeedbackSources(null, log, emptyList(), emptyList(), emptyMap(), "{}"), false, maxTextBytes = 40)
        val text = unzip(output.toByteArray()).getValue("run.log").decodeToString()

        assertTrue(text.startsWith("（前面 0 KB 省略）\n"))
        assertTrue(text.endsWith("第 50 行\n"))
        assertFalse(text.contains("第 1 行"))
        assertTrue(text.lines().drop(1).filter { it.isNotEmpty() }.all { it.matches(Regex("第 [0-9]+ 行")) })
    }

    @Test
    fun feedbackSummaryIncludesHonorSmartResolutionOnlyWhenPresent() {
        val log = folder.newFile("honor.log").apply { writeText("[12:00:00 INFO APP -] test\n") }
        fun summaryFor(env: Map<String, Any?>): String {
            val out = ByteArrayOutputStream()
            writeFeedbackZip(out, FeedbackSources(null, log, emptyList(), emptyList(), env, "{}"), false, now = 0)
            return unzip(out.toByteArray()).getValue("summary.txt").decodeToString()
        }

        assertFalse(summaryFor(emptyMap()).contains("荣耀智能分辨率"))
        assertTrue(summaryFor(mapOf("honor_smart_resolution_confirmed" to false)).contains("荣耀智能分辨率：尚未确认关闭"))
        assertTrue(summaryFor(mapOf("honor_smart_resolution_confirmed" to true)).contains("荣耀智能分辨率：已确认关闭"))
    }

    @Test
    fun parsesOplusPermissionPropertyAndIncludesItInFeedbackSummaryWithoutPollutingRomLabel() {
        val parsed = parseSystemProperties(
            sequenceOf(
                "[ro.build.version.oplusrom]: [V16.0.0]",
                "[persist.sys.permission.enable]: [true]",
                "[persist.sys.other]: [ignored]",
            )
        )
        assertEquals(
            mapOf("ro.build.version.oplusrom" to "V16.0.0", "persist.sys.permission.enable" to "true"),
            parsed,
        )
        assertEquals("ColorOS 16.0.0", romLabel(parsed, "OnePlus"))

        val log = folder.newFile("oplus.log").apply { writeText("[12:00:00 INFO APP -] test\n") }
        fun summaryFor(env: Map<String, Any?>): String {
            val out = ByteArrayOutputStream()
            writeFeedbackZip(out, FeedbackSources(null, log, emptyList(), emptyList(), env, "{}"), false, now = 0)
            return unzip(out.toByteArray()).getValue("summary.txt").decodeToString()
        }

        assertFalse(summaryFor(emptyMap()).contains("OPPO/一加/真我禁止权限监控"))
        val text = summaryFor(
            mapOf(
                "oplus_permission_monitoring_confirmed" to false,
                "permission" to mapOf("oplus_permission_monitoring_prop" to "true"),
            )
        )
        assertTrue(text.contains("OPPO/一加/真我禁止权限监控：尚未确认开启"))
        assertTrue(text.contains("persist.sys.permission.enable：true"))
        assertTrue(summaryFor(mapOf("oplus_permission_monitoring_confirmed" to true)).contains("OPPO/一加/真我禁止权限监控：已确认开启"))
    }

    @Test
    fun feedbackSummaryIncludesPowerSaveAndDisplayScaleDiagnosisWhenPresent() {
        val log = folder.newFile("display.log").apply { writeText("[12:00:00 INFO APP -] test\n") }
        fun summaryFor(env: Map<String, Any?>): String {
            val out = ByteArrayOutputStream()
            writeFeedbackZip(out, FeedbackSources(null, log, emptyList(), emptyList(), env, "{}"), false, now = 0)
            return unzip(out.toByteArray()).getValue("summary.txt").decodeToString()
        }

        val plain = summaryFor(mapOf("screen" to mapOf("power_save_mode" to false)))
        assertFalse(plain.contains("系统省电模式"))
        assertFalse(plain.contains("启动画面缩放/清晰度诊断"))

        val rich = summaryFor(
            mapOf(
                "screen" to mapOf("power_save_mode" to true, "color_inversion" to true, "color_correction" to false),
                "display_scale_diagnosis" to mapOf("template" to "click_enter", "score" to 0.676, "buffer_size" to "960x540"),
            )
        )
        assertTrue(rich.contains("系统省电模式：已开启"))
        assertTrue(rich.contains("无障碍色彩调整：色彩反转=true，色彩校正=false"))
        assertTrue(rich.contains("启动画面缩放/清晰度诊断："))
        assertTrue(rich.contains("960x540"))
    }

    @Test
    fun webViewCloudRecordEnvironmentLineAndSummaryCarryDiagnostics() {
        val wv = WebViewDiagnostics(
            provider = "com.android.webview",
            version = "101.0.4951.61",
            minVersion = 82,
            bridgeVersion = "2026.12.1",
            checkResult = "ready",
            firstConnectResult = "ok",
            lastLaunchResult = "webview_disconnected",
            lastLaunchErrorCode = "webview_disconnected",
        )
        assertEquals(
            "v2026.12.12 · MuMu · Android 12（API 32）· 网页云游戏 · WebView com.android.webview 101.0.4951.61 · bridge 2026.12.1",
            environmentLine("v2026.12.12", "MuMu", "12", 32, Privilege.SHIZUKU, "官服", RunMode.WEBVIEW_CLOUD, wv),
        )

        val record = RunRecord(
            id = "wv-run-1",
            task = TaskId.DAILY,
            privilege = Privilege.SHIZUKU,
            client = GameClient.CLOUD,
            startedAt = 1_000,
            version = "v2026.12.12",
            environment = environmentLine("v2026.12.12", "MuMu", "12", 32, Privilege.SHIZUKU, "官服", RunMode.WEBVIEW_CLOUD, wv),
            finishedAt = 2_000,
            result = "webview_disconnected",
            runMode = RunMode.WEBVIEW_CLOUD,
            webViewProvider = wv.provider,
            webViewVersion = wv.version,
            bridgeVersion = wv.bridgeVersion,
            webViewCheckResult = wv.checkResult,
            webViewFirstConnectResult = wv.firstConnectResult,
            webViewLastLaunchResult = wv.lastLaunchResult,
            webViewLastLaunchErrorCode = wv.lastLaunchErrorCode,
        )
        assertEquals("webview_cloud", record.toMap()["run_mode"])
        assertEquals("NONE", record.toMap()["privilege"])
        assertEquals("com.android.webview", record.toMap()["webview_provider"])
        assertEquals("2026.12.1", record.toMap()["bridge_version"])
        assertEquals(record, RunRecord.decode(record.encode()))

        val log = folder.newFile("wv.log").apply { writeText("[12:00:00 INFO APP -] 网页云游戏诊断\n") }
        val env = linkedMapOf<String, Any?>(
            "run_mode" to "webview_cloud",
            "device" to linkedMapOf("manufacturer" to "Xiaomi", "model" to "M2007J17C"),
            "system" to linkedMapOf("release" to "12", "sdk" to 32),
            "permission" to linkedMapOf("privilege" to "none", "state" to "not_required"),
            "game" to linkedMapOf("client" to "cloud"),
            "webview" to wv.toMap(),
            "last_exit" to "上次退出：暂无记录",
        )
        val out = ByteArrayOutputStream()
        writeFeedbackZip(out, FeedbackSources(record, log, emptyList(), emptyList(), env, "{}"), false, now = 0)
        val summary = unzip(out.toByteArray()).getValue("summary.txt").decodeToString()
        assertTrue(summary.contains("运行方式：网页云游戏（webview_cloud）"))
        assertTrue(summary.contains("提供方=com.android.webview"))
        assertTrue(summary.contains("版本=101.0.4951.61"))
        assertTrue(summary.contains("bridge=2026.12.1"))
        assertTrue(summary.contains("预检=ready"))
        assertTrue(summary.contains("首连=ok"))
        assertTrue(summary.contains("最近开局=webview_disconnected"))
        assertTrue(summary.contains("开局错误码=webview_disconnected"))
    }

    @Test
    fun feedbackSummaryIncludesAppSignatureWhenPresent() {
        val log = folder.newFile("sig.log").apply { writeText("[12:00:00 INFO APP -] test\n") }
        fun summaryFor(env: Map<String, Any?>): String {
            val out = ByteArrayOutputStream()
            writeFeedbackZip(out, FeedbackSources(null, log, emptyList(), emptyList(), env, "{}"), false, now = 0)
            return unzip(out.toByteArray()).getValue("summary.txt").decodeToString()
        }

        assertFalse(summaryFor(emptyMap()).contains("安装包签名"))
        val unofficial = summaryFor(
            mapOf(
                "app" to mapOf(
                    "signature_status" to "unofficial",
                    "signature_sha256_prefix" to "fedcba9876543210",
                    "apk_size_bytes" to 177_174_276L,
                ),
            ),
        )
        assertTrue(unofficial.contains("安装包签名：非官方签名（可能被重新签名或二次打包）（指纹 fedcba9876543210，APK 大小 177174276 字节）"))
    }
}
