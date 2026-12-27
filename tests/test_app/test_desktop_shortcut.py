"""使用临时目录里的真实 Windows Shell 链接，不启动链接目标。"""
from pathlib import Path
import shutil
import subprocess
import sys

import pytest

from app.common import desktop_shortcut as shortcuts
from app.common.theme_assets import application_icon_path, desktop_name
from tests.test_app.test_language_switch import window


pytestmark = pytest.mark.skipif(sys.platform != 'win32', reason='Windows 桌面快捷方式')
ROOT = Path(__file__).resolve().parents[2]
PYTHON = Path(sys.executable)
ARGS = subprocess.list2cmdline([str(ROOT / 'app.py')])


def _link():
    import pythoncom
    from win32com.shell import shell

    return pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)


def _create(path, *, target=PYTHON, arguments=ARGS, icon=None):
    import pythoncom

    link = _link()
    link.SetPath(str(target))
    link.SetWorkingDirectory(str(ROOT))
    link.SetArguments(arguments)
    link.SetDescription('桌面入口')
    if icon:
        link.SetIconLocation(str(icon), 0)
    link.QueryInterface(pythoncom.IID_IPersistFile).Save(str(path), True)


def _check(path, icon, target=PYTHON, arguments=ARGS):
    import pythoncom
    from win32com.shell import shell

    link = _link()
    link.QueryInterface(pythoncom.IID_IPersistFile).Load(str(path))
    assert Path(link.GetPath(shell.SLGP_RAWPATH)[0]) == target
    assert link.GetArguments() == arguments
    assert Path(link.GetWorkingDirectory()) == ROOT
    assert link.GetDescription() == '桌面入口'
    assert link.GetIconLocation() == (str(icon), 0)


def _flush():
    assert shortcuts._wait_for_sync(10)


@pytest.fixture
def desktop(tmp_path, monkeypatch):
    folder = tmp_path / 'Desktop'
    folder.mkdir()
    monkeypatch.setattr(shortcuts, '_desktop_directory', lambda: str(folder))
    yield folder
    _flush()


@pytest.fixture
def existing_link(desktop):
    march, night = desktop / '三月七小助手.lnk', desktop / '长夜月小助手.lnk'
    _create(march)
    return march, night


@pytest.mark.parametrize('window', [{
    'ui_theme': 'evernight', 'evernight_unlocked': True,
    'desktop_shortcut_icon': True, 'desktop_shortcut_name': True,
}], indirect=True)
def test_existing_link_follows_saved_theme_switches_and_hidden_christmas_rollover(
        existing_link, christmas_day, window):
    march, night = existing_link
    _flush()
    _check(night, ROOT / application_icon_path(True))
    window.hide()
    christmas_day(24)
    _flush()
    _check(night, ROOT / 'assets/logo/evernight/christmas.ico')
    assert not march.exists()
    assert window.set_ui_theme('dark')
    _flush()
    _check(march, ROOT / 'assets/logo/christmas.ico')
    assert window.set_ui_theme('evernight')
    christmas_day(28)
    _flush()
    _check(night, ROOT / application_icon_path(True))
    assert window.set_ui_theme('light')
    _flush()
    _check(march, ROOT / application_icon_path(False))
    assert list(march.parent.iterdir()) == [march]


def test_icon_alone_preserves_name_even_if_chinese_name_is_taken(desktop):
    source = desktop / 'March7th Assistant.lnk'
    taken = desktop / '长夜月小助手.lnk'
    _create(source)
    taken.write_bytes(b'keep')
    shortcuts.sync_desktop_shortcuts(True, application_icon_path(True), sync_icon=True)
    _flush()
    _check(source, ROOT / application_icon_path(True))
    assert taken.read_bytes() == b'keep'


