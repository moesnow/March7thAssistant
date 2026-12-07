"""界面图导航回归测试：esc 落点会随入口不同而变（#1218）。

游戏里按 esc 是“返回上一级”，返回栈取决于当初是怎么进来的：

- 从 手机菜单 -> 星际和平指南 -> 生存索引，栈是 主界面 / 手机菜单 / 生存索引，
  所以 生存索引 按 esc 回 手机菜单；
- 但从 生存索引 点击副本的“进入/跳转”到达队伍界面后，返回栈是
  主界面 / 生存索引 / 队伍（手机菜单不在栈里）：队伍 按 esc 回 生存索引、
  生存索引 按 esc 直接回 主界面，跳过了手机菜单。

`assets/config/screens.json` 只能描述常态落点（guide3 -esc-> menu），于是第二条
路径下 change_to() 一直等不到 手机菜单，重试预算耗尽后抛“无法切换到指定游戏
界面”，背包遗器已满时的自动分解就此中断。

本用例用真实 screens.json + 模拟返回栈驱动真实 Screen.change_to()，
不依赖游戏窗口与截图。
"""
import importlib.util
import sys
import time
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest

from module.automation import input_base

ROOT = Path(__file__).resolve().parents[2]
SCREENS_CONFIG = ROOT / "assets" / "config" / "screens.json"

# 从副本队伍界面出发（跳转进入）：返回栈里没有手机菜单，且首次 esc 被浮层吞掉
JUMP_ENTRY_STACK = ["main", "guide3", "configure_team"]
# 从手机菜单进入生存索引：返回栈正常
MENU_ENTRY_STACK = ["main", "menu", "guide3"]


def _stub(name, **members):
    module = ModuleType(name)
    for key, value in members.items():
        setattr(module, key, value)
    return module


class _FakeGame:
    """只实现本用例涉及的返回栈规则（取自 #1218 的复现步骤）。"""

    def __init__(self, back_stack, swallowed_presses=0):
        self.stack = list(back_stack)  # 栈顶即当前界面
        self.swallowed_presses = swallowed_presses
        self.esc_transitions = []

    @property
    def state(self):
        return self.stack[-1]

    def press_esc(self):
        if self.swallowed_presses > 0:
            # 遗器已满提示浮层会吞掉第一次 esc（实测要按两次才能退回上一级）
            self.swallowed_presses -= 1
            return
        before = self.state
        if before == "main":
            self.stack.append("menu")  # 主界面按 esc 是打开手机菜单
        elif len(self.stack) > 1:
            self.stack.pop()
        self.esc_transitions.append((before, self.state))

    def click(self, path):
        if self.state == "menu" and path.endswith("/bag.png"):
            self.stack.append("bag")
        elif self.state == "bag" and path.endswith("/bag_relicset.png"):
            self.stack.append("bag_relicset")
        else:
            return False
        return True


class _FakeAuto:
    """按当前模拟界面回答识别请求，供 Screen 的图片匹配调用。"""

    def __init__(self, screen_map, game):
        self.screen_map = screen_map
        self.game = game
        self.ocr_result = []

    def take_screenshot(self):
        pass

    def perform_ocr(self):
        self.ocr_result = []

    def press_key(self, key, *args, **kwargs):
        self.game.press_esc()

    def click_element(self, target, find_type=None, threshold=None, *args, **kwargs):
        if find_type == "image" and isinstance(target, str):
            return self.game.click(target)
        return False

    def _screen_of(self, image_path):
        for screen_id, definition in self.screen_map.items():
            paths = definition["image_path"]
            if not isinstance(paths, (list, tuple)):
                paths = [paths]
            if image_path in paths:
                return screen_id
        return None

    def find_element(self, image_path, find_type=None, threshold=None, **kwargs):
        if not isinstance(image_path, str):
            return None
        if self._screen_of(image_path) != self.game.state:
            return None
        return 1.0 if find_type == "image_threshold" else True


