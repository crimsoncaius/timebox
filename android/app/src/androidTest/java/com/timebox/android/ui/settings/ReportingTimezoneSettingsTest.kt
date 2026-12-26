package com.timebox.android.ui.settings

import androidx.compose.runtime.*
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import com.timebox.android.ui.theme.TimeboxTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class ReportingTimezoneSettingsTest {
    @get:Rule val compose = createComposeRule()
    @Test fun signedInDirectorySummarizesSettingsAndRoutesToDetails() {
        var opened: SettingsPage? = null
        compose.setContent {
            TimeboxTheme(darkTheme = false) {
                SettingsDirectory(
                    signedIn = true, email = "alice@example.invalid", assistantCount = 0, plan = null,
                    settings = com.timebox.android.data.AppSettings("", "", null, alwaysConfirmChanges = true),
                    zone = "Asia/Singapore", savingZone = false, dark = false, syncStatus = null,
                    pluginsAvailable = true, open = { opened = it },
                )
            }
        }
        compose.onNodeWithText("Sign out").assertDoesNotExist()
        compose.onNodeWithText("Unavailable").assertExists()
        compose.onNodeWithText("Always ask").assertExists()
        compose.onNodeWithText("Account").performClick()
        compose.runOnIdle { assertEquals(SettingsPage.Account, opened) }
        compose.onNodeWithText("Plugins").performClick()
        compose.runOnIdle { assertEquals(SettingsPage.Plugins, opened) }
        compose.onNodeWithText("Assistant confirmations").performClick()
        compose.runOnIdle { assertEquals(SettingsPage.Assistant, opened) }
    }

    @Test fun explicitSharedZoneChooseAndSave() {
        var state by mutableStateOf(SettingsUiState(timezone = "Asia/Singapore", reportingZoneInput = "Asia/Singapore"))
        var saved = ""
        compose.setContent {
            TimeboxTheme(darkTheme = false) {
                SettingsScreen(state, false, {}, onBaseUrlChange = {}, onApiKeyChange = {}, onSaveConnection = {}, notificationsAllowed = false, onRequestNotificationPermission = {}, onOpenNotificationSettings = {}, onReportingZoneChange = { state = state.copy(reportingZoneInput = it) }, onSaveReportingZone = { saved = state.reportingZoneInput })
            }
        }
        compose.onNodeWithText("Asia/Singapore", substring = true).assertExists()
        compose.onNodeWithText("Search time zones").assertDoesNotExist()
        compose.onNodeWithText("Reporting time zone").performScrollTo().performClick()
        compose.onNodeWithText("Save time zone").assertIsNotEnabled()
        compose.onNode(hasSetTextAction() and hasAnyAncestor(isDialog())).performTextInput("new york")
        compose.onNodeWithText("America/New York").performClick()
        compose.onNodeWithText("Save time zone").performClick()
        compose.runOnIdle { assertEquals("America/New_York", saved) }
        compose.onNodeWithText("Search time zones").assertDoesNotExist()
    }
}
