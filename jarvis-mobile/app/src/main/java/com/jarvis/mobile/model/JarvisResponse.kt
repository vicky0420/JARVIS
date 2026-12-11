package com.jarvis.mobile.model

import kotlinx.serialization.json.Json
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive

data class ParsedServerMessage(
    val sender: MessageSender,
    val text: String,
    val event: String? = null
)

/**
 * Extracts messages intended for the Android chat from the existing
 * Windows JARVIS dashboard broadcast format.
 */
object JarvisResponseParser {
    private val json = Json {
        ignoreUnknownKeys = true
        isLenient = true
    }

    private val noisyConnectionTexts = setOf(
        "A remote device is connected.",
        "A remote device disconnected.",
        "Known device reconnected automatically.",
        "Phone microphone live.",
        "Phone microphone stopped."
    )

    /**
     * Returns a structured message, or null for dashboard events / connection
     * noise that are already represented by the top status indicator.
     */
    fun parseMessage(rawText: String): ParsedServerMessage? {
        return try {
            val obj = json.parseToJsonElement(rawText).jsonObject
            val type = obj["type"]?.jsonPrimitive?.contentOrNull.orEmpty()
            val speaker = obj["speaker"]?.jsonPrimitive?.contentOrNull.orEmpty()
            val event = obj["event"]?.jsonPrimitive?.contentOrNull
            val text = obj["text"]?.jsonPrimitive?.contentOrNull?.trim()

            when {
                type == "log" && speaker.equals("jarvis", ignoreCase = true) -> {
                    text?.takeIf { it.isNotEmpty() }?.let {
                        ParsedServerMessage(MessageSender.JARVIS, it, event)
                    }
                }
                type == "log" && speaker.equals("user", ignoreCase = true) -> {
                    text?.takeIf { it.isNotEmpty() }?.let {
                        ParsedServerMessage(MessageSender.USER, it, event)
                    }
                }
                type == "log" -> null
                type == "sys" -> {
                    if (event == "device_connected" || event == "device_disconnected") {
                        null
                    } else if (text.isNullOrEmpty() || text in noisyConnectionTexts) {
                        null
                    } else {
                        ParsedServerMessage(MessageSender.SYSTEM, text, event)
                    }
                }
                type == "status" || type == "file_received" -> null
                else -> {
                    val response = obj["response"]?.jsonPrimitive?.contentOrNull?.trim()
                    val message = obj["message"]?.jsonPrimitive?.contentOrNull?.trim()
                    val error = obj["error"]?.jsonPrimitive?.contentOrNull?.trim()
                    val resolved = response ?: message ?: error ?: text
                    resolved?.takeIf { it.isNotEmpty() }?.let {
                        ParsedServerMessage(
                            sender = if (error != null && response == null) MessageSender.SYSTEM else MessageSender.JARVIS,
                            text = it,
                            event = event
                        )
                    }
                }
            }
        } catch (_: Exception) {
            rawText.trim().takeIf { it.isNotEmpty() }?.let {
                ParsedServerMessage(MessageSender.JARVIS, it)
            }
        }
    }

    fun parse(rawText: String): String? = parseMessage(rawText)?.text
}
