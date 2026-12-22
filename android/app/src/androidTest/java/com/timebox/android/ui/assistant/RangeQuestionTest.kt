package com.timebox.android.ui.assistant

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.compose.ui.test.*
import androidx.compose.ui.test.junit4.createComposeRule
import com.timebox.android.ui.theme.TimeboxTheme
import java.time.LocalDate
import org.junit.Rule
import org.junit.Test

class RangeQuestionTest {
    @get:Rule val compose = createComposeRule()

    @Test fun durationIsAReadOnlyLabelThatFollowsTheRange() {
        val date = LocalDate.of(2026, 12, 23)
        var draft by mutableStateOf(AssistantRange("Gym", date, 540, 600))
        compose.setContent {
            TimeboxTheme(darkTheme = false) {
                RangeQuestion(draft, null, date.minusDays(1), onChange = { draft = it }, onSchedule = {},
                    onDismiss = {}, reducedMotion = true)
            }
        }
        compose.onNodeWithContentDescription("Duration 1h").assertIsDisplayed().assertHasNoClickAction()
        compose.runOnIdle { draft = draft.wheelStep(false, 30) }
        compose.onNodeWithContentDescription("Duration 1h 30m").assertIsDisplayed()
        compose.runOnIdle { draft = draft.wheelStep(true, 60) }
        compose.onNodeWithContentDescription("Duration 1h 30m").assertIsDisplayed()
    }
}
