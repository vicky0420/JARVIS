package com.jarvis.mobile.network

import android.Manifest
import android.annotation.SuppressLint
import android.content.Context
import android.content.pm.PackageManager
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.media.audiofx.AcousticEchoCanceler
import android.media.audiofx.NoiseSuppressor
import androidx.core.content.ContextCompat
import com.jarvis.mobile.auth.SecureStorage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import okio.ByteString.Companion.toByteString
import java.net.URLEncoder
import java.util.concurrent.TimeUnit

/**
 * Manages the two-way `/ws/phone-audio` connection with Windows JARVIS:
 *  - Outgoing (Phone -> PC): 16 kHz mono 16-bit PCM mic frames (in Live or Manual Mic mode).
 *  - Incoming (PC -> Phone): 24 kHz mono 16-bit PCM voice audio from Windows JARVIS.
 */
class PhoneAudioStreamer(
    private val context: Context,
    private val secureStorage: SecureStorage,
    private val voiceSpeaker: PhoneVoiceSpeaker,
    private val onRefreshSession: (suspend () -> Result<Unit>)? = null,
    private val scope: CoroutineScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
) {
    companion object {
        private const val SAMPLE_RATE = 16000
        private const val CHANNEL_CONFIG = AudioFormat.CHANNEL_IN_MONO
        private const val AUDIO_FORMAT = AudioFormat.ENCODING_PCM_16BIT
        private const val CHUNK_BYTES = 2048 // 1024 int16 samples = 64 ms at 16 kHz
    }

    private val _isStreaming = MutableStateFlow(false)
    val isStreaming: StateFlow<Boolean> = _isStreaming.asStateFlow()

    private val _errors = MutableSharedFlow<String>(replay = 0, extraBufferCapacity = 16)
    val errors: SharedFlow<String> = _errors.asSharedFlow()

    @Volatile private var mainConnected = false
    @Volatile private var liveListening = secureStorage.liveListeningEnabled
    @Volatile private var manualMicActive = false
    @Volatile private var speakerEnabled = secureStorage.voiceReplyEnabled

    private val socketLock = Any()
    @Volatile private var audioWs: WebSocket? = null
    @Volatile private var socketReady = false
    private var connectJob: Job? = null
    private var micJob: Job? = null

    private fun hasMicPermission(): Boolean {
        return ContextCompat.checkSelfPermission(
            context,
            Manifest.permission.RECORD_AUDIO
        ) == PackageManager.PERMISSION_GRANTED
    }

    private fun derivePhoneAudioUrl(baseUrl: String, token: String): String {
        val trimmed = baseUrl.trim().trimEnd('/')
        val wsBase = when {
            trimmed.startsWith("https://", ignoreCase = true) -> "wss://" + trimmed.substring(8)
            trimmed.startsWith("http://", ignoreCase = true) -> "ws://" + trimmed.substring(7)
            trimmed.startsWith("wss://", ignoreCase = true) || trimmed.startsWith("ws://", ignoreCase = true) -> trimmed
            else -> "wss://$trimmed"
        }
        return "$wsBase/ws/phone-audio?token=${URLEncoder.encode(token, "UTF-8")}"
    }

    fun onMainConnected(connected: Boolean) {
        mainConnected = connected
        if (connected) {
            syncConnectionAndMic()
        } else {
            manualMicActive = false
            stopMicCapture(sendSilence = false)
            closeSocket()
        }
    }

    fun setSpeakerEnabled(enabled: Boolean) {
        speakerEnabled = enabled
        voiceSpeaker.setEnabled(enabled)
        sendAudioOutControl(enabled)
        syncConnectionAndMic()
    }

    fun setLiveListening(enabled: Boolean) {
        if (enabled && !hasMicPermission()) {
            emitError("Microphone permission is required for Live Listening.")
            return
        }
        liveListening = enabled
        if (enabled) {
            manualMicActive = false
        } else {
            stopMicCapture(sendSilence = true)
        }
        syncConnectionAndMic()
    }

    fun toggleManualMic() {
        if (liveListening) {
            // In Live mode, tapping the mic button turns Live Listening off.
            setLiveListening(false)
            return
        }
        if (manualMicActive) {
            manualMicActive = false
            stopMicCapture(sendSilence = true)
            syncConnectionAndMic()
        } else {
            if (!hasMicPermission()) {
                emitError("Microphone permission is required to talk to JARVIS.")
                return
            }
            voiceSpeaker.stop()
            manualMicActive = true
            syncConnectionAndMic()
        }
    }

    private fun wantMicActive(): Boolean = liveListening || manualMicActive

    private fun wantSocketOpen(): Boolean =
        mainConnected && (speakerEnabled || wantMicActive())

    private fun syncConnectionAndMic() {
        if (!wantSocketOpen()) {
            stopMicCapture(sendSilence = false)
            closeSocket()
            return
        }

        ensureSocketConnected()

        if (wantMicActive()) {
            startMicCaptureIfNeeded()
        } else {
            stopMicCapture(sendSilence = false)
        }
    }

    private fun sendAudioOutControl(enabled: Boolean) {
        val ws = synchronized(socketLock) { audioWs } ?: return
        if (socketReady) {
            ws.send("""{"type":"audio_out","enabled":$enabled}""")
        }
    }

    private fun ensureSocketConnected() {
        synchronized(socketLock) {
            if (audioWs != null && socketReady) return
            if (connectJob?.isActive == true) return
        }
        connectJob = scope.launch {
            openSocket()
        }
    }

    private suspend fun openSocket() {
        var token = secureStorage.sessionToken
        if (token.isNullOrBlank() && onRefreshSession != null) {
            onRefreshSession.invoke()
            token = secureStorage.sessionToken
        }
        if (token.isNullOrBlank()) return

        val okHttpClient = OkHttpClient.Builder()
            .pingInterval(15, TimeUnit.SECONDS)
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(0, TimeUnit.MILLISECONDS)
            .apply {
                DevSslSocketFactory.applyDevTrustAllIfAllowed(
                    this,
                    secureStorage.allowSelfSignedCertificates,
                    context
                )
            }
            .build()

        val request = Request.Builder()
            .url(derivePhoneAudioUrl(secureStorage.serverUrl, token))
            .build()

        synchronized(socketLock) {
            audioWs?.close(1000, "Replacing audio socket")
            socketReady = false
            audioWs = okHttpClient.newWebSocket(request, object : WebSocketListener() {
                override fun onOpen(webSocket: WebSocket, response: Response) {
                    synchronized(socketLock) {
                        if (webSocket !== audioWs) return
                        socketReady = true
                    }
                    webSocket.send("""{"type":"audio_out","enabled":$speakerEnabled}""")
                    if (wantMicActive()) {
                        startMicCaptureIfNeeded()
                    }
                }

                override fun onMessage(webSocket: WebSocket, bytes: ByteString) {
                    if (synchronized(socketLock) { webSocket !== audioWs }) return
                    voiceSpeaker.playChunk(bytes.toByteArray())
                }

                override fun onMessage(webSocket: WebSocket, text: String) {
                    if (synchronized(socketLock) { webSocket !== audioWs }) return
                    if (text.contains("stop_audio")) {
                        voiceSpeaker.stop()
                    }
                }

                override fun onClosed(webSocket: WebSocket, code: Int, reason: String) {
                    synchronized(socketLock) {
                        if (webSocket !== audioWs) return
                        audioWs = null
                        socketReady = false
                    }
                    if (code == 4001 && onRefreshSession != null && wantSocketOpen()) {
                        scope.launch {
                            if (onRefreshSession.invoke().isSuccess && wantSocketOpen()) {
                                openSocket()
                            }
                        }
                    } else if (wantSocketOpen()) {
                        scope.launch {
                            delay(2000)
                            if (wantSocketOpen()) ensureSocketConnected()
                        }
                    }
                }

                override fun onFailure(webSocket: WebSocket, t: Throwable, response: Response?) {
                    synchronized(socketLock) {
                        if (webSocket !== audioWs) return
                        audioWs = null
                        socketReady = false
                    }
                    if (wantMicActive() && !liveListening) {
                        manualMicActive = false
                        _isStreaming.value = false
                        emitError("Voice link error: ${t.localizedMessage ?: "disconnected"}")
                    } else if (wantSocketOpen()) {
                        scope.launch {
                            delay(2500)
                            if (wantSocketOpen()) ensureSocketConnected()
                        }
                    }
                }
            })
        }
    }

    private fun closeSocket() {
        connectJob?.cancel()
        connectJob = null
        synchronized(socketLock) {
            socketReady = false
            audioWs?.close(1000, "Audio idle")
            audioWs = null
        }
    }

    private fun startMicCaptureIfNeeded() {
        if (_isStreaming.value || micJob?.isActive == true) return
        if (!hasMicPermission()) {
            emitError("Microphone permission is required to talk to JARVIS.")
            return
        }
        micJob = scope.launch {
            runMicCaptureLoop()
        }
    }

    private fun stopMicCapture(sendSilence: Boolean) {
        _isStreaming.value = false
        micJob?.cancel()
        micJob = null
        if (sendSilence) {
            val ws = synchronized(socketLock) { if (socketReady) audioWs else null }
            if (ws != null) {
                scope.launch {
                    try {
                        val silence = ByteArray(CHUNK_BYTES).toByteString()
                        repeat(5) {
                            ws.send(silence)
                        }
                    } catch (_: Exception) {
                    }
                }
            }
        }
    }

    @SuppressLint("MissingPermission")
    private suspend fun runMicCaptureLoop() {
        // Wait briefly for /ws/phone-audio socket handshake if still connecting
        val deadline = System.currentTimeMillis() + 8000L
        while (!socketReady && System.currentTimeMillis() < deadline && scope.isActive && wantMicActive()) {
            delay(50)
        }
        if (!socketReady || !wantMicActive()) {
            if (manualMicActive) {
                manualMicActive = false
                emitError("Could not connect voice stream to Windows JARVIS.")
            }
            return
        }

        val minBuf = AudioRecord.getMinBufferSize(SAMPLE_RATE, CHANNEL_CONFIG, AUDIO_FORMAT)
        if (minBuf <= 0) {
            emitError("Phone microphone does not support 16 kHz recording.")
            manualMicActive = false
            return
        }
        val bufSize = maxOf(minBuf * 2, CHUNK_BYTES * 4)

        var recorder = createRecorder(MediaRecorder.AudioSource.VOICE_COMMUNICATION, bufSize)
        if (recorder == null) {
            recorder = createRecorder(MediaRecorder.AudioSource.MIC, bufSize)
        }
        if (recorder == null) {
            emitError("Could not open phone microphone.")
            manualMicActive = false
            return
        }

        var aec: AcousticEchoCanceler? = null
        var ns: NoiseSuppressor? = null
        try {
            if (AcousticEchoCanceler.isAvailable()) {
                aec = AcousticEchoCanceler.create(recorder.audioSessionId)?.apply { enabled = true }
            }
            if (NoiseSuppressor.isAvailable()) {
                ns = NoiseSuppressor.create(recorder.audioSessionId)?.apply { enabled = true }
            }
        } catch (_: Exception) {
        }

        try {
            _isStreaming.value = true
            recorder.startRecording()
            val buffer = ByteArray(CHUNK_BYTES)
            while (scope.isActive && _isStreaming.value && wantMicActive()) {
                val read = recorder.read(buffer, 0, buffer.size, AudioRecord.READ_BLOCKING)
                if (read > 0) {
                    // Mute mic frames while JARVIS is speaking out of the phone speaker to block echo loops
                    if (!voiceSpeaker.isSpeaking.value) {
                        val ws = synchronized(socketLock) { if (socketReady) audioWs else null }
                        ws?.send(buffer.toByteString(0, read))
                    }
                } else if (read < 0) {
                    break
                }
            }
        } catch (_: kotlinx.coroutines.CancellationException) {
            // Normal stop
        } catch (e: Exception) {
            emitError("Microphone error: ${e.localizedMessage ?: "unknown"}")
        } finally {
            _isStreaming.value = false
            try { recorder.stop() } catch (_: Exception) {}
            try { recorder.release() } catch (_: Exception) {}
            try { aec?.release() } catch (_: Exception) {}
            try { ns?.release() } catch (_: Exception) {}
        }
    }

    @SuppressLint("MissingPermission")
    private fun createRecorder(source: Int, bufSize: Int): AudioRecord? {
        return try {
            val rec = AudioRecord(source, SAMPLE_RATE, CHANNEL_CONFIG, AUDIO_FORMAT, bufSize)
            if (rec.state == AudioRecord.STATE_INITIALIZED) rec else {
                rec.release()
                null
            }
        } catch (_: Exception) {
            null
        }
    }

    private fun emitError(msg: String) {
        scope.launch {
            _errors.emit(msg)
        }
    }

    fun release() {
        liveListening = false
        manualMicActive = false
        stopMicCapture(sendSilence = false)
        closeSocket()
    }
}
