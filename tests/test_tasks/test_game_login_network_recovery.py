"""从真实启动入口经过界面识别、模板匹配和本地输入，模拟登录网络异常。"""
import importlib
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image
import pytest

from utils.pause import RunStopRequested

pytest.importorskip("win32gui")


ROOT = Path(__file__).resolve().parents[2]
NETWORK = "./assets/images/zh_CN/exception/login_network_error.png"
CONFIRM = "./assets/images/zh_CN/base/confirm.png"


class Scene:
    def __init__(self):
        self.now = 0.0
        self.state = "network"
        self.running = True
        self.events = []
        self.pending = []
        self.repeat_error = False
        self.confirm_delay = 0.5
        self.title = "click_enter"
        self.stop = False
        self.capture_faults = 0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        while self.pending and self.pending[0][0] <= self.now:
            _, self.state = self.pending.pop(0)

    def checkpoint(self):
        if self.stop:
            raise RunStopRequested()

    def capture(self, *args, **kwargs):
        if self.capture_faults:
            self.capture_faults -= 1
            raise RuntimeError("模拟首帧暂不可用")
        image = Image.new("RGB", (1920, 1080), (35, 35, 45))
        targets = {
            "network": [(NETWORK, (585, 492)), (CONFIRM, (913, 657))],
            "other_dialog": [(CONFIRM, (913, 657))],
            "click_enter": [("./assets/images/screen/click_enter.png", (850, 950))],
            "start_game": [("./assets/images/screen/start_game.png", (850, 900))],
            "main": [("./assets/images/screen/main.png", (1750, 50))],
        }
        for path, point in targets.get(self.state, []):
            with Image.open(ROOT / path) as template:
                image.paste(template.convert("RGB"), point)
        return image, (0, 0, 1920, 1080), 1

    def click(self, *point):
        # 启动器保留的无坐标点击落在原来的进入按钮处，不代替弹窗确认。
        if not point:
            return
        if self.state == "network" and 913 <= point[0] <= 1004 and 657 <= point[1] <= 686:
            self.events.append(("confirm", self.now))
            self.pending.append((self.now + self.confirm_delay, self.title))
        elif self.state in ("click_enter", "start_game"):
            self.events.append(("enter", self.now))
            self.state = "loading"
            next_state = "network" if self.repeat_error or len(self.events) == 1 else "main"
            self.pending.append((self.now + 0.5, next_state))
        else:
            self.events.append(("unexpected_click", self.now, self.state, point))


