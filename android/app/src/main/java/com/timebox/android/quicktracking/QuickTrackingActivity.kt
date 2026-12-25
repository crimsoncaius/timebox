package com.timebox.android.quicktracking

import com.timebox.android.ui.components.ContextualHelp
import android.Manifest
import android.app.KeyguardManager
import android.app.StatusBarManager
import android.app.role.RoleManager
import android.content.ComponentName
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.drawable.Icon as AndroidIcon
import android.os.Build
import android.os.Bundle
import android.os.SystemClock
import android.provider.Settings
import android.view.WindowManager
import androidx.activity.addCallback
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.gestures.detectTapGestures
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.activity.SystemBarStyle
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.platform.LocalAccessibilityManager
import androidx.compose.ui.semantics.dismiss
import androidx.compose.ui.semantics.paneTitle
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.core.content.ContextCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import com.timebox.android.AccountPlanner
import com.timebox.android.BuildConfig
import com.timebox.android.SystemSetting
import com.timebox.android.openSystemSetting
import com.timebox.android.tryLaunchExternal
import com.timebox.android.auth.AccountAuthState
import com.timebox.android.data.AppPreferences
import com.timebox.android.R
import com.timebox.android.TimeboxApplication
import com.timebox.android.data.AppSettings
import com.timebox.android.ui.components.TransientFeedback
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.delay
import kotlinx.coroutines.flow.combine
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.launch

class QuickTrackingActivity : ComponentActivity() {
    private val app get() = application as TimeboxApplication
    private var planner: AccountPlanner? = null
    private lateinit var tracking: QuickTrackingController
    private lateinit var speech: QuickTrackingSpeech
    private var setup by mutableStateOf(false)
    private var assistantAssigned by mutableStateOf(false)
    private var typing by mutableStateOf(false)
    private var deviceLocked by mutableStateOf(false)
    private var started = false
    private var signedOutShown = false
    private var source = "assistant"
    private val permission = registerForActivityResult(ActivityResultContracts.RequestPermission()) { granted ->
        if (typing || !::tracking.isInitialized || isFinishing || planner?.lease?.active == false) return@registerForActivityResult
        if (!granted) microphoneUnavailable("Microphone permission is off.")
        else if (lifecycle.currentState.isAtLeast(Lifecycle.State.STARTED)) requestListen()
    }
    private val assistantRole = registerForActivityResult(ActivityResultContracts.StartActivityForResult()) { updateRole() }

