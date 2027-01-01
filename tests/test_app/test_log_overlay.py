from pathlib import Path

import pytest
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QWidget
from ruamel.yaml import YAML

from app.content import PageHost
from app.content.settings import appearance
from app.content.settings_state import restore_default
from app.run.overlay import GameLogOverlay
from module.config import cfg
from module.content_visibility import Visibility
from module.settings_registry import find_setting


@pytest.fixture
def overlay(qtbot, tmp_path, monkeypatch):
    config = YAML(typ="safe").load(Path(cfg.example_path))
    monkeypatch.setattr(cfg, "config", config)
    monkeypatch.setattr(cfg, "config_path", str(tmp_path / "config.yaml"))
    widget = GameLogOverlay()
    qtbot.addWidget(widget)
    widget.resize(640, 240)
    widget.append_log("正在运行任务\n")
    widget.show()
    return widget


@pytest.mark.parametrize("transparency,alpha", [(0, 255), (27, 186), (70, 76), (100, 0)])
def test_transparency_changes_background_without_fading_text(overlay, transparency, alpha):
    original_color = overlay.logLabel.palette().color(QPalette.ColorRole.WindowText)
    cfg.set_value("log_overlay_transparency", transparency)
    image = overlay.grab().toImage()
    scale = image.devicePixelRatio()
    # 在底板留白处取样，避开文字、圆角和边框。
    pixel = image.pixelColor(round(30 * scale), round((overlay.height() - 24) * scale))
    assert pixel.alpha() == alpha
    assert overlay.logLabel.palette().color(QPalette.ColorRole.WindowText) == original_color
    assert overlay.logLabel.text() == "正在运行任务\n"
    assert overlay.windowOpacity() == 1.0


def test_setting_persists_updates_existing_overlay_and_restores_default(overlay, qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    host = PageHost(window, QWidget(window))
    appearance.build(host)
    card = host.logOverlayTransparencyCard
    assert card.slider.value() == 27
    card.slider.setValue(70)
    saved = YAML(typ="safe").load(Path(cfg.config_path))
    assert saved["log_overlay_transparency"] == 70
    assert "rgba(16, 20, 28, 76)" in overlay.panel.styleSheet()

    reopened = GameLogOverlay()
    qtbot.addWidget(reopened)
    assert "rgba(16, 20, 28, 76)" in reopened.panel.styleSheet()
    assert restore_default(find_setting("log_overlay_transparency"), host)
    assert card.slider.value() == 27
    assert "rgba(16, 20, 28, 186)" in overlay.panel.styleSheet()
    assert "rgba(16, 20, 28, 186)" in reopened.panel.styleSheet()


def test_transparency_setting_is_only_available_on_windows():
    setting = find_setting("log_overlay_transparency")
    for platform in ("win32", "darwin", "linux"):
        assert Visibility.read(cfg, platform).setting(setting) == (platform == "win32")
