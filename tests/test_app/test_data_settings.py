import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Qt, QUrl
from PySide6.QtGui import QDesktopServices, QIcon
from PySide6.QtWidgets import QApplication
from qfluentwidgets import FluentIcon, FluentWindow, InfoBar, InfoBarIcon, PushButton, Theme, qconfig, setTheme, setThemeColor

from app.common.design_tokens import MARCH7TH_PINK
from app.common.icon import NoticeIcon

from utils import data_migration, paths


@pytest.fixture
def migration_install(tmp_path, monkeypatch):
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "local"))
    monkeypatch.setenv(paths.SESSION_ENV, "")
    monkeypatch.delenv("M7A_DATA_DIR", raising=False)
    monkeypatch.setattr(paths, "_layout", None)
    monkeypatch.setattr(data_migration, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(data_migration, "_in_container", lambda: False)
    monkeypatch.setattr(data_migration, "result", {})
    install = tmp_path / "March7thAssistant"
    install.mkdir()
    return install


def test_settings_and_migration_notices(qtbot, tmp_path, monkeypatch, migration_install):
    from app.data_settings import show_migration
    from app.common.theme_assets import application_icon_path
    from app.setting_interface import SettingInterface
    from module.config import cfg
    from module import localization

    install = migration_install
    (install / paths.CONFIG).write_bytes(b"language: zh_CN\n")
    success = data_migration.initialize(install)
    assert success["status"] == "success"
    monkeypatch.setattr(cfg, "config_path", paths.config_path())
    previous_language = localization.get_current_language()
    previous_theme = qconfig.themeMode.value
    hints = QApplication.instance().styleHints()
    previous_scheme = hints.colorScheme()
    previous_color = qconfig.get(qconfig.themeColor)
    output = Path(os.environ.get("M7A_TEST_SCREENSHOTS", tmp_path))
    try:
        hints.setColorScheme(Qt.ColorScheme.Light)
        setTheme(Theme.LIGHT, save=False)
        localization.load_language("zh_CN")
        window = FluentWindow()
        window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        qtbot.addWidget(window)
        window.setMicaEffectEnabled(False)
        window.setWindowIcon(QIcon(application_icon_path()))
        window.setWindowTitle("三月七小助手")
        setThemeColor(MARCH7TH_PINK, save=False)
        page = SettingInterface(window)
        window.addSubInterface(page, FluentIcon.SETTING, "设置")
        window.resize(1080, 660)
        window.show()
        page.showCategory("data")
        data = page.pages["data"]
        for theme, label in [(Theme.LIGHT, "浅色"), (Theme.DARK, "深色")]:
            hints.setColorScheme(Qt.ColorScheme.Light if theme == Theme.LIGHT else Qt.ColorScheme.Dark)
            setTheme(theme, save=False)
            qtbot.wait(750)
            assert data.isVisible() and data.titleLabel.isVisible()
            assert data.host.folderCard.contentLabel.text() == paths.data_dir()
            assert data.host.diagnosticCard.button.isVisibleTo(page)
            assert window.grab().save(str(output / f"数据与备份_{label}.png"))
        hints.setColorScheme(Qt.ColorScheme.Light)
        setTheme(Theme.LIGHT, save=False)
        bar = show_migration(window, success)
        assert bar.icon == InfoBarIcon.SUCCESS and bar.orient == Qt.Vertical and bar.duration == -1
        qtbot.wait(400)
        assert bar.isVisible()
        assert window.grab().save(str(output / "迁移成功提示.png"))
        open_url = Mock(return_value=True)
        monkeypatch.setattr(QDesktopServices, "openUrl", open_url)
        qtbot.mouseClick(bar.findChild(PushButton), Qt.MouseButton.LeftButton)
        open_url.assert_called_once_with(QUrl.fromLocalFile(str(install / paths.USERDATA)))
        bar.close()
        failed = tmp_path / "old"
        failed.mkdir()
        (failed / paths.CONFIG).write_text("[]", encoding="utf-8")
        monkeypatch.delenv(paths.SESSION_ENV)
        failure = data_migration.initialize(failed)
        assert failure["status"] == "failed"
        data.host.folderCard.setContent(paths.data_dir())
        bar = show_migration(window, failure)
        assert bar.icon == InfoBarIcon.WARNING  # 继续使用旧目录，下次再试。
        qtbot.wait(400)
        assert bar.isVisible()
        assert window.grab().save(str(output / "迁移失败提示.png"))
    finally:
        hints.setColorScheme(previous_scheme)
        setThemeColor(previous_color, save=False)
        setTheme(previous_theme, save=False)
        localization.load_language(previous_language)


def test_diagnostics_runs_in_background_and_can_retry(qtbot, tmp_path, monkeypatch):
    from threading import get_ident
    from PySide6.QtWidgets import QWidget
    from app import data_settings
    from app.common.notice import NoticeLevel

    window = QWidget()
    qtbot.addWidget(window)
    page = SimpleNamespace()
    data_settings.build_data_cards(page, window)
    card = page.diagnosticCard
    original = card.button.text()
    out = str(tmp_path / "support.zip")
    choose = Mock(side_effect=[("", ""), (out, ""), (out, ""), (out, "")])
    monkeypatch.setattr(data_settings.QFileDialog, "getSaveFileName", choose)
    threads = []

    def export(path):
        threads.append((path, get_ident()))
        if len(threads) == 1:
            raise OSError("disk full")
        return 1 if len(threads) == 2 else 0

    monkeypatch.setattr(data_settings.data_backup, "diagnostics", export)
    notices = Mock()
    monkeypatch.setattr("app.components.update_notice.show_update_notice", notices)
    card.button.click()  # 取消保存不会启动导出
    assert card.isEnabled() and not threads
    assert notices.call_args.args[0] == NoticeLevel.INFO
    for level, detail in ((NoticeLevel.ERROR, "disk full"), (NoticeLevel.WARNING, out), (NoticeLevel.SUCCESS, out)):
        card.button.click()
        assert not card.isEnabled() and card.button.text() != original
        card.button.click()
        qtbot.waitUntil(card.isEnabled, timeout=5000)
        assert card.button.text() == original
        assert notices.call_args.args == (level, detail)
    assert choose.call_count == 4
    assert len(threads) == 3 and all(path == out and tid != get_ident() for path, tid in threads)


def test_data_card_buttons_use_selected_files(qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QWidget
    from app import data_settings
    from module.config import cfg

    current = paths.select(tmp_path)
    current.root.mkdir()
    current.path(paths.CONFIG).write_bytes(b"setting: old\n")
    monkeypatch.setattr(paths, "_layout", current)
    monkeypatch.setattr(cfg, "writes_suspended", False)
    window = QWidget()
    window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
    qtbot.addWidget(window)
    window.quitApp = Mock()
    window.runController = Mock()
    window.runController.isTaskRunning.return_value = False
    page = SimpleNamespace()
    data_settings.build_data_cards(page, window)
    out = tmp_path / "backup.zip"
    monkeypatch.setattr(data_settings.QFileDialog, "getSaveFileName", lambda *a: (str(out), ""))
    page.backupCard.button.click()
    assert out.exists()
    assert window.findChild(InfoBar).icon == InfoBarIcon.SUCCESS
    current.path(paths.CONFIG).write_bytes(b"setting: different\n")
    choose = Mock(return_value=(str(out), ""))
    monkeypatch.setattr(data_settings.QFileDialog, "getOpenFileName", choose)
    from app.common.mascot import Mascot
    from tests.test_app.mascot_assertions import assert_pose
    notices = []
    def acknowledge(box):
        assert_pose(box.mascotLabel.pixmap(), Mascot.STAMP)
        assert box.findChild(NoticeIcon)._icon == InfoBarIcon.SUCCESS
        assert box.cancelButton.isHidden()
        notices.append(box.titleLabel.text())
        return True
    monkeypatch.setattr(data_settings.MessageBox, "exec", acknowledge)
    window.runController.isTaskRunning.return_value = True
    page.restoreCard.button.click()
    choose.assert_not_called()
    assert window.findChildren(InfoBar)[-1].icon == InfoBarIcon.ERROR
    window.runController.isTaskRunning.return_value = False
    page.restoreCard.button.click()
    assert current.path(paths.CONFIG).read_bytes() == b"setting: old\n"
    assert cfg.writes_suspended
    window.quitApp.assert_called_once()
    monkeypatch.setattr(data_settings.QFileDialog, "getExistingDirectory", lambda *_: str(tmp_path))
    importer = Mock()
    monkeypatch.setattr(data_settings.data_backup, "import_folder", importer)
    data_settings.restore_data(window, importing=True)
    importer.assert_called_once_with(str(tmp_path))
    assert notices == ["数据已恢复", "数据已导入"]


def test_migration_retries_after_using_legacy_layout(content_window, migration_install, monkeypatch):
    from app.data_settings import show_migration

    old = migration_install / paths.CONFIG
    old.write_bytes(b"setting: old\n")
    with monkeypatch.context() as busy:
        busy.setattr(data_migration, "_backup", Mock(side_effect=PermissionError("busy")))
        failed = data_migration.initialize(migration_install)
    assert failed["status"] == "failed" and paths.layout().path(paths.CONFIG) == old
    assert show_migration(content_window, failed).icon == InfoBarIcon.WARNING

    # 模拟上次进程退出后再次启动，无需用户手动发起迁移。
    monkeypatch.delenv(paths.SESSION_ENV)
    monkeypatch.setattr(data_migration, "is_process_alive", lambda *_: False)
    retried = data_migration.initialize(migration_install)
    assert retried["status"] == "success" and not old.exists()
    assert paths.layout().path(paths.CONFIG).read_bytes() == b"setting: old\n"
    assert show_migration(content_window, retried).icon == InfoBarIcon.SUCCESS


@pytest.mark.parametrize("already_migrated", [True, False])
def test_migration_error_distinguishes_existing_data_from_new_results(
        content_window, migration_install, monkeypatch, already_migrated):
    from app.data_settings import show_migration

    old = migration_install / paths.CONFIG
    root = migration_install / paths.USERDATA
    current = root / paths.CONFIG
    if already_migrated:
        root.mkdir()
        current.write_bytes(b"setting: previous\n")
        (root / data_migration.RECORD).write_text("[]", encoding="utf-8")
    else:
        old.write_bytes(b"setting: migrated\n")
        monkeypatch.setattr(data_migration, "_leftovers", Mock(side_effect=OSError("busy")))

    result = data_migration.initialize(migration_install)
    assert result["status"] == "attention" and not result["pending"]
    assert paths.layout().path(paths.CONFIG) == current
    bar = show_migration(content_window, result)
    if already_migrated:
        assert current.read_bytes() == b"setting: previous\n"
        assert bar.icon == InfoBarIcon.ERROR
    else:
        assert not old.exists() and current.read_bytes() == b"setting: migrated\n"
        assert bar.icon == InfoBarIcon.WARNING


@pytest.mark.parametrize("status,icon", [
    ("pending", InfoBarIcon.WARNING),
    ("deferred", InfoBarIcon.WARNING), ("recovery_pending", InfoBarIcon.ERROR),
])
def test_migration_recovery_notices(content_window, isolated_layout, monkeypatch, status, icon):
    from app.data_settings import show_migration

    acknowledge = Mock()
    monkeypatch.setattr(data_migration, "acknowledge", acknowledge)
    bar = show_migration(content_window, dict(status=status, pending=[paths.LOGS], reason="busy",
                                              backup_dir=str(isolated_layout.storage / "backup")))
    assert bar.icon == icon and bar.duration == -1 and bar.orient == Qt.Vertical
    acknowledge.assert_called_once()


def test_failed_data_operations_leave_current_config_in_place(content_window, isolated_layout, monkeypatch, tmp_path):
    from app import data_settings
    from module.config import cfg

    isolated_layout.root.mkdir()
    config = isolated_layout.path(paths.CONFIG)
    config.write_bytes(b"setting: old\n")
    monkeypatch.setattr(cfg, "writes_suspended", False)
    content_window.quitApp = Mock()
    invalid = tmp_path / "bad.zip"
    invalid.write_bytes(b"not a zip")
    monkeypatch.setattr(data_settings.QFileDialog, "getSaveFileName", lambda *_: (str(config), ""))
    monkeypatch.setattr(data_settings.QFileDialog, "getOpenFileName", lambda *_: (str(invalid), ""))
    data_settings.save_data(content_window)
    data_settings.restore_data(content_window, importing=False)
    assert list((isolated_layout.storage / "backup").glob("恢复前_*.zip"))
    assert content_window.findChildren(InfoBar)[-1].icon == InfoBarIcon.ERROR
    assert not cfg.writes_suspended
    monkeypatch.setattr(data_settings.QFileDialog, "getExistingDirectory", lambda *_: str(tmp_path))
    for error in (data_settings.data_backup.TaskRunningError, data_settings.data_backup.RecoveryPendingError):
        monkeypatch.setattr(data_settings.data_backup, "import_folder", Mock(side_effect=error("busy")))
        data_settings.restore_data(content_window, importing=True)
        assert cfg.writes_suspended == (error is data_settings.data_backup.RecoveryPendingError)
    bars = content_window.findChildren(InfoBar)
    assert len(bars) == 4 and all(bar.icon == InfoBarIcon.ERROR for bar in bars)
    assert bars[1].duration == bars[-1].duration == -1
    assert config.read_bytes() == b"setting: old\n"
    content_window.quitApp.assert_not_called()


def test_workflow_zip_round_trip_shows_results_after_writing(qtbot, tmp_path, monkeypatch):
    from app import workflow_interface as page
    from module import workflow

    monkeypatch.setattr(workflow, "WORKFLOW_USER_ROOT", str(tmp_path / "flows"))
    monkeypatch.setattr(workflow, "WORKFLOW_CURRENT_FILE", str(tmp_path / "flows" / ".current"))
    monkeypatch.setattr(workflow, "WORKFLOW_EXAMPLE_ROOT", str(tmp_path / "examples"))
    window = page.WorkflowInterface()
    qtbot.addWidget(window)
    original = window._current_workflow()["name"]
    archive = tmp_path / "transfer.zip"
    monkeypatch.setattr(page.MessageBox, "exec", lambda box: pytest.fail(box.titleLabel.text()))
    monkeypatch.setattr(page.QFileDialog, "getSaveFileName", lambda *_: (str(archive), ""))
    monkeypatch.setattr(page.QFileDialog, "getOpenFileName", lambda *_: (str(archive), ""))
    window._export_workflow()
    assert archive.is_file()
    window._import_workflow()
    assert len(workflow.load_workflows()) == 2
    bars = window.findChildren(InfoBar)
    assert len(bars) == 2 and all(bar.icon == InfoBarIcon.SUCCESS for bar in bars)
    assert bars[0].content == str(archive)
    assert bars[1].content == window._current_workflow()["name"] != original
