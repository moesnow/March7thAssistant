"""Verify theme preferences, overview artwork and application icons."""
from copy import deepcopy
from pathlib import Path
from unittest.mock import Mock

import sys

import pytest
from PySide6.QtCore import QPoint, QRect, Qt
from PySide6.QtGui import QIcon, QPalette, QPixmap
from qfluentwidgets import FluentIcon, Theme, isDarkTheme, setTheme, themeColor

from app.common.mascot import Mascot
from module.config import cfg
from tests.test_app.test_language_switch import window, switch_language


@pytest.fixture
def startup_theme(request, monkeypatch):
    from app.tools import check_theme_change
    preference, system_dark, expected_dark = request.param
    config = deepcopy(cfg.config)
    if preference is None:
        config.pop('ui_theme', None)
    else:
        config['ui_theme'] = preference
    monkeypatch.setattr(cfg, 'config', config)
    monkeypatch.setattr(check_theme_change.darkdetect, 'isDark', lambda: system_dark)
    return preference or 'auto', expected_dark


@pytest.mark.parametrize('startup_theme', [
    (None, True, True), ('auto', False, False),
    ('light', True, False), ('dark', False, True),
], indirect=True)
def test_startup_restores_saved_theme_or_defaults_to_system(startup_theme, window):
    preference, expected_dark = startup_theme
    assert isDarkTheme() is expected_dark
    assert window.settingInterface.themeCard.comboBox.currentData() == preference
    assert window.titleBar.iconLabel.pixmap().toImage() == QIcon(
        './assets/logo/March7th.ico').pixmap(window.titleBar.iconLabel.size()).toImage()


@pytest.fixture
def shortcut_sync(monkeypatch):
    sync = Mock()
    monkeypatch.setattr('app.main_window.sync_desktop_shortcuts', sync)
    return sync


@pytest.mark.parametrize('window', [{'ui_theme': 'evernight', 'evernight_unlocked': True}], indirect=True)
def test_shortcut_options_apply_only_after_save_and_follow_effective_holiday(
        shortcut_sync, window, christmas_day, monkeypatch):
    from app.common.theme_assets import application_icon_path
    from app.content.settings_state import restore_default
    from module.settings_registry import find_setting

    cfg.save_config()
    monkeypatch.setattr(cfg, 'set_value', type(cfg).set_value.__get__(cfg))
    settings = window.settingInterface
    settings.showCategory('appearance')
    host = settings.pages['appearance'].host
    icon = host.desktopShortcutIconCard.switchButton
    name = host.desktopShortcutNameCard.switchButton
    holiday = host.holidayThemeCard.comboBox
    assert not icon.isChecked() and not name.isChecked()
    assert icon.label.text() == name.label.text() == '关'
    christmas_day(24)
    christmas_day(28)
    shortcut_sync.assert_not_called()

    with monkeypatch.context() as blocked:
        blocked.setattr(cfg, 'save_config', Mock(side_effect=OSError('disk full')))
        icon.setChecked(True)
    assert not icon.isChecked() and not cfg.get_value('desktop_shortcut_icon')
    shortcut_sync.assert_not_called()

    icon.setChecked(True)
    assert icon.label.text() == '开' and name.label.text() == '关'
    shortcut_sync.assert_called_once_with(True, application_icon_path(True), sync_icon=True, sync_name=False)
    holiday.setCurrentIndex(holiday.findData('christmas'))
    assert Path(shortcut_sync.call_args.args[1]) == Path('assets/logo/evernight/christmas.ico')
    christmas_day(24)
    holiday.setCurrentIndex(holiday.findData('off'))
    shortcut_sync.assert_called_with(True, application_icon_path(True), sync_icon=True, sync_name=False)
    name.setChecked(True)
    shortcut_sync.assert_called_with(True, application_icon_path(True), sync_icon=True, sync_name=True)
    icon.setChecked(False)
    shortcut_sync.assert_called_with(True, application_icon_path(True), sync_icon=False, sync_name=True)
    shortcut_sync.reset_mock()
    holiday.setCurrentIndex(holiday.findData('auto'))
    shortcut_sync.assert_not_called()
    assert window.set_ui_theme('light')
    shortcut_sync.assert_called_once_with(False, window._window_icon_path, sync_icon=False, sync_name=True)
    assert restore_default(find_setting('desktop_shortcut_name'), host)
    assert not name.isChecked()
    shortcut_sync.assert_called_with(False, window._window_icon_path, sync_icon=False, sync_name=False)
    shortcut_sync.reset_mock()
    christmas_day(28)
    assert window.set_ui_theme('evernight')
    shortcut_sync.assert_not_called()


@pytest.fixture
def christmas_with_regular_system_icon(christmas_day, monkeypatch):
    from app.common.theme_assets import application_icon_path

    christmas_day(24)
    monkeypatch.setattr("app.main_window.runtime_icon_path", application_icon_path)


@pytest.mark.parametrize('window', [
    {'ui_theme': 'light'}, {'ui_theme': 'evernight', 'evernight_unlocked': True},
], indirect=True)
def test_christmas_splash_keeps_the_system_icon_untouched(christmas_with_regular_system_icon, window):
    from app.common.theme_assets import application_icon_path

    regular = Path(application_icon_path(window._evernight_active))
    original = QIcon(str(regular)).pixmap(256, 256)
    assert window.windowIcon().pixmap(256, 256).toImage() == original.toImage()
    splash = window.splashScreen.icon().pixmap(256, 256).toImage()
    assert splash != original.toImage()
    assert splash == QIcon(str(regular.with_name('christmas.ico'))).pixmap(256, 256).toImage()


def test_standalone_theme_card_saves_and_applies_regular_themes(qtbot, monkeypatch):
    from app.card.comboboxsettingcard2 import ComboBoxSettingCardTheme

    config = dict(cfg.config, ui_theme='light')
    monkeypatch.setattr(cfg, 'config', config)
    monkeypatch.setattr(cfg, 'set_value', config.__setitem__)
    card = ComboBoxSettingCardTheme(None)
    qtbot.addWidget(card)
    combo = card.comboBox
    assert [combo.itemData(i) for i in range(combo.count())] == ['auto', 'light', 'dark']
    previous = Theme.DARK if isDarkTheme() else Theme.LIGHT
    try:
        for mode in ('dark', 'light'):
            combo.setCurrentIndex(combo.findData(mode))
            assert config['ui_theme'] == mode
            assert isDarkTheme() is (mode == 'dark')
    finally:
        setTheme(previous)


