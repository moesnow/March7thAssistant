"""临时目录里的 Finder 替身。跨平台模拟系统接口，Mac 上额外验证原生读写。"""
from contextlib import nullcontext
from pathlib import Path
import sys
from threading import current_thread, main_thread
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from app.common import desktop_shortcut, macos_shortcut as finder, window_icon
from app.common.theme_assets import application_icon_path, desktop_name
from tests.test_app.test_language_switch import window


ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def mac(tmp_path, monkeypatch):
    desktop = tmp_path / 'Desktop'
    desktop.mkdir()
    bundle = tmp_path / 'March7th Assistant.app'
    bundle.mkdir()
    attrs = {}
    writes = []

    class URL:
        @staticmethod
        def fileURLWithPath_isDirectory_(path, directory):
            return URL(Path(path))

        def __init__(self, path):
            self.path = path

        def getResourceValue_forKey_error_(self, out, key, error):
            return True, self.path.read_text(encoding='utf8') == 'alias', None

        @staticmethod
        def URLByResolvingAliasFileAtURL_options_error_(url, options, error):
            assert options == 3
            return SimpleNamespace(isFileURL=lambda: True, path=lambda: str(mac.target)), None

    def move(src, dst, error):
        if Path(dst).exists():
            return False, 'exists'
        Path(src).rename(dst)
        return True, None

    def set_icon(image, path, options):
        assert current_thread() != main_thread()
        assert Path(path).parent == desktop
        writes.append((Path(path).name, image))
        attrs[b'com.apple.FinderInfo'] = bytes(8) + (b'\x84' if image else b'\x80') + bytes(23)
        attrs[b'com.apple.ResourceFork'] = b'reencoded:' + (image or b'')
        return True

    def build(path):
        assert current_thread() == main_thread()
        return SimpleNamespace(copy=lambda: Path(path).relative_to(ROOT).as_posix().encode())

    def sync(evernight, *, sync_icon=True, sync_name=True):
        desktop_shortcut.sync_desktop_shortcuts(
            evernight, window_icon.runtime_icon_path(evernight), sync_icon=sync_icon, sync_name=sync_name,
        )
        assert desktop_shortcut._wait_for_sync(10)

    mac = SimpleNamespace(desktop=desktop, bundle=bundle, target=bundle, attrs=attrs, writes=writes, sync=sync)
    manager = SimpleNamespace(moveItemAtPath_toPath_error_=move)
    workspace = SimpleNamespace(setIcon_forFile_options_=set_icon)
    monkeypatch.setitem(sys.modules, 'objc', SimpleNamespace(autorelease_pool=nullcontext))
    monkeypatch.setitem(sys.modules, 'Foundation', SimpleNamespace(
        NSURL=URL, NSURLIsAliasFileKey='alias', NSURLBookmarkResolutionWithoutMounting=1,
        NSURLBookmarkResolutionWithoutUI=2, NSFileManager=SimpleNamespace(defaultManager=lambda: manager)))
    monkeypatch.setitem(sys.modules, 'AppKit', SimpleNamespace(NSWorkspace=SimpleNamespace(sharedWorkspace=lambda: workspace)))
    monkeypatch.setattr(finder, '_read_attr', lambda path, name: attrs.get(name, b''))
    monkeypatch.setattr(finder, '_write_marker', lambda path, value: attrs.update({finder._MARKER: value}))
    monkeypatch.setattr(desktop_shortcut, 'sys', SimpleNamespace(platform='darwin'))
    monkeypatch.setattr(desktop_shortcut, '_desktop_directory', lambda: str(desktop))
    monkeypatch.setattr(desktop_shortcut.paths, 'bundle_path', lambda: mac.bundle)
    monkeypatch.setattr(desktop_shortcut.paths, 'resource_dir', lambda: ROOT)
    monkeypatch.setattr(window_icon, '_build_macos_dock_nsimage', build)
    return mac


