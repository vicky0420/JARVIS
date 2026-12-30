package com.jarvis.mobile.service

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.content.ComponentName
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Path
import android.graphics.Rect
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.view.Display
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import androidx.annotation.RequiresApi
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.suspendCancellableCoroutine
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONArray
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.lang.ref.WeakReference
import java.util.Locale
import kotlin.coroutines.resume

class JarvisAccessibilityService : AccessibilityService() {

    companion object {
        @Volatile
        private var instanceRef: WeakReference<JarvisAccessibilityService>? = null

        private const val MAX_UI_NODES = 120

        fun isEnabled(context: Context): Boolean {
            if (instanceRef?.get() != null) return true
            return try {
                val expected = ComponentName(context, JarvisAccessibilityService::class.java).flattenToString()
                val shortName = "${context.packageName}/.service.JarvisAccessibilityService"
                val enabled = Settings.Secure.getString(
                    context.contentResolver,
                    Settings.Secure.ENABLED_ACCESSIBILITY_SERVICES
                ).orEmpty()
                enabled.split(':').any { entry ->
                    entry.equals(expected, ignoreCase = true) ||
                        entry.equals(shortName, ignoreCase = true)
                }
            } catch (_: Exception) {
                false
            }
        }

        private fun requireInstance(): Result<JarvisAccessibilityService> {
            val svc = instanceRef?.get()
            return if (svc != null) {
                Result.success(svc)
            } else {
                Result.failure(
                    IllegalStateException(
                        "JARVIS Accessibility Service is not enabled. Open JARVIS Settings -> Mobile Control Permissions and enable Accessibility Service."
                    )
                )
            }
        }

        suspend fun captureScreenJpegBytes(context: Context): Result<ByteArray> = withContext(Dispatchers.IO) {
            if (Build.VERSION.SDK_INT < Build.VERSION_CODES.R) {
                return@withContext Result.failure(
                    IllegalStateException("Phone screen capture requires Android 11 or newer.")
                )
            }
            val svc = requireInstance().getOrElse { return@withContext Result.failure(it) }
            svc.captureOnceR()
        }

        /** Traverse the active window and return a lightweight, low-token JSON array of nodes. */
        fun getUiTreeJson(maxNodes: Int = MAX_UI_NODES): Result<JSONObject> {
            val svc = requireInstance().getOrElse { return Result.failure(it) }
            return svc.extractUiTree(maxNodes.coerceIn(10, 250))
        }

        /** Dispatch a crisp GestureDescription tap at screen coordinates [x, y]. */
        suspend fun tapAt(x: Float, y: Float): Result<Unit> {
            val svc = requireInstance().getOrElse { return Result.failure(it) }
            return svc.dispatchTap(x, y)
        }

        /** Find a visible node matching query (text or contentDescription) and click it. */
        suspend fun clickByText(query: String): Result<String> {
            val svc = requireInstance().getOrElse { return Result.failure(it) }
            return svc.performClickText(query)
        }

        /** Dispatch a smooth swipe/scroll gesture by direction or explicit coordinates. */
        suspend fun swipe(
            direction: String,
            x1: Float?,
            y1: Float?,
            x2: Float?,
            y2: Float?,
            durationMs: Long
        ): Result<Unit> {
            val svc = requireInstance().getOrElse { return Result.failure(it) }
            return svc.dispatchSwipe(direction, x1, y1, x2, y2, durationMs.coerceIn(80L, 2000L))
        }

        /** Focus target/active editable field and inject text via ACTION_SET_TEXT. */
        fun typeText(text: String, nodeIndex: Int? = null): Result<String> {
            val svc = requireInstance().getOrElse { return Result.failure(it) }
            return svc.performTypeText(text, nodeIndex)
        }

        /** Map friendly action name to AccessibilityService global action. */
        fun performNamedGlobalAction(name: String): Result<String> {
            val svc = requireInstance().getOrElse { return Result.failure(it) }
            return svc.executeGlobalAction(name)
        }
    }

    // Track last-extracted nodes for fast node_index targeting in type_text
    @Volatile
    private var lastNodes: List<AccessibilityNodeInfo> = emptyList()

    override fun onServiceConnected() {
        super.onServiceConnected()
        instanceRef = WeakReference(this)
    }

