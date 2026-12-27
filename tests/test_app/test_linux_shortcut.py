import os
import subprocess
from unittest.mock import Mock

import pytest

from app.common import linux_shortcut
from app.common.desktop_shortcut import ShortcutUpdate
from app.common.theme_assets import desktop_name


@pytest.fixture
def gio(monkeypatch):
    query = Mock(return_value=b'attributes:\n')
    monkeypatch.setattr(linux_shortcut.subprocess, 'check_output', query)
    return query


@pytest.fixture
def launcher(tmp_path, monkeypatch, gio):
    root = tmp_path / 'March7th Assistant'
    desktop = tmp_path / 'Desktop'
    desktop.mkdir()
    monkeypatch.setattr(linux_shortcut, 'gui_executable_path', lambda: '/usr/bin/python3')
    monkeypatch.setattr(linux_shortcut, 'resource_dir', lambda: root)
    icons = [root / 'assets/logo' / name for name in
             ('March7th.ico', 'christmas.ico', 'evernight/icon.ico', 'evernight/christmas.ico')]
    for icon in icons:
        icon.parent.mkdir(parents=True, exist_ok=True)
        icon.touch()
    text = (
        '# comment\r\n[Desktop Entry]\r\nType=Application\r\nName=March7th Assistant\r\n'
        'Name[zh_CN]=三月七小助手\r\nName[en_US]=Evernight Assistant\r\n'
        f'Exec=/usr/bin/python3 "{root / "app.py"}"\r\nIcon={icons[0]}\r\n'
        'X-Test=keep\r\n[Desktop Action Run]\r\nName=Run\r\nExec=other\r\n'
    )
    return desktop / 'March7thAssistant.desktop', text, icons


def test_existing_launcher_tracks_theme_and_holiday_without_changing_identity(launcher):
    path, text, icons = launcher
    path.write_bytes(text.encode())
    path.chmod(0o755)
    original = path.stat()
    for i in (0, 1, 3, 2, 0):
        night = i >= 2
        linux_shortcut.sync_linux_shortcuts(path.parent, ShortcutUpdate(desktop_name(night), icons[i]))
        expected = text.replace(str(icons[0]), str(icons[i]))
        name = '长夜月小助手' if night else '三月七小助手'
        expected = expected.replace('Name=March7th Assistant', f'Name={name}')
        expected = expected.replace('Name[en_US]=Evernight Assistant', f'Name[en_US]={name}')
        expected = expected.replace('Name[zh_CN]=三月七小助手', f'Name[zh_CN]={name}')
        assert path.read_bytes() == expected.encode()
        assert path.stat().st_mode == original.st_mode
        assert path.stat().st_ino == original.st_ino
    assert list(path.parent.iterdir()) == [path]


def test_independent_options_preserve_localized_names_or_icon(launcher):
    path, text, icons = launcher
    path.write_bytes(text.encode())
    linux_shortcut.sync_linux_shortcuts(path.parent, ShortcutUpdate(None, icons[3]))
    icon_only = text.replace(str(icons[0]), str(icons[3]))
    assert path.read_bytes() == icon_only.encode()

    linux_shortcut.sync_linux_shortcuts(path.parent, ShortcutUpdate('长夜月小助手', None))
    both = icon_only.replace('March7th Assistant\r\n', '长夜月小助手\r\n')
    both = both.replace('三月七小助手', '长夜月小助手').replace('Evernight Assistant', '长夜月小助手')
    assert path.read_bytes() == both.encode()


def test_cancelled_during_gio_lookup_does_not_write(launcher, gio):
    path, text, icons = launcher
    path.write_bytes(text.encode())
    update = ShortcutUpdate('长夜月小助手', icons[3])

    def cancel(*args, **kwargs):
        update.cancelled.set()
        return b'attributes:\n'

    gio.side_effect = cancel
    linux_shortcut.sync_linux_shortcuts(path.parent, update)
    gio.assert_called_once()
    assert path.read_bytes() == text.encode()


def test_xfce_checksum_protects_only_the_marked_entry(launcher, gio):
    path, text, icons = launcher
    other = path.with_name('三月七小助手.desktop')
    for entry in (path, other):
        entry.write_bytes(text.encode())
        entry.chmod(0o755)

    def attributes(command, **kwargs):
        assert command[:-1] == ['gio', 'info', '-n', '-a', 'metadata::xfce-exe-checksum']
        assert 0 < kwargs['timeout'] <= 5
        if command[-1] == str(path):
            return b'attributes:\n  metadata::xfce-exe-checksum: abc\n'
        return b'attributes:\n'

    gio.side_effect = attributes
    linux_shortcut.sync_linux_shortcuts(path.parent, ShortcutUpdate('长夜月小助手', icons[3]))
    assert path.read_bytes() == text.encode()
    assert 'Name=长夜月小助手' in other.read_text(encoding='utf-8')
    assert sorted(call.args[0][-1] for call in gio.call_args_list) == sorted([str(path), str(other)])


