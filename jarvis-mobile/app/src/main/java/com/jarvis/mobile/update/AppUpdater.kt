package com.jarvis.mobile.update

import android.content.Context
import android.content.Intent
import androidx.core.content.FileProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import okhttp3.OkHttpClient
import okhttp3.Request
import org.json.JSONObject
import java.io.File
import java.util.concurrent.TimeUnit

data class UpdateInfo(
    val updateAvailable: Boolean,
    val currentVersion: String,
    val latestVersion: String,
    val releaseNotes: String = "",
    val apkDownloadUrl: String = "",
    val message: String = "Up to date"
)

object AppUpdater {
    const val LATEST_RELEASE_URL = "https://api.github.com/repos/vicky0420/JARVIS/releases/latest"

    fun parseVersion(tag: String): List<Int> {
        val cleaned = tag.trim().removePrefix("v").removePrefix("V")
        if (cleaned.isBlank()) return listOf(0)
        val core = cleaned.takeWhile { it.isDigit() || it == '.' }
        val parts = core.split(".").mapNotNull { it.toIntOrNull() }
        return if (parts.isNotEmpty()) parts else listOf(0)
    }

    fun isNewerVersion(latestTag: String, currentVersion: String): Boolean {
        val lat = parseVersion(latestTag)
        val cur = parseVersion(currentVersion)
        val maxLen = maxOf(lat.size, cur.size)
        for (i in 0 until maxLen) {
            val l = lat.getOrElse(i) { 0 }
            val c = cur.getOrElse(i) { 0 }
            if (l != c) return l > c
        }
        return false
    }

    suspend fun checkForUpdates(currentVersion: String): UpdateInfo = withContext(Dispatchers.IO) {
        val upToDate = UpdateInfo(
            updateAvailable = false,
            currentVersion = currentVersion,
            latestVersion = currentVersion,
            message = "You're up to date (v$currentVersion)"
        )
        try {
            val client = OkHttpClient.Builder()
                .connectTimeout(8, TimeUnit.SECONDS)
                .readTimeout(8, TimeUnit.SECONDS)
                .build()
            val req = Request.Builder()
                .url(LATEST_RELEASE_URL)
                .header("Accept", "application/vnd.github+json")
                .header("User-Agent", "JARVIS-Mobile/$currentVersion")
                .build()
            client.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) {
                    return@withContext upToDate
                }
                val body = resp.body?.string().orEmpty()
                if (body.isBlank()) return@withContext upToDate
                val obj = JSONObject(body)
                val tag = obj.optString("tag_name").trim()
                val notes = obj.optString("body").trim()
                val assets = obj.optJSONArray("assets")
                var apkUrl = ""
                if (assets != null) {
                    for (i in 0 until assets.length()) {
                        val a = assets.optJSONObject(i) ?: continue
                        val name = a.optString("name").lowercase()
                        if (name.endsWith(".apk")) {
                            apkUrl = a.optString("browser_download_url")
                            break
                        }
                    }
                }
                if (tag.isNotBlank() && isNewerVersion(tag, currentVersion)) {
                    if (apkUrl.isBlank()) {
                        // Release exists for another platform (e.g., Windows-only EXE release)
                        upToDate.copy(
                            message = "You're up to date — no Android update available (v$currentVersion)"
                        )
                    } else {
                        UpdateInfo(
                            updateAvailable = true,
                            currentVersion = currentVersion,
                            latestVersion = tag.removePrefix("v").removePrefix("V"),
                            releaseNotes = notes,
                            apkDownloadUrl = apkUrl,
                            message = "Update available: $tag"
                        )
                    }
                } else {
                    upToDate.copy(
                        latestVersion = tag.removePrefix("v").removePrefix("V").ifBlank { currentVersion },
                        releaseNotes = notes
                    )
                }
            }
        } catch (_: Exception) {
            upToDate
        }
    }

    suspend fun downloadAndInstallApk(
        context: Context,
        apkUrl: String,
        onProgress: (Float) -> Unit
    ): Result<Unit> = withContext(Dispatchers.IO) {
        try {
            val dir = File(context.cacheDir, "updates").apply { mkdirs() }
            val outFile = File(dir, "JARVIS-Update.apk")
            val client = OkHttpClient.Builder()
                .connectTimeout(15, TimeUnit.SECONDS)
                .readTimeout(120, TimeUnit.SECONDS)
                .build()
            val req = Request.Builder().url(apkUrl).build()
            client.newCall(req).execute().use { resp ->
                if (!resp.isSuccessful) {
                    return@withContext Result.failure(IllegalStateException("Download failed (HTTP ${resp.code})"))
                }
                val body = resp.body ?: return@withContext Result.failure(IllegalStateException("Empty APK response"))
                val total = body.contentLength()
                var done = 0L
                body.byteStream().use { input ->
                    outFile.outputStream().use { output ->
                        val buf = ByteArray(16 * 1024)
                        while (true) {
                            val n = input.read(buf)
                            if (n <= 0) break
                            output.write(buf, 0, n)
                            done += n
                            if (total > 0L) {
                                onProgress((done.toFloat() / total.toFloat()).coerceIn(0f, 1f))
                            }
                        }
                    }
                }
            }
            val uri = FileProvider.getUriForFile(
                context,
                "${context.packageName}.fileprovider",
                outFile
            )
            val intent = Intent(Intent.ACTION_VIEW).apply {
                setDataAndType(uri, "application/vnd.android.package-archive")
                addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            withContext(Dispatchers.Main) {
                context.startActivity(intent)
            }
            Result.success(Unit)
        } catch (e: Exception) {
            Result.failure(e)
        }
    }
}
