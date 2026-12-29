package top.m7a

import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.launch
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withTimeout
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import top.m7a.ui.NoticeLevel
import top.m7a.ui.RedemptionFetchResult
import top.m7a.ui.applyFetchedCodes
import top.m7a.ui.cleanUpdateNote
import java.io.ByteArrayInputStream
import java.io.IOException
import java.io.InputStream
import java.net.URI
import java.net.URL
import java.security.cert.Certificate
import java.time.Instant
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicInteger
import javax.net.ssl.HttpsURLConnection

class RedemptionCodesTest {
    private val now = Instant.parse("2026-11-27T08:00:00Z")

    private fun mirrorResponseWithCodes(codesJson: String): String {
        val comment = """<!-- m7a:redemption-codes {"v":1,"codes":$codesJson} -->"""
        val note = "- 更新说明\n<!-- m7a:hide -->\n$comment\n<!-- /m7a:hide -->"
        val escapedNote = note.replace("\\", "\\\\").replace("\"", "\\\"").replace("\n", "\\n")
        return """{"code":0,"msg":"success","data":{"version_name":"v2026.12.26","release_note":"$escapedNote"}}"""
    }

    @Test
    fun primaryUrlsOnlyUseOfficialHosts() {
        assertEquals(
            listOf(
                "https://m7a.top/assets/config/redemption_codes.json",
                "https://raw.githubusercontent.com/moesnow/March7thAssistant/refs/heads/main/assets/config/redemption_codes.json",
            ),
            RedemptionCodeList.URLS,
        )
        assertEquals(
            "https://mirrorchyan.com/api/resources/March7thAssistant/latest?user_agent=m7a_app_android&channel=stable",
            RedemptionCodeList.MIRROR_FALLBACK_URL,
        )
    }

    @Test
    fun onlyChinaCodesThatHaveNotExpired() {
        val json = """[
            {"server": "cn", "expires_at": null, "code": "FOREVER"},
            {"server": "cn", "expires_at": "2026-11-27T16:00:01+08:00", "code": "TONIGHT"},
            {"server": "cn", "expires_at": "2026-11-27T16:00:00+08:00", "code": "JUSTEXPIRED"},
            {"server": "cn", "expires_at": "2026-11-28T00:00:00Z", "code": "UTC"},
            {"server": "cn", "expires_at": "2026-11-27T09:00:00", "code": "NAIVE"},
            {"server": "cn", "expires_at": "明天", "code": "BROKEN"},
            {"server": "global", "expires_at": null, "code": "GLOBAL"},
            {"server": "cn", "code": "FOREVER"},
            {"server": "cn", "expires_at": null, "code": ""},
            "坏数据"
        ]"""

        // 与电脑版 valid_codes_for_server 相同：没有时区按 UTC，读不出过期时间的跳过。
        assertEquals(listOf("FOREVER", "TONIGHT", "UTC", "NAIVE"), RedemptionCodeList.validCodes(json, now))
        assertEquals(listOf("GLOBAL"), RedemptionCodeList.validCodes(json, now, server = "global"))
    }

    @Test
    fun aJsonArrayIsRequired() {
        for (broken in listOf("{}", "<html></html>", "")) {
            assertTrue(broken, runCatching { RedemptionCodeList.validCodes(broken, now) }.isFailure)
        }
    }

    @Test
    fun cleanUpdateNoteStripsRedemptionCodesCommentInsideAndOutsideHideBlock() {
        val comment = """<!-- m7a:redemption-codes {"v":1,"codes":[{"s":"cn","c":"SECRET1"}]} -->"""
        val insideHide = "- 正常更新\n<!-- m7a:hide -->\n$comment\n<!-- /m7a:hide -->"
        val outsideHide = "- 正常更新\n\n$comment\n"

        for (raw in listOf(insideHide, outsideHide)) {
            val cleaned = cleanUpdateNote(raw)
            assertTrue(cleaned.contains("正常更新"))
            assertFalse(cleaned.contains("m7a:redemption-codes"))
            assertFalse(cleaned.contains("SECRET1"))
        }
    }

    @Test(timeout = 5000)
    fun firstValidResponseReturnsWithoutWaitingForSlowerAddressesOrCallingMirror() = runBlocking {
        assertFirstResponse("""[{"server":"cn","code":"FAST"}]""", listOf("FAST"))
    }

