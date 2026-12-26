"""不启动真实进程：覆盖渠道协议、窗口归属、后台 UIA/PrintWindow 识别、后台点击与暂停保护。"""
import json
from types import SimpleNamespace
from unittest.mock import Mock
from urllib.parse import unquote, urlsplit

import pytest
import psutil
from PIL import Image

pytest.importorskip("win32gui")
from module.automation.launcher_uia import LauncherElement
from module.game import epic, local


GAME_PATH = r"D:\Epic Games\HonkaiStarRail\games\Star Rail Games\StarRail.exe"
INSTALL_ROOT = r"D:\Epic Games\HonkaiStarRail"
LAUNCH_ID = "starrail-namespace:starrail-item:StarRailApp"


class Clock:
    now = 0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture
def launch_env(monkeypatch):
    clock = Clock()
    monkeypatch.setattr(epic, "time", clock)
    state = {"running": False, "clicked": False}
    game = Mock(game_path=GAME_PATH, logger=Mock())
    game.get_window_handle.side_effect = lambda: 99 if state["running"] else 0
    launcher = Mock()
    launcher.get_window_handle.return_value = 42
    launcher.set_foreground_window_with_retry.side_effect = AssertionError("后台模式不得强切 HoYoPlay 到前台")
    monkeypatch.setattr(epic, "find_epic_install", Mock(return_value=(INSTALL_ROOT, LAUNCH_ID)))
    monkeypatch.setattr(epic, "EpicLauncherController", Mock(return_value=launcher))
    monkeypatch.setattr(epic.os, "startfile", Mock())
    # 若任何分支回退到 EXE，测试必须失败。
    monkeypatch.setattr(local.os, "system", Mock(side_effect=AssertionError("不得执行 EXE")))
    monkeypatch.setattr(local.subprocess, "Popen", Mock(side_effect=AssertionError("不得执行 EXE")))
    monkeypatch.setattr(epic.win32gui, "GetClientRect", lambda _: (0, 0, 1000, 800))
    monkeypatch.setattr(epic.win32gui, "ClientToScreen", lambda *_: (100, 200))
    # 模拟 HoYoPlay 处于后台（前台是其他窗口），确认不要求前台即可完成识别与点击。
    monkeypatch.setattr(epic.win32gui, "GetForegroundWindow", lambda: 9999)

    import module.automation.launcher_automation as la_mod
    from module.ocr import ocr

    image = Image.new("RGB", (400, 240))
    win32_api = Mock()
    win32_api.find_render_hwnd.return_value = 420
    win32_api.get_client_geometry.return_value = ((100, 200), (1000, 800))
    win32_api.capture_window.return_value = (image, (700, 760, 400, 240), 1.0)
    post_click = Mock(side_effect=lambda *_: state.update(clicked=True, running=True) or True)
    win32_api.post_click_screen.side_effect = post_click

    uia_client = Mock()
    # 默认模拟 UIA 未命中以覆盖 PrintWindow + OCR 兜底路径；单独用例再覆盖 UIA 主路径。
    uia_client.snapshot_elements.return_value = []
    uia_client.do_default_action_for_match.return_value = False

    monkeypatch.setattr(la_mod, "Win32LauncherApi", lambda logger=None: win32_api)
    monkeypatch.setattr(la_mod, "Win32UiaClient", lambda logger=None: uia_client)

    recognize = Mock(return_value=[([[20, 30], [120, 30], [120, 60], [20, 60]], ("Start Game", 0.99))])
    monkeypatch.setattr(ocr, "recognize_multi_lines", recognize)

    flow = epic.EpicGameLauncher(game)
    flow.LAUNCHER_TIMEOUT = flow.BUTTON_TIMEOUT = flow.GAME_TIMEOUT = 2
    return SimpleNamespace(
        flow=flow, game=game, launcher=launcher, state=state, clock=clock,
        click=post_click, capture=win32_api.capture_window, recognize=recognize,
        win32_api=win32_api, uia_client=uia_client,
    )


@pytest.mark.parametrize("launch_id", [LAUNCH_ID, "StarRailApp"])
def test_protocol_uses_epic_app_id(launch_id):
    url = epic.build_epic_launch_url(launch_id)
    parsed = urlsplit(url)
    assert parsed.scheme == "com.epicgames.launcher" and parsed.netloc == "apps"
    assert parsed.query == "action=launch&silent=true"
    # apps/ 段是应用标识而非安装路径，冒号按 %3A 编码。
    assert unquote(parsed.path.removeprefix("/")) == launch_id
    assert ":" not in parsed.path


@pytest.mark.parametrize("path", [
    GAME_PATH, r"C:\游戏 & 测试\星铁#100%?\StarRail.exe",
    r"\\server\共享 目录\StarRail.exe", "D:/Epic Games/星铁/StarRail.exe",
])
def test_valid_game_path(path):
    epic.check_game_path(path)


