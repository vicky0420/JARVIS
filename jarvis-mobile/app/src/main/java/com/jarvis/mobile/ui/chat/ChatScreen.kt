package com.jarvis.mobile.ui.chat

import android.Manifest
import android.content.pm.PackageManager
import androidx.activity.compose.BackHandler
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
import androidx.compose.material.icons.filled.AttachFile
import androidx.compose.material.icons.filled.CenterFocusWeak
import androidx.compose.material.icons.filled.GraphicEq
import androidx.compose.material.icons.filled.Lock
import androidx.compose.material.icons.filled.Mic
import androidx.compose.material.icons.filled.MicOff
import androidx.compose.material.icons.filled.PauseCircle
import androidx.compose.material.icons.filled.PowerSettingsNew
import androidx.compose.material.icons.filled.Refresh
import androidx.compose.material.icons.filled.Settings
import androidx.compose.material.icons.filled.Speed
import androidx.compose.material.icons.filled.Stop
import androidx.compose.material.icons.filled.VpnKey
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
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
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import com.jarvis.mobile.model.ChatMessage
import com.jarvis.mobile.model.ConnectionState
import com.jarvis.mobile.model.MessageSender
import com.jarvis.mobile.model.PcLockState
import com.jarvis.mobile.model.PcPowerState
import com.jarvis.mobile.model.PcStatus
import com.jarvis.mobile.model.PcTelemetry
import com.jarvis.mobile.model.QuotaStatus
import com.jarvis.mobile.model.SystemTone
import com.jarvis.mobile.network.TailscaleStatus
import com.jarvis.mobile.ui.lens.LensOverlay
import com.jarvis.mobile.ui.theme.*
import kotlin.math.roundToInt
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

