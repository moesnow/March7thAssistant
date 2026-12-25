from dataclasses import replace
from unittest.mock import Mock

import pytest
from PySide6.QtGui import QIcon
from qfluentwidgets import InfoBarIcon, InfoBarPosition

from app.common.icon import NoticeIcon
from app.components.notice_bar import InfoBar
from app.content import backend, notify_model
from app.overview.style import tone
from app.pages.notify import ChannelDialog, ChannelPanel, ChannelRow
from module.channel_catalog import CHANNEL_BY_ID
from module.localization import tr
from module.notification.channels import AddedChannel
from module.notification.results import Delivery


def test_channel_row_follows_last_delivery_and_enabled_state(content_window):
    row = AddedChannel(CHANNEL_BY_ID["telegram"], True, "summary", None)
    widget = ChannelRow(row, content_window)
    assert widget.statusIcon.isHidden() and widget.statusLabel.text() == row.summary
    changed = Mock()
    widget.enableRequested.connect(changed)

    failure = Delivery("", False, "timeout")
    widget.setRow(replace(row, last=failure))
    assert not widget.statusIcon.isHidden() and widget.statusIcon._icon == InfoBarIcon.ERROR
    assert failure.reason in widget.statusLabel.text()
    widget.setRow(replace(row, last=failure, enabled=False))
    assert widget.statusLabel.text().startswith(tr("已停用")) and failure.reason in widget.statusLabel.text()
    assert isinstance(widget.statusIcon._icon, QIcon) and not widget.statusIcon._icon.isNull()

    widget.setRow(replace(row, last=Delivery("", True)))
    assert widget.statusIcon._icon == InfoBarIcon.SUCCESS
    assert widget.statusLabel.text() == tr("上次发送成功")
    widget.setRow(row)
    assert widget.statusIcon.isHidden() and widget.statusLabel.text() == row.summary
    changed.assert_not_called()


@pytest.mark.parametrize("key, kind, icon", [
    ("notify_telegram_token", "warning", InfoBarIcon.WARNING),
    ("", "error", InfoBarIcon.ERROR),
])
def test_channel_validation_and_save_failure_use_distinct_levels(content_window, monkeypatch, key, kind, icon):
    model = notify_model.NotifyModel(content_window)
    # 同一文案，结果按字段校验或整体保存失败判定。
    errors = {key: "请检查设置"}
    monkeypatch.setattr(model, "save", lambda *_: errors)
    monkeypatch.setattr(model, "set_enabled", lambda *_: errors)
    content_window.resize(1024, 768)
    content_window.show()
    dialog = ChannelDialog(model, "telegram", content_window)
    dialog.show()
    dialog.yesButton.click()
    label = dialog.errors[key] if key else dialog.formError
    assert dialog.isVisible() and label.isVisible()
    assert label.lightColor == label.darkColor == tone(kind)[1]
    dialog.reject()

    panel = ChannelPanel(content_window, model, content_window)
    panel._enable("telegram", True)
    bar, = content_window.findChildren(InfoBar)
    assert bar.icon == icon and bar.content == errors[key]


def test_missing_qq_credentials_warn_before_binding(content_window, monkeypatch):
    model = notify_model.NotifyModel(content_window)
    monkeypatch.setattr(model, "form", lambda _: {"notify_qqbot_appid": "", "notify_qqbot_client_secret": ""})
    thread = Mock()
    monkeypatch.setattr(notify_model, "QqBotBindThread", thread)
    assert not model.bind_qq("user")
    thread.assert_not_called()
    bar = content_window.findChild(InfoBar)
    assert isinstance(bar.iconWidget, NoticeIcon) and bar.iconWidget._icon == InfoBarIcon.WARNING
    assert bar.position == InfoBarPosition.TOP_RIGHT


