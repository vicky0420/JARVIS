package com.jarvis.mobile.actions

import android.Manifest
import android.app.ActivityManager
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.ClipData
import android.content.ClipboardManager
import android.content.ContentUris
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.location.Address
import android.location.Geocoder
import android.location.Location
import android.location.LocationManager
import android.media.AudioAttributes
import android.media.AudioDeviceInfo
import android.media.AudioManager
import android.media.MediaPlayer
import android.media.MediaScannerConnection
import android.media.RingtoneManager
import android.net.ConnectivityManager
import android.net.NetworkCapabilities
import android.net.Uri
import android.os.BatteryManager
import android.os.Build
import android.os.Bundle
import android.os.CancellationSignal
import android.os.Environment
import android.os.Handler
import android.os.Looper
import android.os.StatFs
import android.os.VibrationEffect
import android.os.Vibrator
import android.os.VibratorManager
import android.provider.AlarmClock
import android.provider.ContactsContract
import android.provider.MediaStore
import android.provider.Settings
import android.telecom.TelecomManager
import android.telephony.PhoneStateListener
import android.telephony.SubscriptionManager
import android.telephony.TelephonyCallback
import android.telephony.TelephonyManager
import android.util.Log
import android.view.KeyEvent
import android.webkit.MimeTypeMap
import androidx.core.app.NotificationCompat
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.core.content.FileProvider
import com.jarvis.mobile.MainActivity
import com.jarvis.mobile.auth.SecureStorage
import com.jarvis.mobile.network.DevSslSocketFactory
import com.jarvis.mobile.network.JarvisApi
import com.jarvis.mobile.service.JarvisAccessibilityService
import com.jarvis.mobile.service.JarvisNotificationListener
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.io.FileOutputStream
import java.text.SimpleDateFormat
import java.util.Date
import java.util.concurrent.TimeUnit
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.launch
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.util.Locale
import kotlin.coroutines.resume
import kotlin.math.roundToInt