@pytest.mark.macos
@pytest.mark.parametrize('window', [
    {'test_tray': True, 'ui_theme': 'light'},
    {'test_tray': True, 'ui_theme': 'evernight', 'evernight_unlocked': True},
], indirect=True)
def test_christmas_icons_roll_over_while_hidden(window, christmas_day):
    from PySide6.QtWidgets import QApplication
    from app.common.theme_assets import application_icon_path

    window.hide()
    native = int(window.winId())
    original = Path(application_icon_path(window._evernight_active))
    tray, label = window.tray_icon, window.titleBar.iconLabel
    tooltip, menu = tray.toolTip(), tray.contextMenu()
    path = original.with_name('christmas.ico')
    assert QIcon(str(path)).availableSizes() == QIcon(str(original)).availableSizes()
    icons = {}
    for day in (23, 24, 25, 26, 27, 28):
        christmas_day(day)
        holiday = 24 <= day <= 27
        expected_path = path if holiday else original
        expected = QIcon(str(expected_path)).pixmap(32, 32).toImage()
        for icon in window.windowIcon(), QApplication.windowIcon(), tray.icon():
            assert icon.pixmap(32, 32).toImage() == expected
        logo = QIcon(str(path if holiday else original)).pixmap(label.size())
        assert label.pixmap().toImage() == logo.toImage()
        assert not window.isVisible() and int(window.winId()) == native
        assert tray.toolTip() == tooltip and tray.contextMenu() is menu
        if sys.platform == 'win32':
            from win32com.propsys import propsys, pscon
            store = propsys.SHGetPropertyStoreForWindow(native)
            resource = store.GetValue(pscon.PKEY_AppUserModel_RelaunchIconResource).GetValue()
            assert resource == str(expected_path.resolve()) + ',0'
            identity = store.GetValue(pscon.PKEY_AppUserModel_ID).GetValue()
            assert icons.setdefault(holiday, identity) == identity
    if sys.platform == 'win32':
        assert icons[True] != icons[False]


@pytest.mark.parametrize('evernight', [False, True])
def test_holiday_icon_falls_back_for_missing_and_broken_ico(qtbot, evernight, tmp_path, monkeypatch):
    from app.common import window_icon
    from utils.holiday import HolidayKey

    original = window_icon.application_icon_path(evernight)
    base = Path(original).with_name('christmas.ico')
    variant = base.with_name('christmas_example.ico')
    image = base.read_bytes()
    monkeypatch.setattr(window_icon, 'current_holiday_key', lambda: HolidayKey('christmas', 'example'))
    monkeypatch.chdir(tmp_path)
    base.parent.mkdir(parents=True)

    def check(expected):
        assert window_icon.in_app_icon_path(evernight) == expected
        assert window_icon.runtime_icon_path(evernight) == expected

    check(original)
    variant.write_bytes(b'broken')
    base.write_bytes(b'broken')
    check(original)
    base.write_bytes(image)
    check(base.as_posix())
    variant.write_bytes(image)
    check(variant.as_posix())


def test_theme_preferences_follow_system_only_in_auto_without_icon_refresh(window, qtbot, monkeypatch):
    from app.tools import check_theme_change
    monkeypatch.setattr(cfg, 'set_value', Mock(side_effect=lambda key, value: cfg.config.__setitem__(key, value)))
    monkeypatch.setattr(check_theme_change.darkdetect, 'isDark', lambda: True)
    refresh_icon = Mock()
    monkeypatch.setattr(window, 'setWindowIcon', refresh_icon)
    # The shared window fixture disables the real tray during UI tests.
    window.tray_icon = Mock()
    window.tray_icon.isVisible.return_value = False
    window.tray_icon.setIcon = refresh_icon
    monkeypatch.setattr(window.titleBar, 'setIcon', refresh_icon)
    combo = window.settingInterface.themeCard.comboBox
    assert [combo.itemData(i) for i in range(combo.count())] == ['auto', 'light', 'dark']
    combo.setCurrentIndex(combo.findData('auto'))
    for mode, expected_dark in [('light', False), ('dark', True), ('auto', True)]:
        combo.setCurrentIndex(combo.findData(mode))
        assert cfg.config['ui_theme'] == mode
        cfg.set_value.assert_called_with('ui_theme', mode)
        assert isDarkTheme() is expected_dark
        check_theme_change.applyTheme(window, Theme.LIGHT if expected_dark else Theme.DARK)
        assert isDarkTheme() is (not expected_dark if mode == 'auto' else expected_dark)
    refresh_icon.assert_not_called()
    assert window.windowIcon().pixmap(32, 32).toImage() == QIcon('./assets/logo/March7th.ico').pixmap(32, 32).toImage()


@pytest.mark.parametrize('window', [{'evernight_unlocked': True, 'ui_theme': 'evernight'}], indirect=True)
def test_settings_task_link_color_is_independent_of_theme_switch_order(window, qtbot, monkeypatch):
    from app.common.design_tokens import DARK, LIGHT

    monkeypatch.setattr(cfg, 'set_value', cfg.config.__setitem__)
    settings = window.settingInterface
    window.stackedWidget.setAnimationEnabled(False)
    window.switchTo(settings)
    settings.showCategory('appearance')
    link = settings.hint.actionButton
    qtbot.waitUntil(link.isVisible)
    combo = settings.themeCard.comboBox
    for theme in ('evernight', 'dark', 'light', 'evernight', 'light', 'dark'):
        combo.setCurrentIndex(combo.findData(theme))
        link.ensurePolished()
        expected = DARK.evernight_accent if theme == 'evernight' else (DARK.accent_ink if theme == 'dark' else LIGHT.accent_ink)
        assert link.palette().color(QPalette.ColorRole.ButtonText).name() == expected, theme


def test_fixed_themes_stop_qt_following_the_system_color_scheme(window, monkeypatch):
    """Qt resets Mica and the palette on system theme changes unless a color scheme is pinned."""
    from app.tools import check_theme_change

    # 记录请求而非读取 colorScheme()：offscreen 等平台插件会忽略配色请求。
    requested = []
    hints = Mock(setColorScheme=requested.append)
    monkeypatch.setattr(check_theme_change, 'QApplication', Mock(instance=lambda: Mock(styleHints=lambda: hints)))
    monkeypatch.setattr(window._evernight, 'selected', False)
    for preference, expected in [('light', Qt.ColorScheme.Light), ('dark', Qt.ColorScheme.Dark),
                                 ('auto', Qt.ColorScheme.Unknown)]:
        cfg.config['ui_theme'] = preference
        check_theme_change.applyTheme(window)
        assert requested[-1] == expected, preference
    cfg.config['ui_theme'] = 'evernight'
    window._evernight.selected = True
    check_theme_change.applyTheme(window)
    assert requested[-1] == Qt.ColorScheme.Dark
    # 系统主题事件不改动固定主题请求的配色。
    check_theme_change.applyTheme(window, Theme.LIGHT)
    assert requested == [Qt.ColorScheme.Light, Qt.ColorScheme.Dark, Qt.ColorScheme.Unknown, Qt.ColorScheme.Dark]


