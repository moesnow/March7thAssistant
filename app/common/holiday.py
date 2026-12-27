"""桌面端节日限定外观时钟：统一合并本地日历与用户配置，并在切换或跨日时通知界面刷新。"""
from datetime import date, datetime, time, timedelta

from PySide6.QtCore import QMetaObject, QObject, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication

from module.config import cfg
from utils.holiday import (
    HOLIDAY_AUTO,
    HOLIDAY_BY_ID,
    HOLIDAY_CHRISTMAS,
    HOLIDAY_OFF,
    HOLIDAY_THEMES,
    configured_holiday_preference,
    holiday_options,
    normalize_holiday_preference,
    resolve_holiday,
)

__all__ = [
    "HOLIDAY_AUTO",
    "HOLIDAY_BY_ID",
    "HOLIDAY_CHRISTMAS",
    "HOLIDAY_OFF",
    "HOLIDAY_THEMES",
    "HolidayClock",
    "configured_holiday_preference",
    "current_holiday",
    "holiday_clock",
    "holiday_options",
    "normalize_holiday_preference",
    "resolve_holiday",
]


def _local_now() -> datetime:
    from app.common import christmas

    return christmas._local_now()


def current_holiday(day: date | None = None, *, preference=None) -> str | None:
    """返回当前生效的节日 ID（如 'christmas'），日常外观返回 None。"""
    target = _local_now() if day is None else day
    pref = configured_holiday_preference(cfg) if preference is None else preference
    return resolve_holiday(pref, target)


class HolidayClock(QObject):
    changed = Signal()

    def __init__(self, app):
        super().__init__(app)
        self._active = current_holiday()
        self._timer = QTimer(self, singleShot=True, timerType=Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self.refresh)
        app.applicationStateChanged.connect(self.refresh)
        self._unsubscribe = cfg.subscribe(self._on_config_changed) if hasattr(cfg, "subscribe") else None
        if self._unsubscribe is not None:
            self.destroyed.connect(self._detach_config)
        self.refresh()

    def _detach_config(self, *_):
        unsubscribe, self._unsubscribe = self._unsubscribe, None
        if unsubscribe is not None:
            try:
                unsubscribe()
            except ValueError:
                pass

    def _on_config_changed(self, keys, external):
        if external or "ui_holiday_theme" in keys:
            if QThread.currentThread() is self.thread():
                self.refresh()
            else:
                QMetaObject.invokeMethod(self, "refresh", Qt.ConnectionType.QueuedConnection)

    @Slot()
    def refresh(self):
        now = _local_now()
        midnight = datetime.combine(now.date() + timedelta(days=1), time.min)
        # 两端分别转为时间戳，避免把本地日长固定为 24 小时。
        self._timer.start(max(1, round((midnight.timestamp() - now.timestamp()) * 1000)))
        active = current_holiday(now)
        if self._active != active:
            self._active = active
            self.changed.emit()


def holiday_clock() -> HolidayClock:
    """所有窗口共用一个单次计时器，最小化到托盘时仍能换装。"""
    app = QGuiApplication.instance()
    clock = getattr(app, "_holiday_clock", None) or getattr(app, "_christmas_clock", None)
    if clock is None:
        clock = HolidayClock(app)
        app._holiday_clock = clock
        app._christmas_clock = clock
    return clock
