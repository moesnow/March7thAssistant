import sys

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QPalette, QPainter, QPixmap
from qfluentwidgets import SettingCardGroup, Theme, setTheme

from module.config import cfg
from module.config.config import Config
from module import localization

native_gui_test = pytest.mark.skipif(sys.platform != "win32", reason="原生设置界面仅在 Windows 验证")


@pytest.fixture
def config(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text("game_path: 'D:\\Epic Games\\星铁\\StarRail.exe'\n", encoding="utf-8")
    instance = Config.__new__(Config)
    Config.__init__(instance, "assets/config/version.txt", "assets/config/config.example.yaml", str(path))
    # 只隔离配置内容和文件，不替换单例。否则在此期间首次导入的页面会
    # 永久保留 from module.config import cfg 得到的临时对象，污染后续测试。
    for name in ("config", "config_path", "yaml", "version"):
        monkeypatch.setattr(cfg, name, getattr(instance, name))
    return cfg


def expanded(card, state):
    """展开或收起的动画已经播完（按动画状态判断，不按固定时长等待）。"""
    from PySide6.QtCore import QAbstractAnimation
    return card.isExpand is state and card.expandAni.state() == QAbstractAnimation.State.Stopped


def reload_config(config):
    result = Config.__new__(Config)
    Config.__init__(result, "assets/config/version.txt", "assets/config/config.example.yaml", config.config_path)
    return result


def test_config_fixture_preserves_shared_instance(config):
    import module.config as config_module
    from app.content.settings import run_mode
    from app.card import comboboxsettingcard2

    assert config is cfg is config_module.cfg
    assert run_mode.cfg is cfg
    assert comboboxsettingcard2.cfg is cfg
    config.set_value("ui_language", "ja_JP")
    assert run_mode.cfg.get_value("ui_language") == "ja_JP"
    assert comboboxsettingcard2.cfg.get_value("ui_language") == "ja_JP"


@native_gui_test
@pytest.mark.parametrize("language, theme", [
    *((language, Theme.LIGHT) for language in ("zh_CN", "en_US", "zh_TW", "ja_JP", "ko_KR")),
    ("zh_CN", Theme.DARK),  # 深色只换配色，布局断言与浅色相同，留一份截图即可
])
def test_native_card_layout_and_persistence(qtbot, config, language, theme, tmp_path):
    from app.card.game_path_setting_card import GamePathSettingCard
    from app.card.expandable_switch_setting_card import ExpandableSwitchSettingCard
    from qfluentwidgets import FluentIcon as FIF
    previous_language = localization._current_lang
    localization.load_language(language)
    setTheme(theme)
    try:
        group = SettingCardGroup(localization.tr("程序设置"))
        palette = group.palette()
        palette.setColor(QPalette.ColorRole.Window, QColor("#202020" if theme == Theme.DARK else "#f3f3f3"))
        group.setPalette(palette)
        group.setAutoFillBackground(True)
        group.resize(800, 500)
        qtbot.addWidget(group)
        card = GamePathSettingCard()
        reference = ExpandableSwitchSettingCard("update_via_launcher", FIF.UPDATE, localization.tr("通过启动器更新游戏"))
        group.addSettingCard(card)
        group.addSettingCard(reference)
        group.show()
        qtbot.wait(50)
        assert not card.isExpand
        assert card.height() == card.card.height()
        assert card.comboBox.currentData() == "direct"
        assert config.game_launch_method == "direct"  # 旧配置缺键可加载
        assert card.card.contentLabel.text() == config.game_path
        assert card.card.titleLabel.font() == reference.card.titleLabel.font()
        assert card.card.expandButton.size() == reference.card.expandButton.size()
        assert card.card.hBoxLayout.contentsMargins() == reference.card.hBoxLayout.contentsMargins()
        clicked = []
        card.clicked.connect(lambda: clicked.append(True))
        qtbot.mouseClick(card.button, Qt.MouseButton.LeftButton)
        assert clicked == [True] and not card.isExpand
        qtbot.mouseClick(card.card.expandButton, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: expanded(card, True))
        assert card.height() > card.card.height()
        assert not card.epicDescription.isVisible()
        direct_height = card.height()
        card.comboBox.setCurrentIndex(1)
        assert config.game_launch_method == "epic"
        qtbot.waitUntil(lambda: card.epicDescription.isVisible() and card.height() > direct_height)
        assert reload_config(config).game_launch_method == "epic"
        # 自动探测与手选路径共用的写入操作不会改变启动方式。
        config.set_value("game_path", r"D:\New Location\StarRail.exe")
        assert reload_config(config).game_launch_method == "epic"
        card.setContent(config.game_path)
        assert card.card.contentLabel.text() == config.game_path
        assert card.button.geometry().right() < card.card.expandButton.geometry().left()
        assert card.launchMethodCard.titleLabel.geometry().right() < card.comboBox.geometry().left()
        assert card.comboBox.geometry().right() < card.launchMethodCard.width()
        assert card.epicDescription.height() >= card.epicDescription.heightForWidth(card.epicDescription.width())
        # 独立测试容器背景透明，将原生 Qt 渲染叠在对应窗口背景上以便目视检查。
        preview = QPixmap(group.size())
        preview.fill(palette.color(QPalette.ColorRole.Window))
        painter = QPainter(preview)
        painter.drawPixmap(0, 0, group.grab())
        painter.end()
        preview.save(str(tmp_path / f"game-path-{language}-{theme.value}.png"))
        # 实际 Fluent 下拉菜单可打开并切换回直接启动。
        qtbot.mouseClick(card.comboBox, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: card.comboBox.dropMenu is not None)
        card.comboBox.dropMenu.close()
        card.comboBox.setCurrentIndex(0)
        assert reload_config(config).game_launch_method == "direct"
        qtbot.waitUntil(lambda: not card.epicDescription.isVisible())
        qtbot.mouseClick(card.card.expandButton, Qt.MouseButton.LeftButton)
        qtbot.waitUntil(lambda: expanded(card, False))
        assert card.height() == card.card.height()
    finally:
        localization.load_language(previous_language)
        setTheme(Theme.LIGHT)


@native_gui_test
def test_settings_page_integrates_path_card(qtbot, config, monkeypatch):
    import app.setting_interface as settings
    interface = settings.SettingInterface()
    qtbot.addWidget(interface)
    interface.resize(1050, 800)
    interface.show()
    interface.showCategory("run_mode")
    page = interface.pages["run_mode"]
    qtbot.wait(100)
    card = page.host.gamePathCard
    assert card.parentWidget() is page.views["local"].body
    assert card.launchMethodCard.parentWidget() is card.view
    initial = card.height()
    card.setExpand(True)
    qtbot.waitUntil(lambda: expanded(card, True))
    card.comboBox.setCurrentIndex(1)
    qtbot.waitUntil(lambda: card.height() > initial and page.view.height() >= page.viewport().height())
    card.setExpand(False)
    qtbot.waitUntil(lambda: expanded(card, False))
    assert card.height() == card.card.height()
    assert card.height() == initial