    override fun onAccessibilityEvent(event: AccessibilityEvent?) {
        // Low-overhead: UI tree is queried on-demand via get_ui_tree.
    }

    override fun onInterrupt() {
    }

    override fun onUnbind(intent: android.content.Intent?): Boolean {
        if (instanceRef?.get() === this) {
            instanceRef = null
        }
        return super.onUnbind(intent)
    }

    override fun onDestroy() {
        if (instanceRef?.get() === this) {
            instanceRef = null
        }
        super.onDestroy()
    }

    private fun extractUiTree(maxNodes: Int, maxDepth: Int = 12): Result<JSONObject> {
        val root = rootInActiveWindow
            ?: return Result.failure(IllegalStateException("No active window available to inspect."))

        val arr = JSONArray()
        val collected = ArrayList<AccessibilityNodeInfo>()
        val pkg = root.packageName?.toString().orEmpty()
        val decorativeContainers = setOf(
            "android.widget.FrameLayout",
            "android.widget.LinearLayout",
            "android.widget.RelativeLayout",
            "android.view.ViewGroup",
            "androidx.constraintlayout.widget.ConstraintLayout",
            "android.widget.ScrollView",
            "android.widget.HorizontalScrollView"
        )

        fun visit(node: AccessibilityNodeInfo?, depth: Int) {
            if (node == null || collected.size >= maxNodes || depth > maxDepth) return
            val visible = try { node.isVisibleToUser } catch (_: Exception) { true }
            if (visible) {
                val text = node.text?.toString()?.trim().orEmpty()
                val desc = node.contentDescription?.toString()?.trim().orEmpty()
                val viewId = node.viewIdResourceName?.substringAfter(":id/")?.trim().orEmpty()
                val cls = node.className?.toString().orEmpty()
                val clickable = node.isClickable
                val editable = node.isEditable
                val scrollable = node.isScrollable

                // Prune unlabeled decorative layout containers to keep token count minimal
                val isDecorative = cls in decorativeContainers &&
                    text.isEmpty() && desc.isEmpty() && !clickable && !editable && !scrollable
                val interesting = !isDecorative && (text.isNotEmpty() || desc.isNotEmpty() || clickable || editable || scrollable)

                if (interesting) {
                    val r = Rect()
                    node.getBoundsInScreen(r)
                    if (r.width() > 0 && r.height() > 0) {
                        val idx = collected.size
                        collected.add(node)
                        val obj = JSONObject().apply {
                            put("index", idx)
                            if (text.isNotEmpty()) put("text", text.take(120))
                            if (desc.isNotEmpty()) put("contentDescription", desc.take(120))
                            if (viewId.isNotEmpty()) put("viewId", viewId.take(80))
                            put("clickable", clickable)
                            put("editable", editable)
                            put("scrollable", scrollable)
                            put("bounds", JSONArray().put(r.centerX()).put(r.centerY()))
                        }
                        arr.put(obj)
                    }
                }
            }
            for (i in 0 until node.childCount) {
                if (collected.size >= maxNodes) break
                visit(node.getChild(i), depth + 1)
            }
        }

        visit(root, 0)
        lastNodes = collected

        val res = JSONObject().apply {
            put("package", pkg)
            put("node_count", arr.length())
            put("max_depth", maxDepth)
            put("nodes", arr)
        }
        return Result.success(res)
    }

    private suspend fun dispatchTap(x: Float, y: Float): Result<Unit> {
        val path = Path().apply { moveTo(x, y) }
        val stroke = GestureDescription.StrokeDescription(path, 0L, 65L)
        val gesture = GestureDescription.Builder().addStroke(stroke).build()
        return dispatchGestureAwait(gesture)
    }

