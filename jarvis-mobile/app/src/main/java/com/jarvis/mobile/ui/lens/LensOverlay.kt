package com.jarvis.mobile.ui.lens

import android.view.TextureView
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.navigationBarsPadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.statusBarsPadding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.CameraAlt
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.FlashOff
import androidx.compose.material.icons.filled.FlashOn
import androidx.compose.material.icons.filled.Sensors
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.rememberUpdatedState
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.viewinterop.AndroidView
import com.jarvis.mobile.model.LensUiState
import com.jarvis.mobile.ui.theme.HudChamferCard
import com.jarvis.mobile.ui.theme.HudCircleIconButton
import com.jarvis.mobile.ui.theme.StarkCyan
import com.jarvis.mobile.ui.theme.StarkCyanDim
import com.jarvis.mobile.ui.theme.StarkCyanSoft
import com.jarvis.mobile.ui.theme.StarkEmerald
import com.jarvis.mobile.ui.theme.StarkGoldBright
import com.jarvis.mobile.ui.theme.StarkRed
import com.jarvis.mobile.ui.theme.StarkText
import com.jarvis.mobile.ui.theme.StarkTextDim
import com.jarvis.mobile.ui.theme.rememberChamferedShape
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

@Composable
fun LensOverlay(
    lensState: LensUiState,
    onClose: () -> Unit,
    onSnapFrame: (ByteArray, String) -> Unit,
    onStreamFrame: (ByteArray, String) -> Unit,
    onToggleStream: (Boolean) -> Unit,
    onTorchChanged: (Boolean) -> Unit,
    onLensError: (String) -> Unit
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val controller = remember { CameraLensController(context) }

    var hasFlash by remember { mutableStateOf(false) }
    var cameraReady by remember { mutableStateOf(false) }
    var promptText by remember { mutableStateOf("") }
    var focusPoint by remember { mutableStateOf<Offset?>(null) }
    var viewW by remember { mutableIntStateOf(0) }
    var viewH by remember { mutableIntStateOf(0) }
    var localCapturing by remember { mutableStateOf(false) }

    val latestAnalyzing by rememberUpdatedState(lensState.isAnalyzing)
    val latestPrompt by rememberUpdatedState(promptText)

    DisposableEffect(Unit) {
        onDispose {
            controller.release()
        }
    }

    LaunchedEffect(focusPoint) {
        if (focusPoint != null) {
            delay(1100L)
            focusPoint = null
        }
    }

    // 1 FPS continuous stream loop: skips new frames if previous one is still uploading/analyzing.
    LaunchedEffect(lensState.isStreaming, cameraReady) {
        if (!lensState.isStreaming || !cameraReady) return@LaunchedEffect
        while (isActive && lensState.isStreaming) {
            if (!latestAnalyzing && !localCapturing) {
                val frame = controller.captureStreamJpegBytes(maxDimension = 1080, quality = 80)
                if (frame != null && frame.isNotEmpty() && !latestAnalyzing) {
                    onStreamFrame(frame, latestPrompt.trim())
                }
            }
            delay(1000L)
        }
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color(0xFF040A13))
            .statusBarsPadding()
            .navigationBarsPadding()
    ) {
        // ── Rear Camera Live Viewfinder + Tap-to-Focus ───────────────────────
        Box(
            modifier = Modifier
                .fillMaxSize()
                .onSizeChanged { sz ->
                    viewW = sz.width
                    viewH = sz.height
                }
                .pointerInput(cameraReady) {
                    detectTapGestures { offset ->
                        if (cameraReady) {
                            focusPoint = offset
                            controller.tapToFocus(offset.x, offset.y, viewW, viewH)
                        }
                    }
                }
        ) {
            AndroidView(
                factory = { ctx ->
                    TextureView(ctx).also { tv ->
                        controller.attach(
                            textureView = tv,
                            onReady = { flashAvailable ->
                                hasFlash = flashAvailable
                                cameraReady = true
                            },
                            onError = { err ->
                                cameraReady = false
                                onLensError(err)
                            }
                        )
                    }
                },
                modifier = Modifier.fillMaxSize()
            )

            // HUD Corner Brackets & Focus Reticle
            Canvas(modifier = Modifier.fillMaxSize()) {
                val inset = 22.dp.toPx()
                val arm = 26.dp.toPx()
                val stroke = 2.dp.toPx()
                val bracketColor = StarkCyan.copy(alpha = 0.72f)
                val w = size.width
                val h = size.height

                // Top-left
                drawLine(bracketColor, Offset(inset, inset), Offset(inset + arm, inset), stroke, StrokeCap.Square)
                drawLine(bracketColor, Offset(inset, inset), Offset(inset, inset + arm), stroke, StrokeCap.Square)
                // Top-right
                drawLine(bracketColor, Offset(w - inset - arm, inset), Offset(w - inset, inset), stroke, StrokeCap.Square)
                drawLine(bracketColor, Offset(w - inset, inset), Offset(w - inset, inset + arm), stroke, StrokeCap.Square)
                // Bottom-left
                drawLine(bracketColor, Offset(inset, h - inset), Offset(inset + arm, h - inset), stroke, StrokeCap.Square)
                drawLine(bracketColor, Offset(inset, h - inset - arm), Offset(inset, h - inset), stroke, StrokeCap.Square)
                // Bottom-right
                drawLine(bracketColor, Offset(w - inset - arm, h - inset), Offset(w - inset, h - inset), stroke, StrokeCap.Square)
                drawLine(bracketColor, Offset(w - inset, h - inset - arm), Offset(w - inset, h - inset), stroke, StrokeCap.Square)

                focusPoint?.let { pt ->
                    drawCircle(
                        color = StarkCyan,
                        radius = 30.dp.toPx(),
                        center = pt,
                        style = Stroke(width = 2.dp.toPx())
                    )
                    drawCircle(
                        color = StarkGoldBright,
                        radius = 12.dp.toPx(),
                        center = pt,
                        style = Stroke(width = 1.5.dp.toPx())
                    )
                }
            }
        }

        // ── Top Lens HUD Header (Torch + Status + Close) ─────────────────────
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .align(Alignment.TopCenter)
                .background(Color(0xFF040A13).copy(alpha = 0.78f))
                .padding(horizontal = 14.dp, vertical = 10.dp),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Column(verticalArrangement = Arrangement.spacedBy(2.dp)) {
                Text(
                    text = "JARVIS LENS",
                    style = MaterialTheme.typography.titleMedium.copy(
                        fontFamily = FontFamily.Monospace,
                        fontWeight = FontWeight.Bold,
                        letterSpacing = 2.sp
                    ),
                    color = StarkCyan
                )
                Row(
                    verticalAlignment = Alignment.CenterVertically,
                    horizontalArrangement = Arrangement.spacedBy(6.dp)
                ) {
                    val statusDotColor = when {
                        lensState.isAnalyzing -> StarkGoldBright
                        lensState.isStreaming -> StarkEmerald
                        cameraReady -> StarkCyan
                        else -> StarkTextDim
                    }
                    Box(
                        modifier = Modifier
                            .size(7.dp)
                            .clip(CircleShape)
                            .background(statusDotColor)
                    )
                    Text(
                        text = when {
                            lensState.isAnalyzing -> "ANALYZING..."
                            lensState.isStreaming -> "STREAM ACTIVE // 1 FPS"
                            cameraReady -> "REAR OPTIC // TAP TO FOCUS"
                            else -> "INITIALIZING OPTIC..."
                        },
                        style = MaterialTheme.typography.labelSmall.copy(
                            fontSize = 9.5.sp,
                            letterSpacing = 0.8.sp
                        ),
                        color = StarkText
                    )
                }
            }

            Row(horizontalArrangement = Arrangement.spacedBy(10.dp), verticalAlignment = Alignment.CenterVertically) {
                HudCircleIconButton(
                    onClick = {
                        val next = controller.setTorch(!lensState.isTorchOn)
                        onTorchChanged(next)
                    },
                    enabled = hasFlash && cameraReady,
                    size = 40.dp,
                    ringColor = if (lensState.isTorchOn) StarkGoldBright else StarkCyanSoft.copy(alpha = 0.6f),
                    fillColor = if (lensState.isTorchOn) Color(0xFF332607) else Color(0xFF081424),
                    glow = lensState.isTorchOn
                ) {
                    Icon(
                        imageVector = if (lensState.isTorchOn) Icons.Default.FlashOn else Icons.Default.FlashOff,
                        contentDescription = if (lensState.isTorchOn) "Turn Torch Off" else "Turn Torch On",
                        tint = if (!hasFlash) StarkTextDim.copy(alpha = 0.4f) else if (lensState.isTorchOn) StarkGoldBright else StarkCyanSoft,
                        modifier = Modifier.size(19.dp)
                    )
                }

                HudCircleIconButton(
                    onClick = {
                        controller.release()
                        onClose()
                    },
                    size = 40.dp,
                    ringColor = StarkRed.copy(alpha = 0.75f),
                    fillColor = Color(0xFF280A0F)
                ) {
                    Icon(
                        imageVector = Icons.Default.Close,
                        contentDescription = "Close Lens Mode",
                        tint = StarkRed,
                        modifier = Modifier.size(20.dp)
                    )
                }
            }
        }

        // ── Bottom Dock: Analyzing / Answer Card + Snap & Stream Controls ────
        Column(
            modifier = Modifier
                .fillMaxWidth()
                .align(Alignment.BottomCenter)
                .background(Color(0xFF040A13).copy(alpha = 0.86f))
                .padding(horizontal = 12.dp, vertical = 10.dp),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            AnimatedVisibility(
                visible = lensState.isAnalyzing || lensState.lastAnalysisText.isNotBlank() || lensState.lastError != null,
                enter = fadeIn(),
                exit = fadeOut()
            ) {
                val hasError = lensState.lastError != null
                HudChamferCard(
                    modifier = Modifier.fillMaxWidth(),
                    cutSize = 8.dp,
                    borderColor = if (hasError) StarkRed.copy(alpha = 0.7f) else StarkCyan.copy(alpha = 0.55f),
                    accentColor = if (lensState.isAnalyzing) StarkGoldBright else if (hasError) StarkRed else StarkCyan,
                    fillColor = Color(0xFF071322).copy(alpha = 0.94f),
                    contentPadding = 10.dp
                ) {
                    Column(
                        modifier = Modifier
                            .fillMaxWidth()
                            .heightIn(max = 155.dp)
                            .verticalScroll(rememberScrollState()),
                        verticalArrangement = Arrangement.spacedBy(4.dp)
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp)
                        ) {
                            if (lensState.isAnalyzing) {
                                CircularProgressIndicator(
                                    modifier = Modifier.size(14.dp),
                                    color = StarkCyan,
                                    strokeWidth = 2.dp
                                )
                            }
                            Text(
                                text = when {
                                    lensState.isAnalyzing -> "Analyzing..."
                                    hasError -> "LENS ERROR"
                                    else -> "JARVIS VISION READOUT"
                                },
                                style = MaterialTheme.typography.labelSmall.copy(
                                    fontFamily = FontFamily.Monospace,
                                    fontWeight = FontWeight.Bold,
                                    letterSpacing = 0.9.sp
                                ),
                                color = if (hasError) StarkRed else if (lensState.isAnalyzing) StarkGoldBright else StarkCyan
                            )
                        }
                        if (hasError) {
                            Text(
                                text = lensState.lastError.orEmpty(),
                                style = MaterialTheme.typography.bodySmall,
                                color = StarkText
                            )
                        } else if (lensState.lastAnalysisText.isNotBlank()) {
                            Text(
                                text = lensState.lastAnalysisText,
                                style = MaterialTheme.typography.bodySmall.copy(lineHeight = 18.sp),
                                color = StarkText
                            )
                        }
                    }
                }
            }

            // Optional question prompt input
            HudChamferCard(
                modifier = Modifier.fillMaxWidth(),
                cutSize = 7.dp,
                borderColor = StarkCyan.copy(alpha = 0.35f),
                accentColor = StarkCyan.copy(alpha = 0.7f),
                fillColor = Color(0xFF081424).copy(alpha = 0.92f),
                contentPadding = 10.dp
            ) {
                Box(modifier = Modifier.fillMaxWidth(), contentAlignment = Alignment.CenterStart) {
                    if (promptText.isEmpty()) {
                        Text(
                            text = "Optional question (e.g. 'Read error' or 'Identify resistor')...",
                            style = MaterialTheme.typography.labelSmall,
                            color = StarkTextDim.copy(alpha = 0.7f)
                        )
                    }
                    BasicTextField(
                        value = promptText,
                        onValueChange = { promptText = it },
                        singleLine = true,
                        textStyle = TextStyle(color = StarkText, fontSize = 13.sp),
                        cursorBrush = SolidColor(StarkCyan),
                        modifier = Modifier.fillMaxWidth()
                    )
                }
            }

            // Bottom Action Row: Stream Toggle | Snap Button
            Row(
                modifier = Modifier.fillMaxWidth(),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceEvenly
            ) {
                val streamActive = lensState.isStreaming
                Surface(
                    onClick = { onToggleStream(!streamActive) },
                    enabled = cameraReady,
                    shape = rememberChamferedShape(8.dp),
                    color = if (streamActive) Color(0xFF072D40) else Color(0xFF091727),
                    border = BorderStroke(
                        1.2.dp,
                        if (streamActive) StarkEmerald else StarkCyan.copy(alpha = 0.55f)
                    )
                ) {
                    Row(
                        modifier = Modifier.padding(horizontal = 16.dp, vertical = 10.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(6.dp)
                    ) {
                        Icon(
                            imageVector = Icons.Default.Sensors,
                            contentDescription = "Stream 1 FPS",
                            tint = if (streamActive) StarkEmerald else StarkCyanSoft,
                            modifier = Modifier.size(18.dp)
                        )
                        Text(
                            text = if (streamActive) "STREAM ON" else "STREAM",
                            style = MaterialTheme.typography.labelMedium.copy(
                                fontFamily = FontFamily.Monospace,
                                fontWeight = FontWeight.Bold,
                                letterSpacing = 1.sp
                            ),
                            color = if (streamActive) StarkEmerald else StarkText
                        )
                    }
                }

                // Primary SNAP button
                val canSnap = cameraReady && !localCapturing && !lensState.isAnalyzing
                HudCircleIconButton(
                    onClick = {
                        if (!canSnap) return@HudCircleIconButton
                        localCapturing = true
                        scope.launch {
                            try {
                                val bytes = controller.captureSnapJpegBytes(maxDimension = 1280, quality = 84)
                                if (bytes != null && bytes.isNotEmpty()) {
                                    onSnapFrame(bytes, promptText.trim())
                                } else {
                                    onLensError("Could not capture camera image.")
                                }
                            } finally {
                                localCapturing = false
                            }
                        }
                    },
                    enabled = canSnap,
                    size = 64.dp,
                    ringColor = if (canSnap) StarkCyan else StarkCyanDim.copy(alpha = 0.4f),
                    fillColor = if (canSnap) Color(0xFF073147) else Color(0xFF091523),
                    glow = canSnap
                ) {
                    if (localCapturing || (lensState.isAnalyzing && !lensState.isStreaming)) {
                        CircularProgressIndicator(
                            modifier = Modifier.size(24.dp),
                            color = StarkCyan,
                            strokeWidth = 2.5.dp
                        )
                    } else {
                        Icon(
                            imageVector = Icons.Default.CameraAlt,
                            contentDescription = "Snap Photo for JARVIS",
                            tint = if (canSnap) StarkCyan else StarkTextDim,
                            modifier = Modifier.size(26.dp)
                        )
                    }
                }

                Spacer(modifier = Modifier.width(6.dp))
                Text(
                    text = "SNAP",
                    style = MaterialTheme.typography.labelMedium.copy(
                        fontFamily = FontFamily.Monospace,
                        fontWeight = FontWeight.Bold,
                        letterSpacing = 1.sp
                    ),
                    color = if (canSnap) StarkCyan else StarkTextDim
                )
            }
        }
    }
}
