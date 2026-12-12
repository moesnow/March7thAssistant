"""任务、步骤和账号的运行结果共用提示级别和图标。进行中的控制状态单独配色。"""
from .notice import NoticeEvent, NoticeLevel


LEVEL_BADGES = {
    NoticeLevel.SUCCESS: ("success", "check"),
    NoticeLevel.WARNING: ("warning", "triangle"),
    NoticeLevel.ERROR: ("error", "alert"),
    NoticeLevel.INFO: ("neutral", "info"),
}
_EVENTS = {
    "success": NoticeEvent.COMPLETED,
    "partial": NoticeEvent.PARTIAL,
    "failed": NoticeEvent.FAILED,
    "timeout": NoticeEvent.FAILED,
    "aborted": NoticeEvent.UNSAFE_TO_CONTINUE,
    "stopped": NoticeEvent.USER_STOPPED,
    "interrupted": NoticeEvent.USER_STOPPED,  # Ctrl+C
}
RUN_BADGES = {status: LEVEL_BADGES[event.level] for status, event in _EVENTS.items()}
RUN_BADGES["blocked"] = LEVEL_BADGES[NoticeLevel.WARNING]  # 未满足前提，本次没有执行
RUN_BADGES["skipped"] = ("neutral", "dash")
RUN_BADGES["not_run"] = ("neutral", "dash")

RUN_TONES = {status: tone for status, (tone, _) in RUN_BADGES.items()}
RUN_TONES.update(running="accent", finishing="accent", pausing="warning", paused="warning", stopping="warning")
