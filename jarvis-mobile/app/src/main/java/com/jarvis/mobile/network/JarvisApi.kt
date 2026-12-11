package com.jarvis.mobile.network

import android.content.Context
import com.jarvis.mobile.auth.SecureStorage
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.util.concurrent.TimeUnit

class InvalidDeviceTokenException(message: String) : Exception(message)
class UnauthorizedSessionException(message: String) : Exception(message)

@Serializable
data class PairRequest(
    val device_id: String,
    val pairing_code: String,
    val client_type: String = "android"
)

@Serializable
data class PairResponse(
    val status: String? = null,
    val token: String? = null,
    val session_token: String? = null,
    val device_token: String? = null,
    val message: String? = null
)

@Serializable
data class CommandRequest(
    val command: String,
    val session_token: String? = null,
    val client_type: String = "android"
)

class JarvisApi(
    private val secureStorage: SecureStorage,
    private val context: Context? = null
) {
    private val json = Json { ignoreUnknownKeys = true }
    private val jsonMediaType = "application/json; charset=utf-8".toMediaType()

    private fun getOkHttpClient(): OkHttpClient {
        val builder = OkHttpClient.Builder()
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(15, TimeUnit.SECONDS)
            .writeTimeout(15, TimeUnit.SECONDS)

        return DevSslSocketFactory.applyDevTrustAllIfAllowed(
            builder,
            secureStorage.allowSelfSignedCertificates,
            context
        ).build()
    }

    /**
     * Authenticate against the existing Windows JARVIS server.
     * Its /login endpoint expects {"pin":"<one-time pairing key>"} and returns {"ok":true,"token":"..."}.
     */
    suspend fun authenticateOrPair(deviceId: String, pairingCode: String): Result<Pair<String, String>> = withContext(Dispatchers.IO) {
        val client = getOkHttpClient()
        val baseUrl = secureStorage.serverUrl.trimEnd('/')
        val payload = kotlinx.serialization.json.buildJsonObject {
            put("pin", JsonPrimitive(pairingCode.trim().uppercase()))
        }.toString()

        val request = Request.Builder()
            .url("$baseUrl/login")
            .post(payload.toRequestBody(jsonMediaType))
            .header("Accept", "application/json")
            .build()

        try {
            client.newCall(request).execute().use { response ->
                val body = response.body?.string().orEmpty()
                if (response.isSuccessful) {
                    val parsed = try { json.decodeFromString<PairResponse>(body) } catch (_: Exception) { null }
                    val token = parsed?.token ?: parsed?.session_token
                    val deviceToken = parsed?.device_token
                    if (parsed?.status == "error" || token.isNullOrBlank() || deviceToken.isNullOrBlank()) {
                        Result.failure(Exception("JARVIS did not return a persistent device token. Update the Windows dashboard/server.py first."))
                    } else {
                        Result.success(token to deviceToken)
                    }
                } else {
                    Result.failure(Exception("Server returned HTTP ${response.code}: $body"))
                }
            }
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    /**
     * Exchange the securely stored persistent device token for a fresh WebSocket session.
     * Returns InvalidDeviceTokenException if the server explicitly rejects the token (HTTP 401).
     */
    suspend fun deviceLogin(deviceToken: String): Result<String> = withContext(Dispatchers.IO) {
        val client = getOkHttpClient()
        val baseUrl = secureStorage.serverUrl.trimEnd('/')
        val payload = kotlinx.serialization.json.buildJsonObject {
            put("device_token", JsonPrimitive(deviceToken))
        }.toString()
        val request = Request.Builder()
            .url("$baseUrl/api/device-login")
            .post(payload.toRequestBody(jsonMediaType))
            .header("Accept", "application/json")
            .build()

        try {
            client.newCall(request).execute().use { response ->
                val body = response.body?.string().orEmpty()
                when {
                    response.isSuccessful -> {
                        val parsed = try { json.decodeFromString<PairResponse>(body) } catch (_: Exception) { null }
                        val token = parsed?.token ?: parsed?.session_token
                        if (parsed?.status == "error" || token.isNullOrBlank()) {
                            Result.failure(Exception("Unexpected automatic-login response from JARVIS"))
                        } else {
                            Result.success(token)
                        }
                    }
                    response.code == 401 -> {
                        Result.failure(
                            InvalidDeviceTokenException("Phone pairing was reset or expired. Please pair again.")
                        )
                    }
                    else -> {
                        Result.failure(Exception("Server unavailable (HTTP ${response.code}). Retrying..."))
                    }
                }
            }
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    /**
     * Wake up Windows JARVIS if it is currently sleeping in wake-word mode.
     */
    suspend fun wakeServer(): Result<Unit> = withContext(Dispatchers.IO) {
        val client = getOkHttpClient()
        val baseUrl = secureStorage.serverUrl.trimEnd('/')
        val request = Request.Builder()
            .url("$baseUrl/api/wake")
            .post("{}".toRequestBody(jsonMediaType))
            .apply {
                secureStorage.sessionToken?.let { header("Authorization", "Bearer $it") }
            }
            .build()

        try {
            client.newCall(request).execute().use { response ->
                when {
                    response.isSuccessful -> Result.success(Unit)
                    response.code == 401 -> Result.failure(UnauthorizedSessionException("Session expired"))
                    else -> Result.failure(Exception("HTTP ${response.code}"))
                }
            }
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    /**
     * Fallback command execution endpoint: /api/command
     * Returns empty string for simple {"ok": true} acks so raw JSON is never shown in chat.
     */
    suspend fun sendCommandViaRest(commandText: String): Result<String> = withContext(Dispatchers.IO) {
        val client = getOkHttpClient()
        val baseUrl = secureStorage.serverUrl.trimEnd('/')
        val url = "$baseUrl/api/command"

        val payload = kotlinx.serialization.json.buildJsonObject {
            put("text", JsonPrimitive(commandText))
        }.toString()

        val request = Request.Builder()
            .url(url)
            .post(payload.toRequestBody(jsonMediaType))
            .apply {
                secureStorage.sessionToken?.let { header("Authorization", "Bearer $it") }
            }
            .build()

        try {
            client.newCall(request).execute().use { response ->
                val body = response.body?.string().orEmpty()
                when {
                    response.isSuccessful -> {
                        val replyText = try {
                            val obj = json.parseToJsonElement(body).jsonObject
                            val reply = obj["response"]?.jsonPrimitive?.contentOrNull
                                ?: obj["message"]?.jsonPrimitive?.contentOrNull
                                ?: obj["text"]?.jsonPrimitive?.contentOrNull
                            reply?.trim().orEmpty()
                        } catch (_: Exception) {
                            ""
                        }
                        Result.success(replyText)
                    }
                    response.code == 401 -> {
                        Result.failure(UnauthorizedSessionException("Session expired"))
                    }
                    else -> {
                        Result.failure(Exception("HTTP ${response.code}: $body"))
                    }
                }
            }
        } catch (e: Exception) {
            Result.failure(e)
        }
    }
}
