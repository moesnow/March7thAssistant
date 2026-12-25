package top.m7a.ui

import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.animate
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.animation.core.animateOffsetAsState
import androidx.compose.animation.core.spring
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.focusable
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.WindowInsets
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.safeDrawing
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.MotionDurationScale
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Rect
import androidx.compose.ui.graphics.GraphicsLayerScope
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.Matrix
import androidx.compose.ui.graphics.TransformOrigin
import androidx.compose.ui.graphics.toPixelMap
import androidx.compose.ui.input.key.Key
import androidx.compose.ui.input.key.KeyEventType
import androidx.compose.ui.input.key.key
import androidx.compose.ui.input.key.onKeyEvent
import androidx.compose.ui.input.key.type
import androidx.compose.ui.input.pointer.PointerEventPass
import androidx.compose.ui.input.pointer.PointerType
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.Layout
import androidx.compose.ui.layout.LayoutCoordinates
import androidx.compose.ui.layout.onGloballyPositioned
import androidx.compose.ui.layout.onPlaced
import androidx.compose.ui.layout.positionInRoot
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.res.imageResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.onClick
import androidx.compose.ui.semantics.role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntRect
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.delay
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.roundToInt
import kotlin.math.sin
import kotlin.math.sqrt
import top.m7a.R

internal val HeroArtHeight = 160.dp
internal val HeroArtWidth = 148.dp

/** 原图的发顶行、鞋底行和双脚中心占图宽的比例。 */
private data class FigureBounds(val crown: Int, val sole: Int, val footX: Float)

private fun figureBounds(art: Int, bitmap: ImageBitmap) = when (art) {
    R.drawable.chibi_full -> FigureBounds(0, 478, .55f)
    R.drawable.overview_ok -> FigureBounds(3, 508, .49f)
    R.drawable.chibi_lost -> FigureBounds(0, 479, .47f)
    R.drawable.chibi_wave -> FigureBounds(0, 479, .56f)
    R.drawable.chibi_dizzy -> FigureBounds(47, 509, .48f)
    R.drawable.chibi_typing -> FigureBounds(0, 466, .52f)
    R.drawable.evernight_full -> FigureBounds(9, 509, .54f)
    R.drawable.evernight_overview_ok -> FigureBounds(19, 506, .45f)
    R.drawable.evernight_lost -> FigureBounds(19, 506, .48f)
    R.drawable.evernight_wave -> FigureBounds(91, 508, .41f)
    R.drawable.evernight_typing -> FigureBounds(20, 503, .59f)
    else -> FigureBounds(0, bitmap.height - 1, .5f)
}

/** 落点只保存原尺寸下的水平比例。姿势、屏幕和文字高度变化后，仍站在当前横幅的地面上。 */
internal class MascotLayout(private val rest: IntSize, private val artWidth: Int, private val footX: Float) {
    private fun left(width: Int, position: Float?) =
        position?.times(width - rest.width) ?: (width - artWidth / 2f - rest.width * footX)

    fun move(width: Int, start: Float?, dx: Float): Float =
        ((left(width, start) + dx) / (width - rest.width).coerceAtLeast(1)).coerceIn(0f, 1f)

    // 保持原尺寸，允许越过横幅上沿。至少四分之三的身体仍在框内，松手后可再次抓住。
    fun limitRise(height: Int, rise: Float, headroom: Int) =
        rise.coerceIn(0f, maxOf(0f, height - rest.height + minOf(headroom.toFloat(), rest.height * .25f)))

    fun rect(stage: IntSize, position: Float? = null, rise: Float = 0f, headroom: Int = 0): IntRect {
        val bottom = stage.height - limitRise(stage.height, rise, headroom).roundToInt()
        return IntRect(IntOffset(left(stage.width, position).roundToInt(), bottom - rest.height), rest)
    }
}

// 先在横幅上命中人偶，再截走这一手势。衣摆、伞下的透明区域仍能点击主题捷径、滚动页面。
private fun LayoutCoordinates.hit(point: Offset, bitmap: ImageBitmap, source: IntSize, hat: ChristmasHat?): Boolean {
    if (!isAttached) return false
    val local = localPositionOf(parentLayoutCoordinates ?: return false, point)
    if (size.width > 0 && hat?.hit(local, size.width.toFloat()) == true) return true
    if (local.x !in 0f..<size.width.toFloat() || local.y !in 0f..<size.height.toFloat()) return false
    val x = (local.x * source.width / size.width).toInt().coerceAtMost(source.width - 1)
    val y = (local.y * source.height / size.height).toInt().coerceAtMost(source.height - 1)
    return bitmap.toPixelMap(x, y, 1, 1)[0, 0].alpha > .1f
}

