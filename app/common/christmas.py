"""圣诞外观兼容入口，实际状态与刷新统一交由 app.common.holiday 管理。"""
from datetime import date, datetime

from app.common.holiday import HOLIDAY_CHRISTMAS, HolidayClock, current_holiday, holiday_clock


def _local_now():
    return datetime.now()


def is_christmas(day: date | None = None, *, preference=None) -> bool:
    return current_holiday(day, preference=preference) == HOLIDAY_CHRISTMAS


ChristmasClock = HolidayClock


def christmas_clock() -> HolidayClock:
    """保留兼容入口，与 holiday_clock() 共用同一个时钟实例。"""
    return holiday_clock()
