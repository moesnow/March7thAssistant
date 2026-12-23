package top.m7a

import android.view.KeyEvent
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.IOException
import java.net.Socket
import java.nio.charset.StandardCharsets
import java.util.Base64
import java.util.concurrent.CompletableFuture

class WebCloudHostTest {
    @Test
    fun narrowHostLaysOutAWholePageThenShrinksIt() {
        // 竖屏首页的大画面：放得下整页，按 16:9 摆，不缩放。
        assertEquals(GameViewSize(996, 560, 1f), gameViewSize(996, 600, 525, aspect16x9 = true))
        // 小窗比整页所需宽度窄：按最小宽度排版，再缩到小窗大小。
        val small = gameViewSize(294, 165, 525, aspect16x9 = true)
        assertEquals(525, small.width)
        assertEquals(295, small.height)
        assertEquals(293f / 525f, small.scale, 0.0001f)
        // 登录页不按 16:9，也不缩放。
        assertEquals(GameViewSize(294, 600, 1f), gameViewSize(294, 600, 525, aspect16x9 = false))
    }

    @Test
    fun gameViewportPinsTheWholePageToTheWebViewWidth() {
        assertEquals("width=1920,height=1080", gameViewportContent(0, 2.625f))
        assertEquals(
            "width=1920,height=1080,initial-scale=0.197619,minimum-scale=0.197619,maximum-scale=0.197619",
            gameViewportContent(996, 2.625f),
        )
    }

    @Test
    fun navigationPolicyRestrictsInAppLoadingToOfficialAndAuthDomains() {
        val allowed = listOf(
            "https://sr.mihoyo.com/cloud/",
            "https://sr.mihoyo.com/cloud/m/#/",
            "https://user.mihoyo.com/single-page/cross-page.html?complete=1",
            "https://passport-api.mihoyogift.com/account/ma-cn-session/web/crossLogin",
            "https://webstatic.mihoyo.com/mihoyo/common/accountSystemFE/index.html",
            "https://miyoushe.com/",
            "https://bbs.miyoushe.com/sr/",
            "https://api.geetest.com/get.php",
            "https://turing.captcha.gtimg.com/1/TCaptcha.js",
            "https://captcha.qq.com/verify",
            "about:blank",
        )
        for (url in allowed) {
            assertEquals(url, NavigationPolicy.ALLOW_IN_WEBVIEW, classifyNavigationUrl(url))
        }

        val external = listOf(
            "https://example.com/",
            "https://evil-mihoyo.com/cloud/",
            "https://sr.mihoyo.com.evil.org/cloud/",
            "http://github.com/moesnow/March7thAssistant",
        )
        for (url in external) {
            assertEquals(url, NavigationPolicy.OPEN_EXTERNAL_BROWSER, classifyNavigationUrl(url))
        }

        val blocked = listOf(
            null,
            "",
            "   ",
            "javascript:alert(1)",
            "file:///data/data/top.m7a/files/token",
            "content://top.m7a.feedback/a.zip",
            "intent://scan/#Intent;end",
            "miyoushe://open",
            "tel:10086",
        )
        for (url in blocked) {
            assertEquals(url.toString(), NavigationPolicy.BLOCK, classifyNavigationUrl(url))
        }
    }

    @Test
    fun officialCloudHostMatchesOnlyHttpsSrMihoyo() {
        assertTrue(isOfficialCloudHost("https://sr.mihoyo.com/cloud/"))
        assertTrue(isOfficialCloudHost("https://sr.mihoyo.com/cloud/m/#/"))
        assertFalse(isOfficialCloudHost("http://sr.mihoyo.com/cloud/"))
        assertFalse(isOfficialCloudHost("https://user.mihoyo.com/"))
        assertFalse(isOfficialCloudHost("https://sr.mihoyo.com.evil.com/cloud/"))
        assertFalse(isOfficialCloudHost("about:blank"))
    }