@Composable
internal fun HeroArt(
    art: Int, revealing: Boolean, artWidth: Dp,
    onClick: () -> Unit, content: @Composable () -> Unit,
) {
    val bitmap = ImageBitmap.imageResource(art)
    // 换装只改变绘制与透明轮廓，无需重置拖动进度、落点或鞋底高度。
    val hat by rememberUpdatedState(christmasHat(art))
    val bounds = remember(art, bitmap) { figureBounds(art, bitmap) }
    val source = IntSize(bitmap.width, bounds.sole + 1)
    val density = LocalDensity.current
    val layout = remember(art, artWidth, density) {
        with(density) {
            val seated = art == R.drawable.chibi_typing || art == R.drawable.evernight_typing
            // 在 420 dpi 的参考设备上，站姿高 342 px，打字坐姿高 254 px。
            val figureHeight = (if (seated) 254.dp else 342.dp) / 2.625f
            val widerSide = source.width * maxOf(bounds.footX, 1f - bounds.footX)
            val fit = minOf(figureHeight.toPx() / (bounds.sole - bounds.crown),
                artWidth.roundToPx() / 2f / widerSide, HeroArtHeight.roundToPx().toFloat() / source.height)
            val rest = IntSize((source.width * fit).roundToInt(), (source.height * fit).roundToInt())
            MascotLayout(rest, artWidth.roundToPx(), bounds.footX)
        }
    }
    val safeTop = WindowInsets.safeDrawing.getTop(density)
    var headroom by remember { mutableIntStateOf(0) }
    var position by rememberSaveable { mutableStateOf<Float?>(null) }
    var rise by remember(layout) { mutableFloatStateOf(0f) }
    var figure by remember { mutableStateOf<LayoutCoordinates?>(null) }
    val tap by rememberUpdatedState(onClick)
    val motion = rememberCoroutineScope().coroutineContext[MotionDurationScale]
    var held by remember { mutableStateOf(false) }
    var impulse by remember { mutableStateOf(Offset.Zero) }
    val swing by animateOffsetAsState(impulse, spring(.44f, 550f), label = "swing")
    LaunchedEffect(impulse) {
        if (impulse != Offset.Zero) {
            delay(56)
            impulse = Offset.Zero
        }
    }
    val lift by animateFloatAsState(if (held && motion?.scaleFactor != 0f) 1f else 0f, spring(.5f, 720f), label = "lift")
    var squash by remember { mutableFloatStateOf(0f) }
    var bounces by remember { mutableIntStateOf(0) }
    val alreadyRevealed = remember { revealing }
    LaunchedEffect(revealing) { if (revealing && !alreadyRevealed) bounces++ }
    LaunchedEffect(held, bounces) {
        if (held) {
            animate(squash, 0f, animationSpec = tween(80)) { value, _ -> squash = value }
            return@LaunchedEffect
        }
        if (bounces == 0) return@LaunchedEffect
        // 再次抓起时 LaunchedEffect 会取消下落，保留此时的高度供下一次拖动。
        if (rise > 0f) {
            val fallMs = (22f * sqrt(rise / density.density)).roundToInt().coerceIn(100, 200)
            animate(rise, 0f, animationSpec = tween(fallMs, easing = { it * it })) { value, _ ->
                if (!held) rise = value
            }
        }
        val start = squash
        // 桌面弹簧在 70 ms 时压到底，660 ms 时回到原位。
        val decay = 0.30 * sqrt(700.0)
        val speed = sqrt(700.0 * (1.0 - 0.30 * 0.30))
        animate(0f, 660f, animationSpec = tween(660, easing = LinearEasing)) { ms, _ ->
            val seconds = (ms - 70) / 1000.0
            squash = when {
                ms < 70 -> start + (1 - start) * FastOutSlowInEasing.transform(ms / 70f)
                ms >= 660 -> 0f
                else -> (exp(-decay * seconds) * (cos(speed * seconds) + decay / speed * sin(speed * seconds))).toFloat()
            }
        }
    }
    val gestures = Modifier.pointerInput(layout, bitmap) {
        awaitEachGesture {
            val down = awaitFirstDown(pass = PointerEventPass.Initial)
            if (figure?.hit(down.position, bitmap, source, hat) != true) return@awaitEachGesture
            down.consume()
            val start = position
            val startRise = rise
            val slop = if (down.type == PointerType.Mouse) 2.dp.toPx() else viewConfiguration.touchSlop
            var dragged = false
            held = true
            try {
                while (true) {
                    val event = awaitPointerEvent(PointerEventPass.Initial)
                    val change = event.changes.firstOrNull { it.id == down.id } ?: break
                    if (change.isConsumed) break
                    change.consume()
                    val delta = change.position - down.position
                    if (dragged || delta.getDistance() >= slop) {
                        dragged = true
                        position = layout.move(size.width, start, delta.x)
                        rise = layout.limitRise(size.height, startRise - delta.y, headroom)
                        if (motion?.scaleFactor != 0f) {
                            val dt = (change.uptimeMillis - change.previousUptimeMillis).coerceAtLeast(1)
                            val speed = (change.position - change.previousPosition) / (dt * density.density)
                            impulse = Offset((speed.x * 11f).coerceIn(-13f, 13f), (speed.y * .25f).coerceIn(-.3f, .3f))
                        }
                    }
                    if (!change.pressed) {
                        if (!dragged) tap()
                        break
                    }
                }
            } finally {
                held = false
                if (motion?.scaleFactor == 0f) rise = 0f
                impulse = Offset.Zero
                bounces++
            }
        }
    }
    val description = tr(if (LocalEvernight.current) R.string.evernight_mascot else R.string.home_march7th)
    fun click() {
        tap()
        bounces++
    }
    Layout(modifier = Modifier.fillMaxWidth().then(gestures).onGloballyPositioned {
        // 标题栏会随首页滚动，按横幅到系统安全区上沿的实际间距留出动画空间。
        headroom = (it.positionInRoot().y.roundToInt() - safeTop).coerceAtLeast(0)
    }, content = {
        Box(Modifier.heightIn(min = HeroArtHeight)) {
            // 以文字所在的实际画幅为边界，节日装饰与人物都停在进度条上方。
            if (LocalChristmas.current) ChristmasHero(artWidth, Modifier.matchParentSize())
            content()
        }
        Canvas(
            Modifier.onPlaced { figure = it }
                .semantics { role = Role.Button; onClick { click(); true } }
                .onKeyEvent {
                    when (it.key) {
                        Key.Enter, Key.NumPadEnter, Key.DirectionCenter, Key.Spacebar -> {
                            if (it.type == KeyEventType.KeyUp) click()
                            true
                        }
                        else -> false
                    }
                }.focusable(),
            contentDescription = description,
        ) {
            drawImage(bitmap, srcSize = source, dstSize = IntSize(size.width.roundToInt(), size.height.roundToInt()))
            hat?.draw(this, size.width)
        }
    }) { (header, mascot), constraints ->
        val title = header.measure(constraints)
        // 运行中的地面仍在进度条上方。
        val stage = IntSize(title.width, title.height)
        val rect = layout.rect(stage, position, rise, headroom)
        val canvas = mascot.measure(Constraints.fixed(rect.width, rect.height))
        layout(title.width, title.height) {
            title.place(0, 0)
            canvas.placeWithLayer(rect.left, rect.top) {
                mascotTransform(stage, rect, headroom, bounds.footX, squash, lift, swing, hat?.placement?.headroom ?: 0f)
            }
        }
    }
}

