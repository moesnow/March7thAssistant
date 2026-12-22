package top.m7a

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test
import java.util.zip.ZipException

class AppSignatureTest {
    private val official = "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    private val other = "fedcba9876543210fedcba9876543210fedcba9876543210fedcba9876543210"

    @Test
    fun normalizesValidSha256AndRejectsInvalidValues() {
        val colonSeparated = official.chunked(2).joinToString(":").uppercase()
        assertEquals(official, normalizeCertificateSha256("  $colonSeparated  "))
        assertNull(normalizeCertificateSha256(null))
        assertNull(normalizeCertificateSha256(""))
        assertNull(normalizeCertificateSha256("   "))
        assertNull(normalizeCertificateSha256("1234"))
        assertNull(normalizeCertificateSha256("z".repeat(64)))
    }

    @Test
    fun evaluatesReleaseLocalAndDebugSignatures() {
        val verified = evaluateAppSignature(
            expectedSha256 = official.uppercase(),
            actualCertificates = listOf(official),
            isDebugBuild = false,
            apkSizeBytes = 177_174_276L,
        )
        assertEquals(AppSignatureStatus.VERIFIED, verified.status)
        assertFalse(verified.shouldWarnOnLaunch)
        assertEquals("0123456789abcdef", verified.signerPrefix)
        assertEquals(177_174_276L, verified.apkSizeBytes)

        val unofficial = evaluateAppSignature(
            expectedSha256 = official,
            actualCertificates = listOf(other),
            isDebugBuild = false,
            apkSizeBytes = 177_100_000L,
        )
        assertEquals(AppSignatureStatus.UNOFFICIAL, unofficial.status)
        assertTrue(unofficial.shouldWarnOnLaunch)
        assertEquals("fedcba9876543210", unofficial.signerPrefix)

        // 多证书里只要有一个不是官方证书，也按非官方处理。
        val mixed = evaluateAppSignature(
            expectedSha256 = official,
            actualCertificates = listOf(official, other),
            isDebugBuild = false,
        )
        assertEquals(AppSignatureStatus.UNOFFICIAL, mixed.status)
        assertTrue(mixed.shouldWarnOnLaunch)

        // 系统返回了包信息但没有任何签名证书。
        val empty = evaluateAppSignature(
            expectedSha256 = official,
            actualCertificates = emptyList(),
            isDebugBuild = false,
        )
        assertEquals(AppSignatureStatus.UNOFFICIAL, empty.status)
        assertTrue(empty.shouldWarnOnLaunch)

        // 读取系统包信息失败时只记录诊断，不误弹警告。
        val readFailed = evaluateAppSignature(
            expectedSha256 = official,
            actualCertificates = null,
            isDebugBuild = false,
            apkSizeBytes = 1234L,
        )
        assertEquals(AppSignatureStatus.READ_FAILED, readFailed.status)
        assertFalse(readFailed.shouldWarnOnLaunch)
        assertNull(readFailed.signerPrefix)

        // 本地自编译未注入官方证书指纹，跳过校验且不弹窗。
        val selfBuilt = evaluateAppSignature(
            expectedSha256 = "",
            actualCertificates = listOf(other),
            isDebugBuild = false,
            apkSizeBytes = 1234L,
        )
        assertEquals(AppSignatureStatus.UNCHECKED, selfBuilt.status)
        assertFalse(selfBuilt.shouldWarnOnLaunch)
        assertEquals("fedcba9876543210", selfBuilt.signerPrefix)

        // Debug 构建即使传了官方指纹也不弹窗。
        val debugBuild = evaluateAppSignature(
            expectedSha256 = official,
            actualCertificates = listOf(other),
            isDebugBuild = true,
        )
        assertEquals(AppSignatureStatus.UNCHECKED, debugBuild.status)
        assertFalse(debugBuild.shouldWarnOnLaunch)
    }

