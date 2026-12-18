package top.m7a

import com.sun.net.httpserver.HttpServer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import top.m7a.ui.FeedbackFrameSelection
import top.m7a.ui.FeedbackPreview
import java.awt.image.BufferedImage
import java.io.File
import java.net.InetSocketAddress
import java.time.ZoneOffset
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.Collections
import java.util.Random
import java.util.zip.GZIPInputStream
import javax.imageio.ImageIO

class IssueReportTest {
    @get:Rule
    val folder = TemporaryFolder()

    private val environment = linkedMapOf<String, Any?>(
        "device" to linkedMapOf("manufacturer" to "Xiaomi", "brand" to "Redmi", "model" to "Redmi Note 7", "market_name" to null),
        "system" to linkedMapOf(
            "release" to "17", "sdk" to 37,
            "rom" to linkedMapOf("ro.lineage.build.version" to "23.0", "ro.build.display.id" to "lineage_lavender-userdebug"),
        ),
    )

    private fun png(file: File, width: Int = 1280, height: Int = 720): File {
        ImageIO.write(BufferedImage(width, height, BufferedImage.TYPE_INT_RGB), "png", file)
        return file
    }

    private fun sources(
        record: RunRecord?,
        log: String,
        frames: List<FeedbackFrame> = emptyList(),
        diagnostics: String? = null,
    ) = FeedbackSources(
        record, folder.newFile().apply { writeText(log) },
        listOfNotNull(diagnostics?.let { text -> folder.newFile().apply { writeText(text) } }),
        frames, environment, """{"daily_enable":true,"supports":[{"key":"acheron","owner":"***"}]}""",
    )

    private fun input(sources: FeedbackSources, frames: Boolean = true, note: String = "", code: String? = "task_failed") =
        ReportInput(sources, frames, note, code, Privilege.SHIZUKU, GameClient.CN, "v2026.12.2")

    private fun gunzip(file: File) = GZIPInputStream(file.inputStream()).use { it.readBytes().decodeToString() }

    @Test
    fun applicationAndSignatureMatchTheServerVector() {
        val fields = linkedMapOf<String, Any?>(
            "platform" to "android", "app_version" to "2026.12.2", "run_id" to "vector-1", "privilege" to "shizuku",
            "game_client" to "cn", "device" to linkedMapOf("model" to "测试机", "sdk" to 37),
        )
        val body = reportApplication(fields, listOf(ReportFile("meta", 2, "0".repeat(64)), ReportFile("log", 20, "1".repeat(64))))
        // 报告.md 2.5 节的固定签名向量，服务端的 test_fixed_signature_vector 用的是同一组。
        assertEquals(
            """{"platform":"android","app_version":"2026.12.2","run_id":"vector-1","privilege":"shizuku","game_client":"cn",""" +
                """"device":{"model":"测试机","sdk":37},"parts":[{"name":"meta","size":2,"sha256":"0000000000000000000000000000000000000000000000000000000000000000"},""" +
                """{"name":"log","size":20,"sha256":"1111111111111111111111111111111111111111111111111111111111111111"}]}""",
            body.decodeToString(),
        )
        assertEquals(361, body.size)
        assertEquals("5ecc18417d6e8a75110a877f9b73afb8613a30892dafbf0f4d5bf797c7f61e8e", sha256Hex(body))
        assertEquals(
            "dcab3fba672797ca6aef8b897573b2a055d38c1f0cf3bc3861e2d5183365f127",
            reportSignature("0123456789abcdef".repeat(4), "1796342400", "00112233445566778899aabbccddeeff", body),
        )
    }

