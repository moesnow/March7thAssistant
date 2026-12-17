# coding: utf-8
from enum import Enum
from functools import lru_cache

from PySide6.QtCore import QRectF
from PySide6.QtGui import QPainter
from PySide6.QtSvg import QSvgRenderer
from qfluentwidgets import FluentIconBase, getIconColor, IconWidget, InfoBarIcon, Theme, isDarkTheme, themeColor
from qfluentwidgets.common.icon import drawIcon, writeSvg

from .accent import is_evernight
from .design_tokens import DARK, EVERNIGHT_LAVENDER, LIGHT_INFO_ICON


class NoticeIcon(IconWidget):
    """普通信息使用当前主题的信息色，保留 Fluent 随明暗切换的中心符号。"""

    def __init__(self, icon, parent=None, *, evernight=None, accent=False):
        super().__init__(parent)
        self.setIcon(icon)
        self.evernight = evernight
        self.accent = accent
        self.setFixedSize(16, 16)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        # 浮动提示替换业务图标后，仍需保留图标位的内边距。
        rect = QRectF(self.contentsRect())
        if self._icon == InfoBarIcon.WARNING:
            # pages.style 通过 pages.common 引用 NoticeIcon，绘制时再导入。
            from app.pages import style
            style.glyph(painter, "triangle", rect, style.status_line("warning"))
            return
        attributes = {}
        if self._icon == InfoBarIcon.INFORMATION:
            night = is_evernight() if self.evernight is None else self.evernight
            if night:
                fill = EVERNIGHT_LAVENDER
            elif self.accent:
                # 更新日志的 IMPORTANT 是强调块，与普通 NOTE 共用图形。
                fill = themeColor().name()
            else:
                fill = DARK.info if isDarkTheme() else LIGHT_INFO_ICON
            attributes = dict(indexes=[0], fill=fill)
        drawIcon(self._icon, painter, rect, **attributes)


@lru_cache(maxsize=64)
def _tinted_svg(path, fill):
    return QSvgRenderer(writeSvg(path, fill=fill).encode())


def paint_tinted_icon(symbol, painter, rect, color):
    """总览与侧栏重绘时复用已解析的图标。主题或前景色改变会使用新的缓存项。"""
    path = symbol.path()
    if path.endswith('.svg'):
        _tinted_svg(path, color.name()).render(painter, QRectF(rect))
    else:
        symbol.icon(color=color).paint(painter, rect)


class UiIcon(FluentIconBase, Enum):
    """通用 UI 图标，补充 qfluentwidgets 内置 FluentIcon 未覆盖的语义。

    图标来自 Fluent UI System Icons（Microsoft，MIT），由 assets/scripts/fetch_icons.py
    下载并生成黑白双版，明亮/暗色主题自动切换。
    """

    FLASH = "flash"
    BATTERY_CHARGE = "battery-charge"
    DROP = "drop"
    BEAKER = "beaker"
    REPEAT = "arrow-repeat-all"
    REFRESH = "arrow-clockwise"
    PEOPLE = "people"
    PEOPLE_CHECKMARK = "people-checkmark"
    PEOPLE_LIST = "people-list"
    PEOPLE_LINK = "people-link"
    PEOPLE_SWAP = "people-swap"
    PEOPLE_TEAM = "people-team"
    PEOPLE_CHAT = "people-chat"
    TARGET = "target"
    TARGET_ARROW = "target-arrow"
    DIAMOND = "diamond"
    CUBE = "cube"
    PLANET = "planet"
    GIFT = "gift"
    SEND = "send"
    SEND_COPY = "send-copy"
    CLIPBOARD_TASK = "clipboard-task"
    CROWN = "crown"
    TROPHY = "trophy"
    TICKET = "ticket-horizontal"
    SPARKLE = "sparkle"
    BOX = "box"
    STACK = "stack"
    COIN = "coin-multiple"
    COIN_STACK = "coin-stack"
    MONEY = "money"
    WAND = "wand"
    OPTIONS = "options"
    GAUGE = "gauge"
    ROCKET = "rocket"
    CLOCK = "clock"
    TIMER = "timer"
    HOURGLASS = "hourglass"
    FILTER = "filter"
    MERGE = "merge"
    CLOUD = "cloud"
    CLOUD_DOWNLOAD = "cloud-arrow-down"
    CLOUD_SYNC = "cloud-sync"
    EYE_OFF = "eye-off"
    KEYBOARD = "keyboard"
    KEY = "key"
    CHART = "chart-multiple"
    SPEAKER = "speaker-2"
    MEGAPHONE = "megaphone"
    MEGAPHONE_CIRCLE = "megaphone-circle"
    MEGAPHONE_LOUD = "megaphone-loud"
    MIC = "mic"
    SOUND_WAVE = "sound-wave-circle"
    PLUG = "plug-connected"
    LIST = "list"
    PIN = "pin"
    LEAF = "leaf-two"
    COMPASS = "compass-true-north"
    MAP = "map"
    FOOD = "food"
    BOOKMARK = "bookmark"
    SERVER = "server"
    QUESTION = "question"
    TOOLBOX = "toolbox"
    HISTORY = "history"
    LINK = "link"
    TAP = "tap-single"
    PHONE = "phone"
    PERSON = "person"
    STAR = "star"
    IMPORT = "arrow-import"
    EXPORT = "arrow-export"
    SELECT_ALL = "select-all-on"
    DESKTOP = "desktop"
    WINDOW_MULTIPLE = "window-multiple"

    def path(self, theme=Theme.AUTO):
        return f"./assets/app/images/icons/ui/{self.value}_{getIconColor(theme)}.svg"


class BrandIcon(FluentIconBase, Enum):
    """品牌 logo，仅用于标识对应产品/服务。

    来源：Simple Icons（CC0-1.0）、Tabler Icons（MIT）、TDesign Icons（MIT）、
    IconPark Outline（Apache-2.0），由 assets/scripts/fetch_icons.py 下载并生成黑白双版。
    商标权归属各公司，请勿改作他用。
    """

    WINDOWS = "windows"
    TELEGRAM = "telegram"
    MATRIX = "matrix"
    DISCORD = "discord"
    QQ = "qq"
    BILIBILI = "bilibili"
    DINGTALK = "dingtalk"
    WECOM = "wecom"
    LARK = "lark"

    def path(self, theme=Theme.AUTO):
        return f"./assets/app/images/icons/brand/{self.value}_{getIconColor(theme)}.svg"
