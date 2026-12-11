package com.jarvis.mobile.ui.theme

import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.Composable

private val DarkColorScheme = darkColorScheme(
    primary = StarkCyan,
    onPrimary = StarkDarkBg,
    primaryContainer = StarkSurfaceVariant,
    onPrimaryContainer = StarkText,
    secondary = StarkGold,
    onSecondary = StarkDarkBg,
    secondaryContainer = StarkSurfaceVariant,
    onSecondaryContainer = StarkGoldBright,
    background = StarkDarkBg,
    surface = StarkSurface,
    surfaceVariant = StarkSurfaceVariant,
    onBackground = StarkText,
    onSurface = StarkText,
    onSurfaceVariant = StarkTextDim,
    outline = StarkCyanDim,
    error = StarkRed
)

@Composable
fun JARVISMobileTheme(
    content: @Composable () -> Unit
) {
    MaterialTheme(
        colorScheme = DarkColorScheme,
        typography = Typography,
        content = content
    )
}
