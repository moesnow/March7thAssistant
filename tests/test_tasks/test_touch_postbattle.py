"""真实任务、导航、识别及 ADB 输入入口的战后恢复与双教学回归。"""
import importlib
import json
from pathlib import Path
from threading import RLock
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np
from PIL import Image
import pytest

from module.automation import automation
from module.automation.adb_input import AdbInput
from module.automation.input_base import input_deadline, limit_input_deadline
from module.game.adb import AdbGameController
from module.screen.screen import Screen
from tasks.base import task_steps
from tasks.touch import power, rewards
from utils.pause import RunStopRequested, pause_guard


ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "tests/fixtures/touch_postbattle"
OCR = json.loads((FIXTURES / "ocr.json").read_text(encoding="utf-8"))
FULL = (0, 0, 1, 1)


class PostbattleGame:
    def __init__(self, fault="none", *, drops=1, returned="echo"):
        self.fault, self.drops, self.returned = fault, drops, returned
        self.now = 100.0
        self.page = "result"
        self.snapshot = self.page
        self.inputs, self.frames, self.events = [], [], []
        self.pending = []
        self.stopped = self.fired = False
        self.started = 0
        self.tutorial_reads = 0
        self.logger = Mock()
        self.error = power.AdbError("frame_timeout", "故障注入：无新帧")
        self.tutorial_after = "battle"
        self.second_delay = 2.0
        self.victory_at = None

    def checkpoint(self):
        if self.stopped:
            raise RunStopRequested()

    def settle(self):
        while self.pending and self.pending[0][0] <= self.now:
            _, self.page = self.pending.pop(0)
            self.events.append((self.now, self.page))
        if self.victory_at is not None and self.now >= self.victory_at and self.page == "battle":
            self.page = "result"

    def sleep(self, seconds):
        assert seconds >= 0
        self.now += seconds
        self.settle()

    def later(self, seconds, page):
        self.pending.append((self.now + seconds, page))
        self.pending.sort()

    def capture(self, crop=FULL, *_args, **_kwargs):
        self.checkpoint()
        self.now += 0.05
        self.settle()
        self.frames.append((self.now, self.page, crop, automation._screenshot_retry_timeout.get(), input_deadline.get()))
        if self.page == "loading" and self.fault in ("frame", "frames-unavailable", "disconnected"):
            if self.fault == "disconnected":
                raise power.AdbError("disconnected", "设备已断开")
            self.now += automation._screenshot_retry_timeout.get()
            if self.fault == "frame" and not self.fired:
                self.fired = True
                self.later(0, "lightcone_reward")
            raise self.error
        if self.fault == "screenshot" and crop == FULL and not self.fired:
            self.fired = True
            raise RuntimeError("单帧截图失败")
        self.snapshot = self.page
        frame = Image.new("RGB", (1280, 720), (35, 40, 45))

        def paste(path, xy):
            with Image.open(ROOT / path) as image:
                frame.paste(image.convert("RGB"), xy)

        if self.page == "result":
            paste("assets/touch_720/images/power/victory.png", (530, 100))
        elif self.page == "lightcone_reward":
            paste("assets/touch_720/images/screen/lightcone_reward.png", (197, 319))
        elif self.page == "item_reward":
            paste("assets/touch_720/images/screen/item_reward.png", (607, 70))
        elif self.page in ("echo", "calyx", "cavern", "guide3", "main"):
            xy = (10, 40) if self.page == "main" else (100, 90) if self.page == "guide3" else (810, 90)
            paste(f"assets/touch_720/images/screen/{self.page}.png", xy)
        elif self.page in ("battle", "tutorial1", "tutorial2"):
            paste("assets/touch_720/images/power/pause.png", (1220, 27))
            if self.page.startswith("tutorial"):
                xy = (600, 15) if self.page == "tutorial1" else (640, 300)
                paste(f"tests/fixtures/touch_postbattle/{self.page}-{self.page}.png", xy)
        elif self.page == "defeat":
            paste("tests/fixtures/touch_postbattle/defeat-title.png", (503, 73))
            paste("tests/fixtures/touch_postbattle/defeat-continue.png", (480, 635))
        x, y, width, height = (round(value * size) for value, size in zip(crop, (1280, 720, 1280, 720)))
        self.auto.screenshot = frame.crop((x, y, x + width, y + height))
        self.auto.screenshot_pos = (x, y, width, height)
        self.auto.screenshot_scale_factor = 1
        self.auto._last_screenshot_at = self.now - (16 if self.fault == "stale-popup" else 0)
        return self.auto.screenshot, self.auto.screenshot_pos, 1

    def recognize(self, pixels):
        shape = pixels.shape[:2]
        regions = {(169, 274): "title", (65, 320): "continue", (210, 450): "tutorial1", (260, 490): "tutorial2"}
        if self.snapshot in OCR and shape in regions:
            if self.snapshot == "defeat" and shape == (65, 320):
                if self.fault == "defeat-stale-persistent" or (self.fault == "defeat-stale-once" and not self.fired):
                    self.fired = True
                    self.now += 16
            if self.snapshot == "tutorial1" and shape == (210, 450):
                self.tutorial_reads += 1
                if self.tutorial_reads == 2:
                    if self.fault == "tutorial-stop-ocr":
                        self.stopped = True
                    elif self.fault == "tutorial-deadline-ocr":
                        self.now += 30
            return OCR[self.snapshot][regions[shape]]
        if self.snapshot == "result" and shape == (58, 717):
            if self.fault in ("stale-once", "stale-persistent", "deadline-ocr", "stop-ocr", "ocr"):
                if not self.fired or self.fault == "stale-persistent":
                    self.fired = True
                    if self.fault == "stop-ocr":
                        self.stopped = True
                    elif self.fault == "ocr":
                        raise RuntimeError("单帧 OCR 失败")
                    else:
                        self.now += 65 if self.fault == "deadline-ocr" else 16
            return [([[250, 8], [350, 8], [350, 35], [250, 35]], ("退出关卡", 1.0))]
        return []

    def dispatch(self, command, **params):
        assert command == "tap" and params["display_id"] == 87
        x, y = params["x"], params["y"]
        page = self.page
        self.inputs.append((self.now, page, x, y))
        if page == "result":
            assert 414 / 1920 * 1280 <= x <= 1489 / 1920 * 1280 and y > 600
            count = sum(name == "result" for _, name, *_ in self.inputs)
            if self.fault not in ("persistent", "false-persistent", "error-persistent") and not (self.fault == "ignored" and count == 1):
                if self.fault in ("frame", "frames-unavailable", "disconnected"):
                    self.page = "loading"
                elif self.fault == "unknown":
                    self.page = "unknown"
                elif self.fault == "delayed":
                    self.later(0.1, "echo")
                    self.later(0.65, "lightcone_reward")
                else:
                    delay = 3.2 if self.fault in ("late", "ack-error") else 0.1
                    self.later(delay, "lightcone_reward")
        elif page == "lightcone_reward":
            assert (x, y) == (1080, 360), "只能点光锥右侧空白"
            if self.fault not in ("persistent-popup", "stop-popup"):
                self.drops -= 1
                self.later(0.1, "lightcone_reward" if self.drops else self.returned)
        elif page == "item_reward":
            assert (x, y) == (640, 569)
            self.later(0.1, "echo")
        elif page in ("echo", "calyx", "cavern", "guide3"):
            assert (x, y) == (1232, 36)
            self.page = "main"
        elif page == "defeat":
            assert 480 <= x <= 800 and 635 <= y <= 700, "真实战败页优先点击底部继续提示"
            self.later(0.1, "main")
        elif page in ("tutorial1", "tutorial2"):
            assert (x, y) == (640, 360), "只在新帧确认教学后点中心"
            count = sum(name == page for _, name, *_ in self.inputs)
            if self.fault == "tutorial-persistent" or (self.fault == "tutorial-many" and count < (4 if page == "tutorial1" else 3)):
                pass
            elif page == "tutorial1":
                self.later(0.2, "gap")
                if self.fault != "no-second":
                    self.later(self.second_delay, "tutorial2")
            else:
                self.later(0.2, self.tutorial_after)
                self.victory_at = self.now + 4
        else:
            raise AssertionError(f"未知或过渡画面不允许点击：{page}")
        if self.fault in ("stop-click", "stop-popup"):
            self.stopped = True
        if self.fault in ("ack-error", "error-persistent") and page == "result":
            raise RuntimeError("点按已发送，回执异常")
        return {"delivered": self.fault not in ("late", "false-persistent"), "input_ns": 1}, b""

    def start(self, _kind, _name, waves, **_kwargs):
        self.started += 1
        self.page = "result"
        return waves, False