    @Test
    fun webViewVersionParsingAndCompatibilityEvaluation() {
        assertEquals(156, parseWebViewMajorVersion("156.0.8078.47"))
        assertEquals(82, parseWebViewMajorVersion("82.0.4068.5"))
        assertEquals(1, parseWebViewMajorVersion("1.0.2.300"))
        assertNull(parseWebViewMajorVersion(null))
        assertNull(parseWebViewMajorVersion(""))
        assertNull(parseWebViewMajorVersion("unknown"))

        // User-Agent 中的真实 Chromium 版本解析（忽略固定值 AppleWebKit/537.36）。
        val honorUa = "Mozilla/5.0 (Linux; Android 14; PGT-AN10 Build/HONORPGT-AN10; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/116.0.5845.163 Mobile Safari/537.36"
        val huaweiUa = "Mozilla/5.0 (Linux; Android 12; ELS-AN00 Build/HUAWEIELS-AN00; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/99.0.4844.88 Mobile Safari/537.36"
        val oldVendorUa = "Mozilla/5.0 (Linux; Android 10; K; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Chrome/78.0.3904.108 Mobile Safari/537.36"
        val webkitOnlyUa = "Mozilla/5.0 (Linux; Android 14; wv) AppleWebKit/537.36 (KHTML, like Gecko) Version/4.0 Mobile Safari/537.36"
        assertEquals(116, parseChromeMajorFromUserAgent(honorUa))
        assertEquals(99, parseChromeMajorFromUserAgent(huaweiUa))
        assertEquals(78, parseChromeMajorFromUserAgent(oldVendorUa))
        assertNull(parseChromeMajorFromUserAgent(webkitOnlyUa))
        assertNull(parseChromeMajorFromUserAgent("Mozilla/5.0 Chrome/1.0.2.300 Safari/537.36"))
        assertNull(parseChromeMajorFromUserAgent("Mozilla/5.0 HeadlessChrome/120.0.0.0 Safari/537.36"))
        assertNull(parseChromeMajorFromUserAgent(null))

        // 荣耀、华为及常见国内厂商定制 WebView：壳版本号（1.0.2.300 / 14.0.0.331 / 114.0.5.302）绝不当作 Chromium 主版本，以 UA 为准。
        assertNull(resolveWebViewMajorVersion("com.hihonor.webview", "1.0.2.300", null))
        assertEquals(116, resolveWebViewMajorVersion("com.hihonor.webview", "1.0.2.300", honorUa))
        assertNull(resolveWebViewMajorVersion("com.huawei.webview", "14.0.0.331", null))
        assertEquals(99, resolveWebViewMajorVersion("com.huawei.webview", "14.0.0.331", huaweiUa))
        assertNull(resolveWebViewMajorVersion("com.huawei.webview", "114.0.5.302", null))
        assertEquals(78, resolveWebViewMajorVersion("com.huawei.webview", "114.0.5.302", oldVendorUa))
        for (vendorPkg in listOf("com.heytap.webview", "com.coloros.webview", "com.vivo.webview", "com.miui.webview", "com.sec.android.webview")) {
            assertNull(vendorPkg, resolveWebViewMajorVersion(vendorPkg, "1.0.0", null))
            assertEquals(vendorPkg, 116, resolveWebViewMajorVersion(vendorPkg, "1.0.0", honorUa))
        }

        // 标准包名在无 UA 时回退 versionName 首段；若被 ROM 改写成系统号（< 37）则不误信。
        assertEquals(135, resolveWebViewMajorVersion("com.google.android.webview", "135.0.7049.111", null))
        assertEquals(101, resolveWebViewMajorVersion("com.android.webview", "101.0.4951.61", null))
        assertEquals(120, resolveWebViewMajorVersion("com.android.chrome", "120.0.6099.144", null))
        assertNull(resolveWebViewMajorVersion("com.android.webview", "14.0.1", null))
        assertEquals(116, resolveWebViewMajorVersion("com.android.webview", "14.0.1", honorUa))

        assertEquals(
            WebViewCheckStatus.READY,
            evaluateWebViewCompatibility("156.0.8078.47", 82, webMessageSupported = true),
        )
        assertEquals(
            WebViewCheckStatus.READY,
            evaluateWebViewCompatibility("82.0.4068.5", 82, webMessageSupported = true),
        )
        assertEquals(
            WebViewCheckStatus.VERSION_TOO_LOW,
            evaluateWebViewCompatibility("81.0.4044.138", 82, webMessageSupported = true),
        )
        assertEquals(
            WebViewCheckStatus.UNSUPPORTED,
            evaluateWebViewCompatibility("120.0.6099.144", 82, webMessageSupported = false),
        )
        assertEquals(
            WebViewCheckStatus.INDETERMINATE,
            evaluateWebViewCompatibility(null, 82, webMessageSupported = true),
        )
        assertEquals(
            WebViewCheckStatus.INDETERMINATE,
            evaluateWebViewCompatibility("1.0.2.300", 82, webMessageSupported = true, provider = "com.hihonor.webview"),
        )
        assertEquals(
            WebViewCheckStatus.READY,
            evaluateWebViewCompatibility("1.0.2.300", 82, webMessageSupported = true, provider = "com.hihonor.webview", userAgent = honorUa),
        )
        assertEquals(
            WebViewCheckStatus.VERSION_TOO_LOW,
            evaluateWebViewCompatibility("1.0.2.300", 82, webMessageSupported = true, provider = "com.hihonor.webview", userAgent = oldVendorUa),
        )
    }

