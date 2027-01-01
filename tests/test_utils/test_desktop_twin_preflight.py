import sys
from pathlib import Path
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
    monkeypatch.setattr(Path, "open", probe)
    with pytest.raises(twin.DesktopTwinError) as caught:
        twin.check_game_config(Mock(get_value=Mock(return_value="direct")), 1, game_path=exe)
    message = str(caught.value)
    assert "Low IL" in message and "备份配置" in message
    assert message.count("拒绝访问") == 3
    assert probe.call_count == 3
    for directory in (tmp_path / "runs", tmp_path / "March7thAssistant", persistent):
        assert str(directory) in message


def test_token_query_failure_still_checks_writes(token, tmp_path):
    handle, security = token
    security.GetTokenInformation.side_effect = OSError("token unavailable")
    (tmp_path / "runs").touch()
    with pytest.raises(twin.DesktopTwinError, match="完整性级别：未知"):
        twin.check_write_access()
    handle.Close.assert_called_once_with()
    assert not (tmp_path / "March7thAssistant").exists()


def test_notify_only_checks_runs_and_game_can_skip_graphics_backup(token, tmp_path, caplog):
    backup = tmp_path / "March7thAssistant"
    backup.touch()  # 不能在此路径下新建备份
    twin.check_write_access()
    assert str(backup) not in caplog.text
    twin.check_write_access(tmp_path / "StarRail.exe")
    assert str(backup) in caplog.text
    assert backup.is_file()


def test_denied_persistent_stops_after_one_attempt(token, tmp_path, monkeypatch):
    persistent = tmp_path / "StarRail_Data" / "Persistent"
    persistent.mkdir(parents=True)
    original = Path.open
    attempts = []

    def open_probe(path, *args, **kwargs):
        if path.parent == persistent:
            attempts.append(path)
            raise PermissionError(13, "拒绝访问")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "open", open_probe)
    with pytest.raises(twin.DesktopTwinError, match="拒绝访问"):
        twin.check_write_access(tmp_path / "StarRail.exe")
    assert len(attempts) == 1
    assert not list(tmp_path.rglob(".preflight_*"))


def test_probe_never_overwrites_or_removes_an_existing_file(token, tmp_path, monkeypatch):
    runs = tmp_path / "runs"
    runs.mkdir()
    existing = runs / ".preflight_taken"
    existing.write_bytes(b"original")
    names = Mock(return_value=SimpleNamespace(hex="taken"))
    monkeypatch.setattr(twin, "uuid4", names)
    with pytest.raises(twin.DesktopTwinError):
        twin.check_write_access()
    assert names.call_count == 3
    names.side_effect = [SimpleNamespace(hex="taken"), SimpleNamespace(hex="free")]
    twin.check_write_access()
    assert list(runs.iterdir()) == [existing]
    assert existing.read_bytes() == b"original"


def test_probe_removes_its_file_when_writing_fails(tmp_path, monkeypatch):
    original = Path.open

    def fail_write(path, mode):
        probe = original(path, mode)
        probe.write = Mock(side_effect=OSError("磁盘已满"))
        return probe

    monkeypatch.setattr(Path, "open", fail_write)
    with pytest.raises(OSError, match="磁盘已满"):
        twin._probe_directory(tmp_path)
    assert not list(tmp_path.iterdir())
