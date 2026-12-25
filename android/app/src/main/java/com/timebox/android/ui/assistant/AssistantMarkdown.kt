package com.timebox.android.ui.assistant

import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.CompositionLocalProvider
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalUriHandler
import androidx.compose.ui.platform.UriHandler
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.AnnotatedString
import androidx.compose.ui.text.LinkAnnotation
import androidx.compose.ui.text.SpanStyle
import androidx.compose.ui.text.TextLinkStyles
import androidx.compose.ui.text.buildAnnotatedString
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextDecoration
import androidx.compose.ui.text.withLink
import androidx.compose.ui.text.withStyle
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.timebox.android.openWebLink
import com.timebox.android.ui.theme.TimeboxTheme
import org.commonmark.ext.gfm.tables.TableBlock
import org.commonmark.ext.gfm.tables.TableCell
import org.commonmark.ext.gfm.tables.TablesExtension
import org.commonmark.node.*
import org.commonmark.node.Text as MarkdownText
import org.commonmark.parser.Parser
import java.net.URI

private val markdownParser = Parser.builder()
    .extensions(listOf(TablesExtension.builder().maxCells(2_000).build()))
    .build()
private val plainMarkdownParser = Parser.builder().build()

internal fun parseAssistantMarkdown(text: String): Node =
    runCatching { markdownParser.parse(text) }.getOrElse { plainMarkdownParser.parse(text) }

private fun Node.children(): Sequence<Node> = generateSequence(firstChild) { it.next }

internal fun markdownInline(container: Node, linkColor: Color): AnnotatedString = buildAnnotatedString {
    fun appendChildren(node: Node) {
        for (child in node.children()) when (child) {
            is MarkdownText -> append(child.literal)
            is Code -> withStyle(SpanStyle(fontFamily = FontFamily.Monospace)) { append(child.literal) }
            is Emphasis -> withStyle(SpanStyle(fontStyle = FontStyle.Italic)) { appendChildren(child) }
            is StrongEmphasis -> withStyle(SpanStyle(fontWeight = FontWeight.Bold)) { appendChildren(child) }
            is SoftLineBreak, is HardLineBreak -> append("\n")
            is HtmlInline -> append(child.literal)
            is Link -> {
                val uri = runCatching { URI(child.destination) }.getOrNull()
                if (uri?.host != null && uri.scheme?.lowercase() in setOf("https", "http")) {
                    val style = TextLinkStyles(SpanStyle(color = linkColor, textDecoration = TextDecoration.Underline))
                    withLink(LinkAnnotation.Url(child.destination, style)) { appendChildren(child) }
                } else appendChildren(child)
            }
            // Image children are their description. Assistant answers do not load remote images.
            else -> appendChildren(child)
        }
    }
    appendChildren(container)
}

@Composable
internal fun AssistantMarkdown(text: String) {
    val document = remember(text) { parseAssistantMarkdown(text) }
    val context = LocalContext.current
    var unavailable by remember(text) { mutableStateOf(false) }
    val links = remember(context, text) {
        object : UriHandler {
            override fun openUri(uri: String) {
                unavailable = !context.openWebLink(uri)
            }
        }
    }
    CompositionLocalProvider(LocalUriHandler provides links) {
        Column {
            MarkdownBlocks(document)
            if (unavailable) {
                Text("Couldn’t open the link. Check your browser.", color = TimeboxTheme.colors.error,
                    style = TimeboxTheme.type.bodySmall)
            }
        }
    }
}

@Composable
private fun MarkdownBlocks(node: Node) {
    Column(Modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(8.dp)) {
        node.children().forEach { MarkdownBlock(it) }
    }
}

@Composable
private fun MarkdownBlock(node: Node) {
    val type = TimeboxTheme.type
    val colors = TimeboxTheme.colors
    when (node) {
        is Paragraph -> Text(markdownInline(node, colors.accent), style = type.body.copy(fontSize = 15.sp, lineHeight = 25.sp))
        is Heading -> Text(markdownInline(node, colors.accent), Modifier.semantics { heading() },
            style = if (node.level <= 2) type.sectionTitle else type.body.copy(fontWeight = FontWeight.SemiBold))
        is ListBlock -> Column(verticalArrangement = Arrangement.spacedBy(4.dp)) {
            val first = (node as? OrderedList)?.markerStartNumber ?: 1
            node.children().forEachIndexed { index, item ->
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    Text(if (node is OrderedList) "${first + index}." else "•", style = type.body)
                    Box(Modifier.weight(1f)) { MarkdownBlocks(item) }
                }
            }
        }
        is FencedCodeBlock -> MarkdownCode(node.literal)
        is IndentedCodeBlock -> MarkdownCode(node.literal)
        is TableBlock -> MarkdownTable(node)
        is BlockQuote -> Box(Modifier.padding(start = 12.dp)) { MarkdownBlocks(node) }
        is ThematicBreak -> HorizontalDivider(color = colors.hairline)
        is HtmlBlock -> Text(node.literal, style = type.body)
    }
}

@Composable
private fun MarkdownCode(code: String) {
    Text(code.trimEnd('\n'), Modifier.fillMaxWidth().background(TimeboxTheme.colors.field)
        .horizontalScroll(rememberScrollState()).padding(10.dp), style = TimeboxTheme.type.monoSmall)
}

@Composable
private fun MarkdownTable(table: TableBlock) {
    val colors = TimeboxTheme.colors
    val type = TimeboxTheme.type
    Column(Modifier.fillMaxWidth().horizontalScroll(rememberScrollState())) {
        table.children().flatMap { it.children() }.forEach { row ->
            HorizontalDivider(color = colors.hairline)
            Row {
                row.children().filterIsInstance<TableCell>().forEach { cell ->
                    Text(markdownInline(cell, colors.accent), Modifier.width(136.dp).padding(8.dp),
                        style = if (cell.isHeader) type.bodySmall.copy(fontWeight = FontWeight.SemiBold) else type.bodySmall)
                }
            }
        }
        HorizontalDivider(color = colors.hairline)
    }
}
