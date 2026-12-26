import sys

import pytest
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication
from qfluentwidgets import FluentIcon as FIF


@pytest.fixture(scope="module")
def qapp():
    app = QApplication.instance()
    return app if app is not None else QApplication(sys.argv)


@pytest.fixture
def card_config(monkeypatch):
    from module.config import cfg

    monkeypatch.setitem(cfg.config, "ui_font", "auto")
    calls = []
    monkeypatch.setattr(cfg, "set_value", lambda key, value: calls.append((key, value)))
    return calls


def test_font_card_lists_system_fonts_and_saves_selection(qtbot, monkeypatch, card_config, qapp):
    from app.card.fontsettingcard import FontSettingCard
    from module.localization import tr

    monkeypatch.setattr(QFontDatabase, "families", lambda: ["Segoe UI", "alpha Font", "HarmonyOS Sans SC"])
    card = FontSettingCard("ui_font", FIF.FONT, "界面字体", "选择字体")
    qtbot.addWidget(card)

    combo = card.comboBox
    assert [combo.itemData(i) for i in range(combo.count())] == [
        "auto", "alpha Font", "HarmonyOS Sans SC", "Segoe UI",
    ]
    assert combo.currentData() == "auto"

    combo.setCurrentIndex(combo.findData("HarmonyOS Sans SC"))
    assert card_config == [("ui_font", "HarmonyOS Sans SC")]

    card.setConfigValue(" harmonyos sans sc ")
    assert combo.currentData() == "HarmonyOS Sans SC"
    card.setConfigValue("Missing Font")
    assert card.comboBox.currentData() == "Missing Font"
    assert "Missing Font" in card.comboBox.currentText()
    assert tr("未安装") in card.comboBox.currentText()

    card.setConfigValue("auto")
    assert card.comboBox.currentData() == "auto"
    card.setConfigValue("Missing Font")
    assert sum(card.comboBox.itemData(i) == "Missing Font" for i in range(card.comboBox.count())) == 1
    assert card_config == [("ui_font", "HarmonyOS Sans SC")]


def test_blank_font_value_is_shown_as_auto(qtbot, card_config, qapp):
    from app.card.fontsettingcard import FontSettingCard

    card = FontSettingCard("ui_font", FIF.FONT, "界面字体", "选择字体")
    qtbot.addWidget(card)
    card.setConfigValue("  ")
    assert card.comboBox.currentData() == "auto"


def test_appearance_fonts_saved_for_next_start(qtbot, monkeypatch, tmp_path):
    from pathlib import Path
    from PySide6.QtWidgets import QWidget
    from ruamel.yaml import YAML
    from app.common import fonts
    from app.content import PageHost, build_page
    from module.config import cfg

    config_path = tmp_path / "config.yaml"
    config_path.write_text("ui_font: auto\ncode_font: auto\n", encoding="utf-8")
    monkeypatch.setattr(cfg, "config_path", str(config_path))
    monkeypatch.setattr(cfg, "config", YAML(typ="safe").load(Path(cfg.example_path)))
    monkeypatch.setattr(fonts, "_active_families", {})
    monkeypatch.setattr(QFontDatabase, "families", lambda: ["Test UI", "Test Mono"])
    fonts.load_font_preferences(cfg)
    window = QWidget()
    qtbot.addWidget(window)
    host = PageHost(window, window)
    build_page("appearance", host)

    for card, family in ((host.uiFontCard, "Test UI"), (host.codeFontCard, "Test Mono")):
        combo = card.comboBox
        combo.setCurrentIndex(combo.findData(family))

    saved = YAML(typ="safe").load(config_path)
    assert (saved["ui_font"], saved["code_font"]) == ("Test UI", "Test Mono")
    assert fonts.ui_font_families() == ()
    assert fonts.mono_font_families(("Default",)) == ("Default",)

    cfg._load_config(save=False)
    fonts.load_font_preferences(cfg)
    assert fonts.ui_font_families()[0] == "Test UI"
    assert fonts.mono_font_families(("Default",)) == ("Test Mono", "Default")

    host.uiFontCard.comboBox.setCurrentIndex(0)
    saved = YAML(typ="safe").load(config_path)
    assert (saved["ui_font"], saved["code_font"]) == ("auto", "Test Mono")
    assert fonts.ui_font_families()[0] == "Test UI"


def test_localized_font_alias_resolves_card_and_startup_selection(qtbot, monkeypatch, card_config, qapp):
    from app.card.fontsettingcard import FontSettingCard
    from app.common import fonts
    from module.config import cfg

    monkeypatch.setattr(QFontDatabase, "families", lambda: ["微软雅黑", "Segoe UI"])
    monkeypatch.setattr(
        fonts, "_windows_font_names",
        lambda family: ("微软雅黑",) if family.casefold() == "microsoft yahei" else (),
    )
    monkeypatch.setattr(fonts, "_active_families", {})

    card = FontSettingCard("ui_font", FIF.FONT, "界面字体", "选择字体")
    qtbot.addWidget(card)
    card.setConfigValue("Microsoft YaHei")
    assert card.comboBox.currentData() == "微软雅黑"
    assert card.comboBox.currentText() == "微软雅黑"

    monkeypatch.setitem(cfg.config, "ui_font", "Microsoft YaHei")
    monkeypatch.setitem(cfg.config, "code_font", "auto")
    fonts.load_font_preferences(cfg)
    assert fonts.ui_font_families()[0] == "微软雅黑"
    assert card_config == []


def test_gdi_short_name_requires_a_confirmed_full_family(monkeypatch):
    from app.common import fonts

    full = "Segoe UI Variable Display Semibold"
    short = full[:31]
    installed = {full.casefold(): full}
    monkeypatch.setattr(fonts, "_windows_font_names", lambda name: (short,))
    assert fonts.resolve_font_family(short, installed) is None
    monkeypatch.setattr(fonts, "_windows_font_names", lambda name: (short, full))
    assert fonts.resolve_font_family(short, installed) == full


@pytest.mark.skipif(sys.platform != "win32", reason="requires Windows GDI")
def test_native_font_probe_does_not_substitute_an_unknown_family():
    from app.common import fonts

    assert "Segoe UI" in fonts._windows_font_names("Segoe UI")
    assert not fonts._windows_font_names("M7A-Nonexistent-Family-1718")
    assert not fonts._windows_font_names("Segoe UI\0invalid")
    assert not fonts._windows_font_names("x" * 32)
