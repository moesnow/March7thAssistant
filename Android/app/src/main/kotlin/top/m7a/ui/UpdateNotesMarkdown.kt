package top.m7a.ui

import androidx.compose.ui.graphics.Color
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

internal enum class NoteAlertKind { NOTE, TIP, IMPORTANT, WARNING, CAUTION }

internal sealed interface NoteBlock {
    data class Heading(val level: Int, val inlines: List<NoteInline>) : NoteBlock
    data class Paragraph(val inlines: List<NoteInline>) : NoteBlock
    data object Divider : NoteBlock
    data class BulletList(val items: List<NoteListItem>) : NoteBlock
    data class OrderedList(val items: List<NoteListItem>) : NoteBlock
    data class Quote(val blocks: List<NoteBlock>) : NoteBlock
    data class Alert(val kind: NoteAlertKind, val blocks: List<NoteBlock>) : NoteBlock
    data class CodeBlock(val code: String, val language: String? = null) : NoteBlock
}

internal data class NoteListItem(
    val number: Int? = null,
    val inlines: List<NoteInline>,
    val children: List<NoteBlock> = emptyList(),
)

internal sealed interface NoteInline {
    data class Text(val text: String) : NoteInline
    data class Bold(val children: List<NoteInline>) : NoteInline
    data class Italic(val children: List<NoteInline>) : NoteInline
    data class Strike(val children: List<NoteInline>) : NoteInline
    data class Code(val code: String) : NoteInline
    data class Link(val url: String, val children: List<NoteInline>) : NoteInline
    data object LineBreak : NoteInline
}

internal data class NoteTextColors(
    val link: Color,
    val strong: Color,
    val codeText: Color,
    val codeBackground: Color,
)

private const val MAX_BLOCK_DEPTH = 4
private const val MAX_INLINE_DEPTH = 8
private const val ASCII_PUNCTUATION = "!\"#\$%&'()*+,-./:;<=>?@[\\]^_`{|}~"

private val fenceOpenRegex = Regex("""^ {0,3}(`{3,}|~{3,})(.*)$""")
private val atxHeadingRegex = Regex("""^ {0,3}(#{1,6})(?:[ \t]+(.*)|[ \t]*)$""")
private val closingHashesRegex = Regex("""[ \t]+#+[ \t]*$""")
private val thematicBreakRegex = Regex("""^ {0,3}(?:(\*[ \t]*){3,}|(-[ \t]*){3,}|(_[ \t]*){3,})$""")
private val blockquoteLineRegex = Regex("""^ {0,3}> ?(.*)$""")
private val alertMarkerRegex = Regex("""^[ \t]*\[!(NOTE|TIP|IMPORTANT|WARNING|CAUTION)][ \t]*$""", RegexOption.IGNORE_CASE)
private val bulletItemRegex = Regex("""^([ \t]*)([-*+])[ \t]+(.*)$""")
private val orderedItemRegex = Regex("""^([ \t]*)(\d{1,9})([.)])[ \t]+(.*)$""")
private val brTagRegex = Regex("""^<br\s*/?>""", RegexOption.IGNORE_CASE)

internal fun parseUpdateNoteMarkdown(markdown: String): List<NoteBlock> {
    val normalized = markdown.removePrefix("\uFEFF").replace("\r\n", "\n").replace('\r', '\n')
    if (normalized.isBlank()) return emptyList()
    return parseBlocks(normalized.split('\n'), depth = 0)
}