    @Test
    fun fieldsDescribeTheRunWithoutPrivateData() {
        val record = RunRecord(
            "run-1", TaskId.ROUTINE, Privilege.SHIZUKU, GameClient.CLOUD, 1_000, "v2026.12.2", "v2026.12.2 · 测试机",
            finishedAt = 2_000, result = "task_failed",
            steps = listOf(
                StepResult(StepId.POWER, "清体力", StepStatus.DONE, "已完成 6 次挑战"),
                StepResult(StepId.REWARDS, "日常领奖", StepStatus.FAILED, "邮件失败：当前账号 UID:100937547"),
            ),
        )
        val fields = reportFields("run-1", input(sources(record, ""), note = "  卡在邮件，手机 13812345678  "))
        assertEquals(
            listOf("platform", "app_version", "run_id", "error_code", "step_id", "last_error", "note", "privilege", "game_client", "device"),
            fields.keys.toList(),
        )
        assertEquals("2026.12.2", fields["app_version"])
        assertEquals("rewards", fields["step_id"])
        assertEquals("邮件失败：当前账号 UID:***", fields["last_error"])
        assertEquals("卡在邮件，手机 ***********", fields["note"])
        assertEquals("shizuku", fields["privilege"])
        assertEquals("cn", fields["game_client"])
        assertEquals(
            linkedMapOf(
                "manufacturer" to "Xiaomi", "brand" to "Redmi", "model" to "Redmi Note 7",
                "android_release" to "17", "sdk" to 37, "rom" to "LineageOS 23.0",
            ),
            fields["device"],
        )
        // 成功的轮次和没填说明时，可选字段都不发。
        val quiet = reportFields("run-1", input(sources(record.copy(steps = emptyList()), ""), code = null))
        assertEquals(listOf("platform", "app_version", "run_id", "privilege", "game_client", "device"), quiet.keys.toList())
    }

    @Test
    fun lastErrorComesFromTheLogWhenNoStepSaysWhy() {
        val record = RunRecord("run-2", TaskId.DAILY, Privilege.ROOT, GameClient.CN, 0, "v2026.12.2", "env", result = "game_start_timeout")
        val traceback = "[21:44:15 INFO APP -] 开始\n" +
            "[21:46:10 ERROR TASK -] Traceback (most recent call last):\n\t  File \"a.py\", line 1, in run\n\t    run(task)\n" +
            "\tGameRecoveryError: 等待游戏画面超时：120 秒，UID 100937547\n" +
            "[21:46:11 ERROR APP -] ${RUN_END_LOG}game_start_timeout\n"
        assertEquals("GameRecoveryError: 等待游戏画面超时：120 秒，UID:***", reportLastError(sources(record, traceback)))
        val notStarted = "[21:00:00 INFO APP -] env\n[21:00:00 ERROR APP -] 本轮没有开始：没有找到游戏（game_not_installed）\n"
        assertEquals("本轮没有开始：没有找到游戏（game_not_installed）", reportLastError(sources(record, notStarted)))
        assertNull(reportLastError(sources(record, "[21:00:00 INFO APP -] 一切正常\n")))
    }

    @Test
    fun lastErrorIsTheFailureBeforeCleanupNotTheCleanupException() {
        val disconnected = "ADB 设备或设备端服务已断开，请重新连接后再运行 (launch/receive, EOFError)"
        val log = "[20:51:52 ERROR TASK -] $disconnected\n" +
            "[20:51:53 ERROR APP -] ${CLEANUP_UNCONFIRMED_LOG}android.os.DeadObjectException\n" +
            "[20:51:53 ERROR APP -] ${RUN_END_LOG}disconnected\n"
        // 旧版本的记录没有 failure，翻日志时跳过收尾没能确认的那行。
        val old = RunRecord("run-3", TaskId.ROUTINE, Privilege.SHIZUKU, GameClient.CN, 0, "v2026.12.9", "env", result = "disconnected")
        assertEquals(disconnected, reportLastError(sources(old, log)))
        // 新记录直接用收尾开始前记下的错误，Traceback 只留最后一行；Shizuku 中途停止的在前面注明。
        val traceback = "Traceback (most recent call last):\n  File \"a.py\", line 1, in run\n" +
            "module.game.adb_transport.AdbError: $disconnected"
        val stopped = old.copy(failure = traceback, cleanup = "android.os.DeadObjectException", shizukuStopped = true)
        assertEquals(
            "${SHIZUKU_STOPPED_CAUSE}module.game.adb_transport.AdbError: $disconnected",
            reportLastError(sources(stopped, log)),
        )
        // 失败步骤的说明仍然最优先。
        val step = stopped.copy(steps = listOf(StepResult(StepId.REWARDS, "日常领奖", StepStatus.FAILED, "邮件失败")))
        assertEquals("${SHIZUKU_STOPPED_CAUSE}邮件失败", reportLastError(sources(step, log)))
    }

