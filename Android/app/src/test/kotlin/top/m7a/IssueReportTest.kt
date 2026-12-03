package top.m7a

import com.sun.net.httpserver.HttpServer
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNotEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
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
            "run-1", TaskId.ROUTINE, Privilege.SHIZUKU, GameClient.CLOUD, 1_000, "v2026.12.2", "小助手 v2026.12.2 · 测试机",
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
    fun romLabelsNameTheVendorSystem() {
        assertEquals(
            "HyperOS OS2.0.12.0.VNACNXM",
            romLabel(mapOf("ro.mi.os.version.incremental" to "OS2.0.12.0.VNACNXM", "ro.miui.ui.version.name" to "V816")),
        )
        assertEquals("MIUI V140", romLabel(mapOf("ro.miui.ui.version.name" to "V140")))
        assertEquals("ColorOS V15.0", romLabel(mapOf("ro.build.version.oplusrom" to "V15.0")))
        assertEquals("One UI 6.1", romLabel(mapOf("ro.build.version.oneui" to "60100")))
        assertEquals("LineageOS 23.0", romLabel(mapOf("ro.lineage.build.version" to "23.0", "ro.build.display.id" to "x")))
        assertEquals("LineageOS 23.0-20261120-NIGHTLY-lavender", romLabel(mapOf("ro.lineage.display.version" to "23.0-20261120-NIGHTLY-lavender")))
        // 验收用的 Redmi Note 7 刷的是 crDroid，build 号看不出是什么系统。
        assertEquals(
            "crDroid v13.1-20261110",
            romLabel(mapOf("ro.crdroid.display.version" to "v13.1-20261110", "ro.build.display.id" to "CP2A.260605.016 release-keys")),
        )
        assertEquals("AP4A.261105.001", romLabel(mapOf("ro.build.display.id" to "AP4A.261105.001")))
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
}