@pytest.mark.parametrize('window', [{'ui_theme': 'dark'}, {'ui_theme': 'evernight', 'evernight_unlocked': True}],
                         indirect=True)
def test_visible_window_switches_directly_between_theme_palettes(window, qtbot, monkeypatch):
    from app.common import accent
    from app.tools import check_theme_change

    monkeypatch.setattr(cfg, 'set_value', cfg.config.__setitem__)
    settings = window.settingInterface
    window.stackedWidget.setAnimationEnabled(False)
    window.switchTo(settings)
    settings.showCategory('appearance')
    qtbot.waitUntil(settings.titleLabel.isVisible)
    # Also exercise the Windows backdrop path on Qt platforms without a native Mica surface.
    monkeypatch.setattr(window, 'isMicaEffectEnabled', lambda: True)
    label = settings.titleLabel
    backgrounds = Mock(wraps=window.setBackgroundColor)
    monkeypatch.setattr(window, 'setBackgroundColor', backgrounds)

    at_mica = []
    monkeypatch.setattr(window.windowEffect, 'setMicaEffect',
                        lambda *_: at_mica.append(window.updatesEnabled()))
    at_scheme = []
    hints = check_theme_change.QApplication.instance().styleHints()

    def pin_scheme(scheme):
        foreground = label.palette().color(QPalette.ColorRole.WindowText)
        at_scheme.append((scheme, foreground.lightness(), window.titleBar.titleLabel.text()))
        hints.setColorScheme(scheme)

    monkeypatch.setattr(check_theme_change, 'QApplication',
                        Mock(instance=lambda: Mock(styleHints=lambda: Mock(setColorScheme=pin_scheme))))

    extra_style_pass = Mock(wraps=accent.getStyleSheet)
    monkeypatch.setattr(accent, 'getStyleSheet', extra_style_pass)
    combo = settings.themeCard.comboBox
    initial = combo.currentData()
    combo.setCurrentIndex(combo.findData('light'))
    assert at_scheme[-1][0] == Qt.ColorScheme.Light and at_scheme[-1][1] < 128
    assert at_scheme[-1][2] == f'March7th Assistant {cfg.version}'
    combo.setCurrentIndex(combo.findData(initial))
    assert at_scheme[-1][0] == Qt.ColorScheme.Dark and at_scheme[-1][1] > 128
    name = 'Evernight Assistant' if initial == 'evernight' else 'March7th Assistant'
    assert at_scheme[-1][2] == f'{name} {cfg.version}'
    assert at_mica and not any(at_mica)
    assert backgrounds.call_args_list and all(c.args[0].alpha() == 0 for c in backgrounds.call_args_list)
    assert window.updatesEnabled() and isDarkTheme()
    extra_style_pass.assert_not_called()


def test_taskbar_update_follows_the_visible_frame_when_retargeted_or_interrupted(qtbot):
    from contextlib import ExitStack
    from PySide6.QtWidgets import QWidget
    from app.components.window_frame import _FrameTransition, publish_brand_with_theme

    window = QWidget()
    qtbot.addWidget(window)
    window.show()
    update = Mock()
    first = _FrameTransition(window, ExitStack(), lambda _: None, 250, 180, palette_changed=True)
    publish_brand_with_theme(window, lambda: update('first'))
    first.present()
    first.setCurrentTime(300)
    update.assert_not_called()

    second = _FrameTransition(window, ExitStack(), lambda _: None, 0, 180, palette_changed=True)
    publish_brand_with_theme(window, lambda: update('second'))
    second.present()
    second.setCurrentTime(89)
    update.assert_not_called()
    second.setCurrentTime(91)
    update.assert_called_once_with('second')
    second.close()
    update.assert_called_once()

    last = _FrameTransition(window, ExitStack(), lambda _: None, 250, 0, palette_changed=True)
    publish_brand_with_theme(window, lambda: update('last'))
    last.present()
    window.hide()
    update.assert_called_with('last')
    assert window._theme_transition is None


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows 主窗口消息')
def test_hidden_christmas_art_rechecks_on_clock_change_resume_and_show(window, qtbot, monkeypatch):
    from ctypes import addressof
    from ctypes.wintypes import MSG
    from datetime import datetime
    from PySide6.QtWidgets import QApplication
    from shiboken6 import VoidPtr
    import win32con
    from app.common import holiday

    window.hide()
    pom = window._evey_settings_decoration
    assert pom.isHidden()
    for message, state, day in ((win32con.WM_TIMECHANGE, 0, 24),
                                (win32con.WM_POWERBROADCAST, win32con.PBT_APMRESUMEAUTOMATIC, 28)):
        monkeypatch.setattr(holiday, '_local_now', lambda day=day: datetime(2026, 12, day))
        msg = MSG(hWnd=int(window.winId()), message=message, wParam=state)
        window.nativeEvent(b'windows_generic_MSG', VoidPtr(addressof(msg)))
        qtbot.waitUntil(lambda: pom.isHidden() == (day == 28))
        assert window.isHidden()
    monkeypatch.setattr(holiday, '_local_now', lambda: datetime(2026, 12, 25))
    window.show()
    QApplication.processEvents()
    assert pom.isVisible()
    logo = window.titleBar.iconLabel
    assert logo.pixmap().toImage() == QIcon('assets/logo/christmas.ico').pixmap(logo.size()).toImage()


@pytest.mark.skipif(sys.platform != 'win32', reason='Windows 主窗口消息')
def test_window_keeps_active_frame_without_blocking_focus_change(window, monkeypatch):
    from ctypes import addressof
    from ctypes.wintypes import MSG
    import win32con

    def send(message, state):
        msg = MSG(hWnd=int(window.winId()), message=message, wParam=state)
        return window.nativeEvent(b'windows_generic_MSG', addressof(msg))

    # 仅跳过失焦外观的重绘，返回 TRUE 允许 Windows 把焦点交给别的窗口。
    assert send(win32con.WM_NCACTIVATE, 0) == (True, 1)
    assert send(win32con.WM_NCACTIVATE, 1) == (False, 0)
    assert send(win32con.WM_ACTIVATE, win32con.WA_INACTIVE) == (False, 0)
    assert send(win32con.WM_KILLFOCUS, 0) == (False, 0)
    monkeypatch.setattr(window, 'isMinimized', lambda: True)
    assert send(win32con.WM_NCACTIVATE, 0) == (False, 0)


