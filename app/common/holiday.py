"""桌面端节日限定外观时钟：统一合并本地日历与用户配置，并在切换或跨日时通知界面刷新。"""
from datetime import date, datetime, time, timedelta

from PySide6.QtCore import QMetaObject, QObject, Qt, QThread, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication, QPixmap

from module.config import cfg
from utils.holiday import (
    HOLIDAY_AUTO,
    HOLIDAY_BY_ID,
    HOLIDAY_CHRISTMAS,
    HOLIDAY_OFF,
    HOLIDAY_THEMES,
    HolidayKey,
    configured_holiday_preference,
    holiday_options,
    normalize_holiday_preference,
    resolve_holiday,
    resolve_holiday_key,
)

__all__ = [
    "HOLIDAY_AUTO",
    "HOLIDAY_BY_ID",
    "HOLIDAY_CHRISTMAS",
    "HOLIDAY_OFF",
    "HOLIDAY_THEMES",
    "HolidayClock",
    "HolidayKey",
    "configured_holiday_preference",
    "current_holiday",
    "current_holiday_key",
    "holiday_image",
    "holiday_clock",
    "holiday_options",
    "normalize_holiday_preference",
    "resolve_holiday",
]


def _local_now() -> datetime:
    from app.common import christmas

    return christmas._local_now()


def current_holiday_key(day: date | None = None, *, preference=None) -> HolidayKey | None:
    """绘制时使用完整标识。唤醒后可能先重绘再收到系统通知，过期时直接重新计算。"""
    target = _local_now().date() if day is None else day
    pref = configured_holiday_preference(cfg) if preference is None else preference
    clock = getattr(QGuiApplication.instance(), "_holiday_clock", None)
    if clock is not None and clock.day == target and clock.preference == pref:
        return clock.active
    return resolve_holiday_key(pref, target)


def current_holiday(day: date | None = None, *, preference=None) -> str | None:
    """兼容只读取节日 ID 的调用方。"""
    key = current_holiday_key(day, preference=preference)
    return key.id if key else None


def holiday_image(key: HolidayKey | None, role: str, selector: str, image_type=QPixmap):
    """读取第一个可解码的候选，全部缺失时交给调用方沿用日常外观。"""
    if key is not None:
        for path in key.candidates(role, selector):
            image = image_type(str(path))
            if not image.isNull():
                return image
    return image_type()


class HolidayClock(QObject):
    changed = Signal()

    def __init__(self, app):
        super().__init__(app)
        self.active: HolidayKey | None = None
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
        self.day = now.date()
        self.preference = configured_holiday_preference(cfg)
        active = resolve_holiday_key(self.preference, self.day)
        if self.active != active:
            self.active = active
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
