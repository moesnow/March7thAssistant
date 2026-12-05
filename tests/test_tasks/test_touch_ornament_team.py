import sys
from types import MethodType, SimpleNamespace
from unittest.mock import Mock

from PIL import Image
import pytest

from module.automation import automation
from module.automation.input_base import begin_input_dispatch
from module.screen.screen import Screen
from tasks.base import list_drag
from tasks.touch import ornament, power
from utils.pause import RunStopRequested, pause_ctl


class TeamScene:
    """用真实的元素定位、坐标换算、拖动和页面等待运行选队回退。"""

    def __init__(self, slots, fault=None):
        self.slots = slots
        self.fault = fault
        self.now = 0.0
        self.page = "challenge"
        self.offset = 0
        self.ready_at = 0
        self.pending_team_at = float("inf")
        self.stopped = False
        self.resetting = False
        self.empty_prompt = False
        self.events = []
        self.queries = []
        self.fixed_clicks = []
        self.reset_drags = 0
        self.captures = 0
        self.fault_used = False
        self.auto = object.__new__(automation.Automation)
        self.auto.logger = Mock()
        self.auto._last_screenshot_at = None
        self.auto._is_debug_enabled = lambda: False
        self.auto.take_screenshot = self.capture
        self.auto.perform_ocr = self.read
        self.auto.find_image_and_count = self.count_empty_slots
        self.auto.mouse_click = self.click
        self.auto.mouse_drag = self.drag
        self.auto.find_text_element = self.find_text

    def sleep(self, seconds):
        self.now += seconds

    def check_stop(self):
        if self.stopped:
            raise RunStopRequested()

    def capture(self, crop=(0, 0, 1, 1), *_args):
        self.check_stop()
        self.now += 0.05
        self.captures += 1
        if self.now >= self.pending_team_at:
            self.slots = 0
        shade = 30 + self.offset * 30
        if self.fault == "unstable-top" and self.resetting:
            shade = 240 if self.captures % 2 else 0
        self.crop = crop
        self.auto.screenshot_pos = (int(crop[0] * 1280), int(crop[1] * 720),
                                    max(1, int(crop[2] * 1280)), max(1, int(crop[3] * 720)))
        self.auto.screenshot = Image.new("RGB", self.auto.screenshot_pos[2:], (shade,) * 3)
        self.auto.screenshot_scale_factor = 1
        self.auto._last_screenshot_at = self.now
        return self.auto.screenshot, self.auto.screenshot_pos, 1

    def read(self):
        if self.fault == "name-ocr-error" and self.crop == ornament.TEAM_NAMES and not self.fault_used:
            self.fault_used = True
            raise RuntimeError("队名 OCR 临时失败")
        texts = []
        if self.page in ("characters", "presets"):
            texts.append(("预设编队", 318, 47))
        if self.page == "presets":
            # 所有队伍均已改名，既没有「队伍5」也没有「队伍1」。
            texts.append((f"自定义编队{self.offset + 1}", 40, 103))
        if self.page == "challenge":
            texts.append(("开始挑战", 1065, 645))
            if self.empty_prompt:
                texts.append(("请配置出战队伍", 500, 450))
        if self.fault == "late-panel" and self.now < self.ready_at:
            texts = []
        left, top, width, height = self.auto.screenshot_pos
        self.auto.ocr_result = [
            ([(x - left, y - top), (x + 75 - left, y - top),
              (x + 75 - left, y + 18 - top), (x - left, y + 18 - top)], (text, 1.0))
            for text, x, y in texts if left <= x < left + width and top <= y < top + height
        ]

    def find_text(self, target, *args, **kwargs):
        self.queries.append(target)
        return automation.Automation.find_text_element(self.auto, target, *args, **kwargs)

    def count_empty_slots(self, *_args):
        assert self.page == "challenge", "必须退出编队面板后才能检查出战角色槽"
        self.events.append("check-empty")
        if self.fault == "missed-empty-read" and not self.fault_used:
            self.fault_used = True
            return None
        return self.slots

    def click(self, x, y):
        self.check_stop()
        if not begin_input_dispatch(self.now):
            return False
        self.events.append(("click", x, y))
        if x > 1200 and y < 50:
            self.page = "challenge"
            self.ready_at = self.now + 0.8
        elif 520 < x < 580 and 490 < y < 540:
            self.page = "characters"
            self.ready_at = self.now + (0.6 if self.fault == "late-panel" else 0)
        elif self.page == "characters" and 300 < x < 400 and y < 80:
            self.page = "presets"
        elif self.page == "presets" and 40 <= x <= 456 and 98 <= y <= 122:
            self.fixed_clicks.append((x, y, self.offset))
            if self.fault == "missing-receipt":
                self.pending_team_at = self.now + 0.7
                return False
            if self.fault == "missed-first-click" and len(self.fixed_clicks) == 1:
                return False
            if self.fault == "unavailable-team":
                return False
            self.slots = 0
            self.empty_prompt = False
        elif self.page == "challenge" and x > 900 and y > 600:
            self.events.append("start")
            self.empty_prompt = self.slots == 4
        return True

    def drag(self, _x1, y1, _x2, y2, *_args):
        self.check_stop()
        if not begin_input_dispatch(self.now):
            return False
        self.resetting = y2 > y1
        self.events.append("reset" if self.resetting else "search")
        if self.resetting:
            self.reset_drags += 1
            if self.fault == "stop-during-reset":
                self.stopped = True
            if self.fault == "timeout-during-reset":
                self.now += 100
            if self.fault == "missed-drag" and self.reset_drags == 1:
                return True
        self.offset = max(0, self.offset - 1) if self.resetting else min(6, self.offset + 1)
        return True


