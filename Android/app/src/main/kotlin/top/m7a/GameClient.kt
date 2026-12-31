package top.m7a

/**
 * 手机上用来玩星穹铁道的 App，id 写入共享配置 adb_game_client。
 * 与 module/game_clients.py 的 GAME_CLIENTS 一一对应，tests/test_tasks/test_android_entry.py 会对照。
 * packageName 为空的是暂不支持的客户端，界面里显示为灰色。新增包名时同步 AndroidManifest.xml 的 queries。
 */
enum class GameClient(
    val id: String,
    val packageName: String?,
    val cloud: Boolean = false,
    val label: Int = R.string.client_unsupported,
) {
    CN("cn", "com.miHoYo.hkrpg", label = R.string.client_cn),
    CLOUD("cloud", "com.miHoYo.cloudgames.hkrpg", cloud = true, label = R.string.client_cloud),
    BILIBILI("bilibili", "com.miHoYo.hkrpg.bilibili", label = R.string.client_bilibili),
    GLOBAL("global", "com.HoYoverse.hkrpgoversea", label = R.string.client_global);

    val available: Boolean
        get() = packageName != null

    val server: String
        get() = if (this == GLOBAL) "global" else "cn"
}
