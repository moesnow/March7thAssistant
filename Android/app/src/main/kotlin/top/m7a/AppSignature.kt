package top.m7a

import android.content.Context
import android.content.pm.PackageManager
import java.io.File
import java.util.Locale
import java.util.zip.ZipException

private val CERT_SHA256 = Regex("^[0-9a-f]{64}$")

/** 当前已安装 APK 的离线签名校验结果。 */
internal enum class AppSignatureStatus {
    /** 正式发版构建，且所有签名证书均与内置官方证书 SHA-256 一致。 */
    VERIFIED,
    /** 正式发版构建，但当前安装包签名与官方证书不一致（例如下载损坏后手动重签或第三方二次打包）。 */
    UNOFFICIAL,
    /** 调试构建或本地自编译（未注入官方证书指纹），跳过校验且不弹窗。 */
    UNCHECKED,
    /** 读取系统包签名信息失败，只记诊断，不误弹非官方签名警告。 */
    READ_FAILED,
}

internal data class AppSignatureCheck(
    val status: AppSignatureStatus,
    val signerSha256: String? = null,
    val apkSizeBytes: Long? = null,
) {
    /** 仅对注入了官方指纹的正式构建中签名不匹配的安装包弹出警告。 */
    val shouldWarnOnLaunch: Boolean
        get() = status == AppSignatureStatus.UNOFFICIAL

    val signerPrefix: String?
        get() = signerSha256?.takeIf { it.isNotEmpty() }?.take(16)

    /** 写入反馈包与一键上报的 environment.app，方便一眼识别是否为重签包。 */
    fun reportFields(): Map<String, Any?> = linkedMapOf<String, Any?>(
        "signature_status" to status.name.lowercase(Locale.ROOT),
    ).apply {
        signerPrefix?.let { put("signature_sha256_prefix", it) }
        apkSizeBytes?.takeIf { it > 0 }?.let { put("apk_size_bytes", it) }
    }
}

internal fun normalizeCertificateSha256(raw: String?): String? =
    raw?.trim()?.replace(":", "")?.lowercase(Locale.ROOT)?.takeIf(CERT_SHA256::matches)

internal fun evaluateAppSignature(
    expectedSha256: String?,
    actualCertificates: List<String>?,
    isDebugBuild: Boolean,
    apkSizeBytes: Long? = null,
): AppSignatureCheck {
    val normalizedActual = actualCertificates?.mapNotNull(::normalizeCertificateSha256)
    val primarySigner = normalizedActual?.firstOrNull()
    val validSize = apkSizeBytes?.takeIf { it > 0 }
    if (isDebugBuild) {
        return AppSignatureCheck(AppSignatureStatus.UNCHECKED, primarySigner, validSize)
    }
    val expected = normalizeCertificateSha256(expectedSha256)
        ?: return AppSignatureCheck(AppSignatureStatus.UNCHECKED, primarySigner, validSize)
    if (normalizedActual == null) {
        return AppSignatureCheck(AppSignatureStatus.READ_FAILED, null, validSize)
    }
    val verified = normalizedActual.isNotEmpty() && normalizedActual.all { it == expected }
    val status = if (verified) AppSignatureStatus.VERIFIED else AppSignatureStatus.UNOFFICIAL
    return AppSignatureCheck(status, primarySigner, validSize)
}

/**
 * 控制「每次打开软件都弹窗警告」的生命周期状态机：
 * - 冷启动进入前台、或退回后台后再次打开软件时重新弹出；
 * - 屏幕旋转、深色模式切换等配置变更不重复弹出，也不丢失当前展开状态。
 */
internal class UnofficialSignaturePromptGate(
    private val shouldWarn: Boolean,
    initialVisible: Boolean = false,
    initialArmed: Boolean = true,
) {
    var visible: Boolean = initialVisible
        private set
    var armed: Boolean = initialArmed
        private set

    fun onStart(): Boolean {
        if (armed) {
            armed = false
            if (shouldWarn) visible = true
        }
        return visible
    }

    fun onDismiss() {
        visible = false
    }

    fun onStop(changingConfigurations: Boolean) {
        if (!changingConfigurations) {
            armed = true
        }
    }
}

internal fun formatAppSignatureSummary(app: Map<*, *>): String? {
    val status = (app["signature_status"] as? String)?.trim()?.lowercase(Locale.ROOT) ?: return null
    val label = when (status) {
        "verified" -> "官方签名"
        "unofficial" -> "非官方签名（可能被重新签名或二次打包）"
        "unchecked" -> "未校验（本地自编译或调试包）"
        "read_failed" -> "读取失败"
        else -> status
    }
    val details = buildList {
        (app["signature_sha256_prefix"] as? String)?.takeIf { it.isNotBlank() }?.let { add("指纹 $it") }
        (app["apk_size_bytes"] as? Number)?.toLong()?.takeIf { it > 0 }?.let { add("APK 大小 $it 字节") }
    }
    return if (details.isEmpty()) label else "$label（${details.joinToString("，")}）"
}

@Suppress("DEPRECATION")
internal fun Context.checkAppSignature(
    expectedSha256: String = BuildConfig.OFFICIAL_RELEASE_CERT_SHA256,
    isDebugBuild: Boolean = BuildConfig.DEBUG,
): AppSignatureCheck {
    val apkSizeBytes = runCatching {
        applicationInfo?.sourceDir?.takeIf { it.isNotBlank() }?.let { File(it).length().takeIf { len -> len > 0 } }
    }.getOrNull()
    val actualCertificates = runCatching {
        val info = packageManager.getPackageInfo(
            packageName,
            PackageManager.GET_SIGNING_CERTIFICATES or PackageManager.GET_SIGNATURES,
        )
        val signers = info.signingInfo?.apkContentsSigners?.takeIf { it.isNotEmpty() } ?: info.signatures
        signers?.map { certificateSha256(it.toByteArray()) }.orEmpty()
    }.getOrNull()
    return evaluateAppSignature(expectedSha256, actualCertificates, isDebugBuild, apkSizeBytes)
}

/** 识别安装包内置运行库或 project.zip 损坏导致的解压/导入异常（含 Chaquopy PyException 包装）。 */
internal fun isApkCorruptedThrowable(error: Throwable): Boolean {
    val visited = HashSet<Throwable>()
    var current: Throwable? = error
    while (current != null && visited.add(current)) {
        if (current is ZipException || current.message?.contains("BadZipFile") == true) {
            return true
        }
        current = current.cause
    }
    return false
}
