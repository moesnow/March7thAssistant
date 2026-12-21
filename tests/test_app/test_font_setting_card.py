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
    from module.config import cfg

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

    card.setConfigValue("Missing Font")
    assert card.comboBox.currentData() == "Missing Font"
    assert "Missing Font" in card.comboBox.currentText()
    assert "未安装" in card.comboBox.currentText()

    card.setConfigValue("auto")
    assert card.comboBox.currentData() == "auto"
    card.setConfigValue("Missing Font")
    assert sum(card.comboBox.itemData(i) == "Missing Font" for i in range(card.comboBox.count())) == 1


def test_blank_font_value_is_shown_as_auto(qtbot, card_config, qapp):
    from app.card.fontsettingcard import FontSettingCard

    card = FontSettingCard("ui_font", FIF.FONT, "界面字体", "选择字体")
    qtbot.addWidget(card)
    card.setConfigValue("  ")
    assert card.comboBox.currentData() == "auto"