private fun parseBlocks(lines: List<String>, depth: Int): List<NoteBlock> {
    val blocks = mutableListOf<NoteBlock>()
    var index = 0
    while (index < lines.size) {
        val line = lines[index]
        val trimmed = line.trim()
        if (trimmed.isEmpty()) {
            index++
            continue
        }

        val commentEnd = matchStandaloneCommentEnd(lines, index)
        if (commentEnd != null) {
            index = commentEnd
            continue
        }

        val fence = matchFenceOpen(line)
        if (fence != null) {
            val (block, next) = parseCodeBlock(lines, index, fence)
            blocks += block
            index = next
            continue
        }

        val heading = atxHeadingRegex.matchEntire(line)
        if (heading != null) {
            val level = heading.groupValues[1].length
            val raw = heading.groupValues[2].trim()
            val cleaned = if (raw.all { it == '#' }) "" else closingHashesRegex.replace(raw, "").trimEnd()
            if (cleaned.isNotEmpty()) {
                blocks += NoteBlock.Heading(level, parseNoteInlines(cleaned))
            }
            index++
            continue
        }

        if (thematicBreakRegex.matches(line)) {
            blocks += NoteBlock.Divider
            index++
            continue
        }

        if (depth < MAX_BLOCK_DEPTH && blockquoteLineRegex.matches(line)) {
            val quoted = mutableListOf<String>()
            while (index < lines.size) {
                val match = blockquoteLineRegex.matchEntire(lines[index]) ?: break
                quoted += match.groupValues[1]
                index++
            }
            val alertKind = quoted.firstOrNull()?.let { alertMarkerRegex.matchEntire(it) }?.let {
                NoteAlertKind.valueOf(it.groupValues[1].uppercase())
            }
            if (alertKind != null) {
                val alertInner = parseBlocks(quoted.drop(1), depth + 1)
                if (alertInner.isNotEmpty()) {
                    blocks += NoteBlock.Alert(alertKind, alertInner)
                    continue
                }
            }
            val inner = parseBlocks(quoted, depth + 1)
            if (inner.isNotEmpty()) blocks += NoteBlock.Quote(inner)
            continue
        }

        if (depth < MAX_BLOCK_DEPTH) {
            val marker = matchListMarker(line)
            if (marker != null && marker.indent <= 3) {
                val (listBlock, next) = parseList(lines, index, marker, depth)
                blocks += listBlock
                index = next
                continue
            }
        }

        val paragraphLines = mutableListOf<String>()
        while (index < lines.size) {
            val current = lines[index]
            if (current.isBlank()) break
            if (paragraphLines.isNotEmpty() && startsNonParagraphBlock(lines, index, depth)) break
            paragraphLines += current
            index++
        }
        val inlines = parseNoteInlines(joinParagraphLines(paragraphLines))
        if (inlines.isNotEmpty()) blocks += NoteBlock.Paragraph(inlines)
    }
    return blocks
}

private fun startsNonParagraphBlock(lines: List<String>, index: Int, depth: Int): Boolean {
    val line = lines[index]
    if (matchStandaloneCommentEnd(lines, index) != null) return true
    if (matchFenceOpen(line) != null) return true
    if (atxHeadingRegex.matches(line)) return true
    if (thematicBreakRegex.matches(line)) return true
    if (depth < MAX_BLOCK_DEPTH && blockquoteLineRegex.matches(line)) return true
    if (depth < MAX_BLOCK_DEPTH) {
        val marker = matchListMarker(line)
        if (marker != null && marker.indent <= 3) return true
    }
    return false
}

private fun matchStandaloneCommentEnd(lines: List<String>, start: Int): Int? {
    val first = lines[start]
    if (indentWidth(first) > 3) return null
    val trimmed = first.trimStart()
    if (!trimmed.startsWith("<!--")) return null
    val sameLineEnd = trimmed.indexOf("-->", startIndex = 4)
    if (sameLineEnd >= 0) {
        return if (trimmed.substring(sameLineEnd + 3).isBlank()) start + 1 else null
    }
    for (cursor in start + 1 until lines.size) {
        val close = lines[cursor].indexOf("-->")
        if (close >= 0) {
            return if (lines[cursor].substring(close + 3).isBlank()) cursor + 1 else null
        }
    }
    return null
}

private data class FenceOpen(val char: Char, val length: Int, val indent: Int, val language: String?)

private fun matchFenceOpen(line: String): FenceOpen? {
    val match = fenceOpenRegex.matchEntire(line) ?: return null
    val marker = match.groupValues[1]
    val info = match.groupValues[2]
    if (marker[0] == '`' && info.contains('`')) return null
    val indent = line.takeWhile { it == ' ' }.length
    val language = info.trim().takeWhile { !it.isWhitespace() }.ifEmpty { null }
    return FenceOpen(marker[0], marker.length, indent, language)
}