@Composable
fun ChatScreen(
    viewModel: ChatViewModel,
    onNavigateToSettings: () -> Unit,
    onNavigateToPairing: () -> Unit,
    onNavigateToQuota: () -> Unit = {}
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

    val filePickerLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.OpenDocument()
    ) { uri ->
        if (uri != null) {
            viewModel.sendFileToPc(context.contentResolver, uri)
        }
    }

    val cameraPermissionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { granted ->
        if (granted) {
            viewModel.openLensMode()
        } else {
            viewModel.setLensError("Camera permission is needed to use Lens Mode.")
        }
    }

    val handleToggleLens = {
        if (uiState.lensState.isOpen) {
            viewModel.closeLensMode()
        } else {
            val granted = ContextCompat.checkSelfPermission(
                context,
                Manifest.permission.CAMERA
            ) == PackageManager.PERMISSION_GRANTED
            if (granted) {
                viewModel.openLensMode()
            } else {
                cameraPermissionLauncher.launch(Manifest.permission.CAMERA)
            }
        }
    }

    val lifecycleOwner = LocalLifecycleOwner.current
    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_PAUSE) {
                viewModel.closeLensMode()
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }

    BackHandler(enabled = uiState.lensState.isOpen) {
        viewModel.closeLensMode()
    }

    LaunchedEffect(uiState.messages.size) {
        if (uiState.messages.isNotEmpty()) {
            listState.animateScrollToItem(uiState.messages.size - 1)
        }
    }

    val targetReactorSize = when {
        reactorCompact -> 62.dp
        uiState.messages.isEmpty() -> 148.dp
        else -> 112.dp
    }
    val reactorSize by animateDpAsState(targetValue = targetReactorSize, label = "reactorSize")

    StarkHudBackground {
        Box(modifier = Modifier.fillMaxSize()) {
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .statusBarsPadding()
            ) {
                // ── Top Stark HUD Header ─────────────────────────────────────
                StarkHudTopHeader(
                    connectionState = uiState.connectionState,
                    tailscaleStatus = uiState.tailscaleStatus,
                    isJarvisAwake = uiState.isJarvisAwake,
                    isWakingJarvis = uiState.isWakingJarvis,
                    isLiveListening = uiState.isLiveListening,
                    isSpeakerEnabled = uiState.isSpeakerEnabled,
                    isJarvisMuted = uiState.isJarvisMuted,
                    isLensOpen = uiState.lensState.isOpen,
                    onWakeJarvis = { viewModel.wakeUpJarvis() },
                    onToggleLive = handleLiveToggle,
                    onToggleLens = handleToggleLens,
                    onToggleSpeaker = { viewModel.toggleSpeaker() },
                    onToggleJarvisMute = { viewModel.toggleJarvisMute() },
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

            // ── Arc Reactor Core & Flanking Telemetry HUD (matches user HUD) ──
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
                if (!reactorCompact) {
                    HeroTelemetryWithReactor(
                        telemetry = uiState.pcTelemetry,
                        isConnected = uiState.connectionState is ConnectionState.Connected,
                        connectionState = uiState.connectionState,
                        isLiveListening = uiState.isLiveListening,
                        isMicStreaming = uiState.isMicStreaming,
                        reactorSize = reactorSize
                    )

                    Spacer(modifier = Modifier.height(6.dp))

                    // ── Inline PC Status Pill (Left) + Quota Pill (Center) + LOCK PC (Right) ──
                    PcStatusCard(
                        pcStatus = uiState.pcStatus,
                        quotaStatus = uiState.quotaStatus,
                        onLockPc = { viewModel.lockPc() },
                        onOpenQuota = onNavigateToQuota
                    )

                    Spacer(modifier = Modifier.height(6.dp))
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
                } else {
                    ArcReactorCore(
                        connectionState = uiState.connectionState,
                        isLiveListening = uiState.isLiveListening,
                        isMicStreaming = uiState.isMicStreaming,
                        modifier = Modifier.size(reactorSize)
                    )
                    Spacer(modifier = Modifier.height(2.dp))
                    PcTelemetryStrip(
                        telemetry = uiState.pcTelemetry,
                        isConnected = uiState.connectionState is ConnectionState.Connected
                    )
                    Spacer(modifier = Modifier.height(4.dp))
                    PcStatusCard(
                        pcStatus = uiState.pcStatus,
                        quotaStatus = uiState.quotaStatus,
                        onLockPc = { viewModel.lockPc() },
                        onOpenQuota = onNavigateToQuota
                    )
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
                isTransferringFile = uiState.isTransferringFile,
                onTextChange = viewModel::onInputTextChanged,
                onSend = viewModel::sendMessage,
                onMicClick = handleMicClick,
                onAttachClick = { filePickerLauncher.launch(arrayOf("*/*")) }
            )
            }

            AnimatedVisibility(
                visible = uiState.lensState.isOpen,
                enter = fadeIn(),
                exit = fadeOut()
            ) {
                LensOverlay(
                    lensState = uiState.lensState,
                    onClose = { viewModel.closeLensMode() },
                    onSnapFrame = { bytes, prompt ->
                        viewModel.submitLensFrame(context, bytes, mode = "snap", prompt = prompt)
                    },
                    onStreamFrame = { bytes, prompt ->
                        viewModel.submitLensFrame(context, bytes, mode = "stream", prompt = prompt)
                    },
                    onToggleStream = { enabled -> viewModel.toggleLensStream(enabled) },
                    onTorchChanged = { on -> viewModel.setLensTorch(on) },
                    onLensError = { err -> viewModel.setLensError(err) }
                )
            }
        }
    }
}

