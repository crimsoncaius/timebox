package com.timebox.android

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.ContextWrapper
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.provider.Settings
import androidx.test.platform.app.InstrumentationRegistry
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class SystemSettingsTest {
    private val app = "com.timebox.android.testvariant"

    private class TestContext(val launch: (Intent) -> Unit) : ContextWrapper(null) {
        override fun getPackageName() = "com.timebox.android.testvariant"
        override fun startActivity(intent: Intent) = launch(intent)
    }

    @Test fun installedAppCanRequestNotificationPermissionOutsideDev() {
        val target = InstrumentationRegistry.getInstrumentation().targetContext
        val permissions = target.packageManager
            .getPackageInfo(target.packageName, PackageManager.GET_PERMISSIONS).requestedPermissions.orEmpty()
        assertEquals(BuildConfig.BUILD_TYPE != "dev", Manifest.permission.POST_NOTIFICATIONS in permissions)
    }

    @Test fun notificationsMatchTheNoDataFilterAndStopAfterSuccess() {
        val launches = mutableListOf<Intent>()
        assertTrue(TestContext { launches.add(it) }.openSystemSetting(SystemSetting.Notifications))
        val intent = launches.single()
        assertEquals(Settings.ACTION_APP_NOTIFICATION_SETTINGS, intent.action)
        assertEquals(app, intent.getStringExtra(Settings.EXTRA_APP_PACKAGE))
        assertNull(intent.data)
        val filter = IntentFilter(Settings.ACTION_APP_NOTIFICATION_SETTINGS)
        assertTrue(filter.matchData(intent.type, intent.scheme, intent.data) >= 0)
    }

    @Test fun notificationFallbackOpensAppDetailsWithoutLaunchingGeneralSettings() {
        val attempts = mutableListOf<Intent>()
        val context = TestContext {
            attempts.add(it)
            if (attempts.size == 1) throw ActivityNotFoundException()
        }
        assertTrue(context.openSystemSetting(SystemSetting.Notifications))
        assertEquals(2, attempts.size)
        assertEquals(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, attempts.last().action)
        assertEquals("package:$app", attempts.last().dataString)
    }

    @Test fun usageAccessOnlyTriesTheAppPageFromAndroid10() {
        val list = Settings.ACTION_USAGE_ACCESS_SETTINGS to null
        val general = Settings.ACTION_SETTINGS to null
        fun targets(sdk: Int) = SystemSetting.UsageAccess.intents(app, sdk).map { it.action to it.dataString }
        assertEquals(listOf(list, general), targets(28))
        for (sdk in listOf(29, 36)) {
            assertEquals(listOf(Settings.ACTION_USAGE_ACCESS_SETTINGS to "package:$app", list, general), targets(sdk))
        }
    }

    @Test fun exactAlarmsUseThePackageThenTheListFromAndroid12() {
        assertTrue(SystemSetting.ExactAlarms.intents(app, 30).isEmpty())
        for (sdk in listOf(31, 36)) {
            val intents = SystemSetting.ExactAlarms.intents(app, sdk)
            assertEquals(listOf(Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM, Settings.ACTION_REQUEST_SCHEDULE_EXACT_ALARM,
                Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Settings.ACTION_SETTINGS), intents.map { it.action })
            assertEquals(listOf("package:$app", null, "package:$app", null), intents.map { it.dataString })
        }
    }

    @Test fun assistantResultLauncherHandlesBothRejectionsAndReportsExhaustion() {
        val attempts = mutableListOf<String?>()
        val context = TestContext { error("Must use the result launcher") }
        val opened = context.openSystemSetting(SystemSetting.Assistant) {
            assertNull(it.data)
            attempts.add(it.action)
            if (attempts.size == 1) throw ActivityNotFoundException()
            throw SecurityException()
        }
        assertFalse(opened)
        assertEquals(listOf(Settings.ACTION_VOICE_INPUT_SETTINGS, Settings.ACTION_MANAGE_DEFAULT_APPS_SETTINGS,
            Settings.ACTION_SETTINGS), attempts)
    }

    @Test fun speechRecoveryCanReachGeneralSettings() {
        for (setting in listOf(SystemSetting.AppDetails, SystemSetting.VoiceInput)) {
            val attempts = mutableListOf<Intent>()
            val context = TestContext {
                attempts.add(it)
                if (it.action != Settings.ACTION_SETTINGS) throw SecurityException()
            }
            assertTrue(context.openSystemSetting(setting))
            assertEquals(2, attempts.size)
            assertEquals(if (setting == SystemSetting.AppDetails) "package:$app" else null, attempts.first().dataString)
            assertNull(attempts.last().data)
        }
    }

    @Test fun webLinksRejectInvalidDestinationsAndHandleMissingOrBlockedBrowsers() {
        val attempts = mutableListOf<Intent>()
        val context = TestContext {
            attempts.add(it)
            if (attempts.size == 1) throw ActivityNotFoundException()
            if (attempts.size == 2) throw SecurityException()
        }
        assertFalse(context.openWebLink("package:$app"))
        assertFalse(context.openWebLink("https:///no-host"))
        assertTrue(attempts.isEmpty())
        val url = "https://example.invalid/event"
        assertFalse(context.openWebLink(url))
        assertFalse(context.openWebLink(url))
        assertTrue(context.openWebLink(url))
        assertTrue(attempts.all { it.action == Intent.ACTION_VIEW && it.dataString == url })
    }

    @Test(expected = IllegalStateException::class)
    fun unexpectedLauncherFailuresAreNotSwallowed() {
        TestContext { error("Unexpected lifecycle failure") }.openSystemSetting(SystemSetting.Assistant)
    }
}
