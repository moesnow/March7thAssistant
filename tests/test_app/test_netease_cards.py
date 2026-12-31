"""使用真实 Qt 控件验证登录准备的取消和登录态迁移，不访问网易。"""
from threading import Event
from unittest.mock import Mock

from PySide6.QtCore import Qt

from app.card import netease_setting_cards as cards
from module.config import cfg
from module.game import netease_session as session
from module.game.netease_cloud import NeteaseCloudController


def test_login_prepare_close_waits_for_worker(qtbot, monkeypatch):
    entered, exited = Event(), Event()

    def prepare(_self, cancel, progress):
        progress("请手动登录")
        entered.set()
        cancel.wait(3)
        exited.set()

    monkeypatch.setattr(NeteaseCloudController, "prepare_login", prepare)
    dialog = cards.NeteaseLoginDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(entered.is_set)
    qtbot.mouseClick(dialog.closeButton, Qt.MouseButton.LeftButton)
    qtbot.waitUntil(lambda: exited.is_set() and not dialog.worker.isRunning() and not dialog.isVisible())


def test_running_guard_prevents_browser_and_import(qtbot, monkeypatch):
    dialog = Mock()
    choose = Mock()
    monkeypatch.setattr(cards, "NeteaseLoginDialog", dialog)
    monkeypatch.setattr(cards.QFileDialog, "getOpenFileName", choose)
    login = cards.NeteaseLoginCard(blocker=lambda: True)
    state = cards.NeteaseStateCard(blocker=lambda: True)
    qtbot.addWidget(login)
    qtbot.addWidget(state)
    login.start()
    state.importState()
    dialog.assert_not_called()
    choose.assert_not_called()


def test_import_export_uses_current_data_dir(qtbot, isolated_layout, page_config, tmp_path, monkeypatch):
    page_config("netease_cloud_state_path: old.json\n")
    source = tmp_path / "input.json"
    target = tmp_path / "output.json"
    session.write_state(source, {"origins": [{"origin": session.ORIGIN, "localStorage": [
        {"name": "NCG-token", "value": "test-only"}]}]})
    monkeypatch.setattr(cards.QFileDialog, "getOpenFileName", lambda *_: (str(source), ""))
    monkeypatch.setattr(cards.QFileDialog, "getSaveFileName", lambda *_: (str(target), ""))
    success = Mock()
    monkeypatch.setattr(cards.InfoBar, "success", success)
    state = cards.NeteaseStateCard()
    qtbot.addWidget(state)
    with qtbot.waitSignal(state.stateChanged):
        state.importState()
    assert cfg.netease_cloud_state_path is None
    state.exportState()
    assert session.read_state(target) == session.read_state(session.state_path())
    assert success.call_count == 2


def test_worker_failure_message_does_not_echo_raw_error(qtbot, monkeypatch):
    def prepare(*_):
        raise RuntimeError("private-state-must-not-be-shown")
    monkeypatch.setattr(NeteaseCloudController, "prepare_login", prepare)
    dialog = cards.NeteaseLoginDialog()
    qtbot.addWidget(dialog)
    dialog.show()
    qtbot.waitUntil(lambda: not dialog.worker.isRunning() and "失败" in dialog.statusLabel.text())
    assert "private-state" not in dialog.statusLabel.text()
    dialog.accept()
