package top.m7a.ui

import android.os.SystemClock
import androidx.compose.foundation.layout.Spacer
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.withFrameNanos
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithCache
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeJoin
import androidx.compose.ui.graphics.drawscope.Fill
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.text
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.drawText
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.rememberTextMeasurer
import androidx.compose.ui.unit.Constraints
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import top.m7a.R
import kotlin.math.roundToInt

@Composable
internal fun FloatingTapHint(hint: TapHint, modifier: Modifier = Modifier) {
    val message = AnnotatedString(tr(if (hint.source == TapSource.LOGO) R.string.evernight_logo_hint else R.string.evernight_mascot_hint))
    val measurer = rememberTextMeasurer()
    fun remaining() = ((hint.until - SystemClock.elapsedRealtime()) / HINT_MS.toFloat()).coerceIn(0f, 1f)
    var opacity by remember(hint) { mutableFloatStateOf(remaining()) }
    LaunchedEffect(hint) {
        while (opacity > 0f) withFrameNanos { opacity = remaining() }
    }
    Spacer(modifier.semantics { text = message }.graphicsLayer { alpha = opacity }.drawWithCache {
        val margin = 12.dp.toPx()
        val right = size.width - 120.dp.toPx()
        // 窄屏允许换行，让整句和颜文字都留在卡片里。
        val layout = measurer.measure(message, TextStyle(fontSize = 18.sp, fontWeight = FontWeight.SemiBold),
            constraints = Constraints(maxWidth = (size.width - 2 * margin).roundToInt().coerceAtLeast(1)))
        val x = (right - layout.size.width).coerceAtLeast(margin)
        val outline = Stroke(2.3.dp.toPx(), join = StrokeJoin.Round)
        val shadow = Stroke(4.dp.toPx(), join = StrokeJoin.Round)
        onDrawBehind {
            val remaining = opacity
            val center = size.height * (0.16f + 0.64f * remaining * remaining * remaining)
            val pos = Offset(x, (center - layout.size.height / 2f).coerceIn(0f, (size.height - layout.size.height).coerceAtLeast(0f)))
            drawText(layout, Color(0x731E0A19), pos + Offset(0f, 2.dp.toPx()), drawStyle = shadow)
            drawText(layout, Color(0xFF622640), pos, drawStyle = outline)
            drawText(layout, Color(0xFFFF91C1), pos, drawStyle = Fill)
        }
    })
}
