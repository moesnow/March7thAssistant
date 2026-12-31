"""从兑换和邮件入口注入故障，保留实际导航、模板匹配、文字定位及 ADB 输入。"""
import importlib
from pathlib import Path
from threading import RLock
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image
import pytest

from module.automation.adb_input import AdbInput
from module.automation.automation import Automation
from module.automation.input_base import limit_input_deadline
from module.game.adb import AdbGameController
from module.game.adb_transport import AdbError
from module.screen.screen import Screen
from tasks.daily import redemption
from tasks.touch import daily, rewards
from utils.pause import RunStopRequested, pause_guard


ROOT = Path(__file__).resolve().parents[2]


class ReceiptGame:
    def __init__(self, entry, fault, returned):
        self.entry, self.fault, self.returned = entry, fault, returned
        self.page = "redemption" if entry == "redemption" else "menu"
        self.now = 0.0
        self.inputs = []
        self.populated = False
        self.due = None
        self.stopped = self.fired = False
        self.logger = Mock()
        self.crop = None

    def checkpoint(self):
        if self.stopped:
            raise RunStopRequested()

    def sleep(self, seconds):
        self.now += seconds

    def target_active(self):
        return ((self.page == "redemption" and self.populated) if self.entry == "redemption"
                else self.page == "item_reward" and self.crop == (0, 0, 1, 1))

    def disrupt(self, point):
        if not self.fired and self.fault.endswith(point) and self.target_active():
            self.fired = True
            if self.fault.startswith("deadline"):
                self.now += 50
            elif self.fault.startswith("stop"):
                self.stopped = True

    def capture(self, crop=(0, 0, 1, 1), *_args, **_kwargs):
        self.checkpoint()
        self.now += 0.05
        self.crop = crop
        if self.due and self.now >= self.due[0]:
            self.page = self.due[1]
            self.due = None
        waiting = any(action == self.entry for action, _ in self.inputs)
        if waiting and self.fault in ("frame", "unavailable") and (not self.fired or self.fault == "unavailable"):
            self.fired = True
            raise AdbError("frame_timeout", "故障注入：截图暂不可用")
        frame = Image.new("RGB", (1280, 720), (35, 40, 45))

        def paste(path, xy):
            with Image.open(ROOT / path) as image:
                frame.paste(image.convert("RGB"), xy)

        points = {"menu": (1120, 70), "redemption": (590, 210), "mail": (75, 25),
                  "dispatch": (75, 25), "guide2": (100, 90), "main": (10, 40)}
        if self.page in points:
            paste(f"assets/touch_720/images/screen/{self.page}.png", points[self.page])
        if self.page == "redemption":
            name = "clear" if self.populated else "paste"
            paste(f"assets/touch_720/images/share/redemption/{name}.png", (1000, 330))
            paste("assets/touch_720/images/zh_CN/base/confirm.png", (490, 447))
        elif self.page == "result":
            paste("tests/fixtures/touch_redemption/success.png", (240, 210))
        elif self.page == "item_reward":
            if not (self.fault == "unreadable" and crop == (0, 0, 1, 1)) and not (self.fault == "miss-popup" and not self.fired
                                                    and crop == (0, 0, 1, 1)):
                paste("assets/touch_720/images/screen/item_reward.png", (607, 70))
            else:
                self.fired = True
        elif self.page == "mail":
            frame.paste((235, 200, 100), (270, 630, 460, 680))
        x, y, width, height = [round(value * size) for value, size in zip(crop, (1280, 720, 1280, 720))]
        self.engine.screenshot = frame.crop((x, y, x + width, y + height))
        self.engine.screenshot_pos = (x, y, width, height)
        self.engine.screenshot_scale_factor = 1
        return self.engine.screenshot, self.engine.screenshot_pos, 1

    def recognize(self):
        lines = []
        if self.page == "result":
            lines = [("兑换提示", (585, 242, 695, 268)), ("兑换成功", (577, 315, 705, 345))]
            if self.fault == "ocr" and not self.fired:
                self.fired = True
                lines = []
        elif self.page == "redemption":
            lines = [("取消", (370, 447, 450, 490))]
        elif self.page == "mail":
            lines = [("全部领取", (310, 637, 420, 660))]
        x, y, width, height = self.engine.screenshot_pos
        self.engine.ocr_result = [
            ([[left - x, top - y], [right - x, top - y], [right - x, bottom - y], [left - x, bottom - y]],
             (text, 1.0))
            for text, (left, top, right, bottom) in lines
            if x <= left < right <= x + width and y <= top < bottom <= y + height
        ]

    def dispatch(self, command, **params):
        assert command == "tap" and params["display_id"] == 87
        x, y = params["x"], params["y"]
        if self.page == "redemption" and x > 950 and 325 < y < 380:
            self.inputs.append(("paste", self.now))
            self.populated = True
            return {"delivered": True, "input_ns": 1}, b""
        action = None
        if self.page == "redemption" and x > 480 and 440 < y < 530:
            action, after = "redemption", "result"
        elif self.page == "item_reward":
            assert (x, y) == (640, 569)
            action, after = "mail", self.returned
        if action:
            self.inputs.append((action, self.now))
            attempts = sum(name == action for name, _ in self.inputs)
            if self.fault == "stop":
                self.stopped = True
            elif self.fault == "changed":
                self.page = "unknown"
            elif self.fault != "persistent" and not (attempts == 1 and self.fault in ("ignored", "rejected")):
                delay = (14 if self.entry == "redemption" else 1.5) if self.fault in ("late", "ack-error") else 0.1
                self.due = (self.now + delay, after)
            if self.fault == "ack-error":
                raise RuntimeError("故障注入：点击回执丢失")
            return {"delivered": self.fault not in ("late", "rejected"), "input_ns": 1}, b""
        name = ("claim" if y > 600 else "mail-back") if self.page == "mail" else self.page
        if self.page == "redemption":
            name = "cancel"
        self.inputs.append((name, self.now))
        if self.page == "result" or self.page == "redemption":
            self.page = "menu"
        elif self.page == "menu":
            self.page = "mail"
        elif self.page == "mail":
            self.page = "item_reward" if y > 600 else "menu"
        elif self.page in ("dispatch", "main"):
            self.page = "menu"
        elif self.page == "guide2":
            self.page = "main"
        return {"delivered": True, "input_ns": 1}, b""