private fun parseCodeBlock(lines: List<String>, start: Int, open: FenceOpen): Pair<NoteBlock.CodeBlock, Int> {
    val content = mutableListOf<String>()
    var index = start + 1
    while (index < lines.size) {
        val line = lines[index]
        val close = fenceOpenRegex.matchEntire(line)
        if (close != null) {
            val marker = close.groupValues[1]
            if (marker[0] == open.char && marker.length >= open.length && close.groupValues[2].isBlank()) {
                index++
                break
            }
        }
        content += stripLeadingSpaces(line, open.indent)
        index++
    }
    return NoteBlock.CodeBlock(content.joinToString("\n"), open.language) to index
}

private data class ListMarker(
    val ordered: Boolean,
    val delimiter: Char,
    val number: Int?,
    val indent: Int,
    val contentIndent: Int,
    val content: String,
)

private fun matchListMarker(line: String): ListMarker? {
    if (thematicBreakRegex.matches(line)) return null
    val bullet = bulletItemRegex.matchEntire(line)
    if (bullet != null) {
        val indent = indentWidth(bullet.groupValues[1])
        val markerText = bullet.groupValues[2]
        val content = bullet.groupValues[3]
        val contentIndent = indentWidth(line.substring(0, line.length - content.length))
        return ListMarker(ordered = false, delimiter = markerText[0], number = null, indent = indent, contentIndent = contentIndent, content = content)
    }
    val ordered = orderedItemRegex.matchEntire(line)
    if (ordered != null) {
        val indent = indentWidth(ordered.groupValues[1])
        val number = ordered.groupValues[2].toIntOrNull() ?: return null
        val delimiter = ordered.groupValues[3][0]
        val content = ordered.groupValues[4]
        val contentIndent = indentWidth(line.substring(0, line.length - content.length))
        return ListMarker(ordered = true, delimiter = delimiter, number = number, indent = indent, contentIndent = contentIndent, content = content)
    }
    return null
}

private fun parseList(lines: List<String>, start: Int, firstMarker: ListMarker, depth: Int): Pair<NoteBlock, Int> {
    val items = mutableListOf<NoteListItem>()
    var index = start
    var currentMarker: ListMarker? = firstMarker

    while (currentMarker != null) {
        val itemLines = mutableListOf(currentMarker.content)
        val childLines = mutableListOf<String>()
        var sawBlank = false
        index++

        while (index < lines.size) {
            val line = lines[index]
            if (line.isBlank()) {
                val nextNonBlank = findNextNonBlank(lines, index + 1) ?: break
                val nextLine = lines[nextNonBlank]
                val nextIndent = indentWidth(nextLine)
                val nextSibling = matchListMarker(nextLine)?.takeIf {
                    it.indent <= firstMarker.indent && it.ordered == firstMarker.ordered &&
                        (!it.ordered || it.delimiter == firstMarker.delimiter)
                }
                if (nextSibling != null) {
                    index = nextNonBlank
                    break
                }
                if (nextIndent > currentMarker.indent) {
                    sawBlank = true
                    if (childLines.isNotEmpty()) childLines += ""
                    index++
                    continue
                }
                index = nextNonBlank
                break
            }

            val lineIndent = indentWidth(line)
            if (lineIndent <= firstMarker.indent && startsNonParagraphBlock(lines, index, depth)) {
                break
            }

            if (lineIndent > currentMarker.indent) {
                val dedent = minOf(currentMarker.contentIndent, lineIndent)
                val stripped = stripLeadingIndent(line, dedent)
                if (sawBlank || childLines.isNotEmpty() || startsNestedChildBlock(stripped)) {
                    childLines += stripped
                } else {
                    itemLines += stripped
                }
                index++
                continue
            }

            // 同级或更浅缩进的普通非空行：若没有空行分隔，作为列表项续行；否则结束列表。
            if (sawBlank) break
            itemLines += line.trimStart()
            index++
        }

        val inlines = parseNoteInlines(joinParagraphLines(itemLines))
        val children = if (childLines.isEmpty()) emptyList() else parseBlocks(childLines, depth + 1)
        items += NoteListItem(number = currentMarker.number, inlines = inlines, children = children)

        currentMarker = if (index < lines.size) {
            matchListMarker(lines[index])?.takeIf {
                it.indent <= firstMarker.indent && it.ordered == firstMarker.ordered &&
                    (!it.ordered || it.delimiter == firstMarker.delimiter)
            }
        } else {
            null
        }
    }

    val block = if (firstMarker.ordered) NoteBlock.OrderedList(items) else NoteBlock.BulletList(items)
    return block to index
}

