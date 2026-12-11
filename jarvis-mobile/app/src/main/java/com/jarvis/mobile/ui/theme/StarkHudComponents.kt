package com.jarvis.mobile.ui.theme

import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.RepeatMode
import androidx.compose.animation.core.animateFloat
import androidx.compose.animation.core.infiniteRepeatable
import androidx.compose.animation.core.rememberInfiniteTransition
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.BoxScope
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.GenericShape
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.rotate
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.unit.Dp
import androidx.compose.ui.unit.dp
import com.jarvis.mobile.model.ConnectionState
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.sin

fun chamferedHudShape(cutSizePx: Float): GenericShape = GenericShape { size, _ ->
    val c = cutSizePx.coerceAtMost(minOf(size.width, size.height) * 0.28f)
    moveTo(c, 0f)
    lineTo(size.width - c, 0f)
    lineTo(size.width, c)
    lineTo(size.width, size.height - c)
    lineTo(size.width - c, size.height)
    lineTo(c, size.height)
    lineTo(0f, size.height - c)
    lineTo(0f, c)
    close()
}

@Composable
fun rememberChamferedShape(cut: Dp = 10.dp): GenericShape {
    val px = with(LocalDensity.current) { cut.toPx() }
    return remember(px) { chamferedHudShape(px) }
}

@Composable
fun StarkHudBackground(
    modifier: Modifier = Modifier,
    content: @Composable BoxScope.() -> Unit
) {
    Box(
        modifier = modifier
            .fillMaxSize()
            .background(StarkDarkBg)
            .drawBehind {
                val w = size.width
                val h = size.height
                // Subtle deep blue reactor ambience
                drawRect(
                    brush = Brush.radialGradient(
                        colors = listOf(
                            Color(0xFF0C223D).copy(alpha = 0.72f),
                            Color(0xFF071324).copy(alpha = 0.88f),
                            StarkDarkBg
                        ),
                        center = Offset(w * 0.5f, h * 0.28f),
                        radius = maxOf(w, h) * 0.78f
                    )
                )

                // Faint blueprint grid lines
                val step = 36.dp.toPx()
                val gridColor = StarkCyan.copy(alpha = 0.035f)
                var x = step
                while (x < w) {
                    drawLine(gridColor, Offset(x, 0f), Offset(x, h), strokeWidth = 1f)
                    x += step
                }
                var y = step
                while (y < h) {
                    drawLine(gridColor, Offset(0f, y), Offset(w, y), strokeWidth = 1f)
                    y += step
                }

                // Faint HUD telemetry circles behind center
                val center = Offset(w * 0.5f, h * 0.30f)
                drawCircle(
                    color = StarkCyan.copy(alpha = 0.055f),
                    radius = w * 0.44f,
                    center = center,
                    style = Stroke(
                        width = 1.2f,
                        pathEffect = PathEffect.dashPathEffect(floatArrayOf(12f, 10f), 0f)
                    )
                )
                drawCircle(
                    color = StarkGold.copy(alpha = 0.045f),
                    radius = w * 0.56f,
                    center = center,
                    style = Stroke(width = 1f)
                )
            },
        content = content
    )
}

@Composable
fun HudChamferCard(
    modifier: Modifier = Modifier,
    cutSize: Dp = 11.dp,
    borderColor: Color = StarkCyan.copy(alpha = 0.68f),
    accentColor: Color = StarkCyan,
    fillColor: Color = StarkSurfaceGlass,
    contentPadding: Dp = 0.dp,
    content: @Composable BoxScope.() -> Unit
) {
    val shape = rememberChamferedShape(cutSize)
    val cutPx = with(LocalDensity.current) { cutSize.toPx() }

    Box(
        modifier = modifier
            .clip(shape)
            .background(fillColor)
            .drawBehind {
                val c = cutPx.coerceAtMost(minOf(size.width, size.height) * 0.28f)
                val w = size.width
                val h = size.height
                val outline = Path().apply {
                    moveTo(c, 0f)
                    lineTo(w - c, 0f)
                    lineTo(w, c)
                    lineTo(w, h - c)
                    lineTo(w - c, h)
                    lineTo(c, h)
                    lineTo(0f, h - c)
                    lineTo(0f, c)
                    close()
                }
                drawPath(path = outline, color = borderColor, style = Stroke(width = 1.6f))

                // Glowing corner accent brackets (top-left & bottom-right / top-right)
                val arm = 18.dp.toPx().coerceAtMost(w * 0.22f)
                val tickStroke = 3.2f
                // Top-left chamfer accent
                val tl = Path().apply {
                    moveTo(0f, c + arm * 0.45f)
                    lineTo(0f, c)
                    lineTo(c, 0f)
                    lineTo(c + arm, 0f)
                }
                drawPath(tl, color = accentColor, style = Stroke(width = tickStroke, cap = StrokeCap.Round))

                // Bottom-right chamfer accent
                val br = Path().apply {
                    moveTo(w - c - arm, h)
                    lineTo(w - c, h)
                    lineTo(w, h - c)
                    lineTo(w, h - c - arm * 0.45f)
                }
                drawPath(br, color = accentColor, style = Stroke(width = tickStroke, cap = StrokeCap.Round))
            }
            .padding(contentPadding),
        content = content
    )
}