class _InputInterrupted(RuntimeError):
    pass


class _GameWindowLost(RuntimeError):
    pass


def _load_screen_module(auto):
    """加载真实的 Screen 类，只替换掉依赖游戏环境的 module.automation。"""
    stubs = {
        "module.automation": _stub("module.automation", auto=auto),
        "module.automation.input_base": input_base,
        "module.automation.background_input": _stub(
            "module.automation.background_input",
            InputInterrupted=_InputInterrupted, GameWindowLost=_GameWindowLost),
    }
    spec = importlib.util.spec_from_file_location(
        "screen_under_test", ROOT / "module" / "screen" / "screen.py"
    )
    module = importlib.util.module_from_spec(spec)
    with patch.dict(sys.modules, stubs):
        spec.loader.exec_module(module)
    return module


def _build_screen(monkeypatch, back_stack, swallowed_presses=0):
    game = _FakeGame(back_stack, swallowed_presses)
    # wait_for_screen_change 每次超时要等 10 秒，测试里不需要真的等
    monkeypatch.setattr(time, "sleep", lambda *args, **kwargs: None)

    module = _load_screen_module(MagicMock())
    screen = module.Screen.__new__(module.Screen)
    screen.__init__(SCREENS_CONFIG, MagicMock())

    module.auto = _FakeAuto(screen.screen_map, game)
    return screen, game


def test_relic_bag_navigation_recovers_jump_entry_back_stack(monkeypatch):
    """#1218：跳转进入副本队伍界面后，仍应从队伍界面走到遗器背包。"""
    screen, game = _build_screen(monkeypatch, JUMP_ENTRY_STACK, swallowed_presses=1)

    screen.change_to("bag_relicset")

    assert game.state == "bag_relicset"


def test_relic_bag_navigation_keeps_menu_entry_untouched(monkeypatch):
    """常态路径（手机菜单进入生存索引）不该多按 esc：超时补救只在超时才生效。"""
    screen, game = _build_screen(monkeypatch, MENU_ENTRY_STACK)

    screen.change_to("bag_relicset")

    assert game.state == "bag_relicset"
    assert game.esc_transitions == [("guide3", "menu")]




@pytest.mark.parametrize("initial_screen", ["unknown", "guide3"])
def test_navigation_disables_autotry_on_initial_recognition_and_retry(monkeypatch, initial_screen):
    screen, game = _build_screen(monkeypatch, ["main", initial_screen])

    if initial_screen == "guide3":
        original = screen.perform_operations

        def transition(operations):
            original(operations)
            game.stack.append("unknown")

        monkeypatch.setattr(screen, "perform_operations", transition)
        monkeypatch.setattr(screen, "get_timeout_operations", lambda *_: [])

    with pytest.raises(RuntimeError, match="无法识别当前游戏界面"):
        screen.change_to("bag_relicset", autotry=False)

    assert game.state == "unknown"
    # 从指南出发时，只有作为已识别路线的一次 Esc。
    assert game.esc_transitions == ([("guide3", "main")] if initial_screen == "guide3" else [])


def test_background_window_errors_are_not_swallowed_as_unmatched(monkeypatch):
    """后台模式下窗口持续不可用或游戏已退出：界面识别不能把它当作“未匹配”吞掉后反复重试。"""
    screen, _game = _build_screen(monkeypatch, MENU_ENTRY_STACK)
    auto = type(screen).__init__.__globals__["auto"]  # _build_screen 注入的替身
    for error in (_InputInterrupted("游戏窗口已最小化（已等待 60 秒）"), _GameWindowLost("游戏进程已退出")):
        auto.find_element = MagicMock(side_effect=error)
        with pytest.raises(type(error)):
            screen.check_screen("guide3")
        auto.find_element.assert_called_once()
    # 执行界面操作时，需要用户处理的后台中断（例如锁屏无法移动光标）同样向上报告
    auto.find_element = MagicMock(side_effect=_InputInterrupted("无法读写系统光标"))
    with pytest.raises(_InputInterrupted):
        screen.perform_operations(["auto.find_element('x', 'image')"])


