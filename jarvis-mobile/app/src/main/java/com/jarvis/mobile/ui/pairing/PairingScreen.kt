package com.jarvis.mobile.ui.pairing

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.QrCodeScanner
import androidx.compose.material.icons.filled.VpnKey
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.google.mlkit.vision.barcode.common.Barcode
import com.google.mlkit.vision.codescanner.GmsBarcodeScannerOptions
import com.google.mlkit.vision.codescanner.GmsBarcodeScanning
import com.jarvis.mobile.auth.PairingManager
import com.jarvis.mobile.auth.PairingState
import com.jarvis.mobile.auth.SecureStorage
import com.jarvis.mobile.ui.theme.*
import kotlinx.coroutines.launch

@Composable
fun PairingScreen(
    pairingManager: PairingManager,
    secureStorage: SecureStorage,
    onNavigateBack: () -> Unit
) {
    val pairingState by pairingManager.pairingState.collectAsState()
    var pairingCodeInput by remember { mutableStateOf(secureStorage.pairingCode ?: "") }
    var qrError by remember { mutableStateOf<String?>(null) }
    val context = LocalContext.current
    val scope = rememberCoroutineScope()

    fun launchQrScanner() {
        qrError = null
        val options = GmsBarcodeScannerOptions.Builder()
            .setBarcodeFormats(Barcode.FORMAT_QR_CODE)
            .enableAutoZoom()
            .build()
        val scanner = GmsBarcodeScanning.getClient(context, options)
        scanner.startScan()
            .addOnSuccessListener { barcode ->
                val raw = barcode.rawValue ?: ""
                val extractedKey = pairingManager.applyQrPairingPayload(raw)
                if (!extractedKey.isNullOrBlank()) {
                    pairingCodeInput = extractedKey
                    scope.launch {
                        val result = pairingManager.pairWithServer(extractedKey)
                        if (result.isSuccess) onNavigateBack()
                    }
                } else {
                    qrError = "QR code did not contain a valid J.A.R.V.I.S pairing key."
                }
            }
            .addOnFailureListener { e ->
                qrError = e.localizedMessage ?: "QR scanner unavailable on this device."
            }
    }

    StarkHudBackground {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .statusBarsPadding()
                .navigationBarsPadding()
        ) {
            // Top HUD Header
            Row(
                modifier = Modifier
                    .fillMaxWidth()
                    .padding(horizontal = 14.dp, vertical = 12.dp),
                verticalAlignment = Alignment.CenterVertically
            ) {
                HudCircleIconButton(onClick = onNavigateBack) {
                    Icon(
                        Icons.AutoMirrored.Filled.ArrowBack,
                        contentDescription = "Back",
                        tint = StarkCyan,
                        modifier = Modifier.size(18.dp)
                    )
                }
                Spacer(modifier = Modifier.width(12.dp))
                Column {
                    Text(
                        text = "DEVICE PAIRING",
                        style = MaterialTheme.typography.titleMedium.copy(
                            fontFamily = FontFamily.Monospace,
                            fontWeight = FontWeight.Bold,
                            letterSpacing = 2.sp
                        ),
                        color = StarkCyan
                    )
                    Text(
                        text = "AUTH // SECURE HANDSHAKE",
                        style = MaterialTheme.typography.labelSmall.copy(fontSize = 9.sp),
                        color = StarkGoldBright.copy(alpha = 0.8f)
                    )
                }
            }
            HorizontalDivider(color = StarkCyan.copy(alpha = 0.28f))

            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(20.dp),
                verticalArrangement = Arrangement.spacedBy(16.dp)
            ) {
                HudChamferCard(
                    modifier = Modifier.fillMaxWidth(),
                    cutSize = 11.dp,
                    borderColor = StarkCyan.copy(alpha = 0.55f),
                    accentColor = StarkGoldBright,
                    contentPadding = 16.dp
                ) {
                    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
                        Text(
                            text = "PAIR WITH WINDOWS JARVIS",
                            style = MaterialTheme.typography.labelMedium.copy(
                                fontFamily = FontFamily.Monospace,
                                fontWeight = FontWeight.Bold,
                                letterSpacing = 1.4.sp
                            ),
                            color = StarkCyan
                        )

                        Text(
                            text = "Enter the pairing key or session key provided by your Windows JARVIS dashboard.",
                            style = MaterialTheme.typography.bodyMedium,
                            color = StarkTextDim
                        )

                        OutlinedTextField(
                            value = pairingCodeInput,
                            onValueChange = { pairingCodeInput = it },
                            label = { Text("Pairing / Session Key") },
                            placeholder = { Text("e.g. JARVIS-KEY-XXXXX") },
                            leadingIcon = {
                                Icon(
                                    Icons.Default.VpnKey,
                                    contentDescription = null,
                                    tint = StarkGoldBright
                                )
                            },
                            singleLine = true,
                            shape = rememberChamferedShape(8.dp),
                            colors = OutlinedTextFieldDefaults.colors(
                                focusedBorderColor = StarkCyan,
                                unfocusedBorderColor = StarkCyanDim.copy(alpha = 0.5f),
                                focusedLabelColor = StarkCyan,
                                cursorColor = StarkCyan,
                                focusedTextColor = StarkText,
                                unfocusedTextColor = StarkText
                            ),
                            modifier = Modifier.fillMaxWidth()
                        )
                    }
                }

                when (val state = pairingState) {
                    is PairingState.Paired -> {
                        HudChamferCard(
                            modifier = Modifier.fillMaxWidth(),
                            cutSize = 10.dp,
                            borderColor = StarkEmerald.copy(alpha = 0.8f),
                            accentColor = StarkEmerald,
                            contentPadding = 16.dp
                        ) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Icon(
                                    Icons.Default.CheckCircle,
                                    contentDescription = null,
                                    tint = StarkEmerald
                                )
                                Spacer(modifier = Modifier.width(12.dp))
                                Column {
                                    Text(
                                        text = "DEVICE PAIRED",
                                        style = MaterialTheme.typography.labelMedium.copy(
                                            fontFamily = FontFamily.Monospace,
                                            fontWeight = FontWeight.Bold
                                        ),
                                        color = StarkEmerald
                                    )
                                    Text(
                                        text = "Paired as: ${state.deviceId}",
                                        style = MaterialTheme.typography.bodySmall,
                                        color = StarkText
                                    )
                                }
                            }
                        }

                        OutlinedButton(
                            onClick = { pairingManager.unpair() },
                            shape = rememberChamferedShape(8.dp),
                            border = BorderStroke(1.dp, StarkRed.copy(alpha = 0.8f)),
                            colors = ButtonDefaults.outlinedButtonColors(contentColor = StarkRed),
                            modifier = Modifier.fillMaxWidth()
                        ) {
                            Text(
                                "UNPAIR DEVICE",
                                style = MaterialTheme.typography.labelMedium.copy(
                                    fontFamily = FontFamily.Monospace,
                                    fontWeight = FontWeight.Bold
                                )
                            )
                        }
                    }

                    is PairingState.InProgress -> {
                        Box(
                            modifier = Modifier.fillMaxWidth(),
                            contentAlignment = Alignment.Center
                        ) {
                            CircularProgressIndicator(color = StarkCyan)
                        }
                    }

                    is PairingState.Error -> {
                        HudChamferCard(
                            modifier = Modifier.fillMaxWidth(),
                            cutSize = 8.dp,
                            borderColor = StarkRed,
                            accentColor = StarkRed,
                            contentPadding = 12.dp
                        ) {
                            Text(
                                text = state.message,
                                color = StarkRed,
                                style = MaterialTheme.typography.bodySmall
                            )
                        }
                    }

                    PairingState.Unpaired -> {}
                }

                OutlinedButton(
                    onClick = { launchQrScanner() },
                    enabled = pairingState !is PairingState.InProgress,
                    shape = rememberChamferedShape(8.dp),
                    border = BorderStroke(1.dp, StarkCyan.copy(alpha = 0.85f)),
                    colors = ButtonDefaults.outlinedButtonColors(contentColor = StarkCyan),
                    modifier = Modifier.fillMaxWidth().height(48.dp)
                ) {
                    Icon(
                        Icons.Default.QrCodeScanner,
                        contentDescription = null,
                        tint = StarkCyan,
                        modifier = Modifier.size(18.dp)
                    )
                    Spacer(modifier = Modifier.width(8.dp))
                    Text(
                        "SCAN PAIRING QR CODE",
                        style = MaterialTheme.typography.labelMedium.copy(
                            fontFamily = FontFamily.Monospace,
                            fontWeight = FontWeight.Bold,
                            letterSpacing = 1.2.sp
                        )
                    )
                }

                qrError?.let { msg ->
                    Text(
                        text = msg,
                        color = StarkRed,
                        style = MaterialTheme.typography.bodySmall
                    )
                }

                Button(
                    onClick = {
                        scope.launch {
                            val result = pairingManager.pairWithServer(pairingCodeInput)
                            if (result.isSuccess) onNavigateBack()
                        }
                    },
                    enabled = pairingCodeInput.isNotBlank() && pairingState !is PairingState.InProgress,
                    shape = rememberChamferedShape(8.dp),
                    colors = ButtonDefaults.buttonColors(
                        containerColor = StarkCyan,
                        contentColor = StarkDarkBg
                    ),
                    modifier = Modifier.fillMaxWidth().height(48.dp)
                ) {
                    Text(
                        "VERIFY & PAIR DEVICE",
                        style = MaterialTheme.typography.labelMedium.copy(
                            fontFamily = FontFamily.Monospace,
                            fontWeight = FontWeight.Bold,
                            letterSpacing = 1.2.sp
                        )
                    )
                }
            }
        }
    }
}
