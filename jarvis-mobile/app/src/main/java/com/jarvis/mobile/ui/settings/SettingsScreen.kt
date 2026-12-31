package com.jarvis.mobile.ui.settings

import android.Manifest
import android.app.NotificationManager
import android.content.Context
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.PowerManager
import android.provider.Settings
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.automirrored.filled.ArrowBack
import androidx.compose.material.icons.filled.Save
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalLifecycleOwner
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import com.jarvis.mobile.JarvisApplication
import com.jarvis.mobile.BuildConfig
import com.jarvis.mobile.auth.SecureStorage
import com.jarvis.mobile.update.AppUpdater
import com.jarvis.mobile.update.UpdateInfo
import kotlinx.coroutines.launch
import com.jarvis.mobile.service.JarvisAccessibilityService
import com.jarvis.mobile.ui.theme.*

@Composable
fun SettingsScreen(
    secureStorage: SecureStorage,
    onNavigateBack: () -> Unit,
    onServerUrlChanged: () -> Unit,
    onBackgroundLinkChanged: (Boolean) -> Unit = {}
) {
    val context = LocalContext.current
    var serverUrlInput by remember { mutableStateOf(secureStorage.serverUrl) }
    var allowDevCerts by remember { mutableStateOf(secureStorage.allowSelfSignedCertificates) }
    var backgroundLinkEnabled by remember { mutableStateOf(secureStorage.backgroundLinkEnabled) }
    var showSavedSnackbar by remember { mutableStateOf(false) }
    var permissionMessage by remember { mutableStateOf<String?>(null) }
    var refreshTick by remember { mutableIntStateOf(0) }

    val lifecycleOwner = LocalLifecycleOwner.current
    DisposableEffect(lifecycleOwner) {
        val observer = LifecycleEventObserver { _, event ->
            if (event == Lifecycle.Event.ON_RESUME) {
                refreshTick++
            }
        }
        lifecycleOwner.lifecycle.addObserver(observer)
        onDispose { lifecycleOwner.lifecycle.removeObserver(observer) }
    }

    val notificationAccessEnabled = remember(refreshTick) {
        context.packageName in NotificationManagerCompat.getEnabledListenerPackages(context)
    }
    val dndAccessEnabled = remember(refreshTick) {
        val nm = context.getSystemService(Context.NOTIFICATION_SERVICE) as? NotificationManager
        nm?.isNotificationPolicyAccessGranted == true
    }
    val locationGranted = remember(refreshTick) {
        ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_FINE_LOCATION) == PackageManager.PERMISSION_GRANTED ||
            ContextCompat.checkSelfPermission(context, Manifest.permission.ACCESS_COARSE_LOCATION) == PackageManager.PERMISSION_GRANTED
    }
    val contactsGranted = remember(refreshTick) {
        ContextCompat.checkSelfPermission(context, Manifest.permission.READ_CONTACTS) == PackageManager.PERMISSION_GRANTED
    }
    val callGranted = remember(refreshTick) {
        ContextCompat.checkSelfPermission(context, Manifest.permission.CALL_PHONE) == PackageManager.PERMISSION_GRANTED
    }
    val callControlGranted = remember(refreshTick) {
        ContextCompat.checkSelfPermission(context, Manifest.permission.READ_PHONE_STATE) == PackageManager.PERMISSION_GRANTED &&
            ContextCompat.checkSelfPermission(context, Manifest.permission.READ_CALL_LOG) == PackageManager.PERMISSION_GRANTED &&
            ContextCompat.checkSelfPermission(context, Manifest.permission.ANSWER_PHONE_CALLS) == PackageManager.PERMISSION_GRANTED
    }
    val batteryUnrestricted = remember(refreshTick) {
        val pm = context.getSystemService(Context.POWER_SERVICE) as? PowerManager
        pm?.isIgnoringBatteryOptimizations(context.packageName) == true
    }
    val overlayAllowed = remember(refreshTick) {
        Settings.canDrawOverlays(context)
    }
    val screenCaptureEnabled = remember(refreshTick) {
        JarvisAccessibilityService.isEnabled(context)
    }
    val writeSettingsAllowed = remember(refreshTick) {
        Settings.System.canWrite(context)
    }
    val photosGranted = remember(refreshTick) {
        val perm = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
            Manifest.permission.READ_MEDIA_IMAGES
        } else {
            Manifest.permission.READ_EXTERNAL_STORAGE
        }
        ContextCompat.checkSelfPermission(context, perm) == PackageManager.PERMISSION_GRANTED
    }

    val singlePermLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { granted ->
        refreshTick++
        if (!granted) {
            permissionMessage = "If Android stopped asking, tap the button again or allow the permission in Phone Settings -> Apps -> JARVIS Mobile."
        } else {
            permissionMessage = null
        }
    }

    val multiPermLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestMultiplePermissions()
    ) { results ->
        refreshTick++
        if (results[Manifest.permission.READ_PHONE_STATE] == true) {
            (context.applicationContext as? JarvisApplication)?.actionHandler?.ensureCallMonitorRegistered()
        }
    }

    val notificationPermissionLauncher = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.RequestPermission()
    ) { granted ->
        refreshTick++
        if (granted) {
            permissionMessage = null
            backgroundLinkEnabled = true
            onBackgroundLinkChanged(true)
        } else {
            backgroundLinkEnabled = false
            onBackgroundLinkChanged(false)
            permissionMessage = "Please allow Notifications in Android Settings so JARVIS can stay connected in the background."
        }
    }

    StarkHudBackground {
        Scaffold(
            containerColor = androidx.compose.ui.graphics.Color.Transparent,
            topBar = {
                Column(modifier = Modifier.statusBarsPadding()) {
                    Row(
                        modifier = Modifier
                            .fillMaxWidth()
                            .padding(horizontal = 14.dp, vertical = 12.dp),
                        verticalAlignment = Alignment.CenterVertically
                    ) {
                        HudCircleIconButton(onClick = onNavigateBack) {
                            Icon(
                                Icons.AutoMirrored.Filled.ArrowBack,
                                contentDescription = "Back",
                                tint = StarkCyan,
                                modifier = Modifier.size(18.dp)
                            )
                        }
                        Spacer(modifier = Modifier.width(12.dp))
                        Column {
                            Text(
                                text = "SETTINGS & NETWORKING",
                                style = MaterialTheme.typography.titleMedium.copy(
                                    fontFamily = FontFamily.Monospace,
                                    fontWeight = FontWeight.Bold,
                                    letterSpacing = 1.8.sp
                                ),
                                color = StarkCyan
                            )
                            Text(
                                text = "SYS.CONFIG // PERMISSIONS & LINK",
                                style = MaterialTheme.typography.labelSmall.copy(fontSize = 9.sp),
                                color = StarkGoldBright.copy(alpha = 0.8f)
                            )
                        }
                    }
                    HorizontalDivider(color = StarkCyan.copy(alpha = 0.28f))
                }
            },
            floatingActionButton = {
                ExtendedFloatingActionButton(
                    onClick = {
                        secureStorage.serverUrl = serverUrlInput
                        secureStorage.allowSelfSignedCertificates = allowDevCerts
                        showSavedSnackbar = true
                        onServerUrlChanged()
                    },
                    shape = rememberChamferedShape(10.dp),
                    containerColor = StarkCyan,
                    contentColor = StarkDarkBg,
                    icon = { Icon(Icons.Default.Save, contentDescription = null) },
                    text = {
                        Text(
                            "SAVE & APPLY",
                            style = MaterialTheme.typography.labelMedium.copy(
                                fontFamily = FontFamily.Monospace,
                                fontWeight = FontWeight.Bold
                            )
                        )
                    }
                )
            }
        ) { padding ->
            Column(
                modifier = Modifier
                    .fillMaxSize()
                    .padding(padding)
                    .padding(horizontal = 16.dp, vertical = 12.dp)
                    .verticalScroll(rememberScrollState()),
                verticalArrangement = Arrangement.spacedBy(14.dp)
            ) {
                SectionHudTitle("BACKGROUND CONNECTION")

                HudChamferCard(
                    modifier = Modifier.fillMaxWidth(),
                    cutSize = 10.dp,
                    borderColor = StarkCyan.copy(alpha = 0.45f),
                    accentColor = StarkCyan,
                    contentPadding = 14.dp
                ) {
                    Row(
                        modifier = Modifier.fillMaxWidth(),
                        verticalAlignment = Alignment.CenterVertically,
                        horizontalArrangement = Arrangement.SpaceBetween
                    ) {
                        Column(modifier = Modifier.weight(1f).padding(end = 10.dp)) {
                            Text(
                                "Stay Connected in Background",
                                style = MaterialTheme.typography.bodyLarge,
                                color = StarkText
                            )
                            Text(
                                if (backgroundLinkEnabled) {
                                    "Active — stays connected when opening other apps or locking screen"
                                } else {
                                    "Off — Android pauses connection when switching away from JARVIS"
                                },
                                style = MaterialTheme.typography.labelSmall,
                                color = if (backgroundLinkEnabled) StarkEmerald else StarkTextDim
                            )
                        }
                        Switch(
                            checked = backgroundLinkEnabled,
                            onCheckedChange = { wantEnabled ->
                                if (wantEnabled && Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                                    val granted = ContextCompat.checkSelfPermission(
                                        context,
                                        Manifest.permission.POST_NOTIFICATIONS
                                    ) == PackageManager.PERMISSION_GRANTED
                                    if (!granted) {
                                        notificationPermissionLauncher.launch(Manifest.permission.POST_NOTIFICATIONS)
                                        return@Switch
                                    }
                                }
                                backgroundLinkEnabled = wantEnabled
                                onBackgroundLinkChanged(wantEnabled)
                                if (wantEnabled) permissionMessage = null
                            }
                        )
                    }
                }

                if (permissionMessage != null) {
                    Text(
                        text = permissionMessage!!,
                        style = MaterialTheme.typography.bodySmall,
                        color = StarkRed
                    )
                }

                SectionHudTitle("GROUP 3 PHONE PERMISSIONS")

                PermissionSettingRow(
                    title = "Notification Access",
                    subtitle = "Lets PC JARVIS read alerts and reply after your confirmation",
                    enabled = notificationAccessEnabled,
                    onAction = {
                        context.startActivity(Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS))
                    }
                )

                PermissionSettingRow(
                    title = "Do Not Disturb Access",
                    subtitle = "Lets PC JARVIS switch Silent, Vibrate, Normal, or DND",
                    enabled = dndAccessEnabled,
                    onAction = {
                        context.startActivity(Intent(Settings.ACTION_NOTIFICATION_POLICY_ACCESS_SETTINGS))
                    }
                )

                PermissionSettingRow(
                    title = "Location Permission",
                    subtitle = "Lets PC JARVIS check your phone's GPS location",
                    enabled = locationGranted,
                    onAction = {
                        if (locationGranted) {
                            openAppSettings(context)
                        } else {
                            multiPermLauncher.launch(
                                arrayOf(
                                    Manifest.permission.ACCESS_FINE_LOCATION,
                                    Manifest.permission.ACCESS_COARSE_LOCATION
                                )
                            )
                        }
                    }
                )

                PermissionSettingRow(
                    title = "Contacts Permission",
                    subtitle = "Lets PC JARVIS look up contact names and numbers",
                    enabled = contactsGranted,
                    onAction = {
                        if (contactsGranted) {
                            openAppSettings(context)
                        } else {
                            singlePermLauncher.launch(Manifest.permission.READ_CONTACTS)
                        }
                    }
                )

                PermissionSettingRow(
                    title = "Phone Call Permission",
                    subtitle = "Lets PC JARVIS place calls after you confirm by voice or text",
                    enabled = callGranted,
                    onAction = {
                        if (callGranted) {
                            openAppSettings(context)
                        } else {
                            singlePermLauncher.launch(Manifest.permission.CALL_PHONE)
                        }
                    }
                )

                PermissionSettingRow(
                    title = "Incoming Caller ID, Pick Up & Hang Up",
                    subtitle = "Lets PC JARVIS announce callers, pick up, decline, or end calls",
                    enabled = callControlGranted,
                    onAction = {
                        if (callControlGranted) {
                            openAppSettings(context)
                        } else {
                            multiPermLauncher.launch(
                                arrayOf(
                                    Manifest.permission.READ_PHONE_STATE,
                                    Manifest.permission.READ_CALL_LOG,
                                    Manifest.permission.ANSWER_PHONE_CALLS
                                )
                            )
                        }
                    }
                )

                PermissionSettingRow(
                    title = "Unrestricted Battery (Recommended)",
                    subtitle = "Stops Vivo from pausing JARVIS during calls or with screen off",
                    enabled = batteryUnrestricted,
                    onAction = {
                        try {
                            context.startActivity(Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS))
                        } catch (_: Exception) {
                            openAppSettings(context)
                        }
                    }
                )

                PermissionSettingRow(
                    title = "Background Pop-ups / Overlay",
                    subtitle = "Allows calls, links, and alarms to open while app is in background",
                    enabled = overlayAllowed,
                    onAction = {
                        try {
                            val intent = Intent(
                                Settings.ACTION_MANAGE_OVERLAY_PERMISSION,
                                Uri.parse("package:${context.packageName}")
                            )
                            context.startActivity(intent)
                        } catch (_: Exception) {
                            openAppSettings(context)
                        }
                    }
                )

                SectionHudTitle("MOBILE CONTROL PERMISSIONS")
                PermissionSettingRow(
                    title = "Accessibility Service (Full Remote Control)",
                    subtitle = "Enables UI tree inspection, tap, swipe, typing, global actions & screenshots",
                    enabled = screenCaptureEnabled,
                    onAction = {
                        try {
                            context.startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS))
                        } catch (_: Exception) {
                            openAppSettings(context)
                        }
                    }
                )

                PermissionSettingRow(
                    title = "Modify System Settings (Brightness)",
                    subtitle = "Lets PC JARVIS adjust screen brightness (0-100%) remotely",
                    enabled = writeSettingsAllowed,
                    onAction = {
                        try {
                            val intent = Intent(
                                Settings.ACTION_MANAGE_WRITE_SETTINGS,
                                Uri.parse("package:${context.packageName}")
                            )
                            context.startActivity(intent)
                        } catch (_: Exception) {
                            openAppSettings(context)
                        }
                    }
                )

                PermissionSettingRow(
                    title = "Photos Access (Voice Photo Pull)",
                    subtitle = "Lets PC JARVIS grab your latest photo or screenshot by voice",
                    enabled = photosGranted,
                    onAction = {
                        val perm = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) {
                            Manifest.permission.READ_MEDIA_IMAGES
                        } else {
                            Manifest.permission.READ_EXTERNAL_STORAGE
                        }
                        if (photosGranted) {
                            openAppSettings(context)
                        } else {
                            singlePermLauncher.launch(perm)
                        }
                    }
                )

                SectionHudTitle("JARVIS SERVER CONNECTION")

                HudChamferCard(
                    modifier = Modifier.fillMaxWidth(),
                    cutSize = 10.dp,
                    borderColor = StarkCyan.copy(alpha = 0.45f),
                    accentColor = StarkGoldBright,
                    contentPadding = 14.dp
                ) {
                    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        OutlinedTextField(
                            value = serverUrlInput,
                            onValueChange = { serverUrlInput = it },
                            label = { Text("Server Base URL") },
                            supportingText = { Text("Example: https://100.105.106.25:8000 (PC Tailscale IP)") },
                            singleLine = true,
                            shape = rememberChamferedShape(8.dp),
                            colors = OutlinedTextFieldDefaults.colors(
                                focusedBorderColor = StarkCyan,
                                unfocusedBorderColor = StarkCyanDim.copy(alpha = 0.5f),
                                focusedLabelColor = StarkCyan,
                                cursorColor = StarkCyan,
                                focusedTextColor = StarkText,
                                unfocusedTextColor = StarkText
                            ),
                            modifier = Modifier.fillMaxWidth()
                        )

                        val derivedWsUrl = remember(serverUrlInput) {
                            val clean = serverUrlInput.trim().trimEnd('/')
                            if (clean.startsWith("https://")) "wss://" + clean.substring(8) + "/ws"
                            else if (clean.startsWith("http://")) "ws://" + clean.substring(7) + "/ws"
                            else "wss://$clean/ws"
                        }

                        Column(modifier = Modifier.padding(top = 4.dp)) {
                            Text(
                                text = "Derived WebSocket Endpoint:",
                                style = MaterialTheme.typography.labelMedium,
                                color = StarkTextDim
                            )
                            Text(
                                text = derivedWsUrl,
                                fontFamily = FontFamily.Monospace,
                                style = MaterialTheme.typography.bodySmall,
                                color = StarkCyan
                            )
                        }
                    }
                }

                SectionHudTitle("LOCAL DEVELOPMENT TLS")

                HudChamferCard(
                    modifier = Modifier.fillMaxWidth(),
                    cutSize = 10.dp,
                    borderColor = StarkCyan.copy(alpha = 0.4f),
                    accentColor = StarkCyan,
                    contentPadding = 14.dp
                ) {
                    Column(verticalArrangement = Arrangement.spacedBy(10.dp)) {
                        Text(
                            text = "Windows JARVIS uses a private self-signed certificate. Your PC's pinned certificate is trusted automatically in all builds; this debug switch also trusts newly regenerated local certificates.",
                            style = MaterialTheme.typography.bodySmall,
                            color = StarkTextDim
                        )

                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            verticalAlignment = Alignment.CenterVertically,
                            horizontalArrangement = Arrangement.SpaceBetween
                        ) {
                            Column(modifier = Modifier.weight(1f)) {
                                Text(
                                    "Trust Local Self-Signed Certs",
                                    style = MaterialTheme.typography.bodyLarge,
                                    color = StarkText
                                )
                                Text(
                                    "Debug only; strictly isolated in OkHttp builder",
                                    style = MaterialTheme.typography.labelSmall,
                                    color = StarkTextDim
                                )
                            }
                            Switch(
                                checked = allowDevCerts,
                                onCheckedChange = { allowDevCerts = it }
                            )
                        }
                    }
                }

                SectionHudTitle("UPDATES")

                var updateInfo by remember { mutableStateOf<UpdateInfo?>(null) }
                var checkingUpdate by remember { mutableStateOf(false) }
                var downloadingUpdate by remember { mutableStateOf(false) }
                var downloadProgress by remember { mutableFloatStateOf(0f) }
                var updateError by remember { mutableStateOf<String?>(null) }
                val updateScope = rememberCoroutineScope()

                HudChamferCard(
                    modifier = Modifier.fillMaxWidth(),
                    cutSize = 10.dp,
                    borderColor = if (updateInfo?.updateAvailable == true) StarkGoldBright else StarkCyan.copy(alpha = 0.45f),
                    accentColor = if (updateInfo?.updateAvailable == true) StarkGoldBright else StarkCyan,
                    contentPadding = 14.dp
                ) {
                    Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                        Row(
                            modifier = Modifier.fillMaxWidth(),
                            horizontalArrangement = Arrangement.SpaceBetween,
                            verticalAlignment = Alignment.CenterVertically
                        ) {
                            Text(
                                text = "Current: v${BuildConfig.VERSION_NAME}",
                                fontFamily = FontFamily.Monospace,
                                style = MaterialTheme.typography.bodySmall,
                                color = StarkText
                            )
                            if (updateInfo?.updateAvailable == true) {
                                Text(
                                    text = "UPDATE AVAILABLE",
                                    fontFamily = FontFamily.Monospace,
                                    fontWeight = FontWeight.Bold,
                                    style = MaterialTheme.typography.labelSmall,
                                    color = StarkGoldBright
                                )
                            }
                        }

                        updateInfo?.let { info ->
                            Text(
                                text = if (info.updateAvailable) "Latest: v${info.latestVersion}" else info.message,
                                style = MaterialTheme.typography.bodySmall,
                                color = if (info.updateAvailable) StarkEmerald else StarkTextDim
                            )
                            if (info.updateAvailable && info.releaseNotes.isNotBlank()) {
                                Text(
                                    text = info.releaseNotes.take(400),
                                    style = MaterialTheme.typography.bodySmall,
                                    color = StarkTextDim
                                )
                            }
                        }

                        if (downloadingUpdate) {
                            LinearProgressIndicator(
                                progress = { downloadProgress },
                                color = StarkCyan,
                                trackColor = StarkSurfaceVariant,
                                modifier = Modifier.fillMaxWidth()
                            )
                        }

                        updateError?.let { err ->
                            Text(text = err, color = StarkRed, style = MaterialTheme.typography.bodySmall)
                        }

                        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            OutlinedButton(
                                onClick = {
                                    checkingUpdate = true
                                    updateError = null
                                    updateScope.launch {
                                        updateInfo = AppUpdater.checkForUpdates(BuildConfig.VERSION_NAME)
                                        checkingUpdate = false
                                    }
                                },
                                enabled = !checkingUpdate && !downloadingUpdate,
                                modifier = Modifier.weight(1f)
                            ) {
                                Text(if (checkingUpdate) "Checking..." else "Check for Updates", maxLines = 1)
                            }
                            if (updateInfo?.updateAvailable == true && !updateInfo?.apkDownloadUrl.isNullOrBlank()) {
                                Button(
                                    onClick = {
                                        val url = updateInfo?.apkDownloadUrl ?: return@Button
                                        downloadingUpdate = true
                                        downloadProgress = 0f
                                        updateError = null
                                        updateScope.launch {
                                            val res = AppUpdater.downloadAndInstallApk(context, url) { p ->
                                                downloadProgress = p
                                            }
                                            downloadingUpdate = false
                                            res.onFailure { e ->
                                                updateError = e.localizedMessage ?: "Download failed."
                                            }
                                        }
                                    },
                                    enabled = !downloadingUpdate,
                                    colors = ButtonDefaults.buttonColors(containerColor = StarkCyan, contentColor = StarkDarkBg),
                                    modifier = Modifier.weight(1f)
                                ) {
                                    Text(if (downloadingUpdate) "${(downloadProgress * 100).toInt()}%" else "Download & Install", maxLines = 1)
                                }
                            }
                        }
                    }
                }

                SectionHudTitle("DEVICE IDENTITY")

                HudChamferCard(
                    modifier = Modifier.fillMaxWidth(),
                    cutSize = 10.dp,
                    borderColor = StarkGold.copy(alpha = 0.45f),
                    accentColor = StarkGoldBright,
                    contentPadding = 14.dp
                ) {
                    Text(
                        text = "Hardware Device ID: ${secureStorage.deviceId}",
                        fontFamily = FontFamily.Monospace,
                        style = MaterialTheme.typography.bodySmall,
                        color = StarkText
                    )
                }

                if (showSavedSnackbar) {
                    Snackbar(
                        modifier = Modifier.padding(top = 8.dp),
                        containerColor = StarkSurfaceVariant,
                        contentColor = StarkText,
                        action = {
                            TextButton(onClick = { showSavedSnackbar = false }) {
                                Text("OK", color = StarkCyan)
                            }
                        }
                    ) {
                        Text("Configuration saved securely.")
                    }
                }

                Spacer(modifier = Modifier.height(80.dp))
            }
        }
    }
}

