"""Font preferences applied once, before building the desktop interface."""
import ctypes
import sys

from PySide6.QtGui import QFontDatabase


AUTO_FONT = "auto"
_FONT_KEYS = ("ui_font", "code_font")
_active_families = {}


class _WindowsLogFont(ctypes.Structure):
    """LOGFONTW subset used to let GDI resolve English and localized font aliases."""
    _fields_ = [
        ("lfHeight", ctypes.c_long),
        ("lfWidth", ctypes.c_long),
        ("lfEscapement", ctypes.c_long),
        ("lfOrientation", ctypes.c_long),
        ("lfWeight", ctypes.c_long),
        ("lfItalic", ctypes.c_ubyte),
        ("lfUnderline", ctypes.c_ubyte),
        ("lfStrikeOut", ctypes.c_ubyte),
        ("lfCharSet", ctypes.c_ubyte),
        ("lfOutPrecision", ctypes.c_ubyte),
        ("lfClipPrecision", ctypes.c_ubyte),
        ("lfQuality", ctypes.c_ubyte),
        ("lfPitchAndFamily", ctypes.c_ubyte),
        ("lfFaceName", ctypes.c_wchar * 32),
    ]


def normalize_font_family(value):
    family = value.strip() if isinstance(value, str) else ""
    return family if family and family.casefold() != AUTO_FONT else AUTO_FONT


def _windows_font_alias(family):
    """Return GDI's localized family name for an installed alias, or None."""
    if sys.platform != "win32" or not family or len(family) > 31:
        return None
    try:
        user32 = ctypes.windll.user32
        gdi32 = ctypes.windll.gdi32
        callback_type = ctypes.WINFUNCTYPE(
            ctypes.c_int,
            ctypes.POINTER(_WindowsLogFont),
            ctypes.c_void_p,
            ctypes.c_uint,
            ctypes.c_ssize_t,
        )
        found = []

        @callback_type
        def _record_first(ptr, _font_type, _bits, _lparam):
            name = ptr.contents.lfFaceName
            if name:
                found.append(name)
            return 0

        user32.GetDC.argtypes = (ctypes.c_void_p,)
        user32.GetDC.restype = ctypes.c_void_p
        user32.ReleaseDC.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
        user32.ReleaseDC.restype = ctypes.c_int
        gdi32.EnumFontFamiliesExW.argtypes = (
            ctypes.c_void_p,
            ctypes.POINTER(_WindowsLogFont),
            callback_type,
            ctypes.c_ssize_t,
            ctypes.c_uint,
        )
        gdi32.EnumFontFamiliesExW.restype = ctypes.c_int
        hdc = user32.GetDC(None)
        if not hdc:
            return None
        try:
            logfont = _WindowsLogFont()
            logfont.lfCharSet = 1  # DEFAULT_CHARSET
            logfont.lfFaceName = family
            gdi32.EnumFontFamiliesExW(hdc, ctypes.byref(logfont), _record_first, 0, 0)
        finally:
            user32.ReleaseDC(None, hdc)
        return found[0] if found else None
    except (AttributeError, OSError, TypeError, ValueError, ctypes.ArgumentError):
        return None


def installed_font_families():
    """Return canonical family names keyed case-insensitively, sorted for the picker."""
    return {
        family.casefold(): family
        for family in sorted(QFontDatabase.families(), key=lambda name: (name.casefold(), name))
        if normalize_font_family(family) != AUTO_FONT and family.isprintable()
    }


def resolve_font_family(family, installed=None):
    """Return a selectable canonical family, including GDI's localized aliases."""
    normalized = normalize_font_family(family)
    if normalized == AUTO_FONT:
        return AUTO_FONT
    if installed is None:
        installed = installed_font_families()
    if canonical := installed.get(normalized.casefold()):
        return canonical
    alias = _windows_font_alias(normalized)
    return installed.get(alias.casefold()) if alias else None


def load_font_preferences(config):
    """Keep the startup selection; a later settings save only affects the next launch."""
    global _active_families
    selected = {key: normalize_font_family(config.get_value(key)) for key in _FONT_KEYS}
    installed = installed_font_families() if any(v != AUTO_FONT for v in selected.values()) else {}
    active = {}
    for key, family in selected.items():
        if family == AUTO_FONT:
            continue
        canonical = resolve_font_family(family, installed)
        if canonical is not None:
            active[key] = canonical
    _active_families = active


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