private fun GraphicsLayerScope.mascotTransform(
    card: IntSize, rect: IntRect, headroom: Int, footX: Float, squash: Float, lift: Float, swing: Offset, hatTop: Float,
) {
    // 身体绕肩膀摆动，形变以脚底为支点。贴边时给回弹留空间，不遮到横幅两侧和下方的卡片。
    transformOrigin = TransformOrigin(footX, 1f)
    val compression = squash - .30f * lift + swing.y
    scaleX = 1f + .14f * compression
    scaleY = 1f - .22f * compression
    rotationZ = swing.x.coerceIn(-14f, 14f)
    val foot = Offset(size.width * footX, size.height)
    val shoulder = size.height * .65f
    val transform = Matrix().apply {
        translate(foot.x, foot.y - shoulder - 7.dp.toPx() * lift)
        rotateZ(rotationZ)
        translate(0f, shoulder)
        scale(scaleX, scaleY)
        translate(-foot.x, -foot.y)
    }
    val shift = transform.map(foot) - foot
    val edges = transform.map(Rect(0f, -hatTop * size.width, size.width, size.height))
    translationX = shift.x + maxOf(-rect.left - edges.left, minOf(0f, card.width - rect.left - edges.right))
    translationY = shift.y + minOf(card.height - rect.top - edges.bottom, maxOf(0f, -headroom - rect.top - edges.top))
}
