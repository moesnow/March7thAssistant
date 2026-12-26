import sys
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from utils import desktop_twin as twin


@pytest.fixture
def token(tmp_path, monkeypatch):
    monkeypatch.setattr(twin.paths, "runs_dir", lambda: str(tmp_path / "runs"))
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    token = Mock()
    sid = Mock()
    sid.GetSubAuthority.return_value = 0x1000
    security = SimpleNamespace(OpenProcessToken=Mock(return_value=token), TokenIntegrityLevel=25,
                               GetTokenInformation=Mock(return_value=(sid, 96)))
    monkeypatch.setitem(sys.modules, "win32security", security)
    monkeypatch.setitem(sys.modules, "win32api", SimpleNamespace(GetCurrentProcess=lambda: 123))
    monkeypatch.setitem(sys.modules, "win32con", SimpleNamespace(TOKEN_QUERY=8))
    return token, security


def test_low_integrity_can_write_and_leaves_no_files(token, tmp_path):
    handle, security = token
    twin.check_write_access(tmp_path / "StarRail.exe")
    security.OpenProcessToken.assert_called_once_with(123, 8)
    security.GetTokenInformation.assert_called_once_with(handle, 25)
    handle.Close.assert_called_once_with()
    assert set(tmp_path.rglob("*")) == {tmp_path / "runs", tmp_path / "March7thAssistant"}


def test_game_check_reports_all_denied_paths(token, tmp_path, monkeypatch):
    exe = tmp_path / "StarRail.exe"
    exe.touch()
    persistent = tmp_path / "StarRail_Data" / "Persistent"
    persistent.mkdir(parents=True)
    probe = Mock(side_effect=PermissionError(13, "拒绝访问"))
    monkeypatch.setattr(twin.tempfile, "NamedTemporaryFile", probe)
    with pytest.raises(twin.DesktopTwinError) as caught:
        twin.check_game_config(Mock(get_value=Mock(return_value="direct")), 1, game_path=exe)
    message = str(caught.value)
    assert "Low IL" in message and "备份配置" in message
    assert message.count("拒绝访问") == 3
    for directory in (tmp_path / "runs", tmp_path / "March7thAssistant", persistent):
        assert str(directory) in message


def test_token_query_failure_still_checks_writes(token, tmp_path):
    handle, security = token
    security.GetTokenInformation.side_effect = OSError("token unavailable")
    (tmp_path / "runs").touch()
    with pytest.raises(twin.DesktopTwinError, match="完整性级别：未知"):
        twin.check_write_access()
    handle.Close.assert_called_once_with()
    assert (tmp_path / "March7thAssistant").is_dir()