@pytest.mark.parametrize("path", ["StarRail.exe", r"D:\Epic\launcher.exe", r"D:StarRail.exe"])
def test_invalid_game_path(path):
    with pytest.raises(ValueError):
        epic.check_game_path(path)


def test_epic_opens_game_directly(launch_env):
    env = launch_env
    epic.os.startfile.side_effect = lambda _: env.state.update(running=True)
    assert env.flow.start()
    epic.find_epic_install.assert_called_once_with(GAME_PATH)
    epic.os.startfile.assert_called_once_with(epic.build_epic_launch_url(LAUNCH_ID))
    epic.EpicLauncherController.assert_not_called()
    env.capture.assert_not_called()
    env.click.assert_not_called()


def test_missing_epic_install_stops_before_protocol(launch_env):
    epic.find_epic_install.return_value = None
    with pytest.raises(epic.EpicLaunchError, match="安装清单"):
        launch_env.flow.start()
    epic.os.startfile.assert_not_called()
    launch_env.click.assert_not_called()


def test_game_appears_while_waiting_for_launcher(launch_env):
    env = launch_env
    env.game.get_window_handle.side_effect = lambda: 99 if env.clock.now >= 1 else 0
    env.launcher.get_window_handle.return_value = None
    assert env.flow.start()
    env.capture.assert_not_called()


@pytest.mark.parametrize("button", ["开始游戏", "開始遊戲", "ゲーム開始", "게임 실행", "Start Game", "Launch Game", "Play"])
def test_hoyoplay_background_ocr_fallback_click_then_game(launch_env, button):
    env = launch_env
    box = env.recognize.return_value[0][0]
    env.recognize.return_value = [(box, (button, 0.99))]
    assert env.flow.start()
    # HoYoPlay 窗口归属按清单中的安装目录核对，且全程不切前台。
    epic.EpicLauncherController.assert_called_once_with(INSTALL_ROOT, env.game.logger)
    env.launcher.set_foreground_window_with_retry.assert_not_called()
    env.capture.assert_called_once_with(42, crop=epic.EpicGameLauncher.BUTTON_REGION)
    # 后台向验证后的窗口句柄投递点击坐标（客户区原点 + 裁剪偏移 + OCR 框中心）。
    env.click.assert_called_once_with(42, 770, 805)


@pytest.mark.parametrize("button", ["开始游戏", "Start Game", "Play"])
def test_hoyoplay_uia_primary_path_skips_screenshot_and_ocr(launch_env, button):
    env = launch_env
    env.uia_client.snapshot_elements.return_value = [
        LauncherElement(
            control_type="Button",
            name=button,
            rect=(820, 800, 1020, 860),
            is_enabled=True,
            default_action="press",
            has_direct_action=True,
        ),
    ]
    assert env.flow.start()
    env.launcher.set_foreground_window_with_retry.assert_not_called()
    env.capture.assert_not_called()
    env.recognize.assert_not_called()
    env.click.assert_called_once_with(42, 920, 830)


def test_hoyoplay_uia_falls_back_to_default_action_if_post_message_fails(launch_env):
    env = launch_env
    env.uia_client.snapshot_elements.return_value = [
        LauncherElement(
            control_type="Button",
            name="Start Game",
            rect=(820, 800, 1020, 860),
            is_enabled=True,
            default_action="press",
            has_direct_action=True,
        ),
    ]
    env.win32_api.post_click_screen.side_effect = lambda *_: False
    env.uia_client.do_default_action_for_match.side_effect = lambda *_: env.state.update(clicked=True, running=True) or True
    assert env.flow.start()
    env.uia_client.do_default_action_for_match.assert_called_once()


@pytest.mark.parametrize("stage", ["等待启动器", "识别按钮", "等待游戏"])
def test_stage_timeout_and_no_repeat_or_fallback(launch_env, stage):
    env = launch_env
    if stage == "等待启动器":
        env.launcher.get_window_handle.return_value = None
    elif stage == "识别按钮":
        env.recognize.return_value = []
    else:
        env.win32_api.post_click_screen.side_effect = lambda *_: True
    with pytest.raises(epic.EpicLaunchError, match=stage):
        env.flow.start()
    assert env.clock.now < 5
    assert env.win32_api.post_click_screen.call_count == (1 if stage == "等待游戏" else 0)
    local.os.system.assert_not_called()
    local.subprocess.Popen.assert_not_called()
    env.launcher.stop_game.assert_not_called()


