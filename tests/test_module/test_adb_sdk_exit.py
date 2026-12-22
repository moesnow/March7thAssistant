"""实际截图、OCR 坐标换算及 ADB 会话入口的 SDK 退出恢复故障注入。"""
from pathlib import Path
from threading import Thread
from types import SimpleNamespace
from unittest.mock import Mock
import importlib

from PIL import Image
import pytest

from module.automation.automation import Automation, screenshot_retry_timeout
from module.automation.input_base import observe_input_dispatch, limit_input_deadline
from module.game import adb as backend
from module.game.adb_transport import AdbError, GAME_PACKAGE
from module.game import adb_sdk
from module.ocr import ocr
from tests.test_module.test_adb_backend import FakeS1, adb
from utils.pause import RunStopRequested, pause_ctl


ROOT = Path(__file__).resolve().parents[2]
ACTIVITY = GAME_PACKAGE + "/com.mihoyo.combo.ConfirmActivity"


class SdkService(FakeS1):
    def __init__(self):
        super().__init__()
        self.features.append("sdk_exit_recovery")
        self.now = 0.0
        self.sdk = False
        self.activity = ACTIVITY
        self.since = 100000
        self.fault = "none"
        self.cancel_requests = []
        self.inputs = []
        self.frames = 0
        self.ocr_calls = 0
        self.due = None
        self.stopped = False
        self.last_crop = [0, 0, 1280, 720]

    def show_sdk(self):
        self.sdk = True
        self.event("sdk_window_shown", activity=self.activity, display_id=self.display_id, frame_seq=self.sequence)

    def advance(self):
        if self.due is not None and self.now >= self.due and self.sdk:
            self.sdk = False
            self.event("sdk_window_gone", activity=self.activity)

    def reply(self, header):
        self.now += 0.02
        self.advance()
        command = header["cmd"]
        if command == "status":
            result, _ = super().reply(header)
            result.update(device_ms=100000 + round(self.now * 1000))
            result["watchdog"].update(
                target_display_id=self.display_id, sdk_window=self.activity if self.sdk else None,
                sdk_window_since_ms=self.since if self.sdk else None,
            )
            result["watchdog"]["task"]["task_id"] = 631
            result["watchdog"]["task"]["top_activity"] = self.activity if self.sdk else self.top_activity
            return result, b""
        if command == "frame":
            self.frames += 1
            if self.fault == "frame" and self.frames == 1:
                return {"error": {"code": "timeout", "message": "局部无帧"}}, b""
            if self.sdk and self.fault == "static-ignored" and header["min_seq"] > self.sequence:
                return {"error": {"code": "timeout", "message": "SDK 静止且未产生新 buffer"}}, b""
            self.sequence = max(self.sequence + (0 if self.sdk and self.fault == "static-ignored" else 1), header["min_seq"])
            frame = Image.new("RGB", (1280, 720), (35, 35, 35))
            if self.sdk:
                with Image.open(ROOT / "tests/fixtures/sdk_exit/confirm-exit.png") as dialog:
                    frame.paste(dialog, (450, 283))
            else:
                with Image.open(ROOT / "assets/touch_720/images/screen/main.png") as icon:
                    frame.paste(icon, (15, 50))
            self.last_crop = header["crop"]
            x, y, w, h = self.last_crop
            return dict(seq=self.sequence, display_id=self.display_id, crop=self.last_crop, encoding="rgb",
                        timestamp_comparable=True, image_ns=1000000 + self.sequence * 1000), frame.crop((x, y, x+w, y+h)).tobytes()
        if command == "cancel_sdk_exit":
            self.cancel_requests.append(header)
            assert header["activity"] == ACTIVITY and header["sdk_window_since_ms"] == self.since
            assert header["task_id"] == 631 and header["display_id"] == self.display_id
            assert (header["x"], header["y"]) == (560, 381)
            assert header["deadline_ms"] > 100000 + self.now * 1000
            self.inputs.append((command, self.now))
            if self.fault == "stop":
                self.stopped = True
            first = len(self.cancel_requests) == 1
            if self.fault not in ("persistent", "stop") and not (first and self.fault in ("ignored", "rejected", "static-ignored")):
                self.due = self.now + (0.8 if self.fault in ("late", "receipt") else 0.1)
            if self.fault == "receipt":
                return {"error": {"code": "frame_timeout", "message": "取消回执丢失"}}, b""
            return dict(input_ns=1000000 + self.sequence * 1000, delivered=self.fault != "rejected",
                        recovery={"attempted": True, "status": "requested"}), b""
        if command == "tap":
            assert not self.sdk, "普通任务输入不能落入 SDK 窗口"
            self.inputs.append((command, self.now))
        return super().reply(header)