    @Test
    fun romLabelsNameTheVendorSystems() {
        // 取值来自各家固件导出的 build.prop。
        val cases = listOf(
            Triple(mapOf("ro.mi.os.version.name" to "OS2.0", "ro.mi.os.version.incremental" to "OS2.0.204.0.VGPMIXM",
                "ro.miui.ui.version.name" to "V816"), "Redmi", "HyperOS 2.0.204.0.VGPMIXM"),
            Triple(mapOf("ro.mi.os.version.name" to "OS1.0", "ro.mi.os.version.incremental" to "23.9.28"), "Xiaomi", "HyperOS 1.0"),
            Triple(mapOf("ro.miui.ui.version.name" to "V140", "ro.build.version.incremental" to "V14.0.1.0.TJJCNXM"), "Xiaomi",
                "MIUI 14.0.1.0.TJJCNXM"),
            Triple(mapOf("ro.miui.ui.version.name" to "V125", "ro.build.version.incremental" to "V11.0.4.0.JOYUI"), "blackshark",
                "JOYUI 11.0.4.0"),
            Triple(mapOf("ro.build.ohos.devicetype" to "phone", "hw_sc.build.platform.version" to "4.2.0",
                "ro.build.version.emui" to "EmotionUI_14.2.0"), "HUAWEI", "HarmonyOS 4.2.0"),
            Triple(mapOf("ro.build.ohos.devicetype" to "phone", "ro.huawei.build.display.id" to "JKM-AL00 2.0.0.263(C00E260R4P3)"),
                "HUAWEI", "HarmonyOS 2.0.0.263"),
            Triple(mapOf("ro.build.version.emui" to "EmotionUI_11.0.1"), "HUAWEI", "EMUI 11.0.1"),
            Triple(mapOf("ro.build.version.magic" to "MagicOS_9.0.0"), "HONOR", "MagicOS 9.0.0"),
            Triple(mapOf("ro.build.version.magic" to "3.0.1"), "HONOR", "MagicUI 3.0.1"),
            Triple(mapOf("ro.build.version.oplusrom" to "V15.0.0"), "OPPO", "ColorOS 15.0.0"),
            Triple(mapOf("ro.build.version.oplusrom" to "V16.0.0"), "OnePlus", "ColorOS 16.0.0"),
            Triple(mapOf("ro.build.version.realmeui" to "V2.0", "ro.build.version.oplusrom" to "V11.2"), "realme", "realme UI 2.0"),
            Triple(mapOf("ro.vivo.os.build.display.id" to "OriginOS 5", "ro.vivo.os.name" to "Funtouch",
                "ro.vivo.product.version" to "PD2453_A_15.0.12.0.W10"), "vivo", "OriginOS 5 PD2453_A_15.0.12.0.W10"),
            Triple(mapOf("ro.vivo.os.build.display.id" to "Funtouch OS_10.5"), "vivo", "Funtouch OS 10.5"),
            Triple(mapOf("ro.build.version.oneui" to "60100"), "samsung", "One UI 6.1"),
            Triple(mapOf("ro.build.version.oneui" to "50101"), "samsung", "One UI 5.1.1"),
            Triple(mapOf("ro.build.display.id" to "Flyme 10.0.2.0A"), "meizu", "Flyme 10.0.2.0A"),
            Triple(mapOf("ro.com.zui.version" to "17.0",
                "ro.build.display.id" to "TB321FU_CN_OPEN_USER_Q00011.0_V_ZUXOS_1.1.10.138_ST_250626"), "Lenovo", "ZUXOS 1.1.10.138"),
            Triple(mapOf("ro.com.zui.version" to "15.0"), "motorola", "ZUI 15.0"),
            Triple(mapOf("ro.build.display.id" to "REDMAGICOS10.0.4_GB"), "nubia", "RedMagicOS 10.0.4"),
            Triple(mapOf("ro.build.display.id" to "RedMagicOS9.0.12_NX769J_V1A"), "nubia", "RedMagicOS 9.0.12"),
            Triple(mapOf("ro.build.display.id" to "MyOS12.0.14_A2121", "ro.build.MiFavor_version" to "12.0"), "ZTE", "MyOS 12.0.14"),
            // 验收用的 Redmi Note 7 刷的是 crDroid，build 号看不出是什么系统。
            Triple(mapOf("ro.crdroid.display.version" to "v13.1-20261110",
                "ro.build.display.id" to "CP2A.260605.016 release-keys"), "Xiaomi", "crDroid v13.1-20261110"),
            Triple(mapOf("ro.lineage.build.version" to "23.0", "ro.build.version.oplusrom" to "V15.0.0"), "OnePlus", "LineageOS 23.0"),
            Triple(mapOf("ro.lineage.display.version" to "23.0-20261120-NIGHTLY-lavender"), "Xiaomi",
                "LineageOS 23.0-20261120-NIGHTLY-lavender"),
            Triple(mapOf("ro.build.display.id" to "BP2A.250605.031"), "google", "BP2A.250605.031"),
        )
        for ((properties, brand, expected) in cases) assertEquals(properties.toString(), expected, romLabel(properties, brand))
        assertNull(romLabel(emptyMap<String, String>()))
    }

