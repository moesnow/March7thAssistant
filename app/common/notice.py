"""用户界面提示的语义，见 docs/ui-notice-levels.md。"""
from enum import Enum, auto


class NoticeLevel(Enum):
    INFO = "info"
    SUCCESS = "success"
    WARNING = "warning"
    ERROR = "error"


class NoticeEvent(Enum):
    IN_PROGRESS = auto()
    USER_STOPPED = auto()
    COMPLETED = auto()
    RETRYING = auto()
    DEGRADED = auto()
    PARTIAL = auto()
    FAILED = auto()
    RETRIES_EXHAUSTED = auto()
    UNSAFE_TO_CONTINUE = auto()

    @property
    def level(self) -> NoticeLevel:
        return _EVENT_LEVELS[self]


_EVENT_LEVELS = {
    NoticeEvent.IN_PROGRESS: NoticeLevel.INFO,
    NoticeEvent.USER_STOPPED: NoticeLevel.INFO,
    NoticeEvent.COMPLETED: NoticeLevel.SUCCESS,
    NoticeEvent.RETRYING: NoticeLevel.WARNING,
    NoticeEvent.DEGRADED: NoticeLevel.WARNING,
    NoticeEvent.PARTIAL: NoticeLevel.WARNING,
    NoticeEvent.FAILED: NoticeLevel.ERROR,
    NoticeEvent.RETRIES_EXHAUSTED: NoticeLevel.ERROR,
    NoticeEvent.UNSAFE_TO_CONTINUE: NoticeLevel.ERROR,
}