@pytest.mark.parametrize("expires_at", ["first_read", "last_sleep", "recovery_read"])
def test_screen_wait_does_not_recover_or_recurse_after_outer_deadline(monkeypatch, expires_at):
    module = _load_screen_module(MagicMock())
    screen = module.Screen.__new__(module.Screen)
    screen.__init__(SCREENS_CONFIG, MagicMock())
    now = 0.0
    reads = 0

    def sleep(seconds):
        nonlocal now
        now += seconds

    def check(_target):
        nonlocal now, reads
        reads += 1
        if expires_at == "first_read" or (expires_at == "recovery_read" and reads == 21):
            now += 11
        return False

    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: now, sleep=sleep))
    monkeypatch.setattr(module, "raise_if_cloud_floating_ball", MagicMock())
    screen.check_screen = MagicMock(side_effect=check)
    screen.perform_operations = MagicMock()
    screen.change_to = MagicMock()
    on_timeout = MagicMock()
    with input_base.limit_input_deadline(10.25 if expires_at == "recovery_read" else 10):
        with pytest.raises(RuntimeError, match="无法切换到指定游戏界面"):
            screen.wait_for_screen_change("guide3", timeout_operations=["补救输入"], on_timeout=on_timeout)
    assert screen.perform_operations.call_count == int(expires_at == "recovery_read")
    screen.change_to.assert_not_called()
    on_timeout.assert_not_called()
    assert reads == {"first_read": 1, "last_sleep": 20, "recovery_read": 21}[expires_at]


@pytest.mark.parametrize("matched", [False, True])
@pytest.mark.parametrize("deadline", [None, 0])
def test_screen_wait_supports_clock_without_monotonic_and_accepts_matched_screen(monkeypatch, matched, deadline):
    module = _load_screen_module(MagicMock())
    screen = module.Screen.__new__(module.Screen)
    screen.__init__(SCREENS_CONFIG, MagicMock())
    monotonic = MagicMock(return_value=1)
    sleep = MagicMock()
    monkeypatch.setattr(module, "time", SimpleNamespace(sleep=sleep))
    monkeypatch.setattr(module, "_real_monotonic", monotonic)
    monkeypatch.setattr(module, "raise_if_cloud_floating_ball", MagicMock())
    screen.check_screen = MagicMock(return_value=matched)
    screen.perform_operations = MagicMock()
    screen.change_to = MagicMock()
    with input_base.limit_input_deadline(deadline):
        if matched:
            screen.wait_for_screen_change("guide3", max_recursion=0)
        else:
            with pytest.raises(RuntimeError):
                screen.wait_for_screen_change("guide3", max_recursion=0)
    if matched or deadline is None:
        monotonic.assert_not_called()
    else:
        screen.check_screen.assert_called_once()
        sleep.assert_not_called()
    screen.perform_operations.assert_not_called()
    screen.change_to.assert_not_called()


INSTANCE_PAGES = [
    ("calyx", "回忆之蕾·拟造花萼（金）", "挑战"),
    ("calyx", "存护之蕾·拟造花萼（赤）", "挑战"),
    ("stagnant_shadow", "职司之形·凝滞虚影", "挑战"),
    ("cavern", "弦歌之径·侵蚀隧洞", "挑战"),
    ("echo", "铁骸的锈冢·历战余响", "挑战"),
    ("ornament", "浴火钢心", "开始挑战"),
]