    override fun onCreate(savedInstanceState: Bundle?) {
        if (intent.getBooleanExtra("setup", false)) setTheme(R.style.Theme_Timebox)
        super.onCreate(savedInstanceState)
        if (!intent.getBooleanExtra("setup", false)) PhoneQuickOwner.warm(applicationContext)
        onBackPressedDispatcher.addCallback(this) { if (!setup && ::speech.isInitialized) speech.finish(); finish() }
        if (BuildConfig.MULTI_USER) {
            if (Build.VERSION.SDK_INT >= 27) setShowWhenLocked(false)
        } else if (Build.VERSION.SDK_INT < 27) {
            @Suppress("DEPRECATION")
            window.addFlags(WindowManager.LayoutParams.FLAG_SHOW_WHEN_LOCKED or WindowManager.LayoutParams.FLAG_TURN_SCREEN_ON)
        }
        enableEdgeToEdge(statusBarStyle = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT),
            navigationBarStyle = SystemBarStyle.dark(android.graphics.Color.TRANSPARENT))
        if (Build.VERSION.SDK_INT >= 29) window.isNavigationBarContrastEnforced = false
        source = intent.getStringExtra("source")?.takeIf { it in listOf("tile", "app") } ?: "assistant"
        setup = intent.getBooleanExtra("setup", false)
        typing = savedInstanceState?.getBoolean("typing") ?: false
        if (!BuildConfig.MULTI_USER) {
            bind(null, savedInstanceState != null)
            return
        }
        app.accountAuth.restore()
        lifecycleScope.launch {
            combine(app.accountAuth.state, app.accountPlanner) { state, graph -> state to graph }.collect { (state, graph) ->
                if (isFinishing) return@collect
                if (planner != null) {
                    if (state !is AccountAuthState.Active || state.lease !== planner?.lease) finish()
                } else if (state is AccountAuthState.Active) {
                    if (graph != null && graph.lease === state.lease && graph.lease.active) {
                        signedOutShown = false
                        bind(graph, savedInstanceState != null)
                    }
                } else if (state !is AccountAuthState.Checking) {
                    if (!signedOutShown) showSignedOutFeedback()
                }
            }
        }
    }

    private fun showSignedOutFeedback() {
        signedOutShown = true
        val deviceSettings = AppPreferences(app).settings
        setContent {
            val settings by deviceSettings.collectAsState(AppSettings("", "", null))
            val lifecycleState by lifecycle.currentStateFlow.collectAsState()
            TimeboxTheme(darkTheme = settings.darkTheme ?: isSystemInDarkTheme()) {
                QuickTrackingSignedOutFeedback(
                    resumed = lifecycleState == Lifecycle.State.RESUMED,
                    onOpenTimebox = { unlockDevice { openTimebox() } },
                    onDismiss = { finish() },
                )
            }
        }
    }

    private fun openTimebox() {
        if (isFinishing) return
        startActivity(
            Intent(this, com.timebox.android.MainActivity::class.java).addFlags(
                Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP
            )
        )
        finish()
    }

    private fun bind(graph: AccountPlanner?, restored: Boolean) {
        planner = graph
        tracking = graph?.quickTracking ?: app.quickTracking
        speech = graph?.quickSpeech ?: app.quickSpeech
        val deviceSettings = graph?.repository?.settings ?: AppPreferences(app).settings
        if (!restored && tracking.state.value.saved && !setup) tracking.edit("")
        // Rotation or process recreation never submits or reopens the microphone by itself.
        started = restored
        if (started && !typing && !setup && !speech.listening && !tracking.state.value.busy && !tracking.state.value.saved)
            speech.status = "Listening stopped. Tap Retry when ready."
        setContent {
            val settings by deviceSettings.collectAsState(AppSettings("", "", null))
            val capture by tracking.state.collectAsState()
            var pickingType by remember(capture.typeOffer?.requestId) { mutableStateOf(false) }
            var inspectingSteps by remember(capture.saved) { mutableStateOf(false) }
            val preview by tracking.preview.collectAsState()
            val lifecycleState by lifecycle.currentStateFlow.collectAsState()
            LaunchedEffect(capture.assistantRequest, lifecycleState, setup) {
                val request = capture.assistantRequest ?: return@LaunchedEffect
                if (!setup && lifecycleState == Lifecycle.State.RESUMED && !getSystemService(KeyguardManager::class.java).isDeviceLocked) {
                    openAssistant(request)
                }
            }
            TimeboxTheme(darkTheme = settings.darkTheme ?: isSystemInDarkTheme()) {
                if (!setup) {
                    val confirmation = preview?.takeUnless { it.retry }
                    QuickTrackingOverlay(capture, speech.listening, speech.status, speech.settings != null,
                        voiceNotice = speech.notice, level = speech.level, finishing = speech.finishing,
                        onClose = { speech.cancel(); finish() },
                        onRetry = {
                            if (speech.status == null && capture.text.isNotBlank()) {
                                (graph?.reviewRequested ?: app.reviewRequested).value = true
                                startActivity(Intent(this, com.timebox.android.MainActivity::class.java))
                                finish()
                            }
                            else if (tracking.replaceCurrent()) requestListen()
                        },
                        onSettings = {
                            speech.settings?.let { setting ->
                                if (!openSystemSetting(setting)) speech.status = setting.unavailable
                            }
                        },
                        onSpeakAgain = { if (tracking.replaceCurrent()) requestListen() },
                        typing = typing,
                        onType = ::typeActivity,
                        onSpeak = {
                            typing = false
                            if (tracking.replaceCurrent()) requestListen()
                        },
                        onSubmitText = { tracking.submit(it, source) },
                        onUndo = tracking::undo,
                        onChangeType = { unlockDevice { deviceLocked = false; pickingType = true } },
                        onAssistant = { capture.assistantRequest?.let(::unlockAssistant) },
                        onStop = tracking::stop,
                        onExpand = { inspectingSteps = it },
                        onReview = if (confirmation != null && deviceLocked) ({ unlockDevice { deviceLocked = false } }) else null)
                    if (pickingType && !deviceLocked) capture.typeOffer?.let { offer ->
                        QuickTypePicker(offer, capture.busy, capture.typeError, { pickingType = false }) { choice ->
                            if (!getSystemService(KeyguardManager::class.java).isDeviceLocked) tracking.changeType(offer, choice)
                        }
                    }
                    if (confirmation != null && !deviceLocked && lifecycleState == Lifecycle.State.RESUMED) {
                        QuickConfirmationDialog(confirmation, capture.busy,
                            onConfirm = {
                                if (!getSystemService(KeyguardManager::class.java).isDeviceLocked) tracking.confirmRetry()
                                else deviceLocked = true
                            },
                            onCancel = tracking::cancelConfirmation,
                            onReviewLater = if (settings.ambientReviewLater) ({
                                tracking.cancelPreview()
                                tracking.edit("")
                                finish()
                            }) else null)
                    }
                } else Surface(color = TimeboxTheme.colors.bg, modifier = Modifier.fillMaxSize()) {
                    Column(Modifier.safeDrawingPadding().imePadding().fillMaxSize().verticalScroll(rememberScrollState()).padding(24.dp), verticalArrangement = Arrangement.spacedBy(20.dp)) {
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                            Text(if (setup) "Quick tracking" else "Track activity", style = TimeboxTheme.type.screenTitle, modifier = Modifier.weight(1f))
                            TextButton(onClick = { finish() }) { Text("Close") }
                        }
                        if (setup) {
                            Text("Speak an activity to record it automatically. Say “Ask Timebox” followed by a question or another request to open the Assistant.")
                            Text(if (assistantAssigned) "Timebox is your default digital assistant." else "Timebox is not your default digital assistant.")
                            Button(onClick = ::chooseAssistant) { Text(if (assistantAssigned) "Assistant settings" else "Choose default assistant") }
                            Button(onClick = ::addTile) { Text("Add Quick Settings tile") }
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Text("Assistant setup", modifier = Modifier.weight(1f))
                                ContextualHelp("Assistant setup", "Choose Timebox as your default digital assistant to use the system assistant gesture.\n\nOn Samsung: Settings → Apps → Choose default apps → Digital assistant app → Timebox. Then Advanced features → Side button → Long press → Digital assistant. Availability and menu names depend on your model and One UI version.\n\nOn gesture navigation, enable the device’s assistant gesture. A button assigned to Bixby or the power menu will not open Timebox.")
                            }
                            speech.status?.let { Text(it) }
                            TextButton(onClick = {
                                finish()
                                startActivity(Intent(this@QuickTrackingActivity, QuickTrackingActivity::class.java).putExtra("source", "app"))
                            }) { Text("Try voice tracking") }
                        }
                    }
                }
            }
            LaunchedEffect(capture.saved, capture.undoId, capture.busy, setup, inspectingSteps, pickingType) {
                if (capture.saved && !capture.busy && !setup && !inspectingSteps && !pickingType) {
                    delay(if (speech.notice == null && capture.undoId == null && capture.steps.isEmpty()) 900 else tracking.undoTimeoutMillis)
                    finish()
                }
            }
        }
        if (lifecycle.currentState == Lifecycle.State.RESUMED) startCapture()
    }

    override fun onResume() {
        super.onResume()
        deviceLocked = getSystemService(KeyguardManager::class.java).isDeviceLocked
        updateRole()
        if (::tracking.isInitialized) startCapture()
    }

    private fun startCapture() {
        if (!started && !isFinishing && planner?.lease?.active != false) {
            started = true
            val capture = tracking.state.value
            if (!setup && !typing && !speech.listening && !capture.busy && capture.message == null) {
                requestListen()
            }
        }
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        setIntent(intent)
        if (!::tracking.isInitialized || !tracking.state.value.busy) {
            source = intent.getStringExtra("source")?.takeIf { it in listOf("tile", "app") } ?: "assistant"
            setup = intent.getBooleanExtra("setup", false)
            typing = false
            if (::tracking.isInitialized && tracking.state.value.saved) tracking.edit("")
            // Dispatch may bring a stopped task forward; start only after it resumes.
            started = false
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        outState.putBoolean("typing", typing)
        super.onSaveInstanceState(outState)
    }

    override fun onUserLeaveHint() { if (!setup && ::speech.isInitialized) speech.finish(); super.onUserLeaveHint() }
    override fun onStop() {
        if (!setup && ::speech.isInitialized) {
            if (isChangingConfigurations) speech.cancel() else speech.finish()
        }
        super.onStop()
    }

    private fun typeActivity() {
        speech.cancel()
        speech.status = null
        speech.notice = null
        speech.settings = null
        tracking.edit("")
        typing = true
    }

    private fun requestListen() {
        if (tracking.state.value.busy || planner?.lease?.active == false) return
        if (BuildConfig.MULTI_USER && getSystemService(KeyguardManager::class.java).isDeviceLocked) {
            speech.status = "Unlock your phone to track activity."
            return
        }
        if (ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) speech.listen(source)
        else if (getSystemService(KeyguardManager::class.java).isDeviceLocked) {
            microphoneUnavailable("Unlock your phone to enable microphone access.")
        } else if (!tryLaunchExternal { permission.launch(Manifest.permission.RECORD_AUDIO) }) {
            microphoneUnavailable("Allow microphone access in Timebox app settings.")
        }
    }

    private fun microphoneUnavailable(message: String) {
        speech.status = message
        speech.settings = SystemSetting.AppDetails
        tracking.captureFailed(message, source)
    }

    private fun unlockAssistant(request: VoiceAssistantRequest) {
        unlockDevice { openAssistant(request) }
    }

    private fun unlockDevice(onUnlocked: () -> Unit) {
        val keyguard = getSystemService(KeyguardManager::class.java)
        if (!keyguard.isDeviceLocked) onUnlocked()
        else keyguard.requestDismissKeyguard(this, object : KeyguardManager.KeyguardDismissCallback() {
            override fun onDismissSucceeded() { onUnlocked() }
        })
    }

    private fun openAssistant(request: VoiceAssistantRequest) {
        if (isFinishing || planner?.lease?.active == false || tracking.state.value.assistantRequest !== request ||
            tracking.endpoint.value != request.endpoint ||
            getSystemService(KeyguardManager::class.java).isDeviceLocked) return
        tracking.edit("")
        (planner?.assistantVoiceRequests ?: app.assistantVoiceRequests).update { it + request }
        startActivity(Intent(this, com.timebox.android.MainActivity::class.java).addFlags(
            Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP))
        finish()
    }

    private fun updateRole() {
        assistantAssigned = if (Build.VERSION.SDK_INT >= 29) getSystemService(RoleManager::class.java).isRoleHeld(RoleManager.ROLE_ASSISTANT)
        else Settings.Secure.getString(contentResolver, "assistant")?.startsWith("$packageName/") == true
    }
    private fun chooseAssistant() {
        // ASSISTANT is available but not requestable on Android 36; Settings owns selection.
        if (!openSystemSetting(SystemSetting.Assistant) { assistantRole.launch(it) }) {
            speech.status = SystemSetting.Assistant.unavailable
        }
    }
    private fun addTile() {
        if (Build.VERSION.SDK_INT >= 33) getSystemService(StatusBarManager::class.java).requestAddTileService(
            ComponentName(this, QuickTrackingTile::class.java), "Track activity", AndroidIcon.createWithResource(this, R.drawable.ic_quick_tracking), mainExecutor
        ) { result -> speech.status = if (result == StatusBarManager.TILE_ADD_REQUEST_RESULT_TILE_ADDED || result == StatusBarManager.TILE_ADD_REQUEST_RESULT_TILE_ALREADY_ADDED) "Tile is available in Quick Settings." else "Tile was not added. You can add Track activity from Quick Settings → Edit." }
        else speech.status = "Open Quick Settings → Edit, then drag Track activity into your tiles."
    }
}

