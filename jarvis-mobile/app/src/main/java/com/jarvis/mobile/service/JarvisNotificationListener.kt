package com.jarvis.mobile.service

import android.app.ActivityOptions
import android.app.Notification
import android.app.PendingIntent
import android.app.RemoteInput
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import android.service.notification.NotificationListenerService
import android.service.notification.StatusBarNotification
import java.util.Locale

data class CapturedNotification(
    val key: String,
    val packageName: String,
    val appName: String,
    val title: String,
    val text: String,
    val timestampMs: Long,
    val isActive: Boolean,
    val replyAction: Notification.Action? = null,
    val remoteInput: RemoteInput? = null
)

data class CapturedCallNotification(
    val key: String,
    val packageName: String,
    val appName: String,
    val title: String,
    val text: String,
    val timestampMs: Long,
    val answerAction: Notification.Action? = null,
    val declineAction: Notification.Action? = null
)

class JarvisNotificationListener : NotificationListenerService() {

    companion object {
        private const val MAX_ITEMS = 40
        private val storeLock = Any()
        private val items = ArrayList<CapturedNotification>()
        @Volatile private var latestCallNotif: CapturedCallNotification? = null
        @Volatile var onCallNotification: ((appName: String, title: String, text: String, actionsText: String) -> Unit)? = null

        fun getActiveCallNotification(maxAgeMs: Long = 120_000L): CapturedCallNotification? {
            val current = synchronized(storeLock) { latestCallNotif } ?: return null
            if (System.currentTimeMillis() - current.timestampMs > maxAgeMs) {
                return null
            }
            return current
        }

        fun clearActiveCallNotification() {
            synchronized(storeLock) {
                latestCallNotif = null
            }
        }

        fun triggerCallAction(context: Context, kind: String): Result<String> {
            val current = getActiveCallNotification(maxAgeMs = 180_000L)
                ?: return Result.failure(IllegalStateException("No active incoming/ongoing call notification available."))
            val targetAction = when (kind.lowercase(Locale.ROOT)) {
                "answer", "accept", "pick" -> current.answerAction
                "decline", "reject", "end" -> current.declineAction
                else -> null
            } ?: return Result.failure(
                IllegalStateException("No '$kind' button exposed on the active ${current.appName} call notification.")
            )
            val intent = targetAction.actionIntent
                ?: return Result.failure(IllegalStateException("Call notification action has no clickable intent."))
            return try {
                val opts = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.UPSIDE_DOWN_CAKE) {
                    ActivityOptions.makeBasic()
                        .setPendingIntentBackgroundActivityStartMode(
                            ActivityOptions.MODE_BACKGROUND_ACTIVITY_START_ALLOWED
                        )
                        .toBundle()
                } else {
                    null
                }
                if (opts != null) {
                    intent.send(context, 0, null, null, null, null, opts)
                } else {
                    intent.send(context, 0, null)
                }
                Result.success(current.appName)
            } catch (e: PendingIntent.CanceledException) {
                Result.failure(IllegalStateException("That call notification already expired."))
            } catch (e: Exception) {
                Result.failure(e)
            }
        }

        fun getRecent(limit: Int = 10, appFilter: String = ""): List<CapturedNotification> {
            val cleanFilter = appFilter.trim().lowercase(Locale.ROOT)
            val safeLimit = limit.coerceIn(1, 30)
            synchronized(storeLock) {
                val filtered = if (cleanFilter.isBlank()) {
                    items
                } else {
                    items.filter {
                        it.appName.lowercase(Locale.ROOT).contains(cleanFilter) ||
                            it.packageName.lowercase(Locale.ROOT).contains(cleanFilter) ||
                            it.title.lowercase(Locale.ROOT).contains(cleanFilter) ||
                            it.text.lowercase(Locale.ROOT).contains(cleanFilter)
                    }
                }
                return filtered.take(safeLimit)
            }
        }

