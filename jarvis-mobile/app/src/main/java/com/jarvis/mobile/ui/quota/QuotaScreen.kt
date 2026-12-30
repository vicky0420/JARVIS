package com.jarvis.mobile.ui.quota

import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.PauseCircle
import androidx.compose.material.icons.filled.Shield
import androidx.compose.material.icons.filled.Warning
import androidx.compose.material3.*
import androidx.compose.runtime.Composable
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.jarvis.mobile.model.ConnectionState
import com.jarvis.mobile.model.QuotaMetric
import com.jarvis.mobile.model.QuotaStatus
import com.jarvis.mobile.ui.chat.ChatViewModel
import com.jarvis.mobile.ui.theme.*
import java.util.Locale

@Composable
fun QuotaScreen(
    viewModel: ChatViewModel,
    onNavigateBack: () -> Unit
) {
    val uiState by viewModel.uiState.collectAsState()
    val quota = uiState.quotaStatus
    val isConnected = uiState.connectionState is ConnectionState.Connected

    StarkHudBackground {
        Scaffold(
            containerColor = Color.Transparent,
            topBar = {
                Column(modifier = Modifier.statusBarsPadding()) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 14.dp, vertical = 12.dp),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Row(
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.spacedBy(10.dp),
                            modifier = Modifier.weight(1f)
                        ) {
                            HudCircleIconButton(onClick = onNavigateBack) {
                                Icon(
                                    Icons.AutoMirrored.Filled.ArrowBack,
                                    contentDescription = "Back",
                                    tint = StarkCyan,
                                    modifier = Modifier.size(18.dp)
                                )
                            }
                            Column {
                                Text(
                                    text = "API QUOTA MONITOR",
                                    style = MaterialTheme.typography.titleMedium.copy(
                                        fontFamily = FontFamily.Monospace,
                                        fontWeight = FontWeight.Bold,
                                        letterSpacing = 1.4.sp
                                    ),
                                    color = StarkCyan
                                )
                                Text(
                                    text = if (isConnected) "LIVE TELEMETRY // UTC-8 DAILY RESET" else "LAST KNOWN SNAPSHOT // STANDBY",
                                    style = MaterialTheme.typography.labelSmall.copy(
                                        fontSize = 8.5.sp,
                                        letterSpacing = 0.8.sp
                                    ),
                                    color = StarkTextDim
                                )
                            }
                        }

                        // Active Gemini model badge
                        Surface(
                            shape = rememberChamferedShape(6.dp),
                            color = Color(0xFF072338),
                            border = BorderStroke(1.dp, StarkGold.copy(alpha = 0.7f))
                        ) {
                            Text(
                                text = quota.model,
                                style = MaterialTheme.typography.labelSmall.copy(
                                    fontFamily = FontFamily.Monospace,
                                    fontWeight = FontWeight.Bold,
                                    fontSize = 9.5.sp,
                                    letterSpacing = 0.5.sp
                                ),
                                color = StarkGoldBright,
                                modifier = Modifier.padding(horizontal = 9.dp, vertical = 5.dp),
                                maxLines = 1
                            )
                        }
                    }

                    HorizontalDivider(color = StarkCyan.copy(alpha = 0.35f))
                }
            }
        ) { innerPadding ->
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(innerPadding)
                    .verticalScroll(rememberScrollState())
                    .padding(horizontal = 14.dp, vertical = 14.dp),
                verticalArrangement = Arrangement.spacedBy(14.dp)
            ) {
                QuotaDetailCard(quota = quota)
                SafetyGuardCard(quota = quota)
            }
        }
    }
}

