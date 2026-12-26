package top.m7a

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class WebViewCapabilityTest {
    private class MemoryCapabilityStore : WebViewCapabilityStore {
        private val map = LinkedHashMap<String, String>()
        override fun getString(key: String): String? = map[key]
        override fun putString(key: String, value: String?) {
            if (value == null) map.remove(key) else map[key] = value
        }
        override fun clear() {
            map.clear()
        }
    }

    private fun fullProbePayload(overrides: Map<String, Any?> = emptyMap()): Map<String, Any?> {
        val base = linkedMapOf<String, Any?>(
            "ok" to true,
            "proxy" to true,
            "webSocket" to true,
            "rtcPeerConnection" to true,
            "rtcDataChannel" to true,
            "mediaStreamTrack" to true,
            "addTransceiver" to true,
            "h264Sdp" to true,
            "h265Sdp" to false,
            "dataChannelLoopback" to "ok",
            "canvas2d" to true,
            "videoDecoder" to true,
            "encodedStreams" to true,
            "elapsedMs" to 42L,
        )
        base.putAll(overrides)
        return base
    }

    @Test
    fun evaluateCapabilityProbeResultCoversReadyUnsupportedAndIndeterminate() {
        assertEquals(
            WebViewCheckStatus.READY to null,
            evaluateCapabilityProbeResult(fullProbePayload(), webMessageSupported = true),
        )
        assertEquals(
            WebViewCheckStatus.UNSUPPORTED to "web_message_listener_unsupported",
            evaluateCapabilityProbeResult(fullProbePayload(), webMessageSupported = false),
        )
        assertEquals(
            WebViewCheckStatus.UNSUPPORTED to "missing_proxy",
            evaluateCapabilityProbeResult(fullProbePayload(mapOf("proxy" to false)), webMessageSupported = true),
        )
        assertEquals(
            WebViewCheckStatus.UNSUPPORTED to "missing_websocket",
            evaluateCapabilityProbeResult(fullProbePayload(mapOf("webSocket" to false)), webMessageSupported = true),
        )
        assertEquals(
            WebViewCheckStatus.UNSUPPORTED to "missing_rtc_peer_connection",
            evaluateCapabilityProbeResult(fullProbePayload(mapOf("rtcPeerConnection" to false)), webMessageSupported = true),
        )
        assertEquals(
            WebViewCheckStatus.UNSUPPORTED to "missing_rtc_data_channel",
            evaluateCapabilityProbeResult(fullProbePayload(mapOf("rtcDataChannel" to false)), webMessageSupported = true),
        )
        assertEquals(
            WebViewCheckStatus.UNSUPPORTED to "missing_media_stream_track",
            evaluateCapabilityProbeResult(fullProbePayload(mapOf("mediaStreamTrack" to false)), webMessageSupported = true),
        )
        assertEquals(
            WebViewCheckStatus.UNSUPPORTED to "missing_add_transceiver",
            evaluateCapabilityProbeResult(fullProbePayload(mapOf("addTransceiver" to false)), webMessageSupported = true),
        )
        assertEquals(
            WebViewCheckStatus.UNSUPPORTED to "missing_h264_sdp",
            evaluateCapabilityProbeResult(fullProbePayload(mapOf("h264Sdp" to false)), webMessageSupported = true),
        )
        assertEquals(
            WebViewCheckStatus.UNSUPPORTED to "canvas2d_failed",
            evaluateCapabilityProbeResult(fullProbePayload(mapOf("canvas2d" to false)), webMessageSupported = true),
        )
        assertEquals(
            WebViewCheckStatus.UNSUPPORTED to "data_channel_loopback_failed",
            evaluateCapabilityProbeResult(fullProbePayload(mapOf("dataChannelLoopback" to "error")), webMessageSupported = true),
        )
        assertEquals(
            WebViewCheckStatus.INDETERMINATE to "data_channel_loopback_timeout",
            evaluateCapabilityProbeResult(fullProbePayload(mapOf("dataChannelLoopback" to "timeout")), webMessageSupported = true),
        )
        assertEquals(
            WebViewCheckStatus.INDETERMINATE to "probe_timeout",
            evaluateCapabilityProbeResult(mapOf("ok" to false, "reason" to "probe_timeout"), webMessageSupported = true),
        )
        assertEquals(
            WebViewCheckStatus.INDETERMINATE to "invalid_probe_payload",
            evaluateCapabilityProbeResult(null, webMessageSupported = true),
        )
    }

    @Test
    fun capabilityCacheInvalidatesWhenAnyOfTheFourKeyFieldsChanges() {
        val store = MemoryCapabilityStore()
        val cache = WebViewCapabilityCache(store, nowMs = { 1_700_000_000_000L })
        val key = WebViewCapabilityKey(
            provider = "com.android.webview",
            versionName = "101.0.4951.61",
            androidSdk = 32,
            checkVersion = 1,
        )
        cache.writeCheck(key, WebViewCheckStatus.READY, null, mapOf("h264Sdp" to true))

        val hit = cache.readCheck(key)
        assertNotNull(hit)
        assertEquals(WebViewCheckStatus.READY, hit!!.status)
        assertEquals(true, hit.probeDetails["h264Sdp"])

        // 任一维度变更即失效：提供方、版本、Android SDK、检查版本。
        assertNull(cache.readCheck(key.copy(provider = "com.google.android.webview")))
        assertNull(cache.readCheck(key.copy(versionName = "101.0.4951.62")))
        assertNull(cache.readCheck(key.copy(androidSdk = 33)))
        assertNull(cache.readCheck(key.copy(checkVersion = 2)))

        // INDETERMINATE 与 VERSION_TOO_LOW 不得覆盖或写入持久化确定态缓存。
        cache.writeCheck(key, WebViewCheckStatus.INDETERMINATE, "probe_timeout", emptyMap())
        assertEquals(WebViewCheckStatus.READY, cache.readCheck(key)?.status)
        cache.writeCheck(key, WebViewCheckStatus.VERSION_TOO_LOW, "version_too_low", emptyMap())
        assertEquals(WebViewCheckStatus.READY, cache.readCheck(key)?.status)

        // 显式写入 UNSUPPORTED 可缓存。
        cache.writeCheck(key, WebViewCheckStatus.UNSUPPORTED, "missing_h264_sdp", mapOf("h264Sdp" to false))
        val unsupported = cache.readCheck(key)
        assertNotNull(unsupported)
        assertEquals(WebViewCheckStatus.UNSUPPORTED, unsupported!!.status)
        assertEquals("missing_h264_sdp", unsupported.reason)
    }

    @Test
    fun raisingMinVersionBypassesReadyCacheAndReturnsVersionTooLow() {
        val store = MemoryCapabilityStore()
        val cache = WebViewCapabilityCache(store, nowMs = { 1_700_000_000_000L })
        val pkg = WebViewPackageInfo("com.android.webview", "101.0.4951.61", 101)
        val key = WebViewCapabilityKey("com.android.webview", "101.0.4951.61", 32, CAPABILITY_CHECK_VERSION)
        cache.writeCheck(key, WebViewCheckStatus.READY, null, mapOf("h264Sdp" to true))

        // 默认 minVersion=82 命中缓存 READY。
        val normal = evaluateQuickWebViewCheck(
            pkg = pkg,
            minVersion = 82,
            androidSdk = 32,
            webMessageSupported = true,
            cache = cache,
            force = false,
        )
        assertEquals(WebViewCheckStatus.READY, normal.status)
        assertTrue(normal.fromCache)

        // 临时调高 minVersion=120 必须直接返回 VERSION_TOO_LOW，不得误用旧缓存。
        val raised = evaluateQuickWebViewCheck(
            pkg = pkg,
            minVersion = 120,
            androidSdk = 32,
            webMessageSupported = true,
            cache = cache,
            force = false,
        )
        assertEquals(WebViewCheckStatus.VERSION_TOO_LOW, raised.status)
        assertFalse(raised.fromCache)
        assertEquals("version_too_low", raised.reason)

        // force=true 且版本达标时跳过缓存，返回 UNCHECKED 触发重新检测。
        val forced = evaluateQuickWebViewCheck(
            pkg = pkg,
            minVersion = 82,
            androidSdk = 32,
            webMessageSupported = true,
            cache = cache,
            force = true,
        )
        assertEquals(WebViewCheckStatus.UNCHECKED, forced.status)
        assertFalse(forced.fromCache)
    }

    @Test
    fun vendorShellVersionDoesNotFalseRejectHonorOrHuaweiAndRespectsCachedChromeMajor() {
        val store = MemoryCapabilityStore()
        val cache = WebViewCapabilityCache(store, nowMs = { 1_700_000_000_000L })
        val honorQuickPkg = WebViewPackageInfo("com.hihonor.webview", "1.0.2.300", majorVersion = null)
        val honorKey = WebViewCapabilityKey("com.hihonor.webview", "1.0.2.300", 34, CAPABILITY_CHECK_VERSION)

        // 1. 首次主线程快速检查：荣耀 1.0.2.300 尚未解析 UA，不得误报 VERSION_TOO_LOW，应返回 UNCHECKED 交由后台解析 UA 与探针。
        val firstQuick = evaluateQuickWebViewCheck(
            pkg = honorQuickPkg,
            minVersion = 82,
            androidSdk = 34,
            webMessageSupported = true,
            cache = cache,
            force = false,
        )
        assertEquals(WebViewCheckStatus.UNCHECKED, firstQuick.status)
        assertNull(firstQuick.majorVersion)
        assertNull(firstQuick.reason)

        // 2. 后台解析到真实 Chromium 116 并通过探针后写入缓存。
        val details = sanitizeProbeDetails(
            probe = fullProbePayload(mapOf("userAgent" to "Mozilla/5.0 Honor Chrome/116.0.5845.163")),
            webMessageSupported = true,
            docStartScriptSupported = true,
            arrayBufferSupported = true,
            chromeMajor = 116,
            chromeMajorProbed = true,
        )
        assertFalse(details.containsKey("userAgent"))
        assertEquals(116, details["chromeMajor"])
        assertEquals(true, details["chromeMajorProbed"])
        cache.writeCheck(honorKey, WebViewCheckStatus.READY, null, details, chromeMajor = 116)

        // 3. 下次主线程快速检查（尚未重新读 UA，pkg.majorVersion=null）：命中缓存并带回真实内核 116。
        val cachedHit = evaluateQuickWebViewCheck(
            pkg = honorQuickPkg,
            minVersion = 82,
            androidSdk = 34,
            webMessageSupported = true,
            cache = cache,
            force = false,
        )
        assertEquals(WebViewCheckStatus.READY, cachedHit.status)
        assertTrue(cachedHit.fromCache)
        assertEquals(116, cachedHit.majorVersion)

        // 4. 调高 minVersion=120 时，即使尚未读 UA 也依据缓存里的真实内核 116 立刻报 VERSION_TOO_LOW，不复用旧缓存。
        val raised = evaluateQuickWebViewCheck(
            pkg = honorQuickPkg,
            minVersion = 120,
            androidSdk = 34,
            webMessageSupported = true,
            cache = cache,
            force = false,
        )
        assertEquals(WebViewCheckStatus.VERSION_TOO_LOW, raised.status)
        assertFalse(raised.fromCache)
        assertEquals(116, raised.majorVersion)

        // 5. 强制重检（force=true）时忽略旧缓存，返回 UNCHECKED 重新读取 UA 与探测。
        val forced = evaluateQuickWebViewCheck(
            pkg = honorQuickPkg,
            minVersion = 120,
            androidSdk = 34,
            webMessageSupported = true,
            cache = cache,
            force = true,
        )
        assertEquals(WebViewCheckStatus.UNCHECKED, forced.status)
        assertFalse(forced.fromCache)

        // 6. 旧版遗留的厂商缓存（缺 chromeMajor 且缺 chromeMajorProbed）不直接放行，先返回 UNCHECKED 触发一次真实内核核验。
        val huaweiKey = WebViewCapabilityKey("com.huawei.webview", "114.0.5.302", 31, CAPABILITY_CHECK_VERSION)
        val huaweiPkg = WebViewPackageInfo("com.huawei.webview", "114.0.5.302", majorVersion = null)
        cache.writeCheck(huaweiKey, WebViewCheckStatus.READY, null, mapOf("h264Sdp" to true), chromeMajor = null)
        val legacyHuawei = evaluateQuickWebViewCheck(
            pkg = huaweiPkg,
            minVersion = 82,
            androidSdk = 31,
            webMessageSupported = true,
            cache = cache,
            force = false,
        )
        assertEquals(WebViewCheckStatus.UNCHECKED, legacyHuawei.status)

        // 7. 若后台已显式探测过（chromeMajorProbed=true）且 UA 仍无 Chrome/ 标记，可正常复用探针缓存，不反复重测。
        cache.writeCheck(
            huaweiKey,
            WebViewCheckStatus.READY,
            null,
            mapOf("h264Sdp" to true, "chromeMajorProbed" to true),
            chromeMajor = null,
        )
        val probedNoChrome = evaluateQuickWebViewCheck(
            pkg = huaweiPkg,
            minVersion = 82,
            androidSdk = 31,
            webMessageSupported = true,
            cache = cache,
            force = false,
        )
        assertEquals(WebViewCheckStatus.READY, probedNoChrome.status)
        assertTrue(probedNoChrome.fromCache)

        // 8. 系统完全拿不到 WebView 包时仍报 INDETERMINATE。
        val missing = evaluateQuickWebViewCheck(
            pkg = WebViewPackageInfo(null, null, null),
            minVersion = 82,
            androidSdk = 34,
            webMessageSupported = true,
            cache = cache,
            force = false,
        )
        assertEquals(WebViewCheckStatus.INDETERMINATE, missing.status)
        assertEquals("webview_package_unavailable", missing.reason)

        // 9. 探针终判：哪怕接口检测全过，只要解析出真实 Chromium 主版本 < minVersion 依然报 VERSION_TOO_LOW。
        assertEquals(
            WebViewCheckStatus.VERSION_TOO_LOW to "version_too_low",
            finalizeCapabilityProbeResult(resolvedMajor = 78, minVersion = 82, probe = fullProbePayload(), webMessageSupported = true),
        )
        assertEquals(
            WebViewCheckStatus.READY to null,
            finalizeCapabilityProbeResult(resolvedMajor = 116, minVersion = 82, probe = fullProbePayload(), webMessageSupported = true),
        )
        assertEquals(
            WebViewCheckStatus.READY to null,
            finalizeCapabilityProbeResult(resolvedMajor = null, minVersion = 82, probe = fullProbePayload(), webMessageSupported = true),
        )
    }

    @Test
    fun connectOutcomeTracksCompatibilityCodesAndPreservesVerifiedOk() {
        val store = MemoryCapabilityStore()
        val cache = WebViewCapabilityCache(store, nowMs = { 1_700_000_000_000L })
        val key = WebViewCapabilityKey("com.android.webview", "156.0.8078.47", 37, CAPABILITY_CHECK_VERSION)

        // 非兼容类错误（未登录、时长不足、用户停止）不写入首连确认结果。
        assertNull(cache.recordConnectOutcome(key, "webview_not_logged_in"))
        assertNull(cache.recordConnectOutcome(key, "cloud_time_exhausted"))
        assertNull(cache.recordConnectOutcome(key, "stopped"))
        assertNull(cache.readConnectOutcome(key))

        // 首次连接失败写入对应错误码。
        val fail1 = cache.recordConnectOutcome(key, "webview_no_frame")
        assertNotNull(fail1)
        assertEquals("webview_no_frame", fail1!!.firstResult)
        assertEquals("webview_no_frame", fail1.lastResult)

        // 随后首次连接成功更新为 ok。
        val ok = cache.recordConnectOutcome(key, "ok")
        assertNotNull(ok)
        assertEquals("ok", ok!!.firstResult)
        assertEquals("ok", ok.lastResult)

        // 已确认 ok 后，后续偶发网络超时不覆盖 firstResult，只更新 lastResult。
        val laterTimeout = cache.recordConnectOutcome(key, "webview_page_not_ready")
        assertNotNull(laterTimeout)
        assertEquals("ok", laterTimeout!!.firstResult)
        assertEquals("webview_page_not_ready", laterTimeout.lastResult)

        // 任一环境键变化后自动失效。
        assertNull(cache.readConnectOutcome(key.copy(versionName = "157.0.0.1")))
        assertNull(cache.readConnectOutcome(key.copy(androidSdk = 38)))
    }

    @Test
    fun launchOutcomeAndBridgeVersionAndDiagnosticsSummaryWorkWithoutPii() {
        assertEquals("2026.12.1", extractBridgeVersion("var BRIDGE_VERSION = '2026.12.1';"))
        assertEquals("2026.12.2-beta", extractBridgeVersion("const BRIDGE_VERSION=\"2026.12.2-beta\""))
        assertNull(extractBridgeVersion("no version here"))
        assertNull(extractBridgeVersion(null))

        val store = MemoryCapabilityStore()
        val cache = WebViewCapabilityCache(store, nowMs = { 1_700_000_000_000L })
        assertNull(cache.readLaunchOutcome())
        val failed = cache.recordLaunchOutcome("webview_no_frame", "webview_no_frame")
        assertNotNull(failed)
        assertEquals("webview_no_frame", cache.readLaunchOutcome()?.result)
        assertEquals("webview_no_frame", cache.readLaunchOutcome()?.errorCode)

        val ok = cache.recordLaunchOutcome("ok", null)
        assertNotNull(ok)
        assertEquals("ok", cache.readLaunchOutcome()?.result)
        assertNull(cache.readLaunchOutcome()?.errorCode)

        val diag = WebViewDiagnostics(
            provider = "com.android.webview",
            version = "156.0.8078.47",
            minVersion = 82,
            bridgeVersion = "2026.12.1",
            checkResult = "ready",
            firstConnectResult = "ok",
            lastLaunchResult = "webview_no_frame",
            lastLaunchErrorCode = "webview_no_frame",
        )
        val line = diag.toLogSummary("17", 37)
        assertTrue(line.contains("run_mode=webview_cloud"))
        assertTrue(line.contains("Android 17 (API 37)"))
        assertTrue(line.contains("webview_provider=com.android.webview"))
        assertTrue(line.contains("webview_version=156.0.8078.47"))
        assertTrue(line.contains("bridge_version=2026.12.1"))
        assertTrue(line.contains("check_result=ready"))
        assertTrue(line.contains("first_connect_result=ok"))
        assertTrue(line.contains("last_launch_result=webview_no_frame"))
        assertTrue(line.contains("last_launch_error_code=webview_no_frame"))
    }
}