    @Test
    fun packageCarriesMetaLogAndOnlyTheFramesTheServerTakes() {
        val frames = folder.newFolder("run-frames")
        png(File(frames, "error-1.png"))
        png(File(frames, "error-2.png"), 640, 360)
        File(frames, "error-3.png").writeText("不是图片")
        File(frames, "frames.json").writeText(
            """[{"file":"error-1.png","message":"邮件失败","ocr":true},{"file":"error-2.png","message":"小图","ocr":true},""" +
                """{"file":"error-3.png","message":"坏图","ocr":false}]"""
        )
        val record = RunRecord("run-3", TaskId.ROUTINE, Privilege.SHIZUKU, GameClient.CN, 0, "v2026.12.2", "env", result = "task_failed")
        val source = sources(
            record, "[12:00:00 INFO TASK -] 当前账号 UID:100937547\n", readFeedbackFrames(frames),
            "[12:00:01 DEBUG DEVICE -] 诊断 100937547\n",
        )
        val directory = File(folder.root, "pending")
        val preview = reportFrameParts(source.frames)
        assertEquals(listOf("frame-1"), preview.map { it.first })
        assertTrue(preview.size < source.frames.size)
        val pkg = writeReportPackage(directory, "run-3", input(source))

        assertEquals(listOf("meta", "log", "frame-1"), pkg.files.keys.toList())
        val meta = Json.decode(pkg.files.getValue("meta").readText()) as Map<*, *>
        assertEquals(listOf("environment", "run", "settings", "frames"), meta.keys.toList())
        assertEquals("run-3", (meta["run"] as Map<*, *>)["id"])
        assertEquals("***", (((meta["settings"] as Map<*, *>)["supports"] as List<*>).single() as Map<*, *>)["owner"])
        assertEquals(listOf("error-1.png"), (meta["frames"] as List<*>).map { (it as Map<*, *>)["file"] })
        assertEquals(
            "[12:00:00 INFO TASK -] 当前账号 UID:***\n[12:00:01 INFO APP H] 诊断详情：调试记录，时间从本轮开始重新排起\n" +
                "[12:00:01 DEBUG DEVICE -] 诊断 *********\n",
            gunzip(pkg.files.getValue("log")),
        )
        val application = Json.decode(pkg.application.decodeToString()) as Map<*, *>
        assertEquals("run-3", application["run_id"])
        val parts = (application["parts"] as List<*>).map { it as Map<*, *> }
        assertEquals(listOf("meta", "log", "frame-1"), parts.map { it["name"] })
        for (part in parts) {
            val file = pkg.files.getValue(part["name"] as String)
            assertEquals(file.length(), part["size"])
            assertEquals(sha256Hex(file), part["sha256"])
        }
        // 重试时读回同一份字节；文件被动过就不能再用。
        assertEquals(pkg.application.toList(), loadReportPackage(directory)!!.application.toList())
        pkg.files.getValue("log").appendBytes(byteArrayOf(0))
        assertNull(loadReportPackage(directory))

        val withoutFrames = writeReportPackage(File(folder.root, "plain"), "run-3-2", input(source, frames = false))
        assertEquals(listOf("meta", "log"), withoutFrames.files.keys.toList())
        assertEquals(emptyList<Any>(), (Json.decode(withoutFrames.files.getValue("meta").readText()) as Map<*, *>)["frames"])
    }

