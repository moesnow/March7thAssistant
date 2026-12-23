"""Desktop design tokens from the UI redesign palette and 4 px grid."""
from dataclasses import dataclass


MARCH7TH_PINK = '#f18cb9'
LIGHT_INFO_ICON = '#3978b6'
EVERNIGHT_RED = '#e0656d'
EVERNIGHT_HOVER = '#d56068'
EVERNIGHT_PRESSED = '#c55960'
EVERNIGHT_LAVENDER = '#c8b8f2'


@dataclass(frozen=True)
class Palette:
    brand_pink: str
    deep_pink: str
    accent_ink: str
    sky_blue: str
    success: str
    warning: str
    error: str
    info: str
    chart_series: str
    evernight_accent: str


LIGHT = Palette(
    brand_pink='#c93a76', deep_pink='#c93a76', accent_ink='#9e2459', sky_blue='#64b5ec',
    success='#0f7b0f', warning='#9d5d00', error='#c42b1c', info='#005fb8',
    chart_series='#c93a76', evernight_accent=EVERNIGHT_RED,
)
DARK = Palette(
    brand_pink='#f5a3c7', deep_pink='#f5a3c7', accent_ink='#f5a3c7', sky_blue='#7cc3f2',
    success='#6ccb5f', warning='#fce100', error='#ff99a4', info='#99c9ff',
    chart_series='#dc6299', evernight_accent=EVERNIGHT_RED,
)

GRID = 4
PAGE_MARGIN = 32
CARD_SPACING = 12
CARD_PADDING = 16
SETTING_ROW_MIN_HEIGHT = 52

CARD_RADIUS = 8
GREETING_RADIUS = 12
CONTROL_RADIUS = 5
PILL_RADIUS_MIN = 11
PILL_RADIUS_MAX = 16
DIALOG_RADIUS = 12
