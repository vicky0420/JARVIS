package com.jarvis.mobile.ui.chat

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.animation.AnimatedVisibility
import androidx.compose.animation.core.animateDpAsState
import androidx.compose.animation.fadeIn
import androidx.compose.animation.fadeOut
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.interaction.MutableInteractionSource
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.Send
import androidx.compose.material.icons.automirrored.filled.VolumeOff
import androidx.compose.material.icons.automirrored.filled.VolumeUp
import androidx.compose.material.icons.filled.GraphicEq
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material.icons.filled.VpnKey
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import com.jarvis.mobile.model.ChatMessage
import com.jarvis.mobile.model.ConnectionState
import com.jarvis.mobile.model.MessageSender
import com.jarvis.mobile.ui.theme.*
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

@Composable
fun ChatScreen(
    viewModel: ChatViewModel,
    onNavigateToSettings: () -> Unit,
    onNavigateToPairing: () -> Unit
) {
    val uiState by viewModel.uiState.collectAsState()
    val listState = rememberLazyListState()
    val context = LocalContext.current
    var pendingLiveAfterPermission by remember { mutableStateOf(false) }
    var reactorCompact by remember { mutableStateOf(false) }

    val micPermissionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { isGranted ->
        if (isGranted) {
            viewModel.onMicPermissionGranted(forLiveMode = pendingLiveAfterPermission)
        } else {
            viewModel.onMicPermissionDenied()
        }
        pendingLiveAfterPermission = false
    }

    val handleLiveToggle = {
        if (uiState.isLiveListening) {
            viewModel.toggleLiveListening()
        } else {
            val granted = ContextCompat.checkSelfPermission(
                context,
                Manifest.permission.RECORD_AUDIO
            ) == PackageManager.PERMISSION_GRANTED
            if (granted) {
                viewModel.toggleLiveListening()
            } else {
                pendingLiveAfterPermission = true
                micPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
            }
        }
    }

    val handleMicClick = {
        if (uiState.isLiveListening || uiState.isMicStreaming) {
            viewModel.toggleMic()
        } else {
            val granted = ContextCompat.checkSelfPermission(
                context,
                Manifest.permission.RECORD_AUDIO
            ) == PackageManager.PERMISSION_GRANTED
            if (granted) {
                viewModel.toggleMic()
            } else {
                pendingLiveAfterPermission = false
                micPermissionLauncher.launch(Manifest.permission.RECORD_AUDIO)
            }
        }
    }

    LaunchedEffect(uiState.messages.size) {
        if (uiState.messages.isNotEmpty()) {
            listState.animateScrollToItem(uiState.messages.size - 1)
        }
    }

    val targetReactorSize = when {
        reactorCompact -> 62.dp
        uiState.messages.isEmpty() -> 182.dp
        else -> 132.dp
    }
    val reactorSize by animateDpAsState(targetValue = targetReactorSize, label = "reactorSize")

    StarkHudBackground {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .statusBarsPadding()
        ) {
            // ── Top Stark HUD Header ─────────────────────────────────────────
            StarkHudTopHeader(
                connectionState = uiState.connectionState,
                isLiveListening = uiState.isLiveListening,
                isSpeakerEnabled = uiState.isSpeakerEnabled,
                onToggleLive = handleLiveToggle,
                onToggleSpeaker = { viewModel.toggleSpeaker() },
                onReconnect = { viewModel.reconnect() },
                onNavigateToPairing = onNavigateToPairing,
                onNavigateToSettings = onNavigateToSettings
            )

            // ── Reconnecting / Error Banner ──────────────────────────────────
            AnimatedVisibility(
                visible = uiState.connectionState !is ConnectionState.Connected,
                enter = fadeIn(),
                exit = fadeOut()
            ) {
                ConnectionBanner(
                    state = uiState.connectionState,
                    onRetry = { viewModel.reconnect() }
                )
            }

            // ── Find My Phone Ringing Banner ─────────────────────────────────
            AnimatedVisibility(
                visible = uiState.isFindingPhone,
                enter = fadeIn(),
                exit = fadeOut()
            ) {
                HudChamferCard(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 12.dp, vertical = 4.dp),
                    cutSize = 8.dp,
                    borderColor = StarkRed,
                    accentColor = StarkRed,
                    fillColor = Color(0xFF450A0A).copy(alpha = 0.92f),
                    contentPadding = 10.dp
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(8.dp),
                            modifier = Modifier.weight(1f)
                        ) {
                            Icon(
                                Icons.AutoMirrored.Filled.VolumeUp,
                                contentDescription = null,
                                tint = Color.White
                            )
                            Text(
                                text = "FIND MY PHONE RINGING",
                                style = MaterialTheme.typography.labelSmall.copy(
                                    fontWeight = FontWeight.Bold,
                                    letterSpacing = 1.sp
                                ),
                                color = Color.White
                            )
                        }
                        Surface(
                            onClick = { viewModel.stopFindPhone() },
                            shape = rememberChamferedShape(6.dp),
                            color = Color.White
                        ) {
                            Row(
                                modifier = Modifier.padding(horizontal = 10.dp, vertical = 5.dp),
                                verticalAlignment = Alignment.CenterVertically
                            ) {
                                Icon(
                                    Icons.Default.Stop,
                                    contentDescription = "Stop",
                                    tint = StarkRed,
                                    modifier = Modifier.size(16.dp)
                                )
                                Spacer(modifier = Modifier.width(4.dp))
                                Text(
                                    text = "STOP",
                                    style = MaterialTheme.typography.labelSmall.copy(fontWeight = FontWeight.Bold),
                                    color = StarkRed
                                )
                            }
                        }
                    }
                }
            }

            // ── Arc Reactor Core & Status Readout ────────────────────────────
            Column(
                modifier = Modifier
                    .fillMaxWidth()
                    .clickable(
                        interactionSource = remember { MutableInteractionSource() },
                        indication = null
                    ) { reactorCompact = !reactorCompact }
                    .padding(top = 6.dp, bottom = 4.dp),
                horizontalAlignment = Alignment.CenterHorizontally
            ) {
                ArcReactorCore(
                    connectionState = uiState.connectionState,
                    isLiveListening = uiState.isLiveListening,
                    isMicStreaming = uiState.isMicStreaming,
                    modifier = Modifier.size(reactorSize)
                )

                if (!reactorCompact) {
                    Spacer(modifier = Modifier.height(4.dp))
                    val readinessLine = when {
                        uiState.isLiveListening && uiState.isMicStreaming ->
                            "LIVE VOICE CHANNEL ACTIVE — SPEAK ANYTIME"
                        uiState.isMicStreaming ->
                            "MANUAL MIC ACTIVE — LISTENING TO COMMAND"
                        uiState.isLiveListening ->
                            "ENGAGING LIVE VOICE LINK..."
                        uiState.connectionState is ConnectionState.Connected ->
                            "SYSTEM READY — TAP MIC, ENGAGE LIVE, OR ENTER COMMAND"
                        else ->
                            "AWAITING DESKTOP NODE HANDSHAKE"
                    }
                    Text(
                        text = readinessLine,
                        style = MaterialTheme.typography.labelSmall.copy(
                            fontSize = 9.5.sp,
                            letterSpacing = 0.8.sp
                        ),
                        color = StarkText.copy(alpha = 0.78f),
                        textAlign = TextAlign.Center,
                        modifier = Modifier.padding(horizontal = 20.dp)
                    )

                    Spacer(modifier = Modifier.height(4.dp))
                    val badgeLabel = when (uiState.connectionState) {
                        is ConnectionState.Connected -> if (uiState.isLiveListening) "[ SYS.READY // LIVE ]" else "[ SYS.READY // ONLINE ]"
                        is ConnectionState.Connecting -> "[ LINK // CONNECTING ]"
                        is ConnectionState.Reconnecting -> "[ LINK // RECONNECTING ]"
                        is ConnectionState.Disconnected -> "[ LINK // STANDBY ]"
                        is ConnectionState.Error -> "[ LINK // ATTENTION ]"
                    }
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 36.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        HorizontalDivider(
                            modifier = Modifier.weight(1f),
                            color = StarkCyan.copy(alpha = 0.25f)
                        )
                        Text(
                            text = "  $badgeLabel  ",
                            style = MaterialTheme.typography.labelSmall.copy(
                                fontSize = 9.sp,
                                letterSpacing = 1.sp
                            ),
                            color = StarkCyan.copy(alpha = 0.72f)
                        )
                        HorizontalDivider(
                            modifier = Modifier.weight(1f),
                            color = StarkCyan.copy(alpha = 0.25f)
                        )
                    }
                }
            }

            // ── Chat Message Stream ──────────────────────────────────────────
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .weight(1f)
            ) {
                if (uiState.messages.isEmpty()) {
                    Box(
                        modifier = Modifier
                            .fillMaxSize()
                            .padding(horizontal = 24.dp),
                        contentAlignment = Alignment.Center
                    ) {
                        HudChamferCard(
                            cutSize = 10.dp,
                            borderColor = StarkCyan.copy(alpha = 0.35f),
                            accentColor = StarkGold,
                            fillColor = StarkSurface.copy(alpha = 0.55f),
                            contentPadding = 16.dp
                        ) {
                            Text(
                                text = if (uiState.isLiveListening) {
                                    "Live Listening active. Just speak naturally to JARVIS."
                                } else {
                                    "Core linked. Tap Mic, engage LIVE, or enter a command below."
                                },
                                color = StarkTextDim,
                                style = MaterialTheme.typography.bodyMedium,
                                textAlign = TextAlign.Center
                            )
                        }
                    }
                } else {
                    LazyColumn(
                        state = listState,
                        modifier = Modifier
                            .fillMaxSize()
                            .padding(horizontal = 12.dp),
                        contentPadding = PaddingValues(top = 6.dp, bottom = 10.dp),
                        verticalArrangement = Arrangement.spacedBy(10.dp)
                    ) {
                        items(uiState.messages, key = { it.id }) { message ->
                            ChatMessageItem(message = message)
                        }
                    }
                }
            }

            // ── Bottom Live Pill + Command Input Bar ─────────────────────────
            AnimatedVisibility(visible = uiState.isLiveListening || uiState.isMicStreaming) {
                val isLive = uiState.isLiveListening
                val pillColor = when {
                    isLive && uiState.isMicStreaming -> StarkCyan
                    isLive -> StarkAmber
                    else -> StarkRed
                }
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 24.dp, vertical = 6.dp),
                    contentAlignment = Alignment.Center
                ) {
                    Surface(
                        onClick = handleLiveToggle,
                        shape = RoundedCornerShape(50),
                        color = Color(0xFF061E2E).copy(alpha = 0.94f),
                        border = BorderStroke(1.3.dp, pillColor.copy(alpha = 0.9f)),
                        shadowElevation = 6.dp,
                        modifier = Modifier.drawBehind {
                            drawCircle(
                                brush = Brush.radialGradient(
                                    colors = listOf(pillColor.copy(alpha = 0.22f), Color.Transparent),
                                    radius = size.width * 0.55f
                                )
                            )
                        }
                    ) {
                        Row(
                            modifier = Modifier.padding(horizontal = 18.dp, vertical = 8.dp),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.Center
                        ) {
                            Icon(
                                imageVector = if (isLive) Icons.Default.GraphicEq else Icons.Default.Stop,
                                contentDescription = null,
                                tint = pillColor,
                                modifier = Modifier.size(16.dp)
                            )
                            Spacer(modifier = Modifier.width(8.dp))
                            Text(
                                text = if (isLive) {
                                    if (uiState.isMicStreaming) {
                                        "Live Listening ON — speak anytime"
                                    } else {
                                        "Live Listening paused while reconnecting..."
                                    }
                                } else {
                                    "Manual Mic ON — tap Stop when done"
                                },
                                style = MaterialTheme.typography.labelMedium.copy(
                                    fontWeight = FontWeight.Medium
                                ),
                                color = StarkText
                            )
                        }
                    }
                }
            }

            ChatInputBar(
                text = uiState.inputText,
                isSending = uiState.isSending,
                isMicStreaming = uiState.isMicStreaming,
                isLiveListening = uiState.isLiveListening,
                onTextChange = viewModel::onInputTextChanged,
                onSend = viewModel::sendMessage,
                onMicClick = handleMicClick
            )
        }
    }
}

