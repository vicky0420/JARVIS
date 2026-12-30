package com.jarvis.mobile.ui.lens

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.ImageFormat
import android.graphics.Matrix
import android.graphics.Rect
import android.graphics.RectF
import android.graphics.SurfaceTexture
import android.hardware.camera2.CameraCaptureSession
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraDevice
import android.hardware.camera2.CameraManager
import android.hardware.camera2.CameraMetadata
import android.hardware.camera2.CaptureRequest
import android.hardware.camera2.CaptureResult
import android.hardware.camera2.TotalCaptureResult
import android.hardware.camera2.params.MeteringRectangle
import android.media.ExifInterface
import android.media.ImageReader
import android.os.Build
import android.os.Handler
import android.os.HandlerThread
import android.util.Size
import android.view.Surface
import android.view.TextureView
import android.view.WindowManager
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import kotlin.coroutines.resume
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * Self-contained Camera2 rear-camera controller for JARVIS Lens Mode.
 *
 * All frames stay strictly in memory (ByteArray JPEG); nothing is written to disk.
 * Releases camera hardware immediately on close() or lifecycle pause.
 */
class CameraLensController(private val context: Context) {

    private val appContext = context.applicationContext
    private val cameraManager = appContext.getSystemService(Context.CAMERA_SERVICE) as CameraManager

    private var backgroundThread: HandlerThread? = null
    private var backgroundHandler: Handler? = null

    @Volatile private var cameraDevice: CameraDevice? = null
    @Volatile private var captureSession: CameraCaptureSession? = null
    @Volatile private var imageReader: ImageReader? = null
    @Volatile private var previewSurface: Surface? = null
    @Volatile private var activeTextureView: TextureView? = null

    private var cameraId: String? = null
    private var previewSize: Size = Size(1280, 720)
    private var jpegSize: Size = Size(1280, 960)
    private var sensorOrientation: Int = 90
    private var activeArraySize: Rect? = null
    private var hasFlashUnit: Boolean = false
    private var maxAfRegions: Int = 0
    @Volatile private var torchEnabled: Boolean = false
    @Volatile private var closed: Boolean = false

    private val lock = Any()
    private val restoreAfRunnable = Runnable { applyContinuousFocusRequest() }

    @SuppressLint("MissingPermission")
    fun attach(
        textureView: TextureView,
        onReady: (hasFlash: Boolean) -> Unit,
        onError: (String) -> Unit
    ) {
        synchronized(lock) {
            closed = false
            activeTextureView = textureView
        }
        startBackgroundThread()

        if (textureView.isAvailable) {
            openCameraInternal(textureView, onReady, onError)
        } else {
            textureView.surfaceTextureListener = object : TextureView.SurfaceTextureListener {
                override fun onSurfaceTextureAvailable(surface: SurfaceTexture, width: Int, height: Int) {
                    openCameraInternal(textureView, onReady, onError)
                }

                override fun onSurfaceTextureSizeChanged(surface: SurfaceTexture, width: Int, height: Int) {
                    configurePreviewTransform(textureView, width, height)
                }

                override fun onSurfaceTextureDestroyed(surface: SurfaceTexture): Boolean {
                    release()
                    return true
                }

                override fun onSurfaceTextureUpdated(surface: SurfaceTexture) {}
            }
        }
    }

    private fun startBackgroundThread() {
        synchronized(lock) {
            if (backgroundThread == null) {
                val thread = HandlerThread("JarvisLensCamera").apply { start() }
                backgroundThread = thread
                backgroundHandler = Handler(thread.looper)
            }
        }
    }

