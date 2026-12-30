package com.jarvis.mobile.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import java.security.MessageDigest
import android.content.pm.ServiceInfo
import android.os.Build
import android.os.IBinder
import androidx.core.app.NotificationCompat
import com.jarvis.mobile.JarvisApplication
import com.jarvis.mobile.MainActivity
import com.jarvis.mobile.model.PcLockState
import com.jarvis.mobile.model.PcPowerState
import com.jarvis.mobile.model.PcStatus
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch

class JarvisLinkService : Service() {

    companion object {
        const val ACTION_START = "com.jarvis.mobile.action.START_LINK_SERVICE"
        const val ACTION_STOP = "com.jarvis.mobile.action.STOP_LINK_SERVICE"

        private const val CHANNEL_ID = "jarvis_link"
        private const val CHANNEL_NAME = "JARVIS Background Link"
        private const val NOTIFICATION_ID = 4001
    }

    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.Main.immediate)
    @Volatile private var statusCollectorStarted = false
    @Volatile private var lastClipHash: String = ""
    private var clipListener: ClipboardManager.OnPrimaryClipChangedListener? = null

    private fun clipHash(text: String): String {
        val digest = MessageDigest.getInstance("SHA-256").digest(text.toByteArray(Charsets.UTF_8))
        return digest.joinToString("") { "%02x".format(it) }.take(24)
    }

    override fun onCreate() {
        super.onCreate()
        ensureChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            (application as? JarvisApplication)?.secureStorage?.backgroundLinkEnabled = false
            stopForeground(STOP_FOREGROUND_REMOVE)
            stopSelf()
            return START_NOT_STICKY
        }

        val notification = buildNotification()
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            startForeground(
                NOTIFICATION_ID,
                notification,
                ServiceInfo.FOREGROUND_SERVICE_TYPE_DATA_SYNC
            )
        } else {
            startForeground(NOTIFICATION_ID, notification)
        }

        val app = application as? JarvisApplication
        app?.ensureConnectedIfPaired()
        if (app != null && !statusCollectorStarted) {
            statusCollectorStarted = true
            serviceScope.launch {
                app.webSocket.pcStatus.collect { status ->
                    val nm = getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager
                    nm?.notify(NOTIFICATION_ID, buildNotification(status))
                }
            }
            val cm = getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
            if (cm != null && clipListener == null) {
                val listener = ClipboardManager.OnPrimaryClipChangedListener {
                    try {
                        val txt = cm.primaryClip
                            ?.takeIf { it.itemCount > 0 }
                            ?.getItemAt(0)
                            ?.coerceToText(this@JarvisLinkService)
                            ?.toString()
                            ?.trim()
                            .orEmpty()
                        if (txt.isNotEmpty() && txt.length <= 8000) {
                            val h = clipHash(txt)
                            if (h != lastClipHash) {
                                lastClipHash = h
                                app.webSocket.sendClipboardSync(txt, h)
                            }
                        }
                    } catch (_: Exception) {
                    }
                }
                clipListener = listener
                cm.addPrimaryClipChangedListener(listener)
            }
            serviceScope.launch {
                app.webSocket.remoteClipboard.collect { (text, remoteHash) ->
                    val h = remoteHash.ifBlank { clipHash(text) }
                    if (h != lastClipHash && text.isNotEmpty()) {
                        lastClipHash = h
                        try {
                            cm?.setPrimaryClip(ClipData.newPlainText("JARVIS", text))
                        } catch (_: Exception) {
                        }
                    }
                }
            }
            serviceScope.launch(Dispatchers.IO) {
                app.webSocket.mobileInputEvents.collect { evt ->
                    try {
                        ScreenMirrorService.executeMobileInput(this@JarvisLinkService, evt)
                    } catch (_: Exception) {
                    }
                }
            }
        }

        return START_STICKY
    }

    override fun onDestroy() {
        clipListener?.let { listener ->
            try {
                val cm = getSystemService(Context.CLIPBOARD_SERVICE) as? ClipboardManager
                cm?.removePrimaryClipChangedListener(listener)
            } catch (_: Exception) {
            }
        }
        clipListener = null
        serviceScope.cancel()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    private fun ensureChannel() {
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager ?: return
        if (nm.getNotificationChannel(CHANNEL_ID) == null) {
            val channel = NotificationChannel(
                CHANNEL_ID,
                CHANNEL_NAME,
                NotificationManager.IMPORTANCE_LOW
            ).apply {
                description = "Keeps JARVIS Mobile connected to your Windows PC in the background"
                setShowBadge(false)
            }
            nm.createNotificationChannel(channel)
        }
    }

    private fun buildNotification(pcStatus: PcStatus? = null): Notification {
        val openIntent = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_SINGLE_TOP
        }
        val openPending = PendingIntent.getActivity(
            this,
            1,
            openIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val stopIntent = Intent(this, JarvisLinkService::class.java).apply {
            action = ACTION_STOP
        }
        val stopPending = PendingIntent.getService(
            this,
            2,
            stopIntent,
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE
        )

        val statusLine = when {
            pcStatus == null || pcStatus.power == PcPowerState.SLEEPING -> "PC Sleeping — Standby"
            pcStatus.lockState == PcLockState.LOCKED -> "PC Online • Locked"
            pcStatus.lockState == PcLockState.UNLOCKED -> "PC Online • Unlocked"
            else -> "PC Online"
        }

        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.stat_notify_sync)
            .setContentTitle("JARVIS Link Active")
            .setContentText(statusLine)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setOngoing(true)
            .setContentIntent(openPending)
            .addAction(android.R.drawable.ic_menu_close_clear_cancel, "Turn Off", stopPending)
            .build()
    }
}