@Composable
private fun StarkHudTopHeader(
    connectionState: ConnectionState,
    isLiveListening: Boolean,
    isSpeakerEnabled: Boolean,
    onToggleLive: () -> Unit,
    onToggleSpeaker: () -> Unit,
    onReconnect: () -> Unit,
    onNavigateToPairing: () -> Unit,
    onNavigateToSettings: () -> Unit
) {
    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(Color(0xFF050C17).copy(alpha = 0.84f))
            .padding(horizontal = 14.dp, vertical = 10.dp)
    ) {
        // Row 1: JARVIS HUD Wordmark + LIVE Capsule Toggle
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Box(
                modifier = Modifier.drawBehind {
                    // Subtle Stark HUD arcs flanking JARVIS title
                    val w = size.width
                    val h = size.height
                    drawLine(
                        StarkCyan.copy(alpha = 0.45f),
                        Offset(0f, 0f),
                        Offset(16.dp.toPx(), 0f),
                        strokeWidth = 2f
                    )
                    drawLine(
                        StarkCyan.copy(alpha = 0.45f),
                        Offset(0f, 0f),
                        Offset(0f, 10.dp.toPx()),
                        strokeWidth = 2f
                    )
                    drawLine(
                        StarkGold.copy(alpha = 0.65f),
                        Offset(w - 18.dp.toPx(), h),
                        Offset(w, h),
                        strokeWidth = 2f
                    )
                    drawLine(
                        StarkGold.copy(alpha = 0.65f),
                        Offset(w, h - 10.dp.toPx()),
                        Offset(w, h),
                        strokeWidth = 2f
                    )
                }.padding(horizontal = 10.dp, vertical = 3.dp)
            ) {
                Text(
                    text = "JARVIS",
                    style = MaterialTheme.typography.titleLarge.copy(
                        fontFamily = FontFamily.Monospace,
                        fontWeight = FontWeight.ExtraBold,
                        fontSize = 23.sp,
                        letterSpacing = 3.5.sp
                    ),
                    color = StarkCyan
                )
            }

            // Futuristic LIVE Capsule Toggle
            val liveRing = if (isLiveListening) StarkCyan else StarkTextDim.copy(alpha = 0.45f)
            val liveOuterRing = if (isLiveListening) StarkGold.copy(alpha = 0.7f) else StarkTextDim.copy(alpha = 0.25f)
            Box(
                modifier = Modifier
                    .border(
                        width = 1.dp,
                        color = liveOuterRing,
                        shape = RoundedCornerShape(50)
                    )
                    .padding(3.dp)
            ) {
                Surface(
                    onClick = onToggleLive,
                    shape = RoundedCornerShape(50),
                    color = if (isLiveListening) Color(0xFF072B3F) else Color(0xFF0A1628),
                    border = BorderStroke(1.5.dp, liveRing)
                ) {
                    Row(
                        modifier = Modifier.padding(horizontal = 14.dp, vertical = 5.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        Icon(
                            imageVector = Icons.Default.GraphicEq,
                            contentDescription = "Toggle Live Listening",
                            modifier = Modifier.size(16.dp),
                            tint = if (isLiveListening) StarkCyan else StarkTextDim
                        )
                        Spacer(modifier = Modifier.width(6.dp))
                        Text(
                            text = "LIVE",
                            style = MaterialTheme.typography.labelMedium.copy(
                                fontFamily = FontFamily.Monospace,
                                fontWeight = FontWeight.Bold,
                                letterSpacing = 1.6.sp
                            ),
                            color = if (isLiveListening) StarkText else StarkTextDim
                        )
                    }
                }
            }
        }

        Spacer(modifier = Modifier.height(8.dp))

        // Row 2: Telemetry Status Left + 4 Circular HUD Icons Right
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Column(modifier = Modifier.weight(1f)) {
                ConnectionStatusSubtext(state = connectionState)
                Spacer(modifier = Modifier.height(2.dp))
                val subLine = when (connectionState) {
                    is ConnectionState.Connected ->
                        if (isSpeakerEnabled) "LINK: ACTIVE // VOICE ON" else "LINK: ACTIVE // VOICE MUTED"
                    is ConnectionState.Connecting -> "LINK: HANDSHAKE IN PROGRESS"
                    is ConnectionState.Reconnecting -> "LINK: RETRYING CONNECTION"
                    is ConnectionState.Disconnected -> "LINK: OFFLINE // STANDBY"
                    is ConnectionState.Error -> "LINK: CHECK SERVER OR KEY"
                }
                Text(
                    text = subLine,
                    style = MaterialTheme.typography.labelSmall.copy(
                        fontSize = 9.sp,
                        letterSpacing = 0.7.sp
                    ),
                    color = StarkTextDim.copy(alpha = 0.78f),
                    maxLines = 1
                )
            }

            Row(
                horizontalArrangement = Arrangement.spacedBy(7.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                HudCircleIconButton(
                    onClick = onToggleSpeaker,
                    glow = isSpeakerEnabled,
                    ringColor = if (isSpeakerEnabled) StarkCyan else StarkTextDim.copy(alpha = 0.4f)
                ) {
                    Icon(
                        imageVector = if (isSpeakerEnabled) {
                            Icons.AutoMirrored.Filled.VolumeUp
                        } else {
                            Icons.AutoMirrored.Filled.VolumeOff
                        },
                        contentDescription = if (isSpeakerEnabled) "JARVIS Voice On" else "JARVIS Voice Off",
                        tint = if (isSpeakerEnabled) StarkCyan else StarkTextDim,
                        modifier = Modifier.size(18.dp)
                    )
                }

                HudCircleIconButton(onClick = onReconnect) {
                    Icon(
                        imageVector = Icons.Default.Refresh,
                        contentDescription = "Reconnect",
                        tint = StarkCyanSoft,
                        modifier = Modifier.size(18.dp)
                    )
                }

                HudCircleIconButton(onClick = onNavigateToPairing) {
                    Icon(
                        imageVector = Icons.Default.VpnKey,
                        contentDescription = "Pairing",
                        tint = StarkGoldBright,
                        modifier = Modifier.size(17.dp)
                    )
                }

                HudCircleIconButton(onClick = onNavigateToSettings) {
                    Icon(
                        imageVector = Icons.Default.Settings,
                        contentDescription = "Settings",
                        tint = StarkCyanSoft,
                        modifier = Modifier.size(18.dp)
                    )
                }
            }
        }
    }

    // Crisp HUD separator line
    Canvas(
        modifier = Modifier
            .fillMaxWidth()
            .height(2.dp)
    ) {
        drawLine(
            brush = Brush.horizontalGradient(
                colors = listOf(
                    Color.Transparent,
                    StarkCyan.copy(alpha = 0.65f),
                    StarkGold.copy(alpha = 0.45f),
                    StarkCyan.copy(alpha = 0.65f),
                    Color.Transparent
                )
            ),
            start = Offset(0f, 1f),
            end = Offset(size.width, 1f),
            strokeWidth = 2f
        )
    }
}

