package com.jarvis.mobile.actions

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.os.Build
import android.os.Bundle
import android.os.Handler
import android.os.Looper
import android.util.Log
import com.jarvis.mobile.service.JarvisNotificationListener
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.withTimeoutOrNull

/**
 * Brief translucent Activity so Android sees a visible foreground window from
 * JARVIS when triggering an app's incoming-call Answer PendingIntent (required
 * by Android 14/15 Background Activity Launch restrictions).
 */
class CallAnswerActivity : Activity() {

    companion object {
        private val lock = Any()
        @Volatile private var pendingResult: CompletableDeferred<Result<String>>? = null

        suspend fun launchAndAnswer(appContext: Context, timeoutMs: Long = 1800L): Result<String> {
            val deferred = CompletableDeferred<Result<String>>()
            synchronized(lock) {
                pendingResult?.cancel()
                pendingResult = deferred
            }
            val intent = Intent(appContext, CallAnswerActivity::class.java).apply {
                addFlags(
                    Intent.FLAG_ACTIVITY_NEW_TASK or
                        Intent.FLAG_ACTIVITY_NO_ANIMATION or
                        Intent.FLAG_ACTIVITY_CLEAR_TOP
                )
            }
            try {
                appContext.startActivity(intent)
            } catch (e: Exception) {
                completePending(Result.failure(e))
                return Result.failure(e)
            }

            return withTimeoutOrNull(timeoutMs) { deferred.await() }
                ?: Result.failure(IllegalStateException("Timed out waiting for foreground call-answer helper."))
        }

        private fun completePending(res: Result<String>) {
            val d = synchronized(lock) {
                val cur = pendingResult
                pendingResult = null
                cur
            }
            d?.complete(res)
        }
    }

    private var fired = false
    private val mainHandler = Handler(Looper.getMainLooper())
    private val fallbackRunnable = Runnable { fireAnswerIfNeeded() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O_MR1) {
            setShowWhenLocked(true)
            setTurnScreenOn(true)
        }
        window?.setLayout(1, 1)
    }

    override fun onResume() {
        super.onResume()
        mainHandler.postDelayed(fallbackRunnable, 180L)
    }

    override fun onWindowFocusChanged(hasFocus: Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (hasFocus) {
            fireAnswerIfNeeded()
        }
    }

    override fun onDestroy() {
        mainHandler.removeCallbacks(fallbackRunnable)
        if (!fired) {
            completePending(Result.failure(IllegalStateException("CallAnswerActivity closed before triggering Answer.")))
        }
        super.onDestroy()
    }

    private fun fireAnswerIfNeeded() {
        if (fired) return
        fired = true
        mainHandler.removeCallbacks(fallbackRunnable)
        val res = try {
            JarvisNotificationListener.triggerCallAction(this, "answer")
        } catch (e: Exception) {
            Log.w("JarvisPhone", "CallAnswerActivity answer failed: ${e.message}")
            Result.failure(e)
        }
        completePending(res)
        finish()
        @Suppress("DEPRECATION")
        overridePendingTransition(0, 0)
    }
}