    @Test
    fun retryKeepsBothPackagedFramesWhenOnlyOneCanStillBePreviewed() {
        val frames = folder.newFolder()
        png(File(frames, "error-1.png"))
        val second = png(File(frames, "error-2.png"))
        File(frames, "frames.json").writeText("""[{"file":"error-1.png"},{"file":"error-2.png"}]""")
        val original = sources(null, "test", readFeedbackFrames(frames))
        val directory = File(folder.root, "pending")
        val pkg = writeReportPackage(directory, "run-1", input(original))
        val now = System.currentTimeMillis()
        val pending = PendingReport("run-1", 1, true, "", now)
        assertTrue(pending.matches("run-1", true, "", now))
        assertFalse(pending.matches("run-1", false, "", now))
        assertFalse(pending.matches("run-1", true, "新说明", now))
        assertFalse(pending.matches("run-2", true, "", now))
        assertFalse(pending.matches("run-1", true, "", now + 20 * 60 * 60 * 1000L))

        assertTrue(second.delete())
        val preview = readFeedbackAttachments(frames)
        assertEquals(FeedbackFrameStatus.PARTIAL, preview.status)
        assertEquals(listOf("frame-1"), reportFrameParts(preview.frames).map { it.first })
        val selected = FeedbackFrameSelection(selected = true, hasPreview = true)
        assertTrue(FeedbackPreview(preview).showRetryNotice(pending, "run-1", selected, ""))
        val retry = checkNotNull(loadReportPackage(directory))
        assertEquals(pkg.application.toList(), retry.application.toList())
        assertEquals(listOf("meta", "log", "frame-1", "frame-2"), retry.files.keys.toList())
    }

    @Test
    fun largeLogsKeepTheTailUnderTheUploadLimit() {
        val random = Random(7)
        val text = (1..60_000).joinToString("") {
            "[12:00:00 INFO TASK -] 第 $it 行 ${java.lang.Long.toHexString(random.nextLong())}${java.lang.Long.toHexString(random.nextLong())}\n"
        }
        val record = RunRecord("run-4", TaskId.DAILY, Privilege.SHIZUKU, GameClient.CN, 0, "v2026.12.2", "env")
        val pkg = writeReportPackage(folder.newFolder(), "run-4", input(sources(record, text), code = null), maxPartBytes = 512L * 1024)
        val gz = pkg.files.getValue("log")
        assertTrue(gz.length() <= 512L * 1024)
        val log = gunzip(gz)
        assertTrue(log.startsWith("（前面 "))
        assertTrue(log.trimEnd().lines().last().startsWith("[12:00:00 INFO TASK -] 第 60000 行 "))
    }

