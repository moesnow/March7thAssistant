"""Font preferences applied once, before building the desktop interface."""
import sys

from PySide6.QtGui import QFontDatabase


AUTO_FONT = "auto"
_FONT_KEYS = ("ui_font", "code_font")
_active_families = {}


def normalize_font_family(value):
    family = value.strip() if isinstance(value, str) else ""
    return family if family and family.casefold() != AUTO_FONT else AUTO_FONT


def installed_font_families():
    """Return canonical family names keyed case-insensitively, sorted for the picker."""
    return {
        family.casefold(): family
        for family in sorted(QFontDatabase.families(), key=lambda name: (name.casefold(), name))
        if normalize_font_family(family) != AUTO_FONT and family.isprintable()
    }


def load_font_preferences(config):
    """Keep the startup selection; a later settings save only affects the next launch."""
    global _active_families
    selected = {key: normalize_font_family(config.get_value(key)).casefold() for key in _FONT_KEYS}
    installed = installed_font_families() if any(v != AUTO_FONT for v in selected.values()) else {}
    _active_families = {key: installed[family] for key, family in selected.items() if family in installed}


def _prepend(family, defaults):
    return (family, *(name for name in defaults if name.casefold() != family.casefold()))


def ui_font_families():
    selected = _active_families.get("ui_font")
    if selected is None:
        return ()
    if sys.platform == "darwin":
        defaults = ("PingFang SC", ".AppleSystemUIFont")
    elif sys.platform == "win32":
        defaults = ("Segoe UI", "Microsoft YaHei", "Malgun Gothic")
    else:
        defaults = ("Noto Sans", "Noto Sans CJK SC", "Noto Sans CJK KR")
    return _prepend(selected, defaults)


def mono_font_families(defaults):
    selected = _active_families.get("code_font")
    return _prepend(selected, defaults) if selected else tuple(defaults)


def _css_family(family):
    # Escape the quote for Qt's CSS parser and angle brackets for CSS in rich text.
    text = family.replace("\\", "\\\\").replace("'", "\\'").replace("<", r"\3c ").replace(">", r"\3e ")
    return f"'{text}'"


def ui_font_css(default=None):
    families = ui_font_families()
    return ", ".join(map(_css_family, families)) if families else default


def mono_font_css(default):
    selected = _active_families.get("code_font")
    return f"{_css_family(selected)}, {default}" if selected else default
