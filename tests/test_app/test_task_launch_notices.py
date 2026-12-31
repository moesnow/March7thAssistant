"""任务入口的提示按实际状态分级，不运行游戏或连接设备。"""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import Slot
from PySide6.QtWidgets import QWidget
from qfluentwidgets import InfoBar, InfoBarIcon, InfoBarPosition

from app import accounts_interface, main_window as main
from app.common.notice import NoticeLevel
from app.components.notice_bar import show_notice
from app.overview.greeting import GreetingCard
from app.tools.game_starter import GameLaunchThread, GameStartStatus
from module import localization
from module.overview.run_data import Outcome


@pytest.fixture
def launcher(monkeypatch):
    window = Mock(_desktop_twin_hosting=False)
    window.accountModel.editing.return_value = None
    game = Mock()
    game.is_game_running.return_value = False
    connection = SimpleNamespace(error=None, control_backend="cloud")
    monkeypatch.setattr(main, "cfg", SimpleNamespace(cloud_game_enable=True, browser_type="integrated"))
    monkeypatch.setattr(main, "display_connection", lambda cfg: connection)
    monkeypatch.setattr(main, "get_game_controller", lambda: game)
    monkeypatch.setattr(main, "GameLaunchThread", Mock())
    monkeypatch.setattr(main, "show_notice", Mock())
    return window, game, connection


@pytest.mark.parametrize(("backend", "problem", "running", "level"), [
    ("adb", None, False, NoticeLevel.INFO),
    ("playcover", None, False, NoticeLevel.INFO),
    ("netease", None, False, NoticeLevel.INFO),
    ("local", "启动失败", False, NoticeLevel.WARNING),
    ("cloud", None, True, NoticeLevel.INFO),
])
def test_preflight_never_starts_a_second_game(launcher, backend, problem, running, level):
    window, game, connection = launcher
    connection.control_backend, connection.error = backend, problem
    game.is_game_running.return_value = running
    main.MainWindow.startGame(window)
    main.GameLaunchThread.assert_not_called()
    main.show_notice.assert_called_once()
    assert main.show_notice.call_args.args[0] == level
    if running:
        window.navigationInterface.widget.return_value.setEnabled.assert_called_with(True)


@pytest.mark.parametrize("downloaded", [False, True])
def test_cloud_download_and_launch_are_progress(launcher, downloaded):
    window, game, _ = launcher
    game.is_integrated_browser_downloaded.return_value = downloaded
    main.MainWindow.startGame(window)
    main.show_notice.assert_called_once()
    assert main.show_notice.call_args.args[0] == NoticeLevel.INFO
    assert main.show_notice.call_args.kwargs["duration"] == (5000 if downloaded else 10000)
    assert main.show_notice.call_args.kwargs["position"] == InfoBarPosition.TOP
    window.navigationInterface.widget.return_value.setEnabled.assert_called_once_with(False)
    window.game_launch_thread.finished.connect.assert_called_once_with(main.show_notice.return_value.close)
    window.game_launch_thread.finished_signal.connect.assert_called_once_with(window.on_game_launched)
    window.game_launch_thread.start.assert_called_once_with()


def test_fast_cloud_failure_replaces_progress(qtbot, launcher, monkeypatch):
    class Host(QWidget):
        _desktop_twin_hosting = False

        @Slot(GameStartStatus)
        def on_game_launched(self, result):
            main.MainWindow.on_game_launched(self, result)

    controls, game, _ = launcher
    game.is_integrated_browser_downloaded.return_value = True
    game.start_game_process.return_value = False
    monkeypatch.setattr(main, "GameLaunchThread", GameLaunchThread)
    monkeypatch.setattr(main, "show_notice", show_notice)
    window = Host()
    qtbot.addWidget(window)
    window.navigationInterface = controls.navigationInterface
    window.accountModel = controls.accountModel
    window.show()

    def visible_icons():
        return [bar.icon for bar in window.findChildren(InfoBar) if bar.isVisible()]

    main.MainWindow.startGame(window)
    assert window.game_launch_thread.wait(3000)
    assert visible_icons() == [InfoBarIcon.INFORMATION]
    qtbot.waitUntil(lambda: visible_icons() == [InfoBarIcon.ERROR], timeout=2000)
    game.start_game_process.assert_called_once_with(headless=False)
    window.navigationInterface.widget.return_value.setEnabled.assert_called_with(True)