@pytest.mark.parametrize('window', [{'ui_theme': 'evernight', 'evernight_unlocked': True}], indirect=True)
def test_windows_theme_menu_fades_content_and_native_shadow_together(window, qtbot, monkeypatch, request):
    if sys.platform != 'win32' or not request.config.getoption('--show-ui') or not window.isMicaEffectEnabled():
        pytest.skip('需要可见的 Windows Mica 窗口')
    from ctypes import windll
    from time import monotonic
    import win32gui
    from win32com.propsys import propsys, pscon
    from PySide6.QtWidgets import QWidget
    from app.common.theme_assets import application_icon_path, application_name
    from app.tools import check_theme_change

    monkeypatch.setattr(cfg, 'set_value', cfg.config.__setitem__)
    monkeypatch.setattr(check_theme_change, 'animations_enabled', lambda: True)
    backdrop = QWidget(None, Qt.WindowType.FramelessWindowHint)
    qtbot.addWidget(backdrop)
    backdrop.setStyleSheet('background-color: #e0e0e0')
    backdrop.setGeometry(window.screen().availableGeometry())
    backdrop.show()
    window.stackedWidget.setAnimationEnabled(False)
    settings = window.settingInterface
    window.switchTo(settings)
    settings.showCategory('appearance')
    window.raise_()
    window.activateWindow()
    qtbot.wait(1200)
    if win32gui.GetForegroundWindow() != int(window.winId()):
        pytest.skip('测试窗口需要在前台')

    def pixels():
        screen = window.screen()
        # 这两块区域分别包含原生 Mica 底色和带文字的页面，不与下拉菜单相交。
        title = settings.titleLabel.mapTo(window, QPoint())
        areas = (QRect(40, 4, 40, 8), QRect(title, settings.titleLabel.size()))
        origin = window.mapToGlobal(QPoint()) - screen.geometry().topLeft()
        return [screen.grabWindow(0, *area.translated(origin).getRect()).toImage() for area in areas]

    def frame_colors():
        # 一次截取一条竖线，从同一帧读取标题栏 Mica 和底边外的原生阴影。
        screen = window.screen()
        start = window.mapToGlobal(QPoint(42, 6)) - screen.geometry().topLeft()
        image = screen.grabWindow(0, start.x(), start.y(), 1, window.height()).toImage()
        return [image.pixelColor(0, y).getRgb()[:3] for y in (0, image.height() - 1)]

    hwnd = int(window.winId())
    store = propsys.SHGetPropertyStoreForWindow(hwnd)

    def shell_brand():
        return (win32gui.GetWindowText(hwnd),
                store.GetValue(pscon.PKEY_AppUserModel_RelaunchIconResource).GetValue(),
                store.GetValue(pscon.PKEY_AppUserModel_RelaunchDisplayNameResource).GetValue())

    def expected_brand(theme):
        night = theme == 'evernight'
        name = application_name(night)
        return name, str(Path(application_icon_path(night)).resolve()) + ',0', name

    set_theme = check_theme_change.setTheme
    during = []

    def switch(*args, **kwargs):
        set_theme(*args, **kwargs)
        windll.dwmapi.DwmFlush()
        during.append((pixels(), frame_colors(), shell_brand()))

    monkeypatch.setattr(check_theme_change, 'setTheme', switch)
    combo = settings.themeCard.comboBox
    for target in ('light', 'dark', 'light', 'evernight'):
        previous = expected_brand(combo.currentData())
        qtbot.mouseClick(combo, Qt.MouseButton.LeftButton)
        view = combo.dropMenu.view
        item = view.item(combo.findData(target))
        qtbot.wait(250)
        before, initial = pixels(), frame_colors()
        qtbot.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=view.visualItemRect(item).center())
        assert combo.currentData() == target
        assert during.pop() == (before, initial, previous)
        samples = []
        brands = []
        end = monotonic() + 0.8
        while monotonic() < end:
            samples.append(frame_colors())
            brands.append(shell_brand())
            qtbot.wait(8)
        final = samples[-1]
        assert abs(final[0][0] - initial[0][0]) > 80, (target, initial, final, shell_brand(),
                                                        win32gui.GetForegroundWindow() == hwnd)
        assert abs(final[1][0] - initial[1][0]) > 15
        progress = []
        for surface, shadow in samples:
            amount = (shadow[0] - initial[1][0]) / (final[1][0] - initial[1][0])
            progress.append(amount)
            # 阴影和内容使用同一个混合比例；检查三个通道，防止过渡时闪出第三种底色。
            for old, new, actual in zip(initial[0], final[0], surface):
                assert abs(actual - (old + amount * (new - old))) <= 8, (target, surface, shadow, amount)
        assert any(0.1 < value < 0.9 for value in progress), (target, progress)
        assert all(left <= right + 0.04 for left, right in zip(progress, progress[1:])), (target, progress)
        target_brand = expected_brand(target)
        assert brands[0] == previous and brands[-1] == target_brand
        for amount, brand in zip(progress, brands):
            if amount < 0.2:
                assert brand == previous, (target, amount)
            elif amount > 0.8:
                assert brand == target_brand, (target, amount)
        assert window.titleBar.titleLabel.text() == f'{target_brand[0]} {cfg.version}'

    # 共用深色调色板的两个主题仍在选择时立即更换图标。
    for target in ('dark', 'evernight'):
        combo.setCurrentIndex(combo.findData(target))
        assert shell_brand() == expected_brand(target)

    # 快速切回时，不应向任务栏短暂发布已撤回的浅色图标。
    titles = []
    window.windowTitleChanged.connect(titles.append)
    for target in ('light', 'evernight'):
        combo.setCurrentIndex(combo.findData(target))
    qtbot.waitUntil(lambda: window._theme_transition is None)
    assert titles == [] and shell_brand() == expected_brand('evernight')

    # 关闭动画时，在旧画面撤下的瞬间更新任务栏。
    monkeypatch.setattr(check_theme_change, 'animations_enabled', lambda: False)
    combo.setCurrentIndex(combo.findData('light'))
    assert shell_brand() == expected_brand('evernight')
    qtbot.waitUntil(lambda: window._theme_transition is None)
    assert shell_brand() == expected_brand('light')


def test_external_config_reload_applies_theme_and_updates_setting(window, monkeypatch):
    from module import notification
    from app.tools import check_theme_change
    monkeypatch.setattr(notification, 'init_notifiers', lambda: None)
    monkeypatch.setattr(cfg, '_load_config', lambda *a, **kw: cfg.config.__setitem__('ui_theme', 'dark'))
    monkeypatch.setattr(check_theme_change.darkdetect, 'isDark', lambda: False)
    setTheme(Theme.LIGHT)
    window.hide()
    window._on_config_file_changed()
    assert isDarkTheme()
    assert window.settingInterface.themeCard.comboBox.currentData() == 'dark'


