from dataclasses import replace
from datetime import date
from pathlib import Path
from unittest.mock import Mock

import pytest

from PySide6.QtCore import Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QWidget
from qfluentwidgets import InfoBar, InfoBarIcon, Theme, qconfig, setTheme, setThemeColor

from app.common.design_tokens import EVERNIGHT_RED, MARCH7TH_PINK
from app.common.mascot import Mascot, load_mascot
from app.common.theme_assets import application_icon_path
from app.content import PageHost
from app.content.settings import about
from module.localization import tr
from utils.holiday import HOLIDAY_BY_ID


@pytest.mark.parametrize("night", [False, True])
def test_ornament_click_reaches_the_bell_at_minimum_width(qtbot, monkeypatch, christmas_day, night):
    from app.pages import about as ui

    monkeypatch.setattr(ui, "is_evernight", lambda: night)
    christmas_day(24)
    header = ui.AboutHeader("v2026.12.23")
    qtbot.addWidget(header)
    header.show()
    button = header.ornament
    assert button.accessibleName() == tr("摇一摇圣诞挂饰")
    for width in (736, 1):
        header.resize(width, header.height())
        center = button.geometry().center()
        assert center.x() > header.versionPill.geometry().right()
        assert header.childAt(center) is button
        qtbot.mouseClick(button, Qt.LeftButton, pos=button.mapFromParent(center))
        assert button.animation.state() == button.animation.State.Running
        button.animation.setCurrentTime(100)
        assert button._angle != 0
    christmas_day(28)
    assert button.isHidden() and button.animation.state() == button.animation.State.Stopped
    assert header.childAt(center) is not button


def test_about_header_drops_the_previous_ornament_when_next_holiday_lacks_art(qtbot, monkeypatch, holiday_day):
    from app.pages import about as ui

    next_day = date(2026, 12, 28)
    event = replace(HOLIDAY_BY_ID["christmas"], id="without_banner", priority=99, active=lambda day: day == next_day)
    monkeypatch.setitem(HOLIDAY_BY_ID, event.id, event)
    holiday_day(date(2026, 12, 27))
    header = ui.AboutHeader("v2026.12.27")
    qtbot.addWidget(header)
    header.show()
    button = header.ornament
    center = button.geometry().center()
    button.click()
    button.animation.setCurrentTime(100)
    assert button._angle != 0
    holiday_day(next_day)
    assert header.mascot.pose() == Mascot.GIFT
    assert button.isHidden() and header.childAt(center) is not button
    assert button.animation.state() == button.animation.State.Stopped and button._angle == 0


@pytest.mark.parametrize("night", [False, True])
def test_open_header_switches_gift_and_logo_at_midnight(qtbot, monkeypatch, christmas_day, night):
    from app.pages import about as ui

    monkeypatch.setattr(ui, "is_evernight", lambda: night)
    header = ui.AboutHeader("v2026.12.23")
    qtbot.addWidget(header)
    header.resize(780, header.height())
    header.show()
    original = header.logo.pixmap().toImage()
    baseline = header.grab().toImage()
    christmas_day(24)
    assert header.logo.pixmap().toImage() != original
    art = Path(application_icon_path(night)).with_name("christmas.ico")
    assert header.logo.pixmap().toImage() == QIcon(str(art)).pixmap(
        header.logo.size(), header.devicePixelRatioF()).toImage()
    assert header.mascot.pose() == Mascot.GIFT and not header.mascot.imageSize().isEmpty()
    assert header.mascot._evernight == night
    header.vBoxLayout.activate()
    assert header.changelogButton.geometry().right() < header.mascot.geometry().left() + header.mascot.imageRect().x()
    assert header.grab().toImage() != baseline
    christmas_day(28)
    assert header.mascot.pose() == Mascot.FULL
    assert header.logo.pixmap().toImage() == original
    assert header.grab().toImage() == baseline


def test_missing_evernight_gift_keeps_evernight_character(qtbot, monkeypatch, christmas_day):
    from app.pages import about as ui

    christmas_day(24)
    monkeypatch.setattr(ui, "is_evernight", lambda: True)
    monkeypatch.setattr(ui, "mascot_path", lambda pose, **kwargs: "mascot/chibi_gift.webp")
    header = ui.AboutHeader("v2026.12.23")
    qtbot.addWidget(header)
    assert header.mascot.pose() == Mascot.FULL and header.mascot._evernight
    assert not header.mascot.imageSize().isEmpty()


def test_copy_prompt_uses_clipboard_result(content_window, monkeypatch):
    host = PageHost(content_window, content_window)
    about.build(host)
    monkeypatch.setattr(about, "build_agent_prompt", lambda: "prompt")
    monkeypatch.setattr(about.clipboard, "copy", Mock(side_effect=[OSError("busy"), None]))
    for icon in (InfoBarIcon.ERROR, InfoBarIcon.SUCCESS):
        host.agentPromptCard.button.click()
        assert content_window.findChildren(InfoBar)[-1].icon == icon


def test_header_actions_and_theme_assets(qtbot, monkeypatch):
    window = QWidget()
    qtbot.addWidget(window)
    window.navigate = Mock()
    check, open_url = Mock(), Mock()
    monkeypatch.setattr(about, "checkUpdate", check)
    monkeypatch.setattr(about.QDesktopServices, "openUrl", open_url)
    host = PageHost(window, window)
    about.build(host)
    header = host.aboutCard
    header.resize(780, header.height())
    window.show()
    header.updateButton.click()
    header.homeButton.click()
    header.changelogButton.click()
    check.assert_called_once_with(window)
    assert open_url.call_args.args[0].toString() == "https://github.com/moesnow/March7thAssistant"
    window.navigate.assert_called_once_with("doc:Changelog")
    bounce = Mock()
    monkeypatch.setattr(header.mascot, "bounce", bounce)
    qtbot.mouseClick(header.mascot, Qt.LeftButton, pos=header.mascot.imageRect().center())
    bounce.assert_called_once_with()

    old_theme, old_accent = qconfig.theme, qconfig.get(qconfig.themeColor)
    try:
        for theme, color, night in ((Theme.LIGHT, MARCH7TH_PINK, False), (Theme.DARK, MARCH7TH_PINK, False),
                                   (Theme.DARK, EVERNIGHT_RED, True), (Theme.DARK, MARCH7TH_PINK, False)):
            setTheme(theme, save=False)
            setThemeColor(color, save=False)
            name = about.tr("长夜月小助手") if night else about.tr("三月七小助手")
            assert header.titleLabel.text() == name and name in host.agentPromptCard.contentLabel.text()
            image = header.logo.pixmap()
            expected = QIcon(application_icon_path(night)).pixmap(image.deviceIndependentSize().toSize(),
                                                                  image.devicePixelRatio())
            assert image.toImage() == expected.toImage()
            mascot = header.mascot._pixmap
            assert mascot.toImage() == load_mascot(Mascot.FULL, round(mascot.deviceIndependentSize().height()),
                                                   mascot.devicePixelRatio(), evernight=night).toImage()
            assert header.versionPill.text() == about.cfg.version and header.versionPill._evernight == night
    finally:
        setThemeColor(old_accent, save=False)
        setTheme(old_theme, save=False)
