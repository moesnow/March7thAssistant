package top.m7a.ui

import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.runtime.Composable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.BlendMode
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.CompositingStrategy
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.graphics.drawscope.scale
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.unit.Dp
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.pow
import kotlin.math.sin

// 与 app/overview/star_track.py 共用几何比例。轨道以小人中心为原点，星星和星座避开卡片右边界。
@Composable
internal fun EvernightSky(night: Boolean, anchorRight: Dp, modifier: Modifier = Modifier) {
    val stops = if (night) {
        Brush.horizontalGradient(0f to Color(0xFF1C1A2C), 0.55f to Color(0xFF251A2F), 1f to Color(0xFF321A2B))
    } else {
        Brush.horizontalGradient(0f to Color(0xFF2D2232), 0.55f to Color(0xFF282339), 1f to Color(0xFF202636))
    }
    Box(modifier.background(stops)) {
        Canvas(Modifier.align(Alignment.BottomCenter).fillMaxWidth().height(HeroArtHeight)
            .graphicsLayer { compositingStrategy = CompositingStrategy.Offscreen }) {
            val w = size.width / density
            val h = size.height / density
            val cx = w - anchorRight.value
            val center = Offset(cx, h * 0.56f)
            scale(density, pivot = Offset.Zero) {
                val glow = Offset(cx, h * 0.5f)
                val star = if (night) Color(0xFFE0656D) else Color(0xFFF5A3C7)
                val violet = if (night) Color(0xFFC8B8F2) else Color(0xFFBBA6EE)
                drawCircle(Brush.radialGradient(listOf(star.copy(alpha = (if (night) 50 else 44) / 255f), star.copy(alpha = 0f)), glow, h * 0.66f), h * 0.66f, glow)
                drawRails(cx, h, Color.White.copy(alpha = (if (night) 42 else 46) / 255f))
                rotate(-10f, center) {
                    drawOval(star.copy(alpha = (if (night) 100 else 86) / 255f), center - Offset(h * 1.28f, h * 0.38f),
                        Size(h * 2.56f, h * 0.76f), style = Stroke(1.2f))
                    drawOval(if (night) Color(0x5C9CA4E8) else Color(0x687CC3F2), center - Offset(h * 0.91f, h * 0.56f),
                        Size(h * 1.72f, h * 1.08f), style = Stroke(1.2f, pathEffect = PathEffect.dashPathEffect(floatArrayOf(3f, 4.8f))))
                }
                val planet = Offset(cx - h * 1.22f, h * 0.76f)
                val planetColors = if (night) listOf(Color(0xFFF5B3B8), Color(0xFFA8344A)) else listOf(Color(0xFFB6DEF9), Color(0xFF4B9BD6))
                drawCircle(Brush.radialGradient(planetColors, planet - Offset(2.5f, 2.5f), 10f), 7.5f, planet)
                fun point(dx: Float, dy: Float, inset: Float) = Offset(minOf(cx + h * dx, w - inset), h * dy)
                drawSparkle(point(-1.36f, 0.28f, 12f), 6.5f, star)
                drawSparkle(point(0.56f, 0.86f, 12f), 7.5f, violet)
                drawSparkle(point(-0.62f, 0.12f, 12f), 4f, violet)
                drawSparkle(point(0.98f, 0.52f, 12f), 4.5f, star)
                val crystal = point(0.8f, 0.78f, 20f)
                repeat(6) { i ->
                    val angle = PI * (i / 3.0 + 1.0 / 6)
                    val arm = direction(angle) * 11f
                    val color = if (night) Color(0xFFA3B5EE) else Color(0xFF7CC3F2)
                    drawLine(color, crystal, crystal + arm, 1.5f, StrokeCap.Round)
                    val base = crystal + arm * 0.56f
                    for (sign in listOf(-1, 1)) {
                        drawLine(color, base, base + direction(angle + sign * PI / 4) * 3.74f, 1.5f, StrokeCap.Round)
                    }
                }
                val shift = minOf(0f, w - 14 - (cx + h * 0.94f))
                val stars = listOf(Offset(.50f, .15f), Offset(.64f, .10f), Offset(.78f, .21f), Offset(.94f, .13f))
                    .map { Offset(cx + shift, 0f) + it * h }
                val line = Color.White.copy(alpha = 96 / 255f)
                stars.zipWithNext().forEach { (a, b) -> drawLine(line, a, b, 1f) }
                stars.forEach { drawCircle(line, 2.1f, it) }
                val fade = minOf(w * 0.46f, 520f)
                drawRect(Brush.horizontalGradient(listOf(Color.Transparent, Color.Black), fade - 40f, fade + 140f),
                    size = Size(w, h), blendMode = BlendMode.DstIn)
            }
        }
    }
}

private fun direction(angle: Double) = Offset(cos(angle).toFloat(), sin(angle).toFloat())

private fun DrawScope.drawSparkle(center: Offset, radius: Float, color: Color) {
    val path = Path()
    repeat(8) { i ->
        val p = center + direction(PI * (i / 4.0 - 0.5)) * (if (i % 2 == 0) radius else radius * 0.28f)
        if (i == 0) path.moveTo(p.x, p.y) else path.lineTo(p.x, p.y)
    }
    path.close()
    drawPath(path, color)
}

private fun DrawScope.drawRails(cx: Float, h: Float, rail: Color) {
    val origin = Offset(cx, 0f)
    val a = origin + Offset(-1.75f, 1.06f) * h
    val b = origin + Offset(-0.95f, 0.98f) * h
    val c = origin + Offset(0.05f, 0.46f) * h
    val d = origin + Offset(1.10f, 0.16f) * h
    fun section(t: Float): Pair<Offset, Offset> {
        val u = 1 - t
        val center = a * (u*u*u) + b * (3*u*u*t) + c * (3*u*t*t) + d * (t*t*t)
        val tangent = (b-a) * (3*u*u) + (c-b) * (6*u*t) + (d-c) * (3*t*t)
        return center to Offset(-tangent.y, tangent.x) * ((10 - 6.5f * t) / tangent.getDistance())
    }
    val left = Path()
    val right = Path()
    for (i in 0..48) {
        val (p, n) = section(i / 48f)
        val l = p + n
        val r = p - n
        if (i == 0) {
            left.moveTo(l.x, l.y)
            right.moveTo(r.x, r.y)
        } else {
            left.lineTo(l.x, l.y)
            right.lineTo(r.x, r.y)
        }
    }
    drawPath(left, rail, style = Stroke(1.3f))
    drawPath(right, rail, style = Stroke(1.3f))
    for (i in 1..25) {
        val (p, n) = section((i / 26f).pow(0.72f))
        drawLine(rail, p + n * 1.4f, p - n * 1.4f, 1.1f)
    }
}