    @Test(timeout = 5000)
    fun anEmptyRemoteListIsSuccessfulAndDoesNotUseMirrorOrBundledList() = runBlocking {
        assertFirstResponse("[]", emptyList())
    }

    private suspend fun assertFirstResponse(json: String, expected: List<String>) {
        val started = CountDownLatch(2)
        val slow = BlockingResponse(started)
        val fast = object : Response(json) {
            override fun getResponseCode(): Int {
                started.countDown()
                check(started.await(2, TimeUnit.SECONDS)) { "两个主地址没有并发启动" }
                return super.getResponseCode()
            }
        }
        val mirrorCalls = AtomicInteger()
        val result = withTimeout(2000) {
            RedemptionCodeList.latest(
                bundled = { error("在线列表有效时不应读取安装包") },
                openConnection = { url ->
                    when (URI(url).host) {
                        "m7a.top" -> slow
                        "raw.githubusercontent.com" -> fast
                        "mirrorchyan.com" -> {
                            mirrorCalls.incrementAndGet()
                            error("主源成功时不应请求 Mirror酱")
                        }
                        else -> error("unexpected host: $url")
                    }
                },
            )
        }

        assertEquals(expected, result.codes)
        assertFalse(result.bundled)
        assertEquals(0, mirrorCalls.get())
        assertTrue(listOf(slow, fast).all { it.disconnected.get() })
    }

    @Test(timeout = 5000)
    fun failedOrInvalidPrimaryResponseDoesNotPreventOtherPrimaryFromSucceeding() = runBlocking {
        for (bad in listOf(
            Response(code = 503),
            Response(type = "text/html"),
            Response("not json"),
            Response("{}"),
        )) {
            val fast = object : Response("""[{"server":"cn","code":"VALID"}]""", type = "text/plain") {
                override fun getResponseCode(): Int {
                    check(bad.closed.await(2, TimeUnit.SECONDS))
                    return super.getResponseCode()
                }
            }
            val result = RedemptionCodeList.latest(
                bundled = { error("还有可用地址时不应读取安装包") },
                openConnection = { url ->
                    when (URI(url).host) {
                        "m7a.top" -> bad
                        "raw.githubusercontent.com" -> fast
                        else -> error("主源成功时不应请求 $url")
                    }
                },
            )

            assertEquals(listOf("VALID"), result.codes)
            assertFalse(result.bundled)
            assertTrue(bad.disconnected.get())
        }
    }

    @Test(timeout = 5000)
    fun fallsBackToMirrorHiddenCommentWhenAllPrimaryUrlsFail() = runBlocking {
        val mirrorCalls = AtomicInteger()
        val mirrorResp = Response(
            mirrorResponseWithCodes(
                """[
                    {"s":"cn","c":"MIRROR_CN","e":"2026-11-28T00:00:00Z"},
                    {"s":"cn","c":"MIRROR_EXPIRED","e":"2026-11-27T07:00:00Z"},
                    {"s":"cn","c":"MIRROR_FOREVER"},
                    {"s":"global","c":"MIRROR_GLOBAL","e":"2099-12-31T23:59:59+08:00"}
                ]""".trimIndent(),
            ),
        )
        val resultCn = RedemptionCodeList.latest(
            bundled = { error("Mirror酱 兜底成功时不应读取安装包") },
            openConnection = { url ->
                when (URI(url).host) {
                    "m7a.top" -> throw IOException("timeout")
                    "raw.githubusercontent.com" -> Response(code = 502)
                    "mirrorchyan.com" -> {
                        mirrorCalls.incrementAndGet()
                        assertFalse(url.contains("cdk="))
                        assertFalse(url.contains("current_version="))
                        mirrorResp
                    }
                    else -> error("unexpected $url")
                }
            },
            server = "cn",
            nowInstant = { now },
        )

        assertEquals(listOf("MIRROR_CN", "MIRROR_FOREVER"), resultCn.codes)
        assertFalse(resultCn.bundled)
        assertEquals(1, mirrorCalls.get())
        assertTrue(mirrorResp.disconnected.get())

        val resultGlobal = RedemptionCodeList.latest(
            bundled = { error("Mirror酱 兜底成功时不应读取安装包") },
            openConnection = { url ->
                when (URI(url).host) {
                    "mirrorchyan.com" -> Response(
                        mirrorResponseWithCodes("""[{"s":"global","c":"MIRROR_GLOBAL"}]"""),
                    )
                    else -> throw IOException("blocked")
                }
            },
            server = "global",
            nowInstant = { now },
        )
        assertEquals(listOf("MIRROR_GLOBAL"), resultGlobal.codes)
        assertFalse(resultGlobal.bundled)
    }

