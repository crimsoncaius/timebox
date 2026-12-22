package com.timebox.android.ui.assistant

import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import com.timebox.android.ui.theme.TimeboxTheme
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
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

    @Test fun cancelSendsWireCancellationWithoutSkip() {
        show("single")
        compose.onNodeWithText("Skip").assertDoesNotExist()
        compose.onNodeWithText("Cancel request").assertDoesNotExist()
        compose.onNodeWithText("Cancel").performClick()
        compose.runOnIdle { assertEquals(listOf("Cancel request"), replies) }
    }

    @Test fun ambientQuestionShowsCancelAndTypeReplyWithoutSkipOrDismiss() {
        var replied = false
        val question = AssistantQuestion("single", listOf("13:30–14:00", "15:30–16:00"), "15:30–16:00")
        val exchange = AssistantExchange(
            question = "Schedule Call Sam",
            answer = "When should Call Sam go?",
            status = "Complete",
            askUser = question,
        )
        val controller = AssistantController(CoroutineScope(SupervisorJob() + Dispatchers.Main)) { error("unused") }
        compose.setContent {
            TimeboxTheme {
                AmbientNotification(
                    controller = controller,
                    state = AssistantState(exchanges = listOf(exchange)),
                    exchange = exchange,
                    onCollapse = {},
                    onDismiss = {},
                    onReply = { replied = true },
                    onSend = { replies.add(it) },
                    onOpenTask = {},
                    onOpenDay = {},
                    onOpenTrends = { _, _ -> },
                )
            }
        }
        compose.onNodeWithText("Skip").assertDoesNotExist()
        compose.onNodeWithContentDescription("Dismiss").assertDoesNotExist()
        compose.onNodeWithText("Type reply").performClick()
        compose.onNodeWithText("Cancel").performClick()
        compose.runOnIdle {
            assertTrue(replied)
            assertEquals(listOf("Cancel request"), replies)
        }
    }
}