def test_annual_shortcut_keeps_manual_year_and_recovers_from_variant_and_missing_art(
        desktop, holiday_day, tmp_path, monkeypatch, qapp):
    from datetime import date
    from app.common.window_icon import runtime_icon_path
    from module.config import cfg
    from utils.holiday import HOLIDAY_BY_ID, HolidayTheme

    # 仅在临时安装里注册两套年度样例，使用现有头像作为可解码的 ICO。
    for year in (2027, 2028):
        theme = HolidayTheme(
            f'spring_festival_{year}', f'{year} 春节', 10,
            lambda day, y=year: day == date(y, 2, 2),
            variant=lambda day: 'first' if day.day == 1 else None,
            logo_variants=('first',),
        )
        monkeypatch.setitem(HOLIDAY_BY_ID, theme.id, theme)
    logo = tmp_path / 'assets/logo/evernight'
    logo.mkdir(parents=True)
    for filename in ('icon.ico', 'spring_festival_2027.ico', 'spring_festival_2027_first.ico',
                     'spring_festival_2028.ico'):
        shutil.copyfile(ROOT / application_icon_path(True), logo / filename)
    monkeypatch.setattr(cfg, 'config', dict(cfg.config, ui_holiday_theme='auto'))
    monkeypatch.setattr(shortcuts.paths, 'resource_dir', lambda: tmp_path)
    monkeypatch.chdir(tmp_path)
    arguments = subprocess.list2cmdline([str(tmp_path / 'app.py')])
    link = desktop / '长夜月小助手.lnk'
    _create(link, arguments=arguments, icon=logo / 'icon.ico')

    def check(day, pref, expected):
        cfg.config['ui_holiday_theme'] = pref
        holiday_day(date(2028, 2, day))
        shortcuts.sync_desktop_shortcuts(True, runtime_icon_path(True), sync_icon=True)
        _flush()
        _check(link, logo / expected, arguments=arguments)

    check(1, 'spring_festival_2027', 'spring_festival_2027_first.ico')
    check(2, 'spring_festival_2027', 'spring_festival_2027.ico')
    check(2, 'auto', 'spring_festival_2028.ico')
    check(2, 'off', 'icon.ico')
    (logo / 'spring_festival_2027.ico').write_bytes(b'broken')
    check(2, 'spring_festival_2027', 'icon.ico')
    check(2, 'auto', 'spring_festival_2028.ico')
    check(3, 'auto', 'icon.ico')


def test_name_alone_preserves_link_bytes_without_loading_new_icon(desktop):
    source = desktop / 'March7th Assistant.lnk'
    _create(source, icon=ROOT / application_icon_path(False))
    before = source.read_bytes()
    shortcuts.sync_desktop_shortcuts(True, 'missing.ico', sync_name=True)
    _flush()
    assert not source.exists()
    assert (desktop / '长夜月小助手.lnk').read_bytes() == before


@pytest.mark.parametrize('old_name', [
    'March7th Launcher.exe - 快捷方式', 'Evernight Launcher - Shortcut',
    'March7th Assistant', 'Evernight Assistant', '三月七小助手 - 快捷方式',
])
def test_frozen_launcher_normalizes_old_names_even_when_icon_already_matches(desktop, monkeypatch, old_name):
    launcher = desktop.parent / 'March7th Launcher.exe'
    launcher.touch()
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'executable', str(launcher))
    regular, icon = (launcher.parent / application_icon_path(night) for night in (False, True))
    icon.parent.mkdir(parents=True)
    shutil.copyfile(ROOT / application_icon_path(True), icon)
    shutil.copyfile(ROOT / application_icon_path(False), regular)
    source = desktop / (old_name + '.lnk')
    target = desktop / '长夜月小助手.lnk'
    _create(source, target=launcher, arguments='', icon=icon)
    update = shortcuts.ShortcutUpdate(desktop_name(True), icon)
    shortcuts._sync_windows_shortcuts(desktop, update)
    assert not source.exists()
    _check(target, icon, launcher, '')
    before = target.stat().st_mtime_ns
    shortcuts._sync_windows_shortcuts(desktop, update)
    assert target.stat().st_mtime_ns == before
    shortcuts._sync_windows_shortcuts(desktop, shortcuts.ShortcutUpdate(desktop_name(False), regular))
    _check(desktop / '三月七小助手.lnk', regular, launcher, '')
    assert len(list(desktop.iterdir())) == 1


def test_environment_paths_match_this_install_and_keep_raw_target(desktop, monkeypatch):
    launcher = desktop.parent / 'March7th Launcher.exe'
    launcher.touch()
    monkeypatch.setenv('M7A_LINK_ROOT', str(launcher.parent))
    raw_root = Path('%m7a_link_root%')
    raw_target = raw_root / launcher.name
    raw_icon = raw_root / application_icon_path(False)
    source = desktop / '三月七小助手.lnk'
    _create(source, target=raw_target, arguments='', icon=raw_icon)
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'executable', str(launcher))
    regular = shortcuts.ShortcutUpdate(desktop_name(False), launcher.parent / application_icon_path(False))
    shortcuts._sync_windows_shortcuts(desktop, regular)
    _check(source, raw_icon, raw_target, '')
    icon = launcher.parent / application_icon_path(True)
    shortcuts._sync_windows_shortcuts(desktop, shortcuts.ShortcutUpdate(desktop_name(True), icon))
    _check(desktop / '长夜月小助手.lnk', icon, raw_target, '')


