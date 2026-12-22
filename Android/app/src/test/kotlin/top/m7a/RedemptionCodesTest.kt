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

    @Test(timeout = 5000)
    fun firstValidResponseReturnsWithoutWaitingForSlowerAddresses() = runBlocking {
        assertFirstResponse("""[{"server":"cn","code":"FAST"}]""", listOf("FAST"))
    }

    @Test(timeout = 5000)
    fun anEmptyRemoteListIsSuccessfulAndDoesNotUseTheBundledList() = runBlocking {
        assertFirstResponse("[]", emptyList())
    }

    private suspend fun assertFirstResponse(json: String, expected: List<String>) {
        val started = CountDownLatch(3)
        val slow = List(2) { BlockingResponse(started) }
        val fast = object : Response(json) {
            override fun getResponseCode(): Int {
                started.countDown()
                check(started.await(2, TimeUnit.SECONDS)) { "三个地址没有并发启动" }
                return super.getResponseCode()
            }
        }
        val result = withTimeout(2000) {
            RedemptionCodeList.latest(
                bundled = { error("在线列表有效时不应读取安装包") },
                openConnection = connections(slow + fast),
            )
        }

        assertEquals(expected, result.codes)
        assertFalse(result.bundled)
        assertTrue((slow + fast).all { it.disconnected.get() })
    }

    @Test(timeout = 5000)
    fun failedOrInvalidResponsesDoNotPreventAnotherAddressFromSucceeding() = runBlocking {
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
                        "github.kotori.top" -> throw IOException("connection reset")
                        else -> fast
                    }
                },
            )

            assertEquals(listOf("VALID"), result.codes)
            assertFalse(result.bundled)
            assertTrue(bad.disconnected.get())
        }
    }

    @Test(timeout = 5000)
    fun allAddressesFailBeforeReadingTheBundledListOnce() = runBlocking {
        val fallback = AtomicInteger()
        val httpError = Response(code = 403)
        val invalidJson = Response("not json")
        val result = RedemptionCodeList.latest(
            bundled = {
                fallback.incrementAndGet()
                """[{"server":"cn","code":"BUNDLED"}]"""
            },
            openConnection = { url ->
                when (URI(url).host) {
                    "m7a.top" -> throw IOException("offline")
                    "github.kotori.top" -> httpError
                    else -> invalidJson
                }
            },
        )

        assertEquals(listOf("BUNDLED"), result.codes)
        assertTrue(result.bundled)
        assertEquals(1, fallback.get())
        assertTrue(listOf(httpError, invalidJson).all { it.disconnected.get() })
    }

    @Test(timeout = 5000)
    fun sharedDeadlineReturnsTheBundledListWhileRequestsAreStillBlocked() = runBlocking {
        val blocked = List(3) { BlockingResponse(CountDownLatch(0)) }
        val result = withTimeout(2000) {
            RedemptionCodeList.latest(
                bundled = { """[{"server":"cn","code":"BUNDLED"}]""" },
                openConnection = connections(blocked),
                budgetMs = 250,
            )
        }

        assertEquals(listOf("BUNDLED"), result.codes)
        assertTrue(result.bundled)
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
        val started = CountDownLatch(3)
        val blocked = List(3) { BlockingResponse(started) }
        val fallback = AtomicInteger()
        val job = launch(Dispatchers.IO) {
            RedemptionCodeList.latest(
                bundled = { fallback.incrementAndGet(); "[]" },
                openConnection = connections(blocked),
            )
        }
        check(started.await(2, TimeUnit.SECONDS))
        withTimeout(2000) { job.cancelAndJoin() }

        assertTrue(job.isCancelled)
        assertEquals(0, fallback.get())
        assertTrue(blocked.all { it.disconnected.get() })
    }

    private fun connections(responses: List<Response>): (String) -> HttpsURLConnection {
        val byHost = listOf("m7a.top", "github.kotori.top", "raw.githubusercontent.com").zip(responses).toMap()
        return { url -> byHost.getValue(URI(url).host) }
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
