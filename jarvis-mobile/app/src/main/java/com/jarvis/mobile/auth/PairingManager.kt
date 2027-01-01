package com.jarvis.mobile.auth

import com.jarvis.mobile.network.InvalidDeviceTokenException
import com.jarvis.mobile.network.JarvisApi
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

sealed class PairingState {
    object Unpaired : PairingState()
    object InProgress : PairingState()
    data class Paired(val deviceId: String) : PairingState()
    data class Error(val message: String) : PairingState()
}

/**
 * Manages device pairing with the existing Windows JARVIS assistant.
 * Employs SecureStorage for sensitive token handling.
 */
class PairingManager(
    private val secureStorage: SecureStorage,
    private val api: JarvisApi
) {
    private val refreshMutex = Mutex()

    private val _pairingState = MutableStateFlow<PairingState>(
        if (secureStorage.deviceToken.isNullOrBlank()) PairingState.Unpaired
        else PairingState.Paired(secureStorage.deviceId)
    )
    val pairingState: StateFlow<PairingState> = _pairingState.asStateFlow()

    suspend fun pairWithServer(pairingCode: String): Result<String> {
        _pairingState.value = PairingState.InProgress
        val cleanCode = pairingCode.trim()

        return try {
            val result = api.authenticateOrPair(
                deviceId = secureStorage.deviceId,
                pairingCode = cleanCode
            )

            result.fold(
                onSuccess = { credentials ->
                    val (token, deviceToken) = credentials
                    secureStorage.sessionToken = token
                    secureStorage.deviceToken = deviceToken
                    // The passkey is one-time; do not store it after pairing.
                    secureStorage.pairingCode = null
                    _pairingState.value = PairingState.Paired(secureStorage.deviceId)
                    Result.success(token)
                },
                onFailure = { error ->
                    _pairingState.value = PairingState.Error(error.localizedMessage ?: "Pairing failed")
                    Result.failure(error)
                }
            )
        } catch (e: Exception) {
            _pairingState.value = PairingState.Error(e.localizedMessage ?: "Unknown pairing exception")
            Result.failure(e)
        }
    }

    /** Obtain a fresh session using the saved device token; serialized so concurrent reconnects share one login. */
    suspend fun refreshSession(): Result<Unit> = refreshMutex.withLock {
        val deviceToken = secureStorage.deviceToken
        if (deviceToken.isNullOrBlank()) {
            _pairingState.value = PairingState.Unpaired
            return Result.failure(InvalidDeviceTokenException("This phone is not paired yet."))
        }
        return api.deviceLogin(deviceToken).fold(
            onSuccess = { token ->
                secureStorage.sessionToken = token
                _pairingState.value = PairingState.Paired(secureStorage.deviceId)
                Result.success(Unit)
            },
            onFailure = { err ->
                if (err is InvalidDeviceTokenException) {
                    _pairingState.value = PairingState.Error(err.message ?: "Pairing invalid")
                }
                Result.failure(err)
            }
        )
    }

    fun unpair() {
        secureStorage.clearCredentials()
        _pairingState.value = PairingState.Unpaired
    }

    fun isPaired(): Boolean = !secureStorage.deviceToken.isNullOrBlank()

    /**
     * Parse either a JSON QR pairing payload (`{"ip","port","token","user_id","display_name"}`)
     * or an `/auto-login` URL containing query params (`user_id`, `display_name`, `key`).
     * Saves the synced PC user profile cleanly so mobile onboarding requires no separate login.
     */
    fun applyQrPairingPayload(raw: String): String? {
        val text = raw.trim()
        if (text.isBlank()) return null
        return try {
            if (text.startsWith("{")) {
                val obj = org.json.JSONObject(text)
                val tsIp = obj.optString("tailscale_ip").trim()
                val ip = tsIp.ifBlank { obj.optString("ip").trim() }
                val port = obj.optInt("port", 8000)
                if (ip.isNotBlank()) {
                    secureStorage.serverUrl = "https://$ip:$port"
                }
                val uid = obj.optString("user_id").trim()
                val name = obj.optString("display_name").trim()
                if (uid.isNotBlank()) secureStorage.userId = uid
                if (name.isNotBlank()) secureStorage.userDisplayName = name
                obj.optString("token").trim().ifBlank { null }
            } else {
                val uri = android.net.Uri.parse(text)
                if (uri.scheme == "http" || uri.scheme == "https") {
                    val uriHost = uri.host.orEmpty()
                    val tsIp = uri.getQueryParameter("tailscale_ip")?.trim().orEmpty()
                    // Preserve trusted Tailscale Serve *.ts.net HTTPS hostname when present
                    val isTsNet = uriHost.endsWith(".ts.net", ignoreCase = true)
                    val host = if (isTsNet) uriHost else tsIp.ifBlank { uriHost }
                    if (host.isNotBlank()) {
                        val portPart = if (isTsNet && uri.port <= 0) "" else ":${if (uri.port > 0) uri.port else 8000}"
                        secureStorage.serverUrl = "${uri.scheme}://$host$portPart"
                    }
                    uri.getQueryParameter("user_id")?.takeIf { it.isNotBlank() }?.let {
                        secureStorage.userId = it
                    }
                    uri.getQueryParameter("display_name")?.takeIf { it.isNotBlank() }?.let {
                        secureStorage.userDisplayName = it
                    }
                    uri.getQueryParameter("key")?.takeIf { it.isNotBlank() }
                } else {
                    null
                }
            }
        } catch (_: Exception) {
            null
        }
    }
}
