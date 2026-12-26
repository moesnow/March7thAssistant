package top.m7a.ui

import android.graphics.BitmapFactory
import androidx.annotation.StringRes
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
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.layout.width
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.text.selection.SelectionContainer
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Icon
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Surface
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.getValue
import androidx.compose.runtime.key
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
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import top.m7a.FeedbackAttachments
import top.m7a.FeedbackFiles
import top.m7a.FeedbackFrame
import top.m7a.FeedbackFrameStatus
import top.m7a.PendingReport
import top.m7a.R
import top.m7a.REPORT_NOTE_LIMIT
import top.m7a.ReportEntry
import top.m7a.ReportProblem
import top.m7a.ReportState
import top.m7a.RunMode
import top.m7a.RunRecord
import top.m7a.TaskState
import top.m7a.reportFrameParts
import java.io.File
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlin.math.ceil

private val startedFormat = DateTimeFormatter.ofPattern("M月d日 HH:mm", Locale.CHINA)
private val frameFormat = DateTimeFormatter.ofPattern("HH:mm:ss", Locale.ROOT)

private fun Long.format(pattern: DateTimeFormatter): String = Instant.ofEpochMilli(this).atZone(ZoneId.systemDefault()).format(pattern)

/** 没有预览时不能附图，但只有主动关闭开关才表示用户不需要截图。 */
internal class FeedbackFrameSelection(private val selected: Boolean, private val hasPreview: Boolean) {
    val withFrames = selected && hasPreview

    // 系统文件选择器返回时 Activity 可能已重建，不能根据返回时的文件反推当时的选择。
    fun savedState() = booleanArrayOf(selected, hasPreview)

    companion object {
        fun restore(state: BooleanArray?) = if (state?.size == 2) {
            FeedbackFrameSelection(selected = state[0], hasPreview = state[1])
        } else {
            FeedbackFrameSelection(selected = true, hasPreview = false)
        }
    }

    fun missingFromPackage(status: FeedbackFrameStatus): Boolean {
        if (!selected) return false
        return when (status) {
            FeedbackFrameStatus.NONE -> withFrames // 有过预览，但打包前索引已消失
            FeedbackFrameStatus.AVAILABLE -> !withFrames // 预览尚未就绪，打包不会附图
            FeedbackFrameStatus.PARTIAL, FeedbackFrameStatus.UNAVAILABLE -> true
        }
    }
}

/** 在 I/O 线程一次读完附件索引和上传限制，再允许提交这一轮。 */
internal class FeedbackPreview(val attachments: FeedbackAttachments, allow1080p: Boolean = false) {
    val uploadLimited = reportFrameParts(attachments.frames, allow1080p = allow1080p).size < attachments.frames.size

    fun showRetryNotice(pending: PendingReport?, record: String, selection: FeedbackFrameSelection, note: String) =
        selection.withFrames && (attachments.status == FeedbackFrameStatus.PARTIAL || uploadLimited) &&
            pending?.matches(record, selection.withFrames, note.trim(), System.currentTimeMillis()) == true
}

/** 由系统文件选择器、分享面板和剪贴板回调产生的提示。 */
internal enum class FeedbackNotice(val level: NoticeLevel, @param:StringRes val text: Int) {
    CANCELED(NoticeEvent.USER_STOPPED.level, R.string.feedback_save_canceled),
    SAVED(NoticeEvent.COMPLETED.level, R.string.feedback_saved),
    SAVED_PARTIAL(NoticeEvent.PARTIAL.level, R.string.feedback_saved_partial),
    SAVE_FAILED(NoticeEvent.FAILED.level, R.string.feedback_save_failed),
    PICKER_FAILED(NoticeEvent.FAILED.level, R.string.feedback_picker_failed),
    PACKED_PARTIAL(NoticeEvent.PARTIAL.level, R.string.feedback_pack_partial),
    SHARE_FAILED(NoticeEvent.FAILED.level, R.string.feedback_failed),
    COPIED(NoticeEvent.COMPLETED.level, R.string.feedback_code_copied),
    COPY_FAILED(NoticeEvent.FAILED.level, R.string.feedback_code_copy_failed);

