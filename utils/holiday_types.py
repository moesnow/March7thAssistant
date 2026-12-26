"""节日声明只含本地日历和素材参数，通知进程也可加载。"""
from collections.abc import Callable
from dataclasses import dataclass
from datetime import date


@dataclass(frozen=True)
class HolidayDefinition:
    id: str
    priority: int
    active: Callable[[date], bool]
    ornament_label: str
    tints: dict[str, str]
    sidebar: str
    title: str
    gear: str
    evernight_hat: str | None = None
    pivot: tuple[float, float] = (129.28, 32.55)
    variant: Callable[[date], str | None] | None = None

    def image_name(self, role: str, selector: str) -> str:
        """按用途选择文件。头饰跟随最终原图，忆灵跟随姿势，其余装饰跟随显示模式。"""
        if role == "headwear":
            if selector == "evernight" and self.evernight_hat:
                return self.evernight_hat
            return "hat.webp"
        if role == "evey":
            return f"{selector}.webp"
        if role == "notification":
            return "notification.png"
        motifs = {"sidebar": self.sidebar, "title": self.title, "gear": self.gear,
                  "banner": "banner", "ornament": "ornament"}
        return f"{selector}-{motifs[role]}.webp"
