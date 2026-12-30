package com.jarvis.mobile.model

enum class PcPowerState {
    ONLINE,
    SLEEPING
}

enum class PcLockState {
    LOCKED,
    UNLOCKED,
    STANDBY
}

data class QuotaMetric(
    val used: Int = 0,
    val limit: Int? = null
)

data class QuotaStatus(
    val model: String = "gemini-3.5-flash-lite",
    val rpm: QuotaMetric = QuotaMetric(used = 0, limit = 15),
    val tpm: QuotaMetric = QuotaMetric(used = 0, limit = 250000),
    val rpd: QuotaMetric = QuotaMetric(used = 0, limit = 500),
    val usagePercent: Int = 0,
    val warningTriggered: Boolean = false,
    val warningMessage: String? = null,
    val paused: Boolean = false,
    val pauseReason: String? = null,
    val retryAfterSec: Int = 0,
    val updatedAtMs: Long = 0L
)

data class PcStatus(
    val power: PcPowerState = PcPowerState.SLEEPING,
    val lockState: PcLockState = PcLockState.STANDBY,
    val lastHeartbeatMs: Long = 0L,
    val quota: QuotaStatus? = null
) {
    val isOnline: Boolean
        get() = power == PcPowerState.ONLINE
}