@Composable
fun ConnectionStatusSubtext(state: ConnectionState) {
    val (color, text) = when (state) {
        is ConnectionState.Connected -> StarkEmerald to "CONNECTED"
        is ConnectionState.Connecting -> StarkAmber to "CONNECTING..."
        is ConnectionState.Reconnecting -> StarkAmber to "RECONNECTING (${state.attempt})"
        is ConnectionState.Disconnected -> StarkTextDim to "DISCONNECTED"
        is ConnectionState.Error -> StarkRed to "ERROR"
    }

    Row(verticalAlignment = Alignment.CenterVertically) {
        Text(
            text = "[",
            style = MaterialTheme.typography.labelSmall.copy(fontSize = 10.sp),
            color = StarkCyan.copy(alpha = 0.65f)
        )
        Spacer(modifier = Modifier.width(3.dp))
        Box(
            modifier = Modifier
                .size(6.dp)
                .clip(CircleShape)
                .background(color)
        )
        Spacer(modifier = Modifier.width(3.dp))
        Text(
            text = "] $text",
            style = MaterialTheme.typography.labelSmall.copy(
                fontWeight = FontWeight.Bold,
                fontSize = 10.sp,
                letterSpacing = 1.sp
            ),
            color = color
        )
        Spacer(modifier = Modifier.width(6.dp))
        SignalBarsIcon(
            active = state is ConnectionState.Connected,
            color = color
        )
    }
}

