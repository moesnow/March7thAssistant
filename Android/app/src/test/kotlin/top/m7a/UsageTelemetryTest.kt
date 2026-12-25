package top.m7a

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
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
        // 停下来等用户处理的不算出错，这一轮记成已停止，不发错误事件。
        val handOffs = HandOff.entries.map { it.code }.toSet()
        assertTrue(codes.containsAll(handOffs))
        assertEquals(emptySet<String>(), codes - reportedErrors - handOffs)
        assertEquals(emptySet<String>(), reportedErrors intersect handOffs)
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
    fun shizukuPromptMissingCarriesOnlyFixedCodesAndTheServiceVersion() {
        assertEquals(
            mapOf(
                "privilege" to "shizuku", "stage" to "preflight", "error_type" to "shizuku_prompt_missing",
                "shizuku_manager" to "shizuku_thedjchi", "shizuku_version" to "13.7.0-thedjchi", "prompt_result" to "timeout",
            ),
            shizukuPromptFields("shizuku_thedjchi", "13.7.0-thedjchi", "timeout"),
        )
        assertTrue("shizuku_prompt_missing" in reportedErrors)
        // 服务端只收 32 位以内的字母、数字和 ._+-；不合格式的版本不报，免得这条事件被记成清洗过的脏数据。
        assertFalse("shizuku_version" in shizukuPromptFields("stellar", "1.0 (beta)", "closed"))
        assertFalse("shizuku_version" in shizukuPromptFields("stellar", "1".repeat(33), "closed"))
        assertFalse("shizuku_version" in shizukuPromptFields("sui", null, "silent_denial"))
    }

    @Test
    fun everyPromptMissIsAResultTheServerAccepts() {
        // 和服务端 policy.py 的 SHIZUKU_PROMPT_RESULTS 一致，两边一起改。
        assertEquals(
            setOf("timeout", "closed", "silent_denial", "request_failed"),
            PromptMiss.entries.map { it.usage }.toSet(),
        )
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

    @Test
    fun webViewErrorCodesAndAnonymousTelemetryFieldsMatchServerPolicy() {
        val webViewCodes = setOf(
            "webview_version_low", "webview_unsupported", "webview_not_logged_in",
            "webview_page_not_ready", "webview_no_frame", "webview_frame_failed",
            "webview_input_unresponsive", "webview_disconnected", "webview_compatible_mode_required", "webview_render_failed",
            "webview_render_gone",
            "webview_bridge_mismatch", "webview_pause_timeout",
        )
        assertEquals(emptySet<String>(), webViewCodes - reportedErrors)

        val valid = WebViewDiagnostics(
            provider = "com.android.webview",
            version = "101.0.4951.61",
            bridgeVersion = "2026.12.1",
            checkResult = "ready",
            firstConnectResult = "ok",
        )
        assertEquals(
            mapOf(
                "webview_provider" to "com.android.webview",
                "webview_version" to "101.0.4951.61",
                "bridge_version" to "2026.12.1",
                "webview_check_result" to "ready",
                "webview_first_connect_result" to "ok",
            ),
            webviewTelemetryFields(valid),
        )

        // 不合格式或非白名单的值必须过滤掉，避免污染统计或触发服务端丢弃计数。
        val dirty = WebViewDiagnostics(
            provider = "bad provider with spaces!",
            version = "101 (beta)",
            bridgeVersion = "1".repeat(33),
            checkResult = "unknown_status",
            firstConnectResult = "webview_not_logged_in",
        )
        assertEquals(emptyMap<String, Any?>(), webviewTelemetryFields(dirty))

        val errFields = webViewCheckErrorFields("webview_version_low", valid.copy(checkResult = "version_too_low"))
        assertEquals("none", errFields["privilege"])
        assertEquals("webview_cloud", errFields["game_runtime"])
        assertEquals("cloud", errFields["game_client"])
        assertEquals("preflight", errFields["stage"])
        assertEquals("webview_version_low", errFields["error_type"])
        assertEquals("version_too_low", errFields["webview_check_result"])
    }
}