@pytest.fixture
def s1():
    with SdkService() as service:
        thread = Thread(target=service.serve_forever, kwargs={"poll_interval": 0.01}, daemon=True)
        thread.start()
        try:
            yield service
        finally:
            service.shutdown()
            thread.join()


@pytest.fixture
def sdk(adb, s1, monkeypatch):
    controller, _ = adb
    controller.logger = Mock()
    controller.prepare_display()
    controller.start_game_process()
    controller.cfg.control_backend = "adb"
    clock = SimpleNamespace(monotonic=lambda: s1.now, sleep=lambda seconds: setattr(s1, "now", s1.now + seconds))
    automation_module = importlib.import_module("module.automation.automation")
    screenshot_module = importlib.import_module("module.automation.screenshot")
    monkeypatch.setattr(adb_sdk, "time", clock)
    monkeypatch.setattr(backend, "time", clock)
    monkeypatch.setattr(automation_module, "time", clock)
    monkeypatch.setattr(automation_module, "cfg", controller.cfg)
    monkeypatch.setattr(screenshot_module, "cfg", controller.cfg)
    monkeypatch.setattr("module.game.get_game_controller", lambda *_: controller)

    def checkpoint():
        if s1.stopped:
            raise RunStopRequested()

    monkeypatch.setattr(pause_ctl, "checkpoint", checkpoint)
    monkeypatch.setattr(pause_ctl, "check_stop", checkpoint)

    def lines(image):
        s1.now += 0.1
        s1.ocr_calls += 1
        if s1.fault == "stop-ocr":
            s1.stopped = True
        if s1.fault == "deadline":
            s1.now += 20
        if s1.fault == "ocr" and s1.ocr_calls == 1:
            return []
        if s1.fault == "ocr-error" and s1.ocr_calls == 1:
            raise RuntimeError("OCR 暂时不可用")
        if s1.fault == "changed":
            s1.activity = GAME_PACKAGE + "/.Login"
            s1.event("sdk_window_shown", activity=s1.activity, display_id=s1.display_id, frame_seq=s1.sequence)
        if not s1.sdk:
            h, w = image.shape[:2]
            return [([[w/3, h/3], [w*2/3, h/3], [w*2/3, h*2/3], [w/3, h*2/3]], (text, 1.0))
                    for text in ("挑战", "开始挑战")]
        title = {"login": "登录米哈游通行证", "logout": "确认退出账号", "changed": "账号登录"}.get(s1.fault, "确认退出游戏")
        results = []
        for text, x, y in ((title, 640, 325), ("取消", 560, 381), ("确定", 720, 381)):
            # SDK OCR 只读取中心裁剪；保留实际图像坐标换算。
            x -= 256
            y -= 144
            results.append(([[x-20, y-10], [x+20, y-10], [x+20, y+10], [x-20, y+10]], (text, 1.0)))
        return results

    monkeypatch.setattr(ocr, "recognize_multi_lines", lines)
    engine = object.__new__(Automation)
    engine.window_title = "test-game"
    engine.logger = controller.logger
    engine.input_handler = controller.get_input_handler()
    engine.mouse_click = engine.input_handler.mouse_click
    engine._is_debug_enabled = lambda: False
    s1.show_sdk()
    controller._last_event_poll = -100
    return controller, engine, s1