private fun startsNestedChildBlock(stripped: String): Boolean =
    matchListMarker(stripped) != null ||
        matchFenceOpen(stripped) != null ||
        atxHeadingRegex.matches(stripped) ||
        thematicBreakRegex.matches(stripped) ||
        blockquoteLineRegex.matches(stripped)

private fun findNextNonBlank(lines: List<String>, start: Int): Int? {
    for (cursor in start until lines.size) {
        if (lines[cursor].isNotBlank()) return cursor
    }
    return null
}

private fun joinParagraphLines(lines: List<String>): String = buildString {
    lines.forEachIndexed { index, raw ->
        var cleaned = raw.trimStart()
        if (index < lines.lastIndex) {
            cleaned = when {
                cleaned.endsWith("\\") && countTrailingBackslashes(cleaned) % 2 == 1 -> cleaned.dropLast(1)
                else -> cleaned.trimEnd(' ', '\t')
            }
            append(cleaned)
            append('\n')
        } else {
            append(cleaned.trimEnd(' ', '\t'))
        }
    }
}

private fun countTrailingBackslashes(text: String): Int {
    var count = 0
    var cursor = text.lastIndex
    while (cursor >= 0 && text[cursor] == '\\') {
        count++
        cursor--
    }
    return count
}

private fun indentWidth(line: String): Int {
    var width = 0
    for (ch in line) {
        when (ch) {
            ' ' -> width++
            '\t' -> width += 4 - (width % 4)
            else -> return width
        }
    }
    return width
}

private fun stripLeadingSpaces(line: String, maxSpaces: Int): String {
    var removed = 0
    while (removed < maxSpaces && removed < line.length && line[removed] == ' ') removed++
    return line.substring(removed)
}

private fun stripLeadingIndent(line: String, columns: Int): String {
    var width = 0
    var cursor = 0
    while (cursor < line.length && width < columns) {
        when (line[cursor]) {
            ' ' -> {
                width++
                cursor++
            }
            '\t' -> {
                val tabWidth = 4 - (width % 4)
                width += tabWidth
                cursor++
                if (width > columns) {
                    return " ".repeat(width - columns) + line.substring(cursor)
                }
            }
            else -> break
        }
    }
    return line.substring(cursor)
}

internal fun parseNoteInlines(source: String): List<NoteInline> =
    parseNoteInlines(source, allowLinks = true, depth = 0)