    @Test
    fun userAgentsMatchDesktopAndMobileViewportModes() {
        val pc = uaForViewportMode(WebCloudHost.MODE_GAME_1080, 156)
        assertTrue(pc.contains("Windows NT"))
        assertTrue(pc.contains("Chrome/156.0.0.0"))
        assertFalse(pc.contains("Mobile"))

        val mobile = uaForViewportMode(WebCloudHost.MODE_LOGIN_PORTRAIT, 156)
        assertTrue(mobile.contains("Android"))
        assertTrue(mobile.contains("Mobile"))
        assertTrue(mobile.contains("Chrome/156.0.0.0"))

        val fallback = uaForViewportMode(WebCloudHost.MODE_GAME_1080, null)
        assertTrue(fallback.contains("Chrome/131.0.0.0"))

        assertEquals(WebCloudHost.OFFICIAL_URL, defaultUrlForViewportMode(WebCloudHost.MODE_GAME_1080))
        assertEquals(WebCloudHost.OFFICIAL_MOBILE_URL, defaultUrlForViewportMode(WebCloudHost.MODE_LOGIN_PORTRAIT))
    }

    @Test
    fun keyMappingAndCropValidation() {
        assertEquals(KeyEvent.KEYCODE_ESCAPE, keyCodeForName("esc"))
        assertEquals(KeyEvent.KEYCODE_ESCAPE, keyCodeForName("Escape"))
        assertEquals(KeyEvent.KEYCODE_SPACE, keyCodeForName("space"))
        assertEquals(KeyEvent.KEYCODE_ENTER, keyCodeForName("enter"))
        assertEquals(KeyEvent.KEYCODE_W, keyCodeForName("w"))
        assertEquals(KeyEvent.KEYCODE_1, keyCodeForName("1"))
        assertEquals(KeyEvent.KEYCODE_F4, keyCodeForName("F4"))
        assertNull(keyCodeForName("unsupported_key_xyz"))
        assertNull(keyCodeForName(""))

        val clamped = normalizeCrop(-0.2, 0.25, 2.0, 0.5)
        assertNotNull(clamped)
        assertEquals(0.0, clamped!![0], 1e-6)
        assertEquals(0.25, clamped[1], 1e-6)
        assertEquals(1.0, clamped[2], 1e-6)
        assertEquals(0.5, clamped[3], 1e-6)

        assertNull(normalizeCrop(0.0, 0.0, 0.0, 1.0))
        assertNull(normalizeCrop(Double.NaN, 0.0, 1.0, 1.0))
    }

