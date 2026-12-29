package top.m7a.ui

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.IOException
import java.io.InputStream
import java.net.URI
import java.net.URL
import java.security.cert.Certificate
import javax.net.ssl.HttpsURLConnection

class MirrorUpdateReleasesTest {
    private val apkSha = "15275063850f8e89503f79f82c0934ba798764a950606bf993a3f99822fd91cf"

    private fun noteWithManifest(tag: String, includeAndroid: Boolean = true): String {
        val assets = buildList {
            add("""{"name":"update.7z","platform":"windows","arch":"x64","type":"update","size":1000,"sha256":"${"b".repeat(64)}"}""")
            if (includeAndroid) {
                add("""{"name":"March7thAssistant_full_android.apk","platform":"android","arch":"universal","type":"full","size":178010485,"sha256":"$apkSha"}""")
            }
        }.joinToString(",")
        return "- 更新内容<!-- m7a:hide -->\r\n\r\n[Mirror酱](https://mirrorchyan.com)\r\n" +
            """<!-- m7a:release-manifest {"v":1,"tag":"$tag","assets":[$assets]} -->""" +
            "\r\n<!-- /m7a:hide -->"
    }

    @Test
    fun githubUpdateApiOnlyUsesOfficialHost() {
        assertEquals(listOf("https://api.github.com"), GitHubUpdateApi.bases)
    }

    @Test
    fun mirrorUriIncludesCdkOnlyWhenProvidedAndOmitsCurrentVersion() {
        val noCdkStable = buildMirrorLatestUri(UpdateChannel.STABLE).toString()
        val noCdkBeta = buildMirrorLatestUri(UpdateChannel.BETA, "   ").toString()
        val withCdk = buildMirrorLatestUri(UpdateChannel.STABLE, " MY+CDK ").toString()
        assertEquals("https://mirrorchyan.com/api/resources/March7thAssistant/latest?user_agent=m7a_app_android&os=android&channel=stable", noCdkStable)
        assertEquals("https://mirrorchyan.com/api/resources/March7thAssistant/latest?user_agent=m7a_app_android&os=android&channel=beta", noCdkBeta)
        assertEquals("https://mirrorchyan.com/api/resources/March7thAssistant/latest?user_agent=m7a_app_android&os=android&channel=stable&cdk=MY%2BCDK", withCdk)
        assertFalse(noCdkStable.contains("cdk="))
        assertFalse(withCdk.contains("current_version="))
    }

    @Test
    fun mirrorSourceWithConfiguredCdkQueriesMirrorDirectlyWithCdkWithoutGitHub() = runBlocking {
        val expected = UpdateRelease("v2026.12.26", null, noteWithManifest("v2026.12.26"), 178010485L, apkSha)
        val calls = mutableListOf<String>()

        val resolved = resolveAndroidUpdateRelease(
            channel = UpdateChannel.STABLE,
            source = UpdateSource.MIRROR,
            readCdk = { "  VALID-CDK  " },
            fetchGitHub = {
                calls += "github"
                error("不应访问 GitHub")
            },
            fetchMirror = { _, cdk ->
                calls += "mirror:$cdk"
                expected
            },
        )

        assertEquals(listOf("mirror:VALID-CDK"), calls)
        assertEquals(expected, resolved)
    }

    @Test
    fun mirrorSourceWithInvalidCdkOr8001FallsBackToGitHubThenMirrorWithoutCdk() = runBlocking {
        val ghRelease = UpdateRelease("v2026.12.26", null, "- github", 178010485L, apkSha)
        val mirrorFallback = UpdateRelease("v2026.12.26", null, noteWithManifest("v2026.12.26"), 178010485L, apkSha)

        // 1) 8001 时回退 GitHub
        val calls = mutableListOf<String>()
        val recoveredFromGitHub = resolveAndroidUpdateRelease(
            channel = UpdateChannel.BETA,
            source = UpdateSource.MIRROR,
            readCdk = { "VALID-CDK" },
            fetchGitHub = {
                calls += "github"
                ghRelease
            },
            fetchMirror = { _, cdk ->
                calls += "mirror:${cdk ?: "none"}"
                if (cdk != null) throw MirrorCdkError(8001) else mirrorFallback
            },
        )
        assertEquals(listOf("mirror:VALID-CDK", "github"), calls)
        assertEquals(ghRelease, recoveredFromGitHub)

        // 2) CDK 过期（7001）且 GitHub 也被阻断 -> 自动回退到无 CDK 的 Mirror酱 更新日志清单
        calls.clear()
        val recoveredFromNoCdk = resolveAndroidUpdateRelease(
            channel = UpdateChannel.STABLE,
            source = UpdateSource.MIRROR,
            readCdk = { "EXPIRED-CDK" },
            fetchGitHub = {
                calls += "github"
                throw IOException("github blocked")
            },
            fetchMirror = { _, cdk ->
                calls += "mirror:${cdk ?: "none"}"
                if (cdk != null) throw MirrorCdkError(7001) else mirrorFallback
            },
        )
        assertEquals(listOf("mirror:EXPIRED-CDK", "github", "mirror:none"), calls)
        assertEquals(mirrorFallback, recoveredFromNoCdk)

        // 3) 非 CDK/8001 的网络故障直接失败，不多余请求 GitHub
        calls.clear()
        try {
            resolveAndroidUpdateRelease(
                channel = UpdateChannel.STABLE,
                source = UpdateSource.MIRROR,
                readCdk = { "VALID-CDK" },
                fetchGitHub = {
                    calls += "github"
                    ghRelease
                },
                fetchMirror = { _, cdk ->
                    calls += "mirror:${cdk ?: "none"}"
                    throw IOException("mirror offline")
                },
            )
            fail("期望抛出异常")
        } catch (_: IOException) {
            assertEquals(listOf("mirror:VALID-CDK"), calls)
        }
    }