@pytest.mark.parametrize('original, extension', [
    ('三月七小助手', ''),
    ('三月七小助手 替身', ''),
    ('March7th Assistant.app alias', ''),
    ('Evernight Assistant.app', ''),
    ('March7th Assistant.alias', '.alias'),
    ('Evernight Assistant.app.alias', '.alias'),
])
def test_theme_and_christmas_restore_the_right_character(mac, original, extension, christmas_day, qapp):
    march, night = '三月七小助手' + extension, '长夜月小助手' + extension
    mac.sync(True)
    assert not list(mac.desktop.iterdir())
    (mac.desktop / original).write_text('alias', encoding='utf8')
    mac.sync(False)
    assert not mac.writes
    assert list(mac.desktop.iterdir()) == [mac.desktop / march]
    mac.sync(True)
    mac.sync(True)
    assert list(mac.desktop.iterdir()) == [mac.desktop / night]
    christmas_day(24)
    mac.sync(True)
    mac.sync(False)
    assert list(mac.desktop.iterdir()) == [mac.desktop / march]
    mac.sync(True)
    christmas_day(28)
    mac.sync(True)
    mac.sync(False)
    assert mac.writes == [
        (march, b'assets/logo/evernight/icon.ico'),
        (night, b'assets/logo/evernight/christmas.ico'),
        (night, b'assets/logo/christmas.ico'),
        (march, b'assets/logo/evernight/christmas.ico'),
        (night, b'assets/logo/evernight/icon.ico'),
        (night, None),
    ]
    assert (mac.desktop / march).read_text(encoding='utf8') == 'alias'
    assert not mac.attrs[finder._MARKER]


def test_icon_alone_keeps_original_alias_name_and_ignores_destination_collisions(mac):
    original = 'March7th Assistant.app alias'
    (mac.desktop / original).write_text('alias', encoding='utf8')
    taken = mac.desktop / '长夜月小助手'
    taken.write_text('keep', encoding='utf8')
    mac.sync(True, sync_name=False)
    assert mac.writes == [(original, b'assets/logo/evernight/icon.ico')]
    assert (mac.desktop / original).is_file() and taken.read_text(encoding='utf8') == 'keep'


def test_name_alone_neither_builds_nor_clears_an_existing_managed_icon(mac, monkeypatch):
    (mac.desktop / 'March7th Assistant.alias').write_text('alias', encoding='utf8')
    mac.sync(True, sync_name=False)
    before = mac.attrs.copy()
    build = Mock()
    monkeypatch.setattr(window_icon, '_build_macos_dock_nsimage', build)
    mac.sync(False, sync_icon=False)
    assert (mac.desktop / '三月七小助手.alias').exists()
    mac.sync(True, sync_icon=False)
    assert (mac.desktop / '长夜月小助手.alias').exists()
    assert mac.attrs == before and len(mac.writes) == 1
    build.assert_not_called()


def test_already_selected_night_converts_english_alias_and_skips_user_names(mac):
    custom = {'12345', '私の助手', '☆_7!@', 'March7th Assistant 2', '長夜月アシスタント.alias'}
    for name in custom | {'Evernight Assistant alias'}:
        (mac.desktop / name).write_text('alias', encoding='utf8')
    mac.sync(True)
    assert {p.name for p in mac.desktop.iterdir()} == custom | {'长夜月小助手'}
    assert mac.writes == [('Evernight Assistant alias', b'assets/logo/evernight/icon.ico')]


def test_chinese_alias_keeps_priority_over_english_duplicate(mac):
    for name in ('March7th Assistant', '三月七小助手'):
        (mac.desktop / name).write_text('alias', encoding='utf8')
    for night, expected in [(True, '长夜月小助手'), (False, '三月七小助手')]:
        mac.sync(night)
        assert {p.name for p in mac.desktop.iterdir()} == {expected, 'March7th Assistant'}


@pytest.mark.parametrize('case', ['custom', 'other', 'ordinary', 'name', 'collision', 'hardlink', 'source'])
def test_unmanaged_entries_are_untouched(mac, case):
    path = mac.desktop / ('我的小助手' if case == 'name' else '三月七小助手')
    path.write_text('text' if case == 'ordinary' else 'alias', encoding='utf8')
    if case == 'other':
        mac.target = mac.desktop.parent / 'other' / mac.bundle.name
        mac.target.mkdir(parents=True)
    if case == 'custom':
        mac.attrs[b'com.apple.FinderInfo'] = bytes(8) + b'\x84' + bytes(23)
    if case == 'collision':
        (mac.desktop / '长夜月小助手').write_text('keep', encoding='utf8')
    if case == 'hardlink':
        (mac.desktop / 'other').hardlink_to(path)
    if case == 'source':
        mac.bundle = None
    before = {file.name: file.read_bytes() for file in mac.desktop.iterdir()}
    mac.sync(True)
    assert not mac.writes
    assert {file.name: file.read_bytes() for file in mac.desktop.iterdir()} == before


