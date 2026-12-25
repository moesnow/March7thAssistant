package top.m7a.ui

import android.os.SystemClock
import androidx.activity.compose.BackHandler
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.keyframes
import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawWithCache
import androidx.compose.ui.draw.paint
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.drawscope.translate
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import kotlin.math.PI
import kotlin.math.sin
import kotlinx.coroutines.launch
import top.m7a.R

@Composable
internal fun assistantName() = tr(if (LocalEvernight.current) R.string.evernight_app_name else R.string.app_name)

@Composable
internal fun themeArt(ordinary: Int): Int = if (!LocalEvernight.current) ordinary else when (ordinary) {
    R.drawable.chibi_full -> R.drawable.evernight_full
    R.drawable.chibi_typing -> R.drawable.evernight_typing
    R.drawable.chibi_wave -> R.drawable.evernight_wave
    R.drawable.chibi_lost -> R.drawable.evernight_lost
    R.drawable.overview_ok -> R.drawable.evernight_overview_ok
    R.drawable.chibi_ok -> R.drawable.evernight_ok
    else -> ordinary
}

@Composable
internal fun MascotImage(
    reference: Int, artwork: Int, description: String?, modifier: Modifier,
    alignment: Alignment = Alignment.Center,
) {
    // 原图的固有尺寸决定布局，帽尖不挤占正文空间。
    Box(modifier.paint(painterResource(reference), contentScale = ContentScale.Fit, alpha = 0f)) {
        val image = painterResource(artwork)
        Image(image, description, Modifier.matchParentSize().withChristmasHat(artwork, image.intrinsicSize, alignment),
            alignment = alignment)
    }
}

internal fun brandLogoResource(evernight: Boolean, christmas: Boolean): Int = when {
    christmas && evernight -> R.drawable.christmas_evernight_logo
    christmas -> R.drawable.christmas_brand_logo
    evernight -> R.drawable.evernight_logo
    else -> R.drawable.brand_logo
}

@Composable
internal fun BrandLogo(artSize: Dp = 36.dp, cornerRadius: Dp = 10.dp) {
    val appearance = LocalAppearance.current
    val tilt = remember { Animatable(0f) }
    val scope = rememberCoroutineScope()
    val logo = painterResource(brandLogoResource(LocalEvernight.current, LocalChristmas.current))
    Image(
        logo, assistantName(),
        Modifier.size(artSize).clickable(interactionSource = null, indication = null, role = Role.Button) {
            appearance.tap(TapSource.LOGO)
            scope.launch {
                tilt.snapTo(0f)
                tilt.animateTo(0f, keyframes {
                    durationMillis = 440
                    (-14f) at 70
                    12f at 150
                    (-8f) at 238
                    5f at 326
                })
            }
        }.graphicsLayer { rotationZ = tilt.value }.clip(RoundedCornerShape(cornerRadius)),
    )
}

/** 忆灵绘在容器的背景上，尺寸和点击范围由原有内容决定。 */
@Composable
internal fun Modifier.evernightBackground(alpha: Float = 0.38f, snowy: Boolean = false): Modifier {
    if (!LocalEvernight.current) return this
    val artwork = eveyArtwork(R.drawable.evey_folded, R.drawable.christmas_folded, snowy)
    return drawWithCache {
        val ratio = artwork.intrinsicSize.width / artwork.intrinsicSize.height
        val width = minOf(84.dp.toPx(), size.width, size.height * ratio)
        val height = width / ratio
        val left = (size.width - 4.dp.toPx() - width).coerceAtLeast(0f)
        val top = (size.height - height) / 2
        onDrawBehind {
            translate(left, top) { with(artwork) { draw(Size(width, height), alpha = alpha) } }
        }
    }
}

/** 与桌面共用忆灵原画和 5.2 秒的动画曲线。仅绘制，触摸仍交给下方的界面。 */
@Composable
internal fun EvernightIntro(appearance: Appearance) {
    fun elapsed() = ((SystemClock.elapsedRealtime() - appearance.introStartedAt) / INTRO_MS.toFloat()).coerceIn(0f, 1f)
    var progress by remember(appearance) { mutableFloatStateOf(elapsed()) }
    LaunchedEffect(appearance) {
        while (progress < 1f) {
            withFrameNanos {
                progress = elapsed()
                if (progress >= 0.5f) appearance.reveal()
            }
        }
        appearance.finishIntro()
    }
    BackHandler(onBack = appearance::finishIntro)
    BoxWithConstraints(Modifier.fillMaxSize(), contentAlignment = Alignment.Center) {
        val stageWidth = minOf(maxWidth, 620.dp)
        val stageHeight = minOf(maxHeight, 420.dp)
        Image(
            painterResource(R.drawable.evey_floating), tr(R.string.evernight_intro),
            Modifier.size(stageWidth * 0.82f, stageHeight * 0.80f).graphicsLayer {
                val t = progress
                val fade = minOf(1f, t / 0.15f, (1f - t) / 0.2f).coerceAtLeast(0f)
                val wave = sin(4 * PI * t).toFloat()
                alpha = fade * fade * (3f - 2f * fade)
                translationX = stageWidth.toPx() * 0.1f * (t - 0.5f)
                translationY = 14.dp.toPx() * wave
                rotationZ = 3.5f * sin(2 * PI * t).toFloat()
                scaleX = 1f + 0.025f * wave
                scaleY = scaleX
            },
        )
    }
}