@pytest.mark.full_window
def test_overview_refresh_allows_window_to_apply_external_settings(qtbot, tmp_path, request, monkeypatch):
    from module import notification

    # Arm the real window's file watcher before replacing a complete settings file.
    path = tmp_path / "config.yaml"
    config = dict(cfg.config, ui_theme="light", evernight_unlocked=False, overview_show_mascot=True)
    with path.open("w", encoding="utf-8") as stream:
        cfg.yaml.dump(config, stream)
    monkeypatch.setattr(cfg, "config", config.copy())
    monkeypatch.setattr(notification, "init_notifiers", lambda: None)
    window = request.getfixturevalue("window")
    window.hide()
    original = window.settingInterface
    replacement = dict(cfg.config, ui_theme="dark", overview_show_mascot=False)
    external = tmp_path / "external.yaml"
    with external.open("w", encoding="utf-8") as stream:
        cfg.yaml.dump(replacement, stream)

    def replace_config():
        try:
            external.replace(path)
        except PermissionError as error:
            raise AssertionError(f"临时配置文件仍被占用：{error}") from error

    # Windows 的短暂读取句柄可能阻止原子替换，等待占用释放后再触发刷新。
    qtbot.waitUntil(replace_config, timeout=2000)
    window.homeInterface.model.refresh()  # The overview's debounce fires before the main window's.
    qtbot.waitUntil(lambda: window.settingInterface is not original, timeout=7000)
    assert window.settingInterface.themeCard.comboBox.currentData() == "dark" and isDarkTheme()
    qtbot.waitUntil(lambda: window.homeInterface.greeting.mascot.isHidden(), timeout=2500)


@pytest.mark.parametrize('window,theme,image', [
    ({}, Theme.LIGHT, 'sponsor.jpg'), ({}, Theme.DARK, 'sponsor_dark.jpg'),
    ({'evernight_unlocked': True, 'ui_theme': 'evernight'}, Theme.DARK, 'sponsor_evernight.webp'),
], indirect=['window'])
def test_sponsor_code_follows_theme(window, monkeypatch, theme, image):
    from app import main_window as module
    dialogs = []
    monkeypatch.setattr(module.MessageBoxSupport, 'exec', lambda box: dialogs.append(box))
    setTheme(theme)
    window.navigationInterface.widget('avatar').clicked.emit(True)
    box, = dialogs
    artwork = box._supportPixmap.toImage()
    assert not artwork.isNull()
    assert artwork == QPixmap(str(Path('assets/app/images') / image)).toImage()
    if image == 'sponsor_evernight.webp':
        run = window.workflowInterface.runButton
        run.setEnabled(True)
        red = themeColor().name()
        assert red == '#e0656d'
        assert run.grab().toImage().pixelColor(9, 7).name() == red
        assert box.yesButton.grab().toImage().pixelColor(9, 7).name() == red
        assert artwork.pixelColor(330, 235).name() == red  # 点赞圆底的左侧，避开白色手势。


@pytest.mark.parametrize('window', [{'evernight_unlocked': True, 'ui_theme': 'evernight'}], indirect=True)
def test_evernight_information_notices_match_help_card(window):
    from PySide6.QtGui import QImage
    from PySide6.QtWidgets import QWidget
    from app.common.design_tokens import EVERNIGHT_LAVENDER, EVERNIGHT_RED
    from app.card.adb_setting_cards import _StatusRow
    from app.content.special_model import Check as Requirement
    from app.components.notice_bar import NoticeBar
    from app.help.blocks import CalloutView
    from app.help.side import SupportCard
    from app.overview.cards import CheckItem
    from app.pages.common import NoticeStrip
    from app.pages.special import RequirementStrip
    from app.tools import adb_service
    from module.docs.model import Callout
    from module.overview.types import Check

    def background_samples(widget):
        widget.setFixedSize(320, 140)
        image = QImage(widget.size(), QImage.Format.Format_RGB32)
        image.fill('#202020')
        widget.render(image, renderFlags=QWidget.RenderFlag(0))
        return [image.pixelColor(x, 8) for x in (15, 160, 305)]

    reference = background_samples(SupportCard(window))
    assert reference[0].red() > reference[0].blue() and reference[-1].blue() > reference[-1].red()
    strip = NoticeStrip(window)
    requirements = RequirementStrip(window)
    requirements.setChecks([Requirement('note', '游戏语言用简体中文')])
    check = CheckItem(Check('push', 'info', '', '', 'setting:notification_enable'), evernight=True, parent=window)
    callout = CalloutView(Callout('info', (), ()), None, window)
    status = _StatusRow(window)
    bars = [NoticeBar(parent=window, accent=accent) for accent in (False, True)]
    for widget in (strip, requirements, check, callout, status, *bars):
        for actual, expected in zip(background_samples(widget), reference):
            assert max(abs(a - b) for a, b in zip(actual.getRgb(), expected.getRgb())) <= 1
        icon = widget.icon if widget in (callout, status) else widget.iconWidget
        image = icon.grab().toImage()
        scale = image.devicePixelRatio()
        assert image.pixelColor(round(3 * scale), round(8 * scale)).name() == EVERNIGHT_LAVENDER
    assert check.link.palette().color(QPalette.ColorRole.ButtonText).name() == EVERNIGHT_RED

    strip.setKind('warning', True)
    assert len({color.name() for color in background_samples(strip)}) == 1
    requirements.setChecks([Requirement('fail', '运行方式不满足')])
    assert background_samples(requirements) == background_samples(strip)
    assert requirements.iconWidget.grab().toImage() == strip.iconWidget.grab().toImage()
    status.setStatus(adb_service.WARN)
    assert len({color.name() for color in background_samples(status)}) == 1


@pytest.mark.parametrize('window', [{'evernight_unlocked': True, 'ui_theme': 'evernight'}], indirect=True)
def test_floating_info_bar_follows_open_window_theme(window, monkeypatch):
    from qfluentwidgets import InfoBarPosition
    from app.common.design_tokens import DARK, EVERNIGHT_LAVENDER, LIGHT_INFO_ICON
    from app.components.notice_bar import InfoBar

    monkeypatch.setattr(cfg, 'set_value', cfg.config.__setitem__)
    bar = InfoBar.info('提示', '可以在设置中重新打开向导', duration=-1, position=InfoBarPosition.NONE, parent=window)

    def samples():
        image = bar.grab().toImage()
        dpr = image.devicePixelRatio()
        left, right = (image.pixelColor(round(x * dpr), round(4 * dpr)) for x in (10, bar.width() - 10))
        icon = bar.iconWidget.grab().toImage()
        return left, right, icon.pixelColor(round(13 * dpr), round(17 * dpr)).name()

    left, right, icon = samples()
    assert left.red() > right.red() and right.blue() > left.blue()
    assert icon == EVERNIGHT_LAVENDER
    for mode, color in (('dark', DARK.info), ('light', LIGHT_INFO_ICON)):
        assert window.set_ui_theme(mode)
        left, right, icon = samples()
        assert left == right and icon == color
    bar.close()


