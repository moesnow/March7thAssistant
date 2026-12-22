"""Windows 通知与旧配置、界面测试、投递记录及其他渠道的集成。"""
from unittest.mock import Mock
import logging
import sys

import pytest

from module.content_samples import SampleConfig
from module.notification import channels, results
from module.notification import windows
from module.notification.notification import Notification
from utils.windows_toast import ToastError


def test_native_notifier_passes_message_and_does_not_support_screenshots(monkeypatch):
    send = Mock()
    monkeypatch.setattr(windows, "send_toast", send)
    notifier = windows.WindowsNotifier({}, Mock())
    delivery = results.send_one(notifier, "标题", "正文")
    assert delivery.success and not notifier.supports_image
    send.assert_called_once_with("标题", "正文")


@pytest.mark.parametrize("code", ["windows_registration", "windows_disabled_app", "windows_disabled_user",
                                "windows_disabled_policy", "windows_identity", "windows_unavailable", "windows_failed",
                                "windows_disabled"])
def test_native_errors_reach_the_channel_result(monkeypatch, code):
    send = Mock(side_effect=ToastError("系统操作失败", -2147024891, code))
    monkeypatch.setattr(windows, "send_toast", send)
    logger = Mock()
    delivery = results.send_one(windows.WindowsNotifier({}, logger), "SENTINEL", "SENTINEL")
    assert not delivery.success and delivery.code == code
    assert delivery.reason == results.REASONS[code]
    assert "0x80070005" in logger.warning.call_args.args[0]
    assert "SENTINEL" not in logger.warning.call_args.args[0]
    logger.error.assert_not_called()


def test_unexpected_native_errors_are_not_success(monkeypatch):
    monkeypatch.setattr(windows, "send_toast", Mock(side_effect=RuntimeError("SENTINEL")))
    logger = Mock()
    delivery = results.send_one(windows.WindowsNotifier({}, logger), "title", "body")
    assert not delivery.success and delivery.code == "windows_failed"
    assert "RuntimeError" in logger.warning.call_args.args[0]
    assert "SENTINEL" not in logger.warning.call_args.args[0]
    logger.error.assert_not_called()


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only channel factory")
def test_legacy_enable_key_loads_native_notifier(monkeypatch):
    from module.notification import manager
    config = SampleConfig()
    for key in list(config.config):
        if key.startswith("notify_") and key.endswith("_enable"):
            config.set_value(key, False)
    config.set_values({"notification_enable": True, "notify_winotify_enable": True})
    monkeypatch.setattr(manager, "cfg", config)
    monkeypatch.setattr(manager.notif, "notifiers", {})
    manager.init_notifiers()
    assert set(manager.notif.notifiers) == {"winotify"}
    assert isinstance(manager.notif.notifiers["winotify"], windows.WindowsNotifier)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only channel factory")
def test_channel_test_shows_native_failure_without_changing_config(monkeypatch):
    config = SampleConfig()
    before = dict(config.config)
    monkeypatch.setattr(windows, "send_toast", Mock(side_effect=ToastError("禁用", code="windows_disabled_app")))
    delivery = channels.send_test(config, "winotify", {})
    assert not delivery.success and delivery.code == "windows_disabled_app"
    assert config.config == before


def test_windows_failure_does_not_block_other_channels_and_is_recorded(tmp_path, monkeypatch):
    path = tmp_path / "notifications.sqlite3"
    monkeypatch.setattr(results, "database_path", lambda: path)
    monkeypatch.setattr(windows, "send_toast", Mock(side_effect=ToastError("禁用", code="windows_disabled_user")))
    logger = Mock()
    notification = Notification.__new__(Notification)
    Notification.__init__(notification, "SENTINEL", logger)
    notification.set_notifier("winotify", windows.WindowsNotifier({}, logger))
    other = Mock(supports_image=False)
    other.send.return_value = True
    notification.set_notifier("smtp", other)
    notification.notify("SENTINEL")
    history = results.read_results()
    assert not history["winotify"].success and history["winotify"].code == "windows_disabled_user"
    assert history["smtp"].success and other.send.call_count == 1
    logger.error.assert_not_called()
    assert any("winotify 通知发送失败" in str(call) for call in logger.warning.call_args_list)
    assert "通知发送完成" not in str([call for call in logger.info.call_args_list if "winotify" in str(call)])
    assert b"SENTINEL" not in path.read_bytes()
    notification.notify("SENTINEL")
    assert other.send.call_count == 2


def test_windows_warning_does_not_replace_the_game_error_in_run_history(monkeypatch):
    from utils.runs import RunSession

    session = RunSession({"run_id": "20261205-000000-abcd"})
    logger = logging.Logger("windows-notification-warning")
    logger.addHandler(session.error_log_handler())
    original_error = "不可知域任务已中断：未能打开预设编队"
    logger.error(original_error)
    monkeypatch.setattr(windows, "send_toast", Mock(side_effect=ToastError("状态 3", code="windows_disabled_policy")))
    record = Mock()
    monkeypatch.setattr(results, "record", record)
    notification = Notification.__new__(Notification)
    Notification.__init__(notification, "三月七小助手", logger)
    notification.set_notifier("winotify", windows.WindowsNotifier({}, logger))

    notification.notify(original_error)

    assert session.last_error == original_error
    delivery = record.call_args.args[1]
    assert not delivery.success and delivery.code == "windows_disabled_policy"
