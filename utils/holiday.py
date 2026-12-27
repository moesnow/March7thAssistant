"""节日限定外观注册表与统一生效判断（无界面依赖）。"""
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from utils.christmas import CHRISTMAS
from utils.holiday_types import HolidayDefinition

HOLIDAY_AUTO = "auto"
HOLIDAY_OFF = "off"
HOLIDAY_CHRISTMAS = CHRISTMAS.id

# 沿用设置页的定义类型和注册入口，节日特有的文案、素材与日期放在各自模块。
HolidayTheme = HolidayDefinition
# 可独立手选的年度外观各占一项。日期只决定自动启用时间，不改变保存的 ID。
HOLIDAY_THEMES: tuple[HolidayDefinition, ...] = (CHRISTMAS,)
HOLIDAY_BY_ID: dict[str, HolidayTheme] = {theme.id: theme for theme in HOLIDAY_THEMES}

HOLIDAY_MODE_LABELS: dict[str, str] = {
    HOLIDAY_AUTO: "跟随节日",
    HOLIDAY_OFF: "关闭",
}


@dataclass(frozen=True)
class HolidayKey:
    id: str
    variant: str | None = None

    @property
    def definition(self) -> HolidayDefinition:
        return HOLIDAY_BY_ID[self.id]

    def candidates(self, role: str, selector: str = "default") -> tuple[Path, ...]:
        """逐项优先用变体，是否能加载由对应客户端决定。"""
        if role == "logo":
            folder = Path("assets/logo")
            if selector == "evernight":
                folder /= "evernight"
            base = folder / f"{self.id}.ico"
            if self.variant:
                return folder / f"{self.id}_{self.variant}.ico", base
            return (base,)
        folder = Path("assets/app/images") / self.id
        name = self.definition.image_name(role, selector)
        if name is None:
            return ()
        if self.variant:
            return folder / self.variant / name, folder / name
        return (folder / name,)


def _to_date(day: date) -> date:
    return day.date() if isinstance(day, datetime) else day


def holiday_options(themes: tuple[HolidayTheme, ...] | None = None) -> tuple[tuple[str, str], ...]:
    """返回设置下拉框的有序选项 (配置值, 源语言标签 msgid)。"""
    registered = HOLIDAY_BY_ID.values() if themes is None else themes
    return (
        (HOLIDAY_AUTO, HOLIDAY_MODE_LABELS[HOLIDAY_AUTO]),
        (HOLIDAY_OFF, HOLIDAY_MODE_LABELS[HOLIDAY_OFF]),
        *((theme.id, theme.name) for theme in registered),
    )


def normalize_holiday_preference(value, themes: tuple[HolidayTheme, ...] | None = None) -> str:
    """规整配置值；旧版缺失、空值或未识别的节日 ID 统一回退为跟随节日。"""
    if isinstance(value, str):
        if value in (HOLIDAY_AUTO, HOLIDAY_OFF):
            return value
        ids = HOLIDAY_BY_ID if themes is None else (theme.id for theme in themes)
        if value in ids:
            return value
    return HOLIDAY_AUTO


def holiday_on(day: date, themes: tuple[HolidayTheme, ...] | None = None) -> str | None:
    """按本地日期选择当天应生效的节日 ID；多个命中时取 priority 最大者。"""
    target = _to_date(day)
    registered = HOLIDAY_BY_ID.values() if themes is None else themes
    matched = [theme for theme in registered if theme.active(target)]
    if not matched:
        return None
    return max(matched, key=lambda theme: theme.priority).id


def resolve_holiday(
    preference,
    day: date,
    themes: tuple[HolidayTheme, ...] | None = None,
) -> str | None:
    """统一合并用户手动配置与日期规则，返回当前生效的节日 ID 或 None。"""
    pref = normalize_holiday_preference(preference, themes)
    if pref == HOLIDAY_OFF:
        return None
    if pref == HOLIDAY_AUTO:
        return holiday_on(day, themes)
    return pref


def resolve_holiday_key(preference, day: date) -> HolidayKey | None:
    """先按设置和日期选定节日，再为它选择当天的变体。手动指定只跳过节期限制。"""
    target = _to_date(day)
    active = resolve_holiday(preference, target)
    if active is None:
        return None
    theme = HOLIDAY_BY_ID[active]
    return HolidayKey(active, theme.variant(target) if theme.variant else None)


def configured_holiday_preference(config=None, themes: tuple[HolidayTheme, ...] | None = None) -> str:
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
    if key := resolve_holiday_key(pref, target_day):
        for path in key.candidates("notification"):
            if (root / path).is_file():
                return root / path
    return root / "assets/screenshot/March7th.png"
