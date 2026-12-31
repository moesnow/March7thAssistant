from datetime import datetime, timezone
from threading import Event
from unittest.mock import Mock

import pytest

from qfluentwidgets import MessageBox
from app.common.icon import UiIcon
from app.common.mascot import Mascot
from app.common.notice import NoticeLevel
from app.toolbox import redemption
from tests.test_app.mascot_assertions import assert_pose


@pytest.mark.parametrize("backend", ["adb", "cloud", "netease"])
def test_remote_backend_fetches_cn_codes_without_desktop_registry(qtbot, monkeypatch, page_config, backend):
    page_config(f"control_backend: {backend}\n")
    card = redemption.RedemptionCodeCard(UiIcon.TICKET)
    qtbot.addWidget(card)
    if redemption.sys.platform == "win32":
        monkeypatch.setattr("utils.registry.star_rail_setting.get_server_by_registry",
                            lambda: pytest.fail("读取了无关的桌面服务器配置"))
    monkeypatch.setattr(redemption, "sys", Mock(platform="win32"))
    assert card._get_server() == "cn"


def test_adb_global_client_fetches_global_codes_in_toolbox(qtbot, monkeypatch, page_config):
    page_config("control_backend: adb\nadb_game_client: global\n")
    card = redemption.RedemptionCodeCard(UiIcon.TICKET)
    qtbot.addWidget(card)
    if redemption.sys.platform == "win32":
        monkeypatch.setattr("utils.registry.star_rail_setting.get_server_by_registry",
                            lambda: pytest.fail("读取了无关的桌面服务器配置"))
    assert card._get_server() == "global"


@pytest.mark.parametrize("fallback", [False, True])
def test_task_code_lookup_keeps_list_and_expiration_filter(monkeypatch, fallback):
    from tasks.daily import redemption as daily

    rows = [
        {"server": "cn", "code": "OLD", "expires_at": "2024-12-31T00:00:00Z"},
        {"server": "cn", "code": "VALID", "expires_at": "2025-01-02T00:00:00Z"},
        {"server": "global", "code": "OTHER"},
    ]
    online = Mock(side_effect=OSError()) if fallback else Mock(return_value=rows)
    monkeypatch.setattr(daily, "load_codes_from_url", online)
    local = Mock(return_value=rows)
    monkeypatch.setattr(daily, "load_codes", local)
    assert daily.valid_codes_for_server("cn", datetime(2025, 1, 1, tzinfo=timezone.utc)) == ["VALID"]
    assert local.called == fallback


@pytest.mark.parametrize(("online", "builtin", "level", "expected"), [
    (["NEW"], None, NoticeLevel.SUCCESS, "NEW"),
    ([], None, NoticeLevel.INFO, "KEEP"),
    (["USED"], None, NoticeLevel.INFO, "KEEP"),
    (None, ["LOCAL"], NoticeLevel.WARNING, "LOCAL"),
    (None, [], NoticeLevel.ERROR, "KEEP"),
    (None, ["USED"], NoticeLevel.ERROR, "KEEP"),
    (None, None, NoticeLevel.ERROR, "KEEP"),
])
def test_fetch_notices_follow_source_and_result(qtbot, monkeypatch, page_config, online, builtin, level, expected):
    from tasks.daily import redemption as daily

    page_config("redemption_code: [KEEP]\nalready_used_codes: [USED]\n")
    card = redemption.RedemptionCodeCard(UiIcon.TICKET)
    qtbot.addWidget(card)
    monkeypatch.setattr(card, "_get_server", lambda: "cn")
    notice = Mock()
    monkeypatch.setattr(redemption, "show_notice", notice)

    def codes(values):
        if values is None:
            raise OSError()
        return [{"server": "cn", "code": value} for value in values]

    monkeypatch.setattr(daily, "load_codes_from_url", lambda _: codes(online))
    local = Mock(side_effect=lambda _: codes(builtin))
    monkeypatch.setattr(daily, "load_codes", local)

    def edit(box):
        box.fetchButton.click()
        assert notice.call_args.args[0] == NoticeLevel.INFO
        qtbot.waitUntil(box.fetchButton.isEnabled)
        assert [call.args[0] for call in notice.call_args_list] == [NoticeLevel.INFO, level]
        assert box.getText() == expected
        return False

    monkeypatch.setattr(redemption.MessageBoxEditCode, "exec", edit)
    card.button.click()
    assert local.called == (online is None)