@pytest.mark.parametrize("fault, attempts", [
    ("none", 1), ("ignored", 2), ("rejected", 2), ("late", 1), ("receipt", 1),
    ("frame", 1), ("ocr", 1), ("ocr-error", 1), ("static-ignored", 2),
])
def test_capture_recovers_sdk_exit_then_returns_a_fresh_game_frame(sdk, fault, attempts):
    controller, engine, service = sdk
    service.fault = fault
    observer = Mock()
    with screenshot_retry_timeout(8), observe_input_dispatch(observer):
        image, position, scale = engine.take_screenshot()
    assert image.size == (1280, 720) and position == (0, 0, 1280, 720) and scale == 1
    assert len(service.cancel_requests) == attempts and not controller._sdk_window
    assert [request["attempt_id"] for request in service.cancel_requests] == list(range(1, attempts+1))
    assert all(command == "cancel_sdk_exit" for command, _ in service.inputs)
    assert not observer.called, "取消 SDK 弹窗不能消费外层挑战操作的输入回执"
    assert any("游戏画面恢复" in args[0] for args, _ in controller.logger.info.call_args_list)
    if attempts > 1:
        assert service.inputs[1][1] - service.inputs[0][1] >= 1


def test_zero_screenshot_budget_does_not_start_sdk_recovery(sdk):
    _, engine, service = sdk
    with screenshot_retry_timeout(0), pytest.raises(AdbError, match="截图超时"):
        engine.take_screenshot()
    assert not service.inputs and service.ocr_calls == 0


@pytest.mark.parametrize("fault", ["login", "logout", "changed"])
def test_unrelated_sdk_windows_receive_no_input(sdk, fault):
    _, engine, service = sdk
    service.fault = fault
    with screenshot_retry_timeout(3), pytest.raises(AdbError, match="截图超时"):
        engine.take_screenshot()
    assert not service.inputs


def test_persistent_exit_is_bounded_and_reports_the_actual_blocker(sdk):
    _, engine, service = sdk
    service.fault = "persistent"
    started = service.now
    with screenshot_retry_timeout(5), pytest.raises(AdbError, match="退出确认未能自动取消") as failure:
        engine.take_screenshot()
    assert failure.value.code == "manual_action_required"
    assert failure.value.manual_action == "exit_dialog"
    assert len(service.inputs) == 3 and service.now - started <= 5.1


@pytest.mark.parametrize("classification, action", [("auto_loading", None), ("login_form", "login")])
def test_watchdog_reports_login_only_for_a_recognized_form(sdk, classification, action):
    controller, _, _ = sdk
    controller._record_event({"event": "sdk_window_shown", "event_seq": 50, "activity": ACTIVITY})
    controller._sdk_recovery = SimpleNamespace(recognized=False, window=50, classification=classification)
    controller._record_event({"event": "manual_action_required", "event_seq": 51})
    assert controller.get_runtime_status().manual_action == action


@pytest.mark.parametrize("new_window", [False, True])
def test_manual_prompt_uses_only_the_current_sdk_episode(sdk, new_window):
    controller, _, _ = sdk
    controller._record_event({"event": "sdk_window_shown", "event_seq": 50, "activity": ACTIVITY})
    controller._sdk_recovery = SimpleNamespace(recognized=True, window=50)
    if new_window:
        controller._record_event({"event": "sdk_window_shown", "event_seq": 51, "activity": GAME_PACKAGE+"/.Login"})
    controller._record_event({"event": "manual_action_required", "event_seq": 52})
    assert ("手动登录" if new_window else "退出确认未能自动取消") in str(controller._failure)
    assert controller._failure.manual_action == (None if new_window else "exit_dialog")
    assert controller.get_runtime_status().manual_action == controller._failure.manual_action