@Composable
private fun SectionHudTitle(title: String) {
    Text(
        text = "// $title",
        style = MaterialTheme.typography.labelMedium.copy(
            fontFamily = FontFamily.Monospace,
            fontWeight = FontWeight.Bold,
            letterSpacing = 1.4.sp
        ),
        color = StarkGoldBright,
        modifier = Modifier.padding(top = 4.dp)
    )
}

@Composable
private fun PermissionSettingRow(
    title: String,
    subtitle: String,
    enabled: Boolean,
    onAction: () -> Unit
) {
    HudChamferCard(
        modifier = Modifier.fillMaxWidth(),
        cutSize = 8.dp,
        borderColor = if (enabled) StarkEmerald.copy(alpha = 0.45f) else StarkCyan.copy(alpha = 0.35f),
        accentColor = if (enabled) StarkEmerald else StarkAmber,
        contentPadding = 12.dp
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.SpaceBetween
        ) {
            Column(modifier = Modifier.weight(1f).padding(end = 12.dp)) {
                Text(title, style = MaterialTheme.typography.bodyLarge, color = StarkText)
                Text(
                    text = subtitle,
                    style = MaterialTheme.typography.labelSmall,
                    color = StarkTextDim
                )
                Spacer(modifier = Modifier.height(2.dp))
                Text(
                    text = if (enabled) "Allowed" else "Not allowed",
                    style = MaterialTheme.typography.labelSmall.copy(fontWeight = FontWeight.Bold),
                    color = if (enabled) StarkEmerald else StarkRed
                )
            }
            OutlinedButton(
                onClick = onAction,
                shape = rememberChamferedShape(6.dp),
                border = BorderStroke(
                    1.dp,
                    if (enabled) StarkCyanDim.copy(alpha = 0.6f) else StarkGoldBright.copy(alpha = 0.85f)
                )
            ) {
                Text(
                    text = if (enabled) "Manage" else "Allow",
                    color = if (enabled) StarkCyan else StarkGoldBright,
                    style = MaterialTheme.typography.labelSmall.copy(fontWeight = FontWeight.Bold)
                )
            }
        }
    }
}

private fun openAppSettings(context: Context) {
    val intent = Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS).apply {
        data = Uri.fromParts("package", context.packageName, null)
    }
    context.startActivity(intent)
}
