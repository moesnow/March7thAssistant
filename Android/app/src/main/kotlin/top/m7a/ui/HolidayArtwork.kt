package top.m7a.ui

import androidx.annotation.DrawableRes
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.animate
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.interaction.collectIsPressedAsState
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.absoluteOffset
import androidx.compose.foundation.layout.size
import androidx.compose.material3.MaterialTheme
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.AbsoluteAlignment
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.MotionDurationScale
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.ColorFilter
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.TransformOrigin
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.graphics.drawscope.scale
import androidx.compose.ui.graphics.drawscope.translate
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.graphics.painter.Painter
import androidx.compose.ui.graphics.toPixelMap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.imageResource
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.DpOffset
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import kotlin.coroutines.coroutineContext
import kotlin.math.PI
import kotlin.math.abs
import kotlin.math.cos
import kotlin.math.roundToInt
import kotlin.math.sin
import top.m7a.R

private val HolidayArtWidth = 168.dp

/** 各用途独立。横幅按实际模式选择，头饰跟随已回退到的角色原图。 */
internal data class HolidayArt(
    @param:DrawableRes val logo: Int,
    @param:DrawableRes val evernightLogo: Int,
    @param:DrawableRes val hat: Int,
    @param:DrawableRes val evernightHat: Int = hat,
    @param:DrawableRes val folded: Int? = null,
    @param:DrawableRes val wide: Int? = null,
    val light: HolidayBanner,
    val dark: HolidayBanner,
    val evernight: HolidayBanner,
) {
    fun banner(mode: DisplayMode) = when (mode) {
        DisplayMode.LIGHT -> light
        DisplayMode.DARK -> dark
        DisplayMode.EVERNIGHT -> evernight
    }

    @DrawableRes
    fun hatFor(art: Int) = if (art in evernightPoses.values) evernightHat else hat
}

internal data class HolidayBanner(
    @param:DrawableRes val image: Int?,
    @param:DrawableRes val ornament: Int? = null,
    val pivotX: Dp = 34.06.dp,
) {
    // 以横幅右上角为原点。底图随屏宽缩放，文字换行只拉长中段，吊线仍固定在上沿。
    fun pivot(scale: Float) = DpOffset((pivotX - HolidayArtWidth) * scale, 17.275.dp * scale)
}

internal suspend fun swingOrnament(from: Float, frame: (angle: Float, hold: Boolean) -> Unit) {
    if (coroutineContext[MotionDurationScale]?.scaleFactor == 0f) {
        frame(0f, true)
        delay(300)
        frame(0f, false)
        return
    }
    // 再点时从当前角度反向起摆，在首个四分之一周期内平滑消去上次的偏移。
    val amplitude = if (from > 0f) -18f else 18f
    animate(0f, 1f, animationSpec = tween(900, easing = LinearEasing)) { progress, _ ->
        val carry = (1f - 8f * progress).coerceAtLeast(0f)
        val decay = 1f - progress
        val swing = amplitude * decay * decay * sin(4 * PI * progress).toFloat()
        frame(from * carry * carry + swing, progress < 1f / 3f)
    }
}

internal suspend fun fadeOrnament(from: Float, lit: Boolean, frame: (Float) -> Unit) {
    val target = if (lit) 1f else 0f
    if (from == 0f || from == target || coroutineContext[MotionDurationScale]?.scaleFactor == 0f) {
        frame(target)
        return
    }
    val duration = if (lit) 90 else 600
    animate(from, target, animationSpec = tween(duration, easing = { t -> t * t * (3f - 2f * t) })) { value, _ ->
        frame(value)
    }
}

