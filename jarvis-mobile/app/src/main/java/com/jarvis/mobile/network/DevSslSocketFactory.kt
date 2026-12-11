package com.jarvis.mobile.network

import android.annotation.SuppressLint
import android.content.Context
import com.jarvis.mobile.BuildConfig
import com.jarvis.mobile.R
import okhttp3.OkHttpClient
import java.security.KeyStore
import java.security.MessageDigest
import java.security.SecureRandom
import java.security.cert.CertificateFactory
import java.security.cert.X509Certificate
import javax.net.ssl.HttpsURLConnection
import javax.net.ssl.SSLContext
import javax.net.ssl.TrustManager
import javax.net.ssl.TrustManagerFactory
import javax.net.ssl.X509TrustManager

/**
 * TLS configuration for Windows JARVIS connections.
 *
 * - Debug builds with "Trust Local Self-Signed Certs" enabled accept local dev certs
 *   even if regenerated.
 * - Release builds (and strict mode) enforce normal system CAs PLUS exact SHA-256
 *   pinning against the bundled public `jarvis_server.crt` from your Windows PC.
 */
object DevSslSocketFactory {

    private fun sha256Fingerprint(cert: X509Certificate): ByteArray {
        return MessageDigest.getInstance("SHA-256").digest(cert.encoded)
    }

    private fun loadPinnedFingerprint(context: Context?): ByteArray? {
        if (context == null) return null
        return try {
            context.resources.openRawResource(R.raw.jarvis_server).use { stream ->
                val cf = CertificateFactory.getInstance("X.509")
                val cert = cf.generateCertificate(stream) as X509Certificate
                sha256Fingerprint(cert)
            }
        } catch (_: Exception) {
            null
        }
    }

    private fun defaultSystemTrustManager(): X509TrustManager? {
        return try {
            val factory = TrustManagerFactory.getInstance(TrustManagerFactory.getDefaultAlgorithm())
            factory.init(null as KeyStore?)
            factory.trustManagers.filterIsInstance<X509TrustManager>().firstOrNull()
        } catch (_: Exception) {
            null
        }
    }

    @SuppressLint("CustomX509TrustManager", "TrustAllX509TrustManager")
    fun applyDevTrustAllIfAllowed(
        builder: OkHttpClient.Builder,
        allowSelfSigned: Boolean,
        context: Context? = null
    ): OkHttpClient.Builder {
        // Debug convenience mode: allow any local self-signed cert when toggle is enabled
        if (BuildConfig.DEBUG && allowSelfSigned) {
            try {
                val trustAllCerts = arrayOf<TrustManager>(
                    object : X509TrustManager {
                        override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {}
                        override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {}
                        override fun getAcceptedIssuers(): Array<X509Certificate> = arrayOf()
                    }
                )
                val sslContext = SSLContext.getInstance("TLS").apply {
                    init(null, trustAllCerts, SecureRandom())
                }
                builder.sslSocketFactory(sslContext.socketFactory, trustAllCerts[0] as X509TrustManager)
                builder.hostnameVerifier { _, _ -> true }
            } catch (e: Exception) {
                e.printStackTrace()
            }
            return builder
        }

        // Release / strict mode: system CA verification OR exact pinned Windows PC certificate
        val pinnedDigest = loadPinnedFingerprint(context) ?: return builder
        val systemTm = defaultSystemTrustManager() ?: return builder

        try {
            val pinnedTm = object : X509TrustManager {
                override fun checkClientTrusted(chain: Array<out X509Certificate>?, authType: String?) {
                    systemTm.checkClientTrusted(chain, authType)
                }

                override fun checkServerTrusted(chain: Array<out X509Certificate>?, authType: String?) {
                    val leaf = chain?.firstOrNull()
                    if (leaf != null && MessageDigest.getInstance("SHA-256")
                            .digest(leaf.encoded)
                            .contentEquals(pinnedDigest)
                    ) {
                        return
                    }
                    systemTm.checkServerTrusted(chain, authType)
                }

                override fun getAcceptedIssuers(): Array<X509Certificate> = systemTm.acceptedIssuers
            }

            val sslContext = SSLContext.getInstance("TLS").apply {
                init(null, arrayOf<TrustManager>(pinnedTm), SecureRandom())
            }
            builder.sslSocketFactory(sslContext.socketFactory, pinnedTm)
            builder.hostnameVerifier { hostname, session ->
                if (HttpsURLConnection.getDefaultHostnameVerifier().verify(hostname, session)) {
                    return@hostnameVerifier true
                }
                val peerLeaf = try {
                    session.peerCertificates.firstOrNull() as? X509Certificate
                } catch (_: Exception) {
                    null
                }
                peerLeaf != null && sha256Fingerprint(peerLeaf).contentEquals(pinnedDigest)
            }
        } catch (e: Exception) {
            e.printStackTrace()
        }

        return builder
    }
}
