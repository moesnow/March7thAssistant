"""节日跟随本地日历，独立于游戏刷新时间、定时任务和主题设置。"""
from dataclasses import replace
from datetime import date, datetime, timedelta

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt
from PySide6.QtTest import QSignalSpy

from app.common import holiday
from utils.holiday import HOLIDAYS, HolidayKey, holiday_on


def test_local_calendar_repeats_every_december():
    for year in (2026, 2027, 2028):
        for month in range(1, 13):
            for day in range(23, 29):
                active = holiday_on(date(year, month, day))
                assert (active == HolidayKey("christmas")) == (month == 12 and 24 <= day <= 27)


def test_christmas_midnights_only_notify_when_art_changes(qapp, monkeypatch):
    clock = holiday.holiday_clock()
    changes = QSignalSpy(clock.changed)
    monkeypatch.setattr(holiday, "_local_now", lambda: now)
    for day in range(23, 28):
        now = datetime(2026, 12, day, 23, 59, 59)
        clock.refresh()
        assert clock._timer.isSingleShot() and clock._timer.interval() == 1000
        assert holiday.current_holiday() == (HolidayKey("christmas") if day > 23 else None)
        now += timedelta(seconds=1)
        clock._timer.timeout.emit()
        assert changes.count() == (2 if day == 27 else 1)
        assert holiday.current_holiday() == (HolidayKey("christmas") if day < 27 else None)
        assert clock._timer.isActive()


def test_wake_rechecks_calendar_and_discards_closed_windows(qapp, monkeypatch):
    events = []

    class Window(QObject):
        def refresh(self):
            events.append(holiday.current_holiday())

    owner = Window()
    holiday.holiday_clock().changed.connect(owner.refresh)
    monkeypatch.setattr(holiday, "_local_now", lambda: now)
    for day in (26, 27, 29, 23):
        now = datetime(2026, 12, day)
        qapp.applicationStateChanged.emit(Qt.ApplicationState.ApplicationActive)
    assert events == [HolidayKey("christmas"), None]
    owner.deleteLater()
    QCoreApplication.sendPostedEvents(owner, QEvent.Type.DeferredDelete)
    now = datetime(2027, 12, 24)
    holiday.holiday_clock().refresh()
    assert events == [HolidayKey("christmas"), None]


def test_active_to_active_and_variant_changes_publish_once(qapp, monkeypatch, holiday_day):
    event = replace(HOLIDAYS["christmas"], id="next", priority=90, active=lambda day: day.day in (28, 29, 30),
                    variant=lambda day: "first" if day.day == 28 else None)
    monkeypatch.setitem(HOLIDAYS, event.id, event)
    clock = holiday.holiday_clock()
    changes = QSignalSpy(clock.changed)
    for day, expected, count in (
        (27, HolidayKey("christmas"), 1),
        (28, HolidayKey("next", "first"), 2),
        (29, HolidayKey("next"), 3),
        (30, HolidayKey("next"), 3),
        (31, None, 4),
    ):
        holiday_day(date(2026, 12, day))
        qapp.applicationStateChanged.emit(Qt.ApplicationState.ApplicationActive)
        assert holiday.holiday_clock() is clock
        assert holiday.current_holiday() == expected
        assert changes.count() == count