    @Test(timeout = 5000)
    fun emptyCodesInMirrorFallbackIsStillOnlineSuccess() = runBlocking {
        val result = RedemptionCodeList.latest(
            bundled = { error("Mirror酱 返回空有效兑换码清单时不应回退内置列表") },
            openConnection = { url ->
                when (URI(url).host) {
                    "mirrorchyan.com" -> Response(mirrorResponseWithCodes("[]"))
                    else -> throw IOException("offline")
                }
            },
            nowInstant = { now },
        )
        assertEquals(emptyList<String>(), result.codes)
        assertFalse(result.bundled)
    }

    @Test(timeout = 5000)
    fun allAddressesAndMirrorFailBeforeReadingTheBundledListOnce() = runBlocking {
        for (badMirror in listOf(
            Response(code = 502),
            Response("""{"code":8001,"msg":"not found"}"""),
            Response("""{"code":0,"data":{"version_name":"v2026.12.26","release_note":"no comment"}}"""),
            Response("""{"code":0,"data":{"version_name":"v2026.12.26","release_note":"<!-- m7a:redemption-codes {bad -->"}}"""),
        )) {
            val fallback = AtomicInteger()
            val invalidJson = Response("not json")
            val result = RedemptionCodeList.latest(
                bundled = {
                    fallback.incrementAndGet()
                    """[{"server":"cn","code":"BUNDLED"}]"""
                },
                openConnection = { url ->
                    when (URI(url).host) {
                        "m7a.top" -> throw IOException("offline")
                        "raw.githubusercontent.com" -> invalidJson
                        "mirrorchyan.com" -> badMirror
                        else -> error("unexpected $url")
                    }
                },
            )

            assertEquals(listOf("BUNDLED"), result.codes)
            assertTrue(result.bundled)
            assertEquals(1, fallback.get())
            assertTrue(listOf(invalidJson, badMirror).all { it.disconnected.get() })
        }
    }

    @Test(timeout = 5000)
    fun sharedDeadlineReturnsTheBundledListWhileRequestsAreStillBlocked() = runBlocking {
        val blocked = List(2) { BlockingResponse(CountDownLatch(0)) }
        val mirrorCalled = AtomicInteger()
        val result = withTimeout(2000) {
            RedemptionCodeList.latest(
                bundled = { """[{"server":"cn","code":"BUNDLED"}]""" },
                openConnection = { url ->
                    when (URI(url).host) {
                        "m7a.top" -> blocked[0]
                        "raw.githubusercontent.com" -> blocked[1]
                        "mirrorchyan.com" -> {
                            mirrorCalled.incrementAndGet()
                            Response(code = 502)
                        }
                        else -> error("unexpected $url")
                    }
                },
                budgetMs = 250,
            )
        }

        assertEquals(listOf("BUNDLED"), result.codes)
        assertTrue(result.bundled)
        assertEquals(0, mirrorCalled.get())
        assertTrue(blocked.all { it.disconnected.get() })
    }

    @Test(timeout = 5000)
    fun fetchNoticeDependsOnWhatWasAddedThisTime() = runBlocking {
        val before = TaskConfig(redemptionCodes = listOf("OLD"), usedCodes = listOf("USED"))
        suspend fun fetch(online: Boolean, code: String): NoticeLevel {
            val json = """[{"server":"cn","code":"$code"}]"""
            val latest = RedemptionCodeList.latest(
                bundled = { json },
                openConnection = { if (online) Response(json) else throw IOException("offline") },
            )
            return checkNotNull(before.applyFetchedCodes(before.redemptionServer, latest) { true }).level
        }

        assertEquals(NoticeLevel.SUCCESS, fetch(true, "NEW"))
        assertEquals(NoticeLevel.WARNING, fetch(false, "NEW"))
        for (code in listOf("", "USED", "OLD")) {
            assertEquals(NoticeLevel.INFO, fetch(true, code))
            assertEquals(NoticeLevel.ERROR, fetch(false, code))
        }
        assertEquals(NoticeLevel.ERROR, RedemptionFetchResult(0, failed = true).level)
    }

