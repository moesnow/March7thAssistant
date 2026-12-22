import pytest
from module.accounts.store import xor_encrypt_to_base64, xor_decrypt_from_base64


class TestXorEncrypt:
    def test_returns_base64_string(self):
        result = xor_encrypt_to_base64("hello")
        assert isinstance(result, str)
        assert len(result) > 0

    def test_different_inputs_different_outputs(self):
        r1 = xor_encrypt_to_base64("hello")
        r2 = xor_encrypt_to_base64("world")
        assert r1 != r2

    def test_empty_string(self):
        result = xor_encrypt_to_base64("")
        assert result == ""

    def test_unicode(self):
        result = xor_encrypt_to_base64("你好世界")
        assert isinstance(result, str)
        assert len(result) > 0


class TestXorDecrypt:
    def test_decrypt_empty(self):
        result = xor_decrypt_from_base64("")
        assert result == ""


class TestXorRoundtrip:
    def test_basic_roundtrip(self):
        original = "hello"
        encrypted = xor_encrypt_to_base64(original)
        decrypted = xor_decrypt_from_base64(encrypted)
        assert decrypted == original

    def test_unicode_roundtrip(self):
        original = "你好世界"
        encrypted = xor_encrypt_to_base64(original)
        decrypted = xor_decrypt_from_base64(encrypted)
        assert decrypted == original

    def test_with_comma(self):
        original = "user@example.com,password123"
        encrypted = xor_encrypt_to_base64(original)
        decrypted = xor_decrypt_from_base64(encrypted)
        assert decrypted == original

    def test_long_string(self):
        original = "a" * 1000
        encrypted = xor_encrypt_to_base64(original)
        decrypted = xor_decrypt_from_base64(encrypted)
        assert decrypted == original

    def test_special_characters(self):
        original = "!@#$%^&*()_+-=[]{}|;':\",./<>?"
        encrypted = xor_encrypt_to_base64(original)
        decrypted = xor_decrypt_from_base64(encrypted)
        assert decrypted == original


def _account_info(**fields):
    from app.content.account_model import _info
    row = dict(uid="100000789", masked_uid="1•••789", name="虚构主号", server="cn", rotate=True, plan="shared",
               game_path="", refresh_hour=None, auto_login=False, password_status="missing", has_snapshot=True,
               login_status="ready", snapshot_saved_at=0, is_logged_in=False, status="idle",
               status_text="今日未运行", week=[], color=3)
    return _info({**row, **fields})


def test_account_model_exposes_saved_name_uid_and_date():
    item = _account_info()
    assert item.name == "虚构主号" and item.masked == "1•••789" and item.uid == "100000789"
    assert item.saved_at is None and item.color == 3 and item.credentials == "none"


@pytest.mark.parametrize("status, tone, icon", [
    ("timeout", "error", "alert"), ("aborted", "error", "alert"), ("failed", "error", "alert"),
    ("blocked", "warning", "triangle"), ("partial", "warning", "triangle"),
    ("skipped", "neutral", "dash"), ("stopped", "neutral", "info"),
])
def test_account_result_in_list_card_and_details(qtbot, monkeypatch, status, tone, icon):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from PySide6.QtCore import QEvent, QPoint
    from PySide6.QtGui import QHelpEvent
    from app.accounts.account_list import AccountList, STATUS
    from app.accounts.detail import AccountDetail
    from app.content.account_model import AccountModel
    from module.overview.labels import result_label

    label = result_label(status)
    info = _account_info(status=status, status_text=label, reason="运行说明",
                         week=[dict(date="2026-11-24", status=status, run_id="run")])
    accounts, detail = AccountList(), AccountDetail()
    qtbot.addWidget(accounts)
    qtbot.addWidget(detail)
    accounts.setAccounts([info])
    detail.setAccount(info, active=True, current=True, busy=False, diffs=[], default_hour=4)
    card = AccountModel.card(SimpleNamespace(config=None, editing=lambda: info))

    assert STATUS[info.status.kind] == (tone, icon)
    if tone == "neutral":
        assert not card[-1] and detail.problem.isHidden() and not accounts.item(0).toolTip()
    else:
        assert card[-2:] == (label, tone) and accounts.item(0).toolTip() == label
        assert not detail.problem.isHidden() and detail.problem._kind == tone
        assert detail.problem.textLabel.text() == "运行说明"

    tooltip = Mock()
    monkeypatch.setattr("app.accounts.detail.QToolTip", tooltip)
    detail.week.strip.event(QHelpEvent(QEvent.Type.ToolTip, QPoint(3, 3), QPoint(3, 3)))
    assert tooltip.showText.call_args.args[1] == f"11-24 {label}"
