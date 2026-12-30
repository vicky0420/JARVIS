package com.jarvis.mobile.ui.remote

import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Close
import androidx.compose.material.icons.filled.Keyboard
import androidx.compose.material.icons.filled.Security
import androidx.compose.material.icons.filled.Window
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.jarvis.mobile.network.JarvisWebSocket
import com.jarvis.mobile.ui.theme.StarkCyan
import com.jarvis.mobile.ui.theme.StarkRed

@Composable
fun PcRemoteScreen(
    webSocket: JarvisWebSocket,
    onDisconnect: () -> Unit
) {
    val frameBytes by webSocket.pcScreenFrame.collectAsState()
    var canvasSize by remember { mutableStateOf(IntSize(1, 1)) }
    var showTextDialog by remember { mutableStateOf(false) }
    var textInput by remember { mutableStateOf("") }
    var dragStartX by remember { mutableFloatStateOf(0f) }
    var dragStartY by remember { mutableFloatStateOf(0f) }
    var dragEndX by remember { mutableFloatStateOf(0f) }
    var dragEndY by remember { mutableFloatStateOf(0f) }

    val bitmap = remember(frameBytes) {
        val bytes = frameBytes ?: return@remember null
        try {
            BitmapFactory.decodeByteArray(bytes, 0, bytes.size)?.asImageBitmap()
        } catch (_: Exception) {
            null
        }
    }

    Box(
        modifier = Modifier
            .fillMaxSize()
            .background(Color(0xFF020617))
    ) {
        if (bitmap != null) {
            Image(
                bitmap = bitmap,
                contentDescription = "PC Remote Screen",
                contentScale = ContentScale.Fit,
                modifier = Modifier
                    .fillMaxSize()
                    .onSizeChanged { canvasSize = it }
                    .pointerInput(canvasSize) {
                        detectTapGestures(
                            onTap = { off ->
                                val nx = (off.x / canvasSize.width.coerceAtLeast(1)).coerceIn(0f, 1f)
                                val ny = (off.y / canvasSize.height.coerceAtLeast(1)).coerceIn(0f, 1f)
                                webSocket.sendPcInput("pc_click", x = nx, y = ny)
                            },
                            onDoubleTap = { off ->
                                val nx = (off.x / canvasSize.width.coerceAtLeast(1)).coerceIn(0f, 1f)
                                val ny = (off.y / canvasSize.height.coerceAtLeast(1)).coerceIn(0f, 1f)
                                webSocket.sendPcInput("pc_double_click", x = nx, y = ny)
                            },
                            onLongPress = { off ->
                                val nx = (off.x / canvasSize.width.coerceAtLeast(1)).coerceIn(0f, 1f)
                                val ny = (off.y / canvasSize.height.coerceAtLeast(1)).coerceIn(0f, 1f)
                                webSocket.sendPcInput("pc_right_click", x = nx, y = ny)
                            }
                        )
                    }
                    .pointerInput(canvasSize) {
                        detectDragGestures(
                            onDragStart = { off ->
                                dragStartX = (off.x / canvasSize.width.coerceAtLeast(1)).coerceIn(0f, 1f)
                                dragStartY = (off.y / canvasSize.height.coerceAtLeast(1)).coerceIn(0f, 1f)
                                dragEndX = dragStartX
                                dragEndY = dragStartY
                            },
                            onDrag = { change, _ ->
                                change.consume()
                                dragEndX = (change.position.x / canvasSize.width.coerceAtLeast(1)).coerceIn(0f, 1f)
                                dragEndY = (change.position.y / canvasSize.height.coerceAtLeast(1)).coerceIn(0f, 1f)
                            },
                            onDragEnd = {
                                webSocket.sendPcInput(
                                    "pc_drag",
                                    x = dragStartX,
                                    y = dragStartY,
                                    x2 = dragEndX,
                                    y2 = dragEndY
                                )
                            }
                        )
                    }
            )
        } else {
            Text(
                text = "Awaiting PC screen stream over Tailscale…",
                color = StarkCyan,
                fontFamily = FontFamily.Monospace,
                fontSize = 13.sp,
                modifier = Modifier.align(Alignment.Center)
            )
        }

        // Quick Floating Toolbar
        Row(
            modifier = Modifier
                .align(Alignment.BottomCenter)
                .navigationBarsPadding()
                .padding(bottom = 14.dp)
                .background(Color(0xE60F172A), RoundedCornerShape(24.dp))
                .border(1.dp, StarkCyan.copy(alpha = 0.65f), RoundedCornerShape(24.dp))
                .padding(horizontal = 10.dp, vertical = 6.dp),
            horizontalArrangement = Arrangement.spacedBy(6.dp),
            verticalAlignment = Alignment.CenterVertically
        ) {
            TextButton(onClick = { showTextDialog = true }) {
                Icon(Icons.Default.Keyboard, contentDescription = "Keyboard", tint = StarkCyan, modifier = Modifier.size(16.dp))
                Spacer(modifier = Modifier.width(4.dp))
                Text("Keys", color = Color.White, fontSize = 11.sp)
            }
            TextButton(onClick = { webSocket.sendPcInput("pc_key", key = "win") }) {
                Icon(Icons.Default.Window, contentDescription = "Win Key", tint = StarkCyan, modifier = Modifier.size(16.dp))
                Spacer(modifier = Modifier.width(4.dp))
                Text("Win", color = Color.White, fontSize = 11.sp)
            }
            TextButton(onClick = { webSocket.sendPcInput("pc_key", key = "ctrl+alt+del") }) {
                Icon(Icons.Default.Security, contentDescription = "Ctrl+Alt+Del", tint = Color(0xFFFBBF24), modifier = Modifier.size(16.dp))
                Spacer(modifier = Modifier.width(4.dp))
                Text("TaskMgr", color = Color.White, fontSize = 11.sp)
            }
            TextButton(
                onClick = {
                    webSocket.requestStopPcStream()
                    onDisconnect()
                }
            ) {
                Icon(Icons.Default.Close, contentDescription = "Disconnect", tint = StarkRed, modifier = Modifier.size(16.dp))
                Spacer(modifier = Modifier.width(4.dp))
                Text("Close", color = StarkRed, fontWeight = FontWeight.Bold, fontSize = 11.sp)
            }
        }
    }

    if (showTextDialog) {
        AlertDialog(
            onDismissRequest = { showTextDialog = false },
            containerColor = Color(0xFF0F172A),
            title = { Text("Type on PC", color = StarkCyan, fontFamily = FontFamily.Monospace) },
            text = {
                OutlinedTextField(
                    value = textInput,
                    onValueChange = { textInput = it },
                    placeholder = { Text("Enter text to send…") },
                    singleLine = true
                )
            },
            confirmButton = {
                TextButton(onClick = {
                    if (textInput.isNotEmpty()) {
                        webSocket.sendPcInput("pc_text", text = textInput)
                        textInput = ""
                    }
                    showTextDialog = false
                }) { Text("Send", color = StarkCyan) }
            },
            dismissButton = {
                TextButton(onClick = { showTextDialog = false }) { Text("Cancel", color = Color.Gray) }
            }
        )
    }
}