@pytest.fixture
def receipt_game(monkeypatch):
    def build(entry, fault="none", returned="mail"):
        state = ReceiptGame(entry, fault, returned)
        cfg = SimpleNamespace(control_backend="adb", ui_profile="touch_720", already_used_codes=[])
        cfg.set_value = lambda key, value: setattr(cfg, key, list(value))
        engine = object.__new__(Automation)
        engine.logger, engine.img_cache = state.logger, {}
        engine._is_debug_enabled = lambda: False
        engine.take_screenshot, engine.perform_ocr = state.capture, state.recognize
        state.engine = engine
        original_match = engine.find_image_element

        def match(*args, **kwargs):
            result = original_match(*args, **kwargs)
            target = str(args[0])
            if ((entry == "redemption" and target.endswith("confirm.png"))
                    or (entry == "mail" and target.endswith("item_reward.png"))):
                state.disrupt("match")
                if fault == "button" and not state.fired and state.target_active():
                    state.fired = True
                    return None, None, 0
            return result

        engine.find_image_element = match
        controller = object.__new__(AdbGameController)
        controller._lock = RLock()
        controller._pointer_down = False
        controller._failure = None
        controller._interactive = True
        controller._display_id, controller._tap_ms = 87, 50
        controller._frame_seq = controller._min_seq = 0
        controller._poll_events = lambda: None

        def available():
            state.disrupt("dispatch")
            return True

        controller._display_available, controller._call = available, state.dispatch
        engine.mouse_click = pause_guard(AdbInput(controller).mouse_click)
        clock = SimpleNamespace(monotonic=lambda: state.now, sleep=state.sleep)
        nav_module = importlib.import_module("module.screen.screen")
        for module in (nav_module, importlib.import_module("module.automation.automation"),
                       importlib.import_module("module.game.adb"), redemption, rewards):
            monkeypatch.setattr(module, "time", clock)
        for module in (nav_module, importlib.import_module("module.automation.automation"), redemption, rewards):
            monkeypatch.setattr(module, "cfg", cfg)
        for module in (nav_module, redemption, rewards):
            monkeypatch.setattr(module, "auto", engine)
        monkeypatch.setattr(redemption.pause_ctl, "checkpoint", state.checkpoint)
        monkeypatch.setattr(redemption.pause_ctl, "check_stop", state.checkpoint)
        monkeypatch.setattr(redemption, "log", state.logger)
        monkeypatch.setattr(rewards, "log", state.logger)
        manager = object.__new__(Screen)
        manager.__init__(ROOT / "assets/touch_720/screens.json", state.logger)
        manager.screen_map = {name: definition for name, definition in manager.screen_map.items()
                              if name in ("redemption", "menu", "mail", "dispatch", "guide2", "main", "item_reward")}
        monkeypatch.setattr(redemption, "screen", manager)
        monkeypatch.setattr(rewards, "screen", manager)
        monkeypatch.setattr(redemption, "get_game_controller", lambda: SimpleNamespace(copy=lambda _: True))
        monkeypatch.setattr(rewards, "menu_alert", lambda *_args, **_kwargs: True)
        monkeypatch.setattr(rewards, "notify_reward", Mock())
        if entry == "redemption":
            monkeypatch.setattr(rewards, "claim_mail", Mock())
        state.nav, state.cfg = manager, cfg
        return state
    return build


