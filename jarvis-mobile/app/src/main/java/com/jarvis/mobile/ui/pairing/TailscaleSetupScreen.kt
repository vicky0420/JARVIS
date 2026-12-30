package com.jarvis.mobile.ui.pairing

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.*
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.CheckCircle
import androidx.compose.material.icons.filled.Wifi
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.jarvis.mobile.auth.SecureStorage
import com.jarvis.mobile.ui.theme.*
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import java.security.SecureRandom
import java.security.cert.X509Certificate
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManager
import javax.net.ssl.X509TrustManager

/**
 * Step 2 of First-Run Onboarding:
 * User confirms/enters their PC's Tailscale IP or server URL and tests reachability
 * before entering the main J.A.R.V.I.S Mobile dashboard.
 */
@Composable
fun TailscaleSetupScreen(
    secureStorage: SecureStorage,
    onNavigateBack: () -> Unit,
    onContinueToDashboard: () -> Unit
) {
    var ipInput by remember { mutableStateOf(secureStorage.serverUrl) }
    var testing by remember { mutableStateOf(false) }
    var testOk by remember { mutableStateOf(false) }
    var statusMsg by remember { mutableStateOf<String?>(null) }
    val scope = rememberCoroutineScope()

    fun normalizeUrl(raw: String): String {
        val trimmed = raw.trim().trimEnd('/')
        if (trimmed.isBlank()) return ""
        return when {
            trimmed.startsWith("http://") || trimmed.startsWith("https://") -> trimmed
            trimmed.contains(":") -> "https://$trimmed"
            else -> "https://$trimmed:8000"
        }
    }

    suspend fun probeServer(baseUrl: String): Pair<Boolean, String> = withContext(Dispatchers.IO) {
        try {
            val trustAll = arrayOf<TrustManager>(object : X509TrustManager {
                override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {}
                override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {}
                override fun getAcceptedIssuers(): Array<X509Certificate> = arrayOf()
            })
            val ssl = SSLContext.getInstance("SSL").apply { init(null, trustAll, SecureRandom()) }
            val client = OkHttpClient.Builder()
                .sslSocketFactory(ssl.socketFactory, trustAll[0] as X509TrustManager)
                .hostnameVerifier { _, _ -> true }
                .connectTimeout(5, TimeUnit.SECONDS)
                .readTimeout(5, TimeUnit.SECONDS)
                .build()
            val req = Request.Builder().url("$baseUrl/api/system-status").get().build()
            client.newCall(req).execute().use { resp ->
                // 200 or 401 both prove the PC J.A.R.V.I.S server is live and reachable
                if (resp.code == 200 || resp.code == 401) {
                    true to "PC reached cleanly (HTTP ${resp.code}). Ready to continue!"
                } else {
                    false to "Server responded with HTTP ${resp.code}."
                }
            }
        } catch (e: Exception) {
            false to (e.localizedMessage ?: "Could not reach PC. Make sure Tailscale is ON on both devices.")
        }
    }

    // Auto-test immediately when pre-filled by QR code scan
    LaunchedEffect(Unit) {
        val pre = normalizeUrl(ipInput)
        if (pre.isNotBlank()) {
            testing = true
            val (ok, msg) = probeServer(pre)
            testing = false
            testOk = ok
            statusMsg = msg
            if (ok) secureStorage.serverUrl = pre
        }
    }

    StarkHudBackground {
        Column(
            modifier = Modifier
                .fillMaxSize()
                .statusBarsPadding()
                .navigationBarsPadding()
        ) {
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
                        text = "TAILSCALE LINK",
                        style = MaterialTheme.typography.titleMedium.copy(
                            fontFamily = FontFamily.Monospace,
                            fontWeight = FontWeight.Bold,
                            letterSpacing = 2.sp
                        ),
                        color = StarkCyan
                    )
                    Text(
                        text = "STEP 2 OF 3 // CONNECT TO PC",
                        style = MaterialTheme.typography.labelSmall.copy(fontSize = 9.sp),
                        color = StarkGoldBright.copy(alpha = 0.85f)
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
                            text = "ENTER PC TAILSCALE IP",
                            style = MaterialTheme.typography.labelMedium.copy(
                                fontFamily = FontFamily.Monospace,
                                fontWeight = FontWeight.Bold,
                                letterSpacing = 1.4.sp
                            ),
                            color = StarkCyan
                        )
                        Text(
                            text = "Turn ON Tailscale on both your PC and phone, then enter your PC's Tailscale IP (or LAN IP) and test the connection.",
                            style = MaterialTheme.typography.bodyMedium,
                            color = StarkTextDim
                        )
                        OutlinedTextField(
                            value = ipInput,
                            onValueChange = {
                                ipInput = it
                                testOk = false
                                statusMsg = null
                            },
                            label = { Text("PC Tailscale IP or URL") },
                            placeholder = { Text("e.g. 100.x.x.x") },
                            leadingIcon = {
                                Icon(Icons.Default.Wifi, contentDescription = null, tint = StarkCyan)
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

                statusMsg?.let { msg ->
                    HudChamferCard(
                        modifier = Modifier.fillMaxWidth(),
                        cutSize = 8.dp,
                        borderColor = if (testOk) StarkEmerald else StarkRed,
                        accentColor = if (testOk) StarkEmerald else StarkRed,
                        contentPadding = 12.dp
                    ) {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            if (testOk) {
                                Icon(
                                    Icons.Default.CheckCircle,
                                    contentDescription = null,
                                    tint = StarkEmerald,
                                    modifier = Modifier.size(18.dp)
                                )
                                Spacer(modifier = Modifier.width(8.dp))
                            }
                            Text(
                                text = msg,
                                color = if (testOk) StarkEmerald else StarkRed,
                                style = MaterialTheme.typography.bodySmall
                            )
                        }
                    }
                }

                OutlinedButton(
                    onClick = {
                        val url = normalizeUrl(ipInput)
                        if (url.isBlank()) {
                            testOk = false
                            statusMsg = "Please enter your PC's Tailscale IP address."
                            return@OutlinedButton
                        }
                        testing = true
                        statusMsg = null
                        scope.launch {
                            val (ok, msg) = probeServer(url)
                            testing = false
                            testOk = ok
                            statusMsg = msg
                            if (ok) {
                                secureStorage.serverUrl = url
                            }
                        }
                    },
                    enabled = !testing && ipInput.isNotBlank(),
                    shape = rememberChamferedShape(8.dp),
                    border = BorderStroke(1.dp, StarkCyan.copy(alpha = 0.85f)),
                    colors = ButtonDefaults.outlinedButtonColors(contentColor = StarkCyan),
                    modifier = Modifier.fillMaxWidth().height(48.dp)
                ) {
                    if (testing) {
                        CircularProgressIndicator(
                            color = StarkCyan,
                            strokeWidth = 2.dp,
                            modifier = Modifier.size(18.dp)
                        )
                        Spacer(modifier = Modifier.width(8.dp))
                    }
                    Text(
                        if (testing) "TESTING..." else "TEST CONNECTION",
                        style = MaterialTheme.typography.labelMedium.copy(
                            fontFamily = FontFamily.Monospace,
                            fontWeight = FontWeight.Bold,
                            letterSpacing = 1.2.sp
                        )
                    )
                }

                Button(
                    onClick = {
                        val url = normalizeUrl(ipInput)
                        if (url.isNotBlank()) secureStorage.serverUrl = url
                        secureStorage.isSetupComplete = true
                        onContinueToDashboard()
                    },
                    enabled = testOk,
                    shape = rememberChamferedShape(8.dp),
                    colors = ButtonDefaults.buttonColors(
                        containerColor = StarkCyan,
                        contentColor = StarkDarkBg
                    ),
                    modifier = Modifier.fillMaxWidth().height(48.dp)
                ) {
                    Text(
                        "CONTINUE TO DASHBOARD",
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
