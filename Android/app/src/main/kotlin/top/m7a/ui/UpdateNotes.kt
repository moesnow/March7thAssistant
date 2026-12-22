package top.m7a.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.FlowRow
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.widthIn
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.LinearProgressIndicator
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableIntStateOf
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.heading
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.CancellationException
import top.m7a.R

internal fun updateHistoryNotice(loadHistory: Boolean, history: UpdateHistory?, loadFailed: Boolean) = when {
    loadFailed -> NoticeEvent.FAILED to R.string.update_notes_failed
    history?.partial == true -> NoticeEvent.PARTIAL to R.string.update_notes_partial
    loadHistory && history == null -> NoticeEvent.IN_PROGRESS to R.string.update_notes_loading
    else -> null
}

@Composable
internal fun UpdateNotes(
    release: UpdateRelease,
    installedVersion: String,
    includePrerelease: Boolean,
    loadHistory: Boolean,
    updater: AppUpdater,
    openUrl: (String) -> Unit,
) {
    val scheme = MaterialTheme.colorScheme
    var history by remember(installedVersion, release, includePrerelease, updater) { mutableStateOf<UpdateHistory?>(null) }
    var loadFailed by remember(installedVersion, release, includePrerelease, updater) { mutableStateOf(false) }
    var visibleCount by rememberSaveable(installedVersion, release.version) { mutableIntStateOf(10) }
    val latest = remember(release) { listOf(VersionNote(release.version, cleanUpdateNote(release.notes))) }
    val sections = history?.sections ?: latest

    LaunchedEffect(installedVersion, release, includePrerelease, loadHistory, updater) {
        if (!loadHistory) return@LaunchedEffect
        try {
            history = updater.loadHistory(installedVersion, release, includePrerelease)
        } catch (error: CancellationException) {
            throw error
        } catch (_: Exception) {
            loadFailed = true
        }
    }

    Column(verticalArrangement = Arrangement.spacedBy(12.dp)) {
        FlowRow(
            Modifier.fillMaxWidth().padding(start = 4.dp),
            horizontalArrangement = Arrangement.SpaceBetween,
        ) {
            Text(
                tr(R.string.update_notes), Modifier.align(Alignment.CenterVertically).semantics { heading() },
                style = MaterialTheme.typography.titleMedium,
            )
            if (loadHistory) {
                TextButton(onClick = { openUrl(changelogUrl(release.version)) }) {
                    Text(tr(R.string.update_notes_full))
                }
            }
        }
        val status = updateHistoryNotice(loadHistory, history, loadFailed)
        if (status != null) {
            Column(
                Modifier.fillMaxWidth().padding(horizontal = 4.dp).semantics { liveRegion = LiveRegionMode.Polite },
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                val (event, message) = status
                if (event == NoticeEvent.IN_PROGRESS) LinearProgressIndicator(Modifier.fillMaxWidth())
                Notice(event.level, tr(message))
            }
        }
        for ((index, section) in sections.take(visibleCount).withIndex()) {
            PanelCard {
                Row(
                    Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(12.dp),
                    verticalAlignment = Alignment.CenterVertically,
                ) {
                    Text(
                        section.version, Modifier.weight(1f).semantics { heading() },
                        style = MaterialTheme.typography.titleMedium, color = scheme.primary,
                    )
                    if (index == 0) release.publishedOn?.let {
                        Text(it.toString(), style = MaterialTheme.typography.labelMedium, color = scheme.onSurfaceVariant)
                    }
                }
                val blocks = remember(section.markdown) { parseUpdateNoteMarkdown(section.markdown) }
                if (blocks.isNotEmpty()) {
                    NoteBlocks(blocks, openUrl, modifier = Modifier.padding(top = 10.dp))
                }
            }
        }
        if (sections.size > visibleCount) {
            TextButton(onClick = { visibleCount += 10 }, modifier = Modifier.align(Alignment.CenterHorizontally)) {
                Text(tr(R.string.update_notes_more, sections.size - visibleCount))
            }
        }
    }
}

