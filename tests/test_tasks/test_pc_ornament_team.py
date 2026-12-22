from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image
import pytest

from module.automation import automation
from module.automation.input_base import begin_input_dispatch
from tasks.base import list_drag
from tasks.power import instance
from tasks.power.policy import ORNAMENT, PowerError, SupportDemand
from utils.pause import RunStopRequested, pause_ctl


class OrnamentScene:
    """PC 饰品提取，实际执行元素定位、角色槽判断和输入回退。"""

    def __init__(self, slots, fault=None):
        self.slots = slots
        self.fault = fault
        self.now = 0.0
        self.page = "challenge"
        self.offset = 0
        self.resetting = False
        self.stopped = False
        self.fault_used = False
        self.close_at = float("inf")
        self.download_at = float("inf")
        self.events = []
        self.queries = []
        self.fixed_clicks = []
        self.reset_drags = 0
        self.captures = 0
        self.auto = object.__new__(automation.Automation)
        self.auto.logger = Mock()
        self.auto._last_screenshot_at = None
        self.auto._is_debug_enabled = lambda: False
        self.auto.take_screenshot = self.capture
        self.auto.perform_ocr = self.read
        self.auto.find_text_element = self.find_text
        self.auto.find_image_and_count = self.count_slots
        self.auto.mouse_click = self.click
        self.auto.mouse_drag = self.drag
        self.auto.press_key = self.key

    def sleep(self, seconds):
        self.now += seconds

    def check_stop(self):
        if self.stopped:
            raise RunStopRequested()

    def capture(self, crop=(0, 0, 1, 1), *_args):
        self.check_stop()
        self.now += 0.05
        self.captures += 1
        if self.now >= self.close_at:
            self.page = "challenge"
            self.close_at = float("inf")
        if self.now >= self.download_at:
            self.slots = 0
        shade = 30 + self.offset * 30
        if self.fault == "unstable-top" and self.resetting:
            shade = 240 if self.captures % 2 else 0
        self.crop = crop
        left, top, width, height = (round(crop[0]*1920), round(crop[1]*1080),
                                    max(1, round(crop[2]*1920)), max(1, round(crop[3]*1080)))
        self.auto.screenshot = Image.new("RGB", (width, height), (shade,) * 3)
        self.auto.screenshot_pos = (left, top, width, height)
        self.auto.screenshot_scale_factor = 1
        self.auto._last_screenshot_at = self.now
        return self.auto.screenshot, self.auto.screenshot_pos, 1

    def read(self):
        if self.fault == "name-ocr-error" and self.page == "presets" and self.crop[1] > 0.1 and not self.fault_used:
            self.fault_used = True
            raise RuntimeError("队名 OCR 临时失败")
        labels = []
        if self.page in ("characters", "presets"):
            labels += [("角色列表", 125, 77), ("预设编队", 386, 77)]
        if self.page == "presets":
            labels.append((f"自定义队名{self.offset + 1}", 45, 145))
        # 角色面板打开时右下按钮仍然可见，不能仅凭它判断已退出面板。
        if self.page != "battle":
            labels.append(("开始挑战", 1630, 970))
        left, top, width, height = self.auto.screenshot_pos
        self.auto.ocr_result = [
            ([(x-left, y-top), (x+100-left, y-top), (x+100-left, y+26-top), (x-left, y+26-top)], (text, 1.0))
            for text, x, y in labels if left <= x < left+width and top <= y < top+height
        ]

    def find_text(self, target, *args, **kwargs):
        self.queries.append(target)
        return automation.Automation.find_text_element(self.auto, target, *args, **kwargs)

    def count_slots(self, *_args):
        assert self.page == "challenge", "须确认角色面板已关闭后再判断当前队伍"
        self.events.append("check-empty")
        if self.fault == "empty-read-miss" and not self.fault_used:
            self.fault_used = True
            return None
        # 旧区域漏掉第四槽，只有第四位有角色时会误报三个空槽。
        return min(3, self.slots) if self.auto.screenshot.width < 300 else self.slots

    def click(self, x, y):
        self.check_stop()
        if not begin_input_dispatch(self.now):
            return False
        self.events.append(("click", x, y))
        if 620 < x < 700 and 780 < y < 850:
            self.page = "characters"
        elif self.page == "characters" and 350 < x < 500 and y < 110:
            self.page = "presets"
        elif self.page == "presets" and abs(x-372) <= 1 and abs(y-165) <= 1:
            self.fixed_clicks.append((x, y, self.offset))
            assert self.offset == 0 or self.fault == "unstable-top", "固定选择第一队前须先尝试回到列表顶部"
            if self.fault == "missing-receipt":
                self.download_at = self.now + 0.9
                return False
            if self.fault == "missed-click" and len(self.fixed_clicks) == 1:
                return False
            if self.fault == "unavailable-team":
                return False
            self.slots = 0
        elif self.page == "challenge" and x > 1400 and y > 940:
            self.events.append("start")
            if self.slots != 4:
                self.page = "battle"
        return True

    def key(self, key, **_kwargs):
        self.check_stop()
        if not begin_input_dispatch(self.now):
            return False
        assert key == "esc"
        self.events.append("esc")
        if self.fault == "late-close":
            self.close_at = self.now + 0.9
        elif self.fault == "missed-close" and self.events.count("esc") == 1:
            return False
        else:
            self.page = "challenge"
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
        self.offset = max(0, self.offset-1) if self.resetting else min(6, self.offset+1)
        return True