@pytest.mark.parametrize(("success", "value", "icon"), [
    (True, "sample-id", InfoBarIcon.SUCCESS),
    (False, "timeout", InfoBarIcon.ERROR),
])
def test_qq_binding_replaces_progress_with_result(content_window, qtbot, success, value, icon):
    model = notify_model.NotifyModel(content_window)
    model._save_binding = False
    tip = model._tooltip = notify_model.StateToolTip("绑定", "等待", content_window)
    tip.show()
    with qtbot.waitSignal(model.bound) as event:
        model._bound(success, "user", value)
    assert event.args == [success, "notify_qqbot_openid", value]
    assert tip.isHidden() and model._tooltip is None
    bar, = content_window.findChildren(InfoBar)
    assert bar.icon == icon
    assert bar.content == (tr("绑定成功") if success else tr("绑定失败"))


def test_qq_bind_ready_expands_tooltip_for_long_code_hint(content_window):
    model = notify_model.NotifyModel(content_window)
    model._bind_tip = "点击「开始监听」后，请在 120 秒内用 QQ 私聊机器人并发送验证码 1234"
    tip = model._tooltip = notify_model.StateToolTip("自动绑定收件标识", "正在连接机器人网关，请稍候", content_window)
    tip.show()
    narrow = tip.width()
    model._on_bind_ready()
    assert tip.contentLabel.text() == model._bind_tip
    assert tip.width() >= tip.contentLabel.width() + 56
    assert tip.width() > narrow


def test_qq_retry_clears_only_the_binding_error(content_window, qtbot, monkeypatch):
    from module.notification.qqbot import QqBotOpenIdBinder

    model = notify_model.NotifyModel(content_window)
    dialog = ChannelDialog(model, "qqbot", content_window)
    other = ChannelDialog(model, "telegram", content_window)
    monkeypatch.setattr(notify_model.MessageBox, "exec", lambda _: True)
    capture = Mock(side_effect=[TimeoutError(), "sample-id"])
    monkeypatch.setattr(QqBotOpenIdBinder, "capture", capture)
    draft = {"notify_qqbot_appid": "sample", "notify_qqbot_client_secret": "draft"}
    for success in (False, True):
        with qtbot.waitSignal(model.bound) as event:
            assert model.bind_qq("user", draft)
        qtbot.waitUntil(lambda: not notify_model._bindings)
        assert event.args[0] is success
        assert dialog.formError.isHidden() == success
        assert other.formError.isHidden()
    assert dialog.editors["notify_qqbot_openid"][1].text() == "sample-id"
    dialog._showErrors({"": "save error"})
    model.bound.emit(True, "notify_qqbot_openid", "updated")
    assert dialog.formError.text() == "save error" and not dialog.formError.isHidden()


@pytest.mark.parametrize("success", [False, True])
def test_channel_test_uses_current_delivery_not_history(content_window, qtbot, monkeypatch, success):
    model = notify_model.NotifyModel(content_window)
    row = AddedChannel(CHANNEL_BY_ID["telegram"], True, "summary", Delivery("", not success, "timeout"))
    monkeypatch.setattr(model, "added", lambda: [row])
    send = Mock(return_value=Delivery("", True)) if success else Mock(side_effect=TimeoutError())
    monkeypatch.setattr(notify_model.channels, "send_test", send)
    panel = ChannelPanel(content_window, model, content_window)
    button = panel.rows["telegram"].testButton
    with qtbot.waitSignal(model.testFinished):
        button.click()
        assert not button.isEnabled()
    send.assert_called_once()
    assert button.isEnabled()
    bar, = content_window.findChildren(InfoBar)
    assert bar.icon == (InfoBarIcon.SUCCESS if success else InfoBarIcon.ERROR)
    assert panel.rows["telegram"].row.last.success != success


def test_running_guard_uses_warning_at_top(content_window, monkeypatch):
    monkeypatch.setattr(backend, "read_active_run", lambda: None)
    assert not backend.block_while_running(content_window, "guard")
    assert content_window.findChild(InfoBar) is None
    monkeypatch.setattr(backend, "read_active_run", lambda: object())
    assert backend.block_while_running(content_window, "guard")
    bar = content_window.findChild(InfoBar)
    assert isinstance(bar.iconWidget, NoticeIcon) and bar.iconWidget._icon == InfoBarIcon.WARNING
    assert bar.position == InfoBarPosition.TOP and bar.content == "guard"
