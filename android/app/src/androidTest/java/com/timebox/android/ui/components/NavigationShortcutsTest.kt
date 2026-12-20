package com.timebox.android.ui.components

import android.content.Context
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.mutableStateOf
import com.timebox.android.ui.assistant.AssistantButton
import com.timebox.android.ui.assistant.AssistantMic
import com.timebox.android.ui.assistant.DictationAction
import com.timebox.android.ui.assistant.DictationButton
import com.timebox.android.ui.assistant.LocalDictationDock
import com.timebox.android.ui.assistant.rememberAssistantSpeech
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.unit.width
import androidx.compose.ui.unit.height
import androidx.test.core.app.ApplicationProvider
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import com.timebox.android.data.AppPreferences
import com.timebox.android.ui.AppRoutes
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test

class NavigationShortcutsTest {
    @get:Rule val compose = createComposeRule()

    @Test fun lastMainDestinationIsDeviceLocalAndSurvivesNewPreferencesInstance() = runBlocking {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val preferences = AppPreferences(context)
        val previous = preferences.lastMainDestination.first()
        try {
            preferences.setLastMainDestination(AppRoutes.Trends)
            assertEquals(AppRoutes.Trends, AppPreferences(context).lastMainDestination.first())
        } finally {
            preferences.setLastMainDestination(previous ?: AppRoutes.DayPattern)
        }
    }

    @Test fun menuRemainsAvailableWithoutPins() {
        var opened = false
        compose.setContent { TimeboxTheme {
            NavigationDock(emptyList(), AppRoutes.DayPattern, {}, onOpenMenu = { opened = true })
        } }
        compose.onNodeWithContentDescription("More").assertIsDisplayed().performClick()
        compose.runOnIdle { assertTrue(opened) }
    }

    @Test fun moreOnlyIdentifiesAnUnpinnedDestinationWhileItIsCurrent() {
        val current = mutableStateOf(AppRoutes.DayPattern)
        compose.setContent { TimeboxTheme {
            NavigationDock(NavigationLayout.decode(null).pinned, current.value, {})
        } }
        val more = compose.onNodeWithContentDescription("More")
        val noDestination = SemanticsMatcher.keyNotDefined(SemanticsProperties.StateDescription)
        more.assertIsDisplayed().assert(noDestination)
        compose.runOnIdle { current.value = AppRoutes.Habits }
        more.assert(hasStateDescription("Habits"))
        compose.runOnIdle { current.value = AppRoutes.BattlePlan }
        more.assert(noDestination)
    }

    @Test fun directoryExpandsUpwardFromTheBarAndCollapsesToTheSameBounds() {
        val progress = mutableStateOf(0f)
        compose.setContent { TimeboxTheme {
            NavigationMenu(AppRoutes.DayPattern, "Alice", NavigationLayout.decode(null),
                {}, {}, {}, open = true, progress = progress, assistant = null)
        } }
        val panel = compose.onNode(SemanticsMatcher.keyIsDefined(SemanticsActions.Dismiss))
        val bar = panel.getUnclippedBoundsInRoot()
        assertEquals(60f, bar.height.value, 1f)
        compose.runOnIdle { progress.value = .5f }
        val middle = panel.getUnclippedBoundsInRoot()
        compose.runOnIdle { progress.value = 1f }
        val expanded = panel.getUnclippedBoundsInRoot()
        assertTrue(expanded.top < middle.top && middle.top < bar.top)
        assertEquals(bar.bottom, middle.bottom)
        assertEquals(bar.bottom, expanded.bottom)
        compose.runOnIdle { progress.value = 0f }
        assertEquals(bar, panel.getUnclippedBoundsInRoot())
    }

    @Test fun editorStagesChangesUntilSave() {
        var saved: NavigationLayout? = null
        compose.setContent { TimeboxTheme {
            NavigationShortcutEditor(NavigationLayout.decode(null), {}, { saved = it })
        } }
        compose.onNodeWithText("Habits").performScrollTo().performClick()
        compose.onNodeWithText("Pin").performClick()
        compose.onNodeWithText("Trends").performScrollTo().performClick()
        compose.onNodeWithText("Hide").performClick()
        compose.runOnIdle { assertNull(saved) }
        compose.onNodeWithContentDescription("Save").performClick()
        compose.runOnIdle {
            assertEquals(AppRoutes.Habits, saved!!.pinned.first())
            assertEquals(listOf(AppRoutes.Trends), saved!!.hidden)
        }
    }

