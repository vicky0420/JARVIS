package com.jarvis.mobile.network

import android.content.Context
import android.net.ConnectivityManager
import android.net.Network
import android.net.NetworkCapabilities
import android.net.NetworkRequest
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import java.net.Inet4Address
import java.net.NetworkInterface

data class TailscaleStatus(
    val isConnected: Boolean = false,
    val ipAddress: String? = null
)

/**
 * Monitors Android VPN/network state in real time to detect whether Tailscale
 * is connected (active VPN transport and/or Tailscale CGNAT 100.64.0.0/10 IP).
 */
class TailscaleMonitor(context: Context) {

    private val appContext = context.applicationContext
    private val connectivityManager =
        appContext.getSystemService(Context.CONNECTIVITY_SERVICE) as? ConnectivityManager

    private val _status = MutableStateFlow(readCurrentStatus())
    val status: StateFlow<TailscaleStatus> = _status.asStateFlow()

    private var defaultCallback: ConnectivityManager.NetworkCallback? = null
    private var vpnCallback: ConnectivityManager.NetworkCallback? = null

    init {
        registerCallbacks()
    }

    fun refresh() {
        _status.value = readCurrentStatus()
    }

    private fun registerCallbacks() {
        val cm = connectivityManager ?: return
        try {
            val dcb = object : ConnectivityManager.NetworkCallback() {
                override fun onAvailable(network: Network) = refresh()
                override fun onLost(network: Network) = refresh()
                override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) = refresh()
            }
            cm.registerDefaultNetworkCallback(dcb)
            defaultCallback = dcb
        } catch (_: Exception) {
        }

        try {
            val req = NetworkRequest.Builder()
                .addTransportType(NetworkCapabilities.TRANSPORT_VPN)
                .removeCapability(NetworkCapabilities.NET_CAPABILITY_NOT_VPN)
                .build()
            val vcb = object : ConnectivityManager.NetworkCallback() {
                override fun onAvailable(network: Network) = refresh()
                override fun onLost(network: Network) = refresh()
                override fun onCapabilitiesChanged(network: Network, caps: NetworkCapabilities) = refresh()
            }
            cm.registerNetworkCallback(req, vcb)
            vpnCallback = vcb
        } catch (_: Exception) {
        }
    }

    @Suppress("DEPRECATION")
    private fun readCurrentStatus(): TailscaleStatus {
        val cm = connectivityManager
        var vpnActive = false
        var detectedIp: String? = null

        if (cm != null) {
            try {
                for (network in cm.allNetworks) {
                    val caps = cm.getNetworkCapabilities(network) ?: continue
                    if (caps.hasTransport(NetworkCapabilities.TRANSPORT_VPN)) {
                        vpnActive = true
                        val props = cm.getLinkProperties(network)
                        val matchIp = props?.linkAddresses
                            ?.mapNotNull { it.address as? Inet4Address }
                            ?.firstOrNull { isTailscaleIpv4(it) }
                            ?.hostAddress
                        if (!matchIp.isNullOrBlank()) {
                            detectedIp = matchIp
                            break
                        }
                    }
                }
            } catch (_: Exception) {
            }
        }

        if (detectedIp == null) {
            detectedIp = findTailscaleInterfaceIp()
        }

        // Tailscale always assigns a 100.64.0.0/10 CGNAT IP on its tun interface;
        // fall back to active VPN + tun interface check only if IP wasn't readable.
        val connected = !detectedIp.isNullOrBlank() || (vpnActive && hasActiveTunInterface())
        return TailscaleStatus(isConnected = connected, ipAddress = detectedIp)
    }

    private fun isTailscaleIpv4(addr: Inet4Address): Boolean {
        val raw = addr.address
        if (raw.size != 4) return false
        val b0 = raw[0].toInt() and 0xFF
        val b1 = raw[1].toInt() and 0xFF
        // Tailscale CGNAT range: 100.64.0.0/10 (100.64.x.x .. 100.127.x.x)
        return b0 == 100 && b1 in 64..127
    }

    private fun findTailscaleInterfaceIp(): String? {
        return try {
            val ifaces = NetworkInterface.getNetworkInterfaces() ?: return null
            while (ifaces.hasMoreElements()) {
                val iface = ifaces.nextElement()
                if (!iface.isUp || iface.isLoopback) continue
                val addrs = iface.inetAddresses
                while (addrs.hasMoreElements()) {
                    val addr = addrs.nextElement()
                    if (addr is Inet4Address && isTailscaleIpv4(addr)) {
                        return addr.hostAddress
                    }
                }
            }
            null
        } catch (_: Exception) {
            null
        }
    }

    private fun hasActiveTunInterface(): Boolean {
        return try {
            val ifaces = NetworkInterface.getNetworkInterfaces() ?: return false
            while (ifaces.hasMoreElements()) {
                val iface = ifaces.nextElement()
                val name = iface.name.orEmpty().lowercase()
                if (iface.isUp && !iface.isLoopback && (name.startsWith("tun") || name.contains("tailscale"))) {
                    return true
                }
            }
            false
        } catch (_: Exception) {
            false
        }
    }

    fun shutdown() {
        val cm = connectivityManager ?: return
        defaultCallback?.let { cb ->
            try { cm.unregisterNetworkCallback(cb) } catch (_: Exception) {}
        }
        vpnCallback?.let { cb ->
            try { cm.unregisterNetworkCallback(cb) } catch (_: Exception) {}
        }
        defaultCallback = null
        vpnCallback = null
    }
}