@Composable
private fun HangingOrnament(banner: HolidayBanner, label: String, scale: Float, modifier: Modifier) {
    val image = banner.ornament ?: return
    val interactions = remember { MutableInteractionSource() }
    val pressed by interactions.collectIsPressedAsState()
    var taps by remember { mutableIntStateOf(0) }
    var angle by remember { mutableFloatStateOf(0f) }
    // 松手即接续高光，摆动前 300 ms 保持亮起。取消按压不会触发点击。
    var holding by remember(taps) { mutableStateOf(taps > 0) }
    LaunchedEffect(taps) {
        if (taps > 0) swingOrnament(angle) { rotation, hold ->
            angle = rotation
            holding = hold
        }
    }
    // 仅在明暗目标变化时过渡，连点或迅速松手都不会打断亮度回升。
    val lit = pressed || holding
    var glow by remember { mutableFloatStateOf(0f) }
    LaunchedEffect(lit) { fadeOrnament(glow, lit) { glow = it } }
    val highlight = if (lit && glow == 0f) 1f else glow
    val pivot = banner.pivot(scale)
    // 40 × 44 dp 原图的吊线起点为 (20, 1)。仅旋转图像，点击区域始终留在原位。
    Image(
        painterResource(image), label,
        modifier.absoluteOffset(x = pivot.x + 20.dp * scale, y = pivot.y - 1.dp * scale)
            .size(40.dp * scale, 44.dp * scale)
            .clickable(interactionSource = interactions, indication = null, role = Role.Button) { taps++ }
            .graphicsLayer {
                transformOrigin = TransformOrigin(.5f, 1f / 44f)
                rotationZ = angle
            },
        contentScale = ContentScale.FillBounds,
        colorFilter = if (highlight > 0f) ColorFilter.tint(Color.White.copy(alpha = .24f * highlight), BlendMode.SrcAtop) else null,
    )
}

/** 168 × 160 dp 的原图左边留 20 dp 渐隐，只有中间无图案的窄带可拉伸。 */
@Composable
internal fun HolidayHero(artWidth: Dp, modifier: Modifier) {
    val holiday = LocalHoliday.current ?: return
    val mode = LocalBrand.current.mode
    val banner = holiday.artwork.banner(mode)
    val image = banner.image ?: return
    val scale = artWidth / HeroArtWidth
    Box(modifier.clip(MaterialTheme.shapes.extraLarge)) {
        HolidayBackdrop(image, HolidayArtWidth * scale, Modifier.matchParentSize())
        // 置于主题捷径与人偶下方，保留上层命中顺序和页面原有的滚动手势。
        key(holiday, mode, banner.ornament) {
            HangingOrnament(banner, tr(holiday.definition.ornamentLabel), scale, Modifier.align(AbsoluteAlignment.TopRight))
        }
    }
}

@Composable
private fun HolidayBackdrop(@DrawableRes image: Int, artWidth: Dp, modifier: Modifier) {
    val art = ImageBitmap.imageResource(image)
    Canvas(modifier) {
        val width = artWidth.roundToPx()
        val height = size.height.roundToInt()
        val left = size.width.roundToInt() - width
        val scale = width.toFloat() / art.width
        // 上下两层分别贴边等比绘制。原图第 99 dp 处只有底色。
        val split = (art.height * 99f / HeroArtHeight.value).roundToInt()
        val upper = (split * scale).roundToInt()
        val lower = ((art.height - split) * scale).roundToInt().coerceAtMost(height - upper)
        fun slice(start: Int, rows: Int, y: Int, count: Int) {
            if (count <= 0 || width <= 0) return
            drawImage(art, IntOffset(0, start), IntSize(art.width, rows), IntOffset(left, y), IntSize(width, count))
        }
        slice(0, split, 0, upper)
        slice(split, 1, upper, height - upper - lower)
        slice(split, art.height - split, height - lower, lower)
    }
}

internal data class EveyArtwork(@param:DrawableRes val original: Int, @param:DrawableRes val overlay: Int?)

internal fun eveyArtwork(evernight: Boolean, holiday: HolidayArt?, wide: Boolean = false): EveyArtwork? = when {
    !evernight -> null
    wide -> EveyArtwork(R.drawable.evey_wide, holiday?.wide)
    else -> EveyArtwork(R.drawable.evey_folded, holiday?.folded)
}

/** 装饰与忆灵一起缩放，合成后再由标题栏或主题选项统一设置透明度。 */
@Composable
internal fun eveyPainter(wide: Boolean = false): Painter? {
    val art = eveyArtwork(LocalEvernight.current, LocalHoliday.current?.artwork, wide) ?: return null
    val base = painterResource(art.original)
    val layer = painterResource(art.overlay ?: return base)
    return remember(base, layer) {
        object : Painter() {
            override val intrinsicSize = base.intrinsicSize
            override fun DrawScope.onDraw() {
                with(base) { draw(size) }
                with(layer) { draw(size) }
            }
        }
    }
}