@Composable
private fun StarkHudTopHeader(
    connectionState: ConnectionState,
    tailscaleStatus: TailscaleStatus,
    isJarvisAwake: Boolean,
    isWakingJarvis: Boolean,
    isLiveListening: Boolean,
    isSpeakerEnabled: Boolean,
    isJarvisMuted: Boolean = false,
    isLensOpen: Boolean,
    onWakeJarvis: () -> Unit,
    onToggleLive: () -> Unit,
    onToggleLens: () -> Unit,
    onToggleSpeaker: () -> Unit,
    onToggleJarvisMute: () -> Unit = {},
    onReconnect: () -> Unit,
    onNavigateToPairing: () -> Unit,
    onNavigateToSettings: () -> Unit
) {
    val isJarvisOnline = (connectionState is ConnectionState.Connected) && isJarvisAwake
    val canWake = !isJarvisOnline && !isWakingJarvis
    val wakeColor = when {
        isWakingJarvis -> StarkAmber
        isJarvisOnline -> StarkEmerald
        else -> StarkCyan
    }

    Column(
        modifier = Modifier
            .fillMaxWidth()
            .background(Color(0xFF050C17).copy(alpha = 0.84f))
            .padding(horizontal = 14.dp, vertical = 10.dp)
    ) {
        // Row 1: JARVIS Wordmark + Circular Power Wake Button + Right Controls
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp)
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

                // Circular Power Wake Button beside JARVIS title
                Surface(
                    onClick = onWakeJarvis,
                    enabled = canWake,
                    shape = CircleShape,
                    color = if (canWake) Color(0xFF072B3F) else Color(0xFF081424),
                    border = BorderStroke(
                        width = 1.4.dp,
                        color = if (canWake) StarkCyan else wakeColor.copy(alpha = 0.55f)
                    ),
                    modifier = Modifier
                        .size(36.dp)
                        .alpha(if (isJarvisOnline) 0.35f else 1f)
                ) {
                    Box(
                        modifier = Modifier.fillMaxSize(),
                        contentAlignment = Alignment.Center
                    ) {
                        Icon(
                            imageVector = Icons.Default.PowerSettingsNew,
                            contentDescription = if (isJarvisOnline) "JARVIS Online" else "Wake Up JARVIS",
                            tint = wakeColor,
                            modifier = Modifier.size(19.dp)
                        )
                    }
                }
            }

            // Top-Right Controls: Cut-corner LENS toggle + LIVE Capsule Toggle
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                Surface(
                    onClick = onToggleLens,
                    shape = rememberChamferedShape(8.dp),
                    color = if (isLensOpen) Color(0xFF072B3F) else Color(0xFF081424),
                    border = BorderStroke(
                        width = 1.2.dp,
                        color = if (isLensOpen) StarkCyan else StarkCyan.copy(alpha = 0.55f)
                    )
                ) {
                    Row(
                        modifier = Modifier.padding(horizontal = 10.dp, vertical = 6.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(5.dp)
                    ) {
                        Icon(
                            imageVector = Icons.Default.CenterFocusWeak,
                            contentDescription = "Camera Lens Mode",
                            modifier = Modifier.size(16.dp),
                            tint = StarkCyan
                        )
                        Text(
                            text = "LENS",
                            style = MaterialTheme.typography.labelMedium.copy(
                                fontFamily = FontFamily.Monospace,
                                fontWeight = FontWeight.Bold,
                                letterSpacing = 1.2.sp
                            ),
                            color = if (isLensOpen) StarkCyan else StarkText
                        )
                    }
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
                            modifier = Modifier.padding(horizontal = 12.dp, vertical = 5.dp),
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Icon(
                                imageVector = Icons.Default.GraphicEq,
                                contentDescription = "Toggle Live Listening",
                                modifier = Modifier.size(16.dp),
                                tint = if (isLiveListening) StarkCyan else StarkTextDim
                            )
                            Spacer(modifier = Modifier.width(5.dp))
                            Text(
                                text = "LIVE",
                                style = MaterialTheme.typography.labelMedium.copy(
                                    fontFamily = FontFamily.Monospace,
                                    fontWeight = FontWeight.Bold,
                                    letterSpacing = 1.5.sp
                                ),
                                color = if (isLiveListening) StarkText else StarkTextDim
                            )
                        }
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
                Spacer(modifier = Modifier.height(3.dp))
                TailscaleStatusBadge(status = tailscaleStatus)
            }

            Row(
                horizontalArrangement = Arrangement.spacedBy(7.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                HudCircleIconButton(
                    onClick = onToggleJarvisMute,
                    glow = isJarvisMuted,
                    ringColor = if (isJarvisMuted) StarkRed else StarkEmerald.copy(alpha = 0.72f)
                ) {
                    Icon(
                        imageVector = if (isJarvisMuted) Icons.Default.MicOff else Icons.Default.Mic,
                        contentDescription = if (isJarvisMuted) "Unmute JARVIS" else "Mute JARVIS",
                        tint = if (isJarvisMuted) StarkRed else StarkEmerald,
                        modifier = Modifier.size(18.dp)
                    )
                }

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
    val effectiveTone = if (!isSystem) {
        SystemTone.INFO
    } else when {
        message.systemTone == SystemTone.WARNING -> SystemTone.WARNING
        message.systemTone == SystemTone.SUCCESS ||
            message.text.contains("already running", ignoreCase = true) -> SystemTone.SUCCESS
        message.systemTone == SystemTone.INFO ||
            message.text.contains("launched", ignoreCase = true) -> SystemTone.INFO
        else -> SystemTone.ALERT
    }

    val borderColor = when {
        isUser -> StarkGold.copy(alpha = 0.72f)
        isSystem && effectiveTone == SystemTone.WARNING -> StarkGoldBright.copy(alpha = 0.85f)
        isSystem && effectiveTone == SystemTone.INFO -> StarkCyanSoft.copy(alpha = 0.80f)
        isSystem && effectiveTone == SystemTone.SUCCESS -> StarkEmerald.copy(alpha = 0.80f)
        isSystem -> StarkRed.copy(alpha = 0.75f)
        else -> StarkCyan.copy(alpha = 0.72f)
    }
    val accentColor = when {
        isUser -> StarkGoldBright
        isSystem && effectiveTone == SystemTone.WARNING -> StarkGoldBright
        isSystem && effectiveTone == SystemTone.INFO -> StarkCyanSoft
        isSystem && effectiveTone == SystemTone.SUCCESS -> StarkEmerald
        isSystem -> StarkRed
        else -> StarkCyan
    }
    val fillColor = when {
        isUser -> Color(0xFF0E1B2B).copy(alpha = 0.90f)
        isSystem && effectiveTone == SystemTone.WARNING -> Color(0xFF2A1D06).copy(alpha = 0.92f)
        isSystem && effectiveTone == SystemTone.INFO -> Color(0xFF091B30).copy(alpha = 0.90f)
        isSystem && effectiveTone == SystemTone.SUCCESS -> Color(0xFF07231C).copy(alpha = 0.90f)
        isSystem -> Color(0xFF2B1018).copy(alpha = 0.88f)
        else -> Color(0xFF0A182A).copy(alpha = 0.90f)
    }
    val bodyTextColor = when {
        isSystem && effectiveTone == SystemTone.WARNING -> Color(0xFFFDE68A)
        isSystem && effectiveTone == SystemTone.INFO -> Color(0xFFBAE6FD)
        isSystem && effectiveTone == SystemTone.SUCCESS -> Color(0xFFA7F3D0)
        isSystem -> Color(0xFFFECACA)
        else -> StarkText
    }
    val sysTag = when (effectiveTone) {
        SystemTone.WARNING -> "SYS.WARN"
        SystemTone.INFO -> "SYS.INFO"
        SystemTone.SUCCESS -> "SYS.ONLINE"
        SystemTone.ALERT -> "SYS.ALERT"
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
                    color = bodyTextColor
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
                            text = if (isSystem) sysTag else "SYS.ONLINE",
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
    isTransferringFile: Boolean,
    onTextChange: (String) -> Unit,
    onSend: () -> Unit,
    onMicClick: () -> Unit,
    onAttachClick: () -> Unit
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
                .padding(horizontal = 10.dp, vertical = 10.dp)
                .navigationBarsPadding()
                .imePadding(),
            verticalAlignment = Alignment.CenterVertically
        ) {
            // Left: Circular Glowing Mic Button (matches mockup)
            HudCircleIconButton(
                onClick = onMicClick,
                size = 44.dp,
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
                    modifier = Modifier.size(21.dp)
                )
            }

            Spacer(modifier = Modifier.width(8.dp))

            // Attach / Send File to PC Button
            HudCircleIconButton(
                onClick = onAttachClick,
                enabled = !isTransferringFile,
                size = 38.dp,
                ringColor = StarkCyan.copy(alpha = if (isTransferringFile) 0.9f else 0.55f),
                fillColor = Color(0xFF081728),
                glow = isTransferringFile
            ) {
                if (isTransferringFile) {
                    CircularProgressIndicator(
                        modifier = Modifier.size(16.dp),
                        color = StarkCyan,
                        strokeWidth = 2.dp
                    )
                } else {
                    Icon(
                        imageVector = Icons.Default.AttachFile,
                        contentDescription = "Send file to PC",
                        tint = StarkCyanSoft,
                        modifier = Modifier.size(18.dp)
                    )
                }
            }

            Spacer(modifier = Modifier.width(8.dp))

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

private data class TelemetryDisplay(
    val cpuText: String,
    val cpuPct: Float?,
    val gpuText: String,
    val gpuPct: Float?,
    val ramText: String,
    val ramSub: String,
    val ramPct: Float?,
    val tempText: String,
    val tempSub: String,
    val tempC: Float?,
    val cpuColor: Color,
    val gpuColor: Color,
    val ramColor: Color,
    val tempColor: Color
)

private fun computeTelemetryDisplay(telemetry: PcTelemetry?, isConnected: Boolean): TelemetryDisplay {
    val active = isConnected && telemetry != null
    val cpuPct = if (active) telemetry?.cpuPercent else null
    val gpuPct = if (active) telemetry?.gpuPercent else null
    val ramPct = if (active) telemetry?.ramPercent else null
    val tempC = if (active) telemetry?.tempC else null

    fun loadColor(pct: Float?): Color = when {
        pct == null -> StarkTextDim
        pct >= 85f -> StarkRed
        pct >= 65f -> StarkGoldBright
        else -> StarkCyan
    }

    val tempColor = when {
        tempC == null -> StarkTextDim
        tempC >= 82f -> StarkRed
        tempC >= 68f -> StarkAmber
        else -> StarkEmerald
    }

    return TelemetryDisplay(
        cpuText = cpuPct?.let { "${it.roundToInt()}%" } ?: "--",
        cpuPct = cpuPct,
        gpuText = gpuPct?.let { "${it.roundToInt()}%" } ?: "--",
        gpuPct = gpuPct,
        ramText = ramPct?.let { "${it.roundToInt()}%" } ?: "--",
        ramSub = if (active && telemetry?.ramUsedGb != null) {
            String.format(Locale.US, "%.1fG", telemetry.ramUsedGb)
        } else {
            "PC RAM"
        },
        ramPct = ramPct,
        tempText = tempC?.let { "${it.roundToInt()}°C" } ?: "--",
        tempSub = if (active && !telemetry?.tempSource.isNullOrBlank()) {
            telemetry!!.tempSource
        } else {
            "THERM"
        },
        tempC = tempC,
        cpuColor = loadColor(cpuPct),
        gpuColor = loadColor(gpuPct),
        ramColor = loadColor(ramPct),
        tempColor = tempColor
    )
}

@Composable
private fun HeroTelemetryWithReactor(
    telemetry: PcTelemetry?,
    isConnected: Boolean,
    connectionState: ConnectionState,
    isLiveListening: Boolean,
    isMicStreaming: Boolean,
    reactorSize: androidx.compose.ui.unit.Dp
) {
    val d = computeTelemetryDisplay(telemetry, isConnected)

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 10.dp, vertical = 2.dp),
        verticalAlignment = Alignment.CenterVertically
    ) {
        Column(
            modifier = Modifier.weight(1f),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            TelemetryMiniTile(
                label = "CPU",
                value = d.cpuText,
                sub = "CORE",
                fraction = ((d.cpuPct ?: 0f) / 100f).coerceIn(0f, 1f),
                accent = d.cpuColor,
                modifier = Modifier.fillMaxWidth()
            )
            TelemetryMiniTile(
                label = "GPU",
                value = d.gpuText,
                sub = "RTX",
                fraction = ((d.gpuPct ?: 0f) / 100f).coerceIn(0f, 1f),
                accent = d.gpuColor,
                modifier = Modifier.fillMaxWidth()
            )
        }

        Spacer(modifier = Modifier.width(8.dp))

        ArcReactorCore(
            connectionState = connectionState,
            isLiveListening = isLiveListening,
            isMicStreaming = isMicStreaming,
            modifier = Modifier.size(reactorSize)
        )

        Spacer(modifier = Modifier.width(8.dp))

        Column(
            modifier = Modifier.weight(1f),
            verticalArrangement = Arrangement.spacedBy(10.dp)
        ) {
            TelemetryMiniTile(
                label = "MEM",
                value = d.ramText,
                sub = d.ramSub,
                fraction = ((d.ramPct ?: 0f) / 100f).coerceIn(0f, 1f),
                accent = d.ramColor,
                modifier = Modifier.fillMaxWidth()
            )
            TelemetryMiniTile(
                label = "TEMP",
                value = d.tempText,
                sub = d.tempSub,
                fraction = ((d.tempC ?: 0f) / 100f).coerceIn(0f, 1f),
                accent = d.tempColor,
                modifier = Modifier.fillMaxWidth()
            )
        }
    }
}