private fun parseNoteInlines(source: String, allowLinks: Boolean, depth: Int): List<NoteInline> {
    if (source.isEmpty()) return emptyList()
    if (depth >= MAX_INLINE_DEPTH) return splitPlainTextLines(source)

    val result = mutableListOf<NoteInline>()
    val plain = StringBuilder()

    fun flushPlain() {
        if (plain.isNotEmpty()) {
            result += NoteInline.Text(plain.toString())
            plain.clear()
        }
    }

    var pos = 0
    val length = source.length
    while (pos < length) {
        val ch = source[pos]

        if (ch == '\n') {
            flushPlain()
            result += NoteInline.LineBreak
            pos++
            continue
        }

        if (ch == '\\' && pos + 1 < length) {
            val next = source[pos + 1]
            if (next == '\n') {
                flushPlain()
                result += NoteInline.LineBreak
                pos += 2
                continue
            }
            if (next in ASCII_PUNCTUATION) {
                plain.append(next)
                pos += 2
                continue
            }
        }

        if (ch == '`') {
            val tickCount = countRun(source, pos, '`')
            val closePos = findClosingBackticks(source, pos + tickCount, tickCount)
            if (closePos >= 0) {
                flushPlain()
                val code = normalizeCodeSpan(source.substring(pos + tickCount, closePos))
                result += NoteInline.Code(code)
                pos = closePos + tickCount
            } else {
                repeat(tickCount) { plain.append('`') }
                pos += tickCount
            }
            continue
        }

        if (ch == '<') {
            if (source.startsWith("<!--", pos)) {
                val end = source.indexOf("-->", pos + 4)
                if (end >= 0) {
                    pos = end + 3
                    continue
                }
            }
            val br = brTagRegex.find(source.substring(pos))
            if (br != null) {
                flushPlain()
                result += NoteInline.LineBreak
                pos += br.value.length
                continue
            }
            if (allowLinks) {
                val autolink = parseAngleAutolink(source, pos)
                if (autolink != null) {
                    flushPlain()
                    result += NoteInline.Link(autolink.first, listOf(NoteInline.Text(autolink.first)))
                    pos = autolink.second
                    continue
                }
            }
        }

        if (ch == '!' && pos + 1 < length && source[pos + 1] == '[') {
            val image = parseBracketLink(source, pos + 1)
            if (image != null) {
                pos = image.nextPos
                continue
            }
        }

        if (ch == '[' && allowLinks) {
            val link = parseBracketLink(source, pos)
            if (link != null && isAllowedNoteUrl(link.url) && link.label.isNotEmpty()) {
                flushPlain()
                val labelInlines = parseNoteInlines(link.label, allowLinks = false, depth = depth + 1)
                result += NoteInline.Link(link.url, labelInlines)
                pos = link.nextPos
                continue
            }
        }

        if (allowLinks && ch == 'h' && source.startsWith("https://", pos) && canStartBareUrl(source, pos)) {
            val bare = parseBareUrl(source, pos)
            if (bare != null) {
                flushPlain()
                result += NoteInline.Link(bare.first, listOf(NoteInline.Text(bare.first)))
                pos = bare.second
                continue
            }
        }

        if (ch == '~' && pos + 1 < length && source[pos + 1] == '~') {
            val run = countRun(source, pos, '~')
            if (run == 2 && canOpenEmphasis(source, pos, 2, '~')) {
                val close = findClosingRun(source, pos + 2, '~', 2)
                if (close > pos + 2) {
                    flushPlain()
                    val inner = source.substring(pos + 2, close)
                    result += NoteInline.Strike(parseNoteInlines(inner, allowLinks, depth + 1))
                    pos = close + 2
                    continue
                }
            }
            repeat(run) { plain.append('~') }
            pos += run
            continue
        }

        if (ch == '*' || ch == '_') {
            val parsed = tryParseEmphasis(source, pos, ch, allowLinks, depth)
            if (parsed != null) {
                flushPlain()
                result += parsed.first
                pos = parsed.second
                continue
            }
            val run = countRun(source, pos, ch)
            repeat(run) { plain.append(ch) }
            pos += run
            continue
        }

        plain.append(ch)
        pos++
    }

    flushPlain()
    return result
}

private fun splitPlainTextLines(source: String): List<NoteInline> {
    val parts = source.split('\n')
    val result = mutableListOf<NoteInline>()
    parts.forEachIndexed { index, part ->
        if (part.isNotEmpty()) result += NoteInline.Text(part)
        if (index < parts.lastIndex) result += NoteInline.LineBreak
    }
    return result
}

