package com.jarvis.mobile.model

data class LensUiState(
    val isOpen: Boolean = false,
    val isTorchOn: Boolean = false,
    val isStreaming: Boolean = false,
    val isAnalyzing: Boolean = false,
    val lastAnalysisText: String = "",
    val lastError: String? = null
)
