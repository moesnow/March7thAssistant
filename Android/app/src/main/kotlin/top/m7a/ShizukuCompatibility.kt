package top.m7a

internal fun needsAndroid17ShizukuWarning(sdk: Int, manager: ShizukuManagerInfo?, permission: PermissionState): Boolean =
    sdk >= 37 && permission != PermissionState.READY && manager != null &&
        manager.packageName == SHIZUKU_MANAGER_PACKAGE && manager.versionCode <= 1086 &&
        manager.certificates.isNotEmpty() && manager.certificates.all { it.equals(OFFICIAL_SHIZUKU_CERTIFICATE, ignoreCase = true) }

/** 官方 13.6.0 的 versionCode。比它旧的 13.5.x 和基于它的分支在 Android 17 上运行中会停止服务。 */
private const val SHIZUKU_13_6_0 = 1086L

/**
 * Android 17 上装的是任务开始后会自己停止的旧版 Shizuku。上报里官方 13.5.4 和其他签名的 13.6.3-beta（1081）
 * 都在打开游戏前后停止服务，官方 13.6.0 和内置兼容版没有，所以只看版本、不看签名，也不管此刻是否已就绪。
 */
internal fun shizukuStopsOnAndroid17(sdk: Int, manager: ShizukuManagerInfo?): Boolean =
    sdk >= 37 && manager != null && manager.packageName == SHIZUKU_MANAGER_PACKAGE && manager.versionCode < SHIZUKU_13_6_0
