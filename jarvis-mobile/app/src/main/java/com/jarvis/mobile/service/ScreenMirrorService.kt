package com.jarvis.mobile.service

import android.app.Activity
import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.graphics.Bitmap
import android.graphics.PixelFormat
import android.hardware.display.DisplayManager
import android.hardware.display.VirtualDisplay
import android.media.ImageReader
import android.media.projection.MediaProjection
import android.media.projection.MediaProjectionManager
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.os.IBinder
import android.util.Base64
import android.util.Log
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import com.jarvis.mobile.JarvisApplication
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.launch
import org.json.JSONObject
import java.io.ByteArrayOutputStream

class ScreenMirrorService : Service() {

    companion object {
        const val ACTION_START = "com.jarvis.mobile.action.START_MIRROR"
        const val ACTION_STOP = "com.jarvis.mobile.action.STOP_MIRROR"
        const val EXTRA_RESULT_CODE = "result_code"
        const val EXTRA_RESULT_DATA = "result_data"

        private const val CHANNEL_ID = "jarvis_screen_mirror"
        private const val NOTIF_ID = 4002
        private const val TARGET_WIDTH = 720
        private const val JPEG_QUALITY = 60
        private const val MIN_FRAME_INTERVAL_MS = 55L // ~18 FPS

        @Volatile var isStreaming = false
            private set

        /** Execute normalized [0.0-1.0] remote input on Android via JarvisAccessibilityService. */
        suspend fun executeMobileInput(context: Context, msg: JSONObject) {
            val dm = context.resources.displayMetrics
            val w = dm.widthPixels.toFloat()
            val h = dm.heightPixels.toFloat()
            when (msg.optString("action", "").lowercase()) {
                "tap" -> {
                    val x = (msg.optDouble("x", 0.5).toFloat() * w).coerceIn(0f, w)
                    val y = (msg.optDouble("y", 0.5).toFloat() * h).coerceIn(0f, h)
                    JarvisAccessibilityService.tapAt(x, y)
                }
                "swipe" -> {
                    val x1 = (msg.optDouble("x", 0.5).toFloat() * w).coerceIn(0f, w)
                    val y1 = (msg.optDouble("y", 0.7).toFloat() * h).coerceIn(0f, h)
                    val x2 = (msg.optDouble("x2", 0.5).toFloat() * w).coerceIn(0f, w)
                    val y2 = (msg.optDouble("y2", 0.3).toFloat() * h).coerceIn(0f, h)
                    JarvisAccessibilityService.swipe("", x1, y1, x2, y2, 300L)
                }
                "text" -> {
                    val txt = msg.optString("text", "")
                    if (txt.isNotEmpty()) {
                        JarvisAccessibilityService.typeText(txt)
                    }
                }
                "home" -> JarvisAccessibilityService.performNamedGlobalAction("home")
                "back" -> JarvisAccessibilityService.performNamedGlobalAction("back")
            }
        }
    }

    private var projection: MediaProjection? = null
    private var virtualDisplay: VirtualDisplay? = null
    private var imageReader: ImageReader? = null
    private var handlerThread: HandlerThread? = null
    private var lastFrameMs = 0L
    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    override fun onCreate() {
        super.onCreate()
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager
        if (nm != null && nm.getNotificationChannel(CHANNEL_ID) == null) {
            nm.createNotificationChannel(
                NotificationChannel(CHANNEL_ID, "JARVIS Screen Mirror", NotificationManager.IMPORTANCE_LOW)
            )
        }
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            stopMirroring()
            stopSelf()
            return START_NOT_STICKY
        }

        val notif: Notification = NotificationCompat.Builder(this, CHANNEL_ID)
            .setContentTitle("JARVIS Screen Mirror Active")
            .setContentText("Streaming phone screen over Tailscale")
            .setSmallIcon(android.R.drawable.ic_menu_view)
            .setOngoing(true)
            .build()

