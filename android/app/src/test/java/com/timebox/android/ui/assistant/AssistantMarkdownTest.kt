package com.timebox.android.ui.assistant

import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.LinkAnnotation
import org.commonmark.ext.gfm.tables.TableBlock
import org.commonmark.node.FencedCodeBlock
import org.commonmark.node.Heading
import org.commonmark.node.OrderedList
import org.commonmark.node.Paragraph
import org.junit.Assert.*
import org.junit.Test

class AssistantMarkdownTest {
    @Test fun parsesHeadingsNumberedListsCodeBlocksAndTables() {
        val document = parseAssistantMarkdown("""
            ## Plan

            3. First step
            4. Second step

            ```kotlin
            val result = 7
            ```

            | Activity | Minutes |
            | --- | --- |
            | Reading | 20 |
        """.trimIndent())
        val heading = document.firstChild as Heading
        val list = heading.next as OrderedList
        val code = list.next as FencedCodeBlock
        assertEquals("Plan", markdownInline(heading, Color.Black).text)
        assertEquals(3, list.markerStartNumber)
        assertEquals("val result = 7\n", code.literal)
        assertTrue(code.next is TableBlock)
    }

    @Test fun formatsInlineCodeAndMakesOnlyWebLinksInteractive() {
        val paragraph = parseAssistantMarkdown(
            "Use `abc`, **bold**, *emphasis* and [docs](https://example.com). [local](intent://launch)."
        ).firstChild as Paragraph
        val text = markdownInline(paragraph, Color.Blue)
        assertEquals("Use abc, bold, emphasis and docs. local.", text.text)
        assertEquals(3, text.spanStyles.size)
        val link = text.getLinkAnnotations(0, text.length).single().item as LinkAnnotation.Url
        assertEquals("https://example.com", link.url)
    }

    @Test fun linkWithoutASchemeStaysPlainText() {
        val paragraph = parseAssistantMarkdown("[docs](//example.com/help)").firstChild as Paragraph
        val text = markdownInline(paragraph, Color.Blue)
        assertEquals("docs", text.text)
        assertTrue(text.getLinkAnnotations(0, text.length).isEmpty())
    }

    @Test fun dictationAppendsToTheDraftWithoutSendingOrExceedingTheInputLimit() {
        assertEquals("Existing text dictated words", appendAssistantDictation("Existing text  ", " dictated words "))
        assertEquals("dictated words", appendAssistantDictation("", "dictated words"))
        assertEquals(4000, appendAssistantDictation("x".repeat(3999), "extra words").length)
    }

    @Test fun keepsLineBreaksInStoredTextualSchedules() {
        val schedule = "09:00–10:00 Reading\n10:00–11:00 Writing"
        val paragraph = parseAssistantMarkdown(schedule).firstChild as Paragraph
        assertEquals(schedule, markdownInline(paragraph, Color.Blue).text)
    }
}