def test_unrelated_config_reload_in_tray_does_not_reapply_theme(window, monkeypatch):
    from app.tools import check_theme_change
    from module import notification

    monkeypatch.setattr(notification, 'init_notifiers', lambda: None)
    monkeypatch.setattr(check_theme_change.darkdetect, 'isDark', lambda: False)
    cfg.config['ui_theme'] = 'auto'
    cfg.config['log_level'] = 'INFO'
    setTheme(Theme.LIGHT)
    window.hide()
    window.tray_icon = Mock()
    window.tray_icon.isVisible.return_value = True

    set_theme = Mock()
    timer = Mock()
    monkeypatch.setattr(check_theme_change, 'setTheme', set_theme)
    monkeypatch.setattr(check_theme_change, 'QTimer', timer)
    updated = deepcopy(cfg.config)
    updated['log_level'] = 'DEBUG'
    with Path(cfg.config_path).open('w', encoding='utf-8') as f:
        cfg.yaml.dump(updated, f)
    window.config_watcher._emit_change()

    assert cfg.config['log_level'] == 'DEBUG'  # The unrelated change was applied.
    set_theme.assert_not_called()
    timer.singleShot.assert_not_called()


def test_theme_setting_preserves_custom_assets_and_does_not_start_tasks(window, qtbot, monkeypatch, tmp_path):
    image = QPixmap(32, 32)
    image.fill(Qt.GlobalColor.red)
    path = str(tmp_path / "custom.png")
    assert image.save(path)
    shortcuts = [{"id": "main", "name": "自定义快捷启动", "icon": "FIF.PLAY", "image": path}]
    cfg.config.update(banner_path=path, overview_shortcuts=shortcuts)
    monkeypatch.setattr(cfg, 'set_value', Mock(side_effect=lambda key, value: cfg.config.__setitem__(key, value)))
    page = window.homeInterface
    launch = Mock()
    monkeypatch.setattr(page.model, 'launch_shortcut', launch)
    page.model.refresh()
    for key in ('dark', 'light'):
        combo = window.settingInterface.themeCard.comboBox
        combo.setCurrentIndex(combo.findData(key))
        assert isDarkTheme() is (key == 'dark')
        assert page.greeting._background.pixelColor(0, 0).red() == 255
        button, = page.shortcutsCard._buttons
        assert button.icon().pixmap(16, 16).toImage() == FluentIcon.PLAY.icon().pixmap(16, 16).toImage()
        assert window.windowTitle() == 'March7th Assistant'
    switch_language(qtbot, window, 'en_US')
    combo = window.settingInterface.themeCard.comboBox
    assert [combo.itemText(i) for i in range(combo.count())] == ['Follow system', 'Light', 'Dark']
    assert combo.currentData() == 'light'
    assert page.shortcutsCard._buttons[0].text() == '自定义快捷启动'
    assert page._snapshot.background == path and cfg.config['overview_shortcuts'] == shortcuts
    assert not any(c.args[0] in ('banner_path', 'overview_shortcuts') for c in cfg.set_value.call_args_list)
    launch.assert_not_called()


@pytest.fixture
def window_size_case(request, monkeypatch):
    memory, saved_height, expected = request.param
    config = deepcopy(cfg.config)
    config['window_memory'] = memory
    config['window_width'] = 960
    config['window_maximized'] = False
    if saved_height is None:
        config.pop('window_height', None)
    else:
        config['window_height'] = saved_height
    monkeypatch.setattr(cfg, 'config', config)
    return expected


@pytest.mark.parametrize('window_size_case', [
    ('size', None, 758), ('size', 640, 640), ('size', 680, 680), ('none', None, 640),
], indirect=True)
def test_default_size_memory_and_navigation(window_size_case, window):
    assert window.height() == window_size_case
    assert window.minimumHeight() == 640
    navigation = window.navigationInterface
    routes = ('accountsInterface', 'searchBox', 'homeInterface', 'taskInterface', 'specialInterface', 'logInterface',
              'warpInterface',
              'toolsInterface', 'workflowInterface', 'helpInterface', 'startGameButton', 'avatar',
              'settingInterface')
    assert tuple(navigation.panel.items) == routes
    rectangles = []
    for route in routes:
        widget = navigation.widget(route)
        assert widget.isVisible() and widget.visibleRegion().boundingRect() == widget.rect(), route
        rectangle = widget.rect().translated(widget.mapTo(navigation, widget.rect().topLeft()))
        assert navigation.rect().contains(rectangle), route
        hit = navigation.childAt(rectangle.center())
        assert hit is widget or widget.isAncestorOf(hit), route
        # Upstream's compact layout permits touching/overlapping button edges;
        # each entry must remain fully visible with an unobstructed click center.
        assert not any(rectangle.contains(other.center()) or other.contains(rectangle.center())
                       for other in rectangles), route
        rectangles.append(rectangle)
    assert 'themeButton' not in navigation.panel.items


def test_overview_mascot_and_window_icon_follow_regular_themes(window):
    from module.overview.samples import sample_snapshot

    page = window.homeInterface
    for theme in (Theme.LIGHT, Theme.DARK, Theme.LIGHT):
        setTheme(theme, save=False)
        page.render(sample_snapshot("running"))
        assert page.greeting._mode() == theme.value.lower()
        assert page.greeting.mascot.pose() == Mascot.TYPING
        assert not page.greeting.mascot._pixmap.isNull()
        assert page.greeting.mascot._pixmap.hasAlphaChannel()
        icon = QIcon('./assets/logo/March7th.ico')
        assert window.windowIcon().pixmap(32, 32).toImage() == icon.pixmap(32, 32).toImage()
        assert window.titleBar.iconLabel.pixmap().toImage() == icon.pixmap(window.titleBar.iconLabel.size()).toImage()


