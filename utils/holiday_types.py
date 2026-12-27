"""节日声明只含本地日历和素材参数，通知进程也可加载。"""
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date


@dataclass(frozen=True)
class HolidayDefinition:
    """节日的设置名称、日期规则和各位置的素材参数。"""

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
    evernight_hat: str | None = None
    pivot: tuple[float, float] = (129.28, 32.55)
    variant: Callable[[date], str | None] | None = None
    # 仅列出有独立 ICO 的变体，便于跨日或重启后准确识别旧快捷方式，避免匹配用户自选图标。
    logo_variants: tuple[str, ...] = ()

    def image_name(self, role: str, selector: str) -> str | None:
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
        suffix = motifs[role]
        return f"{selector}-{suffix}.webp" if suffix else None
