"""节日限定外观注册表与统一生效判断（无界面依赖）。"""
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from utils.christmas import is_christmas_day

HOLIDAY_AUTO = "auto"
HOLIDAY_OFF = "off"
HOLIDAY_CHRISTMAS = "christmas"


@dataclass(frozen=True)
class HolidayTheme:
    """单个节日限定外观的定义。新增节日时只需追加到 HOLIDAY_THEMES。"""

    id: str
    name: str  # 源语言文案（msgid），界面显示时翻译
    priority: int
    active: Callable[[date], bool]
    ornament_label: str = ""
    sidebar: str | None = None
    title: str | None = None
    gear: str | None = None
    about_mascot: str | None = None
    tints: dict[str, str] = field(default_factory=dict)


HOLIDAY_THEMES: tuple[HolidayTheme, ...] = (
    HolidayTheme(
        HOLIDAY_CHRISTMAS,
        "圣诞节",
        10,
        is_christmas_day,
        ornament_label="摇一摇圣诞挂饰",
        sidebar="flake",
        title="crown",
        gear="pom",
        about_mascot="chibi_gift",
        tints={"light": "#d4edf5", "dark": "#133951", "evernight": "#531f39"},
    ),
)

HOLIDAY_BY_ID: dict[str, HolidayTheme] = {theme.id: theme for theme in HOLIDAY_THEMES}

HOLIDAY_MODE_LABELS: dict[str, str] = {
    HOLIDAY_AUTO: "跟随节日",
    HOLIDAY_OFF: "关闭",
}


def _to_date(day: date) -> date:
    return day.date() if isinstance(day, datetime) else day


def holiday_options(themes: tuple[HolidayTheme, ...] = HOLIDAY_THEMES) -> tuple[tuple[str, str], ...]:
    """返回设置下拉框的有序选项 (配置值, 源语言标签 msgid)。"""
    return (
        (HOLIDAY_AUTO, HOLIDAY_MODE_LABELS[HOLIDAY_AUTO]),
        (HOLIDAY_OFF, HOLIDAY_MODE_LABELS[HOLIDAY_OFF]),
        *((theme.id, theme.name) for theme in themes),
    )


def normalize_holiday_preference(value, themes: tuple[HolidayTheme, ...] = HOLIDAY_THEMES) -> str:
    """规整配置值；旧版缺失、空值或未识别的节日 ID 统一回退为跟随节日。"""
    if isinstance(value, str):
        if value in (HOLIDAY_AUTO, HOLIDAY_OFF):
            return value
        if any(theme.id == value for theme in themes):
            return value
    return HOLIDAY_AUTO


def holiday_on(day: date, themes: tuple[HolidayTheme, ...] = HOLIDAY_THEMES) -> str | None:
    """按本地日期选择当天应生效的节日 ID；多个命中时取 priority 最大者。"""
    target = _to_date(day)
    matched = [theme for theme in themes if theme.active(target)]
    if not matched:
        return None
    return max(matched, key=lambda theme: theme.priority).id


def resolve_holiday(
    preference,
    day: date,
    themes: tuple[HolidayTheme, ...] = HOLIDAY_THEMES,
) -> str | None:
    """统一合并用户手动配置与日期规则，返回当前生效的节日 ID 或 None。"""
    pref = normalize_holiday_preference(preference, themes)
    if pref == HOLIDAY_OFF:
        return None
    if pref == HOLIDAY_AUTO:
        return holiday_on(day, themes)
    return pref


def configured_holiday_preference(config=None, themes: tuple[HolidayTheme, ...] = HOLIDAY_THEMES) -> str:
    """读取已保存的节日限定外观配置，兼容不含该键的旧配置。"""
    if config is None:
        try:
            from module.config import cfg
            config = cfg
        except Exception:
            return HOLIDAY_AUTO
    getter = getattr(config, "get_value", None)
    if callable(getter):
        raw = getter("ui_holiday_theme", HOLIDAY_AUTO)
    elif isinstance(config, dict):
        raw = config.get("ui_holiday_theme", HOLIDAY_AUTO)
    else:
        raw = HOLIDAY_AUTO
    return normalize_holiday_preference(raw, themes)


def notification_logo(root: Path = Path("."), *, day: date | None = None, preference=None) -> Path:
    """发送时选图，统一遵循节日限定外观配置并保留系统注册图标与远程图标。"""
    target_day = date.today() if day is None else _to_date(day)
    pref = configured_holiday_preference() if preference is None else preference
    active = resolve_holiday(pref, target_day)
    if active:
        festive = root / f"assets/app/images/{active}/notification.png"
        if festive.is_file():
            return festive
    return root / "assets/screenshot/March7th.png"
