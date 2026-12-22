"""合成截图验证慢识别后的点击复核与 OCR 耗时诊断。"""
import sys
from types import SimpleNamespace
from unittest.mock import Mock

from PIL import Image
import pytest

from module.automation import automation
from module.automation.input_base import limit_input_deadline
from module.ocr.ocr import OCR
from utils.pause import RunStopRequested


@pytest.fixture
def scene(monkeypatch):
    now = [100.0]
    clock = SimpleNamespace(monotonic=lambda: now[0], sleep=lambda seconds: now.__setitem__(0, now[0] + seconds))
    auto = object.__new__(automation.Automation)
    auto.logger = Mock()
    auto._last_screenshot_at = None
    auto._screenshot_seq = 0
    auto.click_element_with_pos = Mock(return_value=True)
    before = Image.new("RGB", (400, 200), (96, 96, 96))
    before.paste((220, 220, 220), (40, 30, 60, 40))
    state = SimpleNamespace(
        now=now, auto=auto, before=before, fresh=before.copy(), elapsed=25.0,
        pos=(120, 80, 400, 200), scale=1.0, coordinates=((160, 110), (180, 120)),
        fresh_pos=None, fresh_scale=None, fresh_age=0.0, after_capture=lambda: None,
        controller=SimpleNamespace(_focus_recovery_epoch=0, _stale_frame_discard_epoch=0, _interactive=True),
    )
    auto.input_handler = SimpleNamespace(_controller=state.controller)

    def find(*_args, **_kwargs):
        auto.screenshot = state.before.copy()
        auto.screenshot_pos = state.pos
        auto.screenshot_scale_factor = state.scale
        auto._last_screenshot_at = now[0]
        auto._screenshot_seq += 1
        now[0] += state.elapsed
        return state.coordinates

    def capture(*_args, **_kwargs):
        now[0] += 0.05
        auto.screenshot = state.fresh
        auto.screenshot_pos = state.pos if state.fresh_pos is None else state.fresh_pos
        auto.screenshot_scale_factor = state.scale if state.fresh_scale is None else state.fresh_scale
        auto._last_screenshot_at = now[0] - state.fresh_age
        auto._screenshot_seq += 1
        state.after_capture()
        return auto.screenshot, auto.screenshot_pos, auto.screenshot_scale_factor

    auto.find_element = Mock(side_effect=find)
    auto.take_screenshot = Mock(side_effect=capture)
    monkeypatch.setattr(automation, "time", clock)
    monkeypatch.setattr(automation, "pause_ctl", SimpleNamespace(checkpoint=Mock()))
    return state


@pytest.mark.parametrize("elapsed", [15.0, 25.0, 62.0])
@pytest.mark.parametrize("find_type", ["text", "min_distance_text"])
def test_static_frame_allows_one_click_without_repeating_ocr(scene, elapsed, find_type):
    scene.elapsed = elapsed
    assert scene.auto.click_element("示例按钮", find_type) is True
    assert automation._STALE_CLICK_SCREENSHOT_AGE == 15.0
    assert scene.auto.last_click_status == "clicked"
    scene.auto.find_element.assert_called_once()
    scene.auto.take_screenshot.assert_called_once_with((0, 0, 1, 1), None, True)
    scene.auto.click_element_with_pos.assert_called_once_with(scene.coordinates, (0, 0), "click", press_duration=0.0)
    message = scene.auto.logger.info.call_args.args[0]
    assert "新帧一致性复核" in message and f"{elapsed:.2f}s" in message
    assert "整体变化率=0.0000%" in message and "局部变化率=0.0000%" in message
    scene.auto.logger.warning.assert_not_called()


@pytest.mark.parametrize("relative", [False, True])
@pytest.mark.parametrize("scale", [0.5, 1.0, 2.0])
def test_local_region_uses_the_crop_origin_and_scale(scene, relative, scale):
    scene.scale = scale
    x, y = (0, 0) if relative else scene.pos[:2]
    scene.coordinates = ((x + 40 / scale, y + 30 / scale), (x + 60 / scale, y + 40 / scale))
    # 全图仅变化 0.25%，但目标文字本身已被替换。
    scene.fresh.paste((32, 32, 32), (40, 30, 60, 40))
    assert scene.auto.click_element("示例按钮", "text", crop=(0.1, 0.1, 0.5, 0.4), relative=relative) is False
    assert scene.auto.last_click_status == "stale_screenshot"
    scene.auto.click_element_with_pos.assert_not_called()


