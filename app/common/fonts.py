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
    # Fixed-width escapes keep HTML from interpreting tags/entities, without
    # leaving a terminator space in the name when Qt parses the CSS.
    text = (family.replace("\\", "\\\\").replace("'", "\\'")
            .replace("<", r"\00003c").replace(">", r"\00003e").replace("&", r"\000026"))
    return f"'{text}'"


def install_fluent_font_escaping():
    """Escape QFluentWidgets' font substitution without changing its QFont inputs."""
    from qfluentwidgets.common import style_sheet

    if getattr(style_sheet.QssTemplate, "_m7a_escapes_font_families", False):
        return

    # QFluentWidgets 1.11.3 wraps names in single quotes without escaping them.
    # Replace only its font variable, preserving the renderer and theme slots.
    class FontFamilyQssTemplate(style_sheet.QssTemplate):
        _m7a_escapes_font_families = True

        def safe_substitute(self, mapping=(), /, **kwargs):
            if "FontFamilies" in mapping:
                config = style_sheet.qconfig
                families = config.get(config.fontFamilies)
                mapping = {**mapping, "FontFamilies": ", ".join(map(_css_family, families))}
            return super().safe_substitute(mapping, **kwargs)

    style_sheet.QssTemplate = FontFamilyQssTemplate


def ui_font_css(default=None):
    families = ui_font_families()
    return ", ".join(map(_css_family, families)) if families else default


def mono_font_css(default):
    selected = _active_families.get("code_font")
    return f"{_css_family(selected)}, {default}" if selected else default
