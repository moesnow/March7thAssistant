"""节日只按设备当地日期选择，与游戏日、任务调度和用户的主题设置无关。"""
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from utils.christmas import CHRISTMAS
from utils.holiday_types import HolidayDefinition


# 数值越大越优先。每项用独立的优先级，重叠时不依赖登记顺序。
DEFINITIONS = (CHRISTMAS,)
HOLIDAYS = {item.id: item for item in DEFINITIONS}


@dataclass(frozen=True)
class HolidayKey:
    id: str
    variant: str | None = None

    @property
    def definition(self) -> HolidayDefinition:
        return HOLIDAYS[self.id]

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
        if self.variant:
            return folder / self.variant / name, folder / name
        return (folder / name,)


def holiday_on(day: date) -> HolidayKey | None:
    active = (item for item in HOLIDAYS.values() if item.active(day))
    selected = max(active, key=lambda item: item.priority, default=None)
    if selected is None:
        return None
    return HolidayKey(selected.id, selected.variant(day) if selected.variant else None)


def notification_logo(root: Path = Path(".")) -> Path:
    """发送时选图，保留系统注册图标和用户配置的远程图标。"""
    if key := holiday_on(date.today()):
        for path in key.candidates("notification"):
            if (root / path).is_file():
                return root / path
    return root / "assets/screenshot/March7th.png"