def test_min_distance_text_still_uses_absolute_coordinates(scene):
    scene.fresh.paste((32, 32, 32), (40, 30, 60, 40))
    assert scene.auto.click_element("示例按钮", "min_distance_text", relative=True) is False
    scene.auto.click_element_with_pos.assert_not_called()


@pytest.mark.parametrize("pixels, allowed", [(800, True), (801, False)])
def test_whole_crop_change_ratio_keeps_the_one_percent_boundary(scene, pixels, allowed):
    scene.fresh.paste((200, 200, 200), (200, 100, 240, 120))
    if pixels == 801:
        scene.fresh.putpixel((240, 120), (200, 200, 200))
    assert scene.auto.click_element("示例按钮", "text") is allowed
    assert scene.auto.click_element_with_pos.call_count == int(allowed)


@pytest.mark.parametrize("pixels, allowed", [(4, True), (5, False)])
def test_local_change_ratio_is_checked_independently(scene, pixels, allowed):
    # 含三像素留白的目标区域为 26 * 16 像素。
    for x in range(40, 40 + pixels):
        scene.fresh.putpixel((x, 30), (32, 32, 32))
    assert scene.auto.click_element("示例按钮", "text") is allowed


def test_gray_difference_of_24_is_tolerated(scene):
    scene.fresh = scene.before.point(lambda value: value + 24)
    assert scene.auto.click_element("示例按钮", "text") is True


@pytest.mark.parametrize("fault", ["different-size", "black", "dark", "old", "unknown-age", "moved", "rescaled", "not-image"])
def test_unusable_fresh_frames_never_release_old_coordinates(scene, monkeypatch, fault):
    if fault == "different-size":
        scene.fresh = Image.new("RGB", (401, 200), "white")
    elif fault in ("black", "dark"):
        scene.fresh = Image.new("RGB", (400, 200), (16, 16, 16) if fault == "dark" else "black")
        scene.before = scene.fresh.copy()
    elif fault == "old":
        scene.fresh_age = 15.0
    elif fault == "unknown-age":
        scene.after_capture = lambda: setattr(scene.auto, "_last_screenshot_at", None)
    elif fault == "moved":
        scene.fresh_pos = (121, 80, 400, 200)
    elif fault == "rescaled":
        scene.fresh_scale = 0.5
    else:
        scene.fresh = object()
    assert scene.auto.click_element("示例按钮", "text") is False
    assert scene.auto.last_click_status == "stale_screenshot"
    scene.auto.click_element_with_pos.assert_not_called()


@pytest.mark.parametrize("field", ["_focus_recovery_epoch", "_stale_frame_discard_epoch", "_interactive",
                                   "focus_recovery_epoch", "stale_frame_discard_epoch"])
def test_controller_recovery_during_capture_invalidates_the_recheck(scene, field):
    setattr(scene.controller, field, True if field == "_interactive" else 0)
    scene.after_capture = lambda: setattr(scene.controller, field, False if field == "_interactive" else 1)
    assert scene.auto.click_element("示例按钮", "text") is False
    scene.auto.click_element_with_pos.assert_not_called()


def test_noninteractive_controller_cannot_release_a_stale_click(scene):
    scene.controller._interactive = False
    assert scene.auto.click_element("示例按钮", "text") is False
    scene.auto.take_screenshot.assert_not_called()


@pytest.mark.parametrize("crop", [None, (), (0, 0, 0, 1), (0, 0, 1, -1), (0.6, 0, 0.6, 1)])
def test_invalid_crop_skips_the_recheck(scene, crop):
    assert scene.auto.click_element("示例按钮", "text", crop=crop) is False
    scene.auto.take_screenshot.assert_not_called()