@pytest.fixture
def postbattle(monkeypatch):
    def build(fault="none", **kwargs):
        game = PostbattleGame(fault, **kwargs)
        clock = SimpleNamespace(monotonic=lambda: game.now, sleep=game.sleep)
        nav_module = importlib.import_module("module.screen.screen")
        adb_module = importlib.import_module("module.game.adb")
        config = SimpleNamespace(
            control_backend="adb", ui_profile="touch_720", power_enable=True, echo_of_war_enable=True,
            daily_enable=True, reward_enable=False, borrow_enable=False, instance_team_enable=False, build_target_enable=False,
            echo_of_war_start_day_of_week=1, instance_names={power.ECHO: "贪欢的月亮"},
            instance_names_challenge_count={power.ECHO: 3}, tp_before_instance=False,
            save_timestamp=Mock(), set_value=Mock(), power_plan=[], instance_type=power.ECHO,
            use_reserved_trailblaze_power=False, use_fuel=False,
        )
        game.cfg = config
        engine = object.__new__(automation.Automation)
        engine.logger, engine.img_cache = game.logger, {}
        engine._is_debug_enabled = lambda: False
        engine.take_screenshot = game.capture
        game.auto = engine
        original_match = engine.find_image_element
        matches = {}

        def match(target, *args):
            # 模拟器每个页面的像素固定，重复帧复用实际 OpenCV 匹配结果。
            key = (game.snapshot, engine.screenshot_pos, target, args)
            if key not in matches:
                matches[key] = original_match(target, *args)
            return matches[key]

        engine.find_image_element = match
        controller = object.__new__(AdbGameController)
        controller._lock = RLock()
        controller._pointer_down = False
        controller._failure = None
        controller._interactive = True
        controller._display_id, controller._tap_ms = 87, 50
        controller._frame_seq = controller._min_seq = 0
        controller._poll_events = lambda: None
        controller._display_available = lambda: True
        controller._call = game.dispatch
        engine.input_handler = AdbInput(controller)
        engine.mouse_click = pause_guard(engine.input_handler.mouse_click)
        manager = object.__new__(Screen)
        manager.__init__(ROOT / "assets/touch_720/screens.json", game.logger)
        manager.screen_map = {name: value for name, value in manager.screen_map.items()
                              if name in ("main", "echo", "calyx", "cavern", "guide3", "lightcone_reward", "item_reward")}
        game.screen = manager
        for module in (power, rewards, automation, nav_module, adb_module):
            monkeypatch.setattr(module, "time", clock)
        monkeypatch.setattr("utils.wait.time", clock)
        for module in (power, rewards, automation, nav_module):
            monkeypatch.setattr(module, "cfg", config)
        for module in (power, rewards, nav_module):
            monkeypatch.setattr(module, "auto", engine)
        for module in (power, rewards, task_steps):
            monkeypatch.setattr(module, "screen", manager)
        monkeypatch.setattr(power.ocr, "recognize_multi_lines", game.recognize)
        monkeypatch.setattr(power.pause_ctl, "checkpoint", game.checkpoint)
        monkeypatch.setattr(power.pause_ctl, "check_stop", game.checkpoint)
        monkeypatch.setattr(power, "game_option_enabled", lambda *_args: False)
        monkeypatch.setattr(power, "_select_category", Mock())
        monkeypatch.setattr(power, "_enter_instance", Mock())
        monkeypatch.setattr(power, "_start_challenge", game.start)
        monkeypatch.setattr(power, "read_power", Mock(return_value=90))
        monkeypatch.setattr(power, "_read_echo_rewards", Mock(return_value=3))
        monkeypatch.setattr(power, "_supplement", lambda value: value)
        monkeypatch.setattr(power, "save_reading", Mock())
        monkeypatch.setattr(power, "build_target_supported", lambda *_args, **_kwargs: False)
        monkeypatch.setattr(power, "echo_day_due", lambda *_args: True)
        monkeypatch.setattr(power, "log", game.logger)
        monkeypatch.setattr(rewards.daily, "support_demand", lambda **_kwargs: power.SupportDemand(False))
        monkeypatch.setattr(rewards.daily, "run", Mock(return_value=True))
        monkeypatch.setattr(task_steps, "save_error_screenshot", Mock())
        return game
    return build


