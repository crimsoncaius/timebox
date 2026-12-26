package com.timebox.android

import android.Manifest
import android.content.Intent
import android.net.Uri
import android.os.Build
import android.os.Bundle
import androidx.compose.material3.SnackbarHostState
import androidx.activity.result.contract.ActivityResultContracts
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.compose.foundation.isSystemInDarkTheme
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.SideEffect
import androidx.compose.runtime.key
import androidx.compose.runtime.saveable.LocalSaveableStateRegistry
import androidx.compose.runtime.setValue
import androidx.compose.ui.platform.LocalContext
import androidx.core.app.NotificationManagerCompat
import androidx.core.content.ContextCompat
import androidx.core.view.WindowCompat
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.lifecycleScope
import androidx.lifecycle.repeatOnLifecycle
import androidx.lifecycle.viewmodel.compose.LocalViewModelStoreOwner
import com.timebox.android.auth.AccountAuthState
import com.timebox.android.data.AppPreferences
import com.timebox.android.data.AppSettings
import com.timebox.android.reminders.canScheduleExactAlarms
import com.timebox.android.reminders.deliverDueReminders
import com.timebox.android.ui.TimeboxApp
import com.timebox.android.ui.AccountSignInScreen
import com.timebox.android.ui.LocalAccountPlanner
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch
import java.util.concurrent.ConcurrentHashMap

class MainActivity : ComponentActivity() {

