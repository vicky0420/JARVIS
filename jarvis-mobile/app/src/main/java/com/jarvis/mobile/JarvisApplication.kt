package com.jarvis.mobile

import android.app.Application
import android.content.Intent
import androidx.core.content.ContextCompat
import com.jarvis.mobile.actions.PhoneActionHandler
import com.jarvis.mobile.auth.PairingManager
import com.jarvis.mobile.auth.SecureStorage
import com.jarvis.mobile.model.ConnectionState
import com.jarvis.mobile.network.JarvisApi
import com.jarvis.mobile.network.JarvisWebSocket
import com.jarvis.mobile.network.PhoneAudioStreamer
import com.jarvis.mobile.network.PhoneVoiceSpeaker
import com.jarvis.mobile.network.TailscaleMonitor
import com.jarvis.mobile.service.JarvisLinkService

class JarvisApplication : Application() {

    lateinit var secureStorage: SecureStorage
        private set
    lateinit var api: JarvisApi
        private set
    lateinit var pairingManager: PairingManager
        private set
    lateinit var voiceSpeaker: PhoneVoiceSpeaker
        private set
    lateinit var audioStreamer: PhoneAudioStreamer
        private set
    lateinit var actionHandler: PhoneActionHandler
        private set
    lateinit var webSocket: JarvisWebSocket
        private set
    lateinit var tailscaleMonitor: TailscaleMonitor
        private set

    override fun onCreate() {
        super.onCreate()
        secureStorage = SecureStorage(applicationContext)
        tailscaleMonitor = TailscaleMonitor(applicationContext)
        api = JarvisApi(secureStorage, applicationContext)
        pairingManager = PairingManager(secureStorage, api)
        voiceSpeaker = PhoneVoiceSpeaker(initialEnabled = secureStorage.voiceReplyEnabled)
        audioStreamer = PhoneAudioStreamer(
            context = applicationContext,
            secureStorage = secureStorage,
            voiceSpeaker = voiceSpeaker,
            onRefreshSession = { pairingManager.refreshSession() }
        )
        actionHandler = PhoneActionHandler(
            context = applicationContext,
            secureStorage = secureStorage,
            api = api,
            onRefreshSession = { pairingManager.refreshSession().isSuccess }
        )
        webSocket = JarvisWebSocket(
            secureStorage = secureStorage,
            context = applicationContext,
            onRefreshSession = { pairingManager.refreshSession() },
            onPhoneRequest = { reqObj -> actionHandler.handleRequest(reqObj) }
        )
        actionHandler.onPhoneEvent = { eventObj ->
            webSocket.sendRawJson(eventObj.toString())
        }
    }

    fun ensureBackgroundServiceFromForeground() {
        if (secureStorage.backgroundLinkEnabled) {
            syncBackgroundService(true)
        }
    }

    fun ensureConnectedIfPaired() {
        if (!pairingManager.isPaired()) return
        val state = webSocket.connectionState.value
        if (state is ConnectionState.Disconnected || state is ConnectionState.Error) {
            webSocket.connect(forceRefresh = true)
        }
    }

    fun setBackgroundLinkEnabled(enabled: Boolean) {
        secureStorage.backgroundLinkEnabled = enabled
        syncBackgroundService(enabled)
    }

    private fun syncBackgroundService(enabled: Boolean) {
        try {
            if (enabled) {
                val intent = Intent(this, JarvisLinkService::class.java).apply {
                    action = JarvisLinkService.ACTION_START
                }
                ContextCompat.startForegroundService(this, intent)
            } else {
                val intent = Intent(this, JarvisLinkService::class.java)
                stopService(intent)
            }
        } catch (_: Exception) {
        }
    }
}
