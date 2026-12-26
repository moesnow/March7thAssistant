"""桌面目录失联不能拖住主界面或解释器退出。"""
from pathlib import Path
import subprocess
import sys
import textwrap
from threading import Event
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.common import desktop_shortcut as shortcuts


def test_blocked_desktop_lookup_does_not_prevent_process_exit():
    # 用独立解释器覆盖退出时自动等待线程池的路径，不访问真实桌面。
    script = textwrap.dedent("""
        from threading import Event
        from types import SimpleNamespace
        from app.common import desktop_shortcut as shortcuts

        entered = Event()
        def unavailable():
            entered.set()
            Event().wait()

        shortcuts.sys = SimpleNamespace(platform='linux')
        shortcuts._desktop_directory = unavailable
        shortcuts.sync_desktop_shortcuts(False, 'assets/logo/March7th.ico')
        assert entered.wait(3)
    """)
    subprocess.run([sys.executable, '-c', script], cwd=Path(__file__).resolve().parents[2], timeout=15, check=True)


def test_slow_sync_only_applies_latest_pending_theme():
    entered, release = Event(), Event()
    applied = []

    def slow():
        entered.set()
        release.wait(5)
        applied.append('first')

    try:
        shortcuts._schedule(slow)
        assert entered.wait(3)
        shortcuts._schedule(applied.append, 'stale')
        shortcuts._schedule(applied.append, 'latest')
        assert not shortcuts._wait_for_sync(0)
    finally:
        release.set()
        assert shortcuts._wait_for_sync(5)
    assert applied == ['first', 'latest']


@pytest.mark.parametrize('fstype', ['nfs', 'nfs4', 'cifs', 'smb3', 'fuse.sshfs'])
def test_remote_desktop_skipped_before_directory_access(monkeypatch, tmp_path, fstype):
    mount = SimpleNamespace(mountpoint=str(tmp_path), fstype=fstype)
    monkeypatch.setattr('psutil.disk_partitions', lambda all: [mount])
    monkeypatch.setattr(shortcuts, 'sys', SimpleNamespace(platform='linux'))
    probe = Mock(return_value=False)
    monkeypatch.setattr(Path, 'is_dir', probe)
    shortcuts._sync(lambda: str(tmp_path / 'Desktop'), False, Path(__file__), None, None)
    probe.assert_not_called()


def test_unrelated_network_mount_does_not_block_local_desktop(monkeypatch, tmp_path):
    desktop = tmp_path / 'Desktop'
    desktop.mkdir()
    mounts = [SimpleNamespace(mountpoint=str(tmp_path / 'Desk'), fstype='nfs4'),
              SimpleNamespace(mountpoint=str(tmp_path), fstype='ext4')]
    monkeypatch.setattr('psutil.disk_partitions', lambda all: mounts)
    monkeypatch.setattr(shortcuts, 'sys', SimpleNamespace(platform='linux'))
    sync = Mock()
    monkeypatch.setattr('app.common.linux_shortcut.sync_linux_shortcuts', sync)
    shortcuts._sync(lambda: str(desktop), True, Path(__file__), None, None)
    sync.assert_called_once_with(desktop, True, Path(__file__))
