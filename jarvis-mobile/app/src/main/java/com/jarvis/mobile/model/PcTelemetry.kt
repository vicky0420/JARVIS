package com.jarvis.mobile.model

data class PcTelemetry(
    val cpuPercent: Float? = null,
    val gpuPercent: Float? = null,
    val ramPercent: Float? = null,
    val ramUsedGb: Float? = null,
    val ramTotalGb: Float? = null,
    val tempC: Float? = null,
    val tempSource: String = "",
    val vramUsedMb: Int? = null,
    val vramTotalMb: Int? = null,
    val updatedAtMs: Long = 0L
)