    companion object {
        // 打开分享面板只确认打包完成，无法确认分享结果。
        fun packed(missingFrames: Boolean) = PACKED_PARTIAL.takeIf { missingFrames }

        fun saved(result: Result<Boolean>) = result.fold(
            onSuccess = { missingFrames -> if (missingFrames) SAVED_PARTIAL else SAVED },
            onFailure = { SAVE_FAILED },
        )

        fun copied(success: Boolean, sdk: Int) = when {
            !success -> COPY_FAILED
            sdk >= 33 -> null // Android 13 起由系统提示复制成功。
            else -> COPIED
        }
    }
}

/** 把最近一轮发给开发者：一键上报换一个编号，也可以打成文件自己分享或保存。 */
@Composable
internal fun FeedbackScreen(
    state: TaskState,
    record: RunRecord?,
    hasLogs: Boolean,
    loadFrames: () -> FeedbackAttachments,
    packing: Boolean,
    report: ReportState,
    history: List<ReportEntry>,
    actions: AppActions,
    navigator: Navigator,
) {
    val files = record?.feedbackFiles ?: FeedbackFiles.READY
    val ready = !state.busy && files == FeedbackFiles.READY && (record != null || hasLogs)
    val allow1080p = (record?.runMode ?: state.config.runMode) == RunMode.WEBVIEW_CLOUD
    // 缩略图和缺图提示读取同一份索引，换轮时一起清空。
    val preview by key(record?.id, record?.finishedAt, ready, allow1080p) {
        produceState<FeedbackPreview?>(null) {
            if (ready) value = withContext(Dispatchers.IO) {
                runCatching { FeedbackPreview(loadFrames(), allow1080p = allow1080p) }.getOrElse {
                    FeedbackPreview(FeedbackAttachments(unavailable = true), allow1080p = allow1080p)
                }
            }
        }
    }
    val attachments = preview?.attachments
    val frames = attachments?.frames.orEmpty()
    val frameStatus = attachments?.status
    var includeFrames by rememberSaveable { mutableStateOf(true) }
    var note by rememberSaveable(record?.id) { mutableStateOf("") }
    var opened by remember(record?.id) { mutableStateOf<FeedbackFrame?>(null) }
    // 同一轮只报一次，报过的直接显示编号。
    val sentCode = record?.let { run -> history.firstOrNull { it.record == run.id }?.code }
    val sending = (report as? ReportState.Sending)?.takeIf { it.record == record?.id }
    val failed = (report as? ReportState.Failed)?.takeIf { it.record == record?.id }
    val pending = remember(record?.id, failed) { actions.pendingReport() }
    val selection = FeedbackFrameSelection(includeFrames, frames.isNotEmpty())
    val canReport = ready && record != null && sentCode == null
    Column(Modifier.fillMaxSize()) {
        SubPageBar(tr(R.string.feedback_title), navigator.back)
        Column(
            Modifier.weight(1f).imePadding().verticalScroll(rememberScrollState())
                .padding(start = 16.dp, end = 16.dp, bottom = 24.dp),
            verticalArrangement = Arrangement.spacedBy(12.dp),
        ) {
            BodyText(tr(R.string.feedback_intro), Modifier.padding(horizontal = 4.dp))
            when {
                state.runActive -> Notice(tr(R.string.feedback_busy), tone = NoticeEvent.IN_PROGRESS.level.tone, icon = M7Icons.Hourglass)
                state.busy -> Notice(state.service.noticeLevel, tr(R.string.service_recovering_detail))
                files == FeedbackFiles.PREPARING -> Notice(tr(R.string.feedback_preparing))
                files == FeedbackFiles.UNAVAILABLE -> Notice(NoticeEvent.FAILED.level, tr(R.string.feedback_unavailable))
                !ready -> Notice(tr(R.string.feedback_empty))
                record == null -> Notice(NoticeEvent.DEGRADED.level, tr(R.string.feedback_old_logs))
            }
            if (record != null) {
                SectionLabel(tr(if (state.runTask == null) R.string.feedback_unmatched_run else R.string.feedback_run))
                RunCard(record, state.runActive, sentCode, actions.copyReportCode)
            }

            SectionLabel(tr(R.string.feedback_contents))
            PanelCard(padding = PaddingValues(0.dp)) {
                SettingRow(tr(R.string.feedback_logs), icon = M7Icons.Logs, summary = tr(R.string.feedback_logs_detail))
                RowDivider()
                SettingRow(
                    tr(R.string.feedback_device), icon = M7Icons.Phone,
                    summary = record?.environment?.takeIf { it.isNotEmpty() } ?: tr(R.string.feedback_device_detail),
                )
                RowDivider()
                if (ready && attachments == null) {
                    Notice(NoticeEvent.IN_PROGRESS.level, tr(R.string.feedback_frames_loading), Modifier.padding(16.dp))
                } else if (frames.isEmpty() && frameStatus == FeedbackFrameStatus.NONE) {
                    SettingRow(
                        tr(R.string.feedback_frames_none), icon = M7Icons.Display, iconTone = NoticeLevel.INFO.tone,
                        summary = tr(R.string.feedback_frames_none_detail),
                    )
                } else if (frames.isNotEmpty()) {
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
                            NoticeEvent.DEGRADED.level, tr(R.string.feedback_frames_unchecked, unchecked),
                            Modifier.padding(start = 16.dp, end = 16.dp, bottom = 16.dp),
                        )
                    }
                    if (preview?.uploadLimited == true && includeFrames && canReport) {
                        Notice(
                            NoticeEvent.DEGRADED.level, tr(R.string.feedback_frames_upload_limited),
                            Modifier.padding(start = 16.dp, end = 16.dp, bottom = 16.dp),
                        )
                    }
                }
                if (ready && includeFrames && (frameStatus == FeedbackFrameStatus.PARTIAL || frameStatus == FeedbackFrameStatus.UNAVAILABLE)) {
                    Notice(
                        NoticeEvent.DEGRADED.level,
                        tr(if (frameStatus == FeedbackFrameStatus.UNAVAILABLE) R.string.feedback_frames_unavailable else R.string.feedback_frames_partial),
                        Modifier.padding(horizontal = 16.dp).padding(bottom = 16.dp, top = if (frames.isEmpty()) 16.dp else 0.dp),
                    )
                }
                RowDivider()
                OutlinedTextField(
                    note, { note = it.take(REPORT_NOTE_LIMIT) },
                    Modifier.fillMaxWidth().padding(start = 16.dp, end = 16.dp, top = 12.dp, bottom = 8.dp),
                    enabled = sentCode == null && sending == null,
                    label = { Text(tr(R.string.feedback_note)) },
                    placeholder = { Text(tr(R.string.feedback_note_hint)) },
                    supportingText = {
                        Text(
                            tr(R.string.feedback_note_count, note.length, REPORT_NOTE_LIMIT),
                            Modifier.fillMaxWidth(), textAlign = TextAlign.End,
                        )
                    },
                    minLines = 3, maxLines = 6,
                )
            }
            Notice(tr(R.string.feedback_privacy), tone = NoticeLevel.INFO.tone, icon = M7Icons.Shield)
            if (canReport && sending == null && preview?.showRetryNotice(pending, record.id, selection, note) == true) {
                Notice(NoticeEvent.DEGRADED.level, tr(R.string.feedback_frames_retry))
            }
            if (failed != null) Notice(NoticeEvent.FAILED.level, failureText(failed))

            Spacer(Modifier.height(4.dp))
            BigActionButton(
                when {
                    sending != null && sending.total > 0 -> tr(R.string.feedback_uploading_progress, sending.done + 1, sending.total)
                    sending != null -> tr(R.string.feedback_uploading)
                    sentCode != null -> tr(R.string.feedback_uploaded)
                    failed != null -> tr(R.string.feedback_retry)
                    else -> tr(R.string.feedback_upload)
                },
                { actions.uploadReport(selection.withFrames, note) },
                icon = if (sentCode != null) NoticeEvent.COMPLETED.level.icon else M7Icons.Upload,
                enabled = canReport && preview != null && report !is ReportState.Sending && !packing,
                loading = sending != null,
            )
            Row(horizontalArrangement = Arrangement.spacedBy(12.dp)) {
                OutlinedButton(
                    { actions.shareFeedback(selection) }, Modifier.weight(1f).heightIn(min = 48.dp), enabled = ready && !packing,
                ) {
                    Icon(M7Icons.Share, null, Modifier.size(18.dp))
                    Spacer(Modifier.width(6.dp))
                    Text(tr(R.string.feedback_share), maxLines = 1)
                }
                OutlinedButton(
                    { actions.saveFeedback(selection) }, Modifier.weight(1f).heightIn(min = 48.dp), enabled = ready && !packing,
                ) {
                    Icon(M7Icons.Download, null, Modifier.size(18.dp))
                    Spacer(Modifier.width(6.dp))
                    Text(tr(R.string.feedback_save), maxLines = 1)
                }
            }
            if (packing) Notice(NoticeEvent.IN_PROGRESS.level, tr(R.string.feedback_packing))
            BodyText(tr(R.string.feedback_where), Modifier.padding(horizontal = 4.dp))

            if (history.isNotEmpty()) {
                SectionLabel(tr(R.string.feedback_history))
                PanelCard(padding = PaddingValues(0.dp)) {
                    history.take(5).forEachIndexed { index, entry ->
                        if (index > 0) RowDivider()
                        HistoryRow(entry) { actions.copyReportCode(entry.code) }
                    }
                }
            }
        }
    }
    opened?.let { frame -> FrameDialog(frame) { opened = null } }
    (report as? ReportState.Sent)?.takeIf { it.record == record?.id }?.let { sent ->
        SentDialog(
            sent,
            onCopy = {
                actions.copyReportCode(sent.code)
                actions.dismissReport()
            },
            onDismiss = actions.dismissReport,
        )
    }
}