@Composable
private fun QuotaDetailCard(quota: QuotaStatus) {
    val isExceeded = quota.usagePercent >= 100
    val accent = when {
        isExceeded -> StarkRed
        quota.warningTriggered || quota.usagePercent >= 75 -> StarkGoldBright
        else -> StarkCyan
    }

    HudChamferCard(
        modifier = Modifier.fillMaxWidth(),
        cutSize = 10.dp,
        borderColor = accent.copy(alpha = 0.65f),
        accentColor = accent,
        fillColor = Color(0xFF071322).copy(alpha = 0.92f),
        contentPadding = 14.dp
    ) {
        Column(
            modifier = Modifier.fillMaxWidth(),
            verticalArrangement = Arrangement.spacedBy(12.dp)
        ) {
            Row(
                modifier = Modifier.fillMaxWidth(),
                horizontalArrangement = Arrangement.SpaceBetween,
                verticalAlignment = Alignment.CenterVertically
            ) {
                Text(
                    text = "FREE-TIER QUOTA CONSUMPTION",
                    style = MaterialTheme.typography.labelSmall.copy(
                        fontFamily = FontFamily.Monospace,
                        fontWeight = FontWeight.Bold,
                        fontSize = 10.sp,
                        letterSpacing = 1.sp
                    ),
                    color = accent
                )
                Text(
                    text = "${quota.usagePercent}% PEAK",
                    style = MaterialTheme.typography.labelSmall.copy(
                        fontFamily = FontFamily.Monospace,
                        fontWeight = FontWeight.Bold,
                        fontSize = 10.sp
                    ),
                    color = accent
                )
            }

            QuotaMetricRow(
                title = "RPM (Req/Min)",
                metric = quota.rpm,
                forceColor = if (isExceeded) StarkRed else null
            )
            QuotaMetricRow(
                title = "TPM (Tokens/Min)",
                metric = quota.tpm,
                forceColor = if (isExceeded) StarkRed else null
            )
            QuotaMetricRow(
                title = "RPD (Req/Day)",
                metric = quota.rpd,
                forceColor = if (isExceeded) StarkRed else null
            )

            HorizontalDivider(color = StarkCyan.copy(alpha = 0.25f))

            // 4) OVERALL LIMIT with 90% auto-pause threshold marker
            QuotaProgressRow(
                label = "OVERALL LIMIT",
                valueText = "${quota.usagePercent}%",
                fraction = (quota.usagePercent / 100f).coerceIn(0f, 1f),
                barColor = accent,
                thresholdFraction = 0.90f
            )
        }
    }
}

@Composable
private fun QuotaMetricRow(
    title: String,
    metric: QuotaMetric,
    forceColor: Color? = null
) {
    val limit = metric.limit
    val fraction = if (limit != null && limit > 0) {
        (metric.used.toFloat() / limit.toFloat()).coerceIn(0f, 1f)
    } else {
        0f
    }
    val pct = fraction * 100f
    val color = forceColor ?: when {
        pct >= 90f -> StarkRed
        pct >= 75f -> StarkGoldBright
        else -> StarkCyan
    }
    val valueText = if (limit == null) "${metric.used} / ∞" else "${metric.used} / $limit"

    QuotaProgressRow(
        label = title,
        valueText = valueText,
        fraction = fraction,
        barColor = color,
        thresholdFraction = null
    )
}

