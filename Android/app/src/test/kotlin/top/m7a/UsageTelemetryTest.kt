package top.m7a

import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File

class UsageTelemetryTest {
    @Test
    fun everyErrorWithItsOwnCardIsCountedOnItsOwn() {
        // 首页有专门错误卡的错误码都要单独统计，否则在看板上全混进 other。
        val texts = File("src/main/kotlin/top/m7a/ui/Texts.kt").readText()
        val body = texts.substringAfter("internal fun errorInfo(").substringBefore("internal val commonErrors")
        val branch = Regex("""^\s+("[a-z0-9_]+"(?:,\s*"[a-z0-9_]+")*)\s*->""", RegexOption.MULTILINE)
        val codes = branch.findAll(body)
            .flatMap { match -> Regex("\"([a-z0-9_]+)\"").findAll(match.groupValues[1]).map { it.groupValues[1] } }
            .toSet()
        assertTrue("没认出错误卡：$codes", codes.size > 30 && "disconnected" in codes && "game_updating" in codes)
        assertEquals(emptySet<String>(), codes - reportedErrors)
    }

    @Test
    fun shizukuStoppingMidRunIsCountedApartFromOtherDisconnects() {
        assertEquals("shizuku_stopped", usageReason("disconnected", shizukuLost = true))
        assertEquals("disconnected", usageReason("disconnected", shizukuLost = false))
        // 只有断开才改记，其他结果照原样统计。
        assertEquals("game_start_timeout", usageReason("game_start_timeout", shizukuLost = true))
        assertTrue("shizuku_stopped" in reportedErrors)
    }

    @Test
    fun signatureMatchesServerCompactUtf8Payload() {
        val event = linkedMapOf(
            "event" to "task_complete",
            "uuid" to "a".repeat(32),
            "event_id" to "b".repeat(32),
            "timestamp" to "2026-11-15T00:00:00Z",
            "version" to "v2026.11.15-beta",
            "properties" to linkedMapOf(
                "client_platform" to "android", "device_model" to "机型/A",
                "task_id" to "daily", "outcome" to "success", "success" to true, "duration_seconds" to 4.2,
            ),
        )
        val body = signedUsageBatch(listOf(event), "c".repeat(32), "d".repeat(64)).decodeToString()
        val decoded = Json.decode(body) as Map<*, *>
        assertEquals(listOf(event), decoded["events"])
        assertEquals("c".repeat(32), decoded["batch_id"])
        assertEquals("3ce00112cc9200286838be9c0b328c2c85a253e7f31487aaed4c9e345e2d2c56", decoded["signature"])
    }
}