def taps(game, page):
    return [at for at, name, *_ in game.inputs if name == page]


@pytest.mark.parametrize("fault", ["none", "delayed", "late", "ack-error", "ignored", "frame", "screenshot", "ocr", "stale-once"])
def test_routine_closes_lightcones_and_continues_daily_with_confirmed_budget(postbattle, monkeypatch, fault):
    game = postbattle(fault, drops=2)
    monkeypatch.setattr(power, "run", Mock(return_value=True))
    steps = []
    confirmed_popup_frames = []
    original_check = game.screen.check_screen

    def check(target, **kwargs):
        matched = original_check(target, **kwargs)
        if target == "lightcone_reward" and matched:
            confirmed_popup_frames.append(game.auto._last_screenshot_at)
        return matched

    game.screen.check_screen = check
    assert rewards.routine(on_step=lambda *event: steps.append(event)), (
        steps, game.inputs, game.logger.mock_calls[-8:])
    assert ("历战余响", "succeeded", None) in steps
    assert ("每日实训", "succeeded", None) in steps
    assert game.page == game.screen.current_screen == "main"
    assert game.started == 1
    assert len(taps(game, "result")) == (2 if fault == "ignored" else 1)
    assert len(taps(game, "lightcone_reward")) == 2
    assert len(confirmed_popup_frames) == len(set(confirmed_popup_frames)), "同一帧已确认的光锥无需重复识别"
    assert np.diff(taps(game, "lightcone_reward")).min() >= 2
    if fault == "ignored":
        assert np.diff(taps(game, "result")).min() >= 5
    power.read_power.assert_called_once()
    power._read_echo_rewards.assert_called_once()
    power.save_reading.assert_called_once_with(game.cfg, "overview_power", 0)
    game.cfg.save_timestamp.assert_called_once_with("echo_of_war_timestamp")
    rewards.daily.run.assert_called_once()
    exit_frames = [frame for frame in game.frames if frame[-1] is not None and frame[0] >= taps(game, "result")[0]]
    assert all(frame[-1] <= 160.1 and frame[-2] <= 5 for frame in exit_frames)