@Composable
private fun PcTelemetryStrip(
    telemetry: PcTelemetry?,
    isConnected: Boolean
) {
    val d = computeTelemetryDisplay(telemetry, isConnected)

    Row(
        modifier = Modifier
            .fillMaxWidth()
            .padding(horizontal = 12.dp, vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp)
    ) {
        TelemetryMiniTile(
            label = "CPU",
            value = d.cpuText,
            sub = "CORE",
            fraction = ((d.cpuPct ?: 0f) / 100f).coerceIn(0f, 1f),
            accent = d.cpuColor,
            modifier = Modifier.weight(1f)
        )
        TelemetryMiniTile(
            label = "GPU",
            value = d.gpuText,
            sub = "RTX",
            fraction = ((d.gpuPct ?: 0f) / 100f).coerceIn(0f, 1f),
            accent = d.gpuColor,
            modifier = Modifier.weight(1f)
        )
        TelemetryMiniTile(
            label = "MEM",
            value = d.ramText,
            sub = d.ramSub,
            fraction = ((d.ramPct ?: 0f) / 100f).coerceIn(0f, 1f),
            accent = d.ramColor,
            modifier = Modifier.weight(1f)
        )
        TelemetryMiniTile(
            label = "TEMP",
            value = d.tempText,
            sub = d.tempSub,
            fraction = ((d.tempC ?: 0f) / 100f).coerceIn(0f, 1f),
            accent = d.tempColor,
            modifier = Modifier.weight(1f)
        )
    }
}