    private suspend fun performClickText(query: String): Result<String> {
        val q = query.trim().lowercase(Locale.ROOT)
        if (q.isEmpty()) return Result.failure(IllegalArgumentException("query is required"))
        val root = rootInActiveWindow
            ?: return Result.failure(IllegalStateException("No active window available."))

        fun findMatch(node: AccessibilityNodeInfo?): AccessibilityNodeInfo? {
            if (node == null) return null
            val t = node.text?.toString()?.trim()?.lowercase(Locale.ROOT).orEmpty()
            val d = node.contentDescription?.toString()?.trim()?.lowercase(Locale.ROOT).orEmpty()
            if ((t.contains(q) || d.contains(q)) && (try { node.isVisibleToUser } catch (_: Exception) { true })) {
                return node
            }
            for (i in 0 until node.childCount) {
                val hit = findMatch(node.getChild(i))
                if (hit != null) return hit
            }
            return null
        }

        val target = findMatch(root)
            ?: return Result.failure(IllegalStateException("No visible element matching '$query'."))

        val label = target.text?.toString()?.takeIf { it.isNotBlank() }
            ?: target.contentDescription?.toString()?.takeIf { it.isNotBlank() }
            ?: query

        // Prefer native ACTION_CLICK on target or nearest clickable parent
        var cur: AccessibilityNodeInfo? = target
        while (cur != null) {
            if (cur.isClickable && cur.performAction(AccessibilityNodeInfo.ACTION_CLICK)) {
                return Result.success(label)
            }
            cur = cur.parent
        }

        // Fallback: dispatch tap gesture at center of bounds
        val r = Rect()
        target.getBoundsInScreen(r)
        if (r.width() > 0 && r.height() > 0) {
            return dispatchTap(r.centerX().toFloat(), r.centerY().toFloat()).map { label }
        }
        return Result.failure(IllegalStateException("Matched '$label' but could not click it."))
    }

    private suspend fun dispatchSwipe(
        direction: String,
        x1: Float?,
        y1: Float?,
        x2: Float?,
        y2: Float?,
        durationMs: Long
    ): Result<Unit> {
        val dm = resources.displayMetrics
        val w = dm.widthPixels.toFloat()
        val h = dm.heightPixels.toFloat()

        val sx: Float
        val sy: Float
        val ex: Float
        val ey: Float

        if (x1 != null && y1 != null && x2 != null && y2 != null) {
            sx = x1; sy = y1; ex = x2; ey = y2
        } else {
            when (direction.trim().lowercase(Locale.ROOT)) {
                "up" -> { sx = w * 0.5f; sy = h * 0.75f; ex = w * 0.5f; ey = h * 0.25f }
                "down" -> { sx = w * 0.5f; sy = h * 0.28f; ex = w * 0.5f; ey = h * 0.78f }
                "left" -> { sx = w * 0.82f; sy = h * 0.5f; ex = w * 0.18f; ey = h * 0.5f }
                "right" -> { sx = w * 0.18f; sy = h * 0.5f; ex = w * 0.82f; ey = h * 0.5f }
                else -> return Result.failure(IllegalArgumentException("Invalid swipe direction: '$direction'"))
            }
        }

        val path = Path().apply {
            moveTo(sx, sy)
            lineTo(ex, ey)
        }
        val stroke = GestureDescription.StrokeDescription(path, 0L, durationMs)
        val gesture = GestureDescription.Builder().addStroke(stroke).build()
        return dispatchGestureAwait(gesture)
    }

    private suspend fun dispatchGestureAwait(gesture: GestureDescription): Result<Unit> {
        val res = withTimeoutOrNull(4_000L) {
            suspendCancellableCoroutine<Result<Unit>> { cont ->
                val ok = dispatchGesture(
                    gesture,
                    object : GestureResultCallback() {
                        override fun onCompleted(gestureDescription: GestureDescription?) {
                            if (cont.isActive) cont.resume(Result.success(Unit))
                        }

                        override fun onCancelled(gestureDescription: GestureDescription?) {
                            if (cont.isActive) {
                                cont.resume(Result.failure(IllegalStateException("Gesture was cancelled by Android.")))
                            }
                        }
                    },
                    null
                )
                if (!ok && cont.isActive) {
                    cont.resume(Result.failure(IllegalStateException("Android declined to dispatch gesture.")))
                }
            }
        }
        return res ?: Result.failure(IllegalStateException("Timed out waiting for gesture completion."))
    }