@pytest.mark.parametrize("entry", ["weekly", "run", "instance"])
@pytest.mark.parametrize("fault, message, count", [
    ("persistent", "胜利已结算，退出关卡后未回到", 3),
    ("stale-persistent", "胜利已结算，退出画面持续过期未能点击", 0),
    ("persistent-popup", "胜利已结算，光锥展示页未能关闭", 1),
    ("unknown", "胜利已结算，退出关卡后未回到", 1),
])
def test_exit_exhaustion_preserves_waves_power_and_echo_timestamp(postbattle, entry, fault, message, count):
    game = postbattle(fault)
    if entry == "weekly":
        assert power.run_weekly_echo() is False
    elif entry == "run":
        game.cfg.power_plan = [[power.ECHO, "贪欢的月亮", 3]]
        game.cfg.power_plan_keep = game.cfg.power_plan_continue = False
        assert power.run() is False
        game.cfg.set_value.assert_called_once_with("power_plan", [])
    else:
        confirmed = []
        with pytest.raises(power.PowerError, match=message):
            for waves in power._run_instance(power.ECHO, "贪欢的月亮", 3):
                confirmed.append(waves)
        assert confirmed == [3]
    if entry != "instance":
        assert any(message in args[0] for args, _ in game.logger.error.call_args_list)
    assert len(taps(game, "result")) == count
    assert len(taps(game, "lightcone_reward")) == (4 if fault == "persistent-popup" else 0)
    assert all(name in ("result", "lightcone_reward") for _, name, *_ in game.inputs)
    assert game.started == 1
    game.cfg.save_timestamp.assert_called_once_with("echo_of_war_timestamp")
    power.save_reading.assert_called_once_with(game.cfg, "overview_power", 0)
    power.read_power.assert_called_once()
    power._read_echo_rewards.assert_called_once()
    if count > 1:
        assert np.diff(taps(game, "result")).min() >= 5


def test_persistent_frame_timeout_keeps_the_original_error_and_settlement(postbattle):
    game = postbattle("frames-unavailable")
    with pytest.raises(power.AdbError) as caught:
        power.run_weekly_echo()
    assert caught.value is game.error
    assert 15 <= game.now - taps(game, "result")[0] < 23
    assert len(game.inputs) == 1
    game.cfg.save_timestamp.assert_called_once_with("echo_of_war_timestamp")
    power.save_reading.assert_called_once_with(game.cfg, "overview_power", 0)


def test_each_new_complete_frame_resets_the_continuous_frame_error_window(postbattle):
    game = postbattle()
    original = game.auto.take_screenshot
    reads = 0

    def capture(crop=FULL, *args, **kwargs):
        nonlocal reads
        if crop == FULL:
            reads += 1
            if reads in (1, 2, 4, 5):
                game.now += 5
                raise game.error
            game.page = "unknown" if reads == 3 else "echo"
        return original(crop, *args, **kwargs)

    game.auto.take_screenshot = capture
    assert power._exit_result("echo") == "echo"
    assert game.now > 120
    assert not game.inputs


def test_fast_persistent_stale_exit_frames_are_throttled_without_clicks(postbattle):
    game = postbattle("stale-popup")
    started = game.now
    with pytest.raises(power.PowerError, match="退出画面持续过期未能点击"):
        power._exit_result("echo")
    frames = [at for at, _, crop, *_ in game.frames if crop == FULL]
    assert 1 < len(frames) <= power.EXIT_RESULT_TIMEOUT / 0.5
    assert np.diff(frames).min() >= 0.5
    assert game.now - started == pytest.approx(power.EXIT_RESULT_TIMEOUT)
    assert not game.inputs


@pytest.mark.parametrize("fault", ["stop-ocr", "stop-click", "deadline-ocr", "disconnected"])
def test_result_stop_or_internal_deadline_never_dispatches_an_extra_input(postbattle, fault):
    game = postbattle(fault)
    if fault.startswith("stop"):
        with pytest.raises(RunStopRequested):
            power._exit_result("echo")
    elif fault == "disconnected":
        with pytest.raises(power.AdbError, match="设备已断开"):
            power._exit_result("echo")
    else:
        with pytest.raises(power.PowerError, match="胜利已结算.*退出待核对"):
            power._exit_result("echo")
    assert len(game.inputs) == int(fault in ("stop-click", "disconnected"))