@Composable
private fun RunCard(record: RunRecord, busy: Boolean, sentCode: String?, onCopy: (String) -> Unit) {
    val result = record.runNotice(busy)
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
            if (result == null) StatusPill(tr(R.string.pill_running), Tone.ACTIVE) else StatusPill(result)
        }
        if (result == RunNotice.PARTIAL || result == RunNotice.HANDOFF || result == RunNotice.FAILED) {
            val detail = if (result == RunNotice.PARTIAL) {
                tr(R.string.home_partial, record.failedStepCount)
            } else {
                val error = errorInfo(record.noticeCode, client = record.client, shizukuStopped = record.shizukuStopped)
                tr(error?.title ?: R.string.phase_failed)
            }
            Text(
                detail, Modifier.padding(top = 10.dp),
                style = MaterialTheme.typography.bodyMedium, color = result.level.tone.colors().accent,
            )
        }
        if (sentCode != null) {
            Row(Modifier.fillMaxWidth().padding(top = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                Icon(M7Icons.CheckCircle, null, Modifier.size(18.dp), tint = LocalBrand.current.success)
                Spacer(Modifier.width(8.dp))
                Text(tr(R.string.feedback_sent_code, sentCode), Modifier.weight(1f), style = MaterialTheme.typography.bodyMedium)
                TextButton({ onCopy(sentCode) }) { Text(tr(R.string.feedback_copy)) }
            }
        }
    }
}

