package com.timebox.android.ui.components

import android.content.Context
import androidx.compose.runtime.*
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.width
import androidx.compose.ui.Modifier
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.width
import androidx.compose.ui.unit.height
import androidx.test.core.app.ApplicationProvider
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import androidx.compose.ui.test.junit4.StateRestorationTester
import androidx.compose.ui.semantics.SemanticsActions
import androidx.compose.ui.semantics.SemanticsProperties
import androidx.compose.ui.geometry.Offset
import kotlin.math.abs
import kotlin.math.roundToInt
import com.timebox.android.data.AppPreferences
import com.timebox.android.ui.AppRoutes
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.flow.first
import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import java.io.IOException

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

    @Test fun islandFitsItsContentsStaysCenteredAndScrollsWhenFull() {
        val pins = mutableStateOf(listOf(AppRoutes.DayPattern))
        compose.setContent { TimeboxTheme {
            Box(Modifier.width(360.dp).testTag("dock-host")) {
                NavigationDock(pins.value, AppRoutes.DayPattern, {})
            }
        } }
        val strip = compose.onNodeWithTag("shortcut-strip")
        val host = compose.onNodeWithTag("dock-host").getUnclippedBoundsInRoot()
        val single = strip.getUnclippedBoundsInRoot()
        assertTrue("One shortcut should leave space on both sides", (single.right - single.left) < (host.right - host.left) * 0.65f)
        assertEquals(((host.left + host.right) / 2).value, ((single.left + single.right) / 2).value, 1f)
        assertEquals(0f, strip.fetchSemanticsNode().config[SemanticsProperties.HorizontalScrollAxisRange].maxValue(), 1f)
        compose.runOnIdle { pins.value = navigationDestinations.take(4).map { it.route } }
        compose.waitForIdle()
        val four = strip.getUnclippedBoundsInRoot()
        val fourth = compose.onNodeWithContentDescription("Trends").getUnclippedBoundsInRoot()
        assertTrue("Fourth shortcut must fit completely", fourth.right <= four.right)
        compose.onNodeWithContentDescription("Trends").assertIsDisplayed()
        compose.runOnIdle { pins.value = navigationDestinations.take(7).map { it.route } }
        compose.waitForIdle()
        val full = strip.getUnclippedBoundsInRoot()
        assertTrue((full.right - full.left) > (single.right - single.left))
        assertEquals(((host.left + host.right) / 2).value, ((full.left + full.right) / 2).value, 1f)
        assertTrue(strip.fetchSemanticsNode().config[SemanticsProperties.HorizontalScrollAxisRange].maxValue() > 0)
        compose.onNodeWithContentDescription(navigationDestinations[6].label).performScrollTo().assertIsDisplayed()
        compose.onNodeWithText("Add shortcut").assertDoesNotExist()
        compose.runOnIdle { pins.value = emptyList() }
        compose.waitForIdle()
        strip.assertDoesNotExist()
        compose.onNodeWithText("Add shortcut").assertDoesNotExist()
    }

    @Test fun swipesSettleOnShortcutBoundariesOrTheEnd() {
        compose.setContent { TimeboxTheme {
            NavigationDock(listOf(AppRoutes.DayPattern, AppRoutes.BattlePlan, AppRoutes.Habits,
                AppRoutes.Trends, AppRoutes.Settings), AppRoutes.DayPattern, {})
        } }
        val strip = compose.onNodeWithTag("shortcut-strip")
        val itemWidth = with(compose.density) {
            (compose.onNodeWithContentDescription("Battle Plan").getUnclippedBoundsInRoot().left -
                compose.onNodeWithContentDescription("Day").getUnclippedBoundsInRoot().left).toPx()
        }
        for ((distance, duration) in listOf(1.4f to 1000L, 2.4f to 200L, -1.4f to 1000L, 10f to 1000L)) {
            strip.performTouchInput {
                val start = if (distance > 0) width * 0.9f else width * 0.1f
                val end = (start - distance * itemWidth).coerceIn(1f, width - 1f)
                swipe(Offset(start, height / 2f), Offset(end, height / 2f), duration)
            }
            compose.waitForIdle()
            val range = strip.fetchSemanticsNode().config[SemanticsProperties.HorizontalScrollAxisRange]
            val offset = range.value()
            if (distance > 0) assertTrue("Swipe did not scroll", offset > 0)
            assertTrue("Unsnapped offset: $offset", abs(offset - range.maxValue()) < 2f ||
                abs(offset - (offset / itemWidth).roundToInt() * itemWidth) < 2f)
        }
    }

    @Test fun editorPreviewSnapsBetweenTheEnds() {
        compose.setContent { TimeboxTheme {
            NavigationShortcutEditor(navigationDestinations.map { it.route }, {}, {})
        } }
        val strip = compose.onNodeWithTag("editable-shortcut-strip")
        strip.performTouchInput {
            swipe(Offset(width * .85f, centerY), Offset(width * .50f, centerY), 850L)
        }
        compose.waitForIdle()
        val range = strip.fetchSemanticsNode().config[SemanticsProperties.HorizontalScrollAxisRange]
        val itemWidth = strip.fetchSemanticsNode().boundsInRoot.width / 4
        assertTrue("Expected an interior position", range.value() > 0 && range.value() < range.maxValue())
        assertEquals(itemWidth, range.value(), 2f)
    }

    @Test fun settingsPreserveOrderAndExplicitEmptySelection() = runBlocking {
        val context = ApplicationProvider.getApplicationContext<Context>()
        val preferences = AppPreferences(context)
        val before = preferences.navigationShortcuts.first()
        try {
            val ordered = listOf(AppRoutes.Settings, AppRoutes.DayPattern, AppRoutes.Review, AppRoutes.Habits, AppRoutes.Trends)
            preferences.setNavigationShortcuts(ordered)
            assertEquals(ordered, AppPreferences(context).navigationShortcuts.first())
            preferences.setNavigationShortcuts(emptyList())
            assertEquals(emptyList<String>(), AppPreferences(context).navigationShortcuts.first())
            assertEquals(emptyList<String>(), navigationShortcutRoutes(AppPreferences(context).navigationShortcuts.first()))
            assertEquals(listOf(AppRoutes.DayPattern, AppRoutes.BattlePlan), navigationShortcutRoutes(null))
            assertEquals(listOf(AppRoutes.Habits), navigationShortcutRoutes(listOf("removed-route", AppRoutes.Habits, AppRoutes.Habits)))
        } finally { preferences.setNavigationShortcuts(navigationShortcutRoutes(before)) }
    }

    @Composable
    private fun TestEditor(
        initial: List<String> = navigationShortcutRoutes(null),
        onBack: () -> Unit = {},
        onChange: (List<String>) -> Unit,
    ) {
        var shortcuts by remember { mutableStateOf(initial) }
        NavigationShortcutEditor(shortcuts, onBack, { shortcuts = it; onChange(it) })
    }

    @Test fun editorAppliesMoreThanThreeAndRestoresOrder() {
        var saved = navigationShortcutRoutes(null)
        val restoration = StateRestorationTester(compose)
        restoration.setContent { TimeboxTheme {
            TestEditor(saved) { saved = it }
        } }
        compose.onNode(hasText("Habits") and isToggleable()).performScrollTo().performClick()
        compose.onNode(hasText("Trends") and isToggleable()).performScrollTo().performClick()
        compose.onNodeWithTag("edit-shortcut-${AppRoutes.Habits}").fetchSemanticsNode().config[SemanticsActions.CustomActions]
            .first { it.label == "Move left" }.let { action -> compose.runOnIdle { assertTrue(action.action()) } }
        restoration.emulateSavedInstanceStateRestore()
        compose.onNodeWithText("4 selected").assertIsDisplayed()
        compose.runOnIdle { assertEquals(listOf(AppRoutes.DayPattern, AppRoutes.Habits, AppRoutes.BattlePlan, AppRoutes.Trends), saved) }
    }

    @Test fun bothBackActionsKeepImmediateEdits() {
        var exits = 0
        var saved: List<String>? = null
        compose.setContent { TimeboxTheme {
            TestEditor(onBack = { exits++ }) { saved = it }
        } }
        compose.onNodeWithText("Cancel").assertDoesNotExist()
        compose.onNodeWithText("Save").assertDoesNotExist()
        compose.onNodeWithContentDescription("Remove Day").performClick()
        compose.runOnIdle { assertEquals(listOf(AppRoutes.BattlePlan), saved) }
        compose.onNodeWithContentDescription("Back").performClick()
        androidx.test.espresso.Espresso.pressBack()
        compose.runOnIdle { assertEquals(2, exits); assertEquals(listOf(AppRoutes.BattlePlan), saved) }
    }

    @Test fun failedEditRestoresSavedOrderAndCanBeRetried() {
        var failures = 0
        compose.setContent { TimeboxTheme {
            val scope = rememberCoroutineScope()
            var saved by remember { mutableStateOf(navigationShortcutRoutes(null)) }
            val changes = remember {
                ShortcutChanges(scope, {
                    if (failures == 0) throw IOException("disk unavailable")
                    saved = it
                }, { failures++ })
            }
            NavigationShortcutEditor(changes.pending ?: saved, {}, changes::update)
        } }
        compose.onNodeWithContentDescription("Remove Day").performClick()
        compose.waitUntil { failures == 1 }
        compose.onNodeWithText("2 selected").assertIsDisplayed()
        compose.onNodeWithContentDescription("Remove Day").performClick()
        compose.onNodeWithText("1 selected").assertIsDisplayed()
    }

    @Test fun emptyDockIsHidden() {
        compose.setContent { TimeboxTheme {
            NavigationDock(emptyList(), AppRoutes.DayPattern, {})
        } }
        compose.onNodeWithTag("shortcut-strip").assertDoesNotExist()
        compose.onNodeWithText("Add shortcut").assertDoesNotExist()
        compose.onNodeWithText("Navigate").assertDoesNotExist()
    }

    @Test fun editorMovesShortcutLaterAndSavesOrder() {
        var saved: List<String>? = null
        compose.setContent { TimeboxTheme {
            TestEditor { saved = it }
        } }
        compose.onNodeWithTag("edit-shortcut-${AppRoutes.BattlePlan}").fetchSemanticsNode().config[SemanticsActions.CustomActions]
            .let { assertFalse(it.any { action -> action.label == "Move right" }) }
        compose.onNodeWithTag("edit-shortcut-${AppRoutes.DayPattern}").fetchSemanticsNode().config[SemanticsActions.CustomActions]
            .first { it.label == "Move right" }.let { action -> compose.runOnIdle { assertTrue(action.action()) } }
        compose.runOnIdle { assertEquals(listOf(AppRoutes.BattlePlan, AppRoutes.DayPattern), saved) }
    }

    @Test fun draggingAndMinusApplyImmediately() {
        var saved: List<String>? = null
        compose.setContent { TimeboxTheme {
            TestEditor { saved = it }
        } }
        compose.onNodeWithText("Your shortcuts").assertDoesNotExist()
        val day = compose.onNodeWithTag("edit-shortcut-${AppRoutes.DayPattern}")
        val width = day.fetchSemanticsNode().boundsInRoot.width
        day.performTouchInput {
            down(Offset(width / 2, height * 0.75f))
            advanceEventTime(700)
            moveBy(Offset(width, 0f), 200)
            up()
        }
        compose.onNodeWithTag("edit-shortcut-${AppRoutes.DayPattern}")
            .assert(SemanticsMatcher.expectValue(SemanticsProperties.StateDescription, "2 of 2"))
        compose.runOnIdle { assertEquals(listOf(AppRoutes.BattlePlan, AppRoutes.DayPattern), saved) }
        compose.onNodeWithContentDescription("Remove Battle Plan").performClick()
        compose.onNode(hasText("Battle Plan") and isToggleable()).assertIsOff()
        compose.onNodeWithContentDescription("Remove Day").performClick()
        compose.onNodeWithText("No shortcuts selected").assertIsDisplayed()
        compose.runOnIdle { assertEquals(emptyList<String>(), saved) }
    }

    @Test fun holdingDraggedShortcutAtEitherEdgeScrollsAndReorders() {
        val routes = navigationDestinations.take(7).map { it.route }
        var saved: List<String>? = null
        compose.setContent { TimeboxTheme {
            TestEditor(routes) { saved = it }
        } }
        val strip = compose.onNodeWithTag("editable-shortcut-strip")
        val first = compose.onNodeWithTag("edit-shortcut-${routes.first()}")
        val itemWidth = first.fetchSemanticsNode().boundsInRoot.width
        val stripWidth = strip.fetchSemanticsNode().boundsInRoot.width
        compose.mainClock.autoAdvance = false
        strip.performTouchInput {
            down(Offset(itemWidth / 2, height * 0.75f))
            advanceEventTime(700)
            moveTo(Offset(stripWidth - 2, height * 0.75f), 300)
        }
        compose.mainClock.advanceTimeBy(2500)
        strip.performTouchInput { up() }
        compose.mainClock.autoAdvance = true
        first.assert(SemanticsMatcher.expectValue(SemanticsProperties.StateDescription, "7 of 7"))
        compose.mainClock.autoAdvance = false
        strip.performTouchInput {
            down(Offset(stripWidth - itemWidth / 2, height * 0.75f))
            advanceEventTime(700)
            moveTo(Offset(2f, height * 0.75f), 300)
        }
        compose.mainClock.advanceTimeBy(2500)
        strip.performTouchInput { up() }
        compose.mainClock.autoAdvance = true
        first.assert(SemanticsMatcher.expectValue(SemanticsProperties.StateDescription, "1 of 7"))
        compose.runOnIdle { assertEquals(routes, saved) }
    }

    @Test fun homeGroupsShortcutEditorWithPreferences() {
        var opened = false
        compose.setContent { TimeboxTheme {
            NavigationDirectory(AppRoutes.DayPattern, {}, onEditShortcuts = { opened = true })
        } }
        compose.onNodeWithText("Edit shortcuts").performScrollTo()
        val preferences = compose.onNodeWithText("PREFERENCES").getUnclippedBoundsInRoot()
        val editor = compose.onNodeWithText("Edit shortcuts").getUnclippedBoundsInRoot()
        val settings = compose.onNodeWithText("Settings").getUnclippedBoundsInRoot()
        assertTrue(preferences.bottom <= editor.top && editor.bottom <= settings.top)
        compose.onNodeWithText("Edit shortcuts").performClick()
        compose.runOnIdle { assertTrue(opened) }
    }

    @Test fun stripScrollsAndResetsOnReturn() {
        val route = mutableStateOf(AppRoutes.DayPattern)
        val editing = mutableStateOf(false)
        compose.setContent { TimeboxTheme {
            NavigationDock(listOf(AppRoutes.DayPattern, AppRoutes.BattlePlan, AppRoutes.Habits, AppRoutes.Trends, AppRoutes.Settings),
                route.value, { route.value = it }, resetScroll = editing.value)
        } }
        compose.onNodeWithContentDescription("Settings").performScrollTo().performClick()
        compose.onNodeWithContentDescription("Day").assertIsDisplayed()
        compose.onNodeWithContentDescription("Settings").performScrollTo()
        compose.runOnIdle { editing.value = true }
        compose.runOnIdle { editing.value = false }
        compose.onNodeWithContentDescription("Day").assertIsDisplayed()
        compose.onNodeWithText("Navigate").assertDoesNotExist()
    }

    @Test fun assistantMatchesShortcutWidthAndBarHeight() {
        compose.setContent { TimeboxTheme {
            NavigationDock(navigationDestinations.take(4).map { it.route }, AppRoutes.DayPattern, {},
                trailingAction = {
                    com.timebox.android.ui.assistant.AssistantButton(false, false, true, {}, {})
                })
        } }
        compose.onNodeWithText("Day").assertDoesNotExist()
        val day = compose.onNodeWithContentDescription("Day").getUnclippedBoundsInRoot()
        val agent = compose.onNodeWithContentDescription("Start voice assistant").getUnclippedBoundsInRoot()
        assertEquals(day.width.value, agent.width.value, 1f)
        assertEquals(60f, agent.height.value, 1f)
        assertEquals(((day.top + day.bottom) / 2).value, ((agent.top + agent.bottom) / 2).value, 1f)
        compose.onNodeWithContentDescription("Trends").assertIsDisplayed()
    }

    @Test fun dockReselectDoesNothingAndOtherShortcutsNavigate() {
        var selected: String? = null
        compose.setContent { TimeboxTheme {
            NavigationDock(navigationShortcutRoutes(null), AppRoutes.DayPattern, { selected = it })
        } }
        compose.onNodeWithContentDescription("Day").assertIsSelected().performClick()
        compose.runOnIdle { assertNull(selected) }
        compose.onNodeWithContentDescription("Battle Plan").performClick()
        compose.runOnIdle { assertEquals(AppRoutes.BattlePlan, selected) }
    }
}