    @Test
    fun githubSourceOrEmptyCdkTriesGitHubFirstAndFallsBackToMirrorWithoutCdk() = runBlocking {
        val fallback = UpdateRelease("v2026.12.26", null, noteWithManifest("v2026.12.26"), 178010485L, apkSha)

        for ((source, savedCdk) in listOf(
            UpdateSource.GITHUB to "UNUSED-CDK",
            UpdateSource.GITHUB to null,
            UpdateSource.MIRROR to null,
            UpdateSource.MIRROR to "   ",
        )) {
            val calls = mutableListOf<String>()
            var cdkRead = false
            val resolved = resolveAndroidUpdateRelease(
                channel = UpdateChannel.STABLE,
                source = source,
                readCdk = {
                    cdkRead = true
                    savedCdk
                },
                fetchGitHub = {
                    calls += "github"
                    throw IOException("github blocked")
                },
                fetchMirror = { _, cdk ->
                    calls += "mirror:${cdk ?: "none"}"
                    fallback
                },
            )
            assertEquals(listOf("github", "mirror:none"), calls)
            assertEquals(fallback, resolved)
            if (source == UpdateSource.GITHUB) {
                assertFalse("选择 GitHub 更新源时不应读取 CDK", cdkRead)
            }
        }
    }

    @Test
    fun githubSuccessSkipsMirrorAndBothFailedThrowsGitHubError() = runBlocking {
        val ghRelease = UpdateRelease("v2026.12.26", null, "- github", 178010485L, apkSha)
        val calls = mutableListOf<String>()
        val ok = resolveAndroidUpdateRelease(
            channel = UpdateChannel.STABLE,
            source = UpdateSource.GITHUB,
            readCdk = { null },
            fetchGitHub = {
                calls += "github"
                ghRelease
            },
            fetchMirror = { _, _ ->
                calls += "mirror"
                error("不应调用 Mirror")
            },
        )
        assertEquals(listOf("github"), calls)
        assertEquals(ghRelease, ok)

        try {
            resolveAndroidUpdateRelease(
                channel = UpdateChannel.STABLE,
                source = UpdateSource.GITHUB,
                readCdk = { null },
                fetchGitHub = { throw IOException("github-root-error") },
                fetchMirror = { _, _ -> throw IOException("mirror-secondary-error") },
            )
            fail("期望抛出 GitHub 原始异常")
        } catch (error: IOException) {
            assertEquals("github-root-error", error.message)
        }
    }

    @Test
    fun mirrorUpdateReleasesWithCdkFallsBackToApiSizeAndSha256WhenManifestIsMissing() = runBlocking {
        val json = """{"code":0,"msg":"ok","data":{"version_name":"v2026.12.27","release_note":"- 没有隐藏清单的日志","filesize":178010485,"sha256":"$apkSha","update_type":"full"}}"""
        val seenUris = mutableListOf<URI>()

        val release = MirrorUpdateReleases.latest(
            channel = UpdateChannel.STABLE,
            installedVersion = "v2026.12.26",
            cdk = "VALID-CDK",
            supportedAbis = listOf("arm64-v8a", "x86_64"),
            openConnection = { uri ->
                seenUris += uri
                FakeResponse(200, json)
            },
        )

        assertEquals(1, seenUris.size)
        assertTrue(seenUris.single().toString().contains("cdk=VALID-CDK"))
        assertNotNull(release)
        requireNotNull(release)
        assertEquals("v2026.12.27", release.version)
        assertEquals(178010485L, release.sizeBytes)
        assertEquals(apkSha, release.sha256)
        assertEquals("- 没有隐藏清单的日志", release.notes)
    }