    @Test fun editorOffersSectionMovesWithoutDragging() {
        var saved: NavigationLayout? = null
        compose.setContent { TimeboxTheme {
            NavigationShortcutEditor(NavigationLayout.decode(null), {}, { saved = it })
        } }
        val trends = compose.onNodeWithText("Trends")
        for (label in listOf("Hide", "Show", "Pin", "Unpin")) {
            val actions = trends.performScrollTo().fetchSemanticsNode().config[SemanticsActions.CustomActions]
            compose.runOnIdle {
                assertTrue(actions.single { it.label == label }.action())
            }
        }
        compose.onNodeWithContentDescription("Save").performClick()
        compose.runOnIdle { assertEquals(AppRoutes.Trends, saved!!.more.first()) }
    }

    @Test fun editorCancelDiscardsChanges() {
        var cancelled = false
        compose.setContent { TimeboxTheme {
            NavigationShortcutEditor(NavigationLayout.decode(null), { cancelled = true }, { fail() })
        } }
        val day = compose.onNodeWithText("Day").performScrollTo()
        day.performTouchInput { click() }
        compose.onNodeWithText("Unpin").assertDoesNotExist()
        val actions = day.fetchSemanticsNode().config[SemanticsActions.CustomActions]
        compose.runOnIdle { assertTrue(actions.single { it.label == "Unpin" }.action()) }
        compose.onNodeWithText("Cancel").performClick()
        compose.runOnIdle { assertTrue(cancelled) }
    }

    @Test fun assistantStaysCenteredBesideFlexibleShortcutSlots() {
        compose.setContent { TimeboxTheme {
            NavigationDock(navigationDestinations.take(3).map { it.route }, AppRoutes.DayPattern, {},
                trailingAction = {
                    com.timebox.android.ui.assistant.AssistantButton(false, false, true, {}, {})
                })
        } }
        compose.onNodeWithText("Day").assertDoesNotExist()
        val day = compose.onNodeWithContentDescription("Day").getUnclippedBoundsInRoot()
        val agent = compose.onNodeWithContentDescription("Start voice assistant").getUnclippedBoundsInRoot()
        assertTrue(day.width.value in 48f..73f)
        assertEquals(60f, agent.width.value, 1f)
        assertEquals(60f, agent.height.value, 1f)
        assertEquals(((day.top + day.bottom) / 2).value, ((agent.top + agent.bottom) / 2).value, 1f)
        compose.onNodeWithContentDescription("More").assertIsDisplayed()
    }

    @Test fun conversationKeepsDockPositionsAndMovesDictationWhenKeyboardHidesDock() {
        val route = mutableStateOf(AppRoutes.DayPattern)
        val keyboard = mutableStateOf(false)
        val dictation = mutableStateOf<DictationAction?>(null)
        compose.setContent { TimeboxTheme {
            if (route.value == AppRoutes.Assistant) {
                CompositionLocalProvider(LocalDictationDock provides dictation.takeUnless { keyboard.value }) {
                    AssistantMic(rememberAssistantSpeech(false), enabled = true) {}
                }
            }
            if (!keyboard.value) NavigationDock(NavigationLayout.decode(null).pinned, route.value, {}) {
                if (route.value == AppRoutes.Assistant) DictationButton(dictation.value, inDock = true)
                else AssistantButton(false, false, true, {}, {})
            }
        } }
        fun bounds(mic: String) = listOf("Day", "Tasks", "Calendar", "More", mic).map {
            compose.onNodeWithContentDescription(it).getUnclippedBoundsInRoot()
        }
        val day = bounds("Start voice assistant")
        compose.runOnIdle { route.value = AppRoutes.Assistant }
        compose.onNodeWithContentDescription("Start voice assistant").assertDoesNotExist()
        compose.onNodeWithContentDescription("Dictate message").assertIsEnabled()
        assertEquals(day, bounds("Dictate message"))
        compose.runOnIdle { keyboard.value = true }
        compose.onNodeWithContentDescription("More").assertDoesNotExist()
        compose.onNodeWithContentDescription("Dictate message").assertIsEnabled()
        compose.runOnIdle { keyboard.value = false }
        assertEquals(day, bounds("Dictate message"))
        compose.runOnIdle { route.value = AppRoutes.DayPattern }
        compose.onNodeWithContentDescription("Dictate message").assertDoesNotExist()
        assertEquals(day, bounds("Start voice assistant"))
    }

    @Test fun dockReselectDoesNothingAndOtherShortcutsNavigate() {
        var selected: String? = null
        compose.setContent { TimeboxTheme {
            NavigationDock(NavigationLayout.decode(null).pinned, AppRoutes.DayPattern, { selected = it })
        } }
        compose.onNodeWithContentDescription("Day").assertIsSelected().performClick()
        compose.runOnIdle { assertNull(selected) }
        compose.onNodeWithContentDescription("Tasks").performClick()
        compose.runOnIdle { assertEquals(AppRoutes.BattlePlan, selected) }
    }
}