    @SuppressLint("MissingPermission")
    private fun openCameraInternal(
        textureView: TextureView,
        onReady: (hasFlash: Boolean) -> Unit,
        onError: (String) -> Unit
    ) {
        val handler = backgroundHandler ?: return
        try {
            val chosenId = selectRearCameraId()
            if (chosenId == null) {
                onError("No rear camera available on this device.")
                return
            }
            cameraId = chosenId
            val chars = cameraManager.getCameraCharacteristics(chosenId)
            sensorOrientation = chars.get(CameraCharacteristics.SENSOR_ORIENTATION) ?: 90
            activeArraySize = chars.get(CameraCharacteristics.SENSOR_INFO_ACTIVE_ARRAY_SIZE)
            hasFlashUnit = chars.get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true
            maxAfRegions = chars.get(CameraCharacteristics.CONTROL_MAX_REGIONS_AF) ?: 0

            val map = chars.get(CameraCharacteristics.SCALER_STREAM_CONFIGURATION_MAP)
            val previewChoices = map?.getOutputSizes(SurfaceTexture::class.java)?.toList().orEmpty()
            val jpegChoices = map?.getOutputSizes(ImageFormat.JPEG)?.toList().orEmpty()

            previewSize = pickBestSize(previewChoices, maxLongSide = 1280, targetRatio = 4f / 3f)
            jpegSize = pickBestSize(jpegChoices, maxLongSide = 1600, targetRatio = 4f / 3f)

            configurePreviewTransform(textureView, textureView.width, textureView.height)

            imageReader?.close()
            imageReader = ImageReader.newInstance(jpegSize.width, jpegSize.height, ImageFormat.JPEG, 2)

            cameraManager.openCamera(chosenId, object : CameraDevice.StateCallback() {
                override fun onOpened(camera: CameraDevice) {
                    if (closed) {
                        camera.close()
                        return
                    }
                    cameraDevice = camera
                    createPreviewSession(camera, textureView, onReady, onError)
                }

                override fun onDisconnected(camera: CameraDevice) {
                    camera.close()
                    if (cameraDevice === camera) cameraDevice = null
                }

                override fun onError(camera: CameraDevice, error: Int) {
                    camera.close()
                    if (cameraDevice === camera) cameraDevice = null
                    onError("Camera error ($error). Try closing and reopening Lens.")
                }
            }, handler)
        } catch (e: SecurityException) {
            onError("Camera permission was denied.")
        } catch (e: Exception) {
            onError(e.localizedMessage ?: "Failed to open rear camera.")
        }
    }

    @Suppress("DEPRECATION")
    private fun createPreviewSession(
        camera: CameraDevice,
        textureView: TextureView,
        onReady: (hasFlash: Boolean) -> Unit,
        onError: (String) -> Unit
    ) {
        val handler = backgroundHandler ?: return
        val st = textureView.surfaceTexture ?: run {
            onError("Camera preview surface unavailable.")
            return
        }
        val reader = imageReader ?: return

        st.setDefaultBufferSize(previewSize.width, previewSize.height)
        previewSurface?.release()
        val pSurface = Surface(st)
        previewSurface = pSurface

        try {
            camera.createCaptureSession(
                listOf(pSurface, reader.surface),
                object : CameraCaptureSession.StateCallback() {
                    override fun onConfigured(session: CameraCaptureSession) {
                        if (closed || cameraDevice == null) {
                            try { session.close() } catch (_: Exception) {}
                            return
                        }
                        captureSession = session
                        applyContinuousFocusRequest()
                        onReady(hasFlashUnit)
                    }

                    override fun onConfigureFailed(session: CameraCaptureSession) {
                        onError("Could not start camera preview session.")
                    }
                },
                handler
            )
        } catch (e: Exception) {
            onError(e.localizedMessage ?: "Failed creating camera session.")
        }
    }