@pytest.mark.parametrize("fault, attempts", [
    ("none", 1), ("ignored", 2), ("rejected", 2), ("late", 1),
    ("ack-error", 1), ("frame", 1), ("ocr", 1), ("button", 1),
])
def test_submit_recovers_through_task_entry_without_pasting_again(receipt_game, fault, attempts):
    game = receipt_game("redemption", fault)
    assert redemption.Redemption.start(["creationnymph"])
    assert game.cfg.already_used_codes == ["creationnymph"]
    assert sum(name == "paste" for name, _ in game.inputs) == 1
    taps = [at for name, at in game.inputs if name == "redemption"]
    assert len(taps) == attempts
    if attempts > 1:
        assert taps[1] - taps[0] >= 15
    assert game.page == "menu"


def test_submit_exhaustion_keeps_code_pending(receipt_game):
    game = receipt_game("redemption", "persistent")
    assert redemption.Redemption.start(["creationnymph"]) is False
    assert game.cfg.already_used_codes == []
    assert sum(name == "redemption" for name, _ in game.inputs) == 3
    assert game.now < 55 and game.page == "menu"
    assert any("兑换结果检测超时" in args[0] for args, _ in game.logger.warning.call_args_list)


@pytest.mark.parametrize("fault", ["changed", "unavailable", "deadline-match", "deadline-dispatch"])
def test_submit_respects_shared_deadline_and_does_not_click_unknown_pages(receipt_game, fault):
    game = receipt_game("redemption", fault)
    with limit_input_deadline(8):
        assert redemption.Redemption.start(["creationnymph"]) is False
    assert game.cfg.already_used_codes == []
    assert sum(name == "redemption" for name, _ in game.inputs) == (0 if fault.startswith("deadline") else 1)
    assert all(at < 8 for _, at in game.inputs)


@pytest.mark.parametrize("entry", ["redemption", "mail"])
@pytest.mark.parametrize("fault", ["stop", "stop-match", "stop-dispatch"])
def test_stop_during_receipt_sends_no_more_input(receipt_game, entry, fault):
    game = receipt_game(entry, fault)
    with pytest.raises(RunStopRequested):
        if entry == "redemption":
            redemption.Redemption.start(["creationnymph"])
        else:
            rewards.claim_mail()
    assert sum(name == entry for name, _ in game.inputs) == (1 if fault == "stop" else 0)