@Composable
private fun TelemetryMiniTile(
    label: String,
    value: String,
    sub: String,
    fraction: Float,
    accent: Color,
    modifier: Modifier = Modifier
) {
    HudChamferCard(
        modifier = modifier,
        cutSize = 6.dp,
        borderColor = accent.copy(alpha = 0.45f),
        accentColor = accent,
        fillColor = Color(0xFF071322).copy(alpha = 0.88f),
        contentPadding = 7.dp
    ) {
        Column(modifier = Modifier.fillMaxWidth()) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = label,
                    style = MaterialTheme.typography.labelSmall.copy(
                        fontSize = 8.5.sp,
                        fontWeight = FontWeight.Bold,
                        letterSpacing = 0.8.sp
                    ),
                    color = StarkTextDim
                )
                Text(
                    text = sub,
                    style = MaterialTheme.typography.labelSmall.copy(fontSize = 7.5.sp),
                    color = accent.copy(alpha = 0.78f),
                    maxLines = 1
                )
            }
            Spacer(modifier = Modifier.height(2.dp))
            Text(
                text = value,
                style = MaterialTheme.typography.labelMedium.copy(
                    fontFamily = FontFamily.Monospace,
                    fontWeight = FontWeight.Bold,
                    fontSize = 13.sp
                ),
                color = if (value == "--") StarkTextDim else StarkText,
                maxLines = 1
            )
            Spacer(modifier = Modifier.height(3.dp))
            Box(
                modifier = Modifier
                    .fillMaxWidth()
                    .height(2.5.dp)
                    .background(Color(0xFF14273E))
            ) {
                if (fraction > 0f && value != "--") {
                    Box(
                        modifier = Modifier
                            .fillMaxWidth(fraction)
                            .fillMaxHeight()
                            .background(accent)
                    )
                }
            }
        }
    }
}

