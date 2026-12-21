"""Configurable interface and code/log fonts with cross-platform fallbacks."""
import sys


AUTO_FONT = "auto"

_UI_FONT_FALLBACKS = (
    "Segoe UI",
    "Microsoft YaHei UI",
    "Microsoft YaHei",
    "PingFang SC",
    "Noto Sans CJK SC",
)
_MONO_FONT_FALLBACKS = (
    "Cascadia Mono",
    "Consolas",
    "Menlo",
    "DejaVu Sans Mono",
    "Microsoft YaHei UI",
    "Microsoft YaHei",
    "PingFang SC",
)


def normalize_font_family(value):
    """Treat blank values and ``auto`` as the platform default."""
    text = str(value or "").strip()
    if not text or text.casefold() == AUTO_FONT:
        return AUTO_FONT
    return text


def configured_font_family(configname):
    """Read the selected family without saving anything back to the config."""
    try:
        from module.config import cfg
        return normalize_font_family(cfg.get_value(configname, AUTO_FONT))
    except Exception:
        return AUTO_FONT


def _with_fallbacks(selected, fallbacks):
    return (selected,) + tuple(family for family in fallbacks if family != selected)


def default_ui_font_families():
    if sys.platform == "darwin":
        return ("PingFang SC",)
    return ("Segoe UI", "Microsoft YaHei", "PingFang SC")


def ui_font_families():
    selected = configured_font_family("ui_font")
    if selected == AUTO_FONT:
        return default_ui_font_families()
    return _with_fallbacks(selected, _UI_FONT_FALLBACKS)


def mono_font_families(default=None):
    selected = configured_font_family("code_font")
    if selected == AUTO_FONT:
        if default is not None:
            return tuple(default)
        if sys.platform == "darwin":
            return ("Menlo", "PingFang SC")
        return ("Cascadia Mono", "Consolas", "Menlo", "DejaVu Sans Mono",
                "Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC")
    return _with_fallbacks(selected, _MONO_FONT_FALLBACKS)


def _css_families(families):
    return ", ".join(
        "'" + str(family).replace("\\", "\\\\").replace("'", "\\'") + "'"
        for family in families
    )


def default_ui_font_css():
    if sys.platform == "darwin":
        return "'PingFang SC', '.AppleSystemUIFont'"
    return "'Segoe UI', 'Microsoft YaHei', 'PingFang SC'"


def ui_font_css(default=None):
    """Return the selected UI font chain, or the caller's original default."""
    if configured_font_family("ui_font") == AUTO_FONT:
        return default if default is not None else default_ui_font_css()
    return _css_families(ui_font_families())


def mono_font_css(default=None, generic=None):
    """Return the selected code font chain, with an optional CSS generic."""
    if configured_font_family("code_font") == AUTO_FONT:
        if default is not None:
            return default
        css = _css_families(mono_font_families())
    else:
        css = _css_families(mono_font_families())
    return f"{css}, {generic}" if generic else css


def ui_font_face(default):
    selected = configured_font_family("ui_font")
    return default if selected == AUTO_FONT else selected


def code_font_face(default):
    selected = configured_font_family("code_font")
    return default if selected == AUTO_FONT else selected