@pytest.mark.parametrize("returned", ["echo", "main", "item_reward"])
def test_common_navigation_closes_delayed_and_consecutive_lightcones(postbattle, returned):
    game = postbattle(drops=2, returned=returned)
    game.page = "echo"
    game.screen.current_screen = "echo"
    game.later(0.5, "lightcone_reward")
    game.sleep(0.6)
    reachable = game.screen.can_change_from("lightcone_reward", "main")
    game.screen.change_to("main")
    assert reachable
    assert game.page == game.screen.current_screen == "main"
    assert len(taps(game, "lightcone_reward")) == 2
    assert np.diff(taps(game, "lightcone_reward")).min() >= 2
    assert len(taps(game, "item_reward")) == int(returned == "item_reward")


@pytest.mark.parametrize("fault, count", [("persistent-popup", 4), ("stale-popup", 0), ("stop-popup", 1)])
def test_common_popup_closure_is_bounded_and_checks_freshness_and_stop(postbattle, fault, count):
    game = postbattle(fault)
    game.page = "lightcone_reward"
    if fault == "stop-popup":
        with pytest.raises(RunStopRequested):
            game.screen.change_to("main")
    else:
        with pytest.raises(RuntimeError, match="无法关闭光锥展示"):
            game.screen.change_to("main")
        game.logger.error.assert_any_call("光锥展示未能关闭，无法继续导航")
    assert len(taps(game, "lightcone_reward")) == count


@pytest.mark.parametrize("stage", ["recognition", "dispatch"])
def test_common_lightcone_close_rechecks_the_deadline_after_internal_work(postbattle, stage):
    game = postbattle()
    game.page = "lightcone_reward"
    if stage == "recognition":
        original = game.screen._find_screen_image

        def match(*args, **kwargs):
            value = original(*args, **kwargs)
            game.now += 20
            return value

        game.screen._find_screen_image = match
    else:
        def available():
            game.now += 20
            return True

        game.auto.input_handler._controller._display_available = available
    assert game.screen.close_lightcone_reward() is False
    assert not game.inputs


def test_unknown_page_never_receives_a_blank_click(postbattle):
    game = postbattle()
    game.page = "unknown"
    assert game.screen.close_lightcone_reward() is False
    assert not game.inputs
    with pytest.raises(power.PowerError, match="胜利已结算.*退出待核对"):
        power._exit_result("echo")
    assert not game.inputs


def test_exit_respects_an_outer_deadline_even_during_popup_closure(postbattle):
    game = postbattle("persistent-popup")
    with limit_input_deadline(103):
        with pytest.raises(power.PowerError, match="光锥展示页未能关闭"):
            power._exit_result("echo")
    assert game.now == 103
    assert all(at < 103 for at, *_ in game.inputs)
    assert len(taps(game, "lightcone_reward")) <= 2


@pytest.mark.parametrize("fault", ["false-persistent", "error-persistent"])
def test_missing_or_exceptional_exit_receipts_still_obey_cooldown_and_three_attempts(postbattle, fault):
    game = postbattle(fault)
    with pytest.raises(power.PowerError, match="胜利已结算.*退出待核对"):
        power._exit_result("echo")
    assert len(taps(game, "result")) == 3
    assert np.diff(taps(game, "result")).min() >= 5
    assert all(name == "result" for _, name, *_ in game.inputs)


@pytest.mark.parametrize("popup, limit", [("lightcone_reward", 4), ("item_reward", 3)])
def test_popup_budget_also_works_with_a_backend_without_dispatch_reporting(postbattle, popup, limit):
    game = postbattle("persistent-popup")
    game.page = popup
    game.auto.input_handler.reports_dispatch = False
    if popup == "item_reward":
        original = game.dispatch

        def dispatch(command, **params):
            if game.page == "item_reward":
                game.inputs.append((game.now, game.page, params["x"], params["y"]))
                return {"delivered": False}, b""
            return original(command, **params)

        game.auto.input_handler._controller._call = dispatch
    close = game.screen.close_lightcone_reward if popup == "lightcone_reward" else game.screen.close_item_reward
    assert close() is False
    assert len(taps(game, popup)) == limit
    assert np.diff(taps(game, popup)).min() >= 2


@pytest.mark.parametrize("text, matched", [("光锥", True), ("光锥名称", False), ("获得光锥", False)])
def test_lightcone_template_and_exact_text_fallback_share_the_registered_region(postbattle, monkeypatch, text, matched):
    game = postbattle()
    game.page = "lightcone_reward"
    with Image.open(ROOT / "assets/touch_720/images/screen/lightcone_reward.png") as template:
        assert template.size == (102, 22)
    assert game.screen.check_screen("lightcone_reward")
    monkeypatch.setattr(game.screen, "_find_screen_image", Mock(return_value=None))
    monkeypatch.setattr(power.ocr, "recognize_multi_lines", lambda _: [(None, (text, 1))])
    assert game.screen.check_screen("lightcone_reward") is matched


