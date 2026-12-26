"""只检查本地日历和相对路径，通知发送无需启动 Qt。"""
from dataclasses import replace
from datetime import date
from pathlib import Path
from types import SimpleNamespace

from utils import holiday
from utils.christmas import CHRISTMAS
from utils.holiday import HolidayKey, holiday_on


def test_holidays_have_distinct_ids_and_priorities():
    definitions = holiday.DEFINITIONS
    assert len({item.id for item in definitions}) == len(definitions)
    assert len({item.priority for item in definitions}) == len(definitions)


def test_overlap_selects_winner_before_its_variant(monkeypatch):
    def unexpected_variant(day):
        raise AssertionError("不应计算未胜出活动的变体")

    day = date(2026, 12, 25)
    low = replace(CHRISTMAS, id="long", priority=1, variant=unexpected_variant)
    high = replace(CHRISTMAS, id="short", priority=2, variant=lambda value: str(value.year))
    for items in ((low, high), (high, low)):
        monkeypatch.setattr(holiday, "HOLIDAYS", {item.id: item for item in items})
        assert holiday_on(day) == HolidayKey("short", "2026")
        assert holiday_on(date(2026, 12, 28)) is None


def test_role_selection_uses_actual_pose_and_mode(monkeypatch):
    event = replace(CHRISTMAS, id="example", sidebar="button", title="branch", gear="figure",
                    evernight_hat="night.webp")
    monkeypatch.setitem(holiday.HOLIDAYS, event.id, event)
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
    monkeypatch.setitem(holiday.HOLIDAYS, event.id, event)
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
    day = 26
    assert holiday.notification_logo(tmp_path) == base
    day = 28
    assert holiday.notification_logo(tmp_path) == original