@Composable
fun ConnectionBanner(state: ConnectionState, onRetry: () -> Unit) {
    val borderColor = when (state) {
        is ConnectionState.Error -> StarkRed
        is ConnectionState.Reconnecting, is ConnectionState.Connecting -> StarkAmber
        else -> StarkCyanDim
    }
    val fillColor = when (state) {
        is ConnectionState.Error -> Color(0xFF3F0D12).copy(alpha = 0.85f)
        else -> Color(0xFF1A2336).copy(alpha = 0.88f)
    }

    HudChamferCard(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 12.dp, vertical = 4.dp),
        cutSize = 8.dp,
        borderColor = borderColor.copy(alpha = 0.8f),
        accentColor = borderColor,
        fillColor = fillColor,
        contentPadding = 10.dp
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Text(
                text = state.label,
                style = MaterialTheme.typography.bodySmall,
                color = StarkText,
                modifier = Modifier.weight(1f).padding(end = 8.dp)
            )
            OutlinedButton(
                onClick = onRetry,
                shape = rememberChamferedShape(6.dp),
                border = BorderStroke(1.dp, borderColor),
                contentPadding = PaddingValues(horizontal = 12.dp, vertical = 4.dp)
            ) {
                Text(
                    "RETRY",
                    style = MaterialTheme.typography.labelSmall.copy(fontWeight = FontWeight.Bold),
                    color = borderColor
                )
            }
        }
    }
}