    @Test
    fun mirrorUpdateReleasesWithoutCdkParsesManifestAndRecoversGitHubApkDownload() = runBlocking {
        val note = noteWithManifest("v2026.12.26")
        val json = """{"code":0,"msg":"ok","data":{"version_name":"v2026.12.26","release_note":${top.m7a.Json.encode(note)}}}"""
        val seenUris = mutableListOf<URI>()

        val release = MirrorUpdateReleases.latest(
            channel = UpdateChannel.STABLE,
            installedVersion = "v2026.12.25",
            cdk = null,
            supportedAbis = listOf("arm64-v8a", "x86_64"),
            openConnection = { uri ->
                seenUris += uri
                FakeResponse(200, json)
            },
        )

        assertEquals(1, seenUris.size)
        assertFalse(seenUris.single().toString().contains("cdk="))
        assertNotNull(release)
        requireNotNull(release)
        assertEquals("v2026.12.26", release.version)
        assertEquals(178010485L, release.sizeBytes)
        assertEquals(apkSha, release.sha256)
        assertEquals(ANDROID_ASSET, release.assetName)

        val download = githubApkDownload(release)
        assertEquals(
            URI("https://github.com/moesnow/March7thAssistant/releases/download/v2026.12.26/March7thAssistant_full_android.apk"),
            download.url,
        )
        assertEquals(178010485L, download.size)
        assertEquals(apkSha, download.sha256)
        assertEquals("- 更新内容", cleanUpdateNote(release.notes))
    }

    @Test
    fun mirrorResponseHandlesPlaceholderLatestPrereleaseFilterAndMissingManifestWithoutCdk() {
        // 已是最新版本且无清单时，过滤 placeholder 占位文本并返回 Latest 可消费的 UpdateRelease。
        val latest = parseMirrorAndroidRelease(
            versionName = "v2026.12.26",
            releaseNote = "placeholder",
            channel = UpdateChannel.STABLE,
            installedVersion = "v2026.12.26",
        )
        assertNotNull(latest)
        assertEquals("v2026.12.26", latest?.version)
        assertEquals("", latest?.notes)

        // 正式通道忽略公测版本。
        assertNull(
            parseMirrorAndroidRelease(
                versionName = "v2026.12.27-beta1",
                releaseNote = noteWithManifest("v2026.12.27-beta1"),
                channel = UpdateChannel.STABLE,
                installedVersion = "v2026.12.26",
            ),
        )

        // 清单明确不含安卓包时返回 null（对应 NoAndroidRelease）。
        assertNull(
            parseMirrorAndroidRelease(
                versionName = "v2026.12.27",
                releaseNote = noteWithManifest("v2026.12.27", includeAndroid = false),
                channel = UpdateChannel.STABLE,
                installedVersion = "v2026.12.26",
            ),
        )

        // 无 CDK 且发现新版本但日志缺少清单时抛出异常，避免无校验下载。
        try {
            parseMirrorAndroidRelease(
                versionName = "v2026.12.27",
                releaseNote = "- 无清单",
                channel = UpdateChannel.STABLE,
                installedVersion = "v2026.12.26",
            )
            fail("期望因缺少清单而抛出 IOException")
        } catch (_: IOException) {
            // expected
        }

        // 带 CDK 返回非 full 增量包且无清单时拒绝，避免不支持的包类型。
        try {
            parseMirrorAndroidRelease(
                versionName = "v2026.12.27",
                releaseNote = "- 无清单",
                channel = UpdateChannel.STABLE,
                installedVersion = "v2026.12.26",
                packageSize = 178010485L,
                packageSha256 = apkSha,
                updateType = "incremental",
            )
            fail("期望拒绝 incremental 包")
        } catch (_: IOException) {
            // expected
        }
    }

    @Test
    fun cancellationPropagatesWithoutFallingBack() = runBlocking {
        try {
            resolveAndroidUpdateRelease(
                channel = UpdateChannel.STABLE,
                source = UpdateSource.GITHUB,
                readCdk = { null },
                fetchGitHub = { throw CancellationException("cancelled") },
                fetchMirror = { _, _ -> error("取消时不应回退 Mirror") },
            )
            fail("期望传播 CancellationException")
        } catch (_: CancellationException) {
            assertTrue(true)
        }
    }

    private class FakeResponse(
        private val code: Int,
        body: String,
    ) : HttpsURLConnection(URL("https://mirrorchyan.com/api/resources/March7thAssistant/latest")) {
        private val bytes = body.toByteArray(Charsets.UTF_8)
        override fun getResponseCode() = code
        override fun getInputStream(): InputStream = ByteArrayInputStream(bytes)
        override fun getErrorStream(): InputStream = ByteArrayInputStream(bytes)
        override fun connect() = Unit
        override fun disconnect() = Unit
        override fun usingProxy() = false
        override fun getCipherSuite() = ""
        override fun getLocalCertificates(): Array<Certificate>? = null
        override fun getServerCertificates(): Array<Certificate>? = null
    }
}