@pytest.mark.parametrize('target, icon', [
    (r'%M7A_LINK_ROOT%\other\March7th Launcher.exe', None),
    (r'%M7A_LINK_ROOT%\March7th Launcher.exe', r'%M7A_LINK_ROOT%\custom.ico'),
    (r'$M7A_LINK_ROOT\March7th Launcher.exe', None),
])
def test_environment_paths_preserve_other_install_custom_icon_and_literal_dollar(desktop, monkeypatch, target, icon):
    monkeypatch.setenv('M7A_LINK_ROOT', str(desktop.parent))
    source = desktop / '三月七小助手.lnk'
    _create(source, target=target, arguments='', icon=icon)
    monkeypatch.setattr(sys, 'frozen', True, raising=False)
    monkeypatch.setattr(sys, 'executable', str(desktop.parent / 'March7th Launcher.exe'))
    before = source.read_bytes()
    update = shortcuts.ShortcutUpdate(desktop_name(True), desktop.parent / application_icon_path(True))
    shortcuts._sync_windows_shortcuts(desktop, update)
    assert source.read_bytes() == before


def test_no_new_shortcut_or_changes_to_other_commands_custom_names_and_icons(desktop):
    update = shortcuts.ShortcutUpdate(desktop_name(True), ROOT / application_icon_path(True))
    shortcuts._sync_windows_shortcuts(desktop, update)
    assert not list(desktop.iterdir())
    for name in ('我的小助手', '12345', '私の助手', '☆_7!@', 'March7th Assistant 2'):
        _create(desktop / (name + '.lnk'))
    _create(desktop / '三月七小助手.lnk', icon=ROOT / 'assets/logo/Terminal.ico')
    _create(desktop / 'March7th Assistant.lnk', arguments=ARGS + ' main -e')
    _create(desktop / 'March7th Launcher.lnk', arguments=str(desktop.parent / 'app.py'))
    _create(desktop / 'March7th Launcher.exe.lnk', target=desktop.parent / 'other.exe')

    def snapshot():
        return {p.name: (p.read_bytes(), p.stat().st_mtime_ns) for p in desktop.iterdir()}

    before = snapshot()
    shortcuts._sync_windows_shortcuts(desktop, update)
    assert snapshot() == before


def test_chinese_destination_collision_does_not_overwrite_either_file(desktop):
    source = desktop / 'March7th Launcher - Shortcut.lnk'
    target = desktop / '长夜月小助手.lnk'
    _create(source)
    before = source.read_bytes()
    target.write_bytes(b'other')
    update = shortcuts.ShortcutUpdate(desktop_name(True), ROOT / application_icon_path(True))
    shortcuts._sync_windows_shortcuts(desktop, update)
    assert source.read_bytes() == before
    assert target.read_bytes() == b'other'


def test_chinese_shortcut_keeps_priority_over_english_duplicate(desktop):
    english = desktop / 'March7th Assistant.lnk'
    _create(english)
    _create(desktop / '三月七小助手.lnk')
    before = english.read_bytes()
    for night, name in [(True, '长夜月小助手'), (False, '三月七小助手')]:
        icon = ROOT / application_icon_path(night)
        shortcuts._sync_windows_shortcuts(desktop, shortcuts.ShortcutUpdate(name, icon))
        _check(desktop / (name + '.lnk'), icon)
        assert english.read_bytes() == before
        assert len(list(desktop.iterdir())) == 2


def test_twin_does_not_sync_and_last_queued_theme_wins(desktop, monkeypatch):
    _create(desktop / 'March7th Assistant.lnk')
    monkeypatch.setattr(shortcuts, 'in_desktop_twin', lambda: True)
    shortcuts.sync_desktop_shortcuts(True, application_icon_path(True), sync_icon=True, sync_name=True)
    _flush()
    assert (desktop / 'March7th Assistant.lnk').is_file()
    monkeypatch.setattr(shortcuts, 'in_desktop_twin', lambda: False)
    for night in (True, False, True):
        shortcuts.sync_desktop_shortcuts(night, application_icon_path(night), sync_icon=True, sync_name=True)
    _flush()
    _check(desktop / '长夜月小助手.lnk', ROOT / application_icon_path(True))


def test_invalid_link_cannot_block_other_shortcuts(desktop):
    broken = desktop / '三月七小助手.lnk'
    broken.write_bytes(b'broken')
    _create(desktop / 'March7th Assistant.lnk')
    icon = ROOT / application_icon_path(True)
    shortcuts._sync_windows_shortcuts(desktop, shortcuts.ShortcutUpdate(desktop_name(True), icon))
    assert broken.read_bytes() == b'broken'
    _check(desktop / '长夜月小助手.lnk', icon)
