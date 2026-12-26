"""圣诞外观使用设备本地的 12 月 24 至 27 日。"""
from utils.holiday_types import HolidayDefinition


ORNAMENT_LABEL = "摇一摇圣诞挂饰"


CHRISTMAS = HolidayDefinition(
    id="christmas", priority=20, active=lambda day: day.month == 12 and 24 <= day.day < 28,
    ornament_label=ORNAMENT_LABEL,
    tints={"light": "#d4edf5", "dark": "#133951", "evernight": "#531f39"},
    sidebar="flake", title="crown", gear="pom",
)