    @Test
    fun scanCodeAndMetaStateSupportAltClickAndModifierKeys() {
        assertEquals(KeyEvent.KEYCODE_ALT_LEFT, keyCodeForName("alt"))
        assertEquals(KeyEvent.KEYCODE_ALT_RIGHT, keyCodeForName("altright"))
        assertEquals(KeyEvent.KEYCODE_SHIFT_LEFT, keyCodeForName("shift"))
        assertEquals(KeyEvent.KEYCODE_CTRL_LEFT, keyCodeForName("ctrl"))

        // 关键 Linux evdev 扫描码（保证 WebView 正确生成 KeyboardEvent.code 与 location）。
        assertEquals(56, scanCodeForKeyCode(KeyEvent.KEYCODE_ALT_LEFT))
        assertEquals(100, scanCodeForKeyCode(KeyEvent.KEYCODE_ALT_RIGHT))
        assertEquals(42, scanCodeForKeyCode(KeyEvent.KEYCODE_SHIFT_LEFT))
        assertEquals(54, scanCodeForKeyCode(KeyEvent.KEYCODE_SHIFT_RIGHT))
        assertEquals(29, scanCodeForKeyCode(KeyEvent.KEYCODE_CTRL_LEFT))
        assertEquals(97, scanCodeForKeyCode(KeyEvent.KEYCODE_CTRL_RIGHT))
        assertEquals(1, scanCodeForKeyCode(KeyEvent.KEYCODE_ESCAPE))
        assertEquals(17, scanCodeForKeyCode(KeyEvent.KEYCODE_W))
        assertEquals(33, scanCodeForKeyCode(KeyEvent.KEYCODE_F))
        assertEquals(62, scanCodeForKeyCode(KeyEvent.KEYCODE_F4))
        assertEquals(88, scanCodeForKeyCode(KeyEvent.KEYCODE_F12))
        assertEquals(0, scanCodeForKeyCode(KeyEvent.KEYCODE_UNKNOWN))

        assertEquals(0, metaStateForHeldKeys(emptySet()))
        assertEquals(
            KeyEvent.META_ALT_ON or KeyEvent.META_ALT_LEFT_ON,
            metaStateForHeldKeys(setOf(KeyEvent.KEYCODE_ALT_LEFT)),
        )
        assertEquals(
            KeyEvent.META_SHIFT_ON or KeyEvent.META_SHIFT_LEFT_ON or KeyEvent.META_CTRL_ON or KeyEvent.META_CTRL_RIGHT_ON,
            metaStateForHeldKeys(setOf(KeyEvent.KEYCODE_SHIFT_LEFT, KeyEvent.KEYCODE_CTRL_RIGHT)),
        )
    }

    @Test
    fun frameChannelCoordinatorHandlesArrayBufferStringFramesAndErrors() {
        val coordinator = FrameChannelCoordinator()

        // 1. 两段式 RGBA ArrayBuffer（TYPE_STRING meta + TYPE_ARRAY_BUFFER bytes）。
        val abFuture = CompletableFuture<WebFrameResult>()
        coordinator.register(1L, startedNs = 1_000_000L, generation = 1, future = abFuture)
        coordinator.onStringMessage(
            """{"reqId":1,"ok":true,"format":"rgba","width":2,"height":2,"sourceWidth":1920,"sourceHeight":1080,"frameSeq":7}""",
            nowNs = 5_000_000L,
        )
        assertFalse(abFuture.isDone)
        val rgba = ByteArray(16) { it.toByte() }
        coordinator.onArrayBufferMessage(rgba, nowNs = 15_000_000L)
        assertTrue(abFuture.isDone)
        val abRes = abFuture.get()
        assertTrue(abRes.ok)
        assertEquals("rgba", abRes.format)
        assertEquals(2, abRes.width)
        assertEquals(2, abRes.height)
        assertEquals(1920, abRes.sourceWidth)
        assertEquals(1080, abRes.sourceHeight)
        assertEquals(7L, abRes.frameSeq)
        assertEquals(14L, abRes.elapsedMs)
        assertArrayEquals(rgba, abRes.bytes)
        assertEquals(0, coordinator.pendingCount)

        // 2. RGBA 字节长度不匹配时明确报错。
        val badAbFuture = CompletableFuture<WebFrameResult>()
        coordinator.register(2L, startedNs = 0L, generation = 1, future = badAbFuture)
        coordinator.onStringMessage("""{"reqId":2,"ok":true,"format":"rgba","width":2,"height":2}""", nowNs = 1_000_000L)
        coordinator.onArrayBufferMessage(ByteArray(4), nowNs = 2_000_000L)
        assertFalse(badAbFuture.get().ok)
        assertEquals("webview_frame_failed", badAbFuture.get().errorCode)
        assertEquals(0, coordinator.pendingCount)

        // 3. 字符串通道 JPEG Base64 降级帧。
        val jpegBytes = byteArrayOf(0xFF.toByte(), 0xD8.toByte(), 0xFF.toByte(), 0xD9.toByte())
        val dataUrl = "data:image/jpeg;base64," + Base64.getEncoder().encodeToString(jpegBytes)
        val strFuture = CompletableFuture<WebFrameResult>()
        coordinator.register(3L, startedNs = 0L, generation = 1, future = strFuture)
        coordinator.onStringMessage(
            Json.encode(
                linkedMapOf(
                    "reqId" to 3L, "ok" to true, "format" to "jpeg",
                    "width" to 640, "height" to 360, "sourceWidth" to 1920, "sourceHeight" to 1080,
                    "frameSeq" to 8L, "dataUrl" to dataUrl,
                )
            ),
            nowNs = 20_000_000L,
        )
        val strRes = strFuture.get()
        assertTrue(strRes.ok)
        assertEquals("jpeg", strRes.format)
        assertArrayEquals(jpegBytes, strRes.bytes)
        assertEquals(0, coordinator.pendingCount)

        // 4. 失败回执直接完成并返回指定错误码。
        val errFuture = CompletableFuture<WebFrameResult>()
        coordinator.register(4L, startedNs = 0L, generation = 1, future = errFuture)
        coordinator.onStringMessage(
            """{"reqId":4,"ok":false,"errorCode":"webview_no_frame","error":"video readyState < 2"}""",
            nowNs = 5_000_000L,
        )
        val errRes = errFuture.get()
        assertFalse(errRes.ok)
        assertEquals("webview_no_frame", errRes.errorCode)
        assertEquals(0, coordinator.pendingCount)

        // 5. 渲染进程退出时 failAll 立即释放并清空全部等待请求。
        val goneFuture = CompletableFuture<WebFrameResult>()
        coordinator.register(5L, startedNs = 0L, generation = 1, future = goneFuture)
        assertEquals(1, coordinator.pendingCount)
        coordinator.failAll("webview_render_gone", "renderer crashed")
        assertFalse(goneFuture.get().ok)
        assertEquals("webview_render_gone", goneFuture.get().errorCode)
        assertEquals(0, coordinator.pendingCount)
    }

