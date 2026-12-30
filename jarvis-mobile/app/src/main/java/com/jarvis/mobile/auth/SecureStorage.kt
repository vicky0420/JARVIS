package com.jarvis.mobile.auth

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKey

/**
 * SecureStorage uses Android Keystore-backed AES-256 GCM encryption.
 * 
 * SECURITY RULES:
 * 1. Never logs plaintext keys or session tokens.
 * 2. Keystore key is hardware-backed on modern Android devices.
 * 3. Never writes secrets to unencrypted SharedPreferences.
 */
class SecureStorage(context: Context) {

    private val masterKey: MasterKey = MasterKey.Builder(context)
        .setKeyScheme(MasterKey.KeyScheme.AES256_GCM)
        .build()

    private val sharedPreferences: SharedPreferences = EncryptedSharedPreferences.create(
        context,
        "jarvis_secure_credentials",
        masterKey,
        EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
        EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM
    )

    companion object {
        private const val KEY_SERVER_URL = "server_url"
        private const val KEY_SESSION_TOKEN = "session_token"
        private const val KEY_DEVICE_TOKEN = "device_token"
        private const val KEY_PAIRING_CODE = "pairing_code"
        private const val KEY_DEVICE_ID = "device_id"
        private const val KEY_USER_ID = "synced_user_id"
        private const val KEY_USER_DISPLAY_NAME = "synced_user_display_name"
        private const val KEY_TRUST_DEV_CERTS = "trust_dev_certs"
        private const val KEY_VOICE_REPLY_ENABLED = "voice_reply_enabled"
        private const val KEY_LIVE_LISTENING_ENABLED = "live_listening_enabled"
        private const val KEY_BACKGROUND_LINK_ENABLED = "background_link_enabled"
        private const val KEY_SETUP_COMPLETE = "is_setup_complete"

        // Blank by default for fresh installs — users configure via QR scan or Settings
        const val DEFAULT_SERVER_URL = ""
    }

    var serverUrl: String
        get() = sharedPreferences.getString(KEY_SERVER_URL, DEFAULT_SERVER_URL) ?: DEFAULT_SERVER_URL
        set(value) = sharedPreferences.edit().putString(KEY_SERVER_URL, value.trim()).apply()

    var sessionToken: String?
        get() = sharedPreferences.getString(KEY_SESSION_TOKEN, null)
        set(value) = sharedPreferences.edit().putString(KEY_SESSION_TOKEN, value?.trim()).apply()

    var pairingCode: String?
        get() = sharedPreferences.getString(KEY_PAIRING_CODE, null)
        set(value) = sharedPreferences.edit().putString(KEY_PAIRING_CODE, value?.trim()).apply()

    /** Persistent device credential used to obtain fresh session tokens without re-entering the passkey. */
    var deviceToken: String?
        get() = sharedPreferences.getString(KEY_DEVICE_TOKEN, null)
        set(value) = sharedPreferences.edit().putString(KEY_DEVICE_TOKEN, value?.trim()).apply()

    var deviceId: String
        get() {
            var id = sharedPreferences.getString(KEY_DEVICE_ID, null)
            if (id == null) {
                id = "android-" + java.util.UUID.randomUUID().toString().take(8)
                sharedPreferences.edit().putString(KEY_DEVICE_ID, id).apply()
            }
            return id
        }
        private set(value) = sharedPreferences.edit().putString(KEY_DEVICE_ID, value).apply()

    var userId: String?
        get() = sharedPreferences.getString(KEY_USER_ID, null)
        set(value) = sharedPreferences.edit().putString(KEY_USER_ID, value?.trim()).apply()

    var userDisplayName: String?
        get() = sharedPreferences.getString(KEY_USER_DISPLAY_NAME, null)
        set(value) = sharedPreferences.edit().putString(KEY_USER_DISPLAY_NAME, value?.trim()).apply()

    var allowSelfSignedCertificates: Boolean
        get() = sharedPreferences.getBoolean(KEY_TRUST_DEV_CERTS, true)
        set(value) = sharedPreferences.edit().putBoolean(KEY_TRUST_DEV_CERTS, value).apply()

    var voiceReplyEnabled: Boolean
        get() = sharedPreferences.getBoolean(KEY_VOICE_REPLY_ENABLED, true)
        set(value) = sharedPreferences.edit().putBoolean(KEY_VOICE_REPLY_ENABLED, value).apply()

    var liveListeningEnabled: Boolean
        get() = sharedPreferences.getBoolean(KEY_LIVE_LISTENING_ENABLED, false)
        set(value) = sharedPreferences.edit().putBoolean(KEY_LIVE_LISTENING_ENABLED, value).apply()

    var backgroundLinkEnabled: Boolean
        get() = sharedPreferences.getBoolean(KEY_BACKGROUND_LINK_ENABLED, false)
        set(value) {
            sharedPreferences.edit().putBoolean(KEY_BACKGROUND_LINK_ENABLED, value).commit()
        }

    var isSetupComplete: Boolean
        get() = sharedPreferences.getBoolean(KEY_SETUP_COMPLETE, false)
        set(value) {
            sharedPreferences.edit().putBoolean(KEY_SETUP_COMPLETE, value).commit()
        }

    fun clearCredentials() {
        sharedPreferences.edit()
            .remove(KEY_SESSION_TOKEN)
            .remove(KEY_DEVICE_TOKEN)
            .remove(KEY_PAIRING_CODE)
            .putBoolean(KEY_SETUP_COMPLETE, false)
            .commit()
    }
}