@Composable
internal fun QuickTrackingSignedOutFeedback(
    resumed: Boolean,
    onOpenTimebox: () -> Unit,
    onDismiss: () -> Unit,
    timeoutMillis: Long = 6_000L,
    uptimeMillis: () -> Long = SystemClock::uptimeMillis,
) {
    val accessibilityManager = LocalAccessibilityManager.current
    val recommendedTimeout = accessibilityManager?.calculateRecommendedTimeoutMillis(
        originalTimeoutMillis = timeoutMillis,
        containsIcons = false,
        containsText = true,
        containsControls = true,
    ) ?: timeoutMillis
    var remainingMillis by remember(recommendedTimeout) { mutableLongStateOf(recommendedTimeout) }
    val currentDismiss by rememberUpdatedState(onDismiss)

    LaunchedEffect(resumed, recommendedTimeout) {
        if (!resumed) return@LaunchedEffect
        val startedAt = uptimeMillis()
        val wait = remainingMillis
        try {
            if (wait > 0L) delay(wait)
            remainingMillis = 0L
            currentDismiss()
        } finally {
            val elapsed = (uptimeMillis() - startedAt).coerceAtLeast(0L)
            remainingMillis = (wait - elapsed).coerceAtLeast(0L)
        }
    }

    Box(Modifier.fillMaxSize()) {
        Box(
            Modifier
                .matchParentSize()
                .pointerInput(Unit) { detectTapGestures { currentDismiss() } },
        )
        Box(
            Modifier
                .align(Alignment.BottomCenter)
                .navigationBarsPadding()
                .padding(horizontal = 16.dp, vertical = 16.dp)
                .pointerInput(Unit) { detectTapGestures {} },
        ) {
            TransientFeedback(
                message = "Sign in to track activity.",
                modifier = Modifier.semantics {
                    paneTitle = "Feedback"
                    dismiss { currentDismiss(); true }
                },
                actionLabel = "Open Timebox",
                onAction = onOpenTimebox,
                onDismiss = currentDismiss,
            )
        }
    }
}