@pytest.fixture
def startup(monkeypatch):
    import tasks.game as game
    from module.automation.automation import Automation
    from module.automation.local_input import LocalInput
    from module.screen.screen import Screen

    automation = importlib.import_module("module.automation.automation")
    screenshot = importlib.import_module("module.automation.screenshot")
    screen_module = importlib.import_module("module.screen.screen")
    local_input = importlib.import_module("module.automation.local_input")
    pause = importlib.import_module("utils.pause")
    scene = Scene()
    scene.retrying = []
    def progress(**fields):
        if "login_network_retrying" in fields:
            scene.retrying.append(fields["login_network_retrying"])

    monkeypatch.setattr("utils.runs.publish_progress", progress)
    pause_ctl = SimpleNamespace(checkpoint=scene.checkpoint, check_stop=scene.checkpoint)
    config = SimpleNamespace(
        control_backend="local", ui_profile="pc_1080", start_game_timeout=0.5,
        auto_set_resolution_enable=False, auto_battle_detect_enable=False,
        auto_lower_graphics_enable=False, game_optimization_enable=False,
        auto_set_game_path_enable=False, update_via_launcher=False,
    )
    monkeypatch.setattr(game, "cfg", config)
    monkeypatch.setattr(automation, "cfg", config)
    monkeypatch.setattr(screen_module, "cfg", config)
    for module in (game, automation, local_input, pause):
        monkeypatch.setattr(module, "pause_ctl", pause_ctl)
    monkeypatch.setattr(game, "time", scene)
    monkeypatch.setattr(local_input, "time", scene)
    monkeypatch.setattr(automation, "time", scene)
    monkeypatch.setattr(screen_module, "time", scene)
    monkeypatch.setattr(local_input.pyautogui, "click", scene.click)
    monkeypatch.setattr(local_input.pyautogui, "press", lambda key: scene.events.append((key, scene.now)))
    monkeypatch.setattr(local_input.pyautogui, "keyDown", lambda key: scene.events.append((key, scene.now)))
    monkeypatch.setattr(local_input.pyautogui, "keyUp", lambda key: None)
    monkeypatch.setattr(local_input.pyautogui, "mouseDown", lambda: None)
    monkeypatch.setattr(local_input.pyautogui, "mouseUp", lambda: None)
    monkeypatch.setattr(screenshot.Screenshot, "take_screenshot", scene.capture)

    auto = object.__new__(Automation)
    auto.window_title = "startup-test"
    auto.logger = Mock()
    auto.img_cache = {}
    auto.input_handler = LocalInput(auto.logger)
    auto.mouse_click = auto.input_handler.mouse_click
    auto.press_key = auto.input_handler.press_key
    auto.press_mouse = auto.input_handler.press_mouse
    auto._is_debug_enabled = lambda: False
    auto.find_text_element = lambda *args, **kwargs: (None, None)
    screen = object.__new__(Screen)
    screen.__init__(logger=Mock())
    screen.screen_map = {key: definition for key, definition in screen.screen_map.items()
                         if key in ("main", "click_enter", "start_game")}
    screen._warn_overlay_monitor_text_if_needed = lambda: None
    screen.dismiss_story_recap = lambda **kwargs: False
    monkeypatch.setattr(screen_module, "auto", auto)
    monkeypatch.setattr(game, "auto", auto)
    monkeypatch.setattr(game, "screen", screen)
    monkeypatch.setattr(game, "log", Mock())
    monkeypatch.setattr(game, "game_login_switch", lambda _: None)
    monkeypatch.setattr(game, "begin_temporary_graphics", Mock())
    monkeypatch.setattr(game, "restore_temporary_graphics", Mock())
    monkeypatch.setattr(game, "process_session_id", lambda: 1)
    controller = Mock(launch_method="direct", launched_new_process=True, process_name="StarRail.exe")
    controller.switch_to_game.side_effect = lambda **kwargs: scene.running
    controller.is_game_running.side_effect = lambda: scene.running

    def start_process():
        scene.running = True
        scene.state = "click_enter"
        return True

    controller.start_game_process.side_effect = start_process
    monkeypatch.setattr(game, "StarRailController", Mock(return_value=controller))
    windows = Mock()
    windows.return_value.process_running.side_effect = lambda *args, **kwargs: scene.running
    monkeypatch.setattr(game, "WindowsInputApi", windows)
    # 保留真实 wait_until，使用与各输入层相同的模拟时钟。
    monkeypatch.setitem(game.wait_until.__globals__, "time", scene)
    return SimpleNamespace(game=game, scene=scene, auto=auto, controller=controller, config=config)


@pytest.mark.parametrize("entry", ["new_process", "takeover", "task_callback"])
def test_network_error_after_enter_resumes_to_main(startup, entry):
    game, scene = startup.game, startup.scene
    if entry == "new_process":
        scene.running = False
        startup.config.start_game_timeout = 1
    callback = (lambda: "main" if scene.state == "main" else False) if entry == "task_callback" else None

    game.start_game(screen_ready=callback)

    assert scene.state == "main"
    assert scene.retrying == [True, False]
    assert [event[0] for event in scene.events] == (["enter", "confirm", "enter"] if entry == "new_process" else ["confirm", "enter"])
    startup.controller.stop_game.assert_not_called()