class PhoneActionHandler(
    private val context: Context,
    private val secureStorage: SecureStorage? = null,
    private val api: JarvisApi? = null,
    private val onRefreshSession: (suspend () -> Boolean)? = null
) {

    companion object {
        private const val ALERT_CHANNEL_ID = "jarvis_alerts"
        private const val ALERT_CHANNEL_NAME = "JARVIS Alerts & Reminders"
        private const val FIND_PHONE_NOTIFICATION_ID = 4101
        private const val FIND_PHONE_TIMEOUT_MS = 45_000L
        private const val URL_NOTIFICATION_BASE_ID = 4200
        private const val ALERT_NOTIFICATION_BASE_ID = 4300
        private const val FILE_NOTIFICATION_BASE_ID = 4400

        val ALLOWED_ACTIONS = setOf(
            "get_status",
            "find_phone",
            "flashlight",
            "clipboard_set",
            "open_url",
            "media_control",
            "set_volume",
            "send_notification",
            "get_notifications",
            "reply_notification",
            "set_dnd_ringer",
            "get_location",
            "find_contacts",
            "make_call",
            "get_call_status",
            "answer_call",
            "decline_call",
            "end_call",
            "mute_call",
            "set_speakerphone",
            "set_alarm",
            "receive_file",
            "upload_latest_media",
            "capture_phone_screenshot",
            "open_last_received_file",
            "get_ui_tree",
            "tap",
            "click_text",
            "swipe",
            "type_text",
            "global_action",
            "open_app",
            "set_flashlight",
            "set_brightness",
            "clipboard_sync"
        )
    }

    private val appContext = context.applicationContext
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    private val _isFindingPhone = MutableStateFlow(false)
    val isFindingPhone: StateFlow<Boolean> = _isFindingPhone.asStateFlow()

    @Volatile private var findPhonePlayer: MediaPlayer? = null
    @Volatile private var findPhoneAutoStopJob: Job? = null
    @Volatile private var savedAlarmVolume: Int? = null

    @Volatile private var isTorchCurrentlyOn = false
    private val findLock = Any()

    @Volatile var onPhoneEvent: ((JSONObject) -> Unit)? = null
    @Volatile private var lastReceivedUri: Uri? = null
    @Volatile private var lastReceivedMime: String = "*/*"
    @Volatile private var lastReceivedName: String = ""
    @Volatile private var callMonitorRegistered = false
    @Volatile private var phoneStateReceiverRegistered = false
    @Volatile private var lastCallState = "idle"
    @Volatile private var callStartedAtMs = 0L
    @Volatile private var pcInitiatedCall = false
    @Volatile private var activeCallContact = ""
    @Volatile private var activeCallNumber = ""
    @Volatile private var activeCallApp = ""
    @Volatile private var incomingAnnounced = false
    @Volatile private var incomingHadIdentity = false
    @Volatile private var lastNotifCallAtMs = 0L
    @Volatile private var ringingAnnounceJob: Job? = null
    @Volatile private var ringMutedForIncomingCall = false
    @Volatile private var savedRingMutedBeforeCall = false
    @Volatile private var savedRingVolumeBeforeCall: Int? = null
    private val callLock = Any()

    init {
        ensureAlertNotificationChannel()
        registerTorchStateTracker()
        JarvisNotificationListener.onCallNotification = { appName, title, text, actionTitles ->
            handleIncomingCallNotification(appName, title, text, actionTitles)
        }
        ensureCallMonitorRegistered()
    }

    fun ensureCallMonitorRegistered() {
        registerPhoneStateBroadcastReceiver()
        if (callMonitorRegistered) return
        val hasPhoneState = ContextCompat.checkSelfPermission(
            appContext,
            Manifest.permission.READ_PHONE_STATE
        ) == PackageManager.PERMISSION_GRANTED
        if (!hasPhoneState) return

        val tm = appContext.getSystemService(Context.TELEPHONY_SERVICE) as? TelephonyManager ?: return
        try {
            lastCallState = mapTelephonyState(tm.callState)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                val registeredIds = mutableSetOf<Int>()
                val managersToWatch = mutableListOf(tm)
                try {
                    val sm = appContext.getSystemService(Context.TELEPHONY_SUBSCRIPTION_SERVICE) as? SubscriptionManager
                    val subs = sm?.activeSubscriptionInfoList.orEmpty()
                    for (sub in subs) {
                        if (registeredIds.add(sub.subscriptionId)) {
                            managersToWatch.add(tm.createForSubscriptionId(sub.subscriptionId))
                        }
                    }
                } catch (_: Exception) {
                }
                for (mgr in managersToWatch) {
                    try {
                        val cb = object : TelephonyCallback(), TelephonyCallback.CallStateListener {
                            override fun onCallStateChanged(state: Int) {
                                Log.i("JarvisPhone", "TelephonyCallback callState=$state")
                                onTelephonyStateChanged(state)
                            }
                        }
                        mgr.registerTelephonyCallback(appContext.mainExecutor, cb)
                    } catch (_: Exception) {
                    }
                }
            } else {
                Handler(Looper.getMainLooper()).post {
                    @Suppress("DEPRECATION")
                    val listener = object : PhoneStateListener() {
                        @Deprecated("Deprecated in Java")
                        override fun onCallStateChanged(state: Int, phoneNumber: String?) {
                            Log.i("JarvisPhone", "PhoneStateListener callState=$state")
                            onTelephonyStateChanged(state)
                            if (state == TelephonyManager.CALL_STATE_RINGING && !phoneNumber.isNullOrBlank()) {
                                onIncomingNumberObserved(phoneNumber)
                            }
                        }
                    }
                    @Suppress("DEPRECATION")
                    tm.listen(listener, PhoneStateListener.LISTEN_CALL_STATE)
                }
            }
            callMonitorRegistered = true
        } catch (_: Exception) {
        }
    }

    private fun registerPhoneStateBroadcastReceiver() {
        if (phoneStateReceiverRegistered) return
        val hasPhoneState = ContextCompat.checkSelfPermission(
            appContext,
            Manifest.permission.READ_PHONE_STATE
        ) == PackageManager.PERMISSION_GRANTED
        if (!hasPhoneState) return
        try {
            val receiver = object : BroadcastReceiver() {
                override fun onReceive(ctx: Context?, intent: Intent?) {
                    if (intent?.action != TelephonyManager.ACTION_PHONE_STATE_CHANGED) return
                    val stateStr = intent.getStringExtra(TelephonyManager.EXTRA_STATE)
                    @Suppress("DEPRECATION")
                    val num = intent.getStringExtra(TelephonyManager.EXTRA_INCOMING_NUMBER)?.trim().orEmpty()
                    Log.i("JarvisPhone", "BroadcastReceiver state=$stateStr hasNum=${num.isNotBlank()}")
                    if (stateStr == TelephonyManager.EXTRA_STATE_RINGING) {
                        onTelephonyStateChanged(TelephonyManager.CALL_STATE_RINGING)
                        if (num.isNotBlank()) {
                            onIncomingNumberObserved(num)
                        }
                    } else if (stateStr == TelephonyManager.EXTRA_STATE_OFFHOOK) {
                        onTelephonyStateChanged(TelephonyManager.CALL_STATE_OFFHOOK)
                    } else if (stateStr == TelephonyManager.EXTRA_STATE_IDLE) {
                        onTelephonyStateChanged(TelephonyManager.CALL_STATE_IDLE)
                    }
                }
            }
            ContextCompat.registerReceiver(
                appContext,
                receiver,
                IntentFilter(TelephonyManager.ACTION_PHONE_STATE_CHANGED),
                ContextCompat.RECEIVER_EXPORTED
            )
            phoneStateReceiverRegistered = true
        } catch (_: Exception) {
        }
    }

    private fun lookupCallerName(rawNumber: String): String {
        val clean = rawNumber.trim()
        if (clean.isBlank()) return ""
        val hasContacts = ContextCompat.checkSelfPermission(
            appContext,
            Manifest.permission.READ_CONTACTS
        ) == PackageManager.PERMISSION_GRANTED
        if (!hasContacts) return ""
        return try {
            val uri = Uri.withAppendedPath(
                ContactsContract.PhoneLookup.CONTENT_FILTER_URI,
                Uri.encode(clean)
            )
            appContext.contentResolver.query(
                uri,
                arrayOf(ContactsContract.PhoneLookup.DISPLAY_NAME),
                null,
                null,
                null
            )?.use { cursor ->
                if (cursor.moveToFirst()) {
                    cursor.getString(0)?.trim().orEmpty()
                } else ""
            }.orEmpty()
        } catch (_: Exception) {
            ""
        }
    }

    private fun onIncomingNumberObserved(rawNumber: String) {
        val cleanNum = rawNumber.trim()
        if (cleanNum.isBlank()) return
        val resolvedName = lookupCallerName(cleanNum)
        val shouldEmitNow: Boolean
        synchronized(callLock) {
            if (lastCallState != "ringing") return
            activeCallNumber = cleanNum
            if (resolvedName.isNotBlank()) {
                activeCallContact = resolvedName
            }
            shouldEmitNow = !incomingAnnounced || !incomingHadIdentity
        }
        if (shouldEmitNow) {
            ringingAnnounceJob?.cancel()
            emitCurrentRingingEvent()
        }
    }

    private fun handleIncomingCallNotification(appName: String, title: String, body: String, actionTitles: String) {
        val lowBody = body.lowercase(Locale.ROOT)
        val lowActions = actionTitles.lowercase(Locale.ROOT)
        Log.i("JarvisPhone", "CallNotif app=$appName title=$title body=$body actions=$actionTitles")
        val isOngoingOrOutgoing = lowBody.contains("ongoing") ||
            lowBody.contains("dialing") ||
            lowBody.contains("calling") ||
            lowBody.contains("ended") ||
            Regex("\\b\\d{2}:\\d{2}\\b").containsMatchIn(lowBody)
        if (isOngoingOrOutgoing) return

        val hasAnswerAction = lowActions.contains("answer") || lowActions.contains("accept") || lowActions.contains("decline") || lowActions.contains("reject")
        val looksIncoming = hasAnswerAction || lowBody.contains("incoming") || lowBody.contains("ring") || lowBody.contains("voice call") || lowBody.contains("video call")
        val now = System.currentTimeMillis()
        val isTelecomRinging: Boolean
        val shouldEmit: Boolean
        synchronized(callLock) {
            if (pcInitiatedCall && lastCallState == "offhook") return
            isTelecomRinging = lastCallState == "ringing"
            if (!looksIncoming && !isTelecomRinging) return

            if (activeCallContact.isBlank()) {
                activeCallContact = title.trim()
            }
            val cleanApp = if (appName.equals("Phone", ignoreCase = true) || appName.contains("dialer", ignoreCase = true) || appName.contains("call", ignoreCase = true)) {
                ""
            } else {
                appName
            }
            if (cleanApp.isNotBlank() && activeCallApp.isBlank()) {
                activeCallApp = cleanApp
            }

            if (isTelecomRinging) {
                shouldEmit = !incomingAnnounced || !incomingHadIdentity
            } else {
                if (now - lastNotifCallAtMs < 5000L) return
                lastNotifCallAtMs = now
                shouldEmit = true
            }
        }

        if (shouldEmit) {
            ringingAnnounceJob?.cancel()
            emitCurrentRingingEvent(forceState = "ringing")
        }
    }

    private fun emitCurrentRingingEvent(forceState: String? = null) {
        val audio = appContext.getSystemService(Context.AUDIO_SERVICE) as? AudioManager
        val speakerOn = isSpeakerphoneCurrentlyOn(audio)
        val payload: JSONObject
        synchronized(callLock) {
            val st = forceState ?: lastCallState
            if (st != "ringing") return
            val contact = activeCallContact
            val number = activeCallNumber
            val appLabel = activeCallApp
            incomingAnnounced = true
            incomingHadIdentity = contact.isNotBlank() || number.isNotBlank()

            val who = when {
                contact.isNotBlank() && number.isNotBlank() -> "$contact ($number)"
                contact.isNotBlank() -> contact
                number.isNotBlank() -> number
                else -> ""
            }
            val viaApp = if (appLabel.isNotBlank()) " on $appLabel" else ""
            val summary = if (who.isNotBlank()) {
                "Incoming call$viaApp from $who."
            } else {
                "Incoming call ringing on phone$viaApp."
            }

            payload = JSONObject().apply {
                put("type", "phone_event")
                put("event", "call_state")
                put("state", "ringing")
                put("previous_state", "idle")
                put("is_outgoing_pc_call", false)
                put("contact_name", contact)
                put("phone_number", number)
                if (appLabel.isNotBlank()) put("app", appLabel)
                put("duration_seconds", 0)
                put("speakerphone_on", speakerOn)
                put("summary", summary)
            }
        }
        Log.i("JarvisPhone", "Emitting call event: $payload")
        onPhoneEvent?.invoke(payload)
    }

    private fun mapTelephonyState(stateInt: Int): String = when (stateInt) {
        TelephonyManager.CALL_STATE_RINGING -> "ringing"
        TelephonyManager.CALL_STATE_OFFHOOK -> "offhook"
        else -> "idle"
    }

    private fun onTelephonyStateChanged(stateInt: Int) {
        val newState = mapTelephonyState(stateInt)
        val audio = appContext.getSystemService(Context.AUDIO_SERVICE) as? AudioManager
        val speakerOn = isSpeakerphoneCurrentlyOn(audio)
        var eventPayload: JSONObject? = null
        var scheduleDelayedRing = false

        synchronized(callLock) {
            val prevState = lastCallState
            if (newState == prevState) return
            lastCallState = newState

            val now = System.currentTimeMillis()
            var durationSec = 0L
            if (newState == "ringing") {
                if (callStartedAtMs == 0L) callStartedAtMs = now
                incomingAnnounced = false
                incomingHadIdentity = activeCallContact.isNotBlank() || activeCallNumber.isNotBlank()
                if (incomingHadIdentity) {
                    incomingAnnounced = true
                } else {
                    scheduleDelayedRing = true
                }
            } else if (newState == "offhook") {
                ringingAnnounceJob?.cancel()
                if (callStartedAtMs == 0L) callStartedAtMs = now
            } else if (newState == "idle") {
                ringingAnnounceJob?.cancel()
                if (callStartedAtMs > 0L) {
                    durationSec = ((now - callStartedAtMs).coerceAtLeast(0L) / 1000L)
                }
            }

            if (!scheduleDelayedRing) {
                val contact = activeCallContact
                val number = activeCallNumber
                val appLabel = activeCallApp
                val isPcCall = pcInitiatedCall
                val who = when {
                    contact.isNotBlank() && number.isNotBlank() -> "$contact ($number)"
                    contact.isNotBlank() -> contact
                    number.isNotBlank() -> number
                    else -> ""
                }
                val viaApp = if (appLabel.isNotBlank()) " on $appLabel" else ""

                val summary = when (newState) {
                    "ringing" -> if (who.isNotBlank()) "Incoming call$viaApp from $who." else "Incoming call ringing on phone."
                    "offhook" -> "Phone call is dialing or active${if (who.isNotBlank()) " with $who" else ""}."
                    else -> if (prevState == "ringing") {
                        "Incoming call${if (who.isNotBlank()) " from $who" else ""} ended/missed."
                    } else if (prevState == "offhook") {
                        "Phone call${if (who.isNotBlank()) " with $who" else ""} ended${if (durationSec > 0) " (duration ${durationSec}s)" else ""}."
                    } else {
                        "Phone call state is idle."
                    }
                }

                eventPayload = JSONObject().apply {
                    put("type", "phone_event")
                    put("event", "call_state")
                    put("state", newState)
                    put("previous_state", prevState)
                    put("is_outgoing_pc_call", isPcCall)
                    put("contact_name", contact)
                    put("phone_number", number)
                    if (appLabel.isNotBlank()) put("app", appLabel)
                    put("duration_seconds", durationSec)
                    put("speakerphone_on", speakerOn)
                    put("summary", summary)
                }
            }

            if (newState == "idle") {
                callStartedAtMs = 0L
                pcInitiatedCall = false
                activeCallContact = ""
                activeCallNumber = ""
                activeCallApp = ""
                incomingAnnounced = false
                incomingHadIdentity = false
            }
        }

        if (newState != "ringing") {
            restoreRingerAfterCallIfNeeded()
        }
        if (newState == "idle") {
            JarvisNotificationListener.clearActiveCallNotification()
        }

        if (scheduleDelayedRing) {
            ringingAnnounceJob?.cancel()
            ringingAnnounceJob = scope.launch {
                delay(550L)
                emitCurrentRingingEvent()
            }
        } else if (eventPayload != null) {
            onPhoneEvent?.invoke(eventPayload)
        }
    }

    private fun restoreRingerAfterCallIfNeeded() {
        if (!ringMutedForIncomingCall) return
        ringMutedForIncomingCall = false
        val wasAlreadyMuted = savedRingMutedBeforeCall
        val prevVol = savedRingVolumeBeforeCall
        savedRingMutedBeforeCall = false
        savedRingVolumeBeforeCall = null
        if (wasAlreadyMuted) return
        val audio = appContext.getSystemService(Context.AUDIO_SERVICE) as? AudioManager ?: return
        try {
            audio.adjustStreamVolume(AudioManager.STREAM_RING, AudioManager.ADJUST_UNMUTE, 0)
            if (prevVol != null && prevVol > 0 && audio.getStreamVolume(AudioManager.STREAM_RING) == 0) {
                audio.setStreamVolume(AudioManager.STREAM_RING, prevVol, 0)
            }
        } catch (_: Exception) {
        }
    }

    private fun currentTelephonyCallState(): String {
        val hasPhoneState = ContextCompat.checkSelfPermission(
            appContext,
            Manifest.permission.READ_PHONE_STATE
        ) == PackageManager.PERMISSION_GRANTED
        if (!hasPhoneState) return lastCallState
        val tm = appContext.getSystemService(Context.TELEPHONY_SERVICE) as? TelephonyManager ?: return lastCallState
        var best = mapTelephonyState(tm.callState)
        if (best == "ringing") return best
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            try {
                val sm = appContext.getSystemService(Context.TELEPHONY_SUBSCRIPTION_SERVICE) as? SubscriptionManager
                val subs = sm?.activeSubscriptionInfoList.orEmpty()
                for (sub in subs) {
                    val subState = mapTelephonyState(tm.createForSubscriptionId(sub.subscriptionId).callState)
                    if (subState == "ringing") return "ringing"
                    if (subState == "offhook") best = "offhook"
                }
            } catch (_: Exception) {
            }
        }
        return best
    }

    private fun isSpeakerphoneCurrentlyOn(audio: AudioManager?): Boolean {
        if (audio == null) return false
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
            val dev = audio.communicationDevice
            if (dev != null) {
                return dev.type == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER
            }
        }
        @Suppress("DEPRECATION")
        return audio.isSpeakerphoneOn
    }

    private fun ensureAlertNotificationChannel() {
        val nm = appContext.getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager ?: return
        if (nm.getNotificationChannel(ALERT_CHANNEL_ID) == null) {
            val channel = NotificationChannel(
                ALERT_CHANNEL_ID,
                ALERT_CHANNEL_NAME,
                NotificationManager.IMPORTANCE_HIGH
            ).apply {
                description = "Alerts, reminders, and Find My Phone notifications from JARVIS"
                enableVibration(true)
            }
            nm.createNotificationChannel(channel)
        }
    }

    private fun registerTorchStateTracker() {
        try {
            val cm = appContext.getSystemService(Context.CAMERA_SERVICE) as? CameraManager ?: return
            cm.registerTorchCallback(object : CameraManager.TorchCallback() {
                override fun onTorchModeChanged(cameraId: String, enabled: Boolean) {
                    isTorchCurrentlyOn = enabled
                }
            }, Handler(Looper.getMainLooper()))
        } catch (_: Exception) {
        }
    }

    suspend fun handleRequest(requestObj: JSONObject): String {
        val requestId = requestObj.optString("request_id", "")
        val action = requestObj.optString("action", "").trim().lowercase(Locale.ROOT)
        val params = requestObj.optJSONObject("params") ?: JSONObject()

        if (action !in ALLOWED_ACTIONS) {
            return buildResponse(
                requestId = requestId,
                ok = false,
                error = "Unsupported phone action: $action"
            )
        }

        return try {
            when (action) {
                "get_status" -> handleGetStatus(requestId)
                "find_phone" -> handleFindPhone(requestId, params)
                "flashlight" -> handleFlashlight(requestId, params)
                "clipboard_set" -> handleClipboardSet(requestId, params)
                "open_url" -> handleOpenUrl(requestId, params)
                "media_control" -> handleMediaControl(requestId, params)
                "set_volume" -> handleSetVolume(requestId, params)
                "send_notification" -> handleSendNotification(requestId, params)
                "get_notifications" -> handleGetNotifications(requestId, params)
                "reply_notification" -> handleReplyNotification(requestId, params)
                "set_dnd_ringer" -> handleSetDndRinger(requestId, params)
                "get_location" -> handleGetLocation(requestId)
                "find_contacts" -> handleFindContacts(requestId, params)
                "make_call" -> handleMakeCall(requestId, params)
                "get_call_status" -> handleGetCallStatus(requestId)
                "answer_call" -> handleAnswerCall(requestId, params)
                "decline_call" -> handleDeclineCall(requestId)
                "end_call" -> handleEndCall(requestId)
                "mute_call" -> handleMuteCall(requestId, params)
                "set_speakerphone" -> handleSetSpeakerphone(requestId, params)
                "set_alarm" -> handleSetAlarm(requestId, params)
                "receive_file" -> handleReceiveFile(requestId, params)
                "upload_latest_media" -> handleUploadLatestMedia(requestId, params)
                "capture_phone_screenshot" -> handleCapturePhoneScreenshot(requestId)
                "open_last_received_file" -> handleOpenLastReceivedFile(requestId, params)
                "get_ui_tree" -> handleGetUiTree(requestId, params)
                "tap" -> handleTap(requestId, params)
                "click_text" -> handleClickText(requestId, params)
                "swipe" -> handleSwipe(requestId, params)
                "type_text" -> handleTypeText(requestId, params)
                "global_action" -> handleGlobalAction(requestId, params)
                "open_app" -> handleOpenApp(requestId, params)
                "set_flashlight" -> handleFlashlight(requestId, params)
                "set_brightness" -> handleSetBrightness(requestId, params)
                "clipboard_sync" -> handleClipboardSync(requestId, params)
                else -> buildResponse(requestId, ok = false, error = "Unsupported phone action: $action")
            }
        } catch (e: SecurityException) {
            buildResponse(requestId, ok = false, error = e.localizedMessage ?: "Permission denied on phone")
        } catch (e: Exception) {
            buildResponse(requestId, ok = false, error = e.localizedMessage ?: "Failed to run $action on phone")
        }
    }

    private fun handleGetStatus(requestId: String): String {
        val bm = appContext.getSystemService(Context.BATTERY_SERVICE) as? BatteryManager
        val batteryIntent = appContext.registerReceiver(null, IntentFilter(Intent.ACTION_BATTERY_CHANGED))

        val level = batteryIntent?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = batteryIntent?.getIntExtra(BatteryManager.EXTRA_SCALE, -1) ?: -1
        val fallbackPct = bm?.getIntProperty(BatteryManager.BATTERY_PROPERTY_CAPACITY) ?: -1
        val batteryPercent = if (level >= 0 && scale > 0) ((level * 100f) / scale).roundToInt() else fallbackPct

        val statusInt = batteryIntent?.getIntExtra(BatteryManager.EXTRA_STATUS, -1) ?: -1
        val isCharging = statusInt == BatteryManager.BATTERY_STATUS_CHARGING ||
            statusInt == BatteryManager.BATTERY_STATUS_FULL
        val pluggedInt = batteryIntent?.getIntExtra(BatteryManager.EXTRA_PLUGGED, 0) ?: 0
        val plugged = when (pluggedInt) {
            BatteryManager.BATTERY_PLUGGED_AC -> "ac"
            BatteryManager.BATTERY_PLUGGED_USB -> "usb"
            BatteryManager.BATTERY_PLUGGED_WIRELESS -> "wireless"
            else -> "none"
        }
        val tempTenths = batteryIntent?.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, -1) ?: -1
        val tempC = if (tempTenths > 0) (tempTenths / 10.0) else null

        val cm = appContext.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager
        val activeNet = cm?.activeNetwork
        val caps = cm?.getNetworkCapabilities(activeNet)
        val networkType = when {
            caps == null -> "offline"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_WIFI) -> "wifi"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_CELLULAR) -> "cellular"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_ETHERNET) -> "ethernet"
            caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN) -> "vpn"
            else -> "other"
        }
        val hasVpn = caps?.hasTransport(NetworkCapabilities.TRANSPORT_VPN) == true

        val stat = StatFs(Environment.getDataDirectory().path)
        val bytesPerGb = 1024.0 * 1024.0 * 1024.0
        val storageTotalGb = ((stat.totalBytes / bytesPerGb) * 100.0).roundToInt() / 100.0
        val storageFreeGb = ((stat.availableBytes / bytesPerGb) * 100.0).roundToInt() / 100.0

        val am = appContext.getSystemService(Context.ACTIVITY_SERVICE) as? ActivityManager
        val memInfo = ActivityManager.MemoryInfo()
        am?.getMemoryInfo(memInfo)
        val ramTotalGb = ((memInfo.totalMem / bytesPerGb) * 100.0).roundToInt() / 100.0
        val ramFreeGb = ((memInfo.availMem / bytesPerGb) * 100.0).roundToInt() / 100.0

        val audio = appContext.getSystemService(Context.AUDIO_SERVICE) as? AudioManager
        val ringerMode = when (audio?.ringerMode) {
            AudioManager.RINGER_MODE_SILENT -> "silent"
            AudioManager.RINGER_MODE_VIBRATE -> "vibrate"
            AudioManager.RINGER_MODE_NORMAL -> "normal"
            else -> "unknown"
        }
        val mediaPct = streamPercent(audio, AudioManager.STREAM_MUSIC)
        val ringPct = streamPercent(audio, AudioManager.STREAM_RING)

        val result = JSONObject().apply {
            put("battery_percent", batteryPercent)
            put("is_charging", isCharging)
            put("plugged", plugged)
            if (tempC != null) put("temperature_c", tempC)
            put("network_type", networkType)
            put("vpn_active", hasVpn)
            put("storage_free_gb", storageFreeGb)
            put("storage_total_gb", storageTotalGb)
            put("ram_free_gb", ramFreeGb)
            put("ram_total_gb", ramTotalGb)
            put("ringer_mode", ringerMode)
            put("media_volume_percent", mediaPct)
            put("ring_volume_percent", ringPct)
            put("flashlight_on", isTorchCurrentlyOn)
        }

        val chargeText = if (isCharging) "charging ($plugged)" else "not charging"
        val summary = "Phone battery $batteryPercent% ($chargeText), network: $networkType, " +
            "storage free: $storageFreeGb/$storageTotalGb GB, RAM free: $ramFreeGb/$ramTotalGb GB, " +
            "sound: $ringerMode (media $mediaPct%, ring $ringPct%)."

        return buildResponse(requestId, ok = true, result = result, message = summary)
    }

    private fun streamPercent(audio: AudioManager?, stream: Int): Int {
        if (audio == null) return 0
        val max = audio.getStreamMaxVolume(stream)
        if (max <= 0) return 0
        val cur = audio.getStreamVolume(stream)
        return ((cur * 100f) / max).roundToInt()
    }

    private fun handleFindPhone(requestId: String, params: JSONObject): String {
        val state = params.optString("state", "on").trim().lowercase(Locale.ROOT)
        return if (state == "off" || state == "stop") {
            stopFindPhone()
            buildResponse(
                requestId = requestId,
                ok = true,
                result = JSONObject().put("ringing", false),
                message = "Stopped Find My Phone alarm on phone."
            )
        } else {
            startFindPhone()
            buildResponse(
                requestId = requestId,
                ok = true,
                result = JSONObject().put("ringing", true),
                message = "Phone is ringing and vibrating now."
            )
        }
    }

    private fun startFindPhone() {
        synchronized(findLock) {
            stopFindPhoneLocked()

            val am = appContext.getSystemService(Context.AUDIO_SERVICE) as? AudioManager
            if (am != null) {
                try {
                    val curAlarm = am.getStreamVolume(AudioManager.STREAM_ALARM)
                    val maxAlarm = am.getStreamMaxVolume(AudioManager.STREAM_ALARM)
                    savedAlarmVolume = curAlarm
                    if (maxAlarm > 0) {
                        val target = (maxAlarm * 0.85f).roundToInt().coerceAtLeast(1)
                        am.setStreamVolume(AudioManager.STREAM_ALARM, target, 0)
                    }
                } catch (_: Exception) {
                }
            }

            val alarmUri = RingtoneManager.getDefaultUri(RingtoneManager.TYPE_ALARM)
                ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_RINGTONE)
                ?: RingtoneManager.getDefaultUri(RingtoneManager.TYPE_NOTIFICATION)

            if (alarmUri != null) {
                try {
                    val player = MediaPlayer().apply {
                        setAudioAttributes(
                            AudioAttributes.Builder()
                                .setUsage(AudioAttributes.USAGE_ALARM)
                                .setContentType(AudioAttributes.CONTENT_TYPE_SONIFICATION)
                                .build()
                        )
                        setDataSource(appContext, alarmUri)
                        isLooping = true
                        prepare()
                        start()
                    }
                    findPhonePlayer = player
                } catch (_: Exception) {
                }
            }

            startVibration()
            _isFindingPhone.value = true
            postFindPhoneNotification()

            findPhoneAutoStopJob = scope.launch {
                delay(FIND_PHONE_TIMEOUT_MS)
                stopFindPhone()
            }
        }
    }

    fun stopFindPhone() {
        synchronized(findLock) {
            stopFindPhoneLocked()
        }
    }

    private fun stopFindPhoneLocked() {
        findPhoneAutoStopJob?.cancel()
        findPhoneAutoStopJob = null

        try {
            findPhonePlayer?.stop()
        } catch (_: Exception) {
        }
        try {
            findPhonePlayer?.release()
        } catch (_: Exception) {
        }
        findPhonePlayer = null

        stopVibration()

        val prevVol = savedAlarmVolume
        savedAlarmVolume = null
        if (prevVol != null) {
            try {
                val am = appContext.getSystemService(Context.AUDIO_SERVICE) as? AudioManager
                am?.setStreamVolume(AudioManager.STREAM_ALARM, prevVol, 0)
            } catch (_: Exception) {
            }
        }

        try {
            val nm = appContext.getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager
            nm?.cancel(FIND_PHONE_NOTIFICATION_ID)
        } catch (_: Exception) {
        }

        _isFindingPhone.value = false
    }

    private fun startVibration() {
        try {
            val pattern = longArrayOf(0L, 600L, 400L)
            val effect = VibrationEffect.createWaveform(pattern, 0)
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                val vm = appContext.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as? VibratorManager
                vm?.defaultVibrator?.vibrate(effect)
            } else {
                @Suppress("DEPRECATION")
                val v = appContext.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
                v?.vibrate(effect)
            }
        } catch (_: Exception) {
        }
    }

    private fun stopVibration() {
        try {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                val vm = appContext.getSystemService(Context.VIBRATOR_MANAGER_SERVICE) as? VibratorManager
                vm?.defaultVibrator?.cancel()
            } else {
                @Suppress("DEPRECATION")
                val v = appContext.getSystemService(Context.VIBRATOR_SERVICE) as? Vibrator
                v?.cancel()
            }
        } catch (_: Exception) {
        }
    }

    private fun postFindPhoneNotification() {
        if (!canPostNotifications()) return
        ensureAlertNotificationChannel()

        val openAppIntent = Intent(appContext, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP
        }
        val openPending = PendingIntent.getActivity(
            appContext,
            10,
            openAppIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val stopIntent = Intent(appContext, FindPhoneStopReceiver::class.java).apply {
            action = FindPhoneStopReceiver.ACTION_STOP_FIND_PHONE
        }
        val stopPending = PendingIntent.getBroadcast(
            appContext,
            11,
            stopIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val notif = NotificationCompat.Builder(appContext, ALERT_CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_lock_idle_alarm)
            .setContentTitle("JARVIS: Find My Phone")
            .setContentText("Ringing from PC command. Tap Stop to silence.")
            .setPriority(NotificationCompat.PRIORITY_MAX)
            .setCategory(NotificationCompat.CATEGORY_ALARM)
            .setContentIntent(openPending)
            .setOngoing(true)
            .addAction(android.R.drawable.ic_media_pause, "Stop Ringing", stopPending)
            .build()

        try {
            NotificationManagerCompat.from(appContext).notify(FIND_PHONE_NOTIFICATION_ID, notif)
        } catch (_: SecurityException) {
        }
    }

    private fun handleFlashlight(requestId: String, params: JSONObject): String {
        val state = params.optString("state", "toggle").trim().lowercase(Locale.ROOT)
        val cm = appContext.getSystemService(Context.CAMERA_SERVICE) as? CameraManager
            ?: return buildResponse(requestId, ok = false, error = "Camera service unavailable")

        val torchCameraId = findTorchCameraId(cm)
            ?: return buildResponse(requestId, ok = false, error = "No flashlight hardware found on this phone")

        val targetOn = when (state) {
            "on", "true", "enable" -> true
            "off", "false", "disable" -> false
            else -> !isTorchCurrentlyOn
        }

        cm.setTorchMode(torchCameraId, targetOn)
        isTorchCurrentlyOn = targetOn

        val label = if (targetOn) "ON" else "OFF"
        return buildResponse(
            requestId = requestId,
            ok = true,
            result = JSONObject().put("flashlight_on", targetOn),
            message = "Phone flashlight turned $label."
        )
    }

    private fun findTorchCameraId(cm: CameraManager): String? {
        var fallbackId: String? = null
        for (id in cm.cameraIdList) {
            val chars = cm.getCameraCharacteristics(id)
            val hasFlash = chars.get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true
            if (!hasFlash) continue
            val facing = chars.get(CameraCharacteristics.LENS_FACING)
            if (facing == CameraCharacteristics.LENS_FACING_BACK) {
                return id
            }
            if (fallbackId == null) {
                fallbackId = id
            }
        }
        return fallbackId
    }

    private suspend fun handleClipboardSet(requestId: String, params: JSONObject): String {
        val text = params.optString("text", "")
        if (text.isBlank()) {
            return buildResponse(requestId, ok = false, error = "No text provided to copy")
        }

        val isForeground = isAppInForeground()
        withContext(Dispatchers.Main) {
            val clipboard = appContext.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
            clipboard?.setPrimaryClip(ClipData.newPlainText("JARVIS", text))
        }

        val note = if (isForeground) {
            "Copied ${text.length} characters to phone clipboard."
        } else {
            postSimpleNotification(
                id = URL_NOTIFICATION_BASE_ID + 1,
                title = "Text from PC JARVIS",
                body = text.take(180),
                tapIntent = Intent(appContext, MainActivity::class.java).apply {
                    flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP
                }
            )
            "Sent to phone clipboard (also shown as a notification while app is in background)."
        }

        return buildResponse(
            requestId = requestId,
            ok = true,
            result = JSONObject().put("length", text.length).put("foreground", isForeground),
            message = note
        )
    }

    private suspend fun handleOpenUrl(requestId: String, params: JSONObject): String {
        val url = params.optString("url", "").trim()
        val lower = url.lowercase(Locale.ROOT)
        if (!lower.startsWith("http://") && !lower.startsWith("https://")) {
            return buildResponse(
                requestId = requestId,
                ok = false,
                error = "Only http:// or https:// web links can be opened on the phone."
            )
        }

        val viewIntent = Intent(Intent.ACTION_VIEW, Uri.parse(url)).apply {
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }

        val canLaunch = isAppInForeground() || Settings.canDrawOverlays(appContext)
        withContext(Dispatchers.Main) {
            if (canLaunch) {
                appContext.startActivity(viewIntent)
            } else {
                try {
                    appContext.startActivity(viewIntent)
                } catch (_: Exception) {
                }
                postSimpleNotification(
                    id = URL_NOTIFICATION_BASE_ID + ((System.currentTimeMillis() % 50).toInt()),
                    title = "Open Link from PC JARVIS",
                    body = "Tap to open: $url",
                    tapIntent = viewIntent
                )
            }
        }

        val msg = if (canLaunch) {
            "Opened $url on phone."
        } else {
            "Sent $url to phone (tap notification if Android kept browser minimized)."
        }

        return buildResponse(
            requestId = requestId,
            ok = true,
            result = JSONObject().put("url", url).put("foreground", canLaunch),
            message = msg
        )
    }

    private suspend fun handleMediaControl(requestId: String, params: JSONObject): String {
        val cmd = params.optString("command", "").trim().lowercase(Locale.ROOT)
        val audio = appContext.getSystemService(Context.AUDIO_SERVICE) as? AudioManager
            ?: return buildResponse(requestId, ok = false, error = "Audio service unavailable")

        val oldVol = audio.getStreamVolume(AudioManager.STREAM_MUSIC)
        val maxVol = audio.getStreamMaxVolume(AudioManager.STREAM_MUSIC)

        withContext(Dispatchers.Main) {
            when (cmd) {
                "play_pause" -> dispatchMediaKey(audio, KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE)
                "next" -> dispatchMediaKey(audio, KeyEvent.KEYCODE_MEDIA_NEXT)
                "previous" -> dispatchMediaKey(audio, KeyEvent.KEYCODE_MEDIA_PREVIOUS)
                "stop" -> dispatchMediaKey(audio, KeyEvent.KEYCODE_MEDIA_STOP)
                "volume_up" -> audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_RAISE, AudioManager.FLAG_SHOW_UI)
                "volume_down" -> audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_LOWER, AudioManager.FLAG_SHOW_UI)
                "mute" -> audio.adjustStreamVolume(AudioManager.STREAM_MUSIC, AudioManager.ADJUST_TOGGLE_MUTE, AudioManager.FLAG_SHOW_UI)
                else -> {}
            }
        }

        if (cmd !in setOf("play_pause", "next", "previous", "stop", "volume_up", "volume_down", "mute")) {
            return buildResponse(requestId, ok = false, error = "Unsupported media command: $cmd")
        }

        val newVol = audio.getStreamVolume(AudioManager.STREAM_MUSIC)
        val newPct = streamPercent(audio, AudioManager.STREAM_MUSIC)

        if ((cmd == "volume_up" && oldVol < maxVol && newVol <= oldVol) ||
            (cmd == "volume_down" && oldVol > 0 && newVol >= oldVol)
        ) {
            return buildResponse(
                requestId = requestId,
                ok = false,
                result = JSONObject().put("command", cmd).put("media_volume_percent", newPct),
                error = "Your phone's Vivo OS blocks apps from changing media volume remotely (media volume stayed at $newPct%)."
            )
        }

        return buildResponse(
            requestId = requestId,
            ok = true,
            result = JSONObject().put("command", cmd).put("media_volume_percent", newPct),
            message = "Ran '$cmd' on phone (media volume now $newPct%)."
        )
    }

    private fun dispatchMediaKey(audio: AudioManager, keyCode: Int) {
        audio.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_DOWN, keyCode))
        audio.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_UP, keyCode))
    }

    private suspend fun handleSetVolume(requestId: String, params: JSONObject): String {
        val streamName = params.optString("stream", "media").trim().lowercase(Locale.ROOT)
        if (!params.has("percent")) {
            return buildResponse(requestId, ok = false, error = "Missing volume percentage (0-100)")
        }
        val percent = params.optInt("percent", -1).coerceIn(0, 100)
        val audio = appContext.getSystemService(Context.AUDIO_SERVICE) as? AudioManager
            ?: return buildResponse(requestId, ok = false, error = "Audio service unavailable")

        val streamType = when (streamName) {
            "media", "music" -> AudioManager.STREAM_MUSIC
            "ring", "ringer" -> AudioManager.STREAM_RING
            else -> return buildResponse(requestId, ok = false, error = "Unsupported stream '$streamName' (use media or ring)")
        }

        val maxVol = audio.getStreamMaxVolume(streamType)
        val targetIndex = ((percent / 100.0) * maxVol).roundToInt().coerceIn(0, maxVol)
        withContext(Dispatchers.Main) {
            audio.setStreamVolume(streamType, targetIndex, AudioManager.FLAG_SHOW_UI)
        }

        val actualIndex = audio.getStreamVolume(streamType)
        val actualPct = streamPercent(audio, streamType)
        if (actualIndex != targetIndex && kotlin.math.abs(actualPct - percent) > 8) {
            return buildResponse(
                requestId = requestId,
                ok = false,
                result = JSONObject().put("stream", streamName).put("percent", actualPct),
                error = "Phone OS kept $streamName volume at $actualPct% instead of $percent% (Vivo/Android blocked remote change)."
            )
        }

        return buildResponse(
            requestId = requestId,
            ok = true,
            result = JSONObject().put("stream", streamName).put("percent", actualPct),
            message = "Phone $streamName volume set to $actualPct%."
        )
    }

    private fun handleSendNotification(requestId: String, params: JSONObject): String {
        val title = params.optString("title", "JARVIS Alert").ifBlank { "JARVIS Alert" }
        val body = params.optString("message", "").trim()
        if (body.isBlank()) {
            return buildResponse(requestId, ok = false, error = "Notification message cannot be empty")
        }
        if (!canPostNotifications()) {
            return buildResponse(
                requestId = requestId,
                ok = false,
                error = "Notifications are disabled for JARVIS Mobile on the phone. Enable notification permission in phone Settings."
            )
        }

        val tapIntent = Intent(appContext, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP
        }
        val notifId = ALERT_NOTIFICATION_BASE_ID + ((System.currentTimeMillis() % 100).toInt())
        postSimpleNotification(notifId, title, body, tapIntent)

        return buildResponse(
            requestId = requestId,
            ok = true,
            result = JSONObject().put("title", title).put("message", body),
            message = "Displayed notification on phone: $title"
        )
    }

    private fun isNotificationListenerEnabled(): Boolean {
        val enabled = NotificationManagerCompat.getEnabledListenerPackages(appContext)
        return appContext.packageName in enabled
    }

    private fun handleGetNotifications(requestId: String, params: JSONObject): String {
        if (!isNotificationListenerEnabled()) {
            return buildResponse(
                requestId = requestId,
                ok = false,
                error = "Notification Access is not enabled yet. Open JARVIS Mobile -> Settings -> Notification Access to turn it on."
            )
        }

        val limit = params.optInt("limit", 10).coerceIn(1, 25)
        val appFilter = params.optString("app_filter", "")
        val list = JarvisNotificationListener.getRecent(limit = limit, appFilter = appFilter)

        val arr = JSONArray()
        val now = System.currentTimeMillis()
        val previewParts = mutableListOf<String>()
        for (item in list) {
            val ageSec = ((now - item.timestampMs).coerceAtLeast(0L) / 1000L)
            val canReply = item.isActive && item.replyAction != null && item.remoteInput != null
            arr.put(JSONObject().apply {
                put("notification_key", item.key)
                put("app", item.appName)
                put("title", item.title)
                put("text", item.text.take(240))
                put("age_seconds", ageSec)
                put("active", item.isActive)
                put("can_reply", canReply)
            })
            if (previewParts.size < 5) {
                previewParts.add("[${item.appName}] ${item.title}: ${item.text.take(80)}")
            }
        }

        val summary = if (list.isEmpty()) {
            if (appFilter.isBlank()) "No recent phone notifications captured yet." else "No recent notifications matched '$appFilter'."
        } else {
            "Found ${list.size} notification(s): " + previewParts.joinToString(" | ")
        }

        return buildResponse(
            requestId = requestId,
            ok = true,
            result = JSONObject().put("count", list.size).put("notifications", arr),
            message = summary
        )
    }

    private fun handleReplyNotification(requestId: String, params: JSONObject): String {
        if (!isNotificationListenerEnabled()) {
            return buildResponse(
                requestId = requestId,
                ok = false,
                error = "Notification Access is not enabled yet. Open JARVIS Mobile -> Settings -> Notification Access to turn it on."
            )
        }
        val key = params.optString("notification_key", "")
        val appFilter = params.optString("app_filter", "")
        val replyText = params.optString("reply_text", "").trim()
        if (replyText.isBlank()) {
            return buildResponse(requestId, ok = false, error = "Reply message cannot be empty.")
        }

        val res = JarvisNotificationListener.sendReply(
            context = appContext,
            notificationKey = key,
            appFilter = appFilter,
            replyText = replyText
        )
        return res.fold(
            onSuccess = { msg ->
                buildResponse(
                    requestId = requestId,
                    ok = true,
                    result = JSONObject().put("reply_text", replyText),
                    message = msg
                )
            },
            onFailure = { err ->
                buildResponse(
                    requestId = requestId,
                    ok = false,
                    error = err.localizedMessage ?: "Failed to reply to notification."
                )
            }
        )
    }

    private fun handleSetDndRinger(requestId: String, params: JSONObject): String {
        val dndMode = params.optString("dnd_mode", "").trim().lowercase(Locale.ROOT)
        val ringerMode = params.optString("ringer_mode", "").trim().lowercase(Locale.ROOT)
        if (dndMode.isBlank() && ringerMode.isBlank()) {
            return buildResponse(requestId, ok = false, error = "Specify dnd_mode or ringer_mode.")
        }

        val nm = appContext.getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager
            ?: return buildResponse(requestId, ok = false, error = "Notification manager unavailable.")
        val audio = appContext.getSystemService(Context.AUDIO_SERVICE) as? AudioManager
            ?: return buildResponse(requestId, ok = false, error = "Audio manager unavailable.")

        val needsDndPermission = dndMode.isNotBlank() || ringerMode == "silent"
        if (needsDndPermission && !nm.isNotificationPolicyAccessGranted) {
            return buildResponse(
                requestId = requestId,
                ok = false,
                error = "Do Not Disturb Access is not enabled yet. Open JARVIS Mobile -> Settings -> Do Not Disturb Access to allow it."
            )
        }

        val changes = mutableListOf<String>()
        if (dndMode.isNotBlank()) {
            val filter = when (dndMode) {
                "on", "priority" -> NotificationManager.INTERRUPTION_FILTER_PRIORITY
                "alarms", "alarms_only" -> NotificationManager.INTERRUPTION_FILTER_ALARMS
                "silent", "none", "total_silence" -> NotificationManager.INTERRUPTION_FILTER_NONE
                "off", "all" -> NotificationManager.INTERRUPTION_FILTER_ALL
                else -> return buildResponse(requestId, ok = false, error = "Unsupported dnd_mode '$dndMode'.")
            }
            nm.setInterruptionFilter(filter)
            changes.add("DND=$dndMode")
        }

        if (ringerMode.isNotBlank()) {
            val targetRinger = when (ringerMode) {
                "normal", "ring" -> AudioManager.RINGER_MODE_NORMAL
                "vibrate" -> AudioManager.RINGER_MODE_VIBRATE
                "silent" -> AudioManager.RINGER_MODE_SILENT
                else -> return buildResponse(requestId, ok = false, error = "Unsupported ringer_mode '$ringerMode'.")
            }
            audio.ringerMode = targetRinger
            changes.add("ringer=$ringerMode")
        }

        val actualRinger = when (audio.ringerMode) {
            AudioManager.RINGER_MODE_SILENT -> "silent"
            AudioManager.RINGER_MODE_VIBRATE -> "vibrate"
            AudioManager.RINGER_MODE_NORMAL -> "normal"
            else -> "unknown"
        }
        val actualFilter = nm.currentInterruptionFilter
        val dndActive = actualFilter != NotificationManager.INTERRUPTION_FILTER_ALL

        return buildResponse(
            requestId = requestId,
            ok = true,
            result = JSONObject()
                .put("ringer_mode", actualRinger)
                .put("dnd_active", dndActive),
            message = "Updated phone sound settings (${changes.joinToString(", ")}). Current ringer: $actualRinger."
        )
    }

    private suspend fun handleGetLocation(requestId: String): String {
        val hasFine = ContextCompat.checkSelfPermission(
            appContext, Manifest.permission.ACCESS_FINE_LOCATION
        ) == PackageManager.PERMISSION_GRANTED
        val hasCoarse = ContextCompat.checkSelfPermission(
            appContext, Manifest.permission.ACCESS_COARSE_LOCATION
        ) == PackageManager.PERMISSION_GRANTED
        if (!hasFine && !hasCoarse) {
            return buildResponse(
                requestId = requestId,
                ok = false,
                error = "Location permission is not allowed yet. Open JARVIS Mobile -> Settings -> Location Permission to allow it."
            )
        }

        val lm = appContext.getSystemService(Context.LOCATION_SERVICE) as? LocationManager
            ?: return buildResponse(requestId, ok = false, error = "Location service unavailable.")

        val loc = fetchBestLocation(lm)
            ?: return buildResponse(
                requestId = requestId,
                ok = false,
                error = "Could not get phone GPS location right now (make sure phone Location/GPS is turned on)."
            )

        val lat = (loc.latitude * 1_000_000.0).roundToInt() / 1_000_000.0
        val lng = (loc.longitude * 1_000_000.0).roundToInt() / 1_000_000.0
        val mapsUrl = "https://maps.google.com/?q=$lat,$lng"
        val ageSec = ((System.currentTimeMillis() - loc.time).coerceAtLeast(0L) / 1000L)
        val addressText = reverseGeocode(lat, lng)

        val resObj = JSONObject().apply {
            put("latitude", lat)
            put("longitude", lng)
            put("accuracy_m", loc.accuracy.roundToInt())
            put("provider", loc.provider ?: "unknown")
            put("age_seconds", ageSec)
            put("maps_url", mapsUrl)
            if (!addressText.isNullOrBlank()) put("address", addressText)
        }

        val placeDesc = if (!addressText.isNullOrBlank()) "$addressText ($lat, $lng)" else "$lat, $lng"
        return buildResponse(
            requestId = requestId,
            ok = true,
            result = resObj,
            message = "Phone location: $placeDesc — Map: $mapsUrl"
        )
    }

    private suspend fun fetchBestLocation(lm: LocationManager): Location? {
        val hasFine = ContextCompat.checkSelfPermission(
            appContext,
            Manifest.permission.ACCESS_FINE_LOCATION
        ) == PackageManager.PERMISSION_GRANTED
        val hasCoarse = ContextCompat.checkSelfPermission(
            appContext,
            Manifest.permission.ACCESS_COARSE_LOCATION
        ) == PackageManager.PERMISSION_GRANTED
        if (!hasFine && !hasCoarse) return null

        val providers = buildList {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                add(LocationManager.FUSED_PROVIDER)
            }
            add(LocationManager.GPS_PROVIDER)
            add(LocationManager.NETWORK_PROVIDER)
        }.filter { p ->
            try {
                lm.isProviderEnabled(p)
            } catch (_: Exception) {
                false
            }
        }

        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            for (provider in providers) {
                val fresh = withTimeoutOrNull(4500L) {
                    suspendCancellableCoroutine<Location?> { cont ->
                        val signal = CancellationSignal()
                        cont.invokeOnCancellation { signal.cancel() }
                        try {
                            lm.getCurrentLocation(
                                provider,
                                signal,
                                appContext.mainExecutor
                            ) { location ->
                                if (cont.isActive) cont.resume(location)
                            }
                        } catch (_: SecurityException) {
                            if (cont.isActive) cont.resume(null)
                        } catch (_: Exception) {
                            if (cont.isActive) cont.resume(null)
                        }
                    }
                }
                if (fresh != null) return fresh
            }
        }

        var bestLast: Location? = null
        for (provider in listOf(LocationManager.GPS_PROVIDER, LocationManager.NETWORK_PROVIDER, LocationManager.PASSIVE_PROVIDER)) {
            try {
                val candidate = lm.getLastKnownLocation(provider) ?: continue
                if (bestLast == null || candidate.time > bestLast.time) {
                    bestLast = candidate
                }
            } catch (_: SecurityException) {
            } catch (_: Exception) {
            }
        }
        return bestLast
    }

    private suspend fun reverseGeocode(lat: Double, lng: Double): String? {
        if (!Geocoder.isPresent()) return null
        val geocoder = Geocoder(appContext, Locale.getDefault())
        return withTimeoutOrNull(2500L) {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                suspendCancellableCoroutine<String?> { cont ->
                    try {
                        geocoder.getFromLocation(lat, lng, 1) { addresses ->
                            val first = addresses.firstOrNull()
                            if (cont.isActive) cont.resume(formatAddress(first))
                        }
                    } catch (_: Exception) {
                        if (cont.isActive) cont.resume(null)
                    }
                }
            } else {
                withContext(Dispatchers.IO) {
                    try {
                        @Suppress("DEPRECATION")
                        val addresses = geocoder.getFromLocation(lat, lng, 1)
                        formatAddress(addresses?.firstOrNull())
                    } catch (_: Exception) {
                        null
                    }
                }
            }
        }
    }

    private fun formatAddress(addr: Address?): String? {
        if (addr == null) return null
        val parts = listOfNotNull(
            addr.thoroughfare ?: addr.featureName,
            addr.subLocality,
            addr.locality,
            addr.adminArea,
            addr.countryName
        ).distinct()
        return if (parts.isNotEmpty()) parts.joinToString(", ") else addr.getAddressLine(0)
    }

    private fun handleFindContacts(requestId: String, params: JSONObject): String {
        val granted = ContextCompat.checkSelfPermission(
            appContext, Manifest.permission.READ_CONTACTS
        ) == PackageManager.PERMISSION_GRANTED
        if (!granted) {
            return buildResponse(
                requestId = requestId,
                ok = false,
                error = "Contacts permission is not allowed yet. Open JARVIS Mobile -> Settings -> Contacts Permission to allow it."
            )
        }

        val query = params.optString("query", "").trim()
        val limit = params.optInt("limit", 8).coerceIn(1, 20)
        if (query.isBlank()) {
            return buildResponse(requestId, ok = false, error = "Specify a contact name or number to search.")
        }

        val projection = arrayOf(
            ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME,
            ContactsContract.CommonDataKinds.Phone.NUMBER,
            ContactsContract.CommonDataKinds.Phone.TYPE
        )
        val selection = "${ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME} LIKE ? OR " +
            "${ContactsContract.CommonDataKinds.Phone.NUMBER} LIKE ?"
        val likeArg = "%$query%"
        val deduped = LinkedHashMap<String, Triple<String, String, String>>()

        appContext.contentResolver.query(
            ContactsContract.CommonDataKinds.Phone.CONTENT_URI,
            projection,
            selection,
            arrayOf(likeArg, likeArg),
            "${ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME} ASC"
        )?.use { cursor ->
            val nameIdx = cursor.getColumnIndex(ContactsContract.CommonDataKinds.Phone.DISPLAY_NAME)
            val numIdx = cursor.getColumnIndex(ContactsContract.CommonDataKinds.Phone.NUMBER)
            val typeIdx = cursor.getColumnIndex(ContactsContract.CommonDataKinds.Phone.TYPE)
            while (cursor.moveToNext()) {
                val name = if (nameIdx >= 0) cursor.getString(nameIdx)?.trim().orEmpty() else ""
                val rawNum = if (numIdx >= 0) cursor.getString(numIdx)?.trim().orEmpty() else ""
                val phoneType = if (typeIdx >= 0) cursor.getInt(typeIdx) else ContactsContract.CommonDataKinds.Phone.TYPE_OTHER
                val typeLabel = when (phoneType) {
                    ContactsContract.CommonDataKinds.Phone.TYPE_MOBILE -> "Mobile"
                    ContactsContract.CommonDataKinds.Phone.TYPE_HOME -> "Home"
                    ContactsContract.CommonDataKinds.Phone.TYPE_WORK -> "Work"
                    else -> ""
                }
                val digits = rawNum.filter { it.isDigit() }
                val tailKey = if (digits.length >= 10) digits.takeLast(10) else digits
                val normKey = "${name.lowercase(Locale.ROOT)}|$tailKey"
                if (rawNum.isBlank() || tailKey.isBlank()) continue

                val existing = deduped[normKey]
                if (existing == null) {
                    if (deduped.size >= limit) continue
                    deduped[normKey] = Triple(name, rawNum, typeLabel)
                } else {
                    val preferNew = rawNum.startsWith("+") && !existing.second.startsWith("+")
                    if (preferNew) {
                        deduped[normKey] = Triple(
                            name,
                            rawNum,
                            typeLabel.ifBlank { existing.third }
                        )
                    }
                }
            }
        }

        val contactsArr = JSONArray()
        val labels = mutableListOf<String>()
        for ((name, number, typeLabel) in deduped.values) {
            contactsArr.put(JSONObject().apply {
                put("name", name)
                put("number", number)
                if (typeLabel.isNotBlank()) put("type", typeLabel)
            })
            val labelPart = if (typeLabel.isNotBlank()) " [$typeLabel]" else ""
            labels.add("$name$labelPart: $number")
        }

        val msg = if (contactsArr.length() == 0) {
            "No contact found matching '$query'."
        } else {
            "Found ${contactsArr.length()} contact(s): ${labels.joinToString(", ")}"
        }
        return buildResponse(
            requestId = requestId,
            ok = true,
            result = JSONObject().put("count", contactsArr.length()).put("contacts", contactsArr),
            message = msg
        )
    }

    private suspend fun handleMakeCall(requestId: String, params: JSONObject): String {
        val hasCallPerm = ContextCompat.checkSelfPermission(
            appContext, Manifest.permission.CALL_PHONE
        ) == PackageManager.PERMISSION_GRANTED
        if (!hasCallPerm) {
            return buildResponse(
                requestId = requestId,
                ok = false,
                error = "Phone Call permission is not allowed yet. Open JARVIS Mobile -> Settings -> Phone Call Permission to allow it."
            )
        }

        val rawNumber = params.optString("phone_number", "").trim()
        val contactName = params.optString("contact_name", "").trim()
        val startWithSpeaker = params.optBoolean("speakerphone", false)
        val cleanNumber = rawNumber.filter { it.isDigit() || it in setOf('+', '-', ' ', '(', ')', '*', '#') }.trim()
        if (cleanNumber.isBlank()) {
            return buildResponse(requestId, ok = false, error = "Invalid or missing phone number.")
        }

        synchronized(callLock) {
            pcInitiatedCall = true
            activeCallContact = contactName
            activeCallNumber = cleanNumber
        }
        ensureCallMonitorRegistered()

        val target = if (contactName.isNotBlank()) "$contactName ($cleanNumber)" else cleanNumber
        val canLaunchUi = isAppInForeground() || Settings.canDrawOverlays(appContext)
        var usedTelecomApi = false
        var launchedFallbackUi = false
        withContext(Dispatchers.Main) {
            val tm = appContext.getSystemService(Context.TELECOM_SERVICE) as? TelecomManager
            if (tm != null) {
                try {
                    val extras = Bundle().apply {
                        if (startWithSpeaker) {
                            putBoolean(TelecomManager.EXTRA_START_CALL_WITH_SPEAKERPHONE, true)
                        }
                    }
                    tm.placeCall(Uri.fromParts("tel", cleanNumber, null), extras)
                    usedTelecomApi = true
                } catch (_: Exception) {
                }
            }
            if (!usedTelecomApi) {
                val callIntent = Intent(Intent.ACTION_CALL, Uri.parse("tel:${Uri.encode(cleanNumber)}")).apply {
                    if (startWithSpeaker) {
                        putExtra(TelecomManager.EXTRA_START_CALL_WITH_SPEAKERPHONE, true)
                    }
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                }
                try {
                    appContext.startActivity(callIntent)
                    launchedFallbackUi = canLaunchUi
                } catch (_: Exception) {
                    launchedFallbackUi = false
                }
                if (!launchedFallbackUi) {
                    postSimpleNotification(
                        id = ALERT_NOTIFICATION_BASE_ID + 73,
                        title = "Call $target",
                        body = "Tap to start call (allow Background Pop-ups in JARVIS Settings for automatic dialing)",
                        tapIntent = callIntent
                    )
                }
            }
        }

        val speakerNote = if (startWithSpeaker) " (requested speakerphone)" else ""
        if (!usedTelecomApi && !launchedFallbackUi) {
            return buildResponse(
                requestId = requestId,
                ok = true,
                result = JSONObject()
                    .put("phone_number", cleanNumber)
                    .put("contact_name", contactName)
                    .put("speakerphone_requested", startWithSpeaker)
                    .put("needs_overlay_or_tap", true),
                message = "Android paused launching the call while JARVIS is in the background. Sent a tap-to-call notification to your phone — enable 'Background Pop-ups / Overlay' in JARVIS Mobile Settings for automatic background calling."
            )
        }
        return buildResponse(
            requestId = requestId,
            ok = true,
            result = JSONObject()
                .put("phone_number", cleanNumber)
                .put("contact_name", contactName)
                .put("speakerphone_requested", startWithSpeaker),
            message = "Dialing $target on your phone now$speakerNote."
        )
    }

    private fun handleGetCallStatus(requestId: String): String {
        val hasPhoneState = ContextCompat.checkSelfPermission(
            appContext,
            Manifest.permission.READ_PHONE_STATE
        ) == PackageManager.PERMISSION_GRANTED
        if (!hasPhoneState) {
            return buildResponse(
                requestId = requestId,
                ok = false,
                error = "Phone Call Status permission is not allowed yet. Open JARVIS Mobile -> Settings -> Incoming Caller ID, Pick Up & Hang Up to allow it."
            )
        }

        ensureCallMonitorRegistered()
        val audio = appContext.getSystemService(Context.AUDIO_SERVICE) as? AudioManager
        val activeNotif = JarvisNotificationListener.getActiveCallNotification()
        var liveState = currentTelephonyCallState()
        if (liveState == "idle" && activeNotif?.answerAction != null) {
            liveState = "ringing"
        }
        val speakerOn = isSpeakerphoneCurrentlyOn(audio)
        val micMuted = audio?.isMicrophoneMute == true

        var elapsedSec = 0L
        var contact = ""
        var number = ""
        var isPcCall = false
        synchronized(callLock) {
            if (liveState != "idle" && callStartedAtMs > 0L) {
                elapsedSec = ((System.currentTimeMillis() - callStartedAtMs).coerceAtLeast(0L) / 1000L)
            }
            contact = activeCallContact.ifBlank { activeNotif?.title.orEmpty() }
            number = activeCallNumber
            isPcCall = pcInitiatedCall
        }

        val who = when {
            contact.isNotBlank() && number.isNotBlank() -> "$contact ($number)"
            contact.isNotBlank() -> contact
            number.isNotBlank() -> number
            else -> ""
        }
        val stateDesc = when (liveState) {
            "ringing" -> "Incoming call is ringing${if (who.isNotBlank()) " ($who)" else ""}."
            "offhook" -> "Call is dialing or active${if (who.isNotBlank()) " with $who" else ""}" +
                "${if (elapsedSec > 0) " (${elapsedSec}s elapsed)" else ""}. Note: standard Android lets companion apps see dialing/active vs ended, not whether the other side picked up yet."
            else -> "No active call (phone is idle)."
        }

        val resObj = JSONObject().apply {
            put("state", liveState)
            put("duration_seconds", elapsedSec)
            put("speakerphone_on", speakerOn)
            put("mic_muted", micMuted)
            put("ringer_silenced", ringMutedForIncomingCall)
            put("is_outgoing_pc_call", isPcCall)
            if (contact.isNotBlank()) put("contact_name", contact)
            if (number.isNotBlank()) put("phone_number", number)
        }

        return buildResponse(
            requestId = requestId,
            ok = true,
            result = resObj,
            message = stateDesc + " Speakerphone: ${if (speakerOn) "ON" else "OFF"}, Mic muted: ${if (micMuted) "YES" else "NO"}."
        )
    }

    private suspend fun handleAnswerCall(requestId: String, params: JSONObject): String {
        val wantSpeaker = params.optBoolean("speakerphone", false)
        val hasAnswerPerm = ContextCompat.checkSelfPermission(
            appContext,
            Manifest.permission.ANSWER_PHONE_CALLS
        ) == PackageManager.PERMISSION_GRANTED
        val tm = appContext.getSystemService(Context.TELECOM_SERVICE) as? TelecomManager
        val teleState = currentTelephonyCallState()
        val callNotif = JarvisNotificationListener.getActiveCallNotification()

        val hasCellularRinging = teleState == "ringing" || lastCallState == "ringing"
        val hasNotifAnswer = callNotif?.answerAction != null

        if (!hasCellularRinging && !hasNotifAnswer) {
            if (teleState == "offhook") {
                return buildResponse(
                    requestId = requestId,
                    ok = true,
                    result = JSONObject().put("answered", false).put("state", "offhook"),
                    message = "The call is already active."
                )
            }
            return buildResponse(
                requestId = requestId,
                ok = true,
                result = JSONObject().put("answered", false).put("state", "idle"),
                message = "No incoming call is ringing right now."
            )
        }

        var triggerSucceeded = false
        var viaApp = callNotif?.appName.orEmpty()
        val who = synchronized(callLock) {
            activeCallContact.ifBlank { activeCallNumber }.ifBlank { callNotif?.title.orEmpty() }
        }
        val audio = appContext.getSystemService(Context.AUDIO_SERVICE) as? AudioManager

        suspend fun answerViaNotifTrampoline(): Result<String> {
            val res = CallAnswerActivity.launchAndAnswer(appContext)
            if (res.isSuccess) return res
            return JarvisNotificationListener.triggerCallAction(appContext, "answer")
        }

        if (hasCellularRinging) {
            if (hasAnswerPerm && Build.VERSION.SDK_INT >= Build.VERSION_CODES.O && tm != null) {
                try {
                    @Suppress("DEPRECATION")
                    tm.acceptRingingCall()
                    triggerSucceeded = true
                } catch (e: Exception) {
                    Log.w("JarvisPhone", "acceptRingingCall failed: ${e.message}")
                }
            }
            if (!triggerSucceeded && hasNotifAnswer) {
                val res = answerViaNotifTrampoline()
                triggerSucceeded = res.isSuccess
                if (res.isSuccess && viaApp.isBlank()) viaApp = res.getOrNull().orEmpty()
            }
            if (!triggerSucceeded) {
                if (!hasAnswerPerm) {
                    return buildResponse(
                        requestId = requestId,
                        ok = false,
                        error = "Answer Call permission is not allowed yet. Open JARVIS Mobile -> Settings -> Incoming Caller ID, Pick Up & Hang Up to allow it."
                    )
                }
                return buildResponse(
                    requestId = requestId,
                    ok = false,
                    error = "Your phone dialer did not accept answering the call from JARVIS."
                )
            }
            delay(650L)
            if (currentTelephonyCallState() == "ringing" && hasNotifAnswer) {
                // Fallback for Dual-SIM / dialer quirk if Telecom did not transition off ringing
                val res = answerViaNotifTrampoline()
                if (res.isSuccess) delay(650L)
            }
            val nowState = currentTelephonyCallState()
            if (nowState == "ringing") {
                return buildResponse(
                    requestId = requestId,
                    ok = false,
                    result = JSONObject().put("answered", false).put("state", "ringing"),
                    error = "The call is still ringing — your phone's dialer did not let JARVIS answer it automatically."
                )
            }
        } else if (hasNotifAnswer) {
            val res = answerViaNotifTrampoline()
            if (res.isFailure) {
                return buildResponse(
                    requestId = requestId,
                    ok = false,
                    error = res.exceptionOrNull()?.localizedMessage
                        ?: "Could not trigger Answer on the incoming call notification."
                )
            }
            viaApp = res.getOrNull().orEmpty().ifBlank { viaApp }
            delay(700L)
            val afterNotif = JarvisNotificationListener.getActiveCallNotification()
            val stillHasAnswerButton = afterNotif?.key == callNotif?.key && afterNotif?.answerAction != null
            val inVoipAudio = audio?.mode == AudioManager.MODE_IN_COMMUNICATION ||
                audio?.mode == AudioManager.MODE_IN_CALL
            if (stillHasAnswerButton && !inVoipAudio) {
                val overlayHint = if (!Settings.canDrawOverlays(appContext)) {
                    " Enable 'Display over other apps' for JARVIS Mobile so it can open the call screen."
                } else {
                    ""
                }
                return buildResponse(
                    requestId = requestId,
                    ok = false,
                    result = JSONObject().put("answered", false).put("state", "ringing").put("app", viaApp),
                    error = "Android/Vivo blocked automatically opening $viaApp to pick up the call — please tap Answer on your phone.$overlayHint"
                )
            }
        }

        restoreRingerAfterCallIfNeeded()
        if (wantSpeaker && audio != null) {
            delay(350L)
            withContext(Dispatchers.Main) {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                    val spk = audio.availableCommunicationDevices
                        .firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER }
                    if (spk != null) audio.setCommunicationDevice(spk)
                }
                @Suppress("DEPRECATION")
                audio.isSpeakerphoneOn = true
            }
        }

        val whoNote = if (who.isNotBlank()) " from $who" else ""
        val appNote = if (viaApp.isNotBlank() && !viaApp.equals("Phone", ignoreCase = true)) " on $viaApp" else ""
        return buildResponse(
            requestId = requestId,
            ok = true,
            result = JSONObject()
                .put("answered", true)
                .put("caller", who)
                .put("app", viaApp),
            message = "Picked up the incoming call$whoNote$appNote."
        )
    }

    private fun handleDeclineCall(requestId: String): String =
        rejectOrEndCall(preferDeclineVerb = true, requestId = requestId)

    private fun handleEndCall(requestId: String): String =
        rejectOrEndCall(preferDeclineVerb = false, requestId = requestId)

    private fun rejectOrEndCall(preferDeclineVerb: Boolean, requestId: String): String {
        val hasAnswerPerm = ContextCompat.checkSelfPermission(
            appContext,
            Manifest.permission.ANSWER_PHONE_CALLS
        ) == PackageManager.PERMISSION_GRANTED
        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.P) {
            return buildResponse(requestId, ok = false, error = "Ending or declining calls remotely requires Android 9 or newer.")
        }

        val tm = appContext.getSystemService(Context.TELECOM_SERVICE) as? TelecomManager
            ?: return buildResponse(requestId, ok = false, error = "Telecom service unavailable.")
        val teleState = currentTelephonyCallState()
        val callNotif = JarvisNotificationListener.getActiveCallNotification()
        val inTelecomCall = try {
            @Suppress("DEPRECATION")
            tm.isInCall || teleState != "idle"
        } catch (_: Exception) {
            teleState != "idle"
        }

        if (!inTelecomCall && callNotif?.declineAction == null) {
            return buildResponse(
                requestId = requestId,
                ok = true,
                result = JSONObject().put("ended", false).put("state", "idle"),
                message = "No active or ringing call to ${if (preferDeclineVerb) "decline" else "end"} right now."
            )
        }

        var ended = false
        if (inTelecomCall) {
            if (!hasAnswerPerm) {
                if (callNotif?.declineAction != null) {
                    ended = JarvisNotificationListener.triggerCallAction(appContext, "decline").isSuccess
                }
                if (!ended) {
                    return buildResponse(
                        requestId = requestId,
                        ok = false,
                        error = "Call control permission is not allowed yet. Open JARVIS Mobile -> Settings -> Incoming Caller ID, Pick Up & Hang Up to allow it."
                    )
                }
            } else {
                @Suppress("DEPRECATION")
                ended = try {
                    tm.endCall()
                } catch (_: Exception) {
                    false
                }
                if (!ended && callNotif?.declineAction != null) {
                    ended = JarvisNotificationListener.triggerCallAction(appContext, "decline").isSuccess
                }
            }
        } else if (callNotif?.declineAction != null) {
            ended = JarvisNotificationListener.triggerCallAction(appContext, "decline").isSuccess
        }

        return if (ended) {
            restoreRingerAfterCallIfNeeded()
            JarvisNotificationListener.clearActiveCallNotification()
            val verb = if (teleState == "ringing" || preferDeclineVerb) "Declined the incoming call" else "Ended the call"
            buildResponse(
                requestId = requestId,
                ok = true,
                result = JSONObject().put("ended", true),
                message = "$verb on your phone."
            )
        } else {
            buildResponse(
                requestId = requestId,
                ok = false,
                result = JSONObject().put("ended", false),
                error = "Your phone's dialer/OS refused ${if (preferDeclineVerb) "declining" else "ending"} the call from JARVIS."
            )
        }
    }

    private suspend fun handleMuteCall(requestId: String, params: JSONObject): String {
        val stateArg = params.optString("state", "on").trim().lowercase(Locale.ROOT)
        val audio = appContext.getSystemService(Context.AUDIO_SERVICE) as? AudioManager
            ?: return buildResponse(requestId, ok = false, error = "Audio service unavailable.")

        val teleState = currentTelephonyCallState()
        val callNotif = JarvisNotificationListener.getActiveCallNotification()
        val isRinging = teleState == "ringing" || (teleState == "idle" && callNotif?.answerAction != null)
        val isActiveCall = teleState == "offhook" ||
            audio.mode == AudioManager.MODE_IN_CALL ||
            audio.mode == AudioManager.MODE_IN_COMMUNICATION

        val wantMute: Boolean = when (stateArg) {
            "off", "false", "unmute", "disable" -> false
            "toggle" -> if (isRinging) !ringMutedForIncomingCall else !audio.isMicrophoneMute
            else -> true
        }

        // Case 1: Call is ringing — silence/unmute the incoming ringtone without declining the call.
        if (isRinging && !isActiveCall) {
            if (!wantMute) {
                restoreRingerAfterCallIfNeeded()
                return buildResponse(
                    requestId = requestId,
                    ok = true,
                    result = JSONObject().put("ringer_silenced", false).put("state", "ringing"),
                    message = "Unmuted the incoming call ringer."
                )
            }

            // TelecomManager.silenceRinger() requires system-only MODIFY_PHONE_STATE;
            // rely on AudioManager STREAM_RING muting below for non-system apps.
            val silencedByTelecom = false

            var silencedByRingStream = false
            try {
                if (!ringMutedForIncomingCall) {
                    savedRingMutedBeforeCall = audio.isStreamMute(AudioManager.STREAM_RING)
                    savedRingVolumeBeforeCall = audio.getStreamVolume(AudioManager.STREAM_RING)
                    ringMutedForIncomingCall = true
                }
                audio.adjustStreamVolume(AudioManager.STREAM_RING, AudioManager.ADJUST_MUTE, 0)
                silencedByRingStream = audio.isStreamMute(AudioManager.STREAM_RING) ||
                    audio.getStreamVolume(AudioManager.STREAM_RING) == 0
            } catch (_: SecurityException) {
                ringMutedForIncomingCall = false
            } catch (_: Exception) {
                ringMutedForIncomingCall = false
            }

            return if (silencedByTelecom || silencedByRingStream) {
                buildResponse(
                    requestId = requestId,
                    ok = true,
                    result = JSONObject()
                        .put("ringer_silenced", true)
                        .put("state", "ringing"),
                    message = "Silenced the incoming call ringer (still ringing — say pick up to answer or decline to reject)."
                )
            } else {
                buildResponse(
                    requestId = requestId,
                    ok = false,
                    result = JSONObject().put("ringer_silenced", false).put("state", "ringing"),
                    error = "Android/Vivo blocked silencing the ringer. Enable Do Not Disturb Access in JARVIS Mobile -> Settings, or say decline to reject the call."
                )
            }
        }

        // Case 2: No active/ringing call.
        if (!isActiveCall) {
            if (!wantMute) {
                withContext(Dispatchers.Main) {
                    audio.isMicrophoneMute = false
                }
                restoreRingerAfterCallIfNeeded()
                return buildResponse(
                    requestId = requestId,
                    ok = true,
                    result = JSONObject().put("mic_muted", false).put("in_call", false),
                    message = "Unmuted (no active call right now)."
                )
            }
            return buildResponse(
                requestId = requestId,
                ok = true,
                result = JSONObject().put("mic_muted", false).put("in_call", false),
                message = "No active or ringing call to mute right now."
            )
        }

        // Case 3: Active call — toggle microphone uplink mute and verify actual hardware state.
        withContext(Dispatchers.Main) {
            audio.isMicrophoneMute = wantMute
        }
        delay(180L)
        val actualMuted = audio.isMicrophoneMute
        if (actualMuted != wantMute) {
            return buildResponse(
                requestId = requestId,
                ok = false,
                result = JSONObject().put("mic_muted", actualMuted).put("in_call", true),
                error = "Your phone's Vivo OS kept the microphone ${if (actualMuted) "MUTED" else "UNMUTED"} (Android/Vivo restricts non-dialer apps from changing call mute during a cellular call)."
            )
        }

        return buildResponse(
            requestId = requestId,
            ok = true,
            result = JSONObject().put("mic_muted", actualMuted).put("in_call", true),
            message = "Call microphone is now ${if (actualMuted) "MUTED" else "UNMUTED"}."
        )
    }

    private suspend fun handleSetSpeakerphone(requestId: String, params: JSONObject): String {
        val stateArg = params.optString("state", "toggle").trim().lowercase(Locale.ROOT)
        val audio = appContext.getSystemService(Context.AUDIO_SERVICE) as? AudioManager
            ?: return buildResponse(requestId, ok = false, error = "Audio service unavailable.")

        val currentOn = isSpeakerphoneCurrentlyOn(audio)
        val targetOn = when (stateArg) {
            "on", "true", "enable" -> true
            "off", "false", "disable" -> false
            else -> !currentOn
        }

        val tele = appContext.getSystemService(Context.TELEPHONY_SERVICE) as? TelephonyManager
        val hasPhoneState = ContextCompat.checkSelfPermission(
            appContext,
            Manifest.permission.READ_PHONE_STATE
        ) == PackageManager.PERMISSION_GRANTED
        val callStateNow = if (hasPhoneState && tele != null) mapTelephonyState(tele.callState) else lastCallState
        val inCall = callStateNow != "idle" ||
            audio.mode == AudioManager.MODE_IN_CALL ||
            audio.mode == AudioManager.MODE_IN_COMMUNICATION

        withContext(Dispatchers.Main) {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) {
                if (targetOn) {
                    val speakerDev = audio.availableCommunicationDevices
                        .firstOrNull { it.type == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER }
                    if (speakerDev != null) {
                        audio.setCommunicationDevice(speakerDev)
                    }
                    @Suppress("DEPRECATION")
                    audio.isSpeakerphoneOn = true
                } else {
                    audio.clearCommunicationDevice()
                    @Suppress("DEPRECATION")
                    audio.isSpeakerphoneOn = false
                }
            } else {
                @Suppress("DEPRECATION")
                audio.isSpeakerphoneOn = targetOn
            }
        }

        delay(180L)
        val actualOn = isSpeakerphoneCurrentlyOn(audio)
        if (actualOn != targetOn) {
            val reason = if (!inCall) {
                "No call is active right now — Android/Vivo resets speakerphone outside a call."
            } else {
                "Your phone's Vivo OS kept speakerphone ${if (actualOn) "ON" else "OFF"} (Android/Vivo restricts non-dialer apps from switching speakerphone during a cellular call)."
            }
            return buildResponse(
                requestId = requestId,
                ok = false,
                result = JSONObject().put("speakerphone_on", actualOn).put("in_call", inCall),
                error = reason
            )
        }

        return buildResponse(
            requestId = requestId,
            ok = true,
            result = JSONObject().put("speakerphone_on", actualOn).put("in_call", inCall),
            message = "Phone speakerphone is now ${if (actualOn) "ON" else "OFF"}."
        )
    }

    private suspend fun handleSetAlarm(requestId: String, params: JSONObject): String {
        val timerSeconds = params.optInt("timer_seconds", 0)
        val label = params.optString("label", "").trim()
        val inForeground = isAppInForeground() || Settings.canDrawOverlays(appContext)

        if (timerSeconds > 0) {
            val timerIntent = Intent(AlarmClock.ACTION_SET_TIMER).apply {
                putExtra(AlarmClock.EXTRA_LENGTH, timerSeconds)
                if (label.isNotBlank()) putExtra(AlarmClock.EXTRA_MESSAGE, label)
                putExtra(AlarmClock.EXTRA_SKIP_UI, true)
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            }
            if (timerIntent.resolveActivity(appContext.packageManager) == null) {
                return buildResponse(requestId, ok = false, error = "No Clock app found on phone to handle timers.")
            }
            withContext(Dispatchers.Main) {
                try {
                    appContext.startActivity(timerIntent)
                } catch (_: Exception) {
                }
                if (!inForeground) {
                    postSimpleNotification(
                        id = ALERT_NOTIFICATION_BASE_ID + 71,
                        title = "Start Timer from JARVIS",
                        body = "Tap to confirm ${timerSeconds}s timer${if (label.isNotBlank()) ": $label" else ""}",
                        tapIntent = timerIntent
                    )
                }
            }
            return buildResponse(
                requestId = requestId,
                ok = true,
                result = JSONObject().put("timer_seconds", timerSeconds).put("label", label).put("foreground", inForeground),
                message = if (inForeground) {
                    "Timer set for $timerSeconds seconds${if (label.isNotBlank()) " ($label)" else ""}."
                } else {
                    "Sent $timerSeconds-second timer request to your phone (tap the notification if Android paused Clock in background)."
                }
            )
        }

        if (!params.has("hour") || !params.has("minute")) {
            return buildResponse(requestId, ok = false, error = "Provide hour (0-23) & minute (0-59) for an alarm, or timer_seconds for a timer.")
        }
        val hour = params.optInt("hour", -1)
        val minute = params.optInt("minute", -1)
        if (hour !in 0..23 || minute !in 0..59) {
            return buildResponse(requestId, ok = false, error = "Invalid alarm time: hour must be 0-23 and minute 0-59.")
        }

        val alarmIntent = Intent(AlarmClock.ACTION_SET_ALARM).apply {
            putExtra(AlarmClock.EXTRA_HOUR, hour)
            putExtra(AlarmClock.EXTRA_MINUTES, minute)
            if (label.isNotBlank()) putExtra(AlarmClock.EXTRA_MESSAGE, label)
            putExtra(AlarmClock.EXTRA_SKIP_UI, true)
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        }
        if (alarmIntent.resolveActivity(appContext.packageManager) == null) {
            return buildResponse(requestId, ok = false, error = "No Clock app found on phone to set alarms.")
        }

        val timeText = String.format(Locale.US, "%02d:%02d", hour, minute)
        withContext(Dispatchers.Main) {
            try {
                appContext.startActivity(alarmIntent)
            } catch (_: Exception) {
            }
            if (!inForeground) {
                postSimpleNotification(
                    id = ALERT_NOTIFICATION_BASE_ID + 72,
                    title = "Set Alarm $timeText",
                    body = "Tap to save alarm${if (label.isNotBlank()) ": $label" else ""}",
                    tapIntent = alarmIntent
                )
            }
        }
        return buildResponse(
            requestId = requestId,
            ok = true,
            result = JSONObject().put("hour", hour).put("minute", minute).put("label", label).put("foreground", inForeground),
            message = if (inForeground) {
                "Alarm set for $timeText${if (label.isNotBlank()) " ($label)" else ""}."
            } else {
                "Sent alarm for $timeText to your phone (tap notification if Android kept Clock in background)."
            }
        )
    }

    private suspend fun handleReceiveFile(requestId: String, params: JSONObject): String = withContext(Dispatchers.IO) {
        val storage = secureStorage
            ?: return@withContext buildResponse(requestId, ok = false, error = "Phone storage configuration is unavailable.")
        val transferId = params.optString("transfer_id", "").trim()
        val rawName = params.optString("filename", "jarvis_file").trim().ifBlank { "jarvis_file" }
        val mimeHint = params.optString("mime_type", "application/octet-stream").trim()
        val openAfter = params.optBoolean("open_after", false)
        if (transferId.isBlank()) {
            return@withContext buildResponse(requestId, ok = false, error = "Missing transfer_id.")
        }

        val safeName = rawName.replace(Regex("[/\\\\:*?\"<>|]"), "_")
        val ext = safeName.substringAfterLast('.', "").lowercase(Locale.ROOT)
        val guessedMime = mimeHint.takeIf { it.contains("/") && it != "application/octet-stream" }
            ?: MimeTypeMap.getSingleton().getMimeTypeFromExtension(ext)
            ?: "application/octet-stream"
        val isImage = guessedMime.startsWith("image/") || ext in setOf("jpg", "jpeg", "png", "webp", "gif")

        val baseUrl = storage.serverUrl.trimEnd('/')
        if (baseUrl.isBlank()) {
            return@withContext buildResponse(requestId, ok = false, error = "Server URL is not configured on phone.")
        }

        val client = DevSslSocketFactory.applyDevTrustAllIfAllowed(
            OkHttpClient.Builder()
                .connectTimeout(15, TimeUnit.SECONDS)
                .readTimeout(120, TimeUnit.SECONDS)
                .writeTimeout(60, TimeUnit.SECONDS),
            allowSelfSigned = storage.allowSelfSignedCertificates,
            context = appContext
        ).build()

        suspend fun fetchOnce(): okhttp3.Response {
            val req = Request.Builder()
                .url("$baseUrl/api/transfer/$transferId")
                .apply {
                    storage.sessionToken?.let { header("Authorization", "Bearer $it") }
                }
                .get()
                .build()
            return client.newCall(req).execute()
        }

        var response = fetchOnce()
        if (response.code == 401 && onRefreshSession != null) {
            response.close()
            if (onRefreshSession.invoke()) {
                response = fetchOnce()
            } else {
                return@withContext buildResponse(requestId, ok = false, error = "Phone session expired during file download.")
            }
        }

        response.use { resp ->
            if (!resp.isSuccessful) {
                return@withContext buildResponse(
                    requestId,
                    ok = false,
                    error = "Failed to download '$safeName' from PC (HTTP ${resp.code})."
                )
            }
            val body = resp.body
                ?: return@withContext buildResponse(requestId, ok = false, error = "Empty file response from PC.")

            var savedContentUri: Uri? = null
            val savedFolder = if (isImage) "Pictures/JARVIS" else "Downloads/JARVIS"

            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                val resolver = appContext.contentResolver
                val collection = if (isImage) {
                    MediaStore.Images.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY)
                } else {
                    MediaStore.Downloads.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY)
                }
                val relPath = if (isImage) {
                    "${Environment.DIRECTORY_PICTURES}/JARVIS"
                } else {
                    "${Environment.DIRECTORY_DOWNLOADS}/JARVIS"
                }
                val values = ContentValues().apply {
                    put(MediaStore.MediaColumns.DISPLAY_NAME, safeName)
                    put(MediaStore.MediaColumns.MIME_TYPE, guessedMime)
                    put(MediaStore.MediaColumns.RELATIVE_PATH, relPath)
                    put(MediaStore.MediaColumns.IS_PENDING, 1)
                }
                val itemUri = resolver.insert(collection, values)
                    ?: return@withContext buildResponse(requestId, ok = false, error = "Could not create file in $savedFolder.")
                try {
                    resolver.openOutputStream(itemUri)?.use { out ->
                        body.byteStream().use { inp ->
                            inp.copyTo(out)
                        }
                    } ?: throw IllegalStateException("Output stream null")
                    val doneValues = ContentValues().apply {
                        put(MediaStore.MediaColumns.IS_PENDING, 0)
                    }
                    resolver.update(itemUri, doneValues, null, null)
                    savedContentUri = itemUri
                } catch (e: Exception) {
                    try {
                        resolver.delete(itemUri, null, null)
                    } catch (_: Exception) {
                    }
                    return@withContext buildResponse(
                        requestId,
                        ok = false,
                        error = "Failed saving '$safeName': ${e.localizedMessage ?: "write error"}"
                    )
                }
            } else {
                val baseDir = Environment.getExternalStoragePublicDirectory(
                    if (isImage) Environment.DIRECTORY_PICTURES else Environment.DIRECTORY_DOWNLOADS
                )
                val jarvisDir = File(baseDir, "JARVIS").apply { mkdirs() }
                val destFile = File(jarvisDir, safeName)
                FileOutputStream(destFile).use { out ->
                    body.byteStream().use { inp ->
                        inp.copyTo(out)
                    }
                }
                MediaScannerConnection.scanFile(
                    appContext,
                    arrayOf(destFile.absolutePath),
                    arrayOf(guessedMime),
                    null
                )
            }

            val viewIntent = if (savedContentUri != null) {
                Intent(Intent.ACTION_VIEW).apply {
                    setDataAndType(savedContentUri, guessedMime)
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_GRANT_READ_URI_PERMISSION)
                }
            } else {
                Intent(appContext, MainActivity::class.java).apply {
                    addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP)
                }
            }

            val notifId = FILE_NOTIFICATION_BASE_ID + ((System.currentTimeMillis() and 0xFF).toInt())
            if (savedContentUri != null) {
                lastReceivedUri = savedContentUri
                lastReceivedMime = guessedMime
                lastReceivedName = safeName
            }
            postSimpleNotification(
                id = notifId,
                title = "JARVIS received a file",
                body = "Saved $safeName to $savedFolder (tap to open)",
                tapIntent = viewIntent
            )

            var openedNow = false
            if (openAfter && savedContentUri != null) {
                try {
                    appContext.startActivity(viewIntent)
                    openedNow = true
                } catch (_: Exception) {
                }
            }

            val resultJson = JSONObject().apply {
                put("filename", safeName)
                put("saved_folder", savedFolder)
                put("mime_type", guessedMime)
                put("opened_immediately", openedNow)
                if (savedContentUri != null) put("uri", savedContentUri.toString())
            }
            buildResponse(
                requestId = requestId,
                ok = true,
                result = resultJson,
                message = "Saved '$safeName' to $savedFolder on your phone."
            )
        }
    }

    private suspend fun handleUploadLatestMedia(requestId: String, params: JSONObject): String = withContext(Dispatchers.IO) {
        val uploader = api
            ?: return@withContext buildResponse(requestId, ok = false, error = "Upload API is unavailable on phone.")

        val neededPerm = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            Manifest.permission.READ_MEDIA_IMAGES
        } else {
            Manifest.permission.READ_EXTERNAL_STORAGE
        }
        val granted = ContextCompat.checkSelfPermission(appContext, neededPerm) == PackageManager.PERMISSION_GRANTED
        if (!granted) {
            return@withContext buildResponse(
                requestId,
                ok = false,
                error = "Photo access permission is needed on your phone. Allow Photos & Videos permission for JARVIS in Settings, or use the paperclip button in the app."
            )
        }

        val kind = params.optString("kind", "latest_photo").trim().lowercase(Locale.ROOT)
        val wantScreenshot = kind.contains("screenshot")

        val projection = arrayOf(
            MediaStore.Images.Media._ID,
            MediaStore.Images.Media.DISPLAY_NAME,
            MediaStore.Images.Media.BUCKET_DISPLAY_NAME,
            MediaStore.Images.Media.DATE_MODIFIED
        )

        var targetUri: Uri? = null
        var targetName = ""
        val collection = MediaStore.Images.Media.EXTERNAL_CONTENT_URI
        val sortOrder = "${MediaStore.Images.Media.DATE_MODIFIED} DESC"

        appContext.contentResolver.query(collection, projection, null, null, sortOrder)?.use { cursor ->
            val idIdx = cursor.getColumnIndexOrThrow(MediaStore.Images.Media._ID)
            val nameIdx = cursor.getColumnIndex(MediaStore.Images.Media.DISPLAY_NAME)
            val bucketIdx = cursor.getColumnIndex(MediaStore.Images.Media.BUCKET_DISPLAY_NAME)

            var firstUri: Uri? = null
            var firstName = ""
            while (cursor.moveToNext()) {
                val id = cursor.getLong(idIdx)
                val uri = ContentUris.withAppendedId(collection, id)
                val name = if (nameIdx >= 0) cursor.getString(nameIdx).orEmpty() else "image_$id.jpg"
                val bucket = if (bucketIdx >= 0) cursor.getString(bucketIdx).orEmpty() else ""

                if (firstUri == null) {
                    firstUri = uri
                    firstName = name
                }
                if (wantScreenshot) {
                    val isShot = bucket.contains("screenshot", ignoreCase = true) ||
                        name.contains("screenshot", ignoreCase = true)
                    if (isShot) {
                        targetUri = uri
                        targetName = name
                        break
                    }
                } else {
                    targetUri = uri
                    targetName = name
                    break
                }
            }
            if (targetUri == null && firstUri != null) {
                targetUri = firstUri
                targetName = firstName
            }
        }

        val chosenUri = targetUri
            ?: return@withContext buildResponse(requestId, ok = false, error = "No photos or screenshots found on your phone.")

        val uploadRes = uploader.uploadUriToPc(
            contentResolver = appContext.contentResolver,
            uri = chosenUri,
            filenameHint = targetName,
            onRefreshSession = onRefreshSession
        )

        uploadRes.fold(
            onSuccess = { uploaded ->
                val resultJson = JSONObject().apply {
                    put("filename", uploaded.name)
                    put("size", uploaded.size)
                    put("saved_to", uploaded.savedTo)
                }
                buildResponse(
                    requestId = requestId,
                    ok = true,
                    result = resultJson,
                    message = "Sent '${uploaded.name}' from your phone to PC (saved in Downloads/JARVIS Received)."
                )
            },
            onFailure = { err ->
                buildResponse(
                    requestId = requestId,
                    ok = false,
                    error = err.localizedMessage ?: "Failed uploading photo from phone."
                )
            }
        )
    }

    private suspend fun handleCapturePhoneScreenshot(requestId: String): String = withContext(Dispatchers.IO) {
        val uploader = api
            ?: return@withContext buildResponse(requestId, ok = false, error = "Upload API is unavailable on phone.")

        val shotRes = JarvisAccessibilityService.captureScreenJpegBytes(appContext)
        val jpegBytes = shotRes.getOrElse { err ->
            return@withContext buildResponse(
                requestId = requestId,
                ok = false,
                error = err.message ?: "Phone Screen Capture is not enabled yet. Enable 'JARVIS Screen Capture' in Settings -> Phone Screen Capture."
            )
        }

        val stamp = SimpleDateFormat("yyyyMMdd_HHmmss", Locale.US).format(Date())
        val filename = "Phone_Screenshot_$stamp.jpg"
        val uploadRes = uploader.uploadBytesToPc(
            bytes = jpegBytes,
            filename = filename,
            mimeType = "image/jpeg",
            onRefreshSession = onRefreshSession
        )

        uploadRes.fold(
            onSuccess = { uploaded ->
                val resultJson = JSONObject().apply {
                    put("filename", uploaded.name)
                    put("size", uploaded.size)
                    put("saved_to", uploaded.savedTo)
                }
                buildResponse(
                    requestId = requestId,
                    ok = true,
                    result = resultJson,
                    message = "Captured your phone screen and sent '${uploaded.name}' to your PC."
                )
            },
            onFailure = { err ->
                buildResponse(
                    requestId = requestId,
                    ok = false,
                    error = err.localizedMessage ?: "Failed sending phone screenshot to PC."
                )
            }
        )
    }

    private suspend fun handleOpenLastReceivedFile(requestId: String, params: JSONObject): String = withContext(Dispatchers.IO) {
        val hint = params.optString("filename", "").trim().lowercase(Locale.ROOT)
        var targetUri: Uri? = if (hint.isBlank() || lastReceivedName.lowercase(Locale.ROOT).contains(hint)) {
            lastReceivedUri
        } else {
            null
        }
        var targetMime = lastReceivedMime
        var targetName = lastReceivedName

        if (targetUri == null && Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            val collections = listOf(
                MediaStore.Downloads.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY) to "application/octet-stream",
                MediaStore.Images.Media.getContentUri(MediaStore.VOLUME_EXTERNAL_PRIMARY) to "image/*"
            )
            var bestMod = -1L
            val proj = arrayOf(
                MediaStore.MediaColumns._ID,
                MediaStore.MediaColumns.DISPLAY_NAME,
                MediaStore.MediaColumns.MIME_TYPE,
                MediaStore.MediaColumns.DATE_MODIFIED,
                MediaStore.MediaColumns.RELATIVE_PATH
            )
            for ((col, fallbackMime) in collections) {
                try {
                    appContext.contentResolver.query(
                        col,
                        proj,
                        "${MediaStore.MediaColumns.RELATIVE_PATH} LIKE ?",
                        arrayOf("%JARVIS%"),
                        "${MediaStore.MediaColumns.DATE_MODIFIED} DESC"
                    )?.use { cursor ->
                        val idIdx = cursor.getColumnIndexOrThrow(MediaStore.MediaColumns._ID)
                        val nameIdx = cursor.getColumnIndex(MediaStore.MediaColumns.DISPLAY_NAME)
                        val mimeIdx = cursor.getColumnIndex(MediaStore.MediaColumns.MIME_TYPE)
                        val modIdx = cursor.getColumnIndex(MediaStore.MediaColumns.DATE_MODIFIED)
                        while (cursor.moveToNext()) {
                            val name = if (nameIdx >= 0) cursor.getString(nameIdx).orEmpty() else ""
                            if (hint.isNotBlank() && !name.lowercase(Locale.ROOT).contains(hint)) continue
                            val mod = if (modIdx >= 0) cursor.getLong(modIdx) else 0L
                            if (mod >= bestMod) {
                                bestMod = mod
                                targetUri = ContentUris.withAppendedId(col, cursor.getLong(idIdx))
                                targetName = name
                                targetMime = if (mimeIdx >= 0) cursor.getString(mimeIdx) ?: fallbackMime else fallbackMime
                            }
                            break
                        }
                    }
                } catch (_: Exception) {
                }
            }
        }

        val uri = targetUri
            ?: return@withContext buildResponse(
                requestId = requestId,
                ok = false,
                error = "No recently received file found on your phone."
            )

        val openIntent = Intent(Intent.ACTION_VIEW).apply {
            setDataAndType(uri, targetMime.ifBlank { "*/*" })
            addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_GRANT_READ_URI_PERMISSION)
        }
        return@withContext try {
            appContext.startActivity(openIntent)
            buildResponse(
                requestId = requestId,
                ok = true,
                result = JSONObject().apply { put("filename", targetName) },
                message = "Opened '${targetName.ifBlank { "received file" }}' on your phone."
            )
        } catch (_: Exception) {
            postSimpleNotification(
                id = FILE_NOTIFICATION_BASE_ID + 99,
                title = "Open ${targetName.ifBlank { "file" }}",
                body = "Tap to open the received file on your phone",
                tapIntent = openIntent
            )
            buildResponse(
                requestId = requestId,
                ok = true,
                result = JSONObject().apply { put("filename", targetName) },
                message = "Posted a tap-to-open notification for '${targetName.ifBlank { "received file" }}' on your phone."
            )
        }
    }

    private fun postSimpleNotification(id: Int, title: String, body: String, tapIntent: Intent) {
        if (!canPostNotifications()) return
        ensureAlertNotificationChannel()
        val pending = PendingIntent.getActivity(
            appContext,
            id,
            tapIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )
        val notif = NotificationCompat.Builder(appContext, ALERT_CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle(title)
            .setContentText(body)
            .setStyle(NotificationCompat.BigTextStyle().bigText(body))
            .setPriority(NotificationCompat.PRIORITY_HIGH)
            .setAutoCancel(true)
            .setContentIntent(pending)
            .build()

        try {
            NotificationManagerCompat.from(appContext).notify(id, notif)
        } catch (_: SecurityException) {
        }
    }

    private fun canPostNotifications(): Boolean {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            val granted = ContextCompat.checkSelfPermission(
                appContext,
                android.Manifest.permission.POST_NOTIFICATIONS
            ) == PackageManager.PERMISSION_GRANTED
            if (!granted) return false
        }
        return NotificationManagerCompat.from(appContext).areNotificationsEnabled()
    }

    private fun isAppInForeground(): Boolean {
        val am = appContext.getSystemService(Context.ACTIVITY_SERVICE) as? ActivityManager ?: return false
        val processes = am.runningAppProcesses ?: return false
        val myPkg = appContext.packageName
        return processes.any {
            it.processName == myPkg &&
                it.importance == ActivityManager.RunningAppProcessInfo.IMPORTANCE_FOREGROUND
        }
    }

    private fun handleGetUiTree(requestId: String, params: JSONObject): String {
        val maxNodes = params.optInt("max_nodes", 120)
        val res = JarvisAccessibilityService.getUiTreeJson(maxNodes)
        return res.fold(
            onSuccess = { tree ->
                val count = tree.optInt("node_count", 0)
                buildResponse(requestId, ok = true, result = tree, message = "Read $count UI nodes from active screen.")
            },
            onFailure = { e ->
                buildResponse(requestId, ok = false, error = e.localizedMessage ?: "Failed to read UI tree.")
            }
        )
    }

    private suspend fun handleTap(requestId: String, params: JSONObject): String {
        val x = params.optDouble("x", Double.NaN)
        val y = params.optDouble("y", Double.NaN)
        if (x.isNaN() || y.isNaN()) {
            return buildResponse(requestId, ok = false, error = "Both 'x' and 'y' coordinates are required.")
        }
        val res = JarvisAccessibilityService.tapAt(x.toFloat(), y.toFloat())
        return res.fold(
            onSuccess = {
                buildResponse(
                    requestId,
                    ok = true,
                    result = JSONObject().put("x", x.toInt()).put("y", y.toInt()),
                    message = "Tapped (${x.toInt()}, ${y.toInt()})."
                )
            },
            onFailure = { e ->
                buildResponse(requestId, ok = false, error = e.localizedMessage ?: "Tap failed.")
            }
        )
    }

    private suspend fun handleClickText(requestId: String, params: JSONObject): String {
        val query = params.optString("query", params.optString("text", "")).trim()
        if (query.isBlank()) {
            return buildResponse(requestId, ok = false, error = "Parameter 'query' is required.")
        }
        val res = JarvisAccessibilityService.clickByText(query)
        return res.fold(
            onSuccess = { label ->
                buildResponse(
                    requestId,
                    ok = true,
                    result = JSONObject().put("clicked", label),
                    message = "Clicked '$label'."
                )
            },
            onFailure = { e ->
                buildResponse(requestId, ok = false, error = e.localizedMessage ?: "Element not found.")
            }
        )
    }

    private suspend fun handleSwipe(requestId: String, params: JSONObject): String {
        val dir = params.optString("direction", "").trim()
        val x1 = if (params.has("x1") && !params.isNull("x1")) params.optDouble("x1").toFloat() else null
        val y1 = if (params.has("y1") && !params.isNull("y1")) params.optDouble("y1").toFloat() else null
        val x2 = if (params.has("x2") && !params.isNull("x2")) params.optDouble("x2").toFloat() else null
        val y2 = if (params.has("y2") && !params.isNull("y2")) params.optDouble("y2").toFloat() else null
        val durationMs = params.optLong("duration_ms", 320L)
        val res = JarvisAccessibilityService.swipe(dir, x1, y1, x2, y2, durationMs)
        return res.fold(
            onSuccess = {
                val label = if (dir.isNotBlank()) dir else "custom"
                buildResponse(requestId, ok = true, message = "Swiped $label.")
            },
            onFailure = { e ->
                buildResponse(requestId, ok = false, error = e.localizedMessage ?: "Swipe failed.")
            }
        )
    }

    private fun handleTypeText(requestId: String, params: JSONObject): String {
        val text = params.optString("text", "")
        if (text.isEmpty()) {
            return buildResponse(requestId, ok = false, error = "Parameter 'text' is required.")
        }
        val nodeIndex = if (params.has("node_index") && !params.isNull("node_index")) {
            params.optInt("node_index")
        } else {
            null
        }
        val res = JarvisAccessibilityService.typeText(text, nodeIndex)
        return res.fold(
            onSuccess = { msg -> buildResponse(requestId, ok = true, message = msg) },
            onFailure = { e -> buildResponse(requestId, ok = false, error = e.localizedMessage ?: "Type failed.") }
        )
    }

    private fun handleGlobalAction(requestId: String, params: JSONObject): String {
        val actionName = params.optString("global_action", params.optString("action", "")).trim()
        val res = JarvisAccessibilityService.performNamedGlobalAction(actionName)
        return res.fold(
            onSuccess = { msg -> buildResponse(requestId, ok = true, message = msg) },
            onFailure = { e -> buildResponse(requestId, ok = false, error = e.localizedMessage ?: "Global action failed.") }
        )
    }

    private fun handleOpenApp(requestId: String, params: JSONObject): String {
        val pkgInput = params.optString("package_name", "").trim()
        val appName = params.optString("app_name", params.optString("name", "")).trim()
        val pm = appContext.packageManager

        var targetPkg: String? = null
        var targetLabel: String = pkgInput.ifBlank { appName }

        if (pkgInput.isNotBlank()) {
            targetPkg = pkgInput
        } else if (appName.isNotBlank()) {
            val needle = appName.lowercase(Locale.ROOT)
            val apps = try {
                pm.getInstalledApplications(PackageManager.GET_META_DATA)
            } catch (_: Exception) {
                emptyList()
            }
            var bestMatch: Pair<String, String>? = null
            for (info in apps) {
                if (pm.getLaunchIntentForPackage(info.packageName) == null) continue
                val label = try { pm.getApplicationLabel(info).toString() } catch (_: Exception) { info.packageName }
                val lower = label.lowercase(Locale.ROOT)
                if (lower == needle) {
                    bestMatch = info.packageName to label
                    break
                }
                if (bestMatch == null && (lower.contains(needle) || info.packageName.lowercase(Locale.ROOT).contains(needle))) {
                    bestMatch = info.packageName to label
                }
            }
            targetPkg = bestMatch?.first
            if (bestMatch != null) targetLabel = bestMatch.second
        } else {
            return buildResponse(requestId, ok = false, error = "Provide 'app_name' or 'package_name'.")
        }

        val resolvedPkg = targetPkg
            ?: return buildResponse(requestId, ok = false, error = "No launchable app found matching '$appName'.")

        val launchIntent = pm.getLaunchIntentForPackage(resolvedPkg)
            ?: return buildResponse(requestId, ok = false, error = "App '$resolvedPkg' cannot be launched.")

        return try {
            launchIntent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
            appContext.startActivity(launchIntent)
            buildResponse(
                requestId,
                ok = true,
                result = JSONObject().put("package_name", resolvedPkg).put("app_name", targetLabel),
                message = "Opened $targetLabel."
            )
        } catch (e: Exception) {
            buildResponse(requestId, ok = false, error = e.localizedMessage ?: "Could not launch $targetLabel.")
        }
    }

    private fun handleSetBrightness(requestId: String, params: JSONObject): String {
        val level = params.optInt("level", -1).coerceIn(0, 100)
        if (!Settings.System.canWrite(appContext)) {
            return buildResponse(
                requestId,
                ok = false,
                error = "Modify System Settings permission is required to change brightness. Open Settings -> Apps -> JARVIS Mobile -> Modify system settings."
            )
        }
        return try {
            Settings.System.putInt(
                appContext.contentResolver,
                Settings.System.SCREEN_BRIGHTNESS_MODE,
                Settings.System.SCREEN_BRIGHTNESS_MODE_MANUAL
            )
            val raw = ((level / 100.0) * 255.0).roundToInt().coerceIn(0, 255)
            Settings.System.putInt(appContext.contentResolver, Settings.System.SCREEN_BRIGHTNESS, raw)
            buildResponse(
                requestId,
                ok = true,
                result = JSONObject().put("level", level),
                message = "Screen brightness set to $level%."
            )
        } catch (e: Exception) {
            buildResponse(requestId, ok = false, error = e.localizedMessage ?: "Failed to set brightness.")
        }
    }

    private fun handleClipboardSync(requestId: String, params: JSONObject): String {
        val mode = params.optString("mode", if (params.has("text")) "set" else "get").trim().lowercase(Locale.ROOT)
        val cm = appContext.getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
            ?: return buildResponse(requestId, ok = false, error = "Clipboard service unavailable.")
        return try {
            if (mode == "set") {
                val text = params.optString("text", "")
                val clip = ClipData.newPlainText("JARVIS", text)
                cm.setPrimaryClip(clip)
                buildResponse(requestId, ok = true, result = JSONObject().put("mode", "set"), message = "Copied text to phone clipboard.")
            } else {
                val clipText = cm.primaryClip?.takeIf { it.itemCount > 0 }?.getItemAt(0)?.coerceToText(appContext)?.toString().orEmpty()
                buildResponse(
                    requestId,
                    ok = true,
                    result = JSONObject().put("mode", "get").put("text", clipText),
                    message = if (clipText.isNotEmpty()) clipText else "Phone clipboard is empty."
                )
            }
        } catch (e: Exception) {
            buildResponse(requestId, ok = false, error = e.localizedMessage ?: "Clipboard sync failed.")
        }
    }

    private fun buildResponse(
        requestId: String,
        ok: Boolean,
        result: JSONObject = JSONObject(),
        message: String = "",
        error: String? = null
    ): String {
        return JSONObject().apply {
            put("type", "phone_response")
            put("request_id", requestId)
            put("ok", ok)
            put("result", result)
            put("message", message)
            if (error != null) put("error", error) else put("error", JSONObject.NULL)
        }.toString()
    }
}