private fun tryParseEmphasis(
    source: String,
    pos: Int,
    marker: Char,
    allowLinks: Boolean,
    depth: Int,
): Pair<NoteInline, Int>? {
    val run = countRun(source, pos, marker)
    if (run >= 3 && canOpenEmphasis(source, pos, 3, marker)) {
        val closeTriple = findClosingRun(source, pos + 3, marker, 3)
        if (closeTriple > pos + 3) {
            val inner = source.substring(pos + 3, closeTriple)
            val node = NoteInline.Bold(listOf(NoteInline.Italic(parseNoteInlines(inner, allowLinks, depth + 1))))
            return node to (closeTriple + 3)
        }
        // 处理 ***粗体**加斜体*：外层是单标记，内层紧接双标记。
        if (canOpenEmphasis(source, pos + 1, 2, marker)) {
            val innerClose = findClosingRun(source, pos + 3, marker, 2)
            if (innerClose > pos + 3) {
                val outerClose = findClosingRun(source, innerClose + 2, marker, 1)
                if (outerClose > innerClose + 2) {
                    val inner = source.substring(pos + 1, outerClose)
                    return NoteInline.Italic(parseNoteInlines(inner, allowLinks, depth + 1)) to (outerClose + 1)
                }
            }
        }
    }
    if (run >= 2 && canOpenEmphasis(source, pos, 2, marker)) {
        val closeDouble = findClosingRun(source, pos + 2, marker, 2)
        if (closeDouble > pos + 2) {
            val inner = source.substring(pos + 2, closeDouble)
            return NoteInline.Bold(parseNoteInlines(inner, allowLinks, depth + 1)) to (closeDouble + 2)
        }
    }
    if (run == 1 && canOpenEmphasis(source, pos, 1, marker)) {
        val closeSingle = findClosingRun(source, pos + 1, marker, 1)
        if (closeSingle > pos + 1) {
            val inner = source.substring(pos + 1, closeSingle)
            return NoteInline.Italic(parseNoteInlines(inner, allowLinks, depth + 1)) to (closeSingle + 1)
        }
    }
    return null
}

private fun canOpenEmphasis(source: String, pos: Int, count: Int, marker: Char): Boolean {
    val after = pos + count
    if (after >= source.length) return false
    val next = source[after]
    if (next.isWhitespace()) return false
    val prev = if (pos > 0) source[pos - 1] else null
    if (marker == '_' && prev != null && prev.isAsciiAlphaNumeric()) return false
    if (marker == '*' && count == 1 && prev != null && prev.isAsciiDigit() && next.isAsciiDigit()) return false
    return true
}

private fun canCloseEmphasis(source: String, pos: Int, count: Int, marker: Char): Boolean {
    if (pos <= 0) return false
    val prev = source[pos - 1]
    if (prev.isWhitespace()) return false
    val after = pos + count
    val next = if (after < source.length) source[after] else null
    if (marker == '_' && next != null && next.isAsciiAlphaNumeric()) return false
    if (marker == '*' && count == 1 && prev.isAsciiDigit() && next != null && next.isAsciiDigit()) return false
    return true
}

private fun findClosingRun(source: String, start: Int, marker: Char, count: Int): Int {
    var pos = start
    val length = source.length
    var nestedSingleOpen = false
    var nestedDoubleOpen = false

    while (pos < length) {
        val ch = source[pos]
        if (ch == '\\' && pos + 1 < length && source[pos + 1] in ASCII_PUNCTUATION) {
            pos += 2
            continue
        }
        if (ch == '`') {
            val ticks = countRun(source, pos, '`')
            val close = findClosingBackticks(source, pos + ticks, ticks)
            pos = if (close >= 0) close + ticks else pos + ticks
            continue
        }
        if (ch == '[') {
            val link = parseBracketLink(source, pos)
            if (link != null && isAllowedNoteUrl(link.url) && link.label.isNotEmpty()) {
                pos = link.nextPos
                continue
            }
        }
        if (ch == marker) {
            val run = countRun(source, pos, marker)
            if (marker == '~') {
                if (run == 2 && canCloseEmphasis(source, pos, 2, '~')) return pos
                pos += run
                continue
            }
            when (count) {
                3 -> if (run >= 3 && canCloseEmphasis(source, pos, 3, marker)) return pos
                2 -> {
                    if (run == 1) {
                        if (!nestedSingleOpen && canOpenEmphasis(source, pos, 1, marker)) {
                            nestedSingleOpen = true
                        } else if (nestedSingleOpen && canCloseEmphasis(source, pos, 1, marker)) {
                            nestedSingleOpen = false
                        }
                    } else if (run == 3 && nestedSingleOpen && canCloseEmphasis(source, pos + 1, 2, marker)) {
                        return pos + 1
                    } else if (run >= 2 && canCloseEmphasis(source, pos, 2, marker)) {
                        return pos
                    }
                }
                1 -> {
                    if (run == 2) {
                        if (!nestedDoubleOpen && canOpenEmphasis(source, pos, 2, marker)) {
                            nestedDoubleOpen = true
                        } else if (nestedDoubleOpen && canCloseEmphasis(source, pos, 2, marker)) {
                            nestedDoubleOpen = false
                        }
                    } else if (run == 3 && nestedDoubleOpen && canCloseEmphasis(source, pos + 2, 1, marker)) {
                        return pos + 2
                    } else if (run == 1 && canCloseEmphasis(source, pos, 1, marker)) {
                        return pos
                    }
                }
            }
            pos += run
            continue
        }
        pos++
    }
    return -1
}