/** 左、上、宽都以实际插画宽度为单位，按帽子中心顺时针旋转。 */
internal data class HatPlacement(val left: Float, val top: Float, val width: Float, val degrees: Float = 0f) {
    private val radians = Math.toRadians(degrees.toDouble())
    private val sine = sin(radians).toFloat()
    private val cosine = cos(radians).toFloat()
    val headroom = (width * abs(sine) / 2f - top).coerceAtLeast(0f)

    // 把点击点逆旋转回帽子原图。帽檐下的空隙仍然透传滚动和按钮点击。
    fun toHat(point: Offset, aspect: Float): Offset {
        val height = width * aspect
        val dx = point.x - left - width / 2
        val dy = point.y - top - height / 2
        return Offset((dx * cosine + dy * sine) / width + .5f, (dy * cosine - dx * sine) / height + .5f)
    }
}

// 与桌面共用姿势的坐标保持一致。眩晕不经过 themeArt，长夜完成姿势以整张伞图为准。
internal fun hatPlacement(art: Int): HatPlacement? = when (art) {
    R.drawable.chibi_full -> HatPlacement(.01f, -.11f, .61f)
    R.drawable.chibi_typing -> HatPlacement(.18f, -.055f, .394f, 2f)
    R.drawable.chibi_wave -> HatPlacement(.057f, -.095f, .54f, 2f)
    R.drawable.chibi_lost -> HatPlacement(.035f, -.09f, .54f)
    R.drawable.chibi_dizzy -> HatPlacement(.018f, .181f, .402f, -4f)
    R.drawable.chibi_ok -> HatPlacement(.09f, -.055f, .45f, 2f)
    R.drawable.overview_ok -> HatPlacement(.065f, -.08f, .52f, 2f)
    R.drawable.evernight_full -> HatPlacement(.015f, -.064f, .60f, -2f)
    R.drawable.evernight_typing -> HatPlacement(.199f, -.041f, .432f, -4f)
    R.drawable.evernight_wave -> HatPlacement(.034f, .163f, .407f, -1f)
    R.drawable.evernight_lost -> HatPlacement(.02f, -.05f, .48f, -3f)
    R.drawable.evernight_ok -> HatPlacement(.14f, -.065f, .45f, -3f)
    R.drawable.evernight_overview_ok -> HatPlacement(.075f, -.044f, .42f, -3f)
    else -> null
}

internal class HolidayHat(val placement: HatPlacement, private val image: ImageBitmap) {
    fun hit(point: Offset, width: Float): Boolean {
        val p = placement.toHat(point / width, image.height.toFloat() / image.width)
        if (p.x !in 0f..<1f || p.y !in 0f..<1f) return false
        return image.toPixelMap((p.x * image.width).toInt(), (p.y * image.height).toInt(), 1, 1)[0, 0].alpha > .1f
    }

    fun draw(scope: DrawScope, width: Float) = with(scope) {
        val zoom = placement.width * width / image.width
        translate(placement.left * width, placement.top * width) {
            scale(zoom, pivot = Offset.Zero) {
                rotate(placement.degrees, pivot = Offset(image.width / 2f, image.height / 2f)) {
                    drawImage(image)
                }
            }
        }
    }
}

@Composable
internal fun holidayHat(art: Int): HolidayHat? {
    val holiday = LocalHoliday.current ?: return null
    val placement = remember(art) { hatPlacement(art) } ?: return null
    val image = ImageBitmap.imageResource(holiday.artwork.hatFor(art))
    return remember(placement, image) { HolidayHat(placement, image) }
}

/** 半身图沿用 Image 的 Fit 布局，帽尖可以伸出原图，控件尺寸和点击范围不变。 */
@Composable
internal fun Modifier.withHolidayHat(art: Int, source: Size, alignment: Alignment = Alignment.Center): Modifier {
    val hat = holidayHat(art) ?: return this
    return drawWithContent {
        drawContent()
        val scale = minOf(size.width / source.width, size.height / source.height)
        val fit = IntSize((source.width * scale).roundToInt(), (source.height * scale).roundToInt())
        val origin = alignment.align(fit, IntSize(size.width.roundToInt(), size.height.roundToInt()), layoutDirection)
        translate(origin.x.toFloat(), origin.y.toFloat()) { hat.draw(this, fit.width.toFloat()) }
    }
}
