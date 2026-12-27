from pathlib import Path

import pytest

from module import localization

# 会新建真实主窗口的夹具。用到它们的用例自动加上 full_window 标记：
# CI 在 Windows 上把这类用例单独分一台机器跑，在 macOS 上不跑（见 .github/workflows/8.test.yml）。
# 在用例里直接构造 MainWindow 或用 request.getfixturevalue 取这些夹具时，请给用例手动加 @pytest.mark.full_window；
# 断言里有 macOS 专有分支的整窗用例再加 @pytest.mark.macos，macOS CI 仍会跑它。
FULL_WINDOW_FIXTURES = frozenset({"window", "main_window", "exit_window"})


@pytest.hookimpl(tryfirst=True)  # 要赶在 -m 按标记筛选之前
def pytest_collection_modifyitems(items):
    here = Path(__file__).parent
    for item in items:
        if here in item.path.parents and FULL_WINDOW_FIXTURES.intersection(getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.full_window)


@pytest.fixture(scope="package", autouse=True)
def _use_compiled_locales(compiled_locales):
    language = localization.get_current_language()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(localization, "_locale_dir", compiled_locales)
        localization.load_language(language)
        yield
    localization.load_language(language)


@pytest.fixture(autouse=True)
def _isolate_desktop_shortcuts(monkeypatch):
    """整窗测试不访问真实桌面，快捷方式测试会单独指定临时目录。"""
    monkeypatch.setattr('app.common.desktop_shortcut._desktop_directory', lambda: '')


@pytest.fixture(autouse=True)
def holiday_day(monkeypatch):
    """常规界面断言固定用普通日，跨日时让所有窗口共享同一个时钟。"""
    from datetime import date, datetime, time
    from PySide6.QtGui import QGuiApplication
    from app.common import christmas

    def set_day(day):
        now = datetime.combine(day, time(12))
        monkeypatch.setattr(christmas, "_local_now", lambda: now)
        clock = getattr(QGuiApplication.instance(), "_holiday_clock", None)
        if clock:
            clock.refresh()

    # pytest-qt 在夹具清理前已经关闭窗口并排队销毁。只在下一例开始时
    # 重置日期，避免收尾期间给即将销毁的窗口再次发布任务栏图标。
    set_day(date(2026, 12, 23))
    return set_day


@pytest.fixture
def christmas_day(holiday_day):
    from datetime import date

    return lambda day: holiday_day(date(2026, 12, day))


@pytest.fixture(autouse=True)
def _system_animations_enabled(monkeypatch):
    """「显示动画」跟随 Windows 系统设置，CI 机器和开发机可能不同，测试里一律按开启处理。

    要测关闭动画的用例，在用例里再 monkeypatch 对应模块的 animations_enabled。
    """
    from app.overview import greeting, style
    from app.run import stepper
    from app.setup import dialog
    for module in (style, greeting, stepper, dialog):
        monkeypatch.setattr(module, "animations_enabled", lambda: True)


@pytest.fixture
def text_clipboard(monkeypatch):
    """让 Qt 文本复制用例只读写自己的数据，保留用户系统剪贴板。"""
    from PySide6.QtCore import QMimeData
    from PySide6.QtGui import QGuiApplication

    data = QMimeData()
    monkeypatch.setattr(QGuiApplication, "clipboard", lambda: data)
    return data


@pytest.fixture
def page_config(tmp_path, monkeypatch):
    """Load a real YAML into the same singleton used by existing cards."""
    from module.config import cfg
    from module.config.config import Config
    path = tmp_path / "config.yaml"

    def load(text="{}"):
        path.write_text(text, encoding="utf-8")
        isolated = Config.__new__(Config)
        Config.__init__(isolated, "assets/config/version.txt", cfg.example_path, str(path))
        for name in ("config", "config_path", "yaml"):
            monkeypatch.setattr(cfg, name, getattr(isolated, name))
        cfg.set_value("auto_detect_game_hotkeys_enable", False)
        return cfg

    return load


@pytest.fixture
def content_window(qtbot, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock
    from PySide6.QtCore import QObject, Signal
    from PySide6.QtWidgets import QWidget
    from module.config import cfg

    class Overview(QObject):
        changed = Signal(object)

        def request_refresh(self, *_):
            self.changed.emit(self.snapshot)

    window = QWidget()
    qtbot.addWidget(window)
    overview = Overview(window)
    overview.config = cfg
    overview.snapshot = SimpleNamespace(plan=())
    window.homeInterface = SimpleNamespace(model=overview)
    window.runController = SimpleNamespace(isTaskRunning=lambda: False)
    window.refreshBackendTasks = Mock()
    monkeypatch.setattr("app.card.autostart_setting_card.AutostartSettingCard.refreshState", lambda *_: None)
    monkeypatch.setattr("utils.uac_free.is_enabled", lambda: False)
    return window