        fun sendReply(
            context: Context,
            notificationKey: String,
            appFilter: String,
            replyText: String
        ): Result<String> {
            val cleanKey = notificationKey.trim()
            val cleanFilter = appFilter.trim().lowercase(Locale.ROOT)
            val target = synchronized(storeLock) {
                when {
                    cleanKey.isNotBlank() -> items.firstOrNull {
                        it.key == cleanKey && it.isActive && it.replyAction != null && it.remoteInput != null
                    }
                    cleanFilter.isNotBlank() -> items.firstOrNull {
                        it.isActive && it.replyAction != null && it.remoteInput != null && (
                            it.appName.lowercase(Locale.ROOT).contains(cleanFilter) ||
                                it.title.lowercase(Locale.ROOT).contains(cleanFilter) ||
                                it.packageName.lowercase(Locale.ROOT).contains(cleanFilter)
                            )
                    }
                    else -> null
                }
            } ?: return Result.failure(
                IllegalStateException("No active message notification with Quick Reply matched that request.")
            )

            val action = target.replyAction ?: return Result.failure(
                IllegalStateException("That notification does not support quick reply.")
            )
            val remoteInput = target.remoteInput ?: return Result.failure(
                IllegalStateException("That notification does not expose a reply input field.")
            )

            return try {
                val resultsBundle = Bundle().apply {
                    putCharSequence(remoteInput.resultKey, replyText)
                }
                val replyIntent = Intent()
                RemoteInput.addResultsToIntent(arrayOf(remoteInput), replyIntent, resultsBundle)
                action.actionIntent.send(context.applicationContext, 0, replyIntent)
                Result.success("Replied to ${target.title.ifBlank { target.appName }} (${target.appName}).")
            } catch (e: PendingIntent.CanceledException) {
                Result.failure(IllegalStateException("That notification already expired before replying."))
            } catch (e: Exception) {
                Result.failure(e)
            }
        }
    }

    override fun onListenerConnected() {
        super.onListenerConnected()
        try {
            val current = activeNotifications ?: return
            for (sbn in current) {
                upsert(sbn)
            }
        } catch (_: Exception) {
        }
    }

    override fun onNotificationPosted(sbn: StatusBarNotification?) {
        if (sbn == null) return
        upsert(sbn)
    }

    override fun onNotificationRemoved(sbn: StatusBarNotification?) {
        if (sbn == null) return
        synchronized(storeLock) {
            if (latestCallNotif?.key == sbn.key) {
                latestCallNotif = null
            }
            val idx = items.indexOfFirst { it.key == sbn.key }
            if (idx >= 0) {
                items[idx] = items[idx].copy(
                    isActive = false,
                    replyAction = null,
                    remoteInput = null
                )
            }
        }
    }

    private fun upsert(sbn: StatusBarNotification) {
        val pkg = sbn.packageName ?: return
        if (pkg == packageName) return

        val notif = sbn.notification ?: return
        val extras = notif.extras ?: Bundle.EMPTY
        val title = extras.getCharSequence(Notification.EXTRA_TITLE)?.toString()?.trim().orEmpty()
        val bigText = extras.getCharSequence(Notification.EXTRA_BIG_TEXT)?.toString()?.trim().orEmpty()
        val plainText = extras.getCharSequence(Notification.EXTRA_TEXT)?.toString()?.trim().orEmpty()
        val body = if (bigText.isNotBlank()) bigText else plainText

        if (notif.category == Notification.CATEGORY_CALL && title.isNotBlank()) {
            val appLabel = resolveAppLabel(pkg)
            var answerAct: Notification.Action? = null
            var declineAct: Notification.Action? = null
            val actList = notif.actions
            if (actList != null) {
                for (act in actList) {
                    val label = act.title?.toString()?.trim()?.lowercase(Locale.ROOT).orEmpty()
                    if (label.isBlank()) continue
                    if (answerAct == null && (label.contains("answer") || label.contains("accept") || label.contains("pick up") || label.contains("pickup"))) {
                        answerAct = act
                    } else if (declineAct == null && (label.contains("decline") || label.contains("reject") || label.contains("dismiss") || label.contains("hang up") || label.contains("hangup") || label.contains("end call") || label == "end")) {
                        declineAct = act
                    }
                }
            }
            synchronized(storeLock) {
                latestCallNotif = CapturedCallNotification(
                    key = sbn.key,
                    packageName = pkg,
                    appName = appLabel,
                    title = title,
                    text = body,
                    timestampMs = System.currentTimeMillis(),
                    answerAction = answerAct,
                    declineAction = declineAct
                )
            }
            val actionTitles = notif.actions
                ?.mapNotNull { it.title?.toString()?.trim() }
                ?.filter { it.isNotBlank() }
                ?.joinToString(",")
                .orEmpty()
            onCallNotification?.invoke(appLabel, title, body, actionTitles)
        }

        if (sbn.isOngoing) return
        if (title.isBlank() && body.isBlank()) return

        var replyAction: Notification.Action? = null
        var replyRemoteInput: RemoteInput? = null
        val actions = notif.actions
        if (actions != null) {
            for (act in actions) {
                val inputs = act.remoteInputs
                if (inputs != null && inputs.isNotEmpty()) {
                    replyAction = act
                    replyRemoteInput = inputs[0]
                    break
                }
            }
        }

        val entry = CapturedNotification(
            key = sbn.key,
            packageName = pkg,
            appName = resolveAppLabel(pkg),
            title = title,
            text = body,
            timestampMs = sbn.postTime,
            isActive = true,
            replyAction = replyAction,
            remoteInput = replyRemoteInput
        )

        synchronized(storeLock) {
            items.removeAll { it.key == entry.key }
            items.add(0, entry)
            if (items.size > MAX_ITEMS) {
                items.subList(MAX_ITEMS, items.size).clear()
            }
        }
    }

    private fun resolveAppLabel(pkg: String): String {
        return try {
            val info = packageManager.getApplicationInfo(pkg, 0)
            packageManager.getApplicationLabel(info).toString().ifBlank { pkg }
        } catch (_: PackageManager.NameNotFoundException) {
            pkg
        } catch (_: Exception) {
            pkg
        }
    }
}
