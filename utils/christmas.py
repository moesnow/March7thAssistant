"""界面和无界面通知共用的本地日历规则。"""
from datetime import date
from pathlib import Path


def is_christmas_day(day: date) -> bool:
    return day.month == 12 and 24 <= day.day < 28


def notification_logo(root: Path = Path(".")) -> Path:
    """发送时选图，保留系统注册图标和用户配置的远程图标。"""
    if is_christmas_day(date.today()):
        festive = root / "assets/app/images/christmas/notification.png"
        if festive.is_file():
            return festive
    return root / "assets/screenshot/March7th.png"
