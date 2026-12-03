# coding:utf-8
"""自定义源地址设置卡片、折叠联动、校验持久化及设置搜索定位测试。"""
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from ruamel.yaml import YAML

from module.config import cfg
from module.config.config import Config
from module.search import SearchIndex
from module.settings_registry import find_setting
from module.update.version_check import SourceTestResult

pytestmark = pytest.mark.skipif(
    sys.platform != "win32" or not hasattr(sys, "getwindowsversion"),
    reason="GUI 测试仅在 Windows 平台运行",
)


@pytest.fixture(scope="session")
def qapp():
    try:
        from PySide6.QtWidgets import QApplication
        app = QApplication.instance()
        if app is None:
            app = QApplication(sys.argv)
        return app
    except ImportError:
        pytest.skip("PySide6 未安装")


class FakeInfoBar:
    calls = []

    @classmethod
    def _record(cls, kind, title, content, kwargs):
        cls.calls.append((kind, {"title": title, "content": content, **kwargs}))

    @classmethod
    def success(cls, title, content, **kwargs):
        cls._record("success", title, content, kwargs)

    @classmethod
    def info(cls, title, content, **kwargs):
        cls._record("info", title, content, kwargs)

    @classmethod
    def warning(cls, title, content, **kwargs):
        cls._record("warning", title, content, kwargs)


class FakeTestThread:
    def __init__(self, url, parent=None):
        self.url = url
        self.started = False
        self.testFinished = SimpleNamespace(connect=lambda *args, **kwargs: None)

    def start(self):
        self.started = True

    def isRunning(self):
        return self.started

    def deleteLater(self):
        self.started = False


@pytest.fixture
def fake_infobar(monkeypatch):
    FakeInfoBar.calls = []
    monkeypatch.setattr("app.card.pushsettingcard1.InfoBar", FakeInfoBar)
    return FakeInfoBar


def make_card(qapp):
    from app.common.icon import UiIcon
    from app.card.pushsettingcard1 import PushSettingCardCustomUpdateSource

    return PushSettingCardCustomUpdateSource(
        "修改", UiIcon.CLOUD_SYNC, "自定义源地址", "custom_update_source",
    )


class TestCustomUpdateSourceCard:
    def test_button_layout_and_placeholder(self, qapp):
        card = make_card(qapp)
        layout = card.hBoxLayout
        assert layout.indexOf(card.testButton) != -1
        assert layout.indexOf(card.button) != -1
        assert layout.indexOf(card.testButton) < layout.indexOf(card.button)
        assert card.testButton.text() == "测试"
        assert card.button.text() == "修改"
        card.setConfigValue("")
        assert "https://ghfast.top/" in card.contentLabel.text()

    def test_empty_source_warns_without_request(self, qapp, fake_infobar, monkeypatch):
        card = make_card(qapp)
        started = []
        monkeypatch.setattr(card, "_start_source_test", lambda url: started.append(url))
        card.setConfigValue("")
        card.testButton.click()
        assert started == []
        assert [kind for kind, _ in fake_infobar.calls] == ["warning"]

    def test_saved_source_starts_test_thread_and_reports(self, qapp, fake_infobar, monkeypatch):
        monkeypatch.setattr("app.card.pushsettingcard1._CustomSourceTestThread", FakeTestThread)
        card = make_card(qapp)
        card.setConfigValue("https://ghfast.top/")
        card.testButton.click()
        assert [kind for kind, _ in fake_infobar.calls] == ["info"]
        assert card._test_thread.url == "https://ghfast.top/"
        assert card._test_thread.isRunning()

        FakeInfoBar.calls = []
        card._on_test_finished(SourceTestResult(ok=True, message="可用：检测到版本 v2026.12.2（120 ms）"))
        assert [kind for kind, _ in fake_infobar.calls] == ["success"]
        assert "v2026.12.2" in fake_infobar.calls[0][1]["content"]

        FakeInfoBar.calls = []
        card._on_test_finished(SourceTestResult(ok=False, message="下载地址不可用（HTTP 404）"))
        assert [kind for kind, _ in fake_infobar.calls] == ["warning"]
        assert "404" in fake_infobar.calls[0][1]["content"]