@pytest.mark.parametrize("fault, attempts", [
    ("none", 1), ("ignored", 2), ("rejected", 2), ("late", 1),
    ("ack-error", 1), ("frame", 1), ("miss-popup", 1),
])
def test_mail_close_verifies_returned_page_before_navigation(receipt_game, fault, attempts):
    game = receipt_game("mail", fault)
    rewards.claim_mail()
    assert game.page == game.nav.current_screen == "mail"
    assert sum(name == "mail" for name, _ in game.inputs) == attempts
    before = game.now
    game.nav.change_to("menu")
    assert game.page == game.nav.current_screen == "menu"
    assert game.now - before < 3
    assert not game.logger.warning.called
    rewards.notify_reward.assert_called_once()


@pytest.mark.parametrize("backend, title, close, matched", [
    ("netease", "获得物品", "点击空白处关闭", True),
    ("netease", "获得物品", "", False),
    ("netease", "", "点击空白处关闭", False),
    ("netease", "获得物品预览", "点击空白处关闭", False),
    ("adb", "获得物品", "点击空白处关闭", False),
    ("playcover", "获得物品", "点击空白处关闭", False),
])
def test_compressed_reward_requires_both_labels_on_one_netease_frame(
        monkeypatch, receipt_game, backend, title, close, matched):
    game = receipt_game("mail", "unreadable")
    game.cfg.control_backend = backend
    game.page = "item_reward"
    monkeypatch.setattr(daily, "cfg", game.cfg)
    monkeypatch.setattr(daily, "screen", game.nav)

    def read_label(pixels):
        if game.page != "item_reward":
            return []
        label = {(36, 145): title, (67, 238): close}.get(pixels.shape[:2])
        return [([], (label, 0.99))] if label else []

    recognize = Mock(side_effect=read_label)
    monkeypatch.setattr(daily.ocr, "recognize_multi_lines", recognize)
    game.engine.take_screenshot = Mock(wraps=game.capture)

    assert game.nav.check_screen("item_reward") is matched
    assert game.engine.take_screenshot.call_count == 1
    if backend != "netease":
        recognize.assert_not_called()
    else:
        assert daily.item_reward_visible(game.engine) is matched
    assert not game.inputs
    if matched:
        rewards._confirm_item_reward()
        assert game.nav.close_item_reward()
        assert game.page == "mail"
        assert [action for action, _ in game.inputs] == ["mail"]


@pytest.mark.parametrize("returned", ["mail", "dispatch", "guide2", "main"])
def test_navigation_from_reward_popup_uses_the_actual_underlying_page(receipt_game, returned):
    game = receipt_game("mail", returned=returned)
    game.page, game.nav.current_screen = "item_reward", "item_reward"
    assert game.nav.can_change_from("item_reward", "menu")
    game.nav.change_to("menu")
    assert game.page == game.nav.current_screen == "menu"
    assert game.now < 6
    assert not game.logger.warning.called
    assert sum(name == "mail" for name, _ in game.inputs) == 1


@pytest.mark.parametrize("fault, attempts", [("persistent", 3), ("changed", 1), ("unreadable", 0), ("unavailable", 1),
                                           ("deadline-match", 0), ("deadline-dispatch", 0)])
def test_unclosed_mail_preserves_received_rewards_and_reports_cleanup_failure(receipt_game, fault, attempts):
    game = receipt_game("mail", fault)
    with limit_input_deadline(12):
        rewards.claim_mail()
    assert sum(name == "mail" for name, _ in game.inputs) == attempts
    assert all(at < 12 for _, at in game.inputs)
    assert any("仍未关闭" in args[0] for args, _ in game.logger.warning.call_args_list)
    rewards.notify_reward.assert_called_once()
    assert any("已领取邮件奖励" in args[0] for args, _ in game.logger.info.call_args_list)
