"""圣诞外观使用设备的本地日历，不涉及游戏日、任务调度或主题偏好。"""
from datetime import date, datetime, time, timedelta

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication

from utils.christmas import is_christmas_day


def _local_now():
    return datetime.now()


def is_christmas(day: date | None = None) -> bool:
    return is_christmas_day(day or _local_now())


class ChristmasClock(QObject):
    changed = Signal()

    def __init__(self, app):
        super().__init__(app)
        self._active = is_christmas()
        self._timer = QTimer(self, singleShot=True, timerType=Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self.refresh)
        app.applicationStateChanged.connect(self.refresh)
        self.refresh()

    @Slot()
    def refresh(self):
        now = _local_now()
        midnight = datetime.combine(now.date() + timedelta(days=1), time.min)
        # 两端分别转为时间戳，避免把本地日长固定为 24 小时。
        self._timer.start(max(1, round((midnight.timestamp() - now.timestamp()) * 1000)))
        active = is_christmas(now)
        if self._active != active:
            self._active = active
            self.changed.emit()


def christmas_clock() -> ChristmasClock:
    """所有窗口共用一个单次计时器，最小化到托盘时仍能换装。"""
    app = QGuiApplication.instance()
    clock = getattr(app, "_christmas_clock", None)
    if clock is None:
        app._christmas_clock = clock = ChristmasClock(app)
    return clock
