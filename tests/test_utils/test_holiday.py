"""只检查本地日历和相对路径，通知发送无需启动 Qt。"""
from dataclasses import replace
from datetime import date, timedelta
from itertools import combinations
from pathlib import Path
from types import SimpleNamespace

from utils import holiday
from utils.christmas import CHRISTMAS
from utils.holiday import HolidayKey, resolve_holiday_key


def test_holidays_have_distinct_ids_and_no_priority_ties_on_the_same_day():
    ids = [theme.id for theme in holiday.HOLIDAY_THEMES]
    assert len(ids) == len(set(ids))
    assert not {holiday.HOLIDAY_AUTO, holiday.HOLIDAY_OFF}.intersection(ids)
    for first, second in combinations(holiday.HOLIDAY_THEMES, 2):
        if first.priority != second.priority:
            continue
        day = date(1901, 1, 1)
        while day.year <= 2100:
            assert not (first.active(day) and second.active(day)), (day, first.id, second.id)
            day += timedelta(days=1)


def test_overlap_selects_winner_before_its_variant(monkeypatch):
    def unexpected_variant(day):
        raise AssertionError("不应计算未胜出活动的变体")

    day = date(2026, 12, 25)
    low = replace(CHRISTMAS, id="long", priority=1, variant=unexpected_variant)
    high = replace(CHRISTMAS, id="short", priority=2, variant=lambda value: "special" if value == day else None)
    for items in ((low, high), (high, low)):
        monkeypatch.setattr(holiday, "HOLIDAY_BY_ID", {item.id: item for item in items})
        assert resolve_holiday_key("auto", day) == HolidayKey("short", "special")
        assert resolve_holiday_key("auto", date(2026, 12, 28)) is None
        assert resolve_holiday_key("off", day) is None


def test_annual_themes_have_separate_dates_and_notification_art(monkeypatch, tmp_path):
    # 采用与 Android 相同的两段节期。年度款的日期互不重叠，可沿用同一优先级。
    previous = holiday.HolidayTheme("spring_festival_2027", "2027 春节", 10,
                                    lambda day: date(2027, 1, 30) <= day <= date(2027, 2, 20))
    current = holiday.HolidayTheme("spring_festival_2028", "2028 春节", 10,
                                   lambda day: date(2028, 1, 19) <= day <= date(2028, 2, 9))
    for theme in (previous, current):
        monkeypatch.setitem(holiday.HOLIDAY_BY_ID, theme.id, theme)

    for day, expected in (
        (date(2027, 1, 29), None),
        (date(2027, 1, 30), previous.id),
        (date(2027, 2, 20), previous.id),
        (date(2027, 2, 21), None),
        (date(2028, 1, 18), None),
        (date(2028, 1, 19), current.id),
        (date(2028, 2, 9), current.id),
        (date(2028, 2, 10), None),
        (date(2029, 2, 2), None),
        (date(2039, 1, 17), None),
    ):
        assert holiday.holiday_on(day) == expected
        assert resolve_holiday_key("auto", day) == (HolidayKey(expected) if expected else None)

    day = date(2028, 2, 2)
    images = tmp_path / "assets/app/images"
    daily = tmp_path / "assets/screenshot/March7th.png"
    for name in ("spring_festival", current.id):
        (images / name).mkdir(parents=True)
        (images / name / "notification.png").touch()
    assert holiday.notification_logo(tmp_path, day=day, preference="auto") == images / current.id / "notification.png"
    # 手选往年缺图时仅用日常图，即使通用春节图和当年图都存在。
    assert holiday.notification_logo(tmp_path, day=day, preference=previous.id) == daily
    selected = images / previous.id / "notification.png"
    selected.parent.mkdir()
    selected.touch()
    assert holiday.notification_logo(tmp_path, day=day, preference=previous.id) == selected
    assert holiday.notification_logo(tmp_path, day=date(2029, 2, 2), preference="auto") == daily


def test_role_selection_uses_actual_pose_and_mode(monkeypatch):
    event = replace(CHRISTMAS, id="example", sidebar="button", title="branch", gear="figure",
                    evernight_hat="night.webp")
    monkeypatch.setitem(holiday.HOLIDAY_BY_ID, event.id, event)
    key = HolidayKey(event.id, "extra")
    folder = Path("assets/app/images/example")
    for role, selector, name in (
        ("headwear", "default", "hat.webp"),
        ("headwear", "evernight", "night.webp"),
        ("evey", "folded", "folded.webp"),
        ("sidebar", "evernight", "evernight-button.webp"),
        ("title", "light", "light-branch.webp"),
        ("gear", "dark", "dark-figure.webp"),
    ):
        assert key.candidates(role, selector) == (folder / "extra" / name, folder / name)


def test_notification_rechecks_date_and_each_layer_at_send_time(monkeypatch, tmp_path):
    event = replace(CHRISTMAS, variant=lambda day: "extra" if day.day == 25 else None)
    monkeypatch.setitem(holiday.HOLIDAY_BY_ID, event.id, event)
    monkeypatch.setattr(holiday, "date", SimpleNamespace(today=lambda: date(2026, 12, day)))
    original = tmp_path / "assets/screenshot/March7th.png"
    base = tmp_path / "assets/app/images/christmas/notification.png"
    variant = base.parent / "extra/notification.png"
    day = 25
    assert holiday.notification_logo(tmp_path) == original
    variant.parent.mkdir(parents=True)
    base.touch()
    assert holiday.notification_logo(tmp_path) == base
    variant.touch()
    assert holiday.notification_logo(tmp_path) == variant
    assert holiday.notification_logo(tmp_path, preference="off") == original
    assert holiday.notification_logo(tmp_path, day=date(2026, 6, 25), preference="christmas") == variant
    day = 26
    assert holiday.notification_logo(tmp_path) == base
    day = 28
    assert holiday.notification_logo(tmp_path) == original