@pytest.mark.parametrize("step", [1, 2])
def test_iron_tomb_tutorial_precedes_hud_and_never_counts_as_defeat(postbattle, step):
    game = postbattle()
    game.page = f"tutorial{step}"
    assert power._observe_battle(allow_team=False, check_popups=True, iron_tomb_tutorial=True) == ("tutorial", step)
    assert power._observe_battle(allow_team=False, check_popups=True)[0] == "battle"
    assert power._exit_defeat("echo", iron_tomb_tutorial=True) is False
    assert not game.inputs


def test_defeat_body_pollution_is_rejected_even_without_hud(postbattle, monkeypatch):
    game = postbattle()
    game.page = "tutorial1"
    original = game.auto.find_image_element
    game.auto.find_image_element = lambda target, *args: ((None, None, None) if target.endswith("pause.png")
                                                       else original(target, *args))
    monkeypatch.setattr(power, "battle_speed_visible", lambda _: False)
    # 同时覆盖不带标点的“战斗失败”和带感叹号的“战斗失败！”。
    for title in ("战斗失败", "战斗失败！"):
        lines = [([[1, y], [120, y], [120, y + 20], [1, y + 20]], (text, 1))
                 for y, text in zip((1, 35, 70, 105), ("时会降低我", "生命上限和", "上限，当", title))]
        original_read = game.recognize
        monkeypatch.setattr(power.ocr, "recognize_multi_lines",
                            lambda pixels: lines if pixels.shape[:2] == (169, 274) else original_read(pixels))
        assert power._observe_battle(allow_team=False, check_popups=True)[0] is None
    assert not game.inputs


def test_real_defeat_title_and_continue_prompt_exit_successfully(postbattle):
    game = postbattle()
    game.page = "defeat"
    assert power._observe_battle(allow_team=False, check_popups=True) == ("defeat", None)
    with pytest.raises(power.BattleDefeat, match="副本挑战失败，已退出关卡"):
        power._wait_battle(instance_screen="echo")
    assert game.page == game.screen.current_screen == "main"
    assert len(taps(game, "defeat")) == 1


@pytest.mark.parametrize("title_readable", [True, False])
def test_real_defeat_exit_does_not_check_popups(postbattle, monkeypatch, title_readable):
    game = postbattle()
    game.page = "defeat"
    check_popup = Mock()
    defeat_title = Mock(wraps=power._defeat_title) if title_readable else Mock(return_value=None)
    monkeypatch.setattr(power, "_check_popup", check_popup)
    monkeypatch.setattr(power, "_defeat_title", defeat_title)
    assert power._exit_defeat("echo") is True
    assert game.page == "main"
    assert len(taps(game, "defeat")) == 1
    check_popup.assert_not_called()
    defeat_title.assert_not_called()


@pytest.mark.parametrize("fault", ["defeat-stale-once", "defeat-stale-persistent"])
def test_defeat_exit_reacquires_stale_continue_coordinates_without_spending_attempts(postbattle, fault):
    game = postbattle(fault)
    game.page = "defeat"
    if fault.endswith("once"):
        assert power._exit_defeat("echo") is True
        assert len(taps(game, "defeat")) == 1
    else:
        with pytest.raises(power.PowerError, match="已确认战败，未能返回可操作界面"):
            power._exit_defeat("echo")
        assert not game.inputs


@pytest.mark.parametrize("page", ["battle", "tutorial1", "tutorial2", "victory"])
def test_exit_defeat_returns_to_battle_observation_when_new_frame_disagrees(postbattle, monkeypatch, page):
    game = postbattle()
    game.page = "result" if page == "victory" else page
    if page == "victory":
        original = game.auto.find_image_element
        game.auto.find_image_element = lambda target, *args: (((0, 0), (212, 51), 1)
            if target.endswith("victory.png") else original(target, *args))
    assert power._exit_defeat("echo", iron_tomb_tutorial=True) is False
    assert not game.inputs


