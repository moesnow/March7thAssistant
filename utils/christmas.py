"""界面和无界面通知共用的圣诞日期规则。"""
from datetime import date, datetime
from pathlib import Path

from utils.holiday_types import HolidayDefinition


HOLIDAY_NAME = "圣诞节"
ORNAMENT_LABEL = "摇一摇圣诞挂饰"


def is_christmas_day(day: date) -> bool:
    if isinstance(day, datetime):
        day = day.date()
    return day.month == 12 and 24 <= day.day < 28


CHRISTMAS = HolidayDefinition(
    id="christmas", name=HOLIDAY_NAME, priority=20, active=is_christmas_day,
    ornament_label=ORNAMENT_LABEL,
    tints={"light": "#d4edf5", "dark": "#133951", "evernight": "#531f39"},
    sidebar="flake", title="crown", gear="pom", about_mascot="chibi_gift",
)


def notification_logo(root: Path = Path("."), *, day: date | None = None, preference=None) -> Path:
    """发送时选图，保留系统注册图标和用户配置的远程图标。"""
    from utils.holiday import notification_logo as _notification_logo

    # 在此处求值 date.today()，兼容外部测试直接替换 utils.christmas.date。
    return _notification_logo(root, day=date.today() if day is None else day, preference=preference)