def test_fetch_edit_used_codes_and_execute(qtbot, monkeypatch, page_config):
    config = page_config("redemption_code: [OLD]\nalready_used_codes: [USED]\n")
    card = redemption.RedemptionCodeCard(UiIcon.TICKET)
    qtbot.addWidget(card)
    monkeypatch.setattr(card, "_get_server", lambda: "cn")
    monkeypatch.setattr(redemption, "show_notice", Mock())
    fetch = Mock(return_value=(["USED", "NEW"], False))
    monkeypatch.setattr("tasks.daily.redemption.query_valid_codes", fetch)
    start = Mock()
    monkeypatch.setattr(redemption, "start_task", start)
    confirmed = []
    def clear(box):
        assert_pose(box.mascotLabel.pixmap(), Mascot.BOX)
        confirmed.append(True)
        return len(confirmed) == 2
    def edit(box):
        if box.textEdit.isReadOnly():
            assert box.getText() == "USED" and box.fetchButton.isHidden()
            return False
        assert box.getText() == "OLD"
        box.fetchButton.click()
        qtbot.waitUntil(box.fetchButton.isEnabled)
        assert box.getText() == "NEW"
        box.viewUsedButton.click()
        box.clearUsedButton.click()
        assert config.already_used_codes == ["USED"]
        box.clearUsedButton.click()
        assert config.already_used_codes == []
        box.textEdit.setPlainText(" N-E W  \n 礼包1!")
        return True
    monkeypatch.setattr(MessageBox, "exec", clear)
    monkeypatch.setattr(redemption.MessageBoxEditCode, "exec", edit)
    card.button.click()
    fetch.assert_called_once_with("cn")
    assert config.redemption_code == ["NEW", "礼包1"]
    start.assert_called_once_with("redemption")


def test_reopened_editor_ignores_previous_fetch(qtbot, monkeypatch, page_config):
    config = page_config("redemption_code: [original]\n")
    card = redemption.RedemptionCodeCard(UiIcon.TICKET)
    qtbot.addWidget(card)
    monkeypatch.setattr(card, "_get_server", lambda: "cn")
    monkeypatch.setattr(redemption, "show_notice", Mock())
    release = Event()
    def fetch(server):
        assert release.wait(4)
        return ["stale"], False
    monkeypatch.setattr("tasks.daily.redemption.query_valid_codes", fetch)
    pending = []
    def edit(box):
        if not pending:
            box.fetchButton.click()
            pending.append(card._fetch_job)
        else:
            with qtbot.waitSignal(pending[0].signals.finished):
                release.set()
            assert box.getText() == "original" and box.fetchButton.isEnabled()
        return False
    monkeypatch.setattr(redemption.MessageBoxEditCode, "exec", edit)
    try:
        card.button.click()
        card.button.click()
        assert config.redemption_code == ["original"]
    finally:
        release.set()


def test_global_toolbox_scopes_fetch_view_and_clear_to_global_server(qtbot, monkeypatch, page_config):
    config = page_config(
        "control_backend: adb\n"
        "adb_game_client: global\n"
        "already_used_codes:\n"
        "  - SHARED\n"
        "  - CNONLY\n"
        "  - global:STARRAILGIFT\n"
    )
    card = redemption.RedemptionCodeCard(UiIcon.TICKET)
    qtbot.addWidget(card)
    monkeypatch.setattr(redemption, "show_notice", Mock())
    fetch = Mock(return_value=(["SHARED", "STARRAILGIFT", "GLOBALNEW"], False))
    monkeypatch.setattr("tasks.daily.redemption.query_valid_codes", fetch)
    monkeypatch.setattr(MessageBox, "exec", lambda self: True)

    seen_used = []

    def edit(box):
        if box.textEdit.isReadOnly():
            seen_used.append(box.getText())
            return False
        box.fetchButton.click()
        qtbot.waitUntil(box.fetchButton.isEnabled)
        assert box.getText() == "SHARED\nGLOBALNEW"
        box.viewUsedButton.click()
        box.clearUsedButton.click()
        return False

    monkeypatch.setattr(redemption.MessageBoxEditCode, "exec", edit)
    card.button.click()
    fetch.assert_called_once_with("global")
    assert seen_used == ["STARRAILGIFT"]
    assert config.already_used_codes == ["SHARED", "CNONLY"]


def test_fetch_discards_result_when_server_changes_in_flight(qtbot, monkeypatch, page_config):
    config = page_config("control_backend: adb\nadb_game_client: global\nredemption_code: [KEEP]\n")
    card = redemption.RedemptionCodeCard(UiIcon.TICKET)
    qtbot.addWidget(card)
    monkeypatch.setattr(redemption, "show_notice", Mock())
    release = Event()

    def fetch(server):
        assert server == "global"
        assert release.wait(4)
        return ["STARRAILGIFT"], False

    monkeypatch.setattr("tasks.daily.redemption.query_valid_codes", fetch)

    def edit(box):
        box.fetchButton.click()
        job = card._fetch_job
        config.set_value("adb_game_client", "cn")
        with qtbot.waitSignal(job.signals.finished):
            release.set()
        assert box.getText() == "KEEP" and box.fetchButton.isEnabled()
        return False

    monkeypatch.setattr(redemption.MessageBoxEditCode, "exec", edit)
    try:
        card.button.click()
    finally:
        release.set()
