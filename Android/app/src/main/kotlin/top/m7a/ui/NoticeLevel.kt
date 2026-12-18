package top.m7a.ui

import androidx.compose.ui.graphics.vector.ImageVector

/** 界面提示的语义和默认样式，见 docs/ui-notice-levels.md。 */
internal enum class NoticeLevel(val tone: Tone) {
    INFO(Tone.NEUTRAL),
    SUCCESS(Tone.SUCCESS),
    WARNING(Tone.WARNING),
    ERROR(Tone.ERROR);

    val icon: ImageVector get() = tone.defaultNoticeIcon
}

/** 旧入口只传 tone 时和分级入口共用图标。ACTIVE 是强调色，沿用普通提示图标。 */
internal val Tone.defaultNoticeIcon: ImageVector
    get() = when (this) {
        Tone.NEUTRAL, Tone.ACTIVE -> M7Icons.Info
        Tone.SUCCESS -> M7Icons.CheckCircle
        Tone.WARNING -> M7Icons.Warning
        Tone.ERROR -> M7Icons.Error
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