    private class Call(val method: String, val path: String, val headers: Map<String, String>, val body: ByteArray)

    private fun serve(reply: (Call) -> Triple<Int, String, Map<String, String>>): Pair<HttpServer, MutableList<Call>> {
        val calls = Collections.synchronizedList(mutableListOf<Call>())
        val server = HttpServer.create(InetSocketAddress("127.0.0.1", 0), 0)
        server.createContext("/") { exchange ->
            val call = Call(
                exchange.requestMethod, exchange.requestURI.path,
                exchange.requestHeaders.entries.associate { it.key.lowercase() to it.value.first() },
                exchange.requestBody.readBytes(),
            )
            calls += call
            val (status, body, headers) = reply(call)
            for ((name, value) in headers) exchange.responseHeaders.add(name, value)
            val bytes = body.encodeToByteArray()
            exchange.sendResponseHeaders(status, if (bytes.isEmpty()) -1 else bytes.size.toLong())
            if (bytes.isNotEmpty()) exchange.responseBody.use { it.write(bytes) }
            exchange.close()
        }
        server.start()
        return server to calls
    }

    private fun samplePackage(): ReportPackage {
        val frames = folder.newFolder()
        png(File(frames, "error-1.png"))
        File(frames, "frames.json").writeText("""[{"file":"error-1.png","message":"画面","ocr":true}]""")
        val record = RunRecord("run-9", TaskId.ROUTINE, Privilege.SHIZUKU, GameClient.CN, 0, "v2026.12.2", "env", result = "task_failed")
        return writeReportPackage(folder.newFolder(), "run-9", input(sources(record, "[12:00:00 ERROR TASK -] 出错\n", readFeedbackFrames(frames))))
    }

    private val install = "a".repeat(32)
    private val secret = "b".repeat(64)

    @Test
    fun clientAppliesWithASignatureThenUploadsWhatTheServerAccepts() {
        val pkg = samplePackage()
        val token = "c".repeat(64)
        val (server, calls) = serve { call ->
            if (call.method == "POST") {
                Triple(
                    201,
                    """{"report_id":"A7K3F9QX","code":"A7K3-F9QX","status":"pending","upload_token":"$token",""" +
                        """"accept":["meta","log"],"frames_skipped":true,"max_part_bytes":3145728}""",
                    emptyMap(),
                )
            } else {
                Triple(204, "", emptyMap())
            }
        }
        try {
            val progress = mutableListOf<Pair<Int, Int>>()
            val sent = ReportClient("http://127.0.0.1:${server.address.port}/telemetry")
                .send(pkg, install, secret) { done, total -> progress += done to total } as ReportOutcome.Sent
            assertEquals("A7K3-F9QX", sent.code)
            assertTrue(sent.framesSkipped)
            assertEquals(
                listOf("POST /telemetry/report", "PUT /telemetry/report/A7K3F9QX/meta", "PUT /telemetry/report/A7K3F9QX/log"),
                calls.map { it.method + " " + it.path },
            )
            val apply = calls[0]
            assertEquals(pkg.application.toList(), apply.body.toList())
            assertEquals(install, apply.headers["x-m7a-install"])
            assertTrue(apply.headers.getValue("x-m7a-nonce").matches(Regex("[0-9a-f]{32}")))
            assertEquals(
                reportSignature(secret, apply.headers.getValue("x-m7a-timestamp"), apply.headers.getValue("x-m7a-nonce"), apply.body),
                apply.headers["x-m7a-signature"],
            )
            assertEquals("Bearer $token", calls[1].headers["authorization"])
            assertEquals("application/json", calls[1].headers["content-type"])
            assertEquals("application/gzip", calls[2].headers["content-type"])
            assertEquals(pkg.files.getValue("log").readBytes().toList(), calls[2].body.toList())
            assertEquals(listOf(0 to 2, 1 to 2), progress)
        } finally {
            server.stop(0)
        }
    }

