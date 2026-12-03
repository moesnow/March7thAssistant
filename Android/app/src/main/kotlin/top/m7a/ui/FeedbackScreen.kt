package top.m7a.ui

import android.graphics.BitmapFactory
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.PaddingValues
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.heightIn
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.produceState
import androidx.compose.runtime.remember
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import top.m7a.FeedbackFrame
import top.m7a.R
import top.m7a.RunRecord
import top.m7a.StepStatus
import top.m7a.TaskState
import java.io.File
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

private val startedFormat = DateTimeFormatter.ofPattern("M月d日 HH:mm", Locale.CHINA)
private val frameFormat = DateTimeFormatter.ofPattern("HH:mm:ss", Locale.ROOT)

private fun Long.format(pattern: DateTimeFormatter): String = Instant.ofEpochMilli(this).atZone(ZoneId.systemDefault()).format(pattern)

/** 把最近一轮的记录打成反馈文件，交给用户自己分享或保存。 */
@Composable
internal fun FeedbackScreen(
    state: TaskState,
    record: RunRecord?,
    hasLogs: Boolean,
    loadFrames: () -> List<FeedbackFrame>,
    packing: Boolean,
    actions: AppActions,
    navigator: Navigator,
) {
    val frames by produceState(emptyList<FeedbackFrame>(), record?.id, record?.finishedAt) {
        value = withContext(Dispatchers.IO) { runCatching(loadFrames).getOrDefault(emptyList()) }
    }
    var includeFrames by rememberSaveable { mutableStateOf(true) }
    var opened by remember { mutableStateOf<FeedbackFrame?>(null) }
    val ready = !state.busy && (record != null || hasLogs)
    Column(Modifier.fillMaxSize()) {
        SubPageBar(tr(R.string.feedback_title), navigator.back)
        Column(
            Modifier.weight(1f).verticalScroll(rememberScrollState()).padding(start = 16.dp, end = 16.dp, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            BodyText(tr(R.string.feedback_intro), Modifier.padding(horizontal = 4.dp))
            when {
                state.busy -> Notice(tr(R.string.feedback_busy), tone = Tone.WARNING, icon = M7Icons.Hourglass)
                !ready -> Notice(tr(R.string.feedback_empty))
            }
            if (record != null) {
                SectionLabel(tr(R.string.feedback_run))
                RunCard(record, state.busy)
            }

            SectionLabel(tr(R.string.feedback_contents))
            PanelCard(padding = PaddingValues(0.dp)) {
                SettingRow(tr(R.string.feedback_logs), icon = M7Icons.Logs, summary = tr(R.string.feedback_logs_detail))
                RowDivider()
                SettingRow(
                    tr(R.string.feedback_device), icon = M7Icons.Phone,
                    summary = record?.environment ?: tr(R.string.feedback_device_detail),
                )
                RowDivider()
                if (frames.isEmpty()) {
                    SettingRow(
                        tr(R.string.feedback_frames_none), icon = M7Icons.Display, iconTone = Tone.NEUTRAL,
                        summary = tr(R.string.feedback_frames_none_detail),
                    )
                } else {
                    SwitchRow(
                        tr(R.string.feedback_frames, frames.size), includeFrames, { includeFrames = it },
                        icon = M7Icons.Display, summary = tr(R.string.feedback_frames_detail),
                    )
                    Row(
                        Modifier.fillMaxWidth().horizontalScroll(rememberScrollState())
                            .padding(start = 16.dp, end = 16.dp, bottom = 16.dp),
                        horizontalArrangement = Arrangement.spacedBy(10.dp),
                    ) {
                        for (frame in frames) FrameThumbnail(frame, dimmed = !includeFrames) { opened = frame }
                    }
                    val unchecked = frames.count { !it.ocr }
                    if (unchecked > 0 && includeFrames) {
                        Notice(
                            tr(R.string.feedback_frames_unchecked, unchecked),
                            Modifier.padding(start = 16.dp, end = 16.dp, bottom = 16.dp),
                            tone = Tone.WARNING, icon = M7Icons.Warning,
                        )
                    }
                }
            }
            Notice(tr(R.string.feedback_privacy), icon = M7Icons.Shield)

            Spacer(Modifier.height(4.dp))
            BigActionButton(
                tr(R.string.feedback_share), { actions.shareFeedback(includeFrames && frames.isNotEmpty()) },
                icon = M7Icons.Share, enabled = ready && !packing, loading = packing,
            )
            OutlinedButton(
                { actions.saveFeedback(includeFrames && frames.isNotEmpty()) },
                Modifier.fillMaxWidth().heightIn(min = 48.dp), enabled = ready && !packing,
            ) {
                Icon(M7Icons.Download, null, Modifier.size(18.dp))
                Spacer(Modifier.width(6.dp))
                Text(tr(R.string.feedback_save))
            }
            BodyText(tr(R.string.feedback_where), Modifier.padding(horizontal = 4.dp))
        }
    }
    opened?.let { frame -> FrameDialog(frame) { opened = null } }
}

@Composable
private fun RunCard(record: RunRecord, busy: Boolean) {
    val failed = record.result != null && record.result != "success" && record.result != "stopped"
    val (label, tone) = when {
        record.result == null && busy -> R.string.pill_running to Tone.ACTIVE
        record.result == null -> R.string.feedback_run_unfinished to Tone.WARNING
        record.result == "success" -> R.string.pill_done to Tone.SUCCESS
        record.result == "stopped" -> R.string.pill_stopped to Tone.NEUTRAL
        record.result == "task_failed" && record.steps.any { it.status == StepStatus.DONE } -> R.string.pill_partial to Tone.WARNING
        else -> R.string.pill_failed to Tone.ERROR
    }
    PanelCard {
        Row(verticalAlignment = Alignment.CenterVertically) {
            IconBadge(record.task.icon)
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                Text(tr(record.task.title), style = MaterialTheme.typography.titleMedium)
                Text(
                    tr(R.string.feedback_run_started, record.startedAt.format(startedFormat)),
                    style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
                )
            }
            StatusPill(tr(label), tone)
        }
        val error = errorInfo(record.result.takeIf { failed }, client = record.client)
        if (error != null) {
            Text(
                tr(error.title), Modifier.padding(top = 10.dp),
                style = MaterialTheme.typography.bodyMedium, color = MaterialTheme.colorScheme.error,
            )
        }
    }
}

