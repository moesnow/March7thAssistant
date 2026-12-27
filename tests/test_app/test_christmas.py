"""节日外观统一管理：日期自动切换、手动指定、强制关闭、扩展注册与配置兼容。"""
from dataclasses import replace
from datetime import date, datetime, timedelta
from pathlib import Path

import pytest
from PySide6.QtCore import QCoreApplication, QEvent, QObject, Qt
from PySide6.QtTest import QSignalSpy

from app.common import christmas, holiday
from module.config import cfg
from utils import holiday as holiday_rules
from utils.holiday import HolidayKey


def test_local_calendar_repeats_every_december():
    for year in (2026, 2027, 2028):
        for month in range(1, 13):
            for day in range(23, 29):
                target = date(year, month, day)
                expected = month == 12 and 24 <= day <= 27
                assert christmas.is_christmas(target) == expected
                assert (holiday_rules.holiday_on(target) == "christmas") == expected
                assert (holiday.current_holiday_key(target) == HolidayKey("christmas")) == expected


def test_holiday_resolution_modes_and_config_compatibility():
    dec23, dec24, dec27, dec28 = date(2026, 12, 23), date(2026, 12, 24), date(2026, 12, 27), date(2026, 12, 28)
    june1 = date(2026, 6, 1)

    # 跟随节日（默认）：按日期自动启用并在节日结束后恢复
    assert holiday_rules.resolve_holiday("auto", dec23) is None
    assert holiday_rules.resolve_holiday("auto", dec24) == "christmas"
    assert holiday_rules.resolve_holiday("auto", dec27) == "christmas"
    assert holiday_rules.resolve_holiday("auto", dec28) is None

    # 关闭：任何日期都强制日常外观
    for day in (dec23, dec24, dec27, dec28, june1):
        assert holiday_rules.resolve_holiday("off", day) is None

    # 手动指定圣诞节：无视日期限制始终启用
    for day in (dec23, dec24, dec27, dec28, june1):
        assert holiday_rules.resolve_holiday("christmas", day) == "christmas"

    # 旧配置缺失、空值、非字符串或未知未来节日 ID：安全回退为跟随节日
    for legacy in (None, "", 123, True, "unknown_future_holiday"):
        assert holiday_rules.normalize_holiday_preference(legacy) == "auto"
        assert holiday_rules.resolve_holiday(legacy, dec23) is None
        assert holiday_rules.resolve_holiday(legacy, dec24) == "christmas"

    assert holiday_rules.configured_holiday_preference({}) == "auto"
    assert holiday_rules.configured_holiday_preference({"ui_holiday_theme": "off"}) == "off"
    assert holiday_rules.configured_holiday_preference({"ui_holiday_theme": "christmas"}) == "christmas"
    assert holiday_rules.configured_holiday_preference({"ui_holiday_theme": "deprecated"}) == "auto"


def test_holiday_registry_supports_future_themes_and_priority():
    spring = holiday_rules.HolidayTheme(
        "spring_festival_2027", "2027 春节", 10, lambda d: date(2027, 2, 1) <= d <= date(2027, 3, 7)
    )
    birthday = holiday_rules.HolidayTheme(
        "birthday", "三月七生日", 30, lambda d: (d.month, d.day) == (3, 7)
    )
    themes = (*holiday_rules.HOLIDAY_THEMES, spring, birthday)

    assert holiday_rules.holiday_options(themes) == (
        ("auto", "跟随节日"),
        ("off", "关闭"),
        ("christmas", "圣诞节"),
        ("spring_festival_2027", "2027 春节"),
        ("birthday", "三月七生日"),
    )
    # 同一天重叠时优先级更高者生效；相邻日期切换与结束恢复正确
    assert holiday_rules.resolve_holiday("auto", date(2027, 3, 6), themes) == spring.id
    assert holiday_rules.resolve_holiday("auto", date(2027, 3, 7), themes) == "birthday"
    assert holiday_rules.resolve_holiday("auto", date(2027, 3, 8), themes) is None
    # 手动指定任意新节日无视日期，关闭屏蔽全部节日
    assert holiday_rules.resolve_holiday("birthday", date(2027, 6, 1), themes) == "birthday"
    assert holiday_rules.resolve_holiday(spring.id, date(2027, 3, 7), themes) == spring.id
    assert holiday_rules.resolve_holiday("off", date(2027, 3, 7), themes) is None


