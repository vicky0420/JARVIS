package com.jarvis.mobile.model

import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable

/**
 * Command message sent to the existing JARVIS server.
 * Compatible with FastAPI WebSocket and /api/command REST endpoints.
 */
@Serializable
data class JarvisCommand(
    @SerialName("command")
    val command: String,

    @SerialName("session_token")
    val sessionToken: String? = null,

    @SerialName("client_type")
    val clientType: String = "android_compose",

    @SerialName("timestamp")
    val timestamp: Long = System.currentTimeMillis()
)