private fun decodeFrame(file: File, sample: Int): ImageBitmap? = runCatching {
    BitmapFactory.decodeFile(file.path, BitmapFactory.Options().apply { inSampleSize = sample })?.asImageBitmap()
}.getOrNull()

@Composable
private fun FrameThumbnail(frame: FeedbackFrame, dimmed: Boolean, onOpen: () -> Unit) {
    val bitmap by produceState<ImageBitmap?>(null, frame.file) {
        value = withContext(Dispatchers.IO) { decodeFrame(frame.file, 4) }
    }
    val scheme = MaterialTheme.colorScheme
    Column(Modifier.width(168.dp)) {
        Box(
            Modifier.fillMaxWidth().aspectRatio(16f / 9f).clip(MaterialTheme.shapes.medium)
                .background(scheme.surfaceContainerHigh)
                .clickable(role = Role.Button, onClickLabel = tr(R.string.feedback_frame_open), onClick = onOpen),
        ) {
            bitmap?.let {
                Image(
                    it, frame.message, Modifier.fillMaxSize(), contentScale = ContentScale.Crop,
                    alpha = if (dimmed) 0.4f else 1f,
                )
            }
        }
        Text(
            frameCaption(frame), Modifier.padding(top = 4.dp),
            style = MaterialTheme.typography.labelSmall, color = scheme.onSurfaceVariant,
            maxLines = 2, overflow = TextOverflow.Ellipsis,
        )
    }
}

private fun frameCaption(frame: FeedbackFrame): String {
    val time = (frame.frameTime ?: frame.errorTime)?.format(frameFormat)
    return listOfNotNull(time, frame.message.takeIf { it.isNotBlank() }).joinToString(" · ")
}

@Composable
private fun FrameDialog(frame: FeedbackFrame, onDismiss: () -> Unit) {
    val bitmap by produceState<ImageBitmap?>(null, frame.file) {
        value = withContext(Dispatchers.IO) { decodeFrame(frame.file, 1) }
    }
    Dialog(onDismiss, DialogProperties(usePlatformDefaultWidth = false)) {
        Surface(Modifier.fillMaxWidth().padding(12.dp), shape = MaterialTheme.shapes.large) {
            Column(Modifier.padding(12.dp)) {
                Box(Modifier.fillMaxWidth().aspectRatio(16f / 9f).clip(MaterialTheme.shapes.medium)) {
                    bitmap?.let { Image(it, frame.message, Modifier.fillMaxSize(), contentScale = ContentScale.Fit) }
                }
                Text(frameCaption(frame), Modifier.padding(top = 10.dp), style = MaterialTheme.typography.bodyMedium)
                if (!frame.ocr) {
                    Text(
                        tr(R.string.feedback_frame_partial), Modifier.padding(top = 4.dp),
                        style = MaterialTheme.typography.bodySmall, color = LocalBrand.current.warning,
                    )
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                    TextButton(onDismiss) { Text(tr(R.string.done)) }
                }
            }
        }
    }
}