@Composable
fun HudCircleIconButton(
    onClick: () -> Unit,
    modifier: Modifier = Modifier,
    size: Dp = 38.dp,
    ringColor: Color = StarkCyan.copy(alpha = 0.55f),
    fillColor: Color = Color(0xFF0A1B30).copy(alpha = 0.85f),
    glow: Boolean = false,
    enabled: Boolean = true,
    content: @Composable BoxScope.() -> Unit
) {
    val effectiveRing = if (!enabled) {
        StarkTextDim.copy(alpha = 0.22f)
    } else if (glow) {
        ringColor
    } else {
        ringColor.copy(alpha = 0.65f)
    }

    Box(
        modifier = modifier
            .size(size)
            .drawBehind {
                if (glow && enabled) {
                    drawCircle(
                        brush = Brush.radialGradient(
                            colors = listOf(ringColor.copy(alpha = 0.34f), Color.Transparent),
                            center = center,
                            radius = this.size.minDimension * 0.68f
                        )
                    )
                }
            }
            .clip(CircleShape)
            .background(fillColor)
            .border(width = if (glow) 1.5.dp else 1.dp, color = effectiveRing, shape = CircleShape)
            .clickable(
                enabled = enabled,
                interactionSource = remember { MutableInteractionSource() },
                indication = null,
                onClick = onClick
            ),
        contentAlignment = Alignment.Center,
        content = content
    )
}

@Composable
fun SignalBarsIcon(
    active: Boolean,
    color: Color = StarkEmerald,
    modifier: Modifier = Modifier.size(width = 16.dp, height = 12.dp)
) {
    Canvas(modifier = modifier) {
        val barCount = 4
        val gap = 2.dp.toPx()
        val barWidth = (size.width - gap * (barCount - 1)) / barCount
        for (i in 0 until barCount) {
            val hFrac = (i + 1) / 4f
            val bh = size.height * hFrac
            drawRect(
                color = if (active) color else StarkTextDim.copy(alpha = 0.3f),
                topLeft = Offset(i * (barWidth + gap), size.height - bh),
                size = Size(barWidth, bh)
            )
        }
    }
}

