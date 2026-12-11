package com.jarvis.mobile.ui.chat

import androidx.lifecycle.ViewModel
import androidx.lifecycle.viewModelScope
import com.jarvis.mobile.actions.PhoneActionHandler
import com.jarvis.mobile.auth.PairingManager
import com.jarvis.mobile.auth.SecureStorage
import com.jarvis.mobile.model.ChatMessage
import com.jarvis.mobile.model.ConnectionState
import com.jarvis.mobile.model.MessageSender
import com.jarvis.mobile.model.MessageStatus
import com.jarvis.mobile.network.JarvisApi
import com.jarvis.mobile.network.JarvisWebSocket
import com.jarvis.mobile.network.PhoneAudioStreamer
import com.jarvis.mobile.network.PhoneVoiceSpeaker
import com.jarvis.mobile.network.UnauthorizedSessionException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

data class ChatUiState(
    val messages: List<ChatMessage> = emptyList(),
    val inputText: String = "",
    val connectionState: ConnectionState = ConnectionState.Disconnected,
    val isSending: Boolean = false,
    val isMicStreaming: Boolean = false,
    val isLiveListening: Boolean = false,
    val isSpeakerEnabled: Boolean = true,
    val isFindingPhone: Boolean = false
)

class ChatViewModel(
    private val webSocket: JarvisWebSocket,
    private val api: JarvisApi,
    private val pairingManager: PairingManager,
    private val secureStorage: SecureStorage,
    private val audioStreamer: PhoneAudioStreamer,
    private val voiceSpeaker: PhoneVoiceSpeaker,
    private val actionHandler: PhoneActionHandler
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

    private fun addSystemMessage(text: String) {
        val sysMsg = ChatMessage(
            sender = MessageSender.SYSTEM,
            text = text,
            status = MessageStatus.FAILED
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

    fun connect() = webSocket.connect(forceRefresh = pairingManager.isPaired())
    fun reconnect() = webSocket.reconnectWithFreshSession()
    fun disconnect() = webSocket.disconnect()

    override fun onCleared() {
        super.onCleared()
        // Shared WebSocket, audio streamer, and voice speaker live in JarvisApplication
        // so background keep-alive can stay connected while the screen closes.
    }
}