def test_notification_logo_respects_holiday_preference(tmp_path):
    festive = Path("assets/app/images/christmas/notification.png")
    daily = Path("assets/screenshot/March7th.png")
    assert holiday_rules.notification_logo(day=date(2026, 12, 23), preference="auto") == daily
    assert holiday_rules.notification_logo(day=date(2026, 12, 24), preference="auto") == festive
    assert holiday_rules.notification_logo(day=date(2026, 12, 24), preference="off") == daily
    assert holiday_rules.notification_logo(day=date(2026, 12, 23), preference="christmas") == festive
    assert holiday_rules.notification_logo(tmp_path, day=date(2026, 12, 23), preference="christmas") == (
        tmp_path / "assets/screenshot/March7th.png"
    )


def test_christmas_midnights_only_notify_when_art_changes(qapp, monkeypatch):
    clock = holiday.holiday_clock()
    assert christmas.christmas_clock() is clock
    changes = QSignalSpy(clock.changed)
    monkeypatch.setattr(christmas, "_local_now", lambda: now)
    for day in range(23, 28):
        now = datetime(2026, 12, day, 23, 59, 59)
        clock.refresh()
        assert clock._timer.isSingleShot() and clock._timer.interval() == 1000
        assert christmas.is_christmas() == (day > 23)
        assert holiday.current_holiday_key() == (HolidayKey("christmas") if day > 23 else None)
        now += timedelta(seconds=1)
        clock._timer.timeout.emit()
        assert changes.count() == (2 if day == 27 else 1)
        assert christmas.is_christmas() == (day < 27)
        assert holiday.current_holiday_key() == (HolidayKey("christmas") if day < 27 else None)
        assert clock._timer.isActive()


def test_manual_and_off_modes_suppress_midnight_switching_and_notify_on_toggle(qapp, monkeypatch):
    clock = holiday.holiday_clock()
    config = dict(cfg.config, ui_holiday_theme="auto")
    monkeypatch.setattr(cfg, "config", config)
    now = datetime(2026, 12, 23, 23, 59, 59)
    monkeypatch.setattr(christmas, "_local_now", lambda: now)
    clock.refresh()
    changes = QSignalSpy(clock.changed)

    # 非节日期手动开启圣诞节：立即通知，跨日后仍保持圣诞节且不重复通知
    config["ui_holiday_theme"] = "christmas"
    clock.refresh()
    assert holiday.current_holiday() == "christmas" and changes.count() == 1
    now = datetime(2026, 12, 28, 0, 0, 0)
    clock._timer.timeout.emit()
    assert holiday.current_holiday() == "christmas" and changes.count() == 1

    # 切回跟随节日（12 月 28 日）：立即恢复日常
    config["ui_holiday_theme"] = "auto"
    clock.refresh()
    assert holiday.current_holiday() is None and changes.count() == 2

    # 强制关闭并在节日期间跨日：始终保持日常，不触发多余通知
    now = datetime(2026, 12, 23, 23, 59, 59)
    config["ui_holiday_theme"] = "off"
    clock.refresh()
    assert holiday.current_holiday() is None and changes.count() == 2
    now = datetime(2026, 12, 24, 0, 0, 0)
    clock._timer.timeout.emit()
    assert holiday.current_holiday() is None and changes.count() == 2

    # 节日期内从关闭切回跟随节日：立即激活圣诞节
    config["ui_holiday_theme"] = "auto"
    clock.refresh()
    assert holiday.current_holiday() == "christmas" and changes.count() == 3


def test_wake_rechecks_calendar_and_discards_closed_windows(qapp, monkeypatch):
    events = []

    class Window(QObject):
        def refresh(self):
            events.append((holiday.current_holiday_key(), christmas.is_christmas()))

    owner = Window()
    holiday.holiday_clock().changed.connect(owner.refresh)
    monkeypatch.setattr(holiday, "_local_now", lambda: now)
    for day in (26, 27, 29, 23):
        now = datetime(2026, 12, day)
        qapp.applicationStateChanged.emit(Qt.ApplicationState.ApplicationActive)
    assert events == [(HolidayKey("christmas"), True), (None, False)]
    owner.deleteLater()
    QCoreApplication.sendPostedEvents(owner, QEvent.Type.DeferredDelete)
    now = datetime(2027, 12, 24)
    christmas.christmas_clock().refresh()
    assert events == [(HolidayKey("christmas"), True), (None, False)]


def test_active_to_active_and_variant_changes_publish_once(qapp, monkeypatch, holiday_day):
    event = replace(holiday_rules.HOLIDAY_BY_ID["christmas"], id="next", priority=90,
                    active=lambda day: day.day in (28, 29, 30), variant=lambda day: "first" if day.day == 28 else None)
    monkeypatch.setitem(holiday_rules.HOLIDAY_BY_ID, event.id, event)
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
        assert holiday.current_holiday_key() == expected
        assert holiday.current_holiday() == (expected.id if expected else None)
        assert changes.count() == count


