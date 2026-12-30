package com.jarvis.mobile.network

import android.content.Context
import android.media.AudioAttributes
import android.media.AudioFormat
import android.media.AudioTrack
import android.speech.tts.TextToSpeech
import java.util.Locale
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch

/**
 * Plays the exact real-time 24 kHz 16-bit mono PCM voice audio streamed from
 * Windows JARVIS (Gemini Live), replacing local robotic TTS.
 */
class PhoneVoiceSpeaker(
    initialEnabled: Boolean,
    private val scope: CoroutineScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
) {
    companion object {
        private const val SAMPLE_RATE = 24000
        private const val TAIL_GUARD_MS = 450L
    }

    private val _isEnabled = MutableStateFlow(initialEnabled)
    val isEnabled: StateFlow<Boolean> = _isEnabled.asStateFlow()

    private val _isSpeaking = MutableStateFlow(false)
    val isSpeaking: StateFlow<Boolean> = _isSpeaking.asStateFlow()

    private val audioQueue = Channel<ByteArray>(capacity = 128)
    private var audioTrack: AudioTrack? = null
    @Volatile private var lastPlayedAtMs: Long = 0L
    @Volatile private var closed = false
    @Volatile private var fallbackTts: TextToSpeech? = null
    @Volatile private var fallbackTtsReady = false
    @Volatile private var pendingFallbackText: String? = null

    init {
        startPlaybackWorker()
        startSpeakingTailWatcher()
    }

    private fun ensureTrack(): AudioTrack? {
        if (closed) return null
        val existing = audioTrack
        if (existing != null && existing.state == AudioTrack.STATE_INITIALIZED) {
            return existing
        }
        return try {
            val minBuf = AudioTrack.getMinBufferSize(
                SAMPLE_RATE,
                AudioFormat.CHANNEL_OUT_MONO,
                AudioFormat.ENCODING_PCM_16BIT
            )
            val bufSize = maxOf(minBuf * 2, 9600)
            val track = AudioTrack.Builder()
                .setAudioAttributes(
                    AudioAttributes.Builder()
                        .setUsage(AudioAttributes.USAGE_MEDIA)
                        .setContentType(AudioAttributes.CONTENT_TYPE_SPEECH)
                        .build()
                )
                .setAudioFormat(
                    AudioFormat.Builder()
                        .setSampleRate(SAMPLE_RATE)
                        .setEncoding(AudioFormat.ENCODING_PCM_16BIT)
                        .setChannelMask(AudioFormat.CHANNEL_OUT_MONO)
                        .build()
                )
                .setBufferSizeInBytes(bufSize)
                .setTransferMode(AudioTrack.MODE_STREAM)
                .build()
            track.play()
            audioTrack = track
            track
        } catch (_: Exception) {
            null
        }
    }

    private fun startPlaybackWorker() {
        scope.launch {
            for (chunk in audioQueue) {
                if (closed || !_isEnabled.value) continue
                val track = ensureTrack() ?: continue
                try {
                    _isSpeaking.value = true
                    lastPlayedAtMs = System.currentTimeMillis()
                    track.write(chunk, 0, chunk.size, AudioTrack.WRITE_BLOCKING)
                    lastPlayedAtMs = System.currentTimeMillis()
                } catch (_: Exception) {
                    try {
                        track.release()
                    } catch (_: Exception) {
                    }
                    audioTrack = null
                }
            }
        }
    }

    private fun startSpeakingTailWatcher() {
        scope.launch {
            while (!closed) {
                delay(100)
                if (_isSpeaking.value && (System.currentTimeMillis() - lastPlayedAtMs) > TAIL_GUARD_MS) {
                    _isSpeaking.value = false
                }
            }
        }
    }

    fun setEnabled(enabled: Boolean) {
        _isEnabled.value = enabled
        if (!enabled) {
            stop()
        }
    }

    fun playChunk(pcmBytes: ByteArray) {
        if (closed || !_isEnabled.value || pcmBytes.isEmpty()) return
        _isSpeaking.value = true
        lastPlayedAtMs = System.currentTimeMillis()
        if (audioQueue.trySend(pcmBytes).isFailure) {
            audioQueue.tryReceive()
            audioQueue.trySend(pcmBytes)
        }
    }

    fun speakFallbackText(context: Context, text: String) {
        if (closed || !_isEnabled.value) return
        val clean = text.trim()
        if (clean.isEmpty()) return
        val existing = fallbackTts
        if (existing != null && fallbackTtsReady) {
            try {
                existing.speak(clean, TextToSpeech.QUEUE_FLUSH, null, "jarvis_lens_${System.currentTimeMillis()}")
            } catch (_: Exception) {
            }
            return
        }
        pendingFallbackText = clean
        if (existing == null) {
            try {
                lateinit var ttsRef: TextToSpeech
                ttsRef = TextToSpeech(context.applicationContext) { status ->
                    if (status == TextToSpeech.SUCCESS && !closed) {
                        try { ttsRef.language = Locale.US } catch (_: Exception) {}
                        fallbackTtsReady = true
                        val queued = pendingFallbackText
                        pendingFallbackText = null
                        if (!queued.isNullOrBlank() && _isEnabled.value) {
                            try {
                                ttsRef.speak(queued, TextToSpeech.QUEUE_FLUSH, null, "jarvis_lens_init")
                            } catch (_: Exception) {
                            }
                        }
                    }
                }
                fallbackTts = ttsRef
            } catch (_: Exception) {
            }
        }
    }

    fun stop() {
        while (audioQueue.tryReceive().isSuccess) {
            // drain queued audio immediately
        }
        _isSpeaking.value = false
        lastPlayedAtMs = 0L
        pendingFallbackText = null
        try {
            fallbackTts?.stop()
        } catch (_: Exception) {
        }
        try {
            audioTrack?.let { track ->
                if (track.state == AudioTrack.STATE_INITIALIZED) {
                    track.pause()
                    track.flush()
                    track.play()
                }
            }
        } catch (_: Exception) {
        }
    }

    fun shutdown() {
        closed = true
        stop()
        audioQueue.close()
        try {
            fallbackTts?.shutdown()
        } catch (_: Exception) {
        }
        fallbackTts = null
        fallbackTtsReady = false
        try {
            audioTrack?.release()
        } catch (_: Exception) {
        }
        audioTrack = null
    }
}
