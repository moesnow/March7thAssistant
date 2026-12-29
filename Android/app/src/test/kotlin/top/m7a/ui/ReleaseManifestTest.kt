package top.m7a.ui

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNotNull
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.net.URI

class ReleaseManifestTest {
    private val win7zSha = "b1ba77cbd1715297d395afd77a4bf25f9997d5367808ed520d5b338f932cbc79"
    private val winZipSha = "0053d12739cf752d6e7ac9e37d50dc305faa533c84961c293894b59484628b93"
    private val winUpdateSha = "3688d997473f643d83ae00b234981b20101e781390313510edc3a99261485ebd"
    private val macDmgSha = "ebf39625595015b0d1199a4a48a4e5bd1a95cc8795c9dab52440b549909c2f82"
    private val apkSha = "15275063850f8e89503f79f82c0934ba798764a950606bf993a3f99822fd91cf"

    private val sampleManifestComment =
        """<!-- m7a:release-manifest {"v":1,"tag":"v2026.12.26","assets":[""" +
            """{"name":"March7thAssistant_full.7z","platform":"windows","arch":"x64","type":"full","size":493746442,"sha256":"$win7zSha"},""" +
            """{"name":"March7thAssistant_full.zip","platform":"windows","arch":"x64","type":"full","size":749062868,"sha256":"$winZipSha"},""" +
            """{"name":"update.7z","platform":"windows","arch":"x64","type":"update","size":186202828,"sha256":"$winUpdateSha"},""" +
            """{"name":"March7thAssistant_full_macos_arm64.dmg","platform":"macos","arch":"arm64","type":"full","size":223092224,"sha256":"$macDmgSha"},""" +
            """{"name":"March7thAssistant_full_android.apk","platform":"android","arch":"universal","type":"full","size":178010485,"sha256":"$apkSha"}""" +
            """]} -->"""

    @Test
    fun parsesManifestAndRecoversAndroidGitHubDownloadInfo() {
        val rawBody = "- 优化稳定性\r\n" +
            "- [关注我们](https://m7a.top)<!-- m7a:hide -->\r\n\r\n" +
            "[已有 Mirror酱 CDK？前往 Mirror酱 高速下载](https://mirrorchyan.com/zh/download?rid=March7thAssistant&os=&arch=&channel=stable&source=m7a-release)\r\n" +
            "$sampleManifestComment\r\n" +
            "<!-- /m7a:hide -->"

        val manifest = parseReleaseManifest(rawBody, expectedTag = "v2026.12.26")
        assertNotNull(manifest)
        requireNotNull(manifest)
        assertEquals(1, manifest.version)
        assertEquals("v2026.12.26", manifest.tag)
        assertEquals(5, manifest.assets.size)

        val apkMeta = manifest.androidApkAsset(listOf("arm64-v8a", "x86_64"))
        assertNotNull(apkMeta)
        requireNotNull(apkMeta)
        assertEquals(ANDROID_ASSET, apkMeta.name)
        assertEquals("android", apkMeta.platform)
        assertEquals("universal", apkMeta.arch)
        assertEquals("full", apkMeta.type)
        assertEquals(178010485L, apkMeta.size)
        assertEquals(apkSha, apkMeta.sha256)

        val release = manifest.toAndroidUpdateRelease(rawBody)
        assertNotNull(release)
        requireNotNull(release)
        assertEquals("v2026.12.26", release.version)
        assertEquals(178010485L, release.sizeBytes)
        assertEquals(apkSha, release.sha256)

        val fromManifest = manifest.androidApkDownload()
        val fromGitHubHelper = githubApkDownload(release)
        assertEquals(fromGitHubHelper, fromManifest)
        assertEquals(
            URI("https://github.com/moesnow/March7thAssistant/releases/download/v2026.12.26/March7thAssistant_full_android.apk"),
            fromManifest?.url,
        )

        // 恢复出的 UpdateRelease 也可直接与 Mirror酱 下载结果做一致性校验。
        val mirrorResolved = resolveMirrorApk(
            release = release,
            version = "v2026.12.26",
            type = "full",
            url = "https://cdn.mirrorchyan.com/dl/March7thAssistant_full_android.apk",
            size = 178010485L,
            sha256 = apkSha,
        )
        assertEquals(apkSha, mirrorResolved.sha256)
        assertEquals(178010485L, mirrorResolved.size)
    }

    @Test
    fun prefersMatchingAbiWhenAbiSpecificApksExistAndReturnsNullWhenAndroidIsAbsent() {
        val abiSpecific = """<!-- m7a:release-manifest {"v":1,"tag":"v2027.1.1","assets":[""" +
            """{"name":"March7thAssistant_full_android.apk","platform":"android","arch":"universal","type":"full","size":180,"sha256":"$apkSha"},""" +
            """{"name":"March7thAssistant_full_android_arm64.apk","platform":"android","arch":"arm64-v8a","type":"full","size":120,"sha256":"$macDmgSha"}""" +
            """]} -->"""
        val parsed = requireNotNull(parseReleaseManifest(abiSpecific, expectedTag = "v2027.1.1"))
        assertEquals("March7thAssistant_full_android_arm64.apk", parsed.androidApkAsset(listOf("arm64-v8a", "x86_64"))?.name)
        assertEquals("March7thAssistant_full_android.apk", parsed.androidApkAsset(listOf("x86_64"))?.name)

        val windowsOnly = """<!-- m7a:release-manifest {"v":1,"tag":"v2026.12.26","assets":[""" +
            """{"name":"update.7z","platform":"windows","arch":"x64","type":"update","size":186202828,"sha256":"$winUpdateSha"}""" +
            """]} -->"""
        val winManifest = requireNotNull(parseReleaseManifest(windowsOnly, expectedTag = "v2026.12.26"))
        assertNull(winManifest.androidApkAsset())
        assertNull(winManifest.toAndroidUpdateRelease(windowsOnly))
        assertNull(winManifest.androidApkDownload())
    }