@pytest.mark.parametrize('window', [{'evernight_unlocked': True, 'ui_theme': 'light'}], indirect=True)
def test_light_and_dark_themes_unify_fluent_accent_and_html(window, monkeypatch):
    from qfluentwidgets import qconfig
    from app.common.accent import accent_html
    from app.common.design_tokens import DARK, EVERNIGHT_RED, LIGHT, MARCH7TH_PINK

    monkeypatch.setattr(cfg, 'set_value', cfg.config.__setitem__)
    combo = window.settingInterface.themeCard.comboBox
    run = window.workflowInterface.runButton
    run.setEnabled(True)

    # 浅色下原生主按钮统一使用深粉 #c93a76，富文本链接使用光学加深的 #9e2459，深色底浮窗继续保留柔和亮粉。
    assert not isDarkTheme()
    assert qconfig.get(qconfig.themeColor).name() == LIGHT.deep_pink
    assert themeColor().name() == LIGHT.deep_pink
    assert run.grab().toImage().pixelColor(9, 7).name() == LIGHT.deep_pink
    assert LIGHT.accent_ink in accent_html(f'<style>a {{ color: {MARCH7TH_PINK}; }}</style>')
    assert DARK.accent_ink in accent_html(f'rgba(241, 140, 185, 220); color: {MARCH7TH_PINK};', dark=True)

    # 切回深色时主题色种子恢复为 MARCH7TH_PINK，避免 Fluent 推算出过饱和荧光粉。
    combo.setCurrentIndex(combo.findData('dark'))
    assert isDarkTheme()
    assert qconfig.get(qconfig.themeColor).name() == MARCH7TH_PINK
    assert themeColor().name() == '#ffa5cd'
    assert DARK.deep_pink in accent_html(f'<style>a {{ color: {MARCH7TH_PINK}; }}</style>')

    # 长夜模式切长夜红，再切回浅色时仍恢复深粉。
    combo.setCurrentIndex(combo.findData('evernight'))
    assert qconfig.get(qconfig.themeColor).name() == EVERNIGHT_RED
    assert themeColor().name() == '#e0656d'
    assert window.navigate('task:power')
    task_run = window.taskInterface.pages['power'].header.runButton
    for button in (run, task_run):
        assert button.grab().toImage().pixelColor(9, 7).name() == EVERNIGHT_RED
    assert themeColor().name() in accent_html(f'<style>a {{ color: {MARCH7TH_PINK}; }}</style>')

    combo.setCurrentIndex(combo.findData('light'))
    assert not isDarkTheme()
    assert qconfig.get(qconfig.themeColor).name() == LIGHT.deep_pink
    assert run.grab().toImage().pixelColor(9, 7).name() == LIGHT.deep_pink


@pytest.mark.parametrize('window', [{'ui_theme': 'light', 'evernight_unlocked': True, 'test_tray': True}],
                         indirect=True)
def test_holiday_dropdown_updates_all_artwork_live_and_independently_of_theme(window, qtbot, monkeypatch, christmas_day):
    from PySide6.QtWidgets import QApplication
    from app.common.theme_assets import application_icon_path
    from utils.holiday import HOLIDAY_THEMES

    monkeypatch.setattr(cfg, 'set_value', Mock(side_effect=lambda key, value: cfg.config.__setitem__(key, value)))
    settings = window.settingInterface
    theme_combo = settings.themeCard.comboBox
    holiday_combo = settings.holidayThemeCard.comboBox
    options = [(holiday_combo.itemData(i), holiday_combo.itemText(i)) for i in range(holiday_combo.count())]
    assert options[:2] == [('auto', '跟随节日'), ('off', '关闭')]
    assert options[2:] == [(theme.id, theme.name) for theme in HOLIDAY_THEMES]
    assert ('christmas', '圣诞节') in options
    assert holiday_combo.currentData() == 'auto'

    settings.showCategory('about')
    about_header = settings.pages['about'].host.aboutCard
    greeting = window.homeInterface.greeting
    crown = window._evey_title_decoration
    pom = window._evey_settings_decoration
    sidebar_btn = window.sidebar.button

    # 基线：12 月 23 日（普通日）自动模式，日常外观
    christmas_day(23)
    QApplication.processEvents()
    regular_icon = QIcon(application_icon_path(False)).pixmap(32, 32).toImage()
    plain_greeting = greeting._surfaceImage()
    plain_mascot = greeting.mascot._pixmap.toImage()
    plain_sidebar = sidebar_btn.icon().pixmap(28, 28).toImage()
    assert crown.isHidden() and pom.isHidden() and greeting.ornament.isHidden() and about_header.ornament.isHidden()
    assert about_header.mascot.pose() == Mascot.FULL
    assert window.titleBar.iconLabel.pixmap().toImage() == QIcon(
        application_icon_path(False)).pixmap(window.titleBar.iconLabel.size()).toImage()

    # 普通日手动指定「圣诞节」：即时生效，所有装饰/插画/图标同步更新
    holiday_combo.setCurrentIndex(holiday_combo.findData('christmas'))
    QApplication.processEvents()
    assert cfg.config['ui_holiday_theme'] == 'christmas'
    assert crown.isVisible() and pom.isVisible()
    assert greeting.ornament.isVisible() and not about_header.ornament.isHidden()
    assert greeting._surfaceImage() != plain_greeting
    assert greeting.mascot._pixmap.toImage() != plain_mascot
    assert about_header.mascot.pose() == Mascot.GIFT
    assert sidebar_btn.icon().pixmap(28, 28).toImage() == QIcon(
        './assets/app/images/christmas/light-flake.webp').pixmap(28, 28).toImage()
    christmas_ico = Path(application_icon_path(False)).with_name('christmas.ico')
    assert window.titleBar.iconLabel.pixmap().toImage() == QIcon(
        str(christmas_ico)).pixmap(window.titleBar.iconLabel.size()).toImage()

    # 圣诞外观与浅色 / 深色 / 长夜主题自由组合、互不覆盖
    theme_combo.setCurrentIndex(theme_combo.findData('dark'))
    QApplication.processEvents()
    assert isDarkTheme() and holiday_combo.currentData() == 'christmas'
    assert crown.isVisible() and pom.isVisible() and greeting.ornament.isVisible()
    assert sidebar_btn.icon().pixmap(28, 28).toImage() == QIcon(
        './assets/app/images/christmas/dark-flake.webp').pixmap(28, 28).toImage()
    assert crown._holiday.toImage() == QPixmap('./assets/app/images/christmas/dark-crown.webp').toImage()

    theme_combo.setCurrentIndex(theme_combo.findData('evernight'))
    QApplication.processEvents()
    assert window._evernight_active and holiday_combo.currentData() == 'christmas'
    assert not settings.themeCard.eveyDecoration._holiday.isNull()
    assert sidebar_btn.icon().pixmap(28, 28).toImage() == QIcon(
        './assets/app/images/christmas/evernight-flake.webp').pixmap(28, 28).toImage()
    evernight_xmas = Path(application_icon_path(True)).with_name('christmas.ico')
    assert window.titleBar.iconLabel.pixmap().toImage() == QIcon(
        str(evernight_xmas)).pixmap(window.titleBar.iconLabel.size()).toImage()

    theme_combo.setCurrentIndex(theme_combo.findData('light'))
    QApplication.processEvents()
    assert not isDarkTheme() and not window._evernight_active and holiday_combo.currentData() == 'christmas'
    assert sidebar_btn.icon().pixmap(28, 28).toImage() == QIcon(
        './assets/app/images/christmas/light-flake.webp').pixmap(28, 28).toImage()

    # 跨日到 12 月 28 日：手动指定圣诞节仍保持不变
    christmas_day(28)
    QApplication.processEvents()
    assert crown.isVisible() and pom.isVisible() and greeting.ornament.isVisible()

    # 切到 12 月 24 日并选择「关闭」：强制恢复日常外观，无残留装饰或动画
    christmas_day(24)
    QApplication.processEvents()
    holiday_combo.setCurrentIndex(holiday_combo.findData('off'))
    QApplication.processEvents()
    assert cfg.config['ui_holiday_theme'] == 'off'
    assert crown.isHidden() and pom.isHidden() and greeting.ornament.isHidden() and about_header.ornament.isHidden()
    assert greeting._surfaceImage() == plain_greeting
    assert greeting.mascot._pixmap.toImage() == plain_mascot
    assert about_header.mascot.pose() == Mascot.FULL
    assert sidebar_btn.icon().pixmap(28, 28).toImage() == plain_sidebar
    assert window.titleBar.iconLabel.pixmap().toImage() == QIcon(
        application_icon_path(False)).pixmap(window.titleBar.iconLabel.size()).toImage()
    if sys.platform == 'win32':
        assert window.windowIcon().pixmap(32, 32).toImage() == regular_icon
        assert window.tray_icon.icon().pixmap(32, 32).toImage() == regular_icon

    # 12 月 24 日切回「跟随节日」立即恢复圣诞，跨到 28 日自动退回日常
    holiday_combo.setCurrentIndex(holiday_combo.findData('auto'))
    QApplication.processEvents()
    assert crown.isVisible() and greeting.ornament.isVisible()
    christmas_day(28)
    QApplication.processEvents()
    assert crown.isHidden() and greeting.ornament.isHidden() and greeting._surfaceImage() == plain_greeting

    # 切换界面语言：选项文案同步翻译且保留当前选择（「关闭」译为 Off 而非 Close）
    holiday_combo.setCurrentIndex(holiday_combo.findData('off'))
    switch_language(qtbot, window, 'en_US')
    rebuilt_combo = window.settingInterface.holidayThemeCard.comboBox
    assert [rebuilt_combo.itemText(i) for i in range(rebuilt_combo.count())] == ['Follow holidays', 'Off', 'Christmas']
    assert rebuilt_combo.currentData() == 'off'