@Composable
fun ChatMessageItem(message: ChatMessage) {
    val isUser = message.sender == MessageSender.USER
    val isSystem = message.sender == MessageSender.SYSTEM

    val borderColor = when {
        isUser -> StarkGold.copy(alpha = 0.72f)
        isSystem -> StarkRed.copy(alpha = 0.75f)
        else -> StarkCyan.copy(alpha = 0.72f)
    }
    val accentColor = when {
        isUser -> StarkGoldBright
        isSystem -> StarkRed
        else -> StarkCyan
    }
    val fillColor = when {
        isUser -> Color(0xFF0E1B2B).copy(alpha = 0.90f)
        isSystem -> Color(0xFF2B1018).copy(alpha = 0.88f)
        else -> Color(0xFF0A182A).copy(alpha = 0.90f)
    }
    val senderLabel = when (message.sender) {
        MessageSender.USER -> "YOU"
        MessageSender.JARVIS -> "JARVIS"
        MessageSender.SYSTEM -> "SYSTEM"
    }
    val timeString = remember(message.timestamp) {
        SimpleDateFormat("HH:mm:ss", Locale.getDefault()).format(Date(message.timestamp))
    }

    Box(
        modifier = Modifier.fillMaxWidth(),
        contentAlignment = if (isUser) Alignment.CenterEnd else Alignment.CenterStart
    ) {
        HudChamferCard(
            modifier = Modifier.widthIn(min = 190.dp, max = 315.dp),
            cutSize = 10.dp,
            borderColor = borderColor,
            accentColor = accentColor,
            fillColor = fillColor,
            contentPadding = 12.dp
        ) {
            Column(modifier = Modifier.fillMaxWidth()) {
                Row(
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = "$senderLabel  •  $timeString",
                        style = MaterialTheme.typography.labelSmall.copy(
                            fontWeight = FontWeight.Bold,
                            fontSize = 10.sp,
                            letterSpacing = 1.sp
                        ),
                        color = accentColor
                    )
                }

                Spacer(modifier = Modifier.height(5.dp))

                Text(
                    text = message.text,
                    style = MaterialTheme.typography.bodyMedium,
                    color = if (isSystem) Color(0xFFFECACA) else StarkText
                )

                Spacer(modifier = Modifier.height(6.dp))

                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.SpaceBetween,
                    verticalAlignment = Alignment.CenterVertically
                ) {
                    Text(
                        text = timeString,
                        style = MaterialTheme.typography.labelSmall.copy(fontSize = 9.sp),
                        color = StarkTextDim.copy(alpha = 0.7f)
                    )
                    if (!isUser) {
                        Text(
                            text = if (isSystem) "SYS.ALERT" else "SYS.ONLINE",
                            style = MaterialTheme.typography.labelSmall.copy(
                                fontSize = 8.5.sp,
                                letterSpacing = 0.8.sp
                            ),
                            color = accentColor.copy(alpha = 0.65f)
                        )
                    }
                }
            }
        }
    }
}