@pytest.mark.parametrize('error', [subprocess.TimeoutExpired('gio', 2), subprocess.CalledProcessError(1, 'gio')])
def test_preserves_entry_if_gvfs_query_fails(launcher, gio, error):
    path, text, icons = launcher
    path.write_bytes(text.encode())
    gio.side_effect = error
    linux_shortcut.sync_linux_shortcuts(path.parent, ShortcutUpdate('长夜月小助手', icons[2]))
    assert path.read_bytes() == text.encode()


@pytest.mark.parametrize('desktop, thunar, preserve', [
    ('X-Cinnamon:XFCE', None, True),
    ('KDE', '/usr/bin/thunar', True),
    ('KDE', None, False),
])
def test_missing_gio_is_conservative_for_xfce_and_thunar(launcher, gio, monkeypatch, desktop, thunar, preserve):
    path, text, icons = launcher
    path.write_bytes(text.encode())
    gio.side_effect = FileNotFoundError
    monkeypatch.setenv('XDG_CURRENT_DESKTOP', desktop)
    monkeypatch.delenv('XDG_SESSION_DESKTOP', raising=False)
    monkeypatch.delenv('DESKTOP_SESSION', raising=False)
    monkeypatch.setattr(linux_shortcut.shutil, 'which', lambda name: thunar)
    linux_shortcut.sync_linux_shortcuts(path.parent, ShortcutUpdate('长夜月小助手', icons[2]))
    assert (path.read_bytes() == text.encode()) is preserve


@pytest.mark.parametrize('old, new', [
    ('Name=March7th Assistant', 'Name=Custom'),
    ('Name=March7th Assistant', 'Name=12345'),
    ('Name[en_US]=Evernight Assistant', 'Name[ja]=私の助手'),
    ('Name[zh_CN]=三月七小助手', 'Name[zh_CN]=☆_7!@'),
    ('三月七小助手', '专用启动器'),
    ('Icon=', 'Icon=/custom/'),
    ('/usr/bin/python3', '/usr/local/bin/python3'),
    ('app.py"', 'app.py" --task daily'),
    ('app.py"', 'other/app.py"'),
    ('app.py"', 'app.py'),
    ('Type=Application', 'Type=Link'),
])
def test_preserves_custom_or_unrelated_launchers(launcher, old, new):
    path, text, icons = launcher
    custom = text.replace(old, new).encode()
    path.write_bytes(custom)
    linux_shortcut.sync_linux_shortcuts(path.parent, ShortcutUpdate('长夜月小助手', icons[3]))
    assert path.read_bytes() == custom


def test_never_creates_or_renames_launchers(launcher):
    path, text, icons = launcher
    other = path.with_name('custom.desktop')
    other.write_bytes(text.encode())
    linux_shortcut.sync_linux_shortcuts(path.parent, ShortcutUpdate('长夜月小助手', icons[2]))
    assert list(path.parent.iterdir()) == [other]
    assert other.read_bytes() == text.encode()


def test_bad_encoding_does_not_block_another_shortcut(launcher):
    path, text, icons = launcher
    malformed = path.with_name('三月七小助手.desktop')
    malformed.write_bytes(b'\xff')
    path.write_bytes(text.encode())
    linux_shortcut.sync_linux_shortcuts(path.parent, ShortcutUpdate('长夜月小助手', icons[3]))
    assert malformed.read_bytes() == b'\xff'
    assert 'Name=长夜月小助手' in path.read_text(encoding='utf-8')


@pytest.mark.skipif(os.name == 'nt', reason='Linux 链接')
def test_ignores_linked_launchers(launcher):
    path, text, icons = launcher
    other = path.parent.parent / 'other.desktop'
    other.write_bytes(text.encode())
    path.symlink_to(other)
    path.with_name('三月七小助手.desktop').hardlink_to(other)
    linux_shortcut.sync_linux_shortcuts(path.parent, ShortcutUpdate('长夜月小助手', icons[3]))
    assert other.read_bytes() == text.encode()