@pytest.mark.full_window
@pytest.mark.parametrize('saved_value,expected_data,expected_dec24', [
    (None, 'auto', True),
    ('unknown_future', 'auto', True),
    ('off', 'off', False),
    ('christmas', 'christmas', True),
])
def test_holiday_config_persistence_and_legacy_compatibility(
        qtbot, monkeypatch, tmp_path, christmas_day, saved_value, expected_data, expected_dec24):
    from app import main_window as module
    from module.config.config import Config

    path = tmp_path / 'config.yaml'
    if saved_value is None:
        path.write_text('ui_theme: light\n', encoding='utf-8')
    else:
        path.write_text(f'ui_theme: light\nui_holiday_theme: {saved_value}\n', encoding='utf-8')
    isolated = Config.__new__(Config)
    Config.__init__(isolated, 'assets/config/version.txt', cfg.example_path, str(path))
    for name in ('config', 'config_path', 'yaml'):
        monkeypatch.setattr(cfg, name, getattr(isolated, name))
    monkeypatch.setattr('app.card.autostart_setting_card.AutostartSettingCard.refreshState', lambda *_: None)
    monkeypatch.setattr('utils.uac_free.is_enabled', lambda: False)
    monkeypatch.setattr('app.tools.adb_service.list_devices', lambda *_: [])
    monkeypatch.setattr(module, 'checkThemeChange', lambda _: Mock())
    monkeypatch.setattr(module, 'checkUpdate', lambda *a, **k: None)
    monkeypatch.setattr(module, 'checkAnnouncement', lambda *a, **k: None)
    monkeypatch.setattr(module, 'disclaimer', lambda *a, **k: None)
    monkeypatch.setattr(module.MainWindow, 'initSystemTray', lambda self: setattr(self, '_tray_actions', [Mock() for _ in range(4)]))
    monkeypatch.setattr(module.MainWindow, 'closeEvent', lambda self, event: event.accept())
    monkeypatch.setattr(module.RunController, '_RunController__initShortcut', lambda _: None)
    monkeypatch.setattr(module.RunController, '_migrate_legacy_schedule', lambda _: None)
    monkeypatch.setattr(module.RunController, '_startScheduleTimer', lambda _: None)
    monkeypatch.setattr(module.RunController, '_initOverlayMonitor', lambda _: None)

    christmas_day(24)
    win = module.MainWindow(start_minimized_to_tray=True)
    qtbot.addWidget(win)
    combo = win.settingInterface.holidayThemeCard.comboBox
    assert combo.currentData() == expected_data
    assert (not win._evey_title_decoration.isHidden()) is expected_dec24


def test_holiday_dropdown_reverts_when_config_is_unwritable_and_applies_external_reload(window, monkeypatch, christmas_day):
    from qfluentwidgets import InfoBar, InfoBarIcon
    from module import notification

    christmas_day(23)
    combo = window.settingInterface.holidayThemeCard.comboBox
    assert combo.currentData() == 'auto' and window._evey_title_decoration.isHidden()

    with monkeypatch.context() as blocked:
        blocked.setattr(cfg, 'writes_suspended', True)
        combo.setCurrentIndex(combo.findData('christmas'))
    bar = window.findChild(InfoBar, 'holidayThemeChangeError')
    assert bar is not None and bar.icon == InfoBarIcon.ERROR
    bar.close()
    assert combo.currentData() == 'auto' and window._evey_title_decoration.isHidden()

    # 外部配置文件热重载同步更新节日外观
    monkeypatch.setattr(notification, 'init_notifiers', lambda: None)
    monkeypatch.setattr(cfg, '_load_config', lambda *a, **kw: cfg.config.__setitem__('ui_holiday_theme', 'christmas'))
    window.hide()
    window._on_config_file_changed()
    assert window.settingInterface.holidayThemeCard.comboBox.currentData() == 'christmas'
    assert not window._evey_title_decoration.isHidden()
