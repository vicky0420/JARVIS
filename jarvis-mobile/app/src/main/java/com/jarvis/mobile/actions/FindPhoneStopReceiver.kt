package com.jarvis.mobile.actions

import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import com.jarvis.mobile.JarvisApplication

class FindPhoneStopReceiver : BroadcastReceiver() {
    companion object {
        const val ACTION_STOP_FIND_PHONE = "com.jarvis.mobile.ACTION_STOP_FIND_PHONE"
    }

    override fun onReceive(context: Context, intent: Intent?) {
        if (intent?.action == ACTION_STOP_FIND_PHONE) {
            val app = context.applicationContext as? JarvisApplication
            app?.actionHandler?.stopFindPhone()
        }
    }
}
