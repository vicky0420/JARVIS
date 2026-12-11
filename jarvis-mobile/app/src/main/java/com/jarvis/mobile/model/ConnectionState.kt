package com.jarvis.mobile.model

sealed class ConnectionState {
    object Disconnected : ConnectionState()
    object Connecting : ConnectionState()
    object Connected : ConnectionState()
    data class Reconnecting(val attempt: Int, val nextRetryMs: Long) : ConnectionState()
    data class Error(val message: String, val throwable: Throwable? = null) : ConnectionState()

    val label: String
        get() = when (this) {
            is Disconnected -> "Disconnected"
            is Connecting -> "Connecting..."
            is Connected -> "Connected"
            is Reconnecting -> "Reconnecting (Attempt $attempt)..."
            is Error -> "Connection Error: $message"
        }
}