    @Test
    fun hiddenCommentNeverAppearsInCleanedOrRenderedAndroidUpdateNotes() {
        val insideHide = "- 正式更新内容<!-- m7a:hide -->\r\n\r\n[推广](https://mirrorchyan.com)\r\n$sampleManifestComment\r\n<!-- /m7a:hide -->"
        val outsideHide = "- 正式更新内容\r\n\r\n$sampleManifestComment"
        val inlineComment = "- 正式更新内容$sampleManifestComment"

        for (raw in listOf(insideHide, outsideHide, inlineComment)) {
            val cleaned = cleanUpdateNote(raw)
            assertEquals("- 正式更新内容", cleaned)
            assertFalse(cleaned.contains(RELEASE_MANIFEST_MARKER))
            assertFalse(cleaned.contains(apkSha))

            // 即使不经过 cleanUpdateNote，Markdown 解析器自身也不渲染隐藏注释。
            for (blocks in listOf(parseUpdateNoteMarkdown(cleaned), parseUpdateNoteMarkdown(raw))) {
                val renderedText = blocks.toString()
                assertFalse(renderedText.contains(RELEASE_MANIFEST_MARKER))
                assertFalse(renderedText.contains(apkSha))
                assertTrue(renderedText.contains("正式更新内容"))
            }
        }
    }

    @Test
    fun ignoresUnknownFutureFieldsAndRejectsMalformedOrUntrustedManifests() {
        val futureBody = """- 新版说明
<!-- m7a:release-manifest {"v":1,"tag":"v2027.2.1-beta1","future":true,"assets":[{"name":"March7thAssistant_full_android.apk","platform":"android","arch":"universal","type":"full","size":1024,"sha256":"$apkSha","min_sdk":29}]} -->"""
        val parsed = parseReleaseManifest(futureBody, expectedTag = "v2027.2.1-beta1")
        assertNotNull(parsed)
        assertEquals(1024L, parsed?.androidApkAsset()?.size)

        val invalidCases = listOf(
            "- 无注释" to null,
            "<!-- m7a:release-manifest broken -->" to null,
            """<!-- m7a:release-manifest {"v":2,"tag":"v2026.12.26","assets":[{"name":"March7thAssistant_full_android.apk","platform":"android","arch":"universal","type":"full","size":1,"sha256":"$apkSha"}]} -->""" to null,
            """<!-- m7a:release-manifest {"v":1,"tag":"v2026.12.25","assets":[{"name":"March7thAssistant_full_android.apk","platform":"android","arch":"universal","type":"full","size":1,"sha256":"$apkSha"}]} -->""" to "v2026.12.26",
            """<!-- m7a:release-manifest {"v":1,"tag":"v2026.12.26","assets":[]} -->""" to null,
            """<!-- m7a:release-manifest {"v":1,"tag":"v2026.12.26","assets":[{"name":"../evil.apk","platform":"android","arch":"universal","type":"full","size":1,"sha256":"$apkSha"}]} -->""" to null,
            """<!-- m7a:release-manifest {"v":1,"tag":"v2026.12.26","assets":[{"name":"March7thAssistant_full_android.apk","platform":"android","arch":"universal","type":"full","size":0,"sha256":"$apkSha"}]} -->""" to null,
            """<!-- m7a:release-manifest {"v":1,"tag":"v2026.12.26","assets":[{"name":"March7thAssistant_full_android.apk","platform":"android","arch":"universal","type":"full","size":1.5,"sha256":"$apkSha"}]} -->""" to null,
            """<!-- m7a:release-manifest {"v":1,"tag":"v2026.12.26","assets":[{"name":"March7thAssistant_full_android.apk","platform":"android","arch":"universal","type":"full","size":1,"sha256":"sha256:$apkSha"}]} -->""" to null,
            """<!-- m7a:release-manifest {"v":1,"tag":"v2026.12.26","assets":[{"name":"March7thAssistant_full_android.apk","platform":"android","arch":"universal","type":"full","size":1,"sha256":"${apkSha.uppercase()}"}]} -->""" to null,
            """<!-- m7a:release-manifest {"v":1,"tag":"v2026.12.26","assets":[{"name":"a.apk","platform":"android","arch":"universal","type":"full","size":1,"sha256":"$apkSha"},{"name":"a.apk","platform":"android","arch":"universal","type":"full","size":2,"sha256":"$macDmgSha"}]} -->""" to null,
            "$sampleManifestComment\n$sampleManifestComment" to null,
        )
        for ((body, expectedTag) in invalidCases) {
            assertNull("应拒绝无效清单: $body", parseReleaseManifest(body, expectedTag = expectedTag))
        }
    }
}
