"""Qt 各窗口共用的本地节日时钟与装饰图加载入口。"""
from datetime import datetime, time, timedelta

from PySide6.QtCore import QObject, Qt, QTimer, Signal, Slot
from PySide6.QtGui import QGuiApplication, QPixmap

from utils.holiday import HolidayKey, holiday_on


def _local_now():
    return datetime.now()


def current_holiday() -> HolidayKey | None:
    today = _local_now().date()
    clock = getattr(QGuiApplication.instance(), "_holiday_clock", None)
    # 唤醒时可能先重绘再收到系统通知。绘制期间不发信号，留给 refresh 统一通知各窗口。
    if clock is not None and clock.day == today:
        return clock.active
    return holiday_on(today)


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
        self.refresh()

    @Slot()
    def refresh(self):
        now = _local_now()
        midnight = datetime.combine(now.date() + timedelta(days=1), time.min)
        # 两端分别转为时间戳，避免把本地日长固定为 24 小时。
        self._timer.start(max(1, round((midnight.timestamp() - now.timestamp()) * 1000)))
        self.day = now.date()
        active = holiday_on(self.day)
        if self.active != active:
            self.active = active
            self.changed.emit()


def holiday_clock() -> HolidayClock:
    """所有窗口共用一个单次计时器，最小化到托盘时仍能换装。"""
    app = QGuiApplication.instance()
    clock = getattr(app, "_holiday_clock", None)
    if clock is None:
        app._holiday_clock = clock = HolidayClock(app)
    return clock