class TestCustomUpdateSourceDialogPersistenceAndPage:
    def test_dialog_layout_does_not_clip_title_hint_or_status(self, qtbot, qapp):
        from PySide6.QtWidgets import QWidget
        from app.card.messagebox_custom import MessageBoxCustomUpdateSource

        parent = QWidget()
        parent.resize(1000, 700)
        qtbot.addWidget(parent)
        parent.show()

        dialog = MessageBoxCustomUpdateSource(
            "自定义源地址", "https://mirrors.tuna.tsinghua.edu.cn", parent
        )
        qtbot.addWidget(dialog)
        dialog.show()
        qapp.processEvents()

        assert dialog.contentLabel.isHidden() is True
        assert dialog.widget.maximumHeight() > 1000
        assert dialog.titleLabel.height() >= dialog.titleLabel.fontMetrics().height()
        assert dialog.hintLabel.height() >= dialog.hintLabel.heightForWidth(dialog.hintLabel.width())

        dialog._set_status(
            "检测更新失败: HTTP 404（该站点可能不支持 GitHub Releases 前缀代理，请使用如 https://ghfast.top/、https://gh-proxy.com/ 等 GitHub 加速镜像）",
            ok=False,
        )
        qapp.processEvents()

        assert dialog.statusLabel.height() >= dialog.statusLabel.heightForWidth(dialog.statusLabel.width())
        assert dialog.hintLabel.height() >= dialog.hintLabel.heightForWidth(dialog.hintLabel.width())
        assert dialog.titleLabel.height() >= dialog.titleLabel.fontMetrics().height()

    def test_dialog_rejects_invalid_and_does_not_write_config(self, qapp, tmp_path, monkeypatch):
        from PySide6.QtWidgets import QWidget
        from app.card.messagebox_custom import MessageBoxCustomUpdateSource

        config_file = tmp_path / "config.yaml"
        local_cfg = Config("./assets/config/version.txt", "./assets/config/config.example.yaml", str(config_file))
        local_cfg.set_value("custom_update_source", "https://ghfast.top/")
        monkeypatch.setattr("app.card.pushsettingcard1.cfg", local_cfg)

        parent = QWidget()
        parent.resize(800, 600)
        for bad_input in ("ghfast.top", "https://ghfast.top/?a=1", "https://ghfast.top/https://github.com/a/b"):
            dialog = MessageBoxCustomUpdateSource("自定义源地址", local_cfg.get_value("custom_update_source"), parent)
            dialog.lineEdit.setText(bad_input)
            dialog.accept()
            assert bool(dialog.statusLabel.text())
            assert dialog.result() == 0
            assert local_cfg.get_value("custom_update_source") == "https://ghfast.top/"

    def test_saving_valid_prefix_persists_across_restart(self, qapp, tmp_path, monkeypatch):
        from app.card.pushsettingcard1 import PushSettingCardCustomUpdateSource
        from app.common.icon import UiIcon

        config_file = tmp_path / "config.yaml"
        local_cfg = Config("./assets/config/version.txt", "./assets/config/config.example.yaml", str(config_file))
        monkeypatch.setattr("app.card.pushsettingcard1.cfg", local_cfg)

        card = PushSettingCardCustomUpdateSource("修改", UiIcon.CLOUD_SYNC, "自定义源地址", "custom_update_source")

        class FakeAcceptedDialog:
            def __init__(self, *args, **kwargs):
                pass

            def exec(self):
                return True

            def getText(self):
                return "https://ghfast.top/"

        monkeypatch.setattr("app.card.pushsettingcard1.MessageBoxCustomUpdateSource", FakeAcceptedDialog)
        card._on_edit_clicked()

        restarted_cfg = Config("./assets/config/version.txt", "./assets/config/config.example.yaml", str(config_file))
        assert restarted_cfg.get_value("update_source") is not None
        assert restarted_cfg.get_value("custom_update_source") == "https://ghfast.top/"

    def test_update_settings_page_nested_visibility_and_auto_expand(self, qapp, tmp_path, monkeypatch):
        from PySide6.QtWidgets import QWidget
        from app.content.base import PageHost
        from app.content.settings import update as update_page

        config = YAML(typ="safe").load(Path(cfg.example_path))
        config.update(update_source="GitHub", custom_update_source="")
        monkeypatch.setattr(cfg, "config", config)
        monkeypatch.setattr(cfg, "config_path", str(tmp_path / "config.yaml"))
        monkeypatch.setattr("app.tools.check_update.checkUpdate", lambda *args, **kwargs: None)

        window = QWidget()
        parent = QWidget(window)
        host = PageHost(window, parent)
        update_page.build(host)

        combo = host.updateSourceCard.comboBox
        labels_and_values = [(combo.itemText(i), combo.itemData(i)) for i in range(combo.count())]
        assert labels_and_values == [
            ("海外源", "GitHub"),
            ("ghfast.top源", "GhFast"),
            ("Mirror 酱", "MirrorChyan"),
            ("自定义源", "Custom"),
        ]
        # 自定义源地址行在 updateSourceCard 折叠组内，默认非 Custom 时隐藏
        assert host.customUpdateSourceCard.parentWidget() is host.updateSourceCard.view
        assert host.customUpdateSourceCard.isHidden()

        # 切换到自定义源：自动展开折叠组并显示自定义源地址行
        custom_index = combo.findData("Custom")
        combo.setCurrentIndex(custom_index)
        qapp.processEvents()
        assert host.updateSourceCard.isExpand
        assert not host.customUpdateSourceCard.isHidden()

        # 切回 ghfast.top源：隐藏自定义源地址行
        ghfast_index = combo.findData("GhFast")
        combo.setCurrentIndex(ghfast_index)
        qapp.processEvents()
        assert host.customUpdateSourceCard.isHidden()

    def test_settings_search_locates_custom_source_by_keywords_and_saved_name(self, qtbot, tmp_path, monkeypatch):
        from PySide6.QtWidgets import QWidget
        from app.setting_interface import SettingInterface

        config = YAML(typ="safe").load(Path(cfg.example_path))
        config.update(
            control_backend="local",
            ui_profile="pc_1080",
            auto_detect_game_hotkeys_enable=False,
            update_source="Custom",
            custom_update_source="https://my-ghfast-mirror.example.com/",
        )
        monkeypatch.setattr(cfg, "config", config)
        monkeypatch.setattr(cfg, "config_path", str(tmp_path / "config.yaml"))
        from app.card import autostart_setting_card as startup
        from utils import uac_free
        monkeypatch.setattr(startup.AutostartSettingCard, "refreshState", lambda *args: None)
        monkeypatch.setattr(uac_free, "is_enabled", lambda: False)
        from app.tools import adb_service
        monkeypatch.setattr(adb_service, "list_devices", lambda *_: [])

        window = QWidget()
        qtbot.addWidget(window)
        window.refreshBackendTasks = lambda *args, **kwargs: None

        setting_ui = SettingInterface(window)
        setting_ui.resize(1000, 700)
        qtbot.addWidget(setting_ui)

        index = SearchIndex(cfg)
        target_setting = find_setting("custom_update_source")

        for term in ("加速", "镜像", "ghfast", "my-ghfast-mirror"):
            results = index.query(term, limit=20, settings_only=True)
            assert any(r.link == target_setting.link for r in results), f"搜索 {term!r} 未找到自定义源地址"

        page = setting_ui.ensurePage("update")
        page.host.updateSourceCard.setExpand(False)
        assert setting_ui.locate(target_setting) is True
        assert page.host.updateSourceCard.isExpand is True
        assert not page.host.customUpdateSourceCard.isHidden()
