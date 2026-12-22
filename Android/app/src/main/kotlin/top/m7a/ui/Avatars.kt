package top.m7a.ui

import android.content.Context
import android.graphics.BitmapFactory
import android.util.LruCache
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.produceState
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import java.util.zip.ZipInputStream
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import top.m7a.Catalog
import top.m7a.ChallengeMember
import top.m7a.R

/** Python 识别编队列表用的游戏截图，文件名就是角色键。界面直接从 project.zip 里借用，APK 里不另存一份。 */
private const val AVATAR_DIRECTORY = "assets/images/share/character/"

/** 圆角压得比较小，留住截图左上角的属性图标。 */
private val AvatarShape = RoundedCornerShape(percent = 16)

/** project.zip 里的条目对应的角色键（character_names.json 的英文键），不是头像时为 null。 */
internal fun avatarKey(entry: String): String? {
    if (!entry.startsWith(AVATAR_DIRECTORY) || !entry.endsWith(".png")) return null
    return entry.substring(AVATAR_DIRECTORY.length, entry.length - ".png".length).takeIf { it.isNotEmpty() && '/' !in it }
}

/**
 * 第一次用到时把整个头像目录（一百多张、约 2.7 MB）读进内存，之后按需解码，最近用过的留在缓存里。
 * 读不出来就当作没有头像，界面显示名字的第一个字。
 */
private object CharacterAvatars {
    private val lock = Mutex()
    @Volatile private var files: Map<String, ByteArray>? = null
    private val images = LruCache<String, ImageBitmap>(64)

    fun cached(key: String): ImageBitmap? = images.get(key)

    suspend fun load(context: Context, key: String): ImageBitmap? {
        images.get(key)?.let { return it }
        val bytes = files(context)[key] ?: return null
        return withContext(Dispatchers.Default) {
            BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap()
        }?.also { images.put(key, it) }
    }

    private suspend fun files(context: Context): Map<String, ByteArray> =
        files ?: lock.withLock {
            files ?: withContext(Dispatchers.IO) { read(context) }.also { files = it }
        }

    private fun read(context: Context): Map<String, ByteArray> = runCatching {
        val found = HashMap<String, ByteArray>()
        ZipInputStream(context.assets.open("project.zip").buffered()).use { zip ->
            while (true) {
                val entry = zip.nextEntry ?: break
                val key = avatarKey(entry.name)
                if (key != null) {
                    found[key] = zip.readBytes()
                } else if (found.isNotEmpty() && !entry.name.startsWith(AVATAR_DIRECTORY)) {
                    // stageProjectAssets 按路径排序打包，头像是连续的一段，读完就不用再解压后面的模型。
                    break
                }
            }
        }
        found
    }.getOrDefault(emptyMap())
}

private sealed interface AvatarImage {
    data object Loading : AvatarImage
    data object Missing : AvatarImage
    class Ready(val image: ImageBitmap) : AvatarImage
}

/** 角色头像：游戏编队列表里的方形头像，左上角带属性图标。读不到图时显示名字的第一个字。 */
@Composable
internal fun CharacterAvatar(key: String, name: String, modifier: Modifier = Modifier, size: Dp = 40.dp) {
    val context = LocalContext.current.applicationContext
    val avatar by produceState(CharacterAvatars.cached(key)?.let(AvatarImage::Ready) ?: AvatarImage.Loading, key) {
        value = CharacterAvatars.load(context, key)?.let(AvatarImage::Ready) ?: AvatarImage.Missing
    }
    val scheme = MaterialTheme.colorScheme
    Box(modifier.size(size).clip(AvatarShape).background(scheme.surfaceVariant), contentAlignment = Alignment.Center) {
        when (val current = avatar) {
            is AvatarImage.Ready -> Image(current.image, null, Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
            AvatarImage.Missing -> Text(name.take(1), style = MaterialTheme.typography.titleMedium, color = scheme.onSurfaceVariant)
            AvatarImage.Loading -> {}
        }
    }
}

/** 和头像同样大小的图标位，例如角色列表里的「移出队伍」。 */
@Composable
internal fun AvatarIcon(icon: ImageVector, modifier: Modifier = Modifier, size: Dp = 40.dp) {
    val scheme = MaterialTheme.colorScheme
    Box(modifier.size(size).clip(AvatarShape).background(scheme.surfaceVariant), contentAlignment = Alignment.Center) {
        Icon(icon, null, tint = scheme.onSurfaceVariant)
    }
}

/**
 * 队伍预览：按出场顺序一排头像，下面是「艾丝妲（开怪）· 景元 · 停云 · 藿藿」。
 * 名字逐个排，只在两个名字之间换行，窄屏上不会把一个名字拆成两行。secondary 用更小的灰字。
 */
@Composable
internal fun TeamPreview(
    team: List<ChallengeMember>,
    catalog: Catalog,
    modifier: Modifier = Modifier,
    avatarSize: Dp = 36.dp,
    secondary: Boolean = false,
) {
    val separator = tr(R.string.team_separator)
    val style = if (secondary) MaterialTheme.typography.bodySmall else MaterialTheme.typography.bodyMedium
    val color = if (secondary) MaterialTheme.colorScheme.onSurfaceVariant else MaterialTheme.colorScheme.primary
    Column(modifier.padding(top = 6.dp)) {
        Row(horizontalArrangement = Arrangement.spacedBy(6.dp)) {
            for (member in team) {
                CharacterAvatar(member.key, characterName(member.key, catalog), size = avatarSize)
            }
        }
        FlowRow(Modifier.padding(top = 4.dp)) {
            team.forEachIndexed { index, member ->
                val name = characterName(member.key, catalog)
                val label = if (member.technique == -1) tr(R.string.team_member_opener, name) else name
                Text(if (index < team.lastIndex) label + separator else label, style = style, color = color)
            }
        }
    }
}
