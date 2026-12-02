package top.m7a.ui

import android.os.SystemClock
import androidx.activity.compose.BackHandler
import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.keyframes
import androidx.compose.foundation.Image
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxWithConstraints
import androidx.compose.foundation.layout.absolutePadding
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.runtime.staticCompositionLocalOf
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Alignment
import androidx.compose.ui.AbsoluteAlignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.positionInRoot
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
    R.drawable.brand_logo -> R.drawable.evernight_logo
    R.drawable.chibi_full -> R.drawable.evernight_full
    R.drawable.chibi_typing -> R.drawable.evernight_typing
    R.drawable.chibi_wave -> R.drawable.evernight_wave
    R.drawable.chibi_lost -> R.drawable.evernight_lost
    R.drawable.overview_ok -> R.drawable.evernight_overview_ok
    R.drawable.chibi_ok -> R.drawable.evernight_ok
    else -> ordinary
}

@Composable
internal fun BrandLogo(artSize: Dp = 36.dp) {
    val appearance = LocalAppearance.current
    val tilt = remember { Animatable(0f) }
    val scope = rememberCoroutineScope()
    Box(
        Modifier.size(maxOf(48.dp, artSize)).clickable(interactionSource = null, indication = null, role = Role.Button) {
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
        },
        contentAlignment = Alignment.Center,
    ) {
        Image(
            painterResource(themeArt(R.drawable.brand_logo)), assistantName(),
            Modifier.size(artSize).graphicsLayer { rotationZ = tilt.value }.clip(RoundedCornerShape(10.dp)),
        )
    }
}

internal val LocalTitleArtworkSpace = staticCompositionLocalOf<Modifier> { Modifier }

/** 正文居中限宽，标题装饰对齐状态栏右边。标题滚动时装饰跟随离开视口。 */
@Composable
internal fun PageFrame(content: @Composable () -> Unit) {
    var frameTop by remember { mutableFloatStateOf(0f) }
    var titleTop by remember { mutableFloatStateOf(Float.NaN) }
    val active = LocalEvernight.current
    BoxWithConstraints(Modifier.fillMaxSize().clipToBounds().onGloballyPositioned { frameTop = it.positionInRoot().y }) {
        val pageWidth = 640.dp
        val artWidth = 84.dp
        val endMargin = 12.dp
        val gutter = ((maxWidth - pageWidth) / 2).coerceAtLeast(0.dp)
        val headerSpace = remember(active, gutter) {
            if (active) Modifier.onGloballyPositioned { titleTop = it.positionInRoot().y }
                .absolutePadding(right = (artWidth + endMargin - gutter).coerceAtLeast(0.dp))
            else Modifier
        }
        CompositionLocalProvider(LocalTitleArtworkSpace provides headerSpace) {
            Box(Modifier.align(Alignment.TopCenter).widthIn(max = pageWidth).fillMaxSize()) { content() }
        }
        if (active) {
            Image(painterResource(R.drawable.evey_folded), null,
                Modifier.align(AbsoluteAlignment.TopRight).absolutePadding(right = endMargin)
                    .size(artWidth, 42.dp).graphicsLayer {
                        alpha = if (titleTop.isFinite()) 0.82f else 0f
                        translationY = if (titleTop.isFinite()) titleTop - frameTop + 3.dp.toPx() else 0f
                    })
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