    @Test
    fun promptGateReopensOnLaunchAndBackgroundReturnWithoutDuplicatingOnConfigChange() {
        val gate = UnofficialSignaturePromptGate(shouldWarn = true)
        assertFalse(gate.visible)
        assertTrue(gate.armed)

        // 冷启动打开软件：弹出警告。
        assertTrue(gate.onStart())
        assertTrue(gate.visible)
        assertFalse(gate.armed)

        // 仍在弹窗状态时旋转屏幕：恢复后保持显示，不丢状态。
        gate.onStop(changingConfigurations = true)
        assertFalse(gate.armed)
        val rotatedWhileOpen = UnofficialSignaturePromptGate(
            shouldWarn = true,
            initialVisible = gate.visible,
            initialArmed = gate.armed,
        )
        assertTrue(rotatedWhileOpen.onStart())

        // 点「我知道了，继续使用」关闭后旋转屏幕：不再重复弹出。
        rotatedWhileOpen.onDismiss()
        assertFalse(rotatedWhileOpen.visible)
        rotatedWhileOpen.onStop(changingConfigurations = true)
        val rotatedAfterDismiss = UnofficialSignaturePromptGate(
            shouldWarn = true,
            initialVisible = rotatedWhileOpen.visible,
            initialArmed = rotatedWhileOpen.armed,
        )
        assertFalse(rotatedAfterDismiss.onStart())

        // 切回后台后再次打开软件：重新弹出。
        rotatedAfterDismiss.onStop(changingConfigurations = false)
        assertTrue(rotatedAfterDismiss.armed)
        assertTrue(rotatedAfterDismiss.onStart())
        assertTrue(rotatedAfterDismiss.visible)

        // 后台期间进程被回收、重新创建 Activity 后进入前台：同样重新弹出。
        rotatedAfterDismiss.onDismiss()
        rotatedAfterDismiss.onStop(changingConfigurations = false)
        val recreatedAfterBackground = UnofficialSignaturePromptGate(
            shouldWarn = true,
            initialVisible = rotatedAfterDismiss.visible,
            initialArmed = rotatedAfterDismiss.armed,
        )
        assertTrue(recreatedAfterBackground.onStart())
    }

    @Test
    fun promptGateStaysSilentForOfficialOrSelfBuiltApp() {
        val gate = UnofficialSignaturePromptGate(shouldWarn = false)
        assertFalse(gate.onStart())
        gate.onStop(changingConfigurations = false)
        assertFalse(gate.onStart())
    }

    @Test
    fun formatsSignatureReportFieldsAndSummary() {
        val unofficial = AppSignatureCheck(AppSignatureStatus.UNOFFICIAL, other, 177_174_276L)
        val fields = unofficial.reportFields()
        assertEquals(
            mapOf(
                "signature_status" to "unofficial",
                "signature_sha256_prefix" to "fedcba9876543210",
                "apk_size_bytes" to 177_174_276L,
            ),
            fields,
        )
        assertEquals(
            "非官方签名（可能被重新签名或二次打包）（指纹 fedcba9876543210，APK 大小 177174276 字节）",
            formatAppSignatureSummary(fields),
        )
        assertEquals("官方签名", formatAppSignatureSummary(mapOf("signature_status" to "verified")))
        assertEquals("未校验（本地自编译或调试包）", formatAppSignatureSummary(mapOf("signature_status" to "unchecked")))
        assertEquals("读取失败", formatAppSignatureSummary(mapOf("signature_status" to "read_failed")))
        assertNull(formatAppSignatureSummary(emptyMap<String, Any?>()))
    }

    @Test
    fun detectsApkCorruptedThrowables() {
        assertTrue(isApkCorruptedThrowable(ZipException("invalid CEN header")))
        assertTrue(isApkCorruptedThrowable(RuntimeException("outer", ZipException("bad crc"))))
        assertTrue(isApkCorruptedThrowable(RuntimeException("BadZipFile: Bad magic number for file header")))
        assertFalse(isApkCorruptedThrowable(IllegalStateException("timeout")))
    }
}