def test_annual_themes_are_selectable_and_keep_the_chosen_year(qtbot, monkeypatch, page_config, holiday_day):
    from app.card.comboboxsettingcard2 import ComboBoxSettingCardHoliday

    # 使用各自只生效一次的模拟日期，年度款在设置中有独立 ID。
    for year in (2027, 2028):
        theme = holiday_rules.HolidayTheme(
            f"spring_festival_{year}", f"{year} 春节", 10,
            lambda day, year=year: date(year, 2, 2) <= day <= date(year, 2, 3),
        )
        monkeypatch.setitem(holiday_rules.HOLIDAY_BY_ID, theme.id, theme)
    page_config("ui_holiday_theme: auto\n")
    holiday_day(date(2027, 2, 2))
    clock = holiday.holiday_clock()
    card = ComboBoxSettingCardHoliday(None)
    qtbot.addWidget(card)
    combo = card.comboBox
    previous, current = "spring_festival_2027", "spring_festival_2028"
    assert combo.currentData() == "auto" and holiday.current_holiday() == previous
    assert combo.findData(previous) >= 0 and combo.findData(current) >= 0
    combo.setCurrentIndex(combo.findData(previous))
    changes = QSignalSpy(clock.changed)
    for day in (date(2027, 12, 31), date(2028, 1, 1), date(2028, 2, 2)):
        holiday_day(day)
        assert cfg.get_value("ui_holiday_theme") == combo.currentData() == previous
        assert holiday.current_holiday_key() == HolidayKey(previous)
        assert changes.count() == 0

    combo.setCurrentIndex(combo.findData(current))
    assert holiday.current_holiday_key() == HolidayKey(current) and changes.count() == 1
    combo.setCurrentIndex(combo.findData("auto"))
    holiday_day(date(2029, 2, 2))
    assert holiday.current_holiday_key() is None and changes.count() == 2


def test_manual_holiday_updates_variant_at_midnight_but_off_stays_plain(qapp, monkeypatch):
    theme = replace(holiday_rules.HOLIDAY_BY_ID["christmas"], variant=lambda day: "special" if day.day == 25 else None)
    monkeypatch.setitem(holiday_rules.HOLIDAY_BY_ID, theme.id, theme)
    monkeypatch.setitem(cfg.config, "ui_holiday_theme", theme.id)
    now = datetime(2026, 6, 24, 23, 59, 59)
    monkeypatch.setattr(holiday, "_local_now", lambda: now)
    clock = holiday.holiday_clock()
    clock.refresh()
    assert holiday.current_holiday_key() == HolidayKey(theme.id)
    changes = QSignalSpy(clock.changed)

    now += timedelta(seconds=1)
    clock._timer.timeout.emit()
    assert holiday.current_holiday() == theme.id
    assert holiday.current_holiday_key() == HolidayKey(theme.id, "special")
    assert holiday.current_holiday_key(preference="auto") is None
    assert changes.count() == 1

    monkeypatch.setitem(cfg.config, "ui_holiday_theme", "off")
    clock.refresh()
    assert holiday.current_holiday_key() is None and changes.count() == 2
    now = datetime(2026, 12, 25)
    clock._timer.timeout.emit()
    assert holiday.current_holiday_key() is None and changes.count() == 2
    assert holiday.current_holiday_key(preference="auto") == HolidayKey(theme.id, "special")


@pytest.mark.parametrize("lang,expected_off", [("zh_CN", "关闭"), ("en_US", "Off"), ("ja_JP", "オフ"), ("ko_KR", "끄기")])
def test_search_index_finds_holiday_setting_with_localized_values(lang, expected_off, compiled_locales, monkeypatch):
    from module import localization
    from module.content_samples import SampleConfig
    from module.search import SearchIndex, current_value
    from module.settings_registry import find_setting

    old_lang = localization.get_current_language()
    monkeypatch.setattr(localization, "_locale_dir", str(compiled_locales))
    localization.load_language(lang)
    try:
        item = find_setting("ui_holiday_theme")
        assert item is not None
        sample = SampleConfig()
        sample.config["ui_holiday_theme"] = "off"
        assert current_value(item, sample) == expected_off
        sample.config["ui_holiday_theme"] = "unknown_future"
        assert current_value(item, sample) == localization.tr("跟随节日")
        if lang == "zh_CN":
            hits = SearchIndex(sample).query("节日限定外观", settings_only=True)
            assert any(hit.link == "setting:ui_holiday_theme" for hit in hits)
    finally:
        localization.load_language(old_lang)