    @Test
    fun clientRegistersOnceWhenTheServerDoesNotKnowTheInstallation() {
        val pkg = samplePackage()
        var applied = 0
        val (server, calls) = serve { call ->
            when (call.path) {
                "/telemetry/register" -> Triple(201, """{"status":"created"}""", emptyMap())
                else -> if (applied++ == 0) {
                    Triple(401, """{"error":"unknown_installation"}""", emptyMap())
                } else {
                    // 同一轮之前已经传完，服务端直接给原编号。
                    Triple(200, """{"report_id":"A7K3F9QX","code":"A7K3-F9QX","status":"complete","upload_token":null,"accept":[]}""", emptyMap())
                }
            }
        }
        try {
            val sent = ReportClient("http://127.0.0.1:${server.address.port}/telemetry").send(pkg, install, secret) as ReportOutcome.Sent
            assertEquals("A7K3-F9QX", sent.code)
            assertEquals(listOf("/telemetry/report", "/telemetry/register", "/telemetry/report"), calls.map { it.path })
            assertEquals(
                mapOf("uuid" to install, "secret" to secret, "client_platform" to "android"),
                Json.decode(calls[1].body.decodeToString()),
            )
            assertNotEquals(calls[0].headers["x-m7a-nonce"], calls[2].headers["x-m7a-nonce"])
        } finally {
            server.stop(0)
        }
    }

    @Test
    fun clientTellsTheUserWhatToDoWhenRejected() {
        val pkg = samplePackage()
        var reply = Triple(429, """{"error":"quota"}""", mapOf("Retry-After" to "7200"))
        val (server, _) = serve { reply }
        val base = "http://127.0.0.1:${server.address.port}/telemetry"
        try {
            fun send(clock: () -> Long = System::currentTimeMillis) =
                ReportClient(base, clock).send(pkg, install, secret) as ReportOutcome.Failed
            send().let {
                assertEquals(ReportProblem.LIMIT, it.problem)
                assertEquals(7200L, it.retryAfterSeconds)
            }
            reply = Triple(429, "", mapOf("Retry-After" to "60"))
            assertEquals(ReportProblem.BUSY, send().problem)
            reply = Triple(503, """{"error":"paused"}""", mapOf("Retry-After" to "3600"))
            assertEquals(ReportProblem.CLOSED, send().problem)
            reply = Triple(413, "<html>413</html>", emptyMap())
            send().let {
                assertEquals(ReportProblem.OTHER, it.problem)
                assertEquals("HTTP 413", it.detail)
            }
            // 签名错误时看服务端的 Date：手机时间差了两小时就提示校时间。
            reply = Triple(
                401, """{"error":"invalid_signature"}""",
                mapOf("Date" to DateTimeFormatter.RFC_1123_DATE_TIME.format(ZonedDateTime.now(ZoneOffset.UTC))),
            )
            assertEquals(ReportProblem.CLOCK, send { System.currentTimeMillis() + 7_200_000 }.problem)
            send().let {
                assertEquals(ReportProblem.OTHER, it.problem)
                assertEquals("invalid_signature", it.detail)
            }
        } finally {
            server.stop(0)
        }
        assertEquals(ReportProblem.NETWORK, (ReportClient(base).send(pkg, install, secret) as ReportOutcome.Failed).problem)
    }

    @Test
    fun historyRoundTripsAndSkipsBrokenRows() {
        val entries = listOf(ReportEntry("A7K3-F9QX", "run-1", TaskId.DAILY, 1_000), ReportEntry("Q2M8-7HZR", "run-0", null, 0))
        assertEquals(entries, decodeReportHistory(encodeReportHistory(entries)))
        assertEquals(emptyList<ReportEntry>(), decodeReportHistory("不是 JSON"))
        assertEquals(emptyList<ReportEntry>(), decodeReportHistory(null))
        assertEquals(
            listOf(ReportEntry("A", "r", null, 0)),
            decodeReportHistory("""[{"code":"A","record":"r","task":"GONE"},{"code":1},42]"""),
        )
    }