@pytest.mark.parametrize("fault", ["screenshot", "dialog_match", "confirm_match", "receipt_after_send"])
def test_local_faults_keep_progress_and_recover(startup, monkeypatch, fault):
    scene, auto = startup.scene, startup.auto
    if fault == "screenshot":
        scene.capture_faults = 1
    original = auto.find_image_element
    fired = False

    def find(target, *args, **kwargs):
        nonlocal fired
        if not fired and ((fault == "dialog_match" and target == NETWORK) or (fault == "confirm_match" and target == CONFIRM)):
            fired = True
            return None, None, None
        return original(target, *args, **kwargs)

    monkeypatch.setattr(auto, "find_image_element", find)
    click = auto.click_element_with_pos

    def late_receipt(*args, **kwargs):
        nonlocal fired
        result = click(*args, **kwargs)
        if fault == "receipt_after_send" and not fired:
            fired = True
            raise RuntimeError("确认已发出，但输入回执丢失")
        return result

    monkeypatch.setattr(auto, "click_element_with_pos", late_receipt)
    startup.game.start_game(screen_ready=lambda: "main" if scene.state == "main" else False)

    assert scene.state == "main"
    assert [event[0] for event in scene.events] == ["confirm", "enter"]
    startup.controller.stop_game.assert_not_called()


def test_delayed_confirmation_waits_for_transition(startup):
    scene = startup.scene
    scene.confirm_delay = 2.8
    scene.title = "start_game"

    startup.game.start_game()

    assert scene.state == "main"
    assert [event[0] for event in scene.events] == ["confirm", "enter"]
    assert scene.events[1][1] - scene.events[0][1] >= 3


def test_repeated_network_errors_use_one_bounded_input_budget(startup):
    scene = startup.scene
    scene.repeat_error = True

    with pytest.raises(startup.game.GameStartupUnavailable, match="登录网络异常多次重试"):
        startup.game.start_game()

    assert scene.retrying == [True, False]
    assert [event[0] for event in scene.events] == ["confirm", "enter"] * 3
    assert all(later[1] - earlier[1] >= 3 for earlier, later in zip(scene.events, scene.events[1:]))
    startup.controller.stop_game.assert_not_called()


def test_unrelated_confirmation_is_not_clicked(startup):
    startup.scene.state = "other_dialog"
    with pytest.raises(startup.game.GameStartupUnavailable):
        startup.game.start_game(screen_ready=lambda: False)
    assert startup.scene.events == []
    assert startup.scene.retrying == []


@pytest.mark.parametrize("fault", ["find_deadline", "input_deadline", "stop"])
def test_no_input_after_deadline_or_stop_during_confirmation(startup, monkeypatch, fault):
    scene, auto = startup.scene, startup.auto
    if fault == "input_deadline":
        calculate = auto.calculate_click_position

        def late_position(*args, **kwargs):
            scene.sleep(30)
            return calculate(*args, **kwargs)

        monkeypatch.setattr(auto, "calculate_click_position", late_position)
    else:
        original = auto.find_image_element

        def find(target, *args, **kwargs):
            result = original(target, *args, **kwargs)
            if target == CONFIRM:
                if fault == "stop":
                    scene.stop = True
                else:
                    scene.sleep(30)
            return result

        monkeypatch.setattr(auto, "find_image_element", find)
    error = RunStopRequested if fault == "stop" else startup.game.GameStartupUnavailable
    with pytest.raises(error):
        startup.game.start_game()
    assert scene.events == []
    assert scene.retrying == []
    startup.controller.stop_game.assert_not_called()


def test_loading_after_confirmation_ends_at_startup_deadline(startup):
    scene = startup.scene
    scene.confirm_delay = 60
    startup.config.start_game_timeout = 0.1
    with pytest.raises(startup.game.GameStartupUnavailable, match="登录网络异常后等待进入游戏超时"):
        startup.game.start_game()
    assert all(event[1] < 6 for event in scene.events)
    assert len(scene.events) <= 2
    startup.controller.stop_game.assert_not_called()