@pytest.mark.parametrize("fault, attempts", [("stop", 1), ("stop-ocr", 0), ("deadline", 0)])
def test_stop_or_expiry_during_recognition_prevents_further_input(sdk, fault, attempts):
    _, engine, service = sdk
    service.fault = fault
    error = AdbError if fault == "deadline" else RunStopRequested
    with screenshot_retry_timeout(3), pytest.raises(error):
        engine.take_screenshot()
    assert len(service.inputs) == attempts


@pytest.mark.parametrize("fault", ["ignored", "late", "frame", "ocr"])
def test_power_challenge_entry_continues_after_canceling_exit(sdk, monkeypatch, fault):
    from tasks.touch import power
    controller, engine, service = sdk
    service.fault = fault
    controller.cfg.instance_team_enable = False
    controller.cfg.borrow_enable = False
    monkeypatch.setattr(power, "cfg", controller.cfg)
    monkeypatch.setattr(power, "auto", engine)
    monkeypatch.setattr(power, "time", SimpleNamespace(sleep=lambda seconds: setattr(service, "now", service.now+seconds)))
    with screenshot_retry_timeout(8), limit_input_deadline(service.now + 20):
        assert power._start_challenge("拟造花萼（金）", "以太之蕾", 1) == (1, False)
    assert [command for command, _ in service.inputs].count("tap") == 2
    assert not service.sdk


def test_virtual_sdk_login_form_fails_fast_without_input(sdk, monkeypatch):
    controller, _, service = sdk
    service.fault = "login"

    def login_lines(_image):
        service.now += 0.2
        return [([[100, 80], [320, 80], [320, 110], [100, 110]], ("账号密码登录", 0.98))]

    monkeypatch.setattr(ocr, "recognize_multi_lines", login_lines)

    with pytest.raises(AdbError) as failed:
        for _ in range(10):
            controller.capture_frame(capture_deadline=service.now + 10)
            service.now += 2.0

    assert failed.value.code == "manual_action_required"
    assert service.inputs == []
    assert failed.value.manual_action == "login"
    assert service.now < 12.0


def test_virtual_sdk_auto_loading_survives_past_15s_and_resumes_game(sdk, monkeypatch):
    controller, _, service = sdk
    service.fault = "auto_loading"

    def loading_lines(_image):
        service.now += 0.2
        if service.now >= 22.0 and service.sdk:
            service.sdk = False
            service.event("sdk_window_gone", activity=service.activity)
            return []
        return [([[150, 180], [350, 180], [350, 210], [150, 210]], ("自动登录中...", 0.99))]

    monkeypatch.setattr(ocr, "recognize_multi_lines", loading_lines)

    frame = False
    for _ in range(20):
        frame = controller.capture_frame(capture_deadline=service.now + 30)
        if frame:
            break
        service.now += 2.0

    assert frame and frame[0].size == (1280, 720)
    assert not controller._sdk_window
    assert service.inputs == []


def test_loading_timeout_is_not_proof_of_login(sdk, monkeypatch):
    controller, _, service = sdk
    service.fault = "auto_loading"
    lines = [([[150, 180], [350, 180], [350, 210], [150, 210]], ("加载中...", 0.99))]
    monkeypatch.setattr(ocr, "recognize_multi_lines", lambda _image: lines)
    with pytest.raises(AdbError) as failed:
        for _ in range(35):
            controller.capture_frame(capture_deadline=service.now + 60)
            service.now += 2.0
    assert failed.value.code == "manual_action_required"
    assert failed.value.manual_action is None
    assert service.inputs == []


def test_virtual_sdk_unknown_static_fails_bounded_at_30s(sdk, monkeypatch):
    controller, _, service = sdk
    service.fault = "unknown"

    monkeypatch.setattr(ocr, "recognize_multi_lines", lambda _img: [])

    with pytest.raises(AdbError) as failed:
        for _ in range(25):
            controller.capture_frame(capture_deadline=service.now + 45)
            service.now += 2.0

    assert failed.value.code == "manual_action_required"
    assert service.inputs == []
    assert failed.value.manual_action is None
    assert 29.0 <= service.now <= 36.0