@pytest.mark.parametrize("after", ["battle", "defeat"])
def test_double_tutorial_waits_without_clicking_the_gap_and_resumes_original_battle(postbattle, monkeypatch, after):
    game = postbattle()
    game.page, game.tutorial_after = "tutorial1", after
    # 原战斗已超过进场预算；教学必须标记已进战斗并沿用战斗时限。
    monkeypatch.setattr(power, "ENTRY_TIMEOUT", 0.5)
    if after == "defeat":
        with pytest.raises(power.BattleDefeat):
            power._wait_battle(repeated=True, instance_screen="echo", iron_tomb_tutorial=True)
        assert len(taps(game, "defeat")) == 1
    else:
        power._wait_battle(repeated=True, instance_screen="echo", iron_tomb_tutorial=True)
        assert game.page == "result"
    assert len(taps(game, "tutorial1")) == len(taps(game, "tutorial2")) == 1
    assert not taps(game, "gap")
    assert taps(game, "tutorial2")[0] - taps(game, "tutorial1")[0] >= game.second_delay
    assert game.now - 100 > power.ENTRY_TIMEOUT


def test_second_tutorial_after_thirty_seconds_gets_a_new_deadline(postbattle):
    game = postbattle()
    game.page, game.second_delay = "tutorial1", 30.0
    game.later(1.0, "battle")
    power._wait_battle(instance_screen="echo", iron_tomb_tutorial=True)
    assert game.page == "result"
    assert len(taps(game, "tutorial1")) == len(taps(game, "tutorial2")) == 1
    assert taps(game, "tutorial2")[0] - taps(game, "tutorial1")[0] >= 30.0
    assert any(page == "battle" for _, page in game.events)
    assert not taps(game, "gap")


def test_sixth_tutorial_click_can_finish_during_its_cooldown(postbattle):
    game = postbattle("tutorial-many")
    game.page = "tutorial1"
    original = game.dispatch

    def dispatch(command, **params):
        receipt = original(command, **params)
        if len(game.inputs) == 6:
            game.later(0.8, "battle")
            game.victory_at = game.now + 4
        return receipt

    game.auto.input_handler._controller._call = dispatch
    power._wait_battle(instance_screen="echo", iron_tomb_tutorial=True)
    assert game.page == "result"
    assert len(taps(game, "tutorial1")) == 4
    assert len(taps(game, "tutorial2")) == 2
    last_click = game.inputs[-1][0]
    resumed = next(at for at, page in game.events if page == "battle")
    assert 0.8 <= resumed - last_click < 1.5


def test_tutorial_step_recognition_can_move_from_two_back_to_one(postbattle, monkeypatch):
    game = postbattle()
    game.page = "tutorial1"
    original = power._iron_tomb_tutorial_step
    misread = False

    def recognize():
        nonlocal misread
        step = original()
        if step == 1 and not misread:
            misread = True
            return 2
        return step

    monkeypatch.setattr(power, "_iron_tomb_tutorial_step", recognize)
    power._wait_battle(instance_screen="echo", iron_tomb_tutorial=True)
    assert game.page == "result"
    assert misread
    assert len(taps(game, "tutorial1")) == len(taps(game, "tutorial2")) == 1
    assert not taps(game, "gap")


@pytest.mark.parametrize("terminal", ["battle", "result", "defeat"])
def test_tutorial_gap_has_a_bounded_second_prompt_window_and_yields_terminal_results(postbattle, terminal):
    game = postbattle("no-second")
    game.page = "tutorial1"
    game.later(7 if terminal == "battle" else 1, terminal)
    if terminal == "battle":
        game.victory_at = 110
    if terminal == "defeat":
        with pytest.raises(power.BattleDefeat):
            power._wait_battle(repeated=True, instance_screen="echo", iron_tomb_tutorial=True)
    else:
        power._wait_battle(repeated=True, instance_screen="echo", iron_tomb_tutorial=True)
    assert len(taps(game, "tutorial1")) == 1
    assert not taps(game, "tutorial2") and not taps(game, "gap")
    assert game.now < (112 if terminal == "battle" else 104)


def test_wait_battle_recovers_an_initial_false_defeat_and_handles_both_tutorials(postbattle, monkeypatch):
    game = postbattle()
    game.page = "tutorial1"
    original = power._observe_battle
    first = True

    def observe(**kwargs):
        nonlocal first
        if first:
            first = False
            return "defeat", None
        return original(**kwargs)

    monkeypatch.setattr(power, "_observe_battle", observe)
    power._wait_battle(instance_screen="echo", iron_tomb_tutorial=True)
    assert not taps(game, "defeat")
    assert len(taps(game, "tutorial1")) == len(taps(game, "tutorial2")) == 1


def test_stale_tutorial_frames_never_receive_center_clicks(postbattle):
    game = postbattle("stale-popup")
    game.page = "tutorial1"
    with pytest.raises(power.PowerError, match="教学处理超时"):
        power._wait_battle(instance_screen="echo", iron_tomb_tutorial=True)
    assert not game.inputs
    assert game.now <= 126


