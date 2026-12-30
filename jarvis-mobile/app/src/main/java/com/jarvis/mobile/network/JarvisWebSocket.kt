package com.jarvis.mobile.network

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import com.jarvis.mobile.auth.SecureStorage
import com.jarvis.mobile.model.ConnectionState
import com.jarvis.mobile.model.JarvisResponseParser
import com.jarvis.mobile.model.MessageSender
import com.jarvis.mobile.model.ParsedServerMessage
import com.jarvis.mobile.model.PcLockState
import com.jarvis.mobile.model.PcPowerState
import com.jarvis.mobile.model.PcStatus
import com.jarvis.mobile.model.PcTelemetry
import com.jarvis.mobile.model.QuotaMetric
import com.jarvis.mobile.model.QuotaStatus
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

data class LensServerEvent(
    val status: String,
    val text: String = "",
    val error: String? = null,
    val spoken: Boolean = false,
    val mode: String = "snap",
    val frameId: String = ""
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

    private val _pcTelemetry = MutableStateFlow<PcTelemetry?>(null)
    val pcTelemetry: StateFlow<PcTelemetry?> = _pcTelemetry.asStateFlow()

    private val _pcStatus = MutableStateFlow(PcStatus())
    val pcStatus: StateFlow<PcStatus> = _pcStatus.asStateFlow()

    private val _quotaStatus = MutableStateFlow(QuotaStatus())
    val quotaStatus: StateFlow<QuotaStatus> = _quotaStatus.asStateFlow()

    private val _isJarvisAwake = MutableStateFlow(false)
    val isJarvisAwake: StateFlow<Boolean> = _isJarvisAwake.asStateFlow()

    private val _isJarvisMuted = MutableStateFlow(false)
    val isJarvisMuted: StateFlow<Boolean> = _isJarvisMuted.asStateFlow()

    private val _remoteClipboard = MutableSharedFlow<Pair<String, String>>(replay = 0, extraBufferCapacity = 16)
    val remoteClipboard: SharedFlow<Pair<String, String>> = _remoteClipboard.asSharedFlow()

    private val _pcScreenFrame = MutableStateFlow<ByteArray?>(null)
    val pcScreenFrame: StateFlow<ByteArray?> = _pcScreenFrame.asStateFlow()

    private val _pcViewerRequested = MutableStateFlow(false)
    val pcViewerRequested: StateFlow<Boolean> = _pcViewerRequested.asStateFlow()

    private val _mobileStreamCmd = MutableSharedFlow<String>(replay = 0, extraBufferCapacity = 8)
    val mobileStreamCmd: SharedFlow<String> = _mobileStreamCmd.asSharedFlow()

    private val _mobileInputEvents = MutableSharedFlow<org.json.JSONObject>(replay = 0, extraBufferCapacity = 64)
    val mobileInputEvents: SharedFlow<org.json.JSONObject> = _mobileInputEvents.asSharedFlow()

    private val _lensEvents = MutableSharedFlow<LensServerEvent>(replay = 0, extraBufferCapacity = 32)
    val lensEvents: SharedFlow<LensServerEvent> = _lensEvents.asSharedFlow()

    @Volatile private var webSocket: WebSocket? = null
    private val socketLock = Any()
    @Volatile private var lastOpenedAtMs: Long = 0L
    @Volatile private var isManualDisconnect = false
    @Volatile private var pairingRejected = false

    private var connectJob: Job? = null
    private var reconnectJob: Job? = null
    private var heartbeatTimeoutJob: Job? = null
    private var quotaCountdownJob: Job? = null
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
                            val msgType = obj.optString("type")
                            if (msgType == "pc_telemetry") {
                                fun optFloatOrNull(key: String): Float? =
                                    if (obj.has(key) && !obj.isNull(key)) obj.optDouble(key).toFloat() else null
                                fun optIntOrNull(key: String): Int? =
                                    if (obj.has(key) && !obj.isNull(key)) obj.optInt(key) else null
                                _pcTelemetry.value = PcTelemetry(
                                    cpuPercent = optFloatOrNull("cpu_percent"),
                                    gpuPercent = optFloatOrNull("gpu_percent"),
                                    ramPercent = optFloatOrNull("ram_percent"),
                                    ramUsedGb = optFloatOrNull("ram_used_gb"),
                                    ramTotalGb = optFloatOrNull("ram_total_gb"),
                                    tempC = optFloatOrNull("temp_c"),
                                    tempSource = obj.optString("temp_source", ""),
                                    vramUsedMb = optIntOrNull("vram_used_mb"),
                                    vramTotalMb = optIntOrNull("vram_total_mb"),
                                    updatedAtMs = System.currentTimeMillis()
                                )
                                return
                            }
                            if (msgType == "pc_status") {
                                applyPcStatusJson(obj)
                                return
                            }
                            if (msgType == "pc_screen_frame") {
                                val b64 = obj.optString("data", "")
                                if (b64.isNotEmpty()) {
                                    try {
                                        _pcScreenFrame.value = android.util.Base64.decode(b64, android.util.Base64.DEFAULT)
                                        if (!_pcViewerRequested.value) {
                                            _pcViewerRequested.value = true
                                        }
                                    } catch (_: Exception) {
                                    }
                                }
                                return
                            }
                            if (msgType == "screen_cmd") {
                                val cmd = obj.optString("command", "").trim().lowercase()
                                when (cmd) {
                                    "open_pc_viewer" -> _pcViewerRequested.value = true
                                    "close_pc_viewer" -> {
                                        _pcViewerRequested.value = false
                                        _pcScreenFrame.value = null
                                    }
                                    "start_mobile_stream", "stop_mobile_stream" -> {
                                        coroutineScope.launch { _mobileStreamCmd.emit(cmd) }
                                    }
                                }
                                return
                            }
                            if (msgType == "mobile_input") {
                                coroutineScope.launch { _mobileInputEvents.emit(obj) }
                                return
                            }
                            if (msgType == "clipboard_sync" && obj.optString("source") == "pc") {
                                val text = obj.optString("text", "")
                                val hash = obj.optString("hash", "")
                                if (text.isNotEmpty()) {
                                    coroutineScope.launch {
                                        _remoteClipboard.emit(text to hash)
                                    }
                                }
                                return
                            }
                            if (msgType == "mute_state") {
                                _isJarvisMuted.value = obj.optBoolean("muted", false)
                                return
                            }
                            if (msgType == "status") {
                                val st = obj.optString("state", "").trim().lowercase()
                                _isJarvisAwake.value = (st == "active")
                                if (obj.has("muted")) {
                                    _isJarvisMuted.value = obj.optBoolean("muted", false)
                                }
                                obj.optJSONObject("quota")?.let { applyQuotaJson(it) }
                                return
                            }
                            if (msgType == "lens_result") {
                                val evt = LensServerEvent(
                                    status = obj.optString("status", "done").trim().lowercase(),
                                    text = obj.optString("text", "").trim(),
                                    error = if (obj.has("error") && !obj.isNull("error")) obj.optString("error").trim() else null,
                                    spoken = obj.optBoolean("spoken", false),
                                    mode = obj.optString("mode", "snap").trim().lowercase(),
                                    frameId = obj.optString("frame_id", "").trim()
                                )
                                coroutineScope.launch {
                                    _lensEvents.emit(evt)
                                }
                                return
                            }
                            if (msgType == "pc_command_result") {
                                obj.optJSONObject("status")?.let { applyPcStatusJson(it) }
                                val ok = obj.optBoolean("ok", true)
                                val errText = obj.optString("error", "").trim()
                                if (!ok && errText.isNotEmpty()) {
                                    coroutineScope.launch {
                                        _incomingEvents.emit(
                                            IncomingSocketEvent(
                                                ParsedServerMessage(MessageSender.SYSTEM, errText),
                                                isReplayBurst = false
                                            )
                                        )
                                    }
                                }
                                return
                            }
                            if (msgType == "phone_request") {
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
                    markPcSleeping()
                    _isJarvisAwake.value = false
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
                    markPcSleeping()
                    _isJarvisAwake.value = false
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
        markPcSleeping()
        _isJarvisAwake.value = false
        webSocket?.close(1000, "User initiated disconnect")
        webSocket = null
        _connectionState.value = ConnectionState.Disconnected
    }

    fun sendPcCommand(command: String): Boolean {
        val payload = org.json.JSONObject().apply {
            put("command", command)
        }.toString()
        return sendRawJson(payload)
    }

    fun sendMuteState(muted: Boolean): Boolean {
        _isJarvisMuted.value = muted
        val payload = org.json.JSONObject().apply {
            put("command", "jarvis_mute")
            put("muted", muted)
        }.toString()
        return sendRawJson(payload)
    }

    fun sendClipboardSync(text: String, hash: String): Boolean {
        val payload = org.json.JSONObject().apply {
            put("command", "clipboard_sync")
            put("text", text)
            put("hash", hash)
            put("source", "mobile")
        }.toString()
        return sendRawJson(payload)
    }

    fun sendMobileScreenFrame(base64Jpeg: String): Boolean {
        val payload = org.json.JSONObject().apply {
            put("type", "mobile_screen_frame")
            put("data", base64Jpeg)
        }.toString()
        return sendRawJson(payload)
    }

    fun sendPcInput(
        action: String,
        x: Float = 0f,
        y: Float = 0f,
        x2: Float = 0f,
        y2: Float = 0f,
        dy: Float = 0f,
        text: String = "",
        key: String = ""
    ): Boolean {
        val payload = org.json.JSONObject().apply {
            put("type", "pc_input")
            put("action", action)
            put("x", x.toDouble())
            put("y", y.toDouble())
            put("x2", x2.toDouble())
            put("y2", y2.toDouble())
            put("dy", dy.toDouble())
            if (text.isNotEmpty()) put("text", text)
            if (key.isNotEmpty()) put("key", key)
        }.toString()
        return sendRawJson(payload)
    }

    fun requestStartPcStream(): Boolean = sendPcCommand("start_pc_stream")

    fun requestStopPcStream(): Boolean {
        _pcViewerRequested.value = false
        _pcScreenFrame.value = null
        return sendPcCommand("stop_pc_stream")
    }

    fun sendLensFrame(
        jpegBytes: ByteArray,
        mode: String,
        prompt: String = "",
        frameId: String = ""
    ): Boolean {
        val b64 = android.util.Base64.encodeToString(jpegBytes, android.util.Base64.NO_WRAP)
        val payload = org.json.JSONObject().apply {
            put("type", "lens_frame")
            put("mode", mode)
            put("mime_type", "image/jpeg")
            put("data", b64)
            if (prompt.isNotBlank()) put("prompt", prompt)
            if (frameId.isNotBlank()) put("frame_id", frameId)
        }.toString()
        return sendRawJson(payload)
    }

    private fun applyPcStatusJson(obj: org.json.JSONObject) {
        val powerRaw = obj.optString("power", "online").trim().lowercase()
        val lockRaw = obj.optString("lock_state", "unlocked").trim().lowercase()
        val power = if (powerRaw == "online") PcPowerState.ONLINE else PcPowerState.SLEEPING
        val lockState = when {
            power != PcPowerState.ONLINE -> PcLockState.STANDBY
            lockRaw == "locked" -> PcLockState.LOCKED
            lockRaw == "unlocked" -> PcLockState.UNLOCKED
            else -> PcLockState.STANDBY
        }
        val now = System.currentTimeMillis()
        val parsedQuota = obj.optJSONObject("quota")?.let { parseQuotaJson(it, now) }
        if (parsedQuota != null) {
            applyParsedQuota(parsedQuota)
        }
        _pcStatus.value = PcStatus(
            power = power,
            lockState = lockState,
            lastHeartbeatMs = now,
            quota = parsedQuota ?: _quotaStatus.value
        )
        if (power == PcPowerState.ONLINE) {
            resetPcHeartbeatWatchdog()
        } else {
            heartbeatTimeoutJob?.cancel()
        }
    }

    private fun applyQuotaJson(qObj: org.json.JSONObject) {
        val parsed = parseQuotaJson(qObj, System.currentTimeMillis())
        applyParsedQuota(parsed)
    }

    private fun parseQuotaJson(qObj: org.json.JSONObject, nowMs: Long): QuotaStatus {
        fun parseMetric(key: String): QuotaMetric {
            val m = qObj.optJSONObject(key)
            val used = m?.optInt("used", 0) ?: 0
            val limit = if (m != null && m.has("limit") && !m.isNull("limit")) m.optInt("limit") else null
            return QuotaMetric(used = used, limit = limit)
        }
        fun optNullableString(key: String): String? {
            if (!qObj.has(key) || qObj.isNull(key)) return null
            val raw = qObj.optString(key, "").trim()
            return if (raw.isEmpty() || raw.equals("null", ignoreCase = true)) null else raw
        }
        return QuotaStatus(
            model = qObj.optString("model", "gemini-3.5-flash-lite").ifBlank { "gemini-3.5-flash-lite" },
            rpm = parseMetric("rpm"),
            tpm = parseMetric("tpm"),
            rpd = parseMetric("rpd"),
            usagePercent = qObj.optInt("usage_percent", 0),
            warningTriggered = qObj.optBoolean("warning_triggered", false),
            warningMessage = optNullableString("warning_message"),
            paused = qObj.optBoolean("paused", false),
            pauseReason = optNullableString("pause_reason"),
            retryAfterSec = qObj.optInt("retry_after_sec", 0).coerceAtLeast(0),
            updatedAtMs = nowMs
        )
    }

    private fun applyParsedQuota(q: QuotaStatus) {
        _quotaStatus.value = q
        quotaCountdownJob?.cancel()
        if (q.paused && q.retryAfterSec > 0) {
            quotaCountdownJob = coroutineScope.launch {
                while (true) {
                    delay(1000L)
                    val cur = _quotaStatus.value
                    if (!cur.paused || cur.retryAfterSec <= 0) break
                    val nextSec = cur.retryAfterSec - 1
                    _quotaStatus.value = if (nextSec <= 0) {
                        cur.copy(
                            paused = false,
                            pauseReason = null,
                            retryAfterSec = 0
                        )
                    } else {
                        cur.copy(retryAfterSec = nextSec)
                    }
                }
            }
        }
    }

    private fun resetPcHeartbeatWatchdog() {
        heartbeatTimeoutJob?.cancel()
        heartbeatTimeoutJob = coroutineScope.launch {
            delay(15_000L)
            val cur = _pcStatus.value
            if (cur.power != PcPowerState.SLEEPING) {
                _pcStatus.value = PcStatus(
                    power = PcPowerState.SLEEPING,
                    lockState = PcLockState.STANDBY,
                    lastHeartbeatMs = cur.lastHeartbeatMs
                )
            }
        }
    }

    private fun markPcSleeping() {
        heartbeatTimeoutJob?.cancel()
        val cur = _pcStatus.value
        if (cur.power != PcPowerState.SLEEPING || cur.lockState != PcLockState.STANDBY) {
            _pcStatus.value = PcStatus(
                power = PcPowerState.SLEEPING,
                lockState = PcLockState.STANDBY,
                lastHeartbeatMs = cur.lastHeartbeatMs
            )
        }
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
        quotaCountdownJob?.cancel()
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