@pytest.mark.parametrize(("page", "header", "button"), INSTANCE_PAGES)
@pytest.mark.parametrize("failure", [None, "wrong-instance", "category-only", "missing-title", "wrong-button"])
def test_touch_instance_checks_title_and_challenge_on_one_frame(monkeypatch, page, header, button, failure):
    from PIL import Image, ImageDraw
    from module.ocr import ocr

    auto = MagicMock()
    module = _load_screen_module(auto)
    monkeypatch.setattr(module, "cfg", SimpleNamespace(ui_profile="touch_720", control_backend="adb"))
    screen = module.Screen.__new__(module.Screen)
    screen.__init__(ROOT / "assets/touch_720/screens.json", MagicMock())

    frame = Image.new("RGB", (1280, 720))
    draw = ImageDraw.Draw(frame)
    header_rect = (503, 74, 888, 114) if page == "ornament" else (802, 70, 1233, 116)
    draw.rectangle(header_rect, fill="gold")
    draw.rectangle((920, 630, 1240, 685), fill="white")
    if failure == "wrong-instance":
        header = "弦歌之径·侵蚀隧洞" if page == "echo" else "铁骸的锈冢·历战余响"
    elif failure == "category-only":
        header = screen.get_name(page)
    elif failure == "missing-title":
        header = ""
    elif failure == "wrong-button":
        button = "退出关卡"

    def capture():
        auto.screenshot = frame
        return frame, (0, 0, 1280, 720), 1

    def find_element(*args, take_screenshot=True, **kwargs):
        if take_screenshot:
            auto.take_screenshot()
        return None

    def read_text(pixels):
        color = tuple(pixels[len(pixels) // 2, len(pixels[0]) // 2])
        assert color in ((255, 215, 0), (255, 255, 255))
        text = header if color == (255, 215, 0) else button
        return [(None, (text, 1.0))]

    auto.take_screenshot.side_effect = capture
    auto.find_element.side_effect = find_element
    monkeypatch.setattr(ocr, "recognize_multi_lines", read_text)

    assert screen.check_screen(page) is (failure is None)
    assert screen.current_screen == (page if failure is None else None)
    auto.take_screenshot.assert_called_once()


@pytest.mark.parametrize(("page", "header", "button"), INSTANCE_PAGES)
def test_touch_instance_recovers_from_missing_icon_after_failed_task(monkeypatch, page, header, button):
    from PIL import Image, ImageDraw
    from module.ocr import ocr
    from tasks.base import task_steps

    auto = MagicMock()
    module = _load_screen_module(auto)
    monkeypatch.setattr(module, "cfg", SimpleNamespace(ui_profile="touch_720", control_backend="adb"))
    screen = module.Screen.__new__(module.Screen)
    screen.__init__(ROOT / "assets/touch_720/screens.json", MagicMock())
    monkeypatch.setattr(task_steps, "screen", screen)
    monkeypatch.setattr(time, "sleep", lambda *_: None)

    frame = Image.new("RGB", (1280, 720))
    draw = ImageDraw.Draw(frame)
    header_rect = (503, 74, 888, 114) if page == "ornament" else (802, 70, 1233, 116)
    draw.rectangle(header_rect, fill="gold")
    draw.rectangle((920, 630, 1240, 685), fill="white")

    def read_text(pixels):
        gold = tuple(pixels[len(pixels) // 2, len(pixels[0]) // 2]) == (255, 215, 0)
        return [(None, (header if gold else button, 1.0))]

    state = page
    closes = []

    def find_element(path, kind, *args, **kwargs):
        if state == "main" and path.endswith("/main.png"):
            return 1.0 if kind == "image_threshold" else True
        if state == "guide3" and path.endswith("/guide3.png"):
            return 1.0 if kind == "image_threshold" else True
        return None

    def click_close(target, kind):
        nonlocal state
        assert kind == "crop"
        assert target == (1848 / 1920, 55 / 1080, 0, 0)
        closes.append(state)
        state = {page: "guide3", "guide3": "main"}[state]
        return True

    def capture():
        auto.screenshot = frame.copy()
        if state == "main":
            with Image.open(ROOT / "assets/touch_720/images/screen/main.png") as icon:
                auto.screenshot.paste(icon, (20, 48))
        return auto.screenshot, (0, 0, 1280, 720), 1

    auto.screenshot = frame
    auto.take_screenshot.side_effect = capture
    auto.find_element.side_effect = find_element
    auto.click_element.side_effect = click_close
    monkeypatch.setattr(ocr, "recognize_multi_lines", read_text)
    next_task = MagicMock(return_value=True)

    assert not task_steps.run_steps([(header, lambda: False), ("下一项", next_task)])
    next_task.assert_called_once_with()
    assert screen.current_screen == state == "main"
    assert closes == [page, "guide3"]


@pytest.mark.parametrize("values, expected", [
    ({}, "p"), ({"hotkey_message": "p"}, "p"),
    ({"hotkey_message": "k"}, "k"), ({"hotkey_message": "f6"}, "f6"),
])
def test_message_navigation_uses_configured_key(monkeypatch, values, expected):
    """真实界面图与导航读取短信按键；旧配置缺键时仍使用 P。"""
    screen, game = _build_screen(monkeypatch, ["main"])
    namespace = type(screen).__init__.__globals__
    namespace["cfg"] = SimpleNamespace(get_game_hotkey=values.get)

    def press_key(key):
        assert key == expected
        game.stack.append("incoming_message")

    namespace["auto"].press_key = MagicMock(side_effect=press_key)
    screen.change_to("incoming_message")

    namespace["auto"].press_key.assert_called_once_with(expected)
    assert screen.current_screen == game.state == "incoming_message"


@pytest.mark.parametrize(("target", "config_key"), [
    ("map", "hotkey_map"),
    ("stellar_warp", "hotkey_warp"),
    ("incoming_message", "hotkey_message"),
])
def test_navigation_dispatches_detected_game_hotkey(monkeypatch, target, config_key):
    from module.config import game_hotkeys
    from module.config.config import Config

    screen, game = _build_screen(monkeypatch, ["main"])
    namespace = type(screen).__init__.__globals__
    config = Config.__new__(Config)
    config.config = {config_key: "k"}
    monkeypatch.setattr(game_hotkeys, "detect_game_hotkeys", MagicMock(return_value={config_key: "space"}))
    namespace["cfg"] = config
    namespace["auto"].press_key = MagicMock(side_effect=lambda _key: game.stack.append(target))

    screen.change_to(target)

    namespace["auto"].press_key.assert_called_once_with("space")
    assert screen.current_screen == game.state == target
    assert config.get_value(config_key) == "k"


@pytest.mark.skipif(sys.platform != "win32", reason="本地输入仅限 Windows")
@pytest.mark.parametrize("mode", ["foreground", "background"])
def test_message_key_reaches_selected_local_input_backend(monkeypatch, mode):
    """保留统一输入入口：前后台均接收自定义按键，不向真实游戏发送输入。"""
    from module.automation.automation import Automation
    from module.game.local import LocalGameController

    controller = object.__new__(LocalGameController)
    controller.logger = MagicMock()
    controller.window_name, controller.process_name = "game", "StarRail"
    controller._config = SimpleNamespace(get_value={
        "local_control_mode": mode, "background_mouse_protection": False,
    }.get)
    handler = controller.get_input_handler()
    monkeypatch.setattr(handler, "press_key", MagicMock())
    monkeypatch.setattr(
        "module.automation.automation.get_game_controller",
        lambda: SimpleNamespace(get_input_handler=lambda: handler),
    )
    auto = object.__new__(Automation)
    auto._init_input()
    try:
        screen, _ = _build_screen(monkeypatch, ["main"])
        namespace = type(screen).__init__.__globals__
        namespace["cfg"] = SimpleNamespace(get_game_hotkey={"hotkey_message": "k"}.get)
        namespace["auto"] = auto
        screen.perform_operations(screen.get_operations("main", "incoming_message"))
        handler.press_key.assert_called_once_with("k")
    finally:
        auto.close_input()