def test_system_protocol_failure(launch_env):
    epic.os.startfile.side_effect = OSError("protocol not registered")
    with pytest.raises(epic.EpicLaunchError, match="打开协议.*protocol not registered"):
        launch_env.flow.start()
    launch_env.click.assert_not_called()
    local.os.system.assert_not_called()


def test_ambiguous_window_stops_flow_without_fallback(launch_env):
    launch_env.launcher.get_window_handle.side_effect = epic.EpicLaunchError("窗口归属：多个匹配")
    with pytest.raises(epic.EpicLaunchError, match="多个匹配"):
        launch_env.flow.start()
    launch_env.click.assert_not_called()
    local.os.system.assert_not_called()


def test_window_ready_before_button_is_ready(launch_env):
    env = launch_env
    env.recognize.side_effect = [[], env.recognize.return_value]
    assert env.flow.start()
    assert env.capture.call_count == 2
    env.click.assert_called_once()


def test_game_appears_during_ocr_skips_click(launch_env):
    env = launch_env
    result = env.recognize.return_value
    env.recognize.side_effect = lambda _: env.state.update(running=True) or result
    assert env.flow.start()
    env.click.assert_not_called()


def test_window_moves_during_recognition_does_not_click(launch_env, monkeypatch):
    env = launch_env
    origins = [(100, 200), (150, 200)] * 10
    it = iter(origins)
    monkeypatch.setattr(epic.win32gui, "ClientToScreen", lambda *_: next(it))
    with pytest.raises(epic.EpicLaunchError, match="识别按钮"):
        env.flow.start()
    env.click.assert_not_called()


def test_capture_failure_is_bounded(launch_env):
    launch_env.capture.return_value = None
    with pytest.raises(epic.EpicLaunchError, match="识别按钮"):
        launch_env.flow.start()
    launch_env.click.assert_not_called()


def test_pause_discards_old_ocr_and_excludes_pause_from_timeout(launch_env, monkeypatch):
    env = launch_env
    paused = {"value": False, "done": False}
    original_result = env.recognize.return_value

    def recognize(_):
        if not paused["done"]:
            paused.update(value=True, done=True)
        return original_result

    def checkpoint():
        if paused["value"]:
            assert env.click.call_count == 0
            env.clock.now += 100
            paused["value"] = False

    env.recognize.side_effect = recognize
    monkeypatch.setattr(epic.pause_ctl, "checkpoint", checkpoint)
    monkeypatch.setattr(epic.pause_ctl, "is_paused", lambda: paused["value"])
    assert env.flow.start()
    assert env.capture.call_count == 2
    env.click.assert_called_once()


@pytest.fixture
def window_env(monkeypatch):
    # 保留真实 LauncherController 枚举与渠道归属判断，只模拟 Win32/psutil。
    windows = {10: r"C:\Other\HYP.exe", 42: INSTALL_ROOT + r"\1.0.0\HYP.exe"}
    monkeypatch.setattr(epic.win32gui, "EnumWindows", lambda callback, result: [callback(hwnd, result) for hwnd in windows])
    monkeypatch.setattr(epic.win32gui, "IsWindowVisible", lambda _: True)
    monkeypatch.setattr(epic.win32gui, "GetWindowText", lambda _: "HoYoPlay")
    monkeypatch.setattr(epic.win32process, "GetWindowThreadProcessId", lambda hwnd: (1, hwnd))
    monkeypatch.setattr(epic.psutil, "Process", lambda pid: SimpleNamespace(exe=lambda: windows[pid]))
    return windows


@pytest.mark.parametrize("title", ["HoYoPlay", "Honkai Star Rail"])
def test_window_selected_by_epic_installation(window_env, monkeypatch, title):
    monkeypatch.setattr(epic.win32gui, "GetWindowText", lambda _: title)
    assert epic.EpicLauncherController(INSTALL_ROOT, Mock()).get_window_handle() == 42


@pytest.mark.parametrize("title", ["HoYoPlay", "Honkai Star Rail"])
def test_same_title_from_another_installation_is_not_selected(window_env, monkeypatch, title):
    monkeypatch.setattr(epic.win32gui, "GetWindowText", lambda _: title)
    del window_env[42]
    assert epic.EpicLauncherController(INSTALL_ROOT, Mock()).get_window_handle() is None


@pytest.mark.parametrize("second_title", ["HoYoPlay", "Honkai Star Rail"])
def test_ambiguous_hoyoplay_windows(window_env, monkeypatch, second_title):
    window_env[43] = INSTALL_ROOT + r"\1.0.1\HYP.exe"
    monkeypatch.setattr(epic.win32gui, "GetWindowText", lambda hwnd: second_title if hwnd == 43 else "HoYoPlay")
    with pytest.raises(epic.EpicLaunchError, match="多个匹配"):
        epic.EpicLauncherController(INSTALL_ROOT, Mock()).get_window_handle()


