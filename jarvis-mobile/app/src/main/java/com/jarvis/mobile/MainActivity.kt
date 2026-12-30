package com.jarvis.mobile

import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Surface
import androidx.compose.runtime.Composable
import androidx.compose.runtime.remember
import androidx.compose.ui.Modifier
import androidx.navigation.compose.NavHost
import androidx.navigation.compose.composable
import androidx.navigation.compose.rememberNavController
import com.jarvis.mobile.actions.PhoneActionHandler
import com.jarvis.mobile.auth.PairingManager
import com.jarvis.mobile.auth.SecureStorage
import com.jarvis.mobile.network.JarvisApi
import com.jarvis.mobile.network.JarvisWebSocket
import com.jarvis.mobile.network.PhoneAudioStreamer
import com.jarvis.mobile.network.PhoneVoiceSpeaker
import com.jarvis.mobile.network.TailscaleMonitor
import com.jarvis.mobile.ui.chat.ChatScreen
import com.jarvis.mobile.ui.chat.ChatViewModel
import com.jarvis.mobile.ui.pairing.PairingScreen
import com.jarvis.mobile.ui.pairing.TailscaleSetupScreen
import com.jarvis.mobile.ui.quota.QuotaScreen
import com.jarvis.mobile.ui.remote.PcRemoteScreen
import com.jarvis.mobile.service.ScreenMirrorService
import android.app.Activity
import android.content.Context
import android.content.Intent
import android.media.projection.MediaProjectionManager
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.platform.LocalContext
import androidx.core.content.ContextCompat
import com.jarvis.mobile.ui.settings.SettingsScreen
import com.jarvis.mobile.ui.theme.JARVISMobileTheme

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)

        val app = application as JarvisApplication

        setContent {
            JARVISMobileTheme {
                Surface(
                    modifier = Modifier.fillMaxSize(),
                    color = MaterialTheme.colorScheme.background
                ) {
                    JarvisNavApp(
                        secureStorage = app.secureStorage,
                        api = app.api,
                        webSocket = app.webSocket,
                        pairingManager = app.pairingManager,
                        audioStreamer = app.audioStreamer,
                        voiceSpeaker = app.voiceSpeaker,
                        actionHandler = app.actionHandler,
                        tailscaleMonitor = app.tailscaleMonitor,
                        onSetBackgroundLink = { enabled -> app.setBackgroundLinkEnabled(enabled) }
                    )
                }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        val app = application as JarvisApplication
        app.tailscaleMonitor.refresh()
        app.ensureBackgroundServiceFromForeground()
        app.ensureConnectedIfPaired()
    }
}

@Composable
fun JarvisNavApp(
    secureStorage: SecureStorage,
    api: JarvisApi,
    webSocket: JarvisWebSocket,
    pairingManager: PairingManager,
    audioStreamer: PhoneAudioStreamer,
    voiceSpeaker: PhoneVoiceSpeaker,
    actionHandler: PhoneActionHandler,
    tailscaleMonitor: TailscaleMonitor,
    onSetBackgroundLink: (Boolean) -> Unit
) {
    val navController = rememberNavController()
    val chatViewModel = remember {
        ChatViewModel(
            webSocket = webSocket,
            api = api,
            pairingManager = pairingManager,
            secureStorage = secureStorage,
            audioStreamer = audioStreamer,
            voiceSpeaker = voiceSpeaker,
            actionHandler = actionHandler,
            tailscaleMonitor = tailscaleMonitor
        )
    }

    val context = LocalContext.current
    val mediaProjectionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.StartActivityForResult()
    ) { result ->
        if (result.resultCode == Activity.RESULT_OK && result.data != null) {
            val svcIntent = Intent(context, ScreenMirrorService::class.java).apply {
                action = ScreenMirrorService.ACTION_START
                putExtra(ScreenMirrorService.EXTRA_RESULT_CODE, result.resultCode)
                putExtra(ScreenMirrorService.EXTRA_RESULT_DATA, result.data)
            }
            ContextCompat.startForegroundService(context, svcIntent)
        }
    }

    LaunchedEffect(webSocket) {
        webSocket.mobileStreamCmd.collect { cmd ->
            if (cmd == "start_mobile_stream") {
                val mpm = context.getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
                mediaProjectionLauncher.launch(mpm.createScreenCaptureIntent())
            } else if (cmd == "stop_mobile_stream") {
                val stopIntent = Intent(context, ScreenMirrorService::class.java).apply {
                    action = ScreenMirrorService.ACTION_STOP
                }
                context.startService(stopIntent)
            }
        }
    }

    val pcViewerRequested by webSocket.pcViewerRequested.collectAsState()
    LaunchedEffect(pcViewerRequested) {
        if (pcViewerRequested && navController.currentDestination?.route != "pc_remote") {
            navController.navigate("pc_remote") { launchSingleTop = true }
        } else if (!pcViewerRequested && navController.currentDestination?.route == "pc_remote") {
            navController.popBackStack()
        }
    }

    val startDestination = remember {
        if (secureStorage.isSetupComplete && pairingManager.isPaired()) "chat" else "pairing"
    }

    NavHost(navController = navController, startDestination = startDestination) {
        composable("pc_remote") {
            PcRemoteScreen(
                webSocket = webSocket,
                onDisconnect = { navController.popBackStack() }
            )
        }
        composable("chat") {
            ChatScreen(
                viewModel = chatViewModel,
                onNavigateToSettings = { navController.navigate("settings") },
                onNavigateToPairing = { navController.navigate("pairing") },
                onNavigateToQuota = { navController.navigate("quota") }
            )
        }
        composable("quota") {
            QuotaScreen(
                viewModel = chatViewModel,
                onNavigateBack = { navController.popBackStack() }
            )
        }
        composable("settings") {
            SettingsScreen(
                secureStorage = secureStorage,
                onNavigateBack = { navController.popBackStack() },
                onServerUrlChanged = {
                    chatViewModel.reconnect()
                },
                onBackgroundLinkChanged = onSetBackgroundLink
            )
        }
        composable("pairing") {
            PairingScreen(
                pairingManager = pairingManager,
                secureStorage = secureStorage,
                onNavigateBack = {
                    if (!secureStorage.isSetupComplete) {
                        if (pairingManager.isPaired()) {
                            navController.navigate("tailscale_setup") { launchSingleTop = true }
                        }
                    } else {
                        navController.popBackStack()
                        chatViewModel.connect()
                    }
                }
            )
        }
        composable("tailscale_setup") {
            TailscaleSetupScreen(
                secureStorage = secureStorage,
                onNavigateBack = { navController.popBackStack() },
                onContinueToDashboard = {
                    navController.navigate("chat") {
                        popUpTo("pairing") { inclusive = true }
                    }
                    chatViewModel.connect()
                }
            )
        }
    }
}