def prepare_scene(monkeypatch, slots, fault=None, module=instance, team_enabled=True):
    scene = OrnamentScene(slots, fault)
    clock = SimpleNamespace(monotonic=lambda: scene.now, sleep=scene.sleep)
    for owner in (module, automation, list_drag):
        monkeypatch.setattr(owner, "time", clock)
    monkeypatch.setattr("utils.wait.time", clock)
    monkeypatch.setattr(pause_ctl, "check_stop", scene.check_stop)
    monkeypatch.setattr(pause_ctl, "checkpoint", scene.check_stop)
    monkeypatch.setattr(module, "auto", scene.auto)
    monkeypatch.setattr(module, "cfg", SimpleNamespace(instance_team_enable=team_enabled, borrow_enable=False))
    monkeypatch.setattr(module.Instance, "get_target_team", Mock(return_value=6))

    def arena():
        if scene.slots == 4:
            raise PowerError("未进入饰品提取首领场地")
        scene.events.append("arena")

    monkeypatch.setattr(module.Instance, "_engage_ornament_boss", arena)
    return scene


def start(module=instance):
    return module.Instance.start_instance(ORNAMENT, "浴火钢心", SupportDemand(), practice=False, world_team=False)


@pytest.mark.parametrize("slots", range(5))
@pytest.mark.parametrize("team_enabled", [False, True])
def test_pc_ornament_keeps_any_existing_character_and_only_fills_an_empty_team(monkeypatch, slots, team_enabled):
    scene = prepare_scene(monkeypatch, slots, team_enabled=team_enabled)
    assert start() is False
    assert scene.events.count("start") == 1 and scene.events.count("arena") == 1
    assert bool(scene.fixed_clicks) == (slots == 4)
    assert "队伍1" not in scene.queries


@pytest.mark.parametrize("fault", ["name-ocr-error", "empty-read-miss", "late-close", "missed-close",
                                  "missing-receipt", "missed-click", "missed-drag"])
def test_pc_ornament_recovers_local_recognition_and_input_failures(monkeypatch, fault):
    scene = prepare_scene(monkeypatch, 4, fault)
    assert start() is False
    assert scene.events.count("start") == 1 and scene.events.count("arena") == 1
    assert len(scene.fixed_clicks) == (2 if fault == "missed-click" else 1)
    assert all(offset == 0 for _, _, offset in scene.fixed_clicks)
    assert "队伍1" not in scene.queries
    if fault == "late-close":
        assert scene.events.count("esc") == 2  # 配置队伍查找及第一队回退各退出一次。


def test_pc_ornament_unconfirmed_top_warns_and_continues(monkeypatch):
    scene = prepare_scene(monkeypatch, 4, "unstable-top")
    logger = Mock()
    monkeypatch.setattr(instance, "log", logger)
    assert start() is False
    assert len(scene.fixed_clicks) == 1 and scene.events.count("start") == 1
    assert any("按已到顶继续" in item.args[0] for item in logger.warning.call_args_list)
    assert not any("列表已回到顶部" in item.args[0] for item in logger.info.call_args_list)


@pytest.mark.parametrize("fault,message", [("unavailable-team", "未能按固定位置配置第一队"),
                                          ("timeout-during-reset", "选队超时")])
def test_pc_ornament_unavailable_fallback_does_not_start(monkeypatch, fault, message):
    scene = prepare_scene(monkeypatch, 4, fault)
    with pytest.raises(PowerError, match=message):
        start()
    assert "start" not in scene.events and "arena" not in scene.events
    assert len(scene.fixed_clicks) <= 2


def test_pc_ornament_stop_during_reset_sends_no_more_input(monkeypatch):
    scene = prepare_scene(monkeypatch, 4, "stop-during-reset")
    with pytest.raises(RunStopRequested):
        start()
    assert scene.events[-1] == "reset"
    assert not scene.fixed_clicks and "start" not in scene.events


def test_pc_ornament_deadline_during_fixed_position_lookup_prevents_input(monkeypatch):
    scene = prepare_scene(monkeypatch, 4)
    find = scene.auto.find_element

    def slow_find(target, kind, *args, **kwargs):
        coordinates = find(target, kind, *args, **kwargs)
        if kind == "crop" and target == instance.ORNAMENT_FIRST_TEAM:
            scene.now += 100
        return coordinates

    monkeypatch.setattr(scene.auto, "find_element", slow_find)
    with pytest.raises(PowerError, match="选队超时"):
        start()
    assert not scene.fixed_clicks and "start" not in scene.events