@Composable
fun ChatInputBar(
    text: String,
    isSending: Boolean,
    isMicStreaming: Boolean,
    isLiveListening: Boolean,
    onTextChange: (String) -> Unit,
    onSend: () -> Unit,
    onMicClick: () -> Unit
) {
    val micRingColor = when {
        isLiveListening -> StarkCyan
        isMicStreaming -> StarkRed
        else -> StarkCyanSoft
    }

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(Color(0xFF040A13).copy(alpha = 0.94f))
    ) {
        HorizontalDivider(color = StarkCyan.copy(alpha = 0.25f))
        Row(
            modifier = Modifier
                .fillMaxWidth()
                .padding(horizontal = 12.dp, vertical = 10.dp)
                .navigationBarsPadding()
                .imePadding(),
            verticalAlignment = Alignment.CenterVertically
        ) {
            // Left: Circular Glowing Mic Button (matches mockup)
            HudCircleIconButton(
                onClick = onMicClick,
                size = 46.dp,
                ringColor = micRingColor,
                fillColor = when {
                    isLiveListening -> Color(0xFF072D40)
                    isMicStreaming -> Color(0xFF450A0A)
                    else -> Color(0xFF091A2E)
                },
                glow = true
            ) {
                Icon(
                    imageVector = when {
                        isLiveListening -> Icons.Default.GraphicEq
                        isMicStreaming -> Icons.Default.Stop
                        else -> Icons.Default.Mic
                    },
                    contentDescription = when {
                        isLiveListening -> "Turn Off Live Listening"
                        isMicStreaming -> "Stop Listening"
                        else -> "Talk to JARVIS"
                    },
                    tint = micRingColor,
                    modifier = Modifier.size(22.dp)
                )
            }

            Spacer(modifier = Modifier.width(10.dp))

            // Center: Chamfered Command Input Field
            HudChamferCard(
                modifier = Modifier.weight(1f),
                cutSize = 8.dp,
                borderColor = StarkCyan.copy(alpha = 0.48f),
                accentColor = StarkCyan.copy(alpha = 0.85f),
                fillColor = Color(0xFF081424).copy(alpha = 0.92f)
            ) {
                Box(
                    modifier = Modifier
                        .fillMaxWidth()
                        .padding(horizontal = 14.dp, vertical = 11.dp),
                    contentAlignment = Alignment.CenterStart
                ) {
                    if (text.isEmpty()) {
                        Text(
                            text = "Command JARVIS...",
                            style = MaterialTheme.typography.bodyMedium,
                            color = StarkTextDim.copy(alpha = 0.65f)
                        )
                    }
                    BasicTextField(
                        value = text,
                        onValueChange = onTextChange,
                        textStyle = TextStyle(
                            color = StarkText,
                            fontSize = 14.sp,
                            fontFamily = FontFamily.Default
                        ),
                        cursorBrush = SolidColor(StarkCyan),
                        maxLines = 4,
                        modifier = Modifier.fillMaxWidth()
                    )
                }
            }

            Spacer(modifier = Modifier.width(10.dp))

            // Right: Circular Glowing Send Button (matches mockup)
            val canSend = text.isNotBlank() && !isSending
            HudCircleIconButton(
                onClick = onSend,
                enabled = canSend,
                size = 46.dp,
                ringColor = if (canSend) StarkCyan else StarkCyanDim.copy(alpha = 0.35f),
                fillColor = if (canSend) Color(0xFF073147) else Color(0xFF081525),
                glow = canSend
            ) {
                Icon(
                    imageVector = Icons.AutoMirrored.Filled.Send,
                    contentDescription = "Send",
                    tint = if (canSend) StarkCyan else StarkTextDim.copy(alpha = 0.45f),
                    modifier = Modifier.size(20.dp)
                )
            }
        }
    }
}