@Composable
fun ArcReactorCore(
    connectionState: ConnectionState,
    isLiveListening: Boolean,
    isMicStreaming: Boolean,
    modifier: Modifier = Modifier
) {
    val infinite = rememberInfiniteTransition(label = "reactor")
    val outerAngle by infinite.animateFloat(
        initialValue = 0f,
        targetValue = 360f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = if (isLiveListening || isMicStreaming) 12000 else 26000, easing = LinearEasing),
            repeatMode = RepeatMode.Restart
        ),
        label = "outerSpin"
    )
    val innerAngle by infinite.animateFloat(
        initialValue = 360f,
        targetValue = 0f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = if (isLiveListening || isMicStreaming) 8500 else 19000, easing = LinearEasing),
            repeatMode = RepeatMode.Restart
        ),
        label = "innerSpin"
    )
    val pulse by infinite.animateFloat(
        initialValue = 0.72f,
        targetValue = 1.0f,
        animationSpec = infiniteRepeatable(
            animation = tween(durationMillis = if (isMicStreaming) 800 else 1800),
            repeatMode = RepeatMode.Reverse
        ),
        label = "corePulse"
    )

    val coreColor = when {
        isMicStreaming && !isLiveListening -> StarkRed
        connectionState is ConnectionState.Error -> StarkRed
        connectionState is ConnectionState.Connecting || connectionState is ConnectionState.Reconnecting -> StarkAmber
        connectionState is ConnectionState.Disconnected -> StarkTextDim
        else -> StarkCyan
    }
    val goldAccent = when (connectionState) {
        is ConnectionState.Error -> StarkRed.copy(alpha = 0.7f)
        is ConnectionState.Disconnected -> StarkTextDim.copy(alpha = 0.45f)
        else -> StarkGoldBright
    }

    Canvas(modifier = modifier) {
        val cx = size.width / 2f
        val cy = size.height / 2f
        val r = size.minDimension * 0.46f

        // Ambient plasma halo
        drawCircle(
            brush = Brush.radialGradient(
                colors = listOf(
                    coreColor.copy(alpha = 0.42f * pulse),
                    coreColor.copy(alpha = 0.14f * pulse),
                    Color.Transparent
                ),
                center = Offset(cx, cy),
                radius = r * 1.25f
            ),
            radius = r * 1.25f,
            center = Offset(cx, cy)
        )

        // Crosshair HUD lines
        val crossLen = r * 1.18f
        drawLine(
            coreColor.copy(alpha = 0.24f),
            Offset(cx - crossLen, cy),
            Offset(cx + crossLen, cy),
            strokeWidth = 1.2f
        )
        drawLine(
            coreColor.copy(alpha = 0.24f),
            Offset(cx, cy - crossLen),
            Offset(cx, cy + crossLen),
            strokeWidth = 1.2f
        )

        // Outer tick marks ring
        rotate(degrees = outerAngle, pivot = Offset(cx, cy)) {
            drawCircle(
                color = coreColor.copy(alpha = 0.45f),
                radius = r * 0.96f,
                center = Offset(cx, cy),
                style = Stroke(
                    width = 1.6f,
                    pathEffect = PathEffect.dashPathEffect(floatArrayOf(10f, 8f), 0f)
                )
            )
            for (deg in 0 until 360 step 15) {
                val rad = deg * (PI / 180.0)
                val innerR = if (deg % 45 == 0) r * 0.84f else r * 0.90f
                val outerR = r * 0.97f
                drawLine(
                    color = if (deg % 45 == 0) goldAccent.copy(alpha = 0.85f) else coreColor.copy(alpha = 0.55f),
                    start = Offset(cx + (cos(rad) * innerR).toFloat(), cy + (sin(rad) * innerR).toFloat()),
                    end = Offset(cx + (cos(rad) * outerR).toFloat(), cy + (sin(rad) * outerR).toFloat()),
                    strokeWidth = if (deg % 45 == 0) 2.5f else 1.2f
                )
            }
            // Segmented gold outer arc segments
            val arcRectSize = Size(r * 1.64f, r * 1.64f)
            val arcTopLeft = Offset(cx - r * 0.82f, cy - r * 0.82f)
            for (start in listOf(15f, 105f, 195f, 285f)) {
                drawArc(
                    color = goldAccent.copy(alpha = 0.85f),
                    startAngle = start,
                    sweepAngle = 55f,
                    useCenter = false,
                    topLeft = arcTopLeft,
                    size = arcRectSize,
                    style = Stroke(width = 3.2f, cap = StrokeCap.Round)
                )
            }
        }

        // Inner rotating hexagram / interlocking triangles
        rotate(degrees = innerAngle, pivot = Offset(cx, cy)) {
            drawCircle(
                color = coreColor.copy(alpha = 0.72f),
                radius = r * 0.64f,
                center = Offset(cx, cy),
                style = Stroke(width = 2.4f)
            )

            fun trianglePath(offsetDeg: Float, triR: Float): Path {
                val p = Path()
                for (i in 0..2) {
                    val a = (offsetDeg + i * 120f) * (PI / 180.0)
                    val px = cx + (cos(a) * triR).toFloat()
                    val py = cy + (sin(a) * triR).toFloat()
                    if (i == 0) p.moveTo(px, py) else p.lineTo(px, py)
                }
                p.close()
                return p
            }

            drawPath(
                trianglePath(-90f, r * 0.56f),
                color = goldAccent.copy(alpha = 0.92f),
                style = Stroke(width = 2.6f)
            )
            drawPath(
                trianglePath(90f, r * 0.56f),
                color = coreColor.copy(alpha = 0.92f),
                style = Stroke(width = 2.2f)
            )
        }

        // Glowing central energy core
        drawCircle(
            brush = Brush.radialGradient(
                colors = listOf(
                    Color.White.copy(alpha = 0.95f * pulse),
                    coreColor.copy(alpha = 0.85f * pulse),
                    coreColor.copy(alpha = 0.15f),
                    Color.Transparent
                ),
                center = Offset(cx, cy),
                radius = r * 0.34f
            ),
            radius = r * 0.34f,
            center = Offset(cx, cy)
        )
        drawCircle(
            color = Color.White.copy(alpha = 0.9f * pulse),
            radius = r * 0.12f,
            center = Offset(cx, cy)
        )
    }
}
