package top.m7a

import android.content.Context
import android.content.pm.PackageManager
import rikka.sui.Sui
import java.security.MessageDigest
import java.util.Locale

internal const val SHIZUKU_MANAGER_PACKAGE = "moe.shizuku.privileged.api"
internal const val OFFICIAL_SHIZUKU_CERTIFICATE = "268b5590e868fb08bae7e0ac413564cd1ff88f5ccff74af9dbd0dc918e30db30"
internal const val THEDJCHI_SHIZUKU_CERTIFICATE = "947e81ed49d6cde4006bd64b94ab69e63f50074ce01451d1bf30acb14e591f37"

internal data class ShizukuManagerInfo(
    val packageName: String,
    val versionName: String?,
    val versionCode: Long,
    val certificates: List<String>,
)

internal fun certificateSha256(certificate: ByteArray): String =
    MessageDigest.getInstance("SHA-256").digest(certificate).joinToString("") { "%02x".format(it) }

internal fun shizukuSignerLabel(sha256: String): String = when (val digest = sha256.lowercase(Locale.ROOT)) {
    OFFICIAL_SHIZUKU_CERTIFICATE -> "官方 RikkaApps"
    THEDJCHI_SHIZUKU_CERTIFICATE -> "thedjchi"
    else -> "其他签名 ${digest.take(16)}"
}

internal fun ShizukuManagerInfo.logDescription(): String {
    val signers = certificates.joinToString("、", transform = ::shizukuSignerLabel).ifEmpty { "签名未知" }
    return "$packageName $versionName ($versionCode), $signers"
}

internal fun Context.readShizukuManager(packageName: String): ShizukuManagerInfo? {
    // 签名读取失败时仍保留已安装包的版本，不能阻碍服务启动。
    val info = try {
        packageManager.getPackageInfo(packageName, PackageManager.GET_SIGNING_CERTIFICATES)
    } catch (_: PackageManager.NameNotFoundException) {
        return null
    } catch (_: Exception) {
        runCatching { packageManager.getPackageInfo(packageName, 0) }.getOrNull() ?: return null
    }
    val certificates = runCatching {
        info.signingInfo?.apkContentsSigners?.map { certificateSha256(it.toByteArray()) }.orEmpty()
    }.getOrDefault(emptyList())
    return ShizukuManagerInfo(packageName, info.versionName, info.longVersionCode, certificates)
}

/** 手机上正在用的授权服务：权限引导按它写按钮和手动授权的步骤。Sui 没有管理应用，[packageName] 为空。 */
data class ShizukuApp(val packageName: String?, val label: String)

/** 使用统计里的授权服务代号，和服务端 policy.py 的 SHIZUKU_MANAGERS 一致。只报代号，不报包名和签名。 */
internal fun shizukuUsageManager(app: ShizukuApp?, manager: ShizukuManagerInfo?): String {
    if (app == null) return "unknown"
    return when (app.packageName) {
        null -> "sui"
        SHIZUKU_MANAGER_PACKAGE -> {
            val signers = manager?.certificates.orEmpty()
            when {
                signers.isEmpty() -> "shizuku_other"
                signers.all { it.equals(OFFICIAL_SHIZUKU_CERTIFICATE, ignoreCase = true) } -> "shizuku"
                signers.all { it.equals(THEDJCHI_SHIZUKU_CERTIFICATE, ignoreCase = true) } -> "shizuku_thedjchi"
                else -> "shizuku_other"
            }
        }
        "roro.stellar.manager" -> "stellar"
        "kerneldroid.nightzuku" -> "nightzuku"
        "com.hamondev.shevery" -> "shevery"
        "com.churan.shizako" -> "shizako"
        "eu.darken.porter" -> "porter"
        else -> "unknown"
    }
}

/** 和「打开 Shizuku」按钮打开的是同一个：第一个能启动的管理应用；都没有时看是不是 Sui。 */
internal fun Context.shizukuApp(): ShizukuApp? {
    for (packageName in DeviceAccess.SHIZUKU_MANAGER_PACKAGES) {
        if (packageManager.getLaunchIntentForPackage(packageName) == null) continue
        val label = runCatching {
            packageManager.getApplicationLabel(packageManager.getApplicationInfo(packageName, 0)).toString()
        }.getOrNull()
        if (!label.isNullOrBlank()) return ShizukuApp(packageName, label)
    }
    return if (runCatching { Sui.isSui() }.getOrDefault(false)) ShizukuApp(null, "Sui") else null
}