@Composable
private fun QuotaProgressRow(
    label: String,
    valueText: String,
    fraction: Float,
    barColor: Color,
    thresholdFraction: Float?
) {
    Column(
        modifier = Modifier.fillMaxWidth(),
        verticalArrangement = Arrangement.spacedBy(5.dp)
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically
        ) {
            Text(
                text = label,
                style = MaterialTheme.typography.labelSmall.copy(
                    fontFamily = FontFamily.Monospace,
                    fontWeight = FontWeight.Bold,
                    fontSize = 10.sp,
                    letterSpacing = 0.7.sp
                ),
                color = StarkText
            )
            Text(
                text = valueText,
                style = MaterialTheme.typography.labelSmall.copy(
                    fontFamily = FontFamily.Monospace,
                    fontWeight = FontWeight.Bold,
                    fontSize = 10.5.sp
                ),
                color = barColor
            )
        }

        Canvas(
            modifier = Modifier
                .fillMaxWidth()
                .height(10.dp)
        ) {
            val h = size.height
            val w = size.width
            val trackH = 6.dp.toPx()
            val top = (h - trackH) / 2f

            drawRoundRect(
                color = Color(0xFF0A1D33),
                topLeft = Offset(0f, top),
                size = Size(w, trackH),
                cornerRadius = CornerRadius(3.dp.toPx(), 3.dp.toPx())
            )

            val fillW = (w * fraction.coerceIn(0f, 1f))
            if (fillW > 0f) {
                drawRoundRect(
                    brush = Brush.horizontalGradient(
                        colors = listOf(barColor.copy(alpha = 0.75f), barColor)
                    ),
                    topLeft = Offset(0f, top),
                    size = Size(fillW, trackH),
                    cornerRadius = CornerRadius(3.dp.toPx(), 3.dp.toPx())
                )
            }

            if (thresholdFraction != null) {
                val mx = w * thresholdFraction.coerceIn(0f, 1f)
                drawLine(
                    color = StarkGoldBright.copy(alpha = 0.9f),
                    start = Offset(mx, 0f),
                    end = Offset(mx, h),
                    strokeWidth = 2.dp.toPx()
                )
            }
        }
    }
}

@Composable
private fun SafetyGuardCard(quota: QuotaStatus) {
    val isExceeded = quota.usagePercent >= 100
    val isWarn = !isExceeded && (quota.warningTriggered || quota.usagePercent >= 75)

    val borderColor = when {
        isExceeded -> StarkRed.copy(alpha = 0.85f)
        isWarn -> StarkGoldBright.copy(alpha = 0.85f)
        else -> StarkEmerald.copy(alpha = 0.70f)
    }
    val accentColor = when {
        isExceeded -> StarkRed
        isWarn -> StarkGoldBright
        else -> StarkEmerald
    }
    val fillColor = when {
        isExceeded -> Color(0xFF2B1018).copy(alpha = 0.92f)
        isWarn -> Color(0xFF281D08).copy(alpha = 0.92f)
        else -> Color(0xFF071D22).copy(alpha = 0.90f)
    }

    HudChamferCard(
        modifier = Modifier.fillMaxWidth(),
        cutSize = 10.dp,
        borderColor = borderColor,
        accentColor = accentColor,
        fillColor = fillColor,
        contentPadding = 14.dp
    ) {
        Column(
            modifier = Modifier.fillMaxWidth(),
            verticalArrangement = Arrangement.spacedBy(8.dp)
        ) {
            Row(
                verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(8.dp)
            ) {
                Icon(
                    imageVector = when {
                        isExceeded -> Icons.Default.Warning
                        isWarn -> Icons.Default.Warning
                        else -> Icons.Default.Shield
                    },
                    contentDescription = null,
                    tint = accentColor,
                    modifier = Modifier.size(18.dp)
                )
                Text(
                    text = when {
                        isExceeded -> "QUOTA EXCEEDED (${quota.usagePercent}%) • ACTIVE"
                        isWarn -> "⚠ WARNING • Approaching Limit"
                        else -> "● ACTIVE • Monitoring Usage"
                    },
                    style = MaterialTheme.typography.labelMedium.copy(
                        fontFamily = FontFamily.Monospace,
                        fontWeight = FontWeight.Bold,
                        letterSpacing = 0.8.sp
                    ),
                    color = accentColor
                )
            }

            if (isExceeded) {
                Text(
                    text = "Usage has exceeded 100% of the configured limit. JARVIS remains active without interruption.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = Color(0xFFFECACA)
                )
            } else if (isWarn) {
                Text(
                    text = "Approaching free-tier usage limit (${quota.usagePercent}%). JARVIS will continue running normally.",
                    style = MaterialTheme.typography.bodyMedium,
                    color = Color(0xFFFDE68A)
                )
            } else {
                Text(
                    text = "Monitoring RPM, TPM, and daily UTC-8 RPD. JARVIS never auto-pauses.",
                    style = MaterialTheme.typography.bodySmall,
                    color = StarkTextDim
                )
            }
        }
    }
}
