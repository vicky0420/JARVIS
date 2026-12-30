package com.jarvis.mobile.ui.chat

import android.content.ContentResolver
import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.jarvis.mobile.actions.PhoneActionHandler
import com.jarvis.mobile.auth.PairingManager
import com.jarvis.mobile.auth.SecureStorage
import com.jarvis.mobile.model.ChatMessage
import com.jarvis.mobile.model.ConnectionState
import com.jarvis.mobile.model.LensUiState
import com.jarvis.mobile.model.MessageSender
import com.jarvis.mobile.model.MessageStatus
import com.jarvis.mobile.model.PcLockState
import com.jarvis.mobile.model.PcStatus
import com.jarvis.mobile.model.PcTelemetry
import com.jarvis.mobile.model.QuotaStatus
import com.jarvis.mobile.model.SystemTone
import com.jarvis.mobile.network.JarvisApi
import com.jarvis.mobile.network.JarvisWebSocket
import com.jarvis.mobile.network.PhoneAudioStreamer
import com.jarvis.mobile.network.PhoneVoiceSpeaker
import com.jarvis.mobile.network.TailscaleMonitor
import com.jarvis.mobile.network.TailscaleStatus
import com.jarvis.mobile.network.UnauthorizedSessionException
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import java.util.UUID

data class ChatUiState(
    val messages: List<ChatMessage> = emptyList(),
    val inputText: String = "",
    val connectionState: ConnectionState = ConnectionState.Disconnected,
    val isSending: Boolean = false,
    val isMicStreaming: Boolean = false,
    val isLiveListening: Boolean = false,
    val isSpeakerEnabled: Boolean = true,
    val isFindingPhone: Boolean = false,
    val isTransferringFile: Boolean = false,
    val isWakingJarvis: Boolean = false,
    val isJarvisAwake: Boolean = false,
    val isJarvisMuted: Boolean = false,
    val tailscaleStatus: TailscaleStatus = TailscaleStatus(),
    val pcTelemetry: PcTelemetry? = null,
    val pcStatus: PcStatus = PcStatus(),
    val quotaStatus: QuotaStatus = QuotaStatus(),
    val lensState: LensUiState = LensUiState()
)