/** 上报失败时告诉用户能做什么。 */
@Composable
private fun failureText(failed: ReportState.Failed): String = when (failed.problem) {
    ReportProblem.NETWORK -> tr(R.string.feedback_failed_network)
    ReportProblem.CLOCK -> tr(R.string.feedback_failed_clock)
    ReportProblem.BUSY -> tr(R.string.feedback_failed_busy)
    ReportProblem.LIMIT -> failed.retryAfterSeconds?.let { tr(R.string.feedback_failed_limit, waitText(it)) }
        ?: tr(R.string.feedback_failed_limit_later)
    ReportProblem.CLOSED -> tr(R.string.feedback_failed_closed)
    ReportProblem.OTHER -> tr(R.string.feedback_failed_other, failed.detail ?: "?")
}

@Composable
private fun waitText(seconds: Long): String = if (seconds < 3600) {
    tr(R.string.feedback_wait_minutes, ceil(seconds / 60.0).toInt().coerceAtLeast(1))
} else {
    tr(R.string.feedback_wait_hours, ceil(seconds / 3600.0).toInt())
}

@Composable
private fun HistoryRow(entry: ReportEntry, onCopy: () -> Unit) {
    val copy = tr(R.string.feedback_copy_code)
    Row(
        Modifier.fillMaxWidth().clickable(role = Role.Button, onClickLabel = copy, onClick = onCopy)
            .heightIn(min = 56.dp).padding(horizontal = 16.dp, vertical = 10.dp),
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Column(Modifier.weight(1f)) {
            Text(entry.code, style = MaterialTheme.typography.titleMedium, fontFamily = FontFamily.Monospace)
            Text(
                listOfNotNull(entry.time.format(startedFormat), entry.task?.let { tr(it.title) }).joinToString(" · "),
                style = MaterialTheme.typography.bodySmall, color = MaterialTheme.colorScheme.onSurfaceVariant,
            )
        }
        Icon(M7Icons.Copy, copy, Modifier.size(20.dp), tint = MaterialTheme.colorScheme.primary)
    }
}

