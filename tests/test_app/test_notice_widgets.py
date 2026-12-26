import ast
from pathlib import Path

import pytest
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QWidget
from qfluentwidgets import FluentIcon, InfoBarIcon, InfoBarPosition, Theme, qconfig, setTheme, setThemeColor

from app.common.design_tokens import DARK, EVERNIGHT_LAVENDER, EVERNIGHT_RED, LIGHT, LIGHT_INFO_ICON, MARCH7TH_PINK
from app.common.icon import NoticeIcon
from app.common.notice import NoticeLevel
from app.components.notice_bar import InfoBar, NoticeBar, show_notice
from app.pages.common import NoticeStrip


def test_floating_notices_use_project_infobar():
    # 第三方警告和项目警告返回同一个枚举，但第三方画的是圆形图标。
    app = Path(__file__).resolve().parents[2] / "app"
    violations = []
    for path in app.rglob("*.py"):
        if path == app / "components" / "notice_bar.py":
            continue
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "qfluentwidgets":
                if any(alias.name == "InfoBar" for alias in node.names):
                    violations.append(f"{path.relative_to(app)}:{node.lineno}")
    assert not violations, f"请从 app.components.notice_bar 导入 InfoBar 或 show_notice：{violations}"


def _render_icon(widget):
    image = QImage(widget.size(), QImage.Format.Format_ARGB32)
    image.fill(0)
    widget.render(image, renderFlags=QWidget.RenderFlag(0))
    return image


def test_embedded_notices_default_to_info(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    bar = NoticeBar(parent=parent)
    strip = NoticeStrip(parent)
    assert bar.iconWidget._icon == strip.iconWidget._icon == InfoBarIcon.INFORMATION


@pytest.mark.parametrize(("theme", "accent", "palette", "info_color"), [
    (Theme.LIGHT, LIGHT.deep_pink, LIGHT, LIGHT_INFO_ICON),
    (Theme.DARK, MARCH7TH_PINK, DARK, DARK.info),
    (Theme.DARK, EVERNIGHT_RED, DARK, EVERNIGHT_LAVENDER),
])
def test_status_icons_keep_their_shape_and_color(qtbot, theme, accent, palette, info_color):
    previous = qconfig.get(qconfig.themeMode), qconfig.get(qconfig.themeColor)
    parent = QWidget()
    qtbot.addWidget(parent)
    bar = NoticeBar(parent=parent, accent=True)
    strip = NoticeStrip(parent)
    try:
        setTheme(theme)
        setThemeColor(accent)
        for level, icon, color in (
            (NoticeLevel.INFO, InfoBarIcon.INFORMATION, info_color),
            (NoticeLevel.WARNING, InfoBarIcon.WARNING, palette.warning),
            (NoticeLevel.ERROR, InfoBarIcon.ERROR, palette.error),
            (NoticeLevel.SUCCESS, InfoBarIcon.SUCCESS, palette.success),
        ):
            bar.setIcon(icon)
            strip.setKind(level.value, accent == EVERNIGHT_RED)
            assert strip.iconWidget._icon == icon
            image = _render_icon(bar.iconWidget)
            assert image == _render_icon(strip.iconWidget)
            floating = show_notice(level, "提示", parent=parent, duration=-1, position=InfoBarPosition.NONE)
            direct = InfoBar(icon, "", "提示", parent=parent)
            floating_image = _render_icon(floating.iconWidget)
            assert _render_icon(direct.iconWidget) == floating_image
            for rendered in (image, floating_image):
                # 警告三角的左上角留空，底边使用主题警告色。圆形在左侧上下两处都有底色。
                x, y = rendered.width() // 2 - 5, rendered.height() // 2
                if level is NoticeLevel.WARNING:
                    assert rendered.pixelColor(x, y - 5).alpha() == 0
                    edge = rendered.pixelColor(x, y + 5)
                    assert edge.alpha() > 128
                    # 抗锯齿边缘的半透明像素在还原 RGB 时会有取整误差。
                    assert edge.getRgb()[:3] == pytest.approx(QColor(color).getRgb()[:3], abs=1)
                else:
                    assert rendered.pixelColor(x, y + 3).name() == color
                    assert rendered.pixelColor(x, y - 3).name() == color
    finally:
        setTheme(previous[0])
        setThemeColor(previous[1])


def test_update_note_uses_info_color_but_important_keeps_accent(qtbot):
    from app.card.messagebox_custom import UpdateAlertCard

    previous = qconfig.get(qconfig.themeMode), qconfig.get(qconfig.themeColor)
    parent = QWidget()
    qtbot.addWidget(parent)
    try:
        setTheme(Theme.LIGHT)
        setThemeColor(LIGHT.deep_pink)
        for kind, color in (("note", LIGHT_INFO_ICON), ("important", LIGHT.deep_pink)):
            alert = UpdateAlertCard(kind, "更新说明", lambda _: None, parent)
            assert _render_icon(alert.iconWidget).pixelColor(3, 8).name() == color
    finally:
        setTheme(previous[0])
        setThemeColor(previous[1])


def test_legacy_bar_preserves_custom_icon_and_layout(qtbot):
    parent = QWidget()
    qtbot.addWidget(parent)
    bar = InfoBar.new(FluentIcon.FOLDER, "标题", "内容", isClosable=False, duration=-1,
                      position=InfoBarPosition.NONE, parent=parent)
    assert bar.icon == FluentIcon.FOLDER
    assert bar.closeButton.isHidden()


@pytest.mark.parametrize("icon", [InfoBarIcon.INFORMATION, InfoBarIcon.WARNING])
def test_direct_bar_uses_same_icon_without_showing(qtbot, icon):
    parent = QWidget()
    qtbot.addWidget(parent)
    parent.show()
    direct = InfoBar(icon, "标题", "正文", parent=parent)
    floating = InfoBar.new(icon, "标题", "正文", duration=-1, position=InfoBarPosition.NONE, parent=parent)
    assert not direct.isVisible() and floating.isVisible()
    assert isinstance(direct.iconWidget, NoticeIcon)
    assert _render_icon(direct.iconWidget) == _render_icon(floating.iconWidget)