    private fun performTypeText(text: String, nodeIndex: Int?): Result<String> {
        val root = rootInActiveWindow
            ?: return Result.failure(IllegalStateException("No active window available."))

        var target: AccessibilityNodeInfo? = null
        if (nodeIndex != null && nodeIndex in lastNodes.indices) {
            val candidate = lastNodes[nodeIndex]
            if (candidate.isEditable) {
                target = candidate
            }
        }
        if (target == null) {
            val focused = root.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)
            if (focused != null && focused.isEditable) {
                target = focused
            }
        }
        if (target == null) {
            fun findEditable(node: AccessibilityNodeInfo?): AccessibilityNodeInfo? {
                if (node == null) return null
                if (node.isEditable && (try { node.isVisibleToUser } catch (_: Exception) { true })) {
                    return node
                }
                for (i in 0 until node.childCount) {
                    val hit = findEditable(node.getChild(i))
                    if (hit != null) return hit
                }
                return null
            }
            target = findEditable(root)
        }
        if (target == null) {
            return Result.failure(IllegalStateException("No editable text field found on screen."))
        }

        target.performAction(AccessibilityNodeInfo.ACTION_FOCUS)
        val args = Bundle().apply {
            putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, text)
        }
        val ok = target.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, args)
        return if (ok) {
            Result.success("Typed '${text.take(60)}'")
        } else {
            Result.failure(IllegalStateException("ACTION_SET_TEXT was rejected by the active field."))
        }
    }

    private fun executeGlobalAction(name: String): Result<String> {
        val key = name.trim().lowercase(Locale.ROOT)
        val code = when (key) {
            "home" -> GLOBAL_ACTION_HOME
            "back" -> GLOBAL_ACTION_BACK
            "recents", "recent" -> GLOBAL_ACTION_RECENTS
            "notifications", "notification" -> GLOBAL_ACTION_NOTIFICATIONS
            "quick_settings", "quicksettings" -> GLOBAL_ACTION_QUICK_SETTINGS
            "lock_screen", "lock" -> {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) GLOBAL_ACTION_LOCK_SCREEN
                else return Result.failure(IllegalStateException("lock_screen requires Android 9+."))
            }
            "screenshot" -> {
                if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.P) GLOBAL_ACTION_TAKE_SCREENSHOT
                else return Result.failure(IllegalStateException("screenshot requires Android 9+."))
            }
            else -> return Result.failure(IllegalArgumentException("Unsupported global action: '$name'"))
        }
        return if (performGlobalAction(code)) {
            Result.success("Executed global action '$key'.")
        } else {
            Result.failure(IllegalStateException("Android declined global action '$key'."))
        }
    }

    @RequiresApi(Build.VERSION_CODES.R)
    private suspend fun captureOnceR(): Result<ByteArray> {
        val outcome = withTimeoutOrNull(10_000L) {
            suspendCancellableCoroutine<Result<ByteArray>> { cont ->
                try {
                    takeScreenshot(
                        Display.DEFAULT_DISPLAY,
                        mainExecutor,
                        object : TakeScreenshotCallback {
                            override fun onSuccess(screenshot: ScreenshotResult) {
                                var softBitmap: Bitmap? = null
                                var hwBitmap: Bitmap? = null
                                try {
                                    val buffer = screenshot.hardwareBuffer
                                    hwBitmap = buffer.use { buf ->
                                        Bitmap.wrapHardwareBuffer(buf, screenshot.colorSpace)
                                    }
                                    if (hwBitmap == null) {
                                        if (cont.isActive) {
                                            cont.resume(Result.failure(IllegalStateException("Empty screen buffer")))
                                        }
                                        return
                                    }
                                    softBitmap = hwBitmap!!.copy(Bitmap.Config.ARGB_8888, false)
                                    val stream = ByteArrayOutputStream()
                                    softBitmap!!.compress(Bitmap.CompressFormat.JPEG, 90, stream)
                                    if (cont.isActive) {
                                        cont.resume(Result.success(stream.toByteArray()))
                                    }
                                } catch (e: Exception) {
                                    if (cont.isActive) {
                                        cont.resume(Result.failure(e))
                                    }
                                } finally {
                                    try { softBitmap?.recycle() } catch (_: Exception) {}
                                    try { hwBitmap?.recycle() } catch (_: Exception) {}
                                }
                            }

                            override fun onFailure(errorCode: Int) {
                                if (cont.isActive) {
                                    cont.resume(
                                        Result.failure(
                                            IllegalStateException("Android screenshot failed (code $errorCode)")
                                        )
                                    )
                                }
                            }
                        }
                    )
                } catch (e: Exception) {
                    if (cont.isActive) cont.resume(Result.failure(e))
                }
            }
        }
        return outcome ?: Result.failure(IllegalStateException("Timed out waiting for phone screen capture."))
    }
}
