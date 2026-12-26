"""节日跟随本地日历，独立于游戏刷新时间、定时任务和主题设置。"""
from datetime import date, datetime, timedelta

from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt
from PySide6.QtTest import QSignalSpy

from app.common import christmas


def test_local_calendar_repeats_every_december():
    for year in (2026, 2027, 2028):
        for month in range(1, 13):
            for day in range(23, 29):
                assert christmas.is_christmas(date(year, month, day)) == (month == 12 and 24 <= day <= 27)


def test_christmas_midnights_only_notify_when_art_changes(qapp, monkeypatch):
    clock = christmas.christmas_clock()
    changes = QSignalSpy(clock.changed)
    monkeypatch.setattr(christmas, "_local_now", lambda: now)
    for day in range(23, 28):
        now = datetime(2026, 12, day, 23, 59, 59)
        clock.refresh()
        assert clock._timer.isSingleShot() and clock._timer.interval() == 1000
        assert christmas.is_christmas() == (day > 23)
        now += timedelta(seconds=1)
        clock._timer.timeout.emit()
        assert changes.count() == (2 if day == 27 else 1)
        assert christmas.is_christmas() == (day < 27)
        assert clock._timer.isActive()


def test_wake_rechecks_calendar_and_discards_closed_windows(qapp, monkeypatch):
    events = []

    class Window(QObject):
        def refresh(self):
            events.append(christmas.is_christmas())

    owner = Window()
    christmas.christmas_clock().changed.connect(owner.refresh)
    monkeypatch.setattr(christmas, "_local_now", lambda: now)
    for day in (26, 27, 29, 23):
        now = datetime(2026, 12, day)
        qapp.applicationStateChanged.emit(Qt.ApplicationState.ApplicationActive)
    assert events == [True, False]
    owner.deleteLater()
    QCoreApplication.sendPostedEvents(owner, QEvent.Type.DeferredDelete)
    now = datetime(2027, 12, 24)
    christmas.christmas_clock().refresh()
    assert events == [True, False]
