"""Session accents shared by Fluent controls and embedded HTML."""
from PySide6.QtGui import QColor
from qfluentwidgets import isDarkTheme, qconfig, themeColor
from qfluentwidgets.common.style_sheet import getStyleSheet, styleSheetManager, ThemeColor

from .design_tokens import DARK, EVERNIGHT_HOVER, EVERNIGHT_PRESSED, EVERNIGHT_RED, LIGHT, MARCH7TH_PINK


def is_evernight():
    return qconfig.get(qconfig.themeColor).name() == EVERNIGHT_RED


# Fluent forces HSV brightness to 100% in dark mode, including in hand-painted
# switches and progress bars. Supply the Long Night tones at their common lookup.
_fluent_color = ThemeColor.color
_evernight_colors = {
    ThemeColor.PRIMARY: EVERNIGHT_RED,
    ThemeColor.DARK_1: EVERNIGHT_HOVER,
    ThemeColor.DARK_2: EVERNIGHT_PRESSED,
    ThemeColor.DARK_3: QColor(EVERNIGHT_RED).darker(140).name(),
    ThemeColor.LIGHT_1: QColor(EVERNIGHT_RED).lighter(108).name(),
    ThemeColor.LIGHT_2: QColor(EVERNIGHT_RED).lighter(116).name(),
    ThemeColor.LIGHT_3: QColor(EVERNIGHT_RED).lighter(125).name(),
}


def _evernight_color(role):
    return QColor(_evernight_colors[role])


def _select_fluent_palette(color):
    ThemeColor.color = _evernight_color if QColor(color).name() == EVERNIGHT_RED else _fluent_color


qconfig.themeColor.valueChanged.connect(_select_fluent_palette)
_select_fluent_palette(qconfig.get(qconfig.themeColor))


def default_accent_color(dark=None, *, evernight=False):
    """Fluent themeColor seed for each palette.

    Light mode uses deep pink so native Fluent controls match redesigned buttons
    and meet contrast on white; dark mode keeps MARCH7TH_PINK so Fluent derives
    a soft pastel pink (#ffa5cd) instead of an oversaturated neon pink.
    """
    if evernight:
        return EVERNIGHT_RED
    if dark is None:
        dark = isDarkTheme()
    return MARCH7TH_PINK if dark else LIGHT.deep_pink


def set_accent_color(color, *, refresh_styles=True):
    """Change the accent without repolishing unchanged parent style sheets."""
    qconfig.set(qconfig.themeColor, QColor(color), save=False)
    if not refresh_styles:
        return
    for widget, source in list(styleSheetManager.items()):
        try:
            if widget.visibleRegion().isNull():
                # Fluent's existing paint watcher refreshes hidden controls on demand.
                widget.setProperty('dirty-qss', True)
            else:
                style = getStyleSheet(source)
                widget.setProperty('dirty-qss', False)
                if widget.styleSheet().rstrip() != style.rstrip():
                    widget.setStyleSheet(style)
                widget.update()  # Navigation icons and indicators read themeColor in paintEvent.
        except RuntimeError:
            # Match Fluent's handling of widgets whose C++ objects have been deleted.
            styleSheetManager.deregister(widget)


def accent_color(default=None, *, dark=None):
    # Embedded HTML follows the same accent as native Long Night controls.
    if is_evernight():
        return themeColor().name()
    if default is not None:
        return default
    palette = DARK if (isDarkTheme() if dark is None else dark) else LIGHT
    return palette.accent_ink


def accent_html(content, *, dark=None):
    color = QColor(accent_color(dark=dark))
    return content.replace(MARCH7TH_PINK, color.name()).replace(
        'rgba(241, 140, 185,', f'rgba({color.red()}, {color.green()}, {color.blue()},')
