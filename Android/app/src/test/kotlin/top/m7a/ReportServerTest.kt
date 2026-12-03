package top.m7a

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Assume.assumeTrue
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import java.awt.image.BufferedImage
import java.io.File
import java.net.HttpURLConnection
import java.net.URI
import java.util.UUID
import javax.imageio.ImageIO

/**
 * 对着本机起的 telemetry_server 走一遍真实流程：注册、申请、上传、在看板接口里查到。
 * 只在设置了 M7A_REPORT_SERVER（如 http://127.0.0.1:8766/telemetry）时运行，看板 token 取 M7A_REPORT_TOKEN，默认 preview。
 */
class ReportServerTest {
    @get:Rule
    val folder = TemporaryFolder()

    private fun get(url: String, token: String): String {
        val connection = URI.create(url).toURL().openConnection() as HttpURLConnection
        connection.setRequestProperty("X-Telemetry-Token", token)
        try {
            return connection.inputStream.use { it.readBytes().decodeToString() }
        } finally {
            connection.disconnect()
        }
    }

    @Test
    fun aReportReachesTheServerAndShowsUpOnTheDashboard() {
        val base = System.getenv("M7A_REPORT_SERVER").orEmpty()
        assumeTrue("没有设置 M7A_REPORT_SERVER", base.isNotBlank())
        val token = System.getenv("M7A_REPORT_TOKEN") ?: "preview"

        val frames = folder.newFolder()
        ImageIO.write(BufferedImage(1280, 720, BufferedImage.TYPE_INT_RGB), "png", File(frames, "error-1.png"))
        File(frames, "frames.json").writeText("""[{"file":"error-1.png","message":"邮件失败","ocr":true}]""")
        val record = RunRecord(
            UUID.randomUUID().toString(), TaskId.ROUTINE, Privilege.SHIZUKU, GameClient.CN, 1_000, "v2026.12.2",
            "小助手 v2026.12.2 · Redmi Note 7", finishedAt = 2_000, result = "task_failed",
            steps = listOf(StepResult(StepId.REWARDS, "日常领奖", StepStatus.FAILED, "邮件失败：当前账号 UID:100937547")),
        )
        val sources = FeedbackSources(
            record, folder.newFile().apply { writeText("[12:00:00 INFO TASK -] 当前账号 UID:100937547\n") }, emptyList(),
            readFeedbackFrames(frames),
            linkedMapOf(
                "device" to linkedMapOf("manufacturer" to "Xiaomi", "brand" to "Redmi", "model" to "Redmi Note 7"),
                "system" to linkedMapOf("release" to "17", "sdk" to 37, "rom" to linkedMapOf("ro.lineage.build.version" to "23.0")),
            ),
            "{}",
        )
        val input = ReportInput(sources, true, "联调：卡在邮件", "task_failed", Privilege.SHIZUKU, GameClient.CN, "v2026.12.2")
        val pkg = writeReportPackage(folder.newFolder(), record.id, input)
        val install = UUID.randomUUID().toString().replace("-", "")
        val secret = install + install

        // 新安装服务端不认识，客户端先注册再申请。
        val client = ReportClient(base)
        val sent = client.send(pkg, install, secret) as ReportOutcome.Sent
        assertTrue(sent.code.matches(Regex("[0-9A-Z]{4}-[0-9A-Z]{4}")))
        // 同一轮再报一次，服务端认出来，给原编号，不再传文件。
        val uploads = mutableListOf<Int>()
        val again = client.send(pkg, install, secret) { _, total -> uploads += total } as ReportOutcome.Sent
        assertEquals(sent.code, again.code)
        assertEquals(emptyList<Int>(), uploads)

        val id = sent.code.replace("-", "")
        val detail = Json.decode(get("$base/api/reports/$id", token)) as Map<*, *>
        assertEquals(true, detail["complete"])
        assertEquals("2026.12.2", detail["app_version"])
        assertEquals("task_failed", detail["error_code"])
        assertEquals("rewards", detail["step_id"])
        assertEquals("邮件失败：当前账号 UID:***", detail["last_error"])
        assertEquals("联调：卡在邮件", detail["note"])
        assertEquals("Redmi Note 7", (detail["device"] as Map<*, *>)["model"])
        assertEquals("LineageOS 23.0", (detail["device"] as Map<*, *>)["rom"])
        assertEquals(if (sent.framesSkipped) 0L else 1L, detail["image_count"])
        val meta = detail["meta"] as Map<*, *>
        assertEquals(record.id, (meta["run"] as Map<*, *>)["id"])
        assertEquals(listOf("error-1.png"), (meta["frames"] as List<*>).map { (it as Map<*, *>)["file"] })
        val log = get("$base/api/reports/$id/files/log", token)
        assertTrue(log.contains("UID:***"))
        assertFalse(log.contains("100937547"))
    }
}