@Composable
private fun NoteBlocks(
    blocks: List<NoteBlock>,
    openUrl: (String) -> Unit,
    modifier: Modifier = Modifier,
    nested: Boolean = false,
    bodyColor: Color = MaterialTheme.colorScheme.onSurfaceVariant,
    textColors: NoteTextColors? = null,
) {
    val scheme = MaterialTheme.colorScheme
    Column(modifier.fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(if (nested) 6.dp else 8.dp)) {
        blocks.forEachIndexed { index, block ->
            when (block) {
                is NoteBlock.Heading -> {
                    val topPadding = if (index > 0) (if (block.level <= 3) 4.dp else 2.dp) else 0.dp
                    val style = if (block.level <= 2) MaterialTheme.typography.titleMedium else MaterialTheme.typography.titleSmall
                    val color = textColors?.strong ?: if (block.level <= 3) scheme.onSurface else scheme.onSurfaceVariant
                    NoteRichText(
                        block.inlines, openUrl, style, color,
                        colorsOverride = textColors,
                        modifier = Modifier.padding(top = topPadding).semantics { heading() },
                    )
                }
                is NoteBlock.Paragraph -> NoteRichText(
                    block.inlines, openUrl, MaterialTheme.typography.bodyMedium, bodyColor,
                    colorsOverride = textColors,
                )
                NoteBlock.Divider -> HorizontalDivider(Modifier.padding(vertical = 4.dp), color = scheme.outlineVariant)
                is NoteBlock.BulletList -> Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    for (item in block.items) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(10.dp)) {
                            val marker = Modifier.padding(top = 8.dp).size(5.dp)
                            val dotColor = textColors?.link ?: scheme.primary
                            if (nested) {
                                Box(marker.border(1.2.dp, dotColor, CircleShape))
                            } else {
                                Box(marker.background(dotColor, CircleShape))
                            }
                            NoteListItemContent(item, openUrl, bodyColor, textColors, Modifier.weight(1f))
                        }
                    }
                }
                is NoteBlock.OrderedList -> Column(verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    for (item in block.items) {
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                            Text(
                                "${item.number ?: 1}.",
                                Modifier.widthIn(min = 20.dp),
                                style = MaterialTheme.typography.bodyMedium.copy(fontWeight = FontWeight.Medium),
                                color = textColors?.link ?: scheme.primary,
                            )
                            NoteListItemContent(item, openUrl, bodyColor, textColors, Modifier.weight(1f))
                        }
                    }
                }
                is NoteBlock.Quote -> {
                    val barColor = (textColors?.link ?: scheme.primary).copy(alpha = 0.45f)
                    Box(
                        Modifier
                            .fillMaxWidth()
                            .drawBehind {
                                val width = 3.dp.toPx()
                                val inset = 2.dp.toPx()
                                drawRoundRect(
                                    color = barColor,
                                    topLeft = Offset(0f, inset),
                                    size = Size(width, (size.height - inset * 2).coerceAtLeast(0f)),
                                    cornerRadius = CornerRadius(width / 2f),
                                )
                            }
                            .padding(start = 12.dp, top = 2.dp, bottom = 2.dp),
                    ) {
                        NoteBlocks(block.blocks, openUrl, nested = true, bodyColor = bodyColor, textColors = textColors)
                    }
                }
                is NoteBlock.Alert -> {
                    val (tone, icon) = when (block.kind) {
                        NoteAlertKind.NOTE -> Tone.NEUTRAL to M7Icons.Info
                        NoteAlertKind.TIP -> Tone.SUCCESS to M7Icons.CheckCircle
                        NoteAlertKind.IMPORTANT -> Tone.ACTIVE to M7Icons.Info
                        NoteAlertKind.WARNING -> Tone.WARNING to M7Icons.Warning
                        NoteAlertKind.CAUTION -> Tone.ERROR to M7Icons.Error
                    }
                    NoticeContainer(tone = tone, icon = icon) { colors ->
                        val alertColors = remember(tone, colors.content, scheme.primary) {
                            NoteTextColors(
                                link = if (tone == Tone.NEUTRAL) scheme.primary else colors.content,
                                strong = colors.content,
                                codeText = colors.content,
                                codeBackground = colors.content.copy(alpha = 0.12f),
                            )
                        }
                        NoteBlocks(
                            block.blocks,
                            openUrl,
                            modifier = Modifier.weight(1f),
                            nested = true,
                            bodyColor = colors.content,
                            textColors = alertColors,
                        )
                    }
                }
                is NoteBlock.CodeBlock -> Box(
                    Modifier
                        .fillMaxWidth()
                        .clip(MaterialTheme.shapes.small)
                        .background(scheme.surfaceContainerHigh)
                        .horizontalScroll(rememberScrollState())
                        .padding(horizontal = 12.dp, vertical = 10.dp),
                ) {
                    Text(
                        block.code,
                        style = MaterialTheme.typography.bodySmall.copy(fontFamily = FontFamily.Monospace),
                        color = scheme.onSurface,
                    )
                }
            }
        }
    }
}

@Composable
private fun NoteListItemContent(
    item: NoteListItem,
    openUrl: (String) -> Unit,
    bodyColor: Color,
    textColors: NoteTextColors?,
    modifier: Modifier = Modifier,
) {
    Column(modifier, verticalArrangement = Arrangement.spacedBy(6.dp)) {
        if (item.inlines.isNotEmpty()) {
            NoteRichText(item.inlines, openUrl, MaterialTheme.typography.bodyMedium, bodyColor, colorsOverride = textColors)
        }
        if (item.children.isNotEmpty()) {
            NoteBlocks(item.children, openUrl, nested = true, bodyColor = bodyColor, textColors = textColors)
        }
    }
}

@Composable
private fun NoteRichText(
    inlines: List<NoteInline>,
    openUrl: (String) -> Unit,
    style: TextStyle,
    color: Color,
    modifier: Modifier = Modifier,
    colorsOverride: NoteTextColors? = null,
) {
    val scheme = MaterialTheme.colorScheme
    val colors = colorsOverride ?: remember(scheme.primary, scheme.onSurface, scheme.surfaceContainerHigh) {
        NoteTextColors(
            link = scheme.primary,
            strong = scheme.onSurface,
            codeText = scheme.onSurface,
            codeBackground = scheme.surfaceContainerHigh,
        )
    }
    val text = remember(inlines, colors, openUrl) { buildNoteAnnotatedString(inlines, colors, openUrl) }
    Text(text, modifier = modifier, style = style, color = color)
}
