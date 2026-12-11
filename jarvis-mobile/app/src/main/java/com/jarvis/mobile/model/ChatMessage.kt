package com.jarvis.mobile.model

import kotlinx.serialization.Serializable
import java.util.UUID

enum class MessageSender {
    USER,
    JARVIS,
    SYSTEM
}

enum class MessageStatus {
    SENDING,
    SENT,
    DELIVERED,
    FAILED
}

@Serializable
data class ChatMessage(
    val id: String = UUID.randomUUID().toString(),
    val sender: MessageSender,
    val text: String,
    val timestamp: Long = System.currentTimeMillis(),
    val status: MessageStatus = MessageStatus.SENT,
    val rawPayload: String? = null
)
