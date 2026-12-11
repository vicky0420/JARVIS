package com.jarvis.mobile.network

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import com.jarvis.mobile.auth.SecureStorage
import com.jarvis.mobile.model.ConnectionState
import com.jarvis.mobile.model.JarvisResponseParser
import com.jarvis.mobile.model.ParsedServerMessage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableSharedFlow
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.SharedFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asSharedFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.serialization.json.JsonPrimitive
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import java.util.concurrent.TimeUnit
import kotlin.math.min
import kotlin.math.pow

data class IncomingSocketEvent(
    val message: ParsedServerMessage,
    val isReplayBurst: Boolean
)

class JarvisWebSocket(
    private val secureStorage: SecureStorage,
    private val context: Context? = null,
    private val onRefreshSession: (suspend () -> Result<Unit>)? = null,
    private val onPhoneRequest: (suspend (org.json.JSONObject) -> String?)? = null,
    private val coroutineScope: CoroutineScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
) {
    private val _connectionState = MutableStateFlow<ConnectionState>(ConnectionState.Disconnected)
    val connectionState: StateFlow<ConnectionState> = _connectionState.asStateFlow()

    private val _incomingEvents = MutableSharedFlow<IncomingSocketEvent>(replay = 0, extraBufferCapacity = 128)
    val incomingEvents: SharedFlow<IncomingSocketEvent> = _incomingEvents.asSharedFlow()

    @Volatile private var webSocket: WebSocket? = null
    private val socketLock = Any()
    @Volatile private var lastOpenedAtMs: Long = 0L
    @Volatile private var isManualDisconnect = false
    @Volatile private var pairingRejected = false

    private var connectJob: Job? = null
    private var reconnectJob: Job? = null
    private var reconnectAttempt = 0

    private var connectivityManager: ConnectivityManager? = null
    private var networkCallback: ConnectivityManager.NetworkCallback? = null

    init {
        registerNetworkMonitor()
    }

    /**
     * Converts HTTP/HTTPS base URL to WS/WSS format:
     * https://100.105.106.25:8000 -> wss://100.105.106.25:8000/ws
     * http://100.105.106.25:8000  -> ws://100.105.106.25:8000/ws
     */
    fun deriveWebSocketUrl(baseUrl: String): String {
        val trimmed = baseUrl.trim().trimEnd('/')
        val wsBase = when {
            trimmed.startsWith("https://", ignoreCase = true) ->
                "wss://" + trimmed.substring(8)
            trimmed.startsWith("http://", ignoreCase = true) ->
                "ws://" + trimmed.substring(7)
            trimmed.startsWith("wss://", ignoreCase = true) || trimmed.startsWith("ws://", ignoreCase = true) ->
                trimmed
            else ->
                "wss://$trimmed"
        }
        return "$wsBase/ws"
    }

    fun connect(forceRefresh: Boolean = false) {
        isManualDisconnect = false
        pairingRejected = false
        reconnectJob?.cancel()

        if (!forceRefresh && (_connectionState.value == ConnectionState.Connected ||
                    _connectionState.value == ConnectionState.Connecting)
        ) {
            return
        }

        connectJob?.cancel()
        connectJob = coroutineScope.launch {
            openConnection(forceRefresh = forceRefresh)
        }
    }

    fun reconnectWithFreshSession() {
        webSocket?.close(1000, "Refreshing connection")
        webSocket = null
        reconnectAttempt = 0
        connect(forceRefresh = true)
    }

    private suspend fun openConnection(forceRefresh: Boolean) {
        if (isManualDisconnect) return

        _connectionState.value = ConnectionState.Connecting

        val hasDeviceToken = !secureStorage.deviceToken.isNullOrBlank()
        if ((forceRefresh || secureStorage.sessionToken.isNullOrBlank()) && onRefreshSession != null && hasDeviceToken) {
            val refreshResult = onRefreshSession.invoke()
            if (refreshResult.isFailure) {
                val err = refreshResult.exceptionOrNull()
                if (err is InvalidDeviceTokenException) {
                    pairingRejected = true
                    _connectionState.value = ConnectionState.Error(
                        err.message ?: "Pairing expired. Please pair this phone again.",
                        err
                    )
                    return
                }
                _connectionState.value = ConnectionState.Error(
                    err?.localizedMessage ?: "Waiting for Windows JARVIS...",
                    err
                )
                scheduleReconnect()
                return
            }
        }

        val token = secureStorage.sessionToken
        if (token.isNullOrBlank()) {
            _connectionState.value = ConnectionState.Error("Not paired yet. Tap the key icon to pair.", null)
            return
        }

        val baseWsUrl = deriveWebSocketUrl(secureStorage.serverUrl)
        val wsUrl = "$baseWsUrl?token=${java.net.URLEncoder.encode(token, "UTF-8")}"

        val okHttpClient = OkHttpClient.Builder()
            .pingInterval(15, TimeUnit.SECONDS)
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(0, TimeUnit.MILLISECONDS) // Indefinite for WebSocket stream
            .apply {
                DevSslSocketFactory.applyDevTrustAllIfAllowed(
                    this,
                    secureStorage.allowSelfSignedCertificates,
                    context
                )
            }
            .build()

        val request = Request.Builder().url(wsUrl).build()

        // Close any stale socket before opening a new one
        synchronized(socketLock) {
            webSocket?.cancel()
            webSocket = okHttpClient.newWebSocket(request, object : WebSocketListener() {
                override fun onOpen(ws: WebSocket, response: Response) {
                    if (synchronized(socketLock) { ws !== webSocket }) return
                    reconnectAttempt = 0
                    lastOpenedAtMs = System.currentTimeMillis()
                    val helloPayload = org.json.JSONObject().apply {
                        put("type", "client_hello")
                        put("client", "android_app")
                        put("capabilities", org.json.JSONArray(listOf("status", "control")))
                    }.toString()
                    ws.send(helloPayload)
                    _connectionState.value = ConnectionState.Connected
                }

                override fun onMessage(ws: WebSocket, text: String) {
                    if (synchronized(socketLock) { ws !== webSocket }) return
                    val trimmed = text.trimStart()
                    if (trimmed.startsWith("{")) {
                        try {
                            val obj = org.json.JSONObject(text)
                            if (obj.optString("type") == "phone_request") {
                                val handler = onPhoneRequest
                                coroutineScope.launch {
                                    val replyJson = handler?.invoke(obj)
                                    if (!replyJson.isNullOrBlank()) {
                                        synchronized(socketLock) {
                                            if (ws === webSocket) {
                                                ws.send(replyJson)
                                            }
                                        }
                                    }
                                }
                                return
                            }
                        } catch (_: Exception) {
                        }
                    }
                    val parsed = JarvisResponseParser.parseMessage(text) ?: return
                    val inReplayWindow = (System.currentTimeMillis() - lastOpenedAtMs) <= 1500L
                    coroutineScope.launch {
                        _incomingEvents.emit(IncomingSocketEvent(parsed, inReplayWindow))
                    }
                }

                override fun onClosing(ws: WebSocket, code: Int, reason: String) {
                    ws.close(1000, null)
                }

                override fun onClosed(ws: WebSocket, code: Int, reason: String) {
                    synchronized(socketLock) {
                        if (ws !== webSocket) return
                        webSocket = null
                    }
                    _connectionState.value = ConnectionState.Disconnected
                    if (!isManualDisconnect && !pairingRejected) {
                        scheduleReconnect()
                    }
                }

                override fun onFailure(ws: WebSocket, t: Throwable, response: Response?) {
                    synchronized(socketLock) {
                        if (ws !== webSocket) return
                        webSocket = null
                    }
                    _connectionState.value = ConnectionState.Error(t.localizedMessage ?: "Connection lost", t)
                    if (!isManualDisconnect && !pairingRejected) {
                        scheduleReconnect()
                    }
                }
            })
        }
    }

    fun disconnect() {
        isManualDisconnect = true
        connectJob?.cancel()
        reconnectJob?.cancel()
        webSocket?.close(1000, "User initiated disconnect")
        webSocket = null
        _connectionState.value = ConnectionState.Disconnected
    }

    fun sendMessage(text: String): Boolean {
        val socket = webSocket ?: return false
        if (_connectionState.value != ConnectionState.Connected) return false

        // Existing Windows server expects {"type":"command","text":"..."}.
        val payload = kotlinx.serialization.json.buildJsonObject {
            put("type", JsonPrimitive("command"))
            put("text", JsonPrimitive(text.trim()))
        }.toString()
        return socket.send(payload)
    }

    fun sendRawJson(jsonText: String): Boolean {
        val socket = synchronized(socketLock) { webSocket } ?: return false
        if (_connectionState.value != ConnectionState.Connected) return false
        return socket.send(jsonText)
    }

    private fun scheduleReconnect() {
        if (isManualDisconnect || pairingRejected) return
        if (reconnectJob?.isActive == true) return

        reconnectJob = coroutineScope.launch {
            reconnectAttempt++
            // Smooth backoff: 2s, 4s, 8s, 15s (capped at 15s so PC restarts recover quickly)
            val backoffSeconds = min(15.0, 2.0.pow(reconnectAttempt.toDouble())).toLong()
            val delayMs = backoffSeconds * 1000L

            _connectionState.value = ConnectionState.Reconnecting(reconnectAttempt, delayMs)
            delay(delayMs)

            if (!isManualDisconnect && !pairingRejected) {
                // Always refresh the temporary session token on reconnect so PC/JARVIS restarts
                // recover automatically without requiring the user to reopen the app.
                openConnection(forceRefresh = true)
            }
        }
    }

    private fun registerNetworkMonitor() {
        val appCtx = context?.applicationContext ?: return
        try {
            val cm = appCtx.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager ?: return
            val cb = object : ConnectivityManager.NetworkCallback() {
                override fun onAvailable(network: Network) {
                    triggerQuickReconnectIfNeeded()
                }

                override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) {
                    if (caps.hasCapability(NetworkCapabilities.NET_CAPABILITY_INTERNET) ||
                        caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)
                    ) {
                        triggerQuickReconnectIfNeeded()
                    }
                }
            }
            cm.registerDefaultNetworkCallback(cb)
            connectivityManager = cm
            networkCallback = cb
        } catch (_: Exception) {
            // Best-effort network monitor
        }
    }

    private fun triggerQuickReconnectIfNeeded() {
        if (isManualDisconnect || pairingRejected) return
        val state = _connectionState.value
        if (state is ConnectionState.Connected || state is ConnectionState.Connecting) return
        if (secureStorage.deviceToken.isNullOrBlank() && secureStorage.sessionToken.isNullOrBlank()) return

        reconnectAttempt = 0
        connect(forceRefresh = true)
    }

    fun shutdown() {
        disconnect()
        val cm = connectivityManager
        val cb = networkCallback
        if (cm != null && cb != null) {
            try {
                cm.unregisterNetworkCallback(cb)
            } catch (_: Exception) {
            }
        }
        connectivityManager = null
        networkCallback = null
    }
}