def prepare_scene(monkeypatch, slots, fault=None, module=ornament):
    scene = TeamScene(slots, fault)
    clock = SimpleNamespace(monotonic=lambda: scene.now, sleep=scene.sleep)
    for owner in (module, automation, list_drag):
        monkeypatch.setattr(owner, "time", clock)
    monkeypatch.setattr(sys.modules[Screen.__module__], "time", clock)
    monkeypatch.setattr(pause_ctl, "check_stop", scene.check_stop)
    monkeypatch.setattr(pause_ctl, "checkpoint", scene.check_stop)
    config = SimpleNamespace(instance_team_enable=True, borrow_enable=False,
                             use_reserved_trailblaze_power=False, use_fuel=False)
    nav = SimpleNamespace(
        logger=Mock(), wait_screen_change_time=0, get_name=lambda name: name,
        check_screen=lambda _name: scene.page == "challenge" and scene.now >= scene.ready_at,
        change_to=Mock(),
    )

    def unavailable(*_args):
        raise power.PowerError("未返回饰品提取挑战页")

    nav.log_and_raise = unavailable
    nav.wait_for_screen_change = MethodType(Screen.wait_for_screen_change, nav)
    monkeypatch.setattr(module, "auto", scene.auto)
    monkeypatch.setattr(module, "cfg", config)
    monkeypatch.setattr(module, "screen", nav)
    monkeypatch.setattr(power, "auto", scene.auto)
    monkeypatch.setattr(module.Instance, "get_target_team", Mock(return_value=5))
    monkeypatch.setattr(module, "read_immersifier_stock", Mock(return_value=1))
    monkeypatch.setattr(module, "_engage_boss", lambda: scene.events.append("arena"))
    for name in ("_select_category", "_enter_instance", "_set_challenge_waves"):
        monkeypatch.setattr(power, name, Mock())
    monkeypatch.setattr(power, "read_power", Mock(return_value=0))
    monkeypatch.setattr(power, "_wait_battle", lambda **_: scene.events.append("settled"))
    monkeypatch.setattr(power, "_exit_result", Mock(return_value="main"))
    return scene


@pytest.mark.parametrize("slots", [0, 1, 2, 3, 4])
@pytest.mark.parametrize("fault", [None, "name-ocr-error", "late-panel"])
def test_renamed_ornament_teams_keep_existing_characters_or_select_first(monkeypatch, slots, fault):
    scene = prepare_scene(monkeypatch, slots, fault)
    assert list(ornament.run_instance("浴火钢心", 1, 1, False, None)) == [1]
    assert scene.events.count("settled") == 1
    assert bool(scene.fixed_clicks) == (slots == 4)
    assert all(abs(x - 248) <= 1 and abs(y - 110) <= 1 and offset == 0
               for x, y, offset in scene.fixed_clicks), scene.fixed_clicks
    assert "队伍1" not in scene.queries
    assert scene.events.index("check-empty") < scene.events.index("start")


@pytest.mark.parametrize("fault", ["missed-drag", "missing-receipt", "missed-first-click", "missed-empty-read"])
def test_empty_ornament_team_recovers_local_input_failures(monkeypatch, fault):
    scene = prepare_scene(monkeypatch, 4, fault)
    assert list(ornament.run_instance("浴火钢心", 1, 1, False, None)) == [1]
    assert scene.events.count("settled") == 1
    assert len(scene.fixed_clicks) == (2 if fault == "missed-first-click" else 1)
    assert all(offset == 0 for _, _, offset in scene.fixed_clicks)
    assert "队伍1" not in scene.queries


@pytest.mark.parametrize("fault,message", [
    ("unavailable-team", "无法为饰品提取配置队伍 1"),
    ("timeout-during-reset", "选队超时"),
])
def test_unavailable_ornament_fallback_ends_without_recording_a_victory(monkeypatch, fault, message):
    scene = prepare_scene(monkeypatch, 4, fault)
    with pytest.raises(power.PowerError, match=message):
        list(ornament.run_instance("浴火钢心", 1, 1, False, None))
    assert "settled" not in scene.events
    assert len(scene.fixed_clicks) <= 2
    if fault != "unavailable-team":
        assert not scene.fixed_clicks
        assert "start" not in scene.events


def test_touch_ornament_unconfirmed_top_warns_and_continues(monkeypatch):
    scene = prepare_scene(monkeypatch, 4, "unstable-top")
    logger = Mock()
    monkeypatch.setattr(ornament, "log", logger)
    assert list(ornament.run_instance("浴火钢心", 1, 1, False, None)) == [1]
    assert len(scene.fixed_clicks) == 1 and scene.events.count("settled") == 1
    assert any("按已到顶继续" in item.args[0] for item in logger.warning.call_args_list)


def test_ornament_stop_during_list_reset_sends_no_more_input(monkeypatch):
    scene = prepare_scene(monkeypatch, 4, "stop-during-reset")
    with pytest.raises(RunStopRequested):
        list(ornament.run_instance("浴火钢心", 1, 1, False, None))
    assert scene.events[-1] == "reset"
    assert not scene.fixed_clicks
    assert "start" not in scene.events


def test_ornament_deadline_during_fixed_target_lookup_prevents_the_click(monkeypatch):
    scene = prepare_scene(monkeypatch, 4)
    find = scene.auto.find_element

    def late_find(target, kind, *args, **kwargs):
        result = find(target, kind, *args, **kwargs)
        if kind == "crop" and target == ornament.FIRST_TEAM:
            scene.now += 100
        return result

    monkeypatch.setattr(scene.auto, "find_element", late_find)
    with pytest.raises(power.PowerError, match="选队超时"):
        list(ornament.run_instance("浴火钢心", 1, 1, False, None))
    assert not scene.fixed_clicks
    assert "start" not in scene.events
