package top.m7a.ui

import androidx.compose.ui.graphics.vector.ImageVector

/** 界面提示的语义和默认样式，见 docs/ui-notice-levels.md。 */
internal enum class NoticeLevel(val tone: Tone, val icon: ImageVector) {
    INFO(Tone.NEUTRAL, M7Icons.Info),
    SUCCESS(Tone.SUCCESS, M7Icons.CheckCircle),
    WARNING(Tone.WARNING, M7Icons.Warning),
    ERROR(Tone.ERROR, M7Icons.Error),
}

internal enum class NoticeEvent(val level: NoticeLevel) {
    IN_PROGRESS(NoticeLevel.INFO),
    USER_STOPPED(NoticeLevel.INFO),
    COMPLETED(NoticeLevel.SUCCESS),
    RETRYING(NoticeLevel.WARNING),
    DEGRADED(NoticeLevel.WARNING),
    PARTIAL(NoticeLevel.WARNING),
    FAILED(NoticeLevel.ERROR),
    RETRIES_EXHAUSTED(NoticeLevel.ERROR),
    UNSAFE_TO_CONTINUE(NoticeLevel.ERROR),
}