def test_unconfirmed_installation_does_not_click(window_env):
    with pytest.raises(epic.EpicLaunchError, match="安装记录"):
        epic.EpicLauncherController(None, Mock()).get_window_handle()


def test_unreadable_window_process_fails_closed(window_env, monkeypatch):
    monkeypatch.setattr(epic.psutil, "Process", Mock(side_effect=psutil.AccessDenied()))
    with pytest.raises(epic.EpicLaunchError, match="进程路径"):
        epic.EpicLauncherController(INSTALL_ROOT, Mock()).get_window_handle()


def _write_manifest(directory, name, **item):
    (directory / f"{name}.item").write_text(json.dumps(item), encoding="utf-8")


@pytest.mark.parametrize("main_game_name", ["StarRailApp", ""])
def test_manifest_installation_matching(tmp_path, monkeypatch, main_game_name):
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path))
    manifests = tmp_path / "Epic/EpicGamesLauncher/Data/Manifests"
    manifests.mkdir(parents=True)
    _write_manifest(manifests, "starrail", InstallLocation=INSTALL_ROOT, AppName="StarRailApp",
                    MainGameAppName=main_game_name, CatalogNamespace="starrail-namespace",
                    CatalogItemId="starrail-item")
    # DLC 与游戏共用安装目录，不能被当作第二个安装记录。
    _write_manifest(manifests, "dlc", InstallLocation=INSTALL_ROOT, AppName="StarRailDlc",
                    MainGameAppName="StarRailApp", CatalogNamespace="starrail-namespace",
                    CatalogItemId="dlc-item")
    _write_manifest(manifests, "other", InstallLocation=INSTALL_ROOT + "Other", AppName="OtherApp")
    _write_manifest(manifests, "no_app_name", InstallLocation=INSTALL_ROOT)
    (manifests / "broken.item").write_text("{", encoding="utf-8")
    assert epic.find_epic_install(GAME_PATH) == (INSTALL_ROOT.lower(), LAUNCH_ID)
    _write_manifest(manifests, "overlap", InstallLocation=INSTALL_ROOT + r"\games", AppName="OverlapApp")
    with pytest.raises(epic.EpicLaunchError, match="多个 Epic 安装记录"):
        epic.find_epic_install(GAME_PATH)


def test_manifest_without_catalog_ids_uses_app_name(tmp_path, monkeypatch):
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path))
    manifests = tmp_path / "Epic/EpicGamesLauncher/Data/Manifests"
    manifests.mkdir(parents=True)
    _write_manifest(manifests, "legacy", InstallLocation=INSTALL_ROOT, AppName="StarRailApp")
    assert epic.find_epic_install(GAME_PATH) == (INSTALL_ROOT.lower(), "StarRailApp")


def test_missing_manifest_directory(tmp_path, monkeypatch):
    monkeypatch.setenv("PROGRAMDATA", str(tmp_path))
    assert epic.find_epic_install(GAME_PATH) is None


def test_local_default_and_reload(monkeypatch):
    from module.automation.windows_input import WindowsInputApi
    from module.config.config import Config
    config = Config.__new__(Config)
    config.config = dict(script_path="", game_path=GAME_PATH, game_process_name="StarRail", game_title_name="Star Rail")
    controller = local.LocalGameController(config, Mock())
    monkeypatch.setattr(controller, "get_window_handle", lambda: 0)
    monkeypatch.setattr(WindowsInputApi, "process_running", Mock(return_value=False))
    monkeypatch.setattr(local.os.path, "exists", lambda _: True)
    monkeypatch.setattr(local.os, "system", Mock(return_value=0))
    monkeypatch.setattr(epic.os, "startfile", Mock())
    assert controller.launch_method == "direct"
    assert controller.start_game_process()
    assert GAME_PATH in local.os.system.call_args.args[0]
    epic.os.startfile.assert_not_called()
    config.config["game_launch_method"] = "epic"
    controller.reload_config(config)
    monkeypatch.setattr(epic, "EpicGameLauncher", Mock(return_value=Mock(start=Mock(side_effect=epic.EpicLaunchError("test")))))
    local.os.system.reset_mock()
    with pytest.raises(epic.EpicLaunchError):
        controller.start_game_process()
    local.os.system.assert_not_called()


def test_existing_game_reused_before_path_or_protocol(monkeypatch):
    controller = local.LocalGameController.__new__(local.LocalGameController)
    controller.logger = Mock()
    controller.game_path = "missing"
    controller.launch_method = "epic"
    monkeypatch.setattr(controller, "get_window_handle", lambda: 99)
    monkeypatch.setattr(epic.os, "startfile", Mock())
    assert controller.start_game_process()
    epic.os.startfile.assert_not_called()