    @Test
    fun frameChannelCoordinatorDiscardsStaleBinaryFramesWithoutMisalignment() {
        val coordinator = FrameChannelCoordinator()

        // 场景 A：req 1 收到元信息后超时注销，req 2 入队；随后 req 1 的陈旧 ArrayBuffer 到达应被丢弃，不串帧给 req 2。
        val f1 = CompletableFuture<WebFrameResult>()
        coordinator.register(10L, startedNs = 0L, generation = 1, future = f1)
        coordinator.onStringMessage("""{"reqId":10,"ok":true,"format":"rgba","width":1,"height":1,"frameSeq":1}""", nowNs = 1_000_000L)
        coordinator.unregister(10L)

        val f2 = CompletableFuture<WebFrameResult>()
        coordinator.register(11L, startedNs = 2_000_000L, generation = 1, future = f2)
        coordinator.onStringMessage("""{"reqId":11,"ok":true,"format":"rgba","width":1,"height":1,"frameSeq":2}""", nowNs = 3_000_000L)

        val staleBytes = byteArrayOf(1, 2, 3, 4)
        val freshBytes = byteArrayOf(9, 8, 7, 6)
        coordinator.onArrayBufferMessage(staleBytes, nowNs = 4_000_000L)
        assertFalse("陈旧二进制帧不得误配给 req 2", f2.isDone)
        coordinator.onArrayBufferMessage(freshBytes, nowNs = 5_000_000L)
        assertTrue(f2.isDone)
        assertTrue(f2.get().ok)
        assertEquals(2L, f2.get().frameSeq)
        assertArrayEquals(freshBytes, f2.get().bytes)
        assertEquals(0, coordinator.pendingCount)

        // 场景 B：req 3 在其元信息到达前已超时注销；元信息到达时仍须入队占位，随后陈旧 ArrayBuffer 被精准丢弃。
        val f3 = CompletableFuture<WebFrameResult>()
        coordinator.register(12L, startedNs = 0L, generation = 1, future = f3)
        coordinator.unregister(12L)
        coordinator.onStringMessage("""{"reqId":12,"ok":true,"format":"rgba","width":1,"height":1,"frameSeq":3}""", nowNs = 1_000_000L)

        val f4 = CompletableFuture<WebFrameResult>()
        coordinator.register(13L, startedNs = 2_000_000L, generation = 1, future = f4)
        coordinator.onStringMessage("""{"reqId":13,"ok":true,"format":"rgba","width":1,"height":1,"frameSeq":4}""", nowNs = 3_000_000L)

        coordinator.onArrayBufferMessage(byteArrayOf(0, 0, 0, 0), nowNs = 4_000_000L)
        assertFalse("注销早于元信息的陈旧帧同样不得串给 req 4", f4.isDone)
        val f4Bytes = byteArrayOf(5, 5, 5, 5)
        coordinator.onArrayBufferMessage(f4Bytes, nowNs = 5_000_000L)
        assertTrue(f4.isDone)
        assertArrayEquals(f4Bytes, f4.get().bytes)
        assertEquals(0, coordinator.pendingCount)
    }