@Composable
fun TailscaleStatusBadge(status: TailscaleStatus) {
    val dotColor = if (status.isConnected) StarkEmerald else StarkAmber
    val textColor = if (status.isConnected) StarkEmerald else StarkTextDim
    val label = if (status.isConnected) {
        status.ipAddress?.let { "TAILSCALE: ON • $it" } ?: "TAILSCALE: ON"
    } else {
        "TAILSCALE: OFF"
    }
    Row(
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(5.dp)
    ) {
        Box(
            modifier = Modifier
                .size(6.dp)
                .clip(CircleShape)
                .background(dotColor)
        )
        Text(
            text = label,
            style = MaterialTheme.typography.labelSmall.copy(
                fontFamily = FontFamily.Monospace,
                fontWeight = FontWeight.Bold,
                fontSize = 9.sp,
                letterSpacing = 0.7.sp
            ),
            color = textColor,
            maxLines = 1
        )
    }
}

@Composable
fun PcStatusCard(
    pcStatus: PcStatus,
    quotaStatus: QuotaStatus = QuotaStatus(),
    onLockPc: () -> Unit,
    onOpenQuota: () -> Unit = {},
    modifier: Modifier = Modifier
) {
    val isOnline = pcStatus.power == PcPowerState.ONLINE
    val powerLabel = if (isOnline) "ONLINE" else "SLEEPING"
    val lockLabel = when {
        !isOnline -> "STANDBY"
        pcStatus.lockState == PcLockState.LOCKED -> "LOCKED"
        pcStatus.lockState == PcLockState.UNLOCKED -> "UNLOCKED"
        else -> "STANDBY"
    }

    val powerColor = if (isOnline) StarkEmerald else StarkAmber
    val lockColor = when {
        !isOnline -> StarkTextDim
        pcStatus.lockState == PcLockState.LOCKED -> StarkGoldBright
        pcStatus.lockState == PcLockState.UNLOCKED -> StarkCyan
        else -> StarkTextDim
    }
    val canLock = isOnline && pcStatus.lockState == PcLockState.UNLOCKED

    val isQuotaExceeded = quotaStatus.usagePercent >= 100
    val isQuotaWarn = !isQuotaExceeded && (quotaStatus.warningTriggered || quotaStatus.usagePercent >= 75)
    val quotaColor = when {
        isQuotaExceeded -> StarkRed
        isQuotaWarn -> StarkGoldBright
        else -> StarkCyan
    }
    val quotaBorder = when {
        isQuotaExceeded -> StarkRed
        isQuotaWarn -> StarkGoldBright
        else -> StarkCyan.copy(alpha = 0.72f)
    }
    val quotaFill = when {
        isQuotaExceeded -> Color(0xFF311018).copy(alpha = 0.94f)
        isQuotaWarn -> Color(0xFF281D08).copy(alpha = 0.92f)
        else -> Color(0xFF071A2B).copy(alpha = 0.90f)
    }
    val quotaText = when {
        isQuotaExceeded -> "QUOTA · ${quotaStatus.usagePercent}%"
        isQuotaWarn -> "WARN · ${quotaStatus.usagePercent}%"
        else -> "QUOTA · ${quotaStatus.usagePercent}%"
    }

    Row(
        modifier = modifier
            .fillMaxWidth()
            .padding(horizontal = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
        horizontalArrangement = Arrangement.spacedBy(6.dp)
    ) {
        HudChamferCard(
            cutSize = 6.dp,
            borderColor = (if (isOnline) StarkCyan else StarkCyanDim).copy(alpha = 0.35f),
            accentColor = powerColor,
            fillColor = Color(0xFF071322).copy(alpha = 0.88f),
            contentPadding = 7.dp
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(6.dp),
                modifier = Modifier.padding(horizontal = 2.dp)
            ) {
                Box(
                    modifier = Modifier
                        .size(6.dp)
                        .clip(CircleShape)
                        .background(powerColor)
                )
                Column(verticalArrangement = Arrangement.spacedBy(1.dp)) {
                    Text(
                        text = "PC NODE",
                        style = MaterialTheme.typography.labelSmall.copy(
                            fontSize = 7.sp,
                            letterSpacing = 0.7.sp
                        ),
                        color = StarkTextDim
                    )
                    Row(
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.spacedBy(3.dp)
                    ) {
                        Text(
                            text = powerLabel,
                            style = MaterialTheme.typography.labelMedium.copy(
                                fontFamily = FontFamily.Monospace,
                                fontWeight = FontWeight.Bold,
                                fontSize = 9.5.sp
                            ),
                            color = powerColor,
                            maxLines = 1
                        )
                        Text(
                            text = "//",
                            style = MaterialTheme.typography.labelSmall.copy(fontSize = 8.5.sp),
                            color = StarkTextDim.copy(alpha = 0.6f)
                        )
                        Text(
                            text = lockLabel,
                            style = MaterialTheme.typography.labelMedium.copy(
                                fontFamily = FontFamily.Monospace,
                                fontWeight = FontWeight.Bold,
                                fontSize = 9.5.sp
                            ),
                            color = lockColor,
                            maxLines = 1
                        )
                    }
                }
            }
        }

        // Center Clickable API Quota HUD Pill
        Surface(
            onClick = onOpenQuota,
            shape = rememberChamferedShape(6.dp),
            color = quotaFill,
            border = BorderStroke(width = 1.dp, color = quotaBorder),
            shadowElevation = if (isQuotaExceeded) 6.dp else 0.dp,
            modifier = Modifier
                .weight(1f)
                .then(
                    if (isQuotaExceeded) {
                        Modifier.drawBehind {
                            drawRoundRect(
                                color = StarkRed.copy(alpha = 0.25f),
                                cornerRadius = androidx.compose.ui.geometry.CornerRadius(6.dp.toPx())
                            )
                        }
                    } else {
                        Modifier
                    }
                )
        ) {
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 8.dp, vertical = 9.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.Center
            ) {
                Icon(
                    imageVector = when {
                        isQuotaExceeded -> Icons.Default.Warning
                        isQuotaWarn -> Icons.Default.Warning
                        else -> Icons.Default.Speed
                    },
                    contentDescription = "Open API Quota Monitor",
                    tint = quotaColor,
                    modifier = Modifier.size(13.dp)
                )
                Spacer(modifier = Modifier.width(4.dp))
                Text(
                    text = quotaText,
                    style = MaterialTheme.typography.labelSmall.copy(
                        fontFamily = FontFamily.Monospace,
                        fontWeight = FontWeight.Bold,
                        fontSize = 9.5.sp,
                        letterSpacing = 0.5.sp
                    ),
                    color = quotaColor,
                    maxLines = 1
                )
            }
        }

        Surface(
            onClick = onLockPc,
            enabled = canLock,
            shape = rememberChamferedShape(6.dp),
            color = if (canLock) Color(0xFF072D40) else Color(0xFF071322).copy(alpha = 0.88f),
            border = BorderStroke(
                width = 1.dp,
                color = if (canLock) StarkCyan else StarkCyanDim.copy(alpha = 0.28f)
            ),
            modifier = Modifier.alpha(if (canLock) 1f else 0.55f)
        ) {
            Row(
                modifier = Modifier.padding(horizontal = 10.dp, vertical = 9.dp),
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(5.dp)
            ) {
                Icon(
                    imageVector = Icons.Default.Lock,
                    contentDescription = "Lock PC",
                    tint = if (canLock) StarkCyan else StarkTextDim.copy(alpha = 0.6f),
                    modifier = Modifier.size(13.dp)
                )
                Text(
                    text = "LOCK PC",
                    style = MaterialTheme.typography.labelSmall.copy(
                        fontFamily = FontFamily.Monospace,
                        fontWeight = FontWeight.Bold,
                        fontSize = 9.5.sp,
                        letterSpacing = 0.6.sp
                    ),
                    color = if (canLock) StarkCyan else StarkTextDim.copy(alpha = 0.6f),
                    maxLines = 1
                )
            }
        }
    }
}