        try {
            ServiceCompat.startForeground(
                this,
                NOTIF_ID,
                notif,
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
                    ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PROJECTION
                } else {
                    0
                }
            )
        } catch (e: Exception) {
            Log.e("ScreenMirrorService", "startForeground failed: ${e.message}", e)
            stopSelf()
            return START_NOT_STICKY
        }

        val resultCode = intent?.getIntExtra(EXTRA_RESULT_CODE, Activity.RESULT_CANCELED) ?: Activity.RESULT_CANCELED
        val resultData: Intent? = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            intent?.getParcelableExtra(EXTRA_RESULT_DATA, Intent::class.java)
        } else {
            @Suppress("DEPRECATION")
            intent?.getParcelableExtra(EXTRA_RESULT_DATA)
        }

        if (resultCode == Activity.RESULT_OK && resultData != null) {
            try {
                startMirroring(resultCode, resultData)
            } catch (e: Exception) {
                Log.e("ScreenMirrorService", "startMirroring failed: ${e.message}", e)
                stopMirroring()
                stopSelf()
            }
        }
        return START_NOT_STICKY
    }

    private fun startMirroring(resultCode: Int, data: Intent) {
        stopMirroring()
        val mpm = getSystemService(Context.MEDIA_PROJECTION_SERVICE) as MediaProjectionManager
        val mp = mpm.getMediaProjection(resultCode, data) ?: return
        projection = mp

        val dm = resources.displayMetrics
        val aspect = dm.heightPixels.toFloat() / dm.widthPixels.coerceAtLeast(1).toFloat()
        val capW = TARGET_WIDTH
        val capH = (capW * aspect).toInt().coerceAtLeast(320)

        val thread = HandlerThread("jarvis-mirror").also { it.start() }
        handlerThread = thread
        val handler = Handler(thread.looper)

        // Android 14+ REQUIRES registering a MediaProjection.Callback BEFORE createVirtualDisplay().
        mp.registerCallback(object : MediaProjection.Callback() {
            override fun onStop() {
                super.onStop()
                Log.i("ScreenMirrorService", "MediaProjection stopped by system/user")
                stopMirroring()
                stopSelf()
            }
        }, handler)

        val reader = ImageReader.newInstance(capW, capH, PixelFormat.RGBA_8888, 2)
        imageReader = reader
        val app = application as? JarvisApplication

        reader.setOnImageAvailableListener({ ir ->
            val now = System.currentTimeMillis()
            val img = try { ir.acquireLatestImage() } catch (_: Exception) { null } ?: return@setOnImageAvailableListener
            if (now - lastFrameMs < MIN_FRAME_INTERVAL_MS) {
                img.close()
                return@setOnImageAvailableListener
            }
            lastFrameMs = now
            try {
                val plane = img.planes[0]
                val buffer = plane.buffer
                val pixelStride = plane.pixelStride
                val rowStride = plane.rowStride
                val rowPadding = rowStride - pixelStride * capW
                val bmp = Bitmap.createBitmap(
                    capW + rowPadding / pixelStride,
                    capH,
                    Bitmap.Config.ARGB_8888
                )
                bmp.copyPixelsFromBuffer(buffer)
                val cropped = Bitmap.createBitmap(bmp, 0, 0, capW, capH)
                if (cropped !== bmp) bmp.recycle()

                val out = ByteArrayOutputStream()
                cropped.compress(Bitmap.CompressFormat.JPEG, JPEG_QUALITY, out)
                cropped.recycle()
                val b64 = Base64.encodeToString(out.toByteArray(), Base64.NO_WRAP)
                serviceScope.launch {
                    app?.webSocket?.sendMobileScreenFrame(b64)
                }
            } catch (_: Exception) {
            } finally {
                img.close()
            }
        }, handler)

        virtualDisplay = mp.createVirtualDisplay(
            "JARVIS_Mirror",
            capW,
            capH,
            dm.densityDpi,
            DisplayManager.VIRTUAL_DISPLAY_FLAG_AUTO_MIRROR,
            reader.surface,
            null,
            handler
        )
        isStreaming = true
    }

    private fun stopMirroring() {
        isStreaming = false
        try { virtualDisplay?.release() } catch (_: Exception) {}
        virtualDisplay = null
        try { imageReader?.close() } catch (_: Exception) {}
        imageReader = null
        try { projection?.stop() } catch (_: Exception) {}
        projection = null
        try { handlerThread?.quitSafely() } catch (_: Exception) {}
        handlerThread = null
    }

    override fun onDestroy() {
        stopMirroring()
        serviceScope.cancel()
        super.onDestroy()
    }

    override fun onBind(intent: Intent?): IBinder? = null
}