    @Test
    fun evalScriptSanitizerStripsTrailingSemicolonsPreservingInnerOnes() {
        assertEquals("m7cloud.probe()", sanitizeEvalExpression("m7cloud.probe();"))
        assertEquals("m7cloud.probe()", sanitizeEvalExpression("  m7cloud.probe();;; \n"))
        assertEquals("(() => { return 1; })()", sanitizeEvalExpression("(() => { return 1; })();"))
        assertEquals("", sanitizeEvalExpression("  ;;;  "))
    }

    @Test
    fun probeHelpersDetectDisconnectAndLoginStates() {
        // 未进入游戏（大厅、未登录、未加载播放器）均判定为已断开，避免 exitCloudGame 误触发 stopGame。
        assertTrue(isProbeDisconnected("""{"ok":true,"entryState":"signed_in_lobby","player":{"connected":false,"started":false,"pcEventLayer":false}}"""))
        assertTrue(isProbeDisconnected("""{"ok":true,"entryState":"lobby","player":{"connected":null,"started":null,"pcEventLayer":false}}"""))
        assertTrue(isProbeDisconnected("""{"ok":true,"entryState":"login","player":{"connected":false,"started":false,"pcEventLayer":false}}"""))
        assertTrue(isProbeDisconnected("""{"ok":true,"connected":false,"started":false}"""))
        assertFalse(isProbeDisconnected("""{"ok":true,"entryState":"game_running","player":{"connected":true,"started":true,"pcEventLayer":true}}"""))
        assertFalse(isProbeDisconnected("""{"ok":true,"entryState":"game_loading","player":{"connected":false,"started":false,"pcEventLayer":false}}"""))
        assertFalse(isProbeDisconnected("""{"ok":true,"entryState":"in_queue","queue":{"queuing":true},"player":{"connected":false,"started":false,"pcEventLayer":false}}"""))
        assertFalse(isProbeDisconnected("""{"ok":true,"entryState":null,"queue":{"queuing":true},"player":{"connected":false,"started":false,"pcEventLayer":false}}"""))
        assertFalse(isProbeDisconnected("""{"ok":true,"entryState":"signed_in_lobby","player":{"connected":false,"started":true,"pcEventLayer":false}}"""))
        assertFalse(isProbeDisconnected("""{"ok":false,"code":"webview_bridge_mismatch"}"""))

        assertTrue(isProbeQueuing("""{"ok":true,"entryState":"in_queue","queue":{"queuing":true}}"""))
        assertTrue(isProbeQueuing("""{"ok":true,"entryState":"in_queue","queue":{"queuing":false}}"""))
        assertTrue(isProbeQueuing("""{"ok":true,"entryState":null,"queue":{"queuing":true}}"""))
        assertFalse(isProbeQueuing("""{"ok":true,"entryState":"signed_in_lobby","queue":{"queuing":false}}"""))
        assertFalse(isProbeQueuing("""{"ok":false,"entryState":"in_queue"}"""))

        assertEquals(true, isProbeLoggedIn("""{"ok":true,"loggedIn":true,"entryState":"signed_in_lobby"}"""))
        assertEquals(false, isProbeLoggedIn("""{"ok":true,"loggedIn":false,"entryState":"login"}"""))
        assertEquals(true, isProbeLoggedIn("""{"ok":true,"entryState":"signed_in_lobby"}"""))
        assertNull(isProbeLoggedIn("""{"ok":false}"""))
    }

    @Test
    fun compatStreamReaderRespectsLimitsWithoutApi33Apis() {
        val data = "hello webcloud".toByteArray(StandardCharsets.UTF_8)
        assertArrayEquals(data, readStreamBytesCompat(ByteArrayInputStream(data)))
        assertTrue(runCatching { readStreamBytesCompat(ByteArrayInputStream(data), maxBytes = 4) }.isFailure)
    }