class ChatViewModel(
    private val webSocket: JarvisWebSocket,
    private val api: JarvisApi,
    private val pairingManager: PairingManager,
    private val secureStorage: SecureStorage,
    private val audioStreamer: PhoneAudioStreamer,
    private val voiceSpeaker: PhoneVoiceSpeaker,
    private val actionHandler: PhoneActionHandler,
    private val tailscaleMonitor: TailscaleMonitor
) : ViewModel() {

    private val _uiState = MutableStateFlow(
        ChatUiState(
            isLiveListening = secureStorage.liveListeningEnabled,
            isSpeakerEnabled = secureStorage.voiceReplyEnabled
        )
    )
    val uiState: StateFlow<ChatUiState> = _uiState.asStateFlow()

    // Tracks messages already on screen so history replays on reconnect never create duplicates.
    private val replaySkipCounts = mutableMapOf<Pair<MessageSender, String>, Int>()
    // Tracks recently typed messages so server user-log echoes aren't duplicated.
    private val recentTypedTexts = ArrayDeque<String>()
    private var lensTimeoutJob: Job? = null
    @Volatile private var lensAppContext: Context? = null

    init {
        viewModelScope.launch {
            webSocket.connectionState.collect { state ->
                if (state is ConnectionState.Connected) {
                    replaySkipCounts.clear()
                    for (msg in _uiState.value.messages) {
                        val key = msg.sender to msg.text
                        replaySkipCounts[key] = (replaySkipCounts[key] ?: 0) + 1
                    }
                    audioStreamer.onMainConnected(true)
                    if (_uiState.value.isLiveListening) {
                        wakeWindowsIfNeeded()
                    }
                } else if (state is ConnectionState.Disconnected || state is ConnectionState.Error) {
                    audioStreamer.onMainConnected(false)
                }
                _uiState.value = _uiState.value.copy(connectionState = state)
            }
        }

        viewModelScope.launch {
            audioStreamer.isStreaming.collect { streaming ->
                _uiState.value = _uiState.value.copy(isMicStreaming = streaming)
            }
        }

        viewModelScope.launch {
            voiceSpeaker.isEnabled.collect { enabled ->
                _uiState.value = _uiState.value.copy(isSpeakerEnabled = enabled)
            }
        }

        viewModelScope.launch {
            audioStreamer.errors.collect { errMsg ->
                addSystemMessage(errMsg)
            }
        }

        viewModelScope.launch {
            actionHandler.isFindingPhone.collect { finding ->
                _uiState.value = _uiState.value.copy(isFindingPhone = finding)
            }
        }

        viewModelScope.launch {
            webSocket.pcTelemetry.collect { telemetry ->
                _uiState.value = _uiState.value.copy(pcTelemetry = telemetry)
            }
        }

        viewModelScope.launch {
            webSocket.pcStatus.collect { status ->
                _uiState.value = _uiState.value.copy(pcStatus = status)
            }
        }

        viewModelScope.launch {
            webSocket.isJarvisAwake.collect { awake ->
                _uiState.value = _uiState.value.copy(isJarvisAwake = awake)
            }
        }

        viewModelScope.launch {
            webSocket.isJarvisMuted.collect { muted ->
                _uiState.value = _uiState.value.copy(isJarvisMuted = muted)
            }
        }

        viewModelScope.launch {
            tailscaleMonitor.status.collect { ts ->
                _uiState.value = _uiState.value.copy(tailscaleStatus = ts)
            }
        }

        viewModelScope.launch {
            webSocket.quotaStatus.collect { q ->
                _uiState.value = _uiState.value.copy(quotaStatus = q)
            }
        }

        viewModelScope.launch {
            webSocket.lensEvents.collect { evt ->
                val cur = _uiState.value.lensState
                when (evt.status) {
                    "analyzing" -> {
                        _uiState.value = _uiState.value.copy(
                            lensState = cur.copy(isAnalyzing = true, lastError = null)
                        )
                    }
                    "done" -> {
                        lensTimeoutJob?.cancel()
                        val answer = evt.text.ifBlank { "No text details returned." }
                        _uiState.value = _uiState.value.copy(
                            lensState = cur.copy(
                                isAnalyzing = false,
                                lastAnalysisText = answer,
                                lastError = null
                            )
                        )
                        if (!evt.spoken && _uiState.value.isSpeakerEnabled) {
                            lensAppContext?.let { ctx ->
                                voiceSpeaker.speakFallbackText(ctx, answer)
                            }
                        }
                    }
                    "error" -> {
                        lensTimeoutJob?.cancel()
                        _uiState.value = _uiState.value.copy(
                            lensState = cur.copy(
                                isAnalyzing = false,
                                lastError = evt.error ?: "Could not analyze image."
                            )
                        )
                    }
                }
            }
        }

        viewModelScope.launch {
            webSocket.incomingEvents.collect { event ->
                val parsed = event.message
                if (event.isReplayBurst) {
                    val key = parsed.sender to parsed.text
                    val remaining = replaySkipCounts[key] ?: 0
                    if (remaining > 0) {
                        replaySkipCounts[key] = remaining - 1
                        return@collect
                    }
                } else {
                    replaySkipCounts.clear()
                }

                // Skip echoing back a message the user just typed in this app
                if (parsed.sender == MessageSender.USER && recentTypedTexts.remove(parsed.text)) {
                    return@collect
                }

                val incoming = ChatMessage(
                    sender = parsed.sender,
                    text = parsed.text,
                    status = MessageStatus.SENT
                )
                _uiState.value = _uiState.value.copy(
                    messages = _uiState.value.messages + incoming
                )
            }
        }

        // Launch connection: automatically obtains a fresh session via device_token
        // and keeps retrying smoothly if the PC is still booting.
        webSocket.connect(forceRefresh = pairingManager.isPaired())
    }

    private fun wakeWindowsIfNeeded() {
        viewModelScope.launch {
            val wakeRes = api.wakeServer()
            if (wakeRes.isFailure && wakeRes.exceptionOrNull() is UnauthorizedSessionException && pairingManager.isPaired()) {
                if (pairingManager.refreshSession().isSuccess) {
                    api.wakeServer()
                }
            }
        }
    }

    fun onInputTextChanged(newText: String) {
        _uiState.value = _uiState.value.copy(inputText = newText)
    }

    fun setLiveListening(enabled: Boolean) {
        secureStorage.liveListeningEnabled = enabled
        _uiState.value = _uiState.value.copy(isLiveListening = enabled)
        if (enabled) {
            wakeWindowsIfNeeded()
        }
        audioStreamer.setLiveListening(enabled)
    }

    fun toggleLiveListening() {
        setLiveListening(!_uiState.value.isLiveListening)
    }

    fun toggleMic() {
        if (_uiState.value.isLiveListening) {
            // Tapping the mic button while in Live Listening switches back to Manual mode.
            setLiveListening(false)
            return
        }
        if (!_uiState.value.isMicStreaming) {
            wakeWindowsIfNeeded()
        }
        audioStreamer.toggleManualMic()
    }

    fun onMicPermissionGranted(forLiveMode: Boolean) {
        if (forLiveMode) {
            setLiveListening(true)
        } else if (!_uiState.value.isMicStreaming) {
            wakeWindowsIfNeeded()
            audioStreamer.toggleManualMic()
        }
    }

    fun onMicPermissionDenied() {
        if (_uiState.value.isLiveListening) {
            secureStorage.liveListeningEnabled = false
            _uiState.value = _uiState.value.copy(isLiveListening = false)
        }
        addSystemMessage("Microphone permission was denied. Enable Microphone access in Android Settings to talk to JARVIS.")
    }

    fun toggleSpeaker() {
        val next = !_uiState.value.isSpeakerEnabled
        secureStorage.voiceReplyEnabled = next
        audioStreamer.setSpeakerEnabled(next)
    }

    fun sendMessage() {
        val text = _uiState.value.inputText.trim()
        if (text.isEmpty()) return

        if (recentTypedTexts.size >= 20) {
            recentTypedTexts.removeFirst()
        }
        recentTypedTexts.addLast(text)

        val userMessage = ChatMessage(
            sender = MessageSender.USER,
            text = text,
            status = MessageStatus.SENDING
        )

        _uiState.value = _uiState.value.copy(
            messages = _uiState.value.messages + userMessage,
            inputText = "",
            isSending = true
        )

        viewModelScope.launch {
            val sent = webSocket.sendMessage(text)

            if (sent) {
                updateMessageStatus(userMessage.id, MessageStatus.SENT)
            } else {
                var restResult = api.sendCommandViaRest(text)
                if (restResult.isFailure && restResult.exceptionOrNull() is UnauthorizedSessionException && pairingManager.isPaired()) {
                    if (pairingManager.refreshSession().isSuccess) {
                        restResult = api.sendCommandViaRest(text)
                    }
                }

                restResult.fold(
                    onSuccess = { reply ->
                        updateMessageStatus(userMessage.id, MessageStatus.SENT)
                        if (reply.isNotBlank()) {
                            val jarvisMsg = ChatMessage(
                                sender = MessageSender.JARVIS,
                                text = reply,
                                status = MessageStatus.SENT
                            )
                            _uiState.value = _uiState.value.copy(
                                messages = _uiState.value.messages + jarvisMsg
                            )
                        }
                        if (_uiState.value.connectionState !is ConnectionState.Connected) {
                            webSocket.connect(forceRefresh = false)
                        }
                    },
                    onFailure = { error ->
                        updateMessageStatus(userMessage.id, MessageStatus.FAILED)
                        addSystemMessage("Could not reach Windows JARVIS: ${error.localizedMessage}")
                    }
                )
            }

            _uiState.value = _uiState.value.copy(isSending = false)
        }
    }

    private fun addSystemMessage(text: String, tone: SystemTone = SystemTone.ALERT) {
        val sysMsg = ChatMessage(
            sender = MessageSender.SYSTEM,
            text = text,
            status = if (tone == SystemTone.ALERT) MessageStatus.FAILED else MessageStatus.SENT,
            systemTone = tone
        )
        _uiState.value = _uiState.value.copy(
            messages = _uiState.value.messages + sysMsg
        )
    }

    private fun updateMessageStatus(id: String, status: MessageStatus) {
        val updated = _uiState.value.messages.map { msg ->
            if (msg.id == id) msg.copy(status = status) else msg
        }
        _uiState.value = _uiState.value.copy(messages = updated)
    }

    fun stopFindPhone() = actionHandler.stopFindPhone()

    fun lockPc() {
        val status = _uiState.value.pcStatus
        if (!status.isOnline || status.lockState != PcLockState.UNLOCKED) return
        webSocket.sendPcCommand("pc_lock")
    }

    fun toggleJarvisMute() {
        val next = !_uiState.value.isJarvisMuted
        _uiState.value = _uiState.value.copy(isJarvisMuted = next)
        webSocket.sendMuteState(next)
    }

    fun wakeUpJarvis() {
        val snap = _uiState.value
        val alreadyAwakeAndOnline =
            snap.connectionState is ConnectionState.Connected && snap.isJarvisAwake
        if (alreadyAwakeAndOnline || snap.isWakingJarvis) return

        _uiState.value = snap.copy(isWakingJarvis = true)
        viewModelScope.launch {
            try {
                if (snap.connectionState is ConnectionState.Connected) {
                    var res = api.wakeServer()
                    if (res.isFailure && res.exceptionOrNull() is UnauthorizedSessionException && pairingManager.isPaired()) {
                        if (pairingManager.refreshSession().isSuccess) {
                            res = api.wakeServer()
                        }
                    }
                    res.onFailure { err ->
                        addSystemMessage("Could not wake JARVIS: ${err.message ?: "Unknown error"}")
                    }
                } else {
                    val res = api.wakePcListener()
                    res.fold(
                        onSuccess = { wakeRes ->
                            val tone = when {
                                wakeRes.alreadyRunning ||
                                    wakeRes.message.contains("already running", ignoreCase = true) -> SystemTone.SUCCESS
                                wakeRes.launched ||
                                    wakeRes.message.contains("launched", ignoreCase = true) -> SystemTone.INFO
                                else -> SystemTone.INFO
                            }
                            addSystemMessage(wakeRes.message, tone = tone)
                            delay(if (wakeRes.alreadyRunning) 400L else 2200L)
                            webSocket.connect(forceRefresh = pairingManager.isPaired())
                            if (wakeRes.launched) {
                                delay(2800L)
                                if (_uiState.value.connectionState !is ConnectionState.Connected) {
                                    webSocket.connect(forceRefresh = pairingManager.isPaired())
                                }
                            }
                        },
                        onFailure = { err ->
                            val tsDown = !_uiState.value.tailscaleStatus.isConnected &&
                                secureStorage.serverUrl.contains("100.")
                            val hint = if (tsDown) {
                                "Tailscale is disconnected. Turn on Tailscale and ensure the PC Wake Listener is running."
                            } else {
                                "Could not reach PC Wake Listener: ${err.message ?: "Connection failed"}"
                            }
                            addSystemMessage(hint)
                        }
                    )
                }
            } finally {
                _uiState.value = _uiState.value.copy(isWakingJarvis = false)
            }
        }
    }

    fun openLensMode() {
        val cur = _uiState.value.lensState
        _uiState.value = _uiState.value.copy(
            lensState = cur.copy(isOpen = true, lastError = null)
        )
    }

    fun closeLensMode() {
        lensTimeoutJob?.cancel()
        val cur = _uiState.value.lensState
        if (!cur.isOpen && !cur.isStreaming && !cur.isTorchOn && !cur.isAnalyzing) return
        _uiState.value = _uiState.value.copy(
            lensState = cur.copy(
                isOpen = false,
                isStreaming = false,
                isTorchOn = false,
                isAnalyzing = false
            )
        )
    }

    fun toggleLensStream(enabled: Boolean) {
        val cur = _uiState.value.lensState
        _uiState.value = _uiState.value.copy(
            lensState = cur.copy(isStreaming = enabled, lastError = null)
        )
    }

    fun setLensTorch(enabled: Boolean) {
        val cur = _uiState.value.lensState
        _uiState.value = _uiState.value.copy(
            lensState = cur.copy(isTorchOn = enabled)
        )
    }

    fun setLensError(error: String) {
        lensTimeoutJob?.cancel()
        val cur = _uiState.value.lensState
        _uiState.value = _uiState.value.copy(
            lensState = cur.copy(isAnalyzing = false, lastError = error)
        )
    }

    fun submitLensFrame(context: Context, jpegBytes: ByteArray, mode: String, prompt: String) {
        lensAppContext = context.applicationContext
        val cur = _uiState.value.lensState
        if (_uiState.value.connectionState !is ConnectionState.Connected) {
            _uiState.value = _uiState.value.copy(
                lensState = cur.copy(
                    isAnalyzing = false,
                    isStreaming = false,
                    lastError = "Not connected to PC JARVIS."
                )
            )
            return
        }
        if (cur.isAnalyzing) return

        val frameId = UUID.randomUUID().toString().take(8)
        _uiState.value = _uiState.value.copy(
            lensState = cur.copy(isAnalyzing = true, lastError = null)
        )

        val sent = webSocket.sendLensFrame(
            jpegBytes = jpegBytes,
            mode = mode,
            prompt = prompt,
            frameId = frameId
        )
        if (!sent) {
            _uiState.value = _uiState.value.copy(
                lensState = _uiState.value.lensState.copy(
                    isAnalyzing = false,
                    lastError = "Failed sending camera frame over WebSocket."
                )
            )
            return
        }

        lensTimeoutJob?.cancel()
        lensTimeoutJob = viewModelScope.launch {
            delay(28_000L)
            val latest = _uiState.value.lensState
            if (latest.isAnalyzing) {
                _uiState.value = _uiState.value.copy(
                    lensState = latest.copy(
                        isAnalyzing = false,
                        lastError = "Timed out waiting for JARVIS vision reply."
                    )
                )
            }
        }
    }

    fun sendFileToPc(contentResolver: ContentResolver, uri: Uri) {
        if (_uiState.value.isTransferringFile) return

        var pickedName = "selected file"
        try {
            contentResolver.query(
                uri,
                arrayOf(OpenableColumns.DISPLAY_NAME),
                null,
                null,
                null
            )?.use { c ->
                if (c.moveToFirst()) {
                    val idx = c.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    if (idx >= 0) {
                        val n = c.getString(idx)?.trim().orEmpty()
                        if (n.isNotBlank()) pickedName = n
                    }
                }
            }
        } catch (_: Exception) {
        }

        val uploadMsg = ChatMessage(
            sender = MessageSender.USER,
            text = "Sending file: $pickedName",
            status = MessageStatus.SENDING
        )
        _uiState.value = _uiState.value.copy(
            messages = _uiState.value.messages + uploadMsg,
            isTransferringFile = true
        )

        viewModelScope.launch {
            val res = api.uploadUriToPc(
                contentResolver = contentResolver,
                uri = uri,
                filenameHint = pickedName,
                onRefreshSession = { pairingManager.refreshSession().isSuccess }
            )
            res.fold(
                onSuccess = { uploaded ->
                    updateMessageStatus(uploadMsg.id, MessageStatus.SENT)
                    val sizeLabel = formatTransferBytes(uploaded.size)
                    val ackMsg = ChatMessage(
                        sender = MessageSender.JARVIS,
                        text = "Received '${uploaded.name}' ($sizeLabel) on your PC and saved it to Downloads/JARVIS Received."
                    )
                    _uiState.value = _uiState.value.copy(
                        messages = _uiState.value.messages + ackMsg,
                        isTransferringFile = false
                    )
                },
                onFailure = { err ->
                    updateMessageStatus(uploadMsg.id, MessageStatus.FAILED)
                    _uiState.value = _uiState.value.copy(isTransferringFile = false)
                    addSystemMessage("File transfer failed: ${err.message ?: "Unknown error"}")
                }
            )
        }
    }

    private fun formatTransferBytes(bytes: Long): String {
        if (bytes < 1024L) return "$bytes B"
        val kb = bytes / 1024.0
        if (kb < 1024.0) return String.format(java.util.Locale.US, "%.1f KB", kb)
        val mb = kb / 1024.0
        return String.format(java.util.Locale.US, "%.1f MB", mb)
    }

    fun connect() = webSocket.connect(forceRefresh = pairingManager.isPaired())
    fun reconnect() = webSocket.reconnectWithFreshSession()
    fun disconnect() = webSocket.disconnect()

    override fun onCleared() {
        super.onCleared()
        // Shared WebSocket, audio streamer, and voice speaker live in JarvisApplication
        // so background keep-alive can stay connected while the screen closes.
    }
}
