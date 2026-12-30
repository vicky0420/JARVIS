package com.jarvis.mobile.network

import android.content.ContentResolver
import android.content.Context
import android.net.Uri
import android.provider.OpenableColumns
import com.jarvis.mobile.auth.SecureStorage
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import kotlinx.serialization.Serializable
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.contentOrNull
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import okhttp3.MediaType
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.MediaType.Companion.toMediaTypeOrNull
import okhttp3.MultipartBody
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody
import okhttp3.RequestBody.Companion.toRequestBody
import okio.BufferedSink
import okio.source
import java.net.URI
import java.util.concurrent.TimeUnit
import javax.net.ssl.SSLException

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

data class WakePcResult(
    val alreadyRunning: Boolean,
    val launched: Boolean,
    val message: String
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
     * Wake or launch Windows JARVIS via the background jarvis_listener.py bridge (port 8766)
     * when main.py is closed. Authenticated via paired device_token.
     */
    suspend fun wakePcListener(port: Int = 8766): Result<WakePcResult> = withContext(Dispatchers.IO) {
        val deviceToken = secureStorage.deviceToken?.trim().orEmpty()
        if (deviceToken.isBlank()) {
            return@withContext Result.failure(
                InvalidDeviceTokenException("Phone is not paired yet. Pair with JARVIS first.")
            )
        }

        val rawUrl = secureStorage.serverUrl.trim()
        val parsed = try {
            URI(if ("://" in rawUrl) rawUrl else "https://$rawUrl")
        } catch (e: Exception) {
            return@withContext Result.failure(Exception("Invalid server URL: ${e.message}"))
        }
        val host = parsed.host?.takeIf { it.isNotBlank() }
            ?: return@withContext Result.failure(Exception("Server host is missing in Settings."))
        val primaryScheme = parsed.scheme?.lowercase()?.takeIf { it == "http" || it == "https" } ?: "https"

        val client = getOkHttpClient().newBuilder()
            .connectTimeout(6, TimeUnit.SECONDS)
            .readTimeout(10, TimeUnit.SECONDS)
            .build()

        val payload = kotlinx.serialization.json.buildJsonObject {
            put("device_token", JsonPrimitive(deviceToken))
        }.toString()

        fun sendOnce(scheme: String): okhttp3.Response {
            val req = Request.Builder()
                .url("$scheme://$host:$port/wake")
                .post(payload.toRequestBody(jsonMediaType))
                .header("Authorization", "Bearer $deviceToken")
                .header("Accept", "application/json")
                .build()
            return client.newCall(req).execute()
        }

        try {
            val response = try {
                sendOnce(primaryScheme)
            } catch (sslErr: SSLException) {
                if (primaryScheme == "https") sendOnce("http") else throw sslErr
            }

            response.use { resp ->
                val body = resp.body?.string().orEmpty()
                if (resp.code == 401) {
                    return@withContext Result.failure(
                        InvalidDeviceTokenException("Pairing rejected by PC wake listener. Please pair again.")
                    )
                }
                if (!resp.isSuccessful) {
                    return@withContext Result.failure(Exception("Wake bridge returned HTTP ${resp.code}: $body"))
                }
                val obj = try { json.parseToJsonElement(body).jsonObject } catch (_: Exception) { null }
                val alreadyRunning = obj?.get("already_running")?.jsonPrimitive?.contentOrNull?.toBooleanStrictOrNull() ?: false
                val launched = obj?.get("launched")?.jsonPrimitive?.contentOrNull?.toBooleanStrictOrNull() ?: false
                val message = obj?.get("message")?.jsonPrimitive?.contentOrNull?.trim().orEmpty()
                    .ifBlank { if (alreadyRunning) "JARVIS is already running." else "Wake signal sent to PC." }
                Result.success(WakePcResult(alreadyRunning = alreadyRunning, launched = launched, message = message))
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

    data class UploadedFileResult(
        val name: String,
        val size: Long,
        val savedTo: String
    )

    suspend fun uploadUriToPc(
        contentResolver: ContentResolver,
        uri: Uri,
        filenameHint: String? = null,
        onRefreshSession: (suspend () -> Boolean)? = null
    ): Result<UploadedFileResult> = withContext(Dispatchers.IO) {
        val maxBytes = 150L * 1024L * 1024L
        var resolvedName = filenameHint?.takeIf { it.isNotBlank() } ?: ""
        var resolvedSize = -1L

        try {
            contentResolver.query(
                uri,
                arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE),
                null,
                null,
                null
            )?.use { cursor ->
                if (cursor.moveToFirst()) {
                    val nameIdx = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                    val sizeIdx = cursor.getColumnIndex(OpenableColumns.SIZE)
                    if (nameIdx >= 0 && resolvedName.isBlank()) {
                        resolvedName = cursor.getString(nameIdx)?.trim().orEmpty()
                    }
                    if (sizeIdx >= 0 && !cursor.isNull(sizeIdx)) {
                        resolvedSize = cursor.getLong(sizeIdx)
                    }
                }
            }
        } catch (_: Exception) {
        }

        val mime = contentResolver.getType(uri) ?: "application/octet-stream"
        if (resolvedName.isBlank()) {
            val ext = android.webkit.MimeTypeMap.getSingleton().getExtensionFromMimeType(mime)
            resolvedName = "jarvis_upload_${System.currentTimeMillis()}" +
                if (!ext.isNullOrBlank()) ".$ext" else ""
        }
        if (resolvedSize > maxBytes) {
            return@withContext Result.failure(
                Exception("File is too large (${resolvedSize / (1024 * 1024)} MB). Max is 150 MB.")
            )
        }

        val uploadClient = getOkHttpClient().newBuilder()
            .writeTimeout(120, TimeUnit.SECONDS)
            .readTimeout(120, TimeUnit.SECONDS)
            .build()
        val baseUrl = secureStorage.serverUrl.trimEnd('/')
        val url = "$baseUrl/api/upload"
        val partMediaType: MediaType = mime.toMediaTypeOrNull() ?: "application/octet-stream".toMediaType()

        suspend fun executeOnce(): okhttp3.Response {
            val fileBody = object : RequestBody() {
                override fun contentType(): MediaType = partMediaType
                override fun contentLength(): Long = if (resolvedSize >= 0L) resolvedSize else -1L
                override fun writeTo(sink: BufferedSink) {
                    contentResolver.openInputStream(uri)?.use { stream ->
                        stream.source().use { src ->
                            sink.writeAll(src)
                        }
                    } ?: throw java.io.IOException("Could not open selected file.")
                }
            }
            val multipart = MultipartBody.Builder()
                .setType(MultipartBody.FORM)
                .addFormDataPart("file", resolvedName, fileBody)
                .build()
            val reqBuilder = Request.Builder()
                .url(url)
                .post(multipart)
            secureStorage.sessionToken?.let { reqBuilder.header("Authorization", "Bearer $it") }
            return uploadClient.newCall(reqBuilder.build()).execute()
        }

        try {
            var response = executeOnce()
            if (response.code == 401 && onRefreshSession != null) {
                response.close()
                if (onRefreshSession.invoke()) {
                    response = executeOnce()
                } else {
                    return@withContext Result.failure(UnauthorizedSessionException("Session expired"))
                }
            }
            response.use { resp ->
                val body = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) {
                    if (resp.code == 401) {
                        return@withContext Result.failure(UnauthorizedSessionException("Session expired"))
                    }
                    return@withContext Result.failure(Exception("HTTP ${resp.code}: $body"))
                }
                val obj = try {
                    json.parseToJsonElement(body).jsonObject
                } catch (_: Exception) {
                    null
                }
                val finalName = obj?.get("name")?.jsonPrimitive?.contentOrNull?.takeIf { it.isNotBlank() } ?: resolvedName
                val finalSize = obj?.get("size")?.jsonPrimitive?.contentOrNull?.toLongOrNull() ?: resolvedSize.coerceAtLeast(0L)
                val savedTo = obj?.get("saved_to")?.jsonPrimitive?.contentOrNull.orEmpty()
                Result.success(UploadedFileResult(finalName, finalSize, savedTo))
            }
        } catch (e: Exception) {
            Result.failure(e)
        }
    }

    suspend fun uploadBytesToPc(
        bytes: ByteArray,
        filename: String,
        mimeType: String = "image/jpeg",
        onRefreshSession: (suspend () -> Boolean)? = null
    ): Result<UploadedFileResult> = withContext(Dispatchers.IO) {
        val uploadClient = getOkHttpClient().newBuilder()
            .writeTimeout(120, TimeUnit.SECONDS)
            .readTimeout(120, TimeUnit.SECONDS)
            .build()
        val baseUrl = secureStorage.serverUrl.trimEnd('/')
        val url = "$baseUrl/api/upload"
        val partMediaType: MediaType = mimeType.toMediaTypeOrNull() ?: "application/octet-stream".toMediaType()

        suspend fun executeOnce(): okhttp3.Response {
            val fileBody = bytes.toRequestBody(partMediaType)
            val multipart = MultipartBody.Builder()
                .setType(MultipartBody.FORM)
                .addFormDataPart("file", filename, fileBody)
                .build()
            val reqBuilder = Request.Builder()
                .url(url)
                .post(multipart)
            secureStorage.sessionToken?.let { reqBuilder.header("Authorization", "Bearer $it") }
            return uploadClient.newCall(reqBuilder.build()).execute()
        }

        try {
            var response = executeOnce()
            if (response.code == 401 && onRefreshSession != null) {
                response.close()
                if (onRefreshSession.invoke()) {
                    response = executeOnce()
                } else {
                    return@withContext Result.failure(UnauthorizedSessionException("Session expired"))
                }
            }
            response.use { resp ->
                val body = resp.body?.string().orEmpty()
                if (!resp.isSuccessful) {
                    if (resp.code == 401) {
                        return@withContext Result.failure(UnauthorizedSessionException("Session expired"))
                    }
                    return@withContext Result.failure(Exception("HTTP ${resp.code}: $body"))
                }
                val obj = try {
                    json.parseToJsonElement(body).jsonObject
                } catch (_: Exception) {
                    null
                }
                val finalName = obj?.get("name")?.jsonPrimitive?.contentOrNull?.takeIf { it.isNotBlank() } ?: filename
                val finalSize = obj?.get("size")?.jsonPrimitive?.contentOrNull?.toLongOrNull() ?: bytes.size.toLong()
                val savedTo = obj?.get("saved_to")?.jsonPrimitive?.contentOrNull.orEmpty()
                Result.success(UploadedFileResult(finalName, finalSize, savedTo))
            }
        } catch (e: Exception) {
            Result.failure(e)
        }
    }
}