    @Test
    fun taskStatePausedIsBusyAndModeSwitchNormalizesTaskAndErrors() {
        val paused = TaskState(
            phase = TaskPhase.PAUSED,
            pauseReason = PauseReason.SCREEN_LOCKED,
            webStreamDimmed = true,
        )
        assertTrue(paused.busy)
        val finished = paused.withRunResult("webview_pause_timeout", cleanupUnconfirmed = false, summary = null)
        assertEquals(TaskPhase.FAILED, finished.phase)
        assertEquals("webview_pause_timeout", finished.errorCode)
        assertEquals(PauseReason.NONE, finished.pauseReason)
        assertFalse(finished.webStreamDimmed)

        // 切换到 WEBVIEW_CLOUD 时保留 REDEEM 并清除过时的本地客户端缺失错误；切回 ADB 时不支持的 PC 任务切回 ROUTINE。
        val failedAdb = TaskState(
            task = TaskId.REDEEM,
            phase = TaskPhase.FAILED,
            errorCode = "game_not_installed",
            config = TaskConfig(runMode = RunMode.ADB),
        )
        val switched = failedAdb.withUpdatedConfig(failedAdb.config.copy(runMode = RunMode.WEBVIEW_CLOUD))
        assertEquals(TaskId.REDEEM, switched.task)
        assertEquals(TaskPhase.IDLE, switched.phase)
        assertNull(switched.errorCode)

        val pcOnlyWeb = TaskState(
            task = TaskId.UNKNOWABLE,
            phase = TaskPhase.FAILED,
            errorCode = "webview_disconnected",
            config = TaskConfig(runMode = RunMode.WEBVIEW_CLOUD),
        )
        val backToAdb = pcOnlyWeb.withUpdatedConfig(pcOnlyWeb.config.copy(runMode = RunMode.ADB))
        assertEquals(TaskId.ROUTINE, backToAdb.task)
        assertEquals(TaskPhase.IDLE, backToAdb.phase)
        assertNull(backToAdb.errorCode)

        // 强制中止错误码优先级高于 cancelled 导致的 stopped。
        assertEquals("webview_pause_timeout", resolveFinalWebCloudResult("stopped", "webview_pause_timeout", cancelled = true))
        assertEquals("webview_render_gone", resolveFinalWebCloudResult("runtime_error", "webview_render_gone", cancelled = true))
        assertEquals("stopped", resolveFinalWebCloudResult("runtime_error", null, cancelled = true))
        assertEquals("success", resolveFinalWebCloudResult("success", null, cancelled = false))

        // 恢复放行前必须同时满足前台可见、未锁屏且恢复检查未被中途打断。
        assertNull(pendingPauseReasonOnResume(appVisible = true, keyguardLocked = false, interruptedDuringResume = false, currentReason = PauseReason.BACKGROUNDED))
        assertEquals(PauseReason.SCREEN_LOCKED, pendingPauseReasonOnResume(appVisible = true, keyguardLocked = true, interruptedDuringResume = false, currentReason = PauseReason.BACKGROUNDED))
        assertEquals(PauseReason.BACKGROUNDED, pendingPauseReasonOnResume(appVisible = false, keyguardLocked = false, interruptedDuringResume = false, currentReason = PauseReason.BACKGROUNDED))
        assertEquals(PauseReason.SCREEN_LOCKED, pendingPauseReasonOnResume(appVisible = false, keyguardLocked = false, interruptedDuringResume = false, currentReason = PauseReason.SCREEN_LOCKED))
        assertEquals(PauseReason.SCREEN_LOCKED, pendingPauseReasonOnResume(appVisible = true, keyguardLocked = false, interruptedDuringResume = true, currentReason = PauseReason.SCREEN_LOCKED))
        assertEquals(PauseReason.BACKGROUNDED, pendingPauseReasonOnResume(appVisible = true, keyguardLocked = false, interruptedDuringResume = true, currentReason = PauseReason.NONE))
    }

