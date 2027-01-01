"""Application icon for the current theme."""


def application_icon_path(evernight=False):
    """Keep the original March 7th icon until the Easter egg is displayed."""
    if not evernight:
        return './assets/logo/March7th.ico'
    return './assets/logo/evernight/icon.ico'


def application_name(evernight):
    return 'Evernight Assistant' if evernight else 'March7th Assistant'


def desktop_name(evernight):
    return '长夜月小助手' if evernight else '三月七小助手'


# 英文名仅用于识别已有快捷方式。多个入口同名冲突时，优先同步原来的中文入口。
STANDARD_DESKTOP_NAMES = (
    desktop_name(False), desktop_name(True),
    application_name(False), application_name(True),
)


def desktop_icon_paths(root):
    """仅接管已使用本次安装内置头像的快捷方式。"""
    from utils.holiday import HOLIDAY_BY_ID, HolidayKey

    icons = {root / application_icon_path(night) for night in (False, True)}
    # 旧的年度款或变体仍是内置图标。只认注册表里的确切路径，不按文件名前缀接管自定义图标。
    for theme in HOLIDAY_BY_ID.values():
        for variant in (None, *theme.logo_variants):
            key = HolidayKey(theme.id, variant)
            for role in ('ordinary', 'evernight'):
                icons.update(root / path for path in key.candidates('logo', role))
    return icons


def sponsor_image_path(evernight, dark):
    if evernight:
        return './assets/app/images/sponsor_evernight.webp'
    return './assets/app/images/sponsor_dark.jpg' if dark else './assets/app/images/sponsor.jpg'