    private var notificationsAllowed by mutableStateOf(false)
    private var exactAlarmsAllowed by mutableStateOf(true)
    private val shownReminderIds: MutableSet<String> = ConcurrentHashMap.newKeySet()
    private val notificationPermission = registerForActivityResult(
        ActivityResultContracts.RequestPermission(),
    ) { notificationsAllowed = canDisplayNotifications() }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        if (BuildConfig.MULTI_USER) {
            if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.TIRAMISU) setRecentsScreenshotEnabled(false)
            showAccountPlanner()
            return
        }
        com.timebox.android.ui.day.configureRecordingStudy(intent)
        notificationsAllowed = canDisplayNotifications()
        exactAlarmsAllowed = canScheduleExactAlarms(this)

        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                while (true) {
                    kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.IO) { (application as TimeboxApplication).checkIns.tick() }
                    delay(30_000)
                }
            }
        }
        lifecycleScope.launch {
            repeatOnLifecycle(Lifecycle.State.STARTED) {
                val app = application as TimeboxApplication
                while (true) {
                    deliverDueReminders(
                        repository = app.repository,
                        notifier = app.reminderNotifier,
                        shownInProcess = shownReminderIds,
                        suppressions = app.reminderSuppressions,
                    )
                    delay(60_000)
                }
            }
        }

        setContent {
            val context = LocalContext.current
            val application = context.applicationContext as TimeboxApplication
            val repository = application.repository
            val scope = rememberCoroutineScope()

            val snackbar = remember { SnackbarHostState() }
            fun open(setting: SystemSetting) {
                if (!openSystemSetting(setting)) scope.launch { snackbar.showSnackbar(setting.unavailable) }
            }

            val systemDark = isSystemInDarkTheme()
            val stored by repository.settings.collectAsState(
                initial = AppSettings(baseUrl = "", apiKey = "", darkTheme = null)
            )
            val isDark = stored.darkTheme ?: systemDark

            SideEffect {
                WindowCompat.getInsetsController(window, window.decorView).apply {
                    isAppearanceLightStatusBars = useDarkSystemBarIcons(isDark)
                    isAppearanceLightNavigationBars = useDarkSystemBarIcons(isDark)
                }
            }

            TimeboxTheme(darkTheme = isDark) {
                TimeboxApp(
                    isDark = isDark,
                    onToggleDark = { scope.launch { repository.setDarkTheme(!isDark) } },
                    notificationsAllowed = notificationsAllowed,
                    snackbarHostState = snackbar,
                    onRequestNotificationPermission = {
                        if (Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
                            !tryLaunchExternal { notificationPermission.launch(Manifest.permission.POST_NOTIFICATIONS) }
                        ) open(SystemSetting.Notifications)
                    },
                    onOpenNotificationSettings = { open(SystemSetting.Notifications) },
                    exactAlarmsAllowed = exactAlarmsAllowed,
                    onRequestExactAlarms = {
                        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.S) open(SystemSetting.ExactAlarms)
                    },
                    repository = repository,
                    taskCompletion = application.taskCompletion,
                    readinessCoordinator = application.readinessCoordinator,
                )
            }
        }
        openCheckIn(intent)
    }

    override fun onNewIntent(intent: Intent) {
        super.onNewIntent(intent)
        if (BuildConfig.MULTI_USER) {
            receiveAccountCallback(intent)
            return
        }
        setIntent(intent)
        com.timebox.android.ui.day.configureRecordingStudy(intent)
        openCheckIn(intent)
    }

    private fun openCheckIn(intent: Intent?) {
        intent?.getStringExtra(com.timebox.android.checkin.CheckInNotifier.QUESTION)?.let { id ->
            lifecycleScope.launch { (application as TimeboxApplication).checkIns.open(id) }
            intent.removeExtra(com.timebox.android.checkin.CheckInNotifier.QUESTION)
        }
    }

    override fun onResume() {
        super.onResume()
        notificationsAllowed = canDisplayNotifications()
        if (BuildConfig.MULTI_USER) return
        exactAlarmsAllowed = canScheduleExactAlarms(this)
        (application as TimeboxApplication).plannedBlockReminders.launch { reconcile() }
    }

    private fun showAccountPlanner() {
        val app = application as TimeboxApplication
        val auth = app.accountAuth
        val devicePreferences = AppPreferences(app)
        auth.restore()
        receiveAccountCallback(intent)
        setIntent(Intent(Intent.ACTION_MAIN))
        setContent {
            val state by auth.state.collectAsState()
            val planner by app.accountPlanner.collectAsState()
            val settings by devicePreferences.settings.collectAsState(initial = null)
            val dark = settings?.darkTheme ?: isSystemInDarkTheme()
            val scope = rememberCoroutineScope()
            SideEffect {
                WindowCompat.getInsetsController(window, window.decorView).apply {
                    isAppearanceLightStatusBars = useDarkSystemBarIcons(dark)
                    isAppearanceLightNavigationBars = useDarkSystemBarIcons(dark)
                }
            }
            TimeboxTheme(darkTheme = dark) {
                val graph = planner?.takeIf { it.lease === (state as? AccountAuthState.Active)?.lease }
                if (graph != null) key(graph) {
                    val registry = remember(graph) { graph.restoreUi() }
                    CompositionLocalProvider(
                        LocalAccountPlanner provides graph,
                        LocalViewModelStoreOwner provides graph,
                        LocalSaveableStateRegistry provides registry,
                    ) {
                        TimeboxApp(
                            isDark = dark,
                            onToggleDark = { scope.launch { devicePreferences.setDarkTheme(!dark) } },
                            notificationsAllowed = notificationsAllowed,
                            onRequestNotificationPermission = {},
                            onOpenNotificationSettings = { openSystemSetting(SystemSetting.Notifications) },
                            repository = graph.repository,
                            taskCompletion = graph.taskCompletion,
                            readinessCoordinator = graph.readinessCoordinator,
                            onSignOut = auth::signOut,
                        )
                        DisposableEffect(graph) {
                            onDispose {
                                if (app.accountPlanner.value === graph) graph.saveUi(registry)
                            }
                        }
                    }
                } else {
                    AccountSignInScreen(state, auth) {
                        auth.beginSignIn { url ->
                            lifecycleScope.launch {
                                val intent = Intent(Intent.ACTION_VIEW, Uri.parse(url)).addCategory(Intent.CATEGORY_BROWSABLE)
                                if (!tryLaunchExternal { startActivity(intent) }) auth.browserUnavailable()
                            }
                        }
                    }
                }
            }
        }
    }

    private fun receiveAccountCallback(intent: Intent?) {
        if (intent?.action == Intent.ACTION_VIEW && intent.data?.scheme != BuildConfig.APPLICATION_ID) {
            (application as TimeboxApplication).accountAuth.receiveCallback(intent.dataString)
        }
    }

    private fun canDisplayNotifications(): Boolean {
        val permissionGranted = Build.VERSION.SDK_INT < Build.VERSION_CODES.TIRAMISU ||
            ContextCompat.checkSelfPermission(this, Manifest.permission.POST_NOTIFICATIONS) ==
            android.content.pm.PackageManager.PERMISSION_GRANTED
        return permissionGranted && NotificationManagerCompat.from(this).areNotificationsEnabled()
    }
}

internal fun useDarkSystemBarIcons(isDarkTheme: Boolean): Boolean = !isDarkTheme