/** 上报成功后的弹窗：大字编号，用户反馈时带上它。 */
@Composable
private fun SentDialog(sent: ReportState.Sent, onCopy: () -> Unit, onDismiss: () -> Unit) {
    val level = NoticeEvent.COMPLETED.level
    AlertDialog(
        onDismissRequest = onDismiss,
        icon = { Icon(level.icon, null, tint = level.tone.colors().accent) },
        title = { Text(tr(R.string.feedback_sent_title)) },
        text = {
            Column(Modifier.fillMaxWidth(), horizontalAlignment = Alignment.CenterHorizontally) {
                SelectionContainer {
                    Text(sent.code, style = MaterialTheme.typography.headlineMedium, fontFamily = FontFamily.Monospace)
                }
                Text(
                    tr(R.string.feedback_sent_detail), Modifier.padding(top = 12.dp),
                    style = MaterialTheme.typography.bodyMedium,
                )
                if (sent.framesSkipped) {
                    Notice(NoticeEvent.PARTIAL.level, tr(R.string.feedback_sent_frames_skipped), Modifier.padding(top = 8.dp))
                }
            }
        },
        confirmButton = { TextButton(onCopy) { Text(tr(R.string.feedback_copy_code)) } },
        dismissButton = { TextButton(onDismiss) { Text(tr(R.string.done)) } },
    )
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

@Composable
private fun frameCaption(frame: FeedbackFrame): String {
    val time = if (frame.cached) {
        tr(R.string.feedback_frame_cached, frame.frameTime?.format(frameFormat) ?: "—", frame.errorTime?.format(frameFormat) ?: "—")
    } else {
        (frame.frameTime ?: frame.errorTime)?.format(frameFormat)
    }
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
                    Notice(NoticeEvent.DEGRADED.level, tr(R.string.feedback_frame_partial), Modifier.padding(top = 4.dp))
                }
                Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.End) {
                    TextButton(onDismiss) { Text(tr(R.string.done)) }
                }
            }
        }
    }
}