def test_tutorial_resets_manual_turn_evidence_and_keeps_battle_entry_confirmed(postbattle, monkeypatch):
    game = postbattle()
    game.page = "battle"
    progress = (np.zeros(32, dtype=bool), np.zeros(32, dtype=bool))
    monkeypatch.setattr(power, "game_option_enabled", lambda *_args: True)
    monkeypatch.setattr(power, "ensure_double_speed", Mock(return_value=True))
    monkeypatch.setattr(power, "_manual_turn_snapshot", Mock(return_value=progress))
    monkeypatch.setattr(power, "_turn_progress_snapshot", Mock(return_value=progress))
    original = power._observe_battle
    before, after = 0, 0
    observed_team = []

    def observe(**kwargs):
        nonlocal before, after
        observed_team.append(kwargs["allow_team"])
        if before < 3:
            before += 1
            game.now += 3.5
            return "battle", True if before == 1 else None
        if before == 3:
            before += 1
            game.page = "tutorial1"
        if game.page == "battle" and taps(game, "tutorial2"):
            after += 1
            game.victory_at = None
            game.now += 3.5
            return ("battle", None) if after == 1 else ("victory", None)
        return original(**kwargs)

    monkeypatch.setattr(power, "_observe_battle", observe)
    power._wait_battle(repeated=True, instance_screen="echo", iron_tomb_tutorial=True)
    assert observed_team[0] is True and all(value is False for value in observed_team[1:])
    assert [name for _, name, *_ in game.inputs] == ["tutorial1", "tutorial2"]
    assert after == 2


def test_speed_hud_alone_takes_priority_over_defeat_text(postbattle, monkeypatch):
    game = postbattle()
    game.page = "defeat"
    monkeypatch.setattr(power, "battle_speed_visible", lambda _: True)
    title = Mock(wraps=power._defeat_title)
    monkeypatch.setattr(power, "_defeat_title", title)
    assert power._observe_battle(allow_team=False, check_popups=True)[0] == "battle"
    title.assert_not_called()


@pytest.mark.parametrize("fault", ["tutorial-persistent", "tutorial-many", "stop-click", "tutorial-stop-ocr", "tutorial-deadline-ocr", "deadline-ocr"])
def test_tutorial_click_budget_deadline_and_stop_are_bounded(postbattle, fault):
    game = postbattle(fault)
    game.page = "tutorial1"
    if fault in ("stop-click", "tutorial-stop-ocr"):
        with pytest.raises(RunStopRequested):
            power._wait_battle(instance_screen="echo", iron_tomb_tutorial=True)
    else:
        with limit_input_deadline(101 if fault == "deadline-ocr" else None):
            with pytest.raises(power.PowerError, match="教学"):
                power._wait_battle(instance_screen="echo", iron_tomb_tutorial=True)
    assert len(game.inputs) <= (1 if fault == "stop-click" else 6)
    assert all(name in ("tutorial1", "tutorial2") for _, name, *_ in game.inputs)
    if fault == "tutorial-many":
        assert len(taps(game, "tutorial1")) == 4 and len(taps(game, "tutorial2")) == 2
    if len(game.inputs) > 1:
        assert np.diff([at for at, *_ in game.inputs]).min() >= 1.5
    assert game.now <= (101 if fault == "deadline-ocr" else 131 if fault == "tutorial-deadline-ocr" else 125)


@pytest.mark.parametrize("kind, name, enabled", [
    (power.ECHO, "铁骸的锈冢", True), (power.ECHO, "贪欢的月亮", False),
    (power.GOLDEN_CALYX, "回忆之蕾", False),
])
def test_only_the_actual_iron_tomb_echo_context_enables_tutorial(postbattle, monkeypatch, kind, name, enabled):
    game = postbattle(returned=power.INSTANCES[kind][0])
    wait = Mock()
    monkeypatch.setattr(power, "_wait_battle", wait)
    game.cfg.instance_names_challenge_count[kind] = 1
    assert list(power._run_instance(kind, name, 1)) == [1]
    expected = dict(repeated=False, instance_screen=power.INSTANCES[kind][0], verify_team=False)
    if enabled:
        expected["iron_tomb_tutorial"] = True
    wait.assert_called_once_with(**expected)


def test_full_iron_tomb_instance_keeps_prebattle_budget_through_both_tutorials(postbattle, monkeypatch):
    game = postbattle()
    game.cfg.instance_names_challenge_count[power.ECHO] = 3

    def start(_kind, _name, waves, **_kwargs):
        game.started += 1
        game.page = "tutorial1"
        return waves, False

    monkeypatch.setattr(power, "_start_challenge", start)
    assert list(power._run_instance(power.ECHO, "铁骸的锈冢", 3)) == [3]
    assert game.started == 1
    assert len(taps(game, "tutorial1")) == len(taps(game, "tutorial2")) == 1
    power.read_power.assert_called_once()
    power._read_echo_rewards.assert_called_once()
    power.save_reading.assert_called_once_with(game.cfg, "overview_power", 0)
    game.cfg.save_timestamp.assert_called_once_with("echo_of_war_timestamp")