private fun countRun(source: String, start: Int, ch: Char): Int {
    var cursor = start
    while (cursor < source.length && source[cursor] == ch) cursor++
    return cursor - start
}

private fun findClosingBackticks(source: String, start: Int, count: Int): Int {
    var pos = start
    while (pos < source.length) {
        if (source[pos] == '`') {
            val run = countRun(source, pos, '`')
            if (run == count) return pos
            pos += run
        } else {
            pos++
        }
    }
    return -1
}

private fun normalizeCodeSpan(raw: String): String {
    val singleLine = raw.replace('\n', ' ')
    return if (singleLine.length >= 2 && singleLine.first() == ' ' && singleLine.last() == ' ' && singleLine.any { it != ' ' }) {
        singleLine.substring(1, singleLine.length - 1)
    } else {
        singleLine
    }
}

private data class ParsedLink(val label: String, val url: String, val nextPos: Int)

private fun parseBracketLink(source: String, openBracket: Int): ParsedLink? {
    val length = source.length
    var pos = openBracket + 1
    var bracketDepth = 0
    while (pos < length) {
        val ch = source[pos]
        if (ch == '\\' && pos + 1 < length && source[pos + 1] in ASCII_PUNCTUATION) {
            pos += 2
            continue
        }
        if (ch == '`') {
            val ticks = countRun(source, pos, '`')
            val close = findClosingBackticks(source, pos + ticks, ticks)
            pos = if (close >= 0) close + ticks else pos + ticks
            continue
        }
        if (ch == '[') {
            bracketDepth++
        } else if (ch == ']') {
            if (bracketDepth == 0) break
            bracketDepth--
        }
        pos++
    }
    if (pos >= length || source[pos] != ']') return null
    val label = source.substring(openBracket + 1, pos)
    val openParen = pos + 1
    if (openParen >= length || source[openParen] != '(') return null

    var cursor = skipHorizontalSpace(source, openParen + 1)
    if (cursor >= length) return null

    val url: String
    if (source[cursor] == '<') {
        val endAngle = source.indexOf('>', cursor + 1)
        if (endAngle < 0) return null
        url = source.substring(cursor + 1, endAngle)
        if (url.any { it == '<' || it == '\n' }) return null
        cursor = endAngle + 1
    } else {
        val urlStart = cursor
        var parenDepth = 0
        while (cursor < length) {
            val c = source[cursor]
            if (c.isWhitespace() || c.code < 0x20) break
            if (c == '(') {
                parenDepth++
            } else if (c == ')') {
                if (parenDepth == 0) break
                parenDepth--
            }
            cursor++
        }
        url = source.substring(urlStart, cursor)
    }

    cursor = skipHorizontalSpace(source, cursor)
    if (cursor < length && (source[cursor] == '"' || source[cursor] == '\'' || source[cursor] == '(')) {
        val closeQuote = if (source[cursor] == '(') ')' else source[cursor]
        cursor++
        while (cursor < length && source[cursor] != closeQuote) {
            if (source[cursor] == '\\' && cursor + 1 < length) cursor += 2 else cursor++
        }
        if (cursor >= length) return null
        cursor = skipHorizontalSpace(source, cursor + 1)
    }

    if (cursor >= length || source[cursor] != ')') return null
    return ParsedLink(label, url.trim(), cursor + 1)
}

private fun parseAngleAutolink(source: String, start: Int): Pair<String, Int>? {
    val close = source.indexOf('>', start + 1)
    if (close < 0) return null
    val candidate = source.substring(start + 1, close)
    if (candidate.any { it.isWhitespace() || it == '<' } || !isAllowedNoteUrl(candidate)) return null
    return candidate to (close + 1)
}