    private fun buildBasePreviewBuilder(): CaptureRequest.Builder? {
        val cam = cameraDevice ?: return null
        val surface = previewSurface ?: return null
        return cam.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW).apply {
            addTarget(surface)
            set(CaptureRequest.CONTROL_MODE, CameraMetadata.CONTROL_MODE_AUTO)
            set(CaptureRequest.CONTROL_AF_MODE, CameraMetadata.CONTROL_AF_MODE_CONTINUOUS_PICTURE)
            set(CaptureRequest.CONTROL_AE_MODE, CameraMetadata.CONTROL_AE_MODE_ON)
            set(
                CaptureRequest.FLASH_MODE,
                if (torchEnabled && hasFlashUnit) CameraMetadata.FLASH_MODE_TORCH else CameraMetadata.FLASH_MODE_OFF
            )
        }
    }

    private fun applyContinuousFocusRequest() {
        val session = captureSession ?: return
        val handler = backgroundHandler ?: return
        try {
            val builder = buildBasePreviewBuilder() ?: return
            session.setRepeatingRequest(builder.build(), null, handler)
        } catch (_: Exception) {
        }
    }

    fun setTorch(enabled: Boolean): Boolean {
        if (!hasFlashUnit) return false
        torchEnabled = enabled
        applyContinuousFocusRequest()
        return torchEnabled
    }

    fun tapToFocus(viewX: Float, viewY: Float, viewWidth: Int, viewHeight: Int) {
        if (closed || viewWidth <= 0 || viewHeight <= 0 || maxAfRegions <= 0) return
        val session = captureSession ?: return
        val handler = backgroundHandler ?: return
        val activeRect = activeArraySize ?: return
        val cam = cameraDevice ?: return
        val surface = previewSurface ?: return

        val nx = (viewX / viewWidth.toFloat()).coerceIn(0f, 1f)
        val ny = (viewY / viewHeight.toFloat()).coerceIn(0f, 1f)
        val (sx, sy) = mapTapToSensorNormalized(nx, ny, getDisplayRotationDegrees())

        val boxHalfW = (activeRect.width() * 0.08f).roundToInt().coerceAtLeast(60)
        val boxHalfH = (activeRect.height() * 0.08f).roundToInt().coerceAtLeast(60)
        val cx = (activeRect.left + sx * activeRect.width()).roundToInt()
        val cy = (activeRect.top + sy * activeRect.height()).roundToInt()

        val focusRect = Rect(
            (cx - boxHalfW).coerceIn(activeRect.left, activeRect.right - 1),
            (cy - boxHalfH).coerceIn(activeRect.top, activeRect.bottom - 1),
            (cx + boxHalfW).coerceIn(activeRect.left + 1, activeRect.right),
            (cy + boxHalfH).coerceIn(activeRect.top + 1, activeRect.bottom)
        )
        val region = MeteringRectangle(focusRect, MeteringRectangle.METERING_WEIGHT_MAX - 1)

        try {
            handler.removeCallbacks(restoreAfRunnable)
            val triggerBuilder = cam.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW).apply {
                addTarget(surface)
                set(CaptureRequest.CONTROL_MODE, CameraMetadata.CONTROL_MODE_AUTO)
                set(CaptureRequest.CONTROL_AF_MODE, CameraMetadata.CONTROL_AF_MODE_AUTO)
                set(CaptureRequest.CONTROL_AF_REGIONS, arrayOf(region))
                set(CaptureRequest.CONTROL_AE_REGIONS, arrayOf(region))
                set(
                    CaptureRequest.FLASH_MODE,
                    if (torchEnabled && hasFlashUnit) CameraMetadata.FLASH_MODE_TORCH else CameraMetadata.FLASH_MODE_OFF
                )
                set(CaptureRequest.CONTROL_AF_TRIGGER, CameraMetadata.CONTROL_AF_TRIGGER_START)
            }
            session.capture(triggerBuilder.build(), null, handler)
            handler.postDelayed(restoreAfRunnable, 2200L)
        } catch (_: Exception) {
        }
    }

    /**
     * Trigger a fast AF settle before snapping so small labels and handwritten notes stay sharp.
     */
    private suspend fun awaitQuickFocusLock(timeoutMs: Long = 450L) {
        val cam = cameraDevice ?: return
        val session = captureSession ?: return
        val surface = previewSurface ?: return
        val handler = backgroundHandler ?: return

        withTimeoutOrNull(timeoutMs) {
            suspendCancellableCoroutine<Unit> { cont ->
                try {
                    val afBuilder = cam.createCaptureRequest(CameraDevice.TEMPLATE_PREVIEW).apply {
                        addTarget(surface)
                        set(CaptureRequest.CONTROL_MODE, CameraMetadata.CONTROL_MODE_AUTO)
                        set(CaptureRequest.CONTROL_AF_MODE, CameraMetadata.CONTROL_AF_MODE_CONTINUOUS_PICTURE)
                        set(CaptureRequest.CONTROL_AE_MODE, CameraMetadata.CONTROL_AE_MODE_ON)
                        set(
                            CaptureRequest.FLASH_MODE,
                            if (torchEnabled && hasFlashUnit) CameraMetadata.FLASH_MODE_TORCH else CameraMetadata.FLASH_MODE_OFF
                        )
                        set(CaptureRequest.CONTROL_AF_TRIGGER, CameraMetadata.CONTROL_AF_TRIGGER_START)
                    }
                    session.capture(
                        afBuilder.build(),
                        object : CameraCaptureSession.CaptureCallback() {
                            override fun onCaptureCompleted(
                                s: CameraCaptureSession,
                                request: CaptureRequest,
                                result: TotalCaptureResult
                            ) {
                                val afState = result.get(CaptureResult.CONTROL_AF_STATE)
                                val settled = afState == null ||
                                    afState == CaptureResult.CONTROL_AF_STATE_FOCUSED_LOCKED ||
                                    afState == CaptureResult.CONTROL_AF_STATE_PASSIVE_FOCUSED ||
                                    afState == CaptureResult.CONTROL_AF_STATE_NOT_FOCUSED_LOCKED ||
                                    afState == CaptureResult.CONTROL_AF_STATE_INACTIVE
                                if (settled && cont.isActive) {
                                    cont.resume(Unit)
                                }
                            }
                        },
                        handler
                    )
                } catch (_: Exception) {
                    if (cont.isActive) cont.resume(Unit)
                }
            }
        }
    }

    /**
     * Capture one crisp still JPEG (for Snap button), scaled to <= 1280px max width/side
     * and compressed to ~84% JPEG in memory.
     */
    suspend fun captureSnapJpegBytes(maxDimension: Int = 1280, quality: Int = 84): ByteArray? =
        withContext(Dispatchers.IO) {
            if (closed) return@withContext null
            val cam = cameraDevice ?: return@withContext null
            val session = captureSession ?: return@withContext null
            val reader = imageReader ?: return@withContext null
            val handler = backgroundHandler ?: return@withContext null

            awaitQuickFocusLock(timeoutMs = 450L)

            val rawJpeg: ByteArray? = withTimeoutOrNull(4500L) {
                suspendCancellableCoroutine { cont ->
                    reader.setOnImageAvailableListener({ r ->
                        var bytes: ByteArray? = null
                        val img = try { r.acquireLatestImage() } catch (_: Exception) { null }
                        try {
                            if (img != null && img.planes.isNotEmpty()) {
                                val buf = img.planes[0].buffer
                                bytes = ByteArray(buf.remaining())
                                buf.get(bytes!!)
                            }
                        } finally {
                            try { img?.close() } catch (_: Exception) {}
                        }
                        if (cont.isActive) {
                            cont.resume(bytes)
                        }
                    }, handler)

                    try {
                        val stillBuilder = cam.createCaptureRequest(CameraDevice.TEMPLATE_STILL_CAPTURE).apply {
                            addTarget(reader.surface)
                            set(CaptureRequest.CONTROL_AF_MODE, CameraMetadata.CONTROL_AF_MODE_CONTINUOUS_PICTURE)
                            set(CaptureRequest.CONTROL_AE_MODE, CameraMetadata.CONTROL_AE_MODE_ON)
                            set(CaptureRequest.JPEG_ORIENTATION, getJpegRotationDegrees())
                            set(
                                CaptureRequest.FLASH_MODE,
                                if (torchEnabled && hasFlashUnit) CameraMetadata.FLASH_MODE_TORCH else CameraMetadata.FLASH_MODE_OFF
                            )
                        }
                        session.capture(stillBuilder.build(), null, handler)
                    } catch (_: Exception) {
                        if (cont.isActive) cont.resume(null)
                    }
                }
            }

            applyContinuousFocusRequest()

            if (rawJpeg != null) {
                return@withContext compressJpegBytesInMemory(rawJpeg, maxDimension, quality)
            }
            // Fallback to current preview frame if still capture timed out
            capturePreviewBitmapJpeg(maxDimension, quality)
        }

    /**
     * Fast low-overhead frame capture for ~1 fps streaming from the live preview surface.
     * Always kept in memory only.
     */
    suspend fun captureStreamJpegBytes(maxDimension: Int = 1080, quality: Int = 80): ByteArray? =
        capturePreviewBitmapJpeg(maxDimension, quality)

    private suspend fun capturePreviewBitmapJpeg(maxDimension: Int, quality: Int): ByteArray? =
        withContext(Dispatchers.Main) {
            if (closed) return@withContext null
            val tv = activeTextureView ?: return@withContext null
            if (!tv.isAvailable) return@withContext null
            val bmp = try {
                tv.bitmap
            } catch (_: Exception) {
                null
            } ?: return@withContext null

            withContext(Dispatchers.IO) {
                try {
                    scaleAndCompressBitmap(bmp, maxDimension, quality)
                } finally {
                    try { bmp.recycle() } catch (_: Exception) {}
                }
            }
        }

    private fun compressJpegBytesInMemory(rawJpeg: ByteArray, maxDimension: Int, quality: Int): ByteArray {
        val opts = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(rawJpeg, 0, rawJpeg.size, opts)
        val srcW = opts.outWidth
        val srcH = opts.outHeight
        if (srcW <= 0 || srcH <= 0) return rawJpeg

        var sampleSize = 1
        var halfW = srcW / 2
        var halfH = srcH / 2
        while (max(halfW, halfH) >= maxDimension && sampleSize < 8) {
            sampleSize *= 2
            halfW /= 2
            halfH /= 2
        }
        val decodeOpts = BitmapFactory.Options().apply { inSampleSize = sampleSize }
        val decoded = BitmapFactory.decodeByteArray(rawJpeg, 0, rawJpeg.size, decodeOpts)
            ?: return rawJpeg
        val exifRotateDeg = try {
            val exif = ExifInterface(ByteArrayInputStream(rawJpeg))
            when (exif.getAttributeInt(ExifInterface.TAG_ORIENTATION, ExifInterface.ORIENTATION_NORMAL)) {
                ExifInterface.ORIENTATION_ROTATE_90 -> 90f
                ExifInterface.ORIENTATION_ROTATE_180 -> 180f
                ExifInterface.ORIENTATION_ROTATE_270 -> 270f
                else -> 0f
            }
        } catch (_: Exception) {
            0f
        }
        val upright = if (exifRotateDeg != 0f) {
            val m = Matrix().apply { postRotate(exifRotateDeg) }
            val rotated = Bitmap.createBitmap(decoded, 0, 0, decoded.width, decoded.height, m, true)
            if (rotated !== decoded) {
                try { decoded.recycle() } catch (_: Exception) {}
            }
            rotated
        } else {
            decoded
        }
        return try {
            scaleAndCompressBitmap(upright, maxDimension, quality)
        } finally {
            try { upright.recycle() } catch (_: Exception) {}
        }
    }

    private fun scaleAndCompressBitmap(src: Bitmap, maxDimension: Int, quality: Int): ByteArray {
        val w = src.width
        val h = src.height
        val longSide = max(w, h)
        var targetBitmap = src
        var createdScaled = false
        if (longSide > maxDimension && longSide > 0) {
            val scale = maxDimension.toFloat() / longSide.toFloat()
            val nw = (w * scale).roundToInt().coerceAtLeast(1)
            val nh = (h * scale).roundToInt().coerceAtLeast(1)
            targetBitmap = Bitmap.createScaledBitmap(src, nw, nh, true)
            createdScaled = targetBitmap !== src
        }
        return try {
            val baos = ByteArrayOutputStream()
            targetBitmap.compress(Bitmap.CompressFormat.JPEG, quality.coerceIn(50, 95), baos)
            baos.toByteArray()
        } finally {
            if (createdScaled) {
                try { targetBitmap.recycle() } catch (_: Exception) {}
            }
        }
    }

    private fun selectRearCameraId(): String? {
        val ids = try { cameraManager.cameraIdList } catch (_: Exception) { return null }
        for (id in ids) {
            val chars = cameraManager.getCameraCharacteristics(id)
            if (chars.get(CameraCharacteristics.LENS_FACING) == CameraCharacteristics.LENS_FACING_BACK) {
                return id
            }
        }
        return ids.firstOrNull()
    }

    private fun pickBestSize(choices: List<Size>, maxLongSide: Int, targetRatio: Float): Size {
        val filtered = choices.filter { max(it.width, it.height) <= maxLongSide && min(it.width, it.height) >= 480 }
        val pool = if (filtered.isNotEmpty()) filtered else choices
        return pool.maxByOrNull { size ->
            val ratio = size.width.toFloat() / size.height.coerceAtLeast(1).toFloat()
            val ratioPenalty = kotlin.math.abs(ratio - targetRatio) * 1_000_000f
            (size.width.toLong() * size.height.toLong()).toFloat() - ratioPenalty
        } ?: Size(1280, 720)
    }

    private fun getDisplayRotationDegrees(): Int {
        val rotation = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.R) {
            try { appContext.display?.rotation ?: Surface.ROTATION_0 } catch (_: Exception) { Surface.ROTATION_0 }
        } else {
            @Suppress("DEPRECATION")
            (appContext.getSystemService(Context.WINDOW_SERVICE) as? WindowManager)?.defaultDisplay?.rotation
                ?: Surface.ROTATION_0
        }
        return when (rotation) {
            Surface.ROTATION_90 -> 90
            Surface.ROTATION_180 -> 180
            Surface.ROTATION_270 -> 270
            else -> 0
        }
    }

    private fun getJpegRotationDegrees(): Int {
        val displayDeg = getDisplayRotationDegrees()
        return (sensorOrientation - displayDeg + 360) % 360
    }

    private fun mapTapToSensorNormalized(nx: Float, ny: Float, displayDeg: Int): Pair<Float, Float> {
        val total = (sensorOrientation - displayDeg + 360) % 360
        return when (total) {
            90 -> ny to (1f - nx)
            180 -> (1f - nx) to (1f - ny)
            270 -> (1f - ny) to nx
            else -> nx to ny
        }
    }

    private fun configurePreviewTransform(textureView: TextureView, viewWidth: Int, viewHeight: Int) {
        if (viewWidth <= 0 || viewHeight <= 0) return
        textureView.post {
            val displayDeg = getDisplayRotationDegrees()
            val matrix = Matrix()
            val viewRect = RectF(0f, 0f, viewWidth.toFloat(), viewHeight.toFloat())
            val bufferRect = RectF(0f, 0f, previewSize.height.toFloat(), previewSize.width.toFloat())
            val centerX = viewRect.centerX()
            val centerY = viewRect.centerY()
            if (displayDeg == 90 || displayDeg == 270) {
                bufferRect.offset(centerX - bufferRect.centerX(), centerY - bufferRect.centerY())
                matrix.setRectToRect(viewRect, bufferRect, Matrix.ScaleToFit.FILL)
                val scale = max(
                    viewHeight.toFloat() / previewSize.height.toFloat(),
                    viewWidth.toFloat() / previewSize.width.toFloat()
                )
                matrix.postScale(scale, scale, centerX, centerY)
                matrix.postRotate((90 * ((displayDeg / 90) - 2)).toFloat(), centerX, centerY)
            } else {
                // Portrait center-crop aspect ratio correction
                val contentW = if (sensorOrientation == 90 || sensorOrientation == 270) {
                    previewSize.height.toFloat()
                } else {
                    previewSize.width.toFloat()
                }
                val contentH = if (sensorOrientation == 90 || sensorOrientation == 270) {
                    previewSize.width.toFloat()
                } else {
                    previewSize.height.toFloat()
                }
                val contentAspect = contentW / contentH.coerceAtLeast(1f)
                val viewAspect = viewWidth.toFloat() / viewHeight.toFloat()
                var scaleX = 1f
                var scaleY = 1f
                if (contentAspect > viewAspect) {
                    scaleX = contentAspect / viewAspect
                } else {
                    scaleY = viewAspect / contentAspect
                }
                matrix.setScale(scaleX, scaleY, centerX, centerY)
                if (displayDeg == 180) {
                    matrix.postRotate(180f, centerX, centerY)
                }
            }
            textureView.setTransform(matrix)
        }
    }

    fun release() {
        val handlerToStop: HandlerThread?
        synchronized(lock) {
            if (closed && cameraDevice == null && captureSession == null && backgroundThread == null) {
                return
            }
            closed = true
            torchEnabled = false
            activeTextureView = null
            backgroundHandler?.removeCallbacksAndMessages(null)
            try { captureSession?.stopRepeating() } catch (_: Exception) {}
            try { captureSession?.close() } catch (_: Exception) {}
            captureSession = null
            try { cameraDevice?.close() } catch (_: Exception) {}
            cameraDevice = null
            try { previewSurface?.release() } catch (_: Exception) {}
            previewSurface = null
            try { imageReader?.close() } catch (_: Exception) {}
            imageReader = null
            handlerToStop = backgroundThread
            backgroundThread = null
            backgroundHandler = null
        }
        try {
            handlerToStop?.quitSafely()
        } catch (_: Exception) {
        }
    }
}
