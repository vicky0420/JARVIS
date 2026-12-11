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
import com.jarvis.mobile.ui.chat.ChatScreen
import com.jarvis.mobile.ui.chat.ChatViewModel
import com.jarvis.mobile.ui.pairing.PairingScreen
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
                        onSetBackgroundLink = { enabled -> app.setBackgroundLinkEnabled(enabled) }
                    )
                }
            }
        }
    }

    override fun onResume() {
        super.onResume()
        val app = application as JarvisApplication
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
            actionHandler = actionHandler
        )
    }

    NavHost(navController = navController, startDestination = "chat") {
        composable("chat") {
            ChatScreen(
                viewModel = chatViewModel,
                onNavigateToSettings = { navController.navigate("settings") },
                onNavigateToPairing = { navController.navigate("pairing") }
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
                    navController.popBackStack()
                    chatViewModel.connect()
                }
            )
        }
    }
}