def test_missing_capture_method_keeps_the_original_bounded_reidentification(scene):
    scene.auto.take_screenshot = None
    assert scene.auto.click_element("示例按钮", "text", max_retries=9) is False
    assert scene.auto.find_element.call_count == 3
    assert scene.auto.last_click_status == "stale_screenshot"


def test_non_text_finds_keep_the_original_stale_guard(scene):
    assert scene.auto.click_element("示例图片", "image", max_retries=9) is False
    assert scene.auto.find_element.call_count == 3
    scene.auto.take_screenshot.assert_not_called()


def test_changed_frame_is_reidentified_before_clicking(scene):
    scene.fresh.paste((32, 32, 32), (40, 30, 60, 40))
    updated_coordinates = ((220, 150), (250, 170))

    def after_capture():
        scene.elapsed = 0.1
        scene.coordinates = updated_coordinates
        scene.before = scene.fresh.copy()

    scene.after_capture = after_capture
    assert scene.auto.click_element("示例按钮", "text", max_retries=9) is True
    assert scene.auto.find_element.call_count == 2
    scene.auto.take_screenshot.assert_called_once()
    scene.auto.click_element_with_pos.assert_called_once_with(updated_coordinates, (0, 0), "click", press_duration=0.0)


@pytest.mark.parametrize("moment", ["before-capture", "during-capture", "checkpoint"])
def test_deadline_is_enforced_before_and_after_the_fast_recheck(scene, monkeypatch, moment):
    if moment == "during-capture":
        scene.after_capture = lambda: scene.now.__setitem__(0, 130.0)
    elif moment == "checkpoint":
        def checkpoint():
            if scene.auto._screenshot_seq >= 2:
                scene.now[0] = 130.0
        monkeypatch.setattr(automation.pause_ctl, "checkpoint", checkpoint)
    with limit_input_deadline(120.0 if moment == "before-capture" else 130.0):
        assert scene.auto.click_element("示例按钮", "text", max_retries=9) is False
    assert scene.auto.last_click_status == "deadline_reached"
    assert scene.auto.take_screenshot.call_count == int(moment != "before-capture")
    scene.auto.click_element_with_pos.assert_not_called()


def test_pause_that_ages_the_new_frame_does_not_allow_a_click(scene, monkeypatch):
    def checkpoint():
        if scene.auto._screenshot_seq >= 2:
            scene.now[0] += 15.0

    monkeypatch.setattr(automation.pause_ctl, "checkpoint", checkpoint)
    assert scene.auto.click_element("示例按钮", "text") is False
    scene.auto.click_element_with_pos.assert_not_called()


def test_deadline_during_controller_lookup_does_not_start_a_capture(scene, monkeypatch):
    scene.auto.input_handler = None

    def controller(_backend):
        scene.now[0] = 130.0
        return scene.controller

    monkeypatch.setattr(automation, "get_control_backend", lambda _cfg: "adb")
    monkeypatch.setattr(automation, "get_game_controller", controller)
    with limit_input_deadline(130.0):
        assert scene.auto.click_element("示例按钮", "text") is False
    assert scene.auto.last_click_status == "deadline_reached"
    scene.auto.take_screenshot.assert_not_called()
    scene.auto.click_element_with_pos.assert_not_called()


def test_stop_during_capture_propagates_before_clicking(scene, monkeypatch):
    def checkpoint():
        if scene.auto._screenshot_seq >= 2:
            raise RunStopRequested()

    monkeypatch.setattr(automation.pause_ctl, "checkpoint", checkpoint)
    with pytest.raises(RunStopRequested):
        scene.auto.click_element("示例按钮", "text", max_retries=9)
    scene.auto.click_element_with_pos.assert_not_called()
    scene.auto.find_element.assert_called_once()


@pytest.mark.parametrize("error", [RuntimeError("截图未取得画面"), automation.AdbError("frame_timeout", "暂未取得画面")])
def test_capture_failure_keeps_reidentification_bounded(scene, error):
    scene.auto.take_screenshot.side_effect = error
    assert scene.auto.click_element("示例按钮", "text", max_retries=9) is False
    assert scene.auto.find_element.call_count == 3
    assert scene.auto.take_screenshot.call_count == 3
    scene.auto.click_element_with_pos.assert_not_called()