def test_user_icon_replaces_managed_icon(mac):
    (mac.desktop / '三月七小助手').write_text('alias', encoding='utf8')
    mac.sync(True)
    mac.attrs[b'com.apple.ResourceFork'] = b'my own artwork'
    mac.sync(False)
    assert (mac.desktop / '长夜月小助手').exists()
    assert len(mac.writes) == 1


def test_permission_failure_does_not_disable_subsequent_updates(mac, monkeypatch):
    warning = Mock()
    monkeypatch.setattr(finder.log, 'warning', warning)
    (mac.desktop / '三月七小助手').write_text('alias', encoding='utf8')
    with monkeypatch.context() as patch:
        patch.setattr(finder, '_read_attr', Mock(side_effect=PermissionError('denied')))
        mac.sync(True)
    assert not mac.writes and 'denied' in warning.call_args.args[0]
    mac.sync(True)
    assert (mac.desktop / '长夜月小助手').exists()


def test_marker_failure_restores_inherited_icon_before_retry(mac, monkeypatch):
    (mac.desktop / '三月七小助手').write_text('alias', encoding='utf8')
    with monkeypatch.context() as patch:
        patch.setattr(finder, '_write_marker', Mock(side_effect=PermissionError('denied')))
        mac.sync(True)
    assert mac.writes[-1] == ('三月七小助手', None)
    mac.sync(True)
    assert (mac.desktop / '长夜月小助手').exists()
    assert mac.attrs[finder._MARKER]


@pytest.mark.macos
@pytest.mark.parametrize('window', [{'desktop_shortcut_icon': True, 'desktop_shortcut_name': True}], indirect=True)
def test_tray_start_waits_for_first_display_then_follows_hidden_calendar(window, monkeypatch, christmas_day):
    from app import main_window
    sync = Mock()
    monkeypatch.setattr(main_window, 'sync_desktop_shortcuts', sync)
    window.hide()
    window._defer_finder_alias = True
    christmas_day(24)
    sync.assert_not_called()
    window.show()
    sync.assert_called_once_with(False, 'assets/logo/christmas.ico', sync_icon=True, sync_name=True)
    window.hide()
    christmas_day(28)
    sync.assert_called_with(False, application_icon_path(False), sync_icon=True, sync_name=True)


@pytest.mark.skipif(sys.platform != 'darwin', reason='需要 macOS Finder 和原生扩展属性')
def test_real_alias_round_trip_leaves_bundle_intact(tmp_path, qapp):
    from Foundation import NSURL, NSURLBookmarkCreationSuitableForBookmarkFile

    bundle = (tmp_path / 'March7th Assistant.app').resolve()
    bundle.mkdir()
    alias = tmp_path / '三月七小助手.alias'
    url = NSURL.fileURLWithPath_isDirectory_(str(bundle), True)
    bookmark, error = url.bookmarkDataWithOptions_includingResourceValuesForKeys_relativeToURL_error_(
        NSURLBookmarkCreationSuitableForBookmarkFile, None, None, None)
    assert bookmark and not error
    ok, error = NSURL.writeBookmarkData_toURL_options_error_(
        bookmark, NSURL.fileURLWithPath_isDirectory_(str(alias), False), 0, None)
    assert ok and not error and finder._matches_bundle(alias, bundle)
    before = finder._read_attr(bundle, b'com.apple.FinderInfo')
    for night in (True, False):
        path = ROOT / application_icon_path(night)
        image = window_icon._build_macos_dock_nsimage(str(path)).copy() if night else None
        update = desktop_shortcut.ShortcutUpdate(desktop_name(night), path)
        desktop_shortcut._schedule(finder.sync_finder_aliases, tmp_path, bundle, update, image)
        assert desktop_shortcut._wait_for_sync(15)
        current = tmp_path / '长夜月小助手.alias' if night else alias
        assert finder._matches_bundle(current, bundle)
        assert bool(finder._read_attr(current, finder._MARKER)) == night
        assert bool(int.from_bytes(finder._read_attr(current, b'com.apple.FinderInfo')[8:10], 'big') & 0x0400) == night
        assert finder._read_attr(bundle, b'com.apple.FinderInfo') == before
        assert not list(bundle.iterdir())