    @Test
    fun debugLoopbackServerEnforcesTokenAuthLimitsAndRoutes() {
        val token = generateDebugTokenHex()
        assertEquals(64, token.length)
        assertTrue(verifyDebugToken(token, token))
        assertFalse(verifyDebugToken(token, token.dropLast(1) + if (token.last() == '0') '1' else '0'))
        assertFalse(verifyDebugToken(token, ""))

        // 0..0 让系统分配空闲临时回环端口，避免与本机其他服务冲突。
        val server = DebugLoopbackServer(
            portRange = 0..0,
            token = token,
            handler = { req ->
                when (req.path) {
                    "/state" -> DebugHttpResponse.json("""{"ok":true,"method":"${req.method}"}""")
                    "/eval" -> DebugHttpResponse.json(
                        Json.encode(linkedMapOf("ok" to true, "echo" to String(req.body, StandardCharsets.UTF_8)))
                    )
                    else -> DebugHttpResponse.json("""{"ok":false,"error":"unknown route"}""", 404, "Not Found")
                }
            },
        )
        val port = server.start()
        try {
            assertTrue(port > 0)

            // 未带合法令牌返回 401。
            val unauth = sendRawHttp(port, "GET /state HTTP/1.1\r\nX-Token: wrong\r\n\r\n")
            assertTrue(unauth.startsWith("HTTP/1.1 401"))
            assertTrue(unauth.contains("unauthorized"))

            // 携带正确令牌 GET /state 返回 200。
            val okState = sendRawHttp(port, "GET /state HTTP/1.1\r\nX-Token: $token\r\n\r\n")
            assertTrue(okState.startsWith("HTTP/1.1 200"))
            assertTrue(okState.contains(""""ok":true"""))

            // POST /eval 带 UTF-8 正文完整回传。
            val body = "1 + 2 /* 中文 */".toByteArray(StandardCharsets.UTF_8)
            val okEval = sendRawHttp(
                port,
                "POST /eval HTTP/1.1\r\nX-Token: $token\r\nContent-Length: ${body.size}\r\n\r\n",
                body,
            )
            assertTrue(okEval.startsWith("HTTP/1.1 200"))
            assertTrue(okEval.contains("1 + 2 /* 中文 */"))

            // 超大 Content-Length（> 65536）直接返回 400。
            val tooLarge = sendRawHttp(port, "POST /eval HTTP/1.1\r\nX-Token: $token\r\nContent-Length: 70000\r\n\r\n")
            assertTrue(tooLarge.startsWith("HTTP/1.1 400"))
        } finally {
            server.stop()
        }
    }

    @Test
    fun parseDebugHttpRequestRejectsOversizedHeadersAndTruncatedBody() {
        val hugeHeader = "GET /state HTTP/1.1\r\nX-Pad: " + "a".repeat(9000) + "\r\n\r\n"
        assertTrue(
            runCatching { parseDebugHttpRequest(ByteArrayInputStream(hugeHeader.toByteArray(StandardCharsets.US_ASCII))) }.isFailure
        )
        val truncated = "POST /eval HTTP/1.1\r\nContent-Length: 10\r\n\r\nabc"
        val error = runCatching {
            parseDebugHttpRequest(ByteArrayInputStream(truncated.toByteArray(StandardCharsets.US_ASCII)))
        }.exceptionOrNull()
        assertTrue(error is IOException)
    }

    @Test
    fun officialDomHrefGuardRejectsChromeErrorPageAndFailedMainFrame() {
        assertTrue(isChromeErrorHref("chrome-error://chromewebdata/"))
        assertTrue(isChromeErrorHref("CHROME-ERROR://chromewebdata/"))
        assertFalse(isChromeErrorHref("https://sr.mihoyo.com/cloud/#/"))

        assertTrue(isOfficialDomHrefReady("https://sr.mihoyo.com/cloud/#/", mainFrameLoadFailed = false))
        assertFalse(isOfficialDomHrefReady("https://sr.mihoyo.com/cloud/#/", mainFrameLoadFailed = true))
        assertFalse(isOfficialDomHrefReady("chrome-error://chromewebdata/", mainFrameLoadFailed = false))
        assertFalse(isOfficialDomHrefReady("about:blank", mainFrameLoadFailed = false))
    }

    private fun sendRawHttp(port: Int, header: String, body: ByteArray = ByteArray(0)): String {
        Socket("127.0.0.1", port).use { socket ->
            socket.soTimeout = 5_000
            val out = socket.getOutputStream()
            out.write(header.toByteArray(StandardCharsets.US_ASCII))
            if (body.isNotEmpty()) out.write(body)
            out.flush()
            return String(readStreamBytesCompat(socket.getInputStream()), StandardCharsets.UTF_8)
        }
    }
}
