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
from app.common.theme_assets import desktop_icon_paths


@pytest.mark.parametrize('platform', ['win32', 'darwin', 'linux'])
def test_defaults_never_look_up_desktop_or_schedule_sync(monkeypatch, platform):
    monkeypatch.setattr(shortcuts, 'sys', SimpleNamespace(platform=platform))
    lookup, schedule, resources = Mock(), Mock(), Mock()
    monkeypatch.setattr(shortcuts, '_desktop_directory', lookup)
    monkeypatch.setattr(shortcuts, '_schedule', schedule)
    monkeypatch.setattr(shortcuts.paths, 'resource_dir', resources)
    shortcuts.sync_desktop_shortcuts(True, 'assets/logo/evernight/icon.ico')
    lookup.assert_not_called()
    schedule.assert_not_called()
    resources.assert_not_called()


def test_disabling_both_options_cancels_pending_desktop_lookup(monkeypatch):
    lookup = Mock(return_value='')
    monkeypatch.setattr(shortcuts, '_desktop_directory', lookup)
    monkeypatch.setattr(shortcuts, 'sys', SimpleNamespace(platform='linux'))
    entered, release = Event(), Event()

    def slow():
        entered.set()
        release.wait(5)

    try:
        shortcuts._schedule(slow)
        assert entered.wait(3)
        shortcuts.sync_desktop_shortcuts(False, 'assets/logo/March7th.ico', sync_name=True)
        shortcuts.sync_desktop_shortcuts(False, 'assets/logo/March7th.ico', sync_name=False)
    finally:
        release.set()
        assert shortcuts._wait_for_sync(5)
    lookup.assert_not_called()


def test_recognizes_previous_holiday_icons_from_registered_themes(monkeypatch, tmp_path):
    from utils.holiday import HOLIDAY_BY_ID, HolidayTheme

    theme = HolidayTheme('festival', '年度款', 10, lambda _: False, logo_variants=('first',))
    monkeypatch.setitem(HOLIDAY_BY_ID, theme.id, theme)
    icons = desktop_icon_paths(tmp_path)
    assert tmp_path / 'assets/logo/festival.ico' in icons
    assert tmp_path / 'assets/logo/evernight/festival.ico' in icons
    assert tmp_path / 'assets/logo/evernight/festival_first.ico' in icons
    assert tmp_path / 'assets/logo/festival_custom.ico' not in icons
    assert tmp_path / 'assets/logo/other.ico' not in icons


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
        shortcuts.sync_desktop_shortcuts(False, 'assets/logo/March7th.ico', sync_icon=True)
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
    shortcuts._sync(lambda: str(tmp_path / 'Desktop'), shortcuts.ShortcutUpdate(None, Path(__file__)), None, None)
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
    update = shortcuts.ShortcutUpdate(None, Path(__file__))
    shortcuts._sync(lambda: str(desktop), update, None, None)
    sync.assert_called_once_with(desktop, update)