def test_fatal_capture_error_is_not_hidden(scene):
    error = automation.AdbError("disconnected", "连接已断开")
    scene.auto.take_screenshot.side_effect = error
    with pytest.raises(automation.AdbError) as caught:
        scene.auto.click_element("示例按钮", "text", max_retries=9)
    assert caught.value is error
    scene.auto.click_element_with_pos.assert_not_called()


def test_successful_recheck_preserves_dispatch_failure_status(scene):
    scene.auto.click_element_with_pos.return_value = False
    assert scene.auto.click_element("示例按钮", "text") is False
    assert scene.auto.last_click_status == "dispatch_failed"


@pytest.mark.parametrize("changed", [False, True])
def test_real_find_and_capture_path_rechecks_pixels_without_a_second_ocr(monkeypatch, changed):
    now = [100.0]
    image = Image.new("RGB", (400, 200), (96, 96, 96))
    fresh = image.copy()
    if changed:
        fresh.paste((220, 220, 220), (40, 30, 60, 40))
    frames = iter((image, fresh))
    captures = []
    auto = object.__new__(automation.Automation)
    auto.window_title = "game"
    auto.logger = Mock()
    auto._is_debug_enabled = lambda: False
    auto.mouse_click = Mock(return_value=True)
    auto.input_handler = None

    def capture(_title, **kwargs):
        captures.append(kwargs)
        now[0] += 0.05
        return next(frames), (120, 80, 400, 200), 1

    def recognize():
        now[0] += 62.0
        auto.ocr_result = [([(40, 30), (60, 30), (60, 40), (40, 40)], ("示例按钮", 0.99))]

    auto.perform_ocr = Mock(side_effect=recognize)
    monkeypatch.setattr(automation, "time", SimpleNamespace(monotonic=lambda: now[0]))
    monkeypatch.setattr(automation, "get_control_backend", lambda _cfg: "local")
    monkeypatch.setattr(automation.Screenshot, "take_screenshot", capture)

    assert auto.click_element("示例按钮", "text", crop=(0.1, 0.1, 0.5, 0.4)) is (not changed)
    assert len(captures) == 2
    assert all(capture["crop"] == (0.1, 0.1, 0.5, 0.4) for capture in captures)
    auto.perform_ocr.assert_called_once()
    assert auto.mouse_click.call_count == int(not changed)
    if not changed:
        auto.mouse_click.assert_called_once_with(170, 115)


@pytest.mark.parametrize("cpu_ticks, diagnostic", [((7.0, 7.25), "0.25s"), ((7.0, 6.0), "0.00s"), (None, "不可用")])
def test_slow_ocr_log_separates_wall_and_thread_cpu_time(monkeypatch, cpu_ticks, diagnostic):
    ocr_module = sys.modules["module.ocr.ocr"]
    wall_ticks = iter((100.0, 162.0))
    clock = SimpleNamespace(monotonic=lambda: next(wall_ticks))
    if cpu_ticks is not None:
        ticks = iter(cpu_ticks)
        clock.thread_time = lambda: next(ticks)
    monkeypatch.setattr(ocr_module, "time", clock)
    engine = object.__new__(OCR)
    engine.logger = Mock()
    engine.instance_ocr = Mock()
    engine._infer = Mock(return_value=[])
    engine.replace_strings = Mock(return_value=[])
    engine._maybe_collect_garbage = Mock()
    engine._maybe_fallback_openvino_due_to_memory = Mock()
    engine._use_dml = False
    engine._slow_threshold = 5.0
    engine._slow_count = 0
    engine._resolved_mode = "onnx_cpu"
    engine.ocr_time = 0.0
    engine.ocr_count = 0
    image = Image.new("RGB", (32, 16), "white")

    assert engine.run(image) == []
    assert engine.ocr_time == 62.0 and engine.ocr_count == 1
    engine.logger.warning.assert_called_once()
    message = engine.logger.warning.call_args.args[0]
    assert "62.00s" in message and f"线程CPU={diagnostic}" in message
    assert "引擎=onnx_cpu" in message and "尺寸=32x16" in message
    engine.logger.error.assert_not_called()