@pytest.mark.parametrize("language", ["zh_CN", "zh_TW", "en_US", "ja_JP", "ko_KR"])
def test_game_launch_result_and_button_do_not_depend_on_language(launcher, language):
    window, _, _ = launcher
    previous = localization.get_current_language()
    try:
        localization.load_language(language)
        window.game_launch_thread.error_msg = localization.tr("启动成功(＾∀＾●)")
        for result in GameStartStatus:
            main.show_notice.reset_mock()
            button = window.navigationInterface.widget.return_value
            button.reset_mock()
            main.MainWindow.on_game_launched(window, result)
            main.show_notice.assert_called_once()
            level, text = main.show_notice.call_args.args
            assert level == (NoticeLevel.SUCCESS if result == GameStartStatus.SUCCESS else NoticeLevel.ERROR)
            if result == GameStartStatus.UNKNOWN_FAIL:
                assert text == window.game_launch_thread.error_msg
            button.setEnabled.assert_called_once_with(True)
    finally:
        localization.load_language(previous)


@pytest.mark.parametrize("exists", [False, True])
def test_local_start_only_blames_the_path_if_missing(launcher, tmp_path, exists):
    window, game, _ = launcher
    game.game_path = tmp_path / "game.exe"
    if exists:
        game.game_path.touch()
    game.start_game_process.return_value = False
    window.game_launch_thread = GameLaunchThread(game, SimpleNamespace(cloud_game_enable=False))
    window.game_launch_thread.finished_signal.connect(lambda result: main.MainWindow.on_game_launched(window, result))
    window.game_launch_thread.run()
    level, text = main.show_notice.call_args.args
    assert level is NoticeLevel.ERROR
    assert text == ("请检查日志后重试" if exists else "请在「设置 → 运行方式 → 游戏路径」中选择正确的游戏文件")


@pytest.mark.parametrize("state", ["pausing", "paused"])
def test_intentional_pause_is_not_a_warning(qtbot, state):
    from app.run.cards import CurrentRunCard
    from module.overview.run_data import RunView

    card = CurrentRunCard()
    qtbot.addWidget(card)
    card.setRunning(RunView(state=state))
    assert card.statusPill._kind == "neutral"


def test_status_retry_is_not_ready(qtbot):
    card = GreetingCard()
    qtbot.addWidget(card)
    card.render(None)
    assert (card.pill._kind, card.pill._mark) == ("warning", "triangle")
    assert card.descriptionLabel.text() == "稍后会自动重试。"
    card.render(SimpleNamespace(state="ready", badge="就绪", title="准备就绪", description="",
                                mascot="chibi_full", buttons=(), phase=None, run_status=None))
    assert (card.pill._kind, card.pill._mark) == ("success", None)


@pytest.mark.parametrize("browser", ["chrome", "edge", "chromium"])
def test_external_browser_failure_is_not_an_integrated_download_failure(launcher, browser):
    _, game, _ = launcher
    main.cfg.browser_type = browser
    game.start_game_process.return_value = False
    game.is_integrated_browser_downloaded.return_value = False
    result = []
    thread = GameLaunchThread(game, main.cfg)
    thread.finished_signal.connect(result.append)
    thread.run()
    assert result == [GameStartStatus.BROWSER_LAUNCH_FAIL]
    game.is_integrated_browser_downloaded.assert_not_called()


@pytest.mark.parametrize("all_accounts", [False, True])
def test_account_launch_rejection_is_guidance(qtbot, monkeypatch, all_accounts):
    class Page(QWidget):
        _run = accounts_interface.AccountsInterface._run

    page = Page()
    qtbot.addWidget(page)
    page.window_ = page
    page.info = lambda: SimpleNamespace(uid="sample")
    page.model = Mock()
    page.refresh = Mock()
    page.model.run.return_value = page.model.run_all.return_value = Outcome(False, "启动失败")
    show = Mock()
    monkeypatch.setattr(accounts_interface, "show_notice", show)
    launch = accounts_interface.AccountsInterface.runAll if all_accounts else accounts_interface.AccountsInterface.runAccount
    launch(page)
    show.assert_called_once()
    assert show.call_args.args == (NoticeLevel.WARNING, "启动失败")
    show.reset_mock()
    assert not page._run("账号", lambda: Outcome(False, "启动失败"))
    assert show.call_args.args == (NoticeLevel.ERROR, "启动失败")
