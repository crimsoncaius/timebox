package com.timebox.android.ui.assistant

import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import com.timebox.android.ui.theme.TimeboxTheme
import org.junit.Assert.assertEquals
import org.junit.Rule
import org.junit.Test

class AssistantQuestionTest {
    @get:Rule val compose = createComposeRule()
    private val replies = mutableListOf<String>()

    private fun show(kind: String) {
        compose.setContent {
            TimeboxTheme {
                QuestionControls(AssistantQuestion(kind, listOf("Run", "Gym", "Yoga"), "Run")) { replies.add(it) }
            }
        }
    }

    @Test fun recommendationSendsOnlyTheLabel() {
        show("single")
        compose.onNodeWithText("Recommended").performClick()
        compose.runOnIdle { assertEquals(listOf("Run"), replies) }
    }

    @Test fun multipleChoiceRequiresAnExplicitSubmission() {
        show("multiple")
        compose.onNodeWithText("Send selection").assertIsNotEnabled()
        compose.onNodeWithText("Gym").performClick().assertIsOn()
        compose.onNodeWithText("Yoga").performClick()
        compose.runOnIdle { assertEquals(emptyList<String>(), replies) }
        compose.onNodeWithText("Send selection (2)").performClick()
        compose.runOnIdle { assertEquals(listOf("Gym, Yoga"), replies) }
    }

    @Test fun removingARankCompactsTheOrder() {
        show("rank")
        compose.onNodeWithText("Yoga").performClick()
        compose.onNodeWithText("Gym").performClick()
        compose.onNodeWithText("Yoga").performClick()
        compose.onNodeWithText("Send ranking").assertIsNotEnabled()
        compose.onNodeWithText("Gym").assert(hasText("1"))
        compose.onNodeWithText("Run").performClick()
        compose.onNodeWithText("Yoga").performClick()
        compose.onNodeWithText("Send ranking").performClick()
        compose.runOnIdle { assertEquals(listOf("Gym > Run > Yoga"), replies) }
    }
}