    @Test
    fun refusedConfigChangesNeverAnnounceThatCodesWereAdded() {
        val config = TaskConfig(redemptionCodes = listOf("OLD"))
        for (bundled in listOf(false, true)) {
            val latest = RedemptionCodeList.Latest(listOf("NEW"), bundled)
            var attempted: TaskConfig? = null
            val result = config.applyFetchedCodes(config.redemptionServer, latest) {
                attempted = it
                false
            }
            assertEquals(listOf("OLD", "NEW"), attempted?.redemptionCodes)
            assertNull(result)
            assertNull(config.applyFetchedCodes("other", latest) { error("不能写入其他服务器的结果") })
        }
    }

    @Test(timeout = 5000)
    fun cancellationClosesRequestsAndDoesNotReadTheBundledList() = runBlocking {
        val started = CountDownLatch(2)
        val blocked = List(2) { BlockingResponse(started) }
        val fallback = AtomicInteger()
        val job = launch(Dispatchers.IO) {
            RedemptionCodeList.latest(
                bundled = { fallback.incrementAndGet(); "[]" },
                openConnection = { url ->
                    when (URI(url).host) {
                        "m7a.top" -> blocked[0]
                        "raw.githubusercontent.com" -> blocked[1]
                        else -> error("取消时不应继续请求 $url")
                    }
                },
            )
        }
        check(started.await(2, TimeUnit.SECONDS))
        withTimeout(2000) { job.cancelAndJoin() }

        assertTrue(job.isCancelled)
        assertEquals(0, fallback.get())
        assertTrue(blocked.all { it.disconnected.get() })
    }

    @Test(timeout = 5000)
    fun cancellationDuringMirrorFallbackClosesConnectionAndSkipsBundled() = runBlocking {
        val mirrorStarted = CountDownLatch(1)
        val mirrorBlocked = BlockingResponse(mirrorStarted)
        val fallback = AtomicInteger()
        val job = launch(Dispatchers.IO) {
            RedemptionCodeList.latest(
                bundled = { fallback.incrementAndGet(); "[]" },
                openConnection = { url ->
                    when (URI(url).host) {
                        "mirrorchyan.com" -> mirrorBlocked
                        else -> throw IOException("offline")
                    }
                },
            )
        }
        check(mirrorStarted.await(2, TimeUnit.SECONDS))
        withTimeout(2000) { job.cancelAndJoin() }

        assertTrue(job.isCancelled)
        assertEquals(0, fallback.get())
        assertTrue(mirrorBlocked.disconnected.get())
    }

    private open class Response(
        json: String = "[]",
        private val code: Int = 200,
        private val type: String = "application/json",
    ) : HttpsURLConnection(URL("https://example.test/codes.json")) {
        private val body = json.encodeToByteArray()
        val disconnected = AtomicBoolean()
        val closed = CountDownLatch(1)
        override fun getResponseCode() = code
        override fun getContentType() = type
        override fun getInputStream(): InputStream = ByteArrayInputStream(body)
        override fun connect() = Unit
        override fun disconnect() { disconnected.set(true); closed.countDown() }
        override fun usingProxy() = false
        override fun getCipherSuite() = ""
        override fun getLocalCertificates(): Array<Certificate>? = null
        override fun getServerCertificates(): Array<Certificate>? = null
    }

    private class BlockingResponse(private val started: CountDownLatch) : Response() {
        override fun getResponseCode(): Int {
            started.countDown()
            val deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(3)
            // 模拟不响应线程中断、必须关闭连接才能解除的网络阻塞。
            while (closed.count > 0 && System.nanoTime() < deadline) {
                try {
                    closed.await(10, TimeUnit.MILLISECONDS)
                } catch (_: InterruptedException) {
                    // shutdownNow 不能代替 disconnect。
                }
            }
            throw IOException("disconnected")
        }
    }
}