private fun canStartBareUrl(source: String, pos: Int): Boolean {
    if (pos == 0) return true
    val prev = source[pos - 1]
    return !prev.isAsciiAlphaNumeric() && prev !in "/.-_"
}

private fun parseBareUrl(source: String, start: Int): Pair<String, Int>? {
    var cursor = start
    var openParens = 0
    while (cursor < source.length) {
        val ch = source[cursor]
        if (ch.isWhitespace() || ch.code > 0x7E || ch in "<>\"'") break
        if (ch == '(') openParens++
        if (ch == ')') {
            if (openParens == 0) break
            openParens--
        }
        cursor++
    }
    var end = cursor
    while (end > start && source[end - 1] in ".,;:!?]") {
        end--
    }
    val url = source.substring(start, end)
    return if (isAllowedNoteUrl(url)) url to end else null
}

private fun skipHorizontalSpace(source: String, start: Int): Int {
    var cursor = start
    while (cursor < source.length && (source[cursor] == ' ' || source[cursor] == '\t')) cursor++
    return cursor
}

internal fun isAllowedNoteUrl(url: String): Boolean {
    if (!url.startsWith("https://", ignoreCase = true)) return false
    val rest = url.substring("https://".length)
    val host = rest.takeWhile { it != '/' && it != '?' && it != '#' }
    return host.isNotEmpty() && host.none { it.isWhitespace() }
}

private fun Char.isAsciiAlphaNumeric(): Boolean =
    (this in 'a'..'z') || (this in 'A'..'Z') || (this in '0'..'9')

private fun Char.isAsciiDigit(): Boolean = this in '0'..'9'

private data class InlineStyleState(
    val inLink: Boolean = false,
    val strike: Boolean = false,
)

internal fun buildNoteAnnotatedString(
    inlines: List<NoteInline>,
    colors: NoteTextColors,
    openUrl: (String) -> Unit,
): AnnotatedString = buildAnnotatedString {
    appendNoteInlines(inlines, colors, InlineStyleState(), openUrl)
}

private fun AnnotatedString.Builder.appendNoteInlines(
    inlines: List<NoteInline>,
    colors: NoteTextColors,
    state: InlineStyleState,
    openUrl: (String) -> Unit,
) {
    for (inline in inlines) {
        when (inline) {
            is NoteInline.Text -> append(inline.text)
            NoteInline.LineBreak -> append('\n')
            is NoteInline.Bold -> withStyle(
                SpanStyle(
                    fontWeight = FontWeight.Bold,
                    color = if (state.inLink) Color.Unspecified else colors.strong,
                ),
            ) {
                appendNoteInlines(inline.children, colors, state, openUrl)
            }
            is NoteInline.Italic -> withStyle(SpanStyle(fontStyle = FontStyle.Italic)) {
                appendNoteInlines(inline.children, colors, state, openUrl)
            }
            is NoteInline.Strike -> {
                val decoration = if (state.inLink) {
                    TextDecoration.combine(listOf(TextDecoration.Underline, TextDecoration.LineThrough))
                } else {
                    TextDecoration.LineThrough
                }
                withStyle(SpanStyle(textDecoration = decoration)) {
                    appendNoteInlines(inline.children, colors, state.copy(strike = true), openUrl)
                }
            }
            is NoteInline.Code -> withStyle(
                SpanStyle(
                    fontFamily = FontFamily.Monospace,
                    color = if (state.inLink) Color.Unspecified else colors.codeText,
                    background = colors.codeBackground,
                ),
            ) {
                append(inline.code)
            }
            is NoteInline.Link -> {
                val decoration = if (state.strike) {
                    TextDecoration.combine(listOf(TextDecoration.Underline, TextDecoration.LineThrough))
                } else {
                    TextDecoration.Underline
                }
                val linkStyle = SpanStyle(color = colors.link, textDecoration = decoration)
                withLink(LinkAnnotation.Url(inline.url, TextLinkStyles(style = linkStyle)) { openUrl(inline.url) }) {
                    appendNoteInlines(inline.children, colors, state.copy(inLink = true), openUrl)
                }
            }
        }
    }
}