    @Test
    fun webViewCloudReportCarriesWebViewFieldsAndAllows1080pFrames() {
        val frames = folder.newFolder("wv-frames")
        png(File(frames, "error-1.png"), 1920, 1080)
        png(File(frames, "error-2.png"), 1280, 720)
        png(File(frames, "error-3.png"), 640, 360)
        File(frames, "frames.json").writeText(
            """[{"file":"error-1.png","message":"大厅报错","ocr":true},""" +
                """{"file":"error-2.png","message":"720p","ocr":true},""" +
                """{"file":"error-3.png","message":"非法尺寸","ocr":false}]"""
        )
        val wv = WebViewDiagnostics(
            provider = "com.android.webview",
            version = "101.0.4951.61",
            minVersion = 82,
            bridgeVersion = "2026.12.1",
            checkResult = "ready",
            firstConnectResult = "ok",
            lastLaunchResult = "webview_no_frame",
            lastLaunchErrorCode = "webview_no_frame",
        )
        val record = RunRecord(
            id = "wv-report-1",
            task = TaskId.DAILY,
            privilege = Privilege.SHIZUKU,
            client = GameClient.CLOUD,
            startedAt = 1_000,
            version = "v2026.12.12",
            environment = "v2026.12.12 · M2007J17C · Android 12（API 32）· 网页云游戏 · WebView com.android.webview 101.0.4951.61 · bridge 2026.12.1",
            finishedAt = 2_000,
            result = "webview_no_frame",
            failure = "云游戏串流未出画面",
            runMode = RunMode.WEBVIEW_CLOUD,
            webViewProvider = wv.provider,
            webViewVersion = wv.version,
            bridgeVersion = wv.bridgeVersion,
            webViewCheckResult = wv.checkResult,
            webViewFirstConnectResult = wv.firstConnectResult,
            webViewLastLaunchResult = wv.lastLaunchResult,
            webViewLastLaunchErrorCode = wv.lastLaunchErrorCode,
        )
        val src = sources(record, "[12:00:00 INFO APP -] 网页云游戏诊断\n", readFeedbackFrames(frames))
        // ADB 模式仍拒绝 1920×1080 截图，只放行 1280×720。
        val adbPkg = writeReportPackage(folder.newFolder(), "adb-check", input(src, code = "frame_timeout"))
        assertEquals(listOf("meta", "log", "frame-2"), adbPkg.files.keys.toList())

        // 网页云游戏模式同时放行 1920×1080 与 1280×720 截图，并携带全部 T6 诊断字段。
        val wvInput = ReportInput(
            src, true, "大厅测试上报", "webview_no_frame", Privilege.SHIZUKU, GameClient.CLOUD, "v2026.12.12",
            runMode = RunMode.WEBVIEW_CLOUD,
            webView = wv,
        )
        val pkg = writeReportPackage(folder.newFolder(), "wv-report-1", wvInput)
        assertEquals(listOf("meta", "log", "frame-1", "frame-2"), pkg.files.keys.toList())
        val app = Json.decode(pkg.application.decodeToString()) as Map<*, *>
        assertEquals("none", app["privilege"])
        assertEquals("webview_cloud", app["run_mode"])
        assertEquals("cloud", app["game_client"])
        assertEquals("com.android.webview", app["webview_provider"])
        assertEquals("101.0.4951.61", app["webview_version"])
        assertEquals("2026.12.1", app["bridge_version"])
        assertEquals("ready", app["webview_check_result"])
        assertEquals("ok", app["webview_first_connect_result"])
        assertEquals("webview_no_frame", app["webview_last_launch_result"])
        assertEquals("webview_no_frame", app["webview_last_launch_error_code"])
    }
}
